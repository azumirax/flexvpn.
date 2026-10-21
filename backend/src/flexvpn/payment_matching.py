"""Single deterministic parser/matcher; uncertain evidence remains reviewable."""

import json
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.bank_parsers import StructuredProfile, parse
from flexvpn.models import (
    AcceptedPayment,
    BankDestination,
    BankParser,
    LatePaymentClaim,
    OutboxEvent,
    PaymentAttempt,
    PaymentPolicyVersion,
    PaymentReceipt,
    PaymentReview,
    ReviewSmsEvidence,
    ServiceOrder,
    SmsDestinationMapping,
    SmsDevice,
    SmsEvent,
    SmsEvidenceConsumption,
    SmsProcessing,
    WalletTopup,
)
from flexvpn.outbox import enqueue
from flexvpn.payments import LIVE, PAID_DECISIONS, PRIOR_PAYER_SECONDS, unpaid_engaged
from flexvpn.sms_config import SmsPolicyInput, account_hash, now, pipeline_lock, policy
from flexvpn.storage import FileService

# Supported bank SMS state the transfer time to the minute: "10:00" means [10:00:00, 10:01:00).
BANK_MINUTE = timedelta(seconds=60)
# A bank minute starting this long after the SMS reached us contradicts causality (bad clock).
CLOCK_SKEW = timedelta(seconds=120)


def notify(
    session: Session, kind: str, identity: UUID, key: str, **payload: str | int | bool | None
) -> None:
    if session.scalar(select(OutboxEvent.id).where(OutboxEvent.deduplication_key == key)) is None:
        enqueue(
            session,
            event_type=kind,
            aggregate_type="payment_operations",
            aggregate_id=identity,
            payload=payload,
            deduplication_key=key,
        )


def close_review_notice(session: Session, review_id: UUID) -> None:
    """After a final decision, ask delivery to remove the buttons from sent review notices."""
    sent = select(OutboxEvent.id).where(
        OutboxEvent.deduplication_key == f"review.required.{review_id}"
    )
    if session.scalar(sent) is not None:
        notify(
            session,
            "payment.review_notice_closed",
            review_id,
            f"review.notice_closed.{review_id}",
            review_id=str(review_id),
        )


def device_health(device: SmsDevice, current: datetime, settings: SmsPolicyInput) -> str:
    if not device.enabled:
        return "DISABLED"
    if device.last_heartbeat_at is None or device.ping_status == "fail":
        return "OFFLINE"
    age = (current - device.last_heartbeat_at).total_seconds()
    if age >= settings.heartbeat_offline_seconds:
        return "OFFLINE"
    if age >= settings.heartbeat_stale_seconds or device.ping_status != "pass":
        return "STALE"
    return "ONLINE"


def refresh_health(session: Session) -> None:
    pipeline_lock(session)
    settings, current = policy(session), now(session)
    for device in session.scalars(select(SmsDevice).order_by(SmsDevice.id)):
        health = device_health(device, current, settings)
        if health != "ONLINE" and device.outage_id is None:
            device.outage_id = uuid4()
            notify(
                session,
                "sms.device_unhealthy",
                device.id,
                f"device.outage.{device.outage_id}",
                device_id=str(device.id),
                health=health,
                last_heartbeat=device.last_heartbeat_at.isoformat()
                if device.last_heartbeat_at
                else None,
            )
        elif health == "ONLINE" and device.outage_id is not None:
            notify(
                session,
                "sms.device_recovered",
                device.id,
                f"device.recovered.{device.outage_id}",
                device_id=str(device.id),
            )
            device.outage_id = None
        device.health, device.updated_at = health, current
        if health != "ONLINE":
            destinations = select(SmsDestinationMapping.destination_id).where(
                SmsDestinationMapping.device_id == device.id, SmsDestinationMapping.enabled
            )
            for attempt in session.scalars(
                select(PaymentAttempt).where(
                    PaymentAttempt.destination_id.in_(destinations),
                    # Health matters while an attempt can still settle; a closed attempt's
                    # review keeps the reasons it had, not a later outage.
                    PaymentAttempt.status.in_(LIVE),
                )
            ):
                if has_receipt(session, attempt.id):
                    ensure_review(session, attempt, ["DEVICE_OFFLINE"])


def has_receipt(session: Session, attempt_id: UUID, *, timely: bool = False) -> bool:
    query = select(PaymentReceipt.id).where(PaymentReceipt.attempt_id == attempt_id)
    if timely:
        attempt = session.get(PaymentAttempt, attempt_id)
        assert attempt is not None
        query = query.where(
            PaymentReceipt.submission_type == "normal", PaymentReceipt.created_at < attempt.deadline
        )
    return session.scalar(query.limit(1)) is not None


def ensure_review(
    session: Session, attempt: PaymentAttempt, reasons: list[str], event_id: UUID | None = None
) -> PaymentReview:
    review = session.scalar(select(PaymentReview).where(PaymentReview.attempt_id == attempt.id))
    seen = now(session).isoformat()
    if review is None:
        review = PaymentReview(
            attempt_id=attempt.id,
            reasons=sorted(set(reasons)),
            reason_seen_at={reason: seen for reason in set(reasons)},
        )
        session.add(review)
        session.flush()
    elif review.decision is None:
        added = set(reasons) - set(review.reasons)
        # Reasons stay historical facts; each keeps the time it was first observed.
        review.reasons = sorted(set(review.reasons) | added)
        if added:
            review.reason_seen_at = {**review.reason_seen_at, **dict.fromkeys(added, seen)}
    if (
        event_id
        and review.decision is None
        and session.get(ReviewSmsEvidence, (review.id, event_id)) is None
    ):
        session.add(ReviewSmsEvidence(review_id=review.id, event_id=event_id))
    if reasons and has_receipt(session, attempt.id) and review.decision is None:
        notify(
            session,
            "payment.review_required",
            review.id,
            f"review.required.{review.id}",
            review_id=str(review.id),
            attempt_id=str(attempt.id),
        )
    return review


def _drift(session: Session, event: SmsEvent, parser: BankParser) -> None:
    if event.is_test or parser.mode != "AUTO" or parser.suspended:
        return
    settings = policy(session)
    since = max(
        parser.activated_at, now(session) - timedelta(seconds=settings.drift_window_seconds)
    )
    rows = list(
        session.scalars(
            select(SmsProcessing)
            .join(SmsEvent, SmsEvent.id == SmsProcessing.event_id)
            .where(
                SmsProcessing.bank_id == parser.bank_id,
                SmsProcessing.created_at >= since,
                ~SmsEvent.is_test,
                SmsEvent.parser_key == parser.parser_key,
                SmsEvent.parser_version == parser.version,
            )
        )
    )
    unknown = sum(row.category == "UNKNOWN" for row in rows)
    if (
        len(rows) >= settings.drift_min_samples
        and unknown * 100 >= len(rows) * settings.drift_unknown_percent
    ):
        parser.suspended, parser.incident_id = True, uuid4()
        from flexvpn.audit import record_parser_suspension

        record_parser_suspension(session, parser.bank_id)
        notify(
            session,
            "sms.parser_suspended",
            parser.bank_id,
            f"parser.drift.{parser.incident_id}",
            bank_id=str(parser.bank_id),
            parser=parser.parser_key,
            version=parser.version,
            samples=len(rows),
            unknown=unknown,
            window_seconds=settings.drift_window_seconds,
        )


def process_event(engine: Engine, files: FileService, event_id: UUID) -> None:
    # All private I/O occurs before order/wallet/evidence locks.
    with Session(engine) as session:
        event = session.get(SmsEvent, event_id)
        if event is None:
            raise LookupError("SMS event not found")
        file_id, event_type = event.raw_file_id, event.event_type
        key, version, profile, sender = (
            event.parser_key,
            event.parser_version,
            event.parser_profile,
            event.sender,
        )
    interpretation = None
    if event_type == "sms:received":
        with files.open(file_id) as stream:
            body = json.load(stream)["payload"]["message"]
        interpretation = parse(
            key or "unsupported",
            version or 0,
            body,
            sender or "",
            profile=StructuredProfile.model_validate(profile) if profile else None,
        )
    with Session(engine) as session, session.begin():
        pipeline_lock(session)
        refresh_health(session)
        event = session.get(SmsEvent, event_id)
        assert event is not None
        if interpretation is None:
            return
        result = session.get(SmsProcessing, event_id)
        if result is None:
            safe = interpretation.model_dump(mode="json", exclude={"account"})
            result = SmsProcessing(
                event_id=event_id,
                bank_id=event.bank_id,
                interpretation=safe,
                category=interpretation.category,
                amount_rial=interpretation.amount_rial,
                account_hash=account_hash(interpretation.account)
                if interpretation.account
                else None,
                bank_at=interpretation.bank_at,
                outcome="PENDING",
                reasons=[],
                candidate_ids=[],
            )
            session.add(result)
            session.flush()
            parser = session.get(BankParser, event.bank_id) if event.bank_id else None
            if parser:
                _drift(session, event, parser)
        evaluate(session, event, result)


def _bank_interval(result: SmsProcessing, event: SmsEvent) -> tuple[datetime, datetime]:
    """When the transfer may have happened; without a bank time, only before arrival."""
    if result.bank_at is not None:
        return result.bank_at, result.bank_at + BANK_MINUTE
    return event.received_at - timedelta(minutes=15), event.received_at


def _claimants(
    session: Session, destination_id: UUID, amount: int, start: datetime, end: datetime
) -> tuple[list[PaymentAttempt], list[PaymentAttempt]]:
    """Attempts that could own a credit of ``amount`` made in [start, end).

    ``owners``: attempts whose own window overlaps the transfer minute, except attempts already
    settled with their own bank SMS. ``prior``: earlier unpaid holders of the same amount whose
    customer saw the payment details within PRIOR_PAYER_SECONDS; their late transfer cannot be
    told apart from a new owner's, with or without a late claim. Bounded by indexed time ranges.
    """
    longest = session.scalar(select(func.max(PaymentPolicyVersion.window_seconds))) or 0
    settled_with_sms = exists().where(
        SmsEvidenceConsumption.payment_id == AcceptedPayment.id,
        AcceptedPayment.review_id == PaymentReview.id,
        PaymentReview.attempt_id == PaymentAttempt.id,
    )
    rows = session.execute(
        select(PaymentAttempt, unpaid_engaged(), settled_with_sms)
        .where(
            PaymentAttempt.destination_id == destination_id,
            PaymentAttempt.expected_amount_rial == amount,
            PaymentAttempt.created_at < end,
            PaymentAttempt.created_at >= start - timedelta(seconds=PRIOR_PAYER_SECONDS + longest),
        )
        .order_by(PaymentAttempt.created_at)
    ).all()
    owners, prior = [], []
    for attempt, risky, settled in rows:
        if attempt.deadline > start:
            if not settled:
                owners.append(attempt)
        elif risky and start < attempt.deadline + timedelta(seconds=PRIOR_PAYER_SECONDS):
            prior.append(attempt)
    return owners, prior


def transfer_timing(result: SmsProcessing, event: SmsEvent, attempt: PaymentAttempt) -> list[str]:
    """[] when the bank evidence proves the transfer inside [created_at, deadline).

    The minute crossing the deadline is proven only by the SMS reaching the server before the
    deadline (an SMS never precedes its transfer). The minute crossing the creation time is never
    proven: an unrelated transfer seconds before the order is indistinguishable.
    """
    if result.bank_at is None:
        return ["BANK_TIME_MISSING"]
    start, end = result.bank_at, result.bank_at + BANK_MINUTE
    if start > event.received_at + CLOCK_SKEW:
        return ["BANK_TIME_INCONSISTENT"]
    if event.received_at <= attempt.created_at:
        # The SMS reached us before the order existed, so its transfer did too.
        return ["BANK_TIME_OUTSIDE_WINDOW"]
    if start > event.received_at:
        # The bank clock runs ahead of ours: its minute bounds the transfer only within the skew.
        start -= CLOCK_SKEW
    if attempt.created_at <= start and end <= attempt.deadline:
        return []
    if start < attempt.created_at < end:
        return ["BANK_TIME_AT_CREATION"]
    if attempt.created_at <= start < attempt.deadline < end:
        return [] if event.received_at < attempt.deadline else ["BANK_TIME_AT_DEADLINE"]
    return ["BANK_TIME_OUTSIDE_WINDOW"]


def _paid(session: Session, attempt: PaymentAttempt) -> bool:
    if attempt.status == "accepted":
        return True
    decision = session.scalar(
        select(PaymentReview.decision).where(PaymentReview.attempt_id == attempt.id)
    )
    return decision in PAID_DECISIONS


def _related(
    session: Session, destination_id: UUID, start: datetime, end: datetime
) -> list[PaymentAttempt]:
    """Undecided attempts whose window overlaps the transfer minute (any amount)."""
    longest = session.scalar(select(func.max(PaymentPolicyVersion.window_seconds))) or 0
    rows = session.scalars(
        select(PaymentAttempt)
        .outerjoin(PaymentReview, PaymentReview.attempt_id == PaymentAttempt.id)
        .where(
            PaymentAttempt.destination_id == destination_id,
            PaymentAttempt.created_at < end,
            PaymentAttempt.created_at >= start - timedelta(seconds=longest),
            PaymentAttempt.deadline > start,
            PaymentAttempt.status.in_([*LIVE, "expired"]),
            PaymentReview.decision.is_(None),
        )
        .order_by(PaymentAttempt.created_at)
    )
    return [a for a in rows if a.status in LIVE or has_receipt(session, a.id)]


def evaluate(
    session: Session, event: SmsEvent, result: SmsProcessing, *, cascade: bool = True
) -> None:
    pipeline_lock(session)
    if session.get(SmsEvidenceConsumption, event.id):
        result.outcome = "SETTLED"
        return
    parser = session.get(BankParser, event.bank_id) if event.bank_id else None
    if parser is None or parser.mode == "OFF" or event.mode_at_ingest == "OFF":
        result.outcome, result.reasons = "RETAINED", ["SENDER_OR_BANK_OFF"]
        return
    settings, current = policy(session), now(session)
    device = session.get(SmsDevice, event.device_id)
    assert device is not None
    reasons: list[str] = []
    if result.category != "CREDIT" or result.amount_rial is None:
        reasons.append("UNSUPPORTED_SMS_FORMAT")
    mappings = (
        list(
            session.scalars(
                select(SmsDestinationMapping)
                .join(BankDestination)
                .where(
                    SmsDestinationMapping.device_id == event.device_id,
                    SmsDestinationMapping.sim_number == event.sim_number,
                    SmsDestinationMapping.account_hash == result.account_hash,
                    SmsDestinationMapping.enabled,
                    BankDestination.bank_id == event.bank_id,
                )
            )
        )
        if result.account_hash
        else []
    )
    destinations = sorted({m.destination_id for m in mappings})
    result.destination_id = destinations[0] if len(destinations) == 1 else None
    if len(destinations) != 1:
        reasons.append("DESTINATION_AMBIGUOUS")
    if settings.verification_mode != "SMS_ASSISTED":
        reasons.append("MANUAL_MODE")
    if device_health(device, current, settings) != "ONLINE":
        reasons.append("DEVICE_OFFLINE")
    if parser.mode != "AUTO" or event.mode_at_ingest != "AUTO":
        reasons.append("PARSER_SHADOW_MODE")
    if (
        parser.suspended
        or parser.parser_key != event.parser_key
        or parser.version != event.parser_version
        or parser.profile != event.parser_profile
    ):
        reasons.append("PARSER_DRIFT")
    start, end = _bank_interval(result, event)
    owners: list[PaymentAttempt] = []
    prior: list[PaymentAttempt] = []
    if result.destination_id is not None and result.amount_rial is not None:
        owners, prior = _claimants(session, result.destination_id, result.amount_rial, start, end)
    candidates = owners + prior
    # Exactly one possible owner and no earlier holder who may have paid late: only then can
    # the credit be attributed to an order. Numeric amounts repeat across time; transfers don't.
    eligible = owners[0] if len(owners) == 1 and not prior else None
    if not candidates:
        reasons.append("NO_CANDIDATE")
    elif eligible is None:
        if len(owners) > 1:
            reasons.append("MULTIPLE_CANDIDATES")
        if prior and owners:
            reasons.append("PRIOR_HOLDER_MAY_HAVE_PAID")
        if prior and not owners:
            # After its own deadline: a late transfer for an expired order is manual only.
            reasons.append("BANK_TIME_OUTSIDE_WINDOW" if len(prior) == 1 else "MULTIPLE_CANDIDATES")
    paid = eligible is not None and _paid(session, eligible)
    if eligible is not None:
        reasons += transfer_timing(result, event, eligible)
        payment_policy = session.get(PaymentPolicyVersion, eligible.policy_version_id)
        assert payment_policy is not None
        if not paid:
            from flexvpn.payment_settlement import reused_receipts

            if not has_receipt(session, eligible.id, timely=True):
                reasons.append("NO_VALID_RECEIPT")
            if reused_receipts(session, eligible.id):
                reasons.append("RECEIPT_REUSED")
            if eligible.status == "expired":
                reasons.append("ATTEMPT_EXPIRED")
            if session.scalar(
                select(LatePaymentClaim.id).where(LatePaymentClaim.attempt_id == eligible.id)
            ):
                reasons.append("RECEIPT_LATE")
            if event.received_at >= eligible.deadline + timedelta(
                seconds=payment_policy.sms_grace_seconds
            ):
                reasons.append("SMS_LATE")
            review = session.scalar(
                select(PaymentReview).where(PaymentReview.attempt_id == eligible.id)
            )
            if review and review.decision:
                reasons.append("REVIEW_FINALIZED")
            if eligible.topup_id is not None:
                topup = session.get(WalletTopup, eligible.topup_id)
                if topup is None or topup.status != "pending":
                    reasons.append("ORDER_CLOSED")
            else:
                order = session.get(ServiceOrder, eligible.order_id)
                if order is None or order.status != "reserved":
                    reasons.append("ORDER_CLOSED")
    if result.category == "CREDIT" and not candidates and result.destination_id is not None:
        related = _related(session, result.destination_id, start, end)
        if related:
            candidates = related
            reasons.append("AMOUNT_MISMATCH")
    result.candidate_ids = [str(a.id) for a in candidates]
    result.reasons = sorted(set(reasons))
    # TEST and SHADOW run all checks but never create production review/financial effects.
    shadow = event.is_test or event.mode_at_ingest == "SHADOW" or parser.mode == "SHADOW"
    substantive = [r for r in reasons if r != "PARSER_SHADOW_MODE"]
    if shadow:
        result.outcome = (
            "WOULD_MATCH"
            if eligible and not paid and not substantive
            else "WOULD_REVIEW"
            if candidates
            else "WOULD_REJECT"
        )
        return
    if eligible is not None and paid:
        # A late SMS for an order already accepted without one joins that payment, once.
        timing = transfer_timing(result, event, eligible)
        review = session.scalar(
            select(PaymentReview).where(PaymentReview.attempt_id == eligible.id)
        )
        payment = (
            session.scalar(select(AcceptedPayment).where(AcceptedPayment.review_id == review.id))
            if review
            else None
        )
        if not timing and payment and payment.amount_rial == result.amount_rial and review:
            session.add(SmsEvidenceConsumption(event_id=event.id, payment_id=payment.id))
            if session.get(ReviewSmsEvidence, (review.id, event.id)) is None:
                session.add(ReviewSmsEvidence(review_id=review.id, event_id=event.id))
            result.outcome = "ATTACHED_TO_PAYMENT"
            session.flush()
            return
        reasons.append("REVIEW_FINALIZED")
        result.reasons = sorted(set(reasons))
    for candidate in candidates:
        existing = session.scalar(
            select(PaymentReview.decision).where(PaymentReview.attempt_id == candidate.id)
        )
        if existing is None:
            ensure_review(session, candidate, reasons, event.id)
    if eligible is not None and not paid and not reasons:
        if _settle(session, eligible, event, result):
            result.outcome = "SETTLED"
            if cascade:
                reevaluate_amount(session, eligible)
            return
    result.outcome = "REVIEW" if candidates else "UNMATCHED"
    if (
        result.category == "CREDIT"
        and result.amount_rial is not None
        and (
            candidates
            or settings.unmatched_min_rial <= result.amount_rial <= settings.unmatched_max_rial
        )
    ):
        notify(
            session,
            "payment.unresolved_credit",
            event.id,
            f"credit.unresolved.{event.id}",
            event_id=str(event.id),
            related=bool(candidates),
        )


def _settle(
    session: Session, eligible: PaymentAttempt, event: SmsEvent, result: SmsProcessing
) -> bool:
    """Automatic settlement; any domain conflict becomes a review reason, never a stuck job."""
    from flexvpn.inventory import SoldOut
    from flexvpn.payment_settlement import (
        ReceiptAlreadyUsed,
        lock_order,
        lock_topup,
        settle_order,
        settle_topup,
    )

    try:
        if eligible.topup_id is not None:
            lock_topup(session, eligible.topup_id)
            review = ensure_review(session, eligible, [], event.id)
            settle_topup(
                session,
                eligible.topup_id,
                attempt_id=eligible.id,
                review_id=review.id,
                event_id=event.id,
            )
        else:
            assert eligible.order_id is not None
            lock_order(session, eligible.order_id)
            review = ensure_review(session, eligible, [], event.id)
            settle_order(
                session,
                eligible.order_id,
                attempt_id=eligible.id,
                review_id=review.id,
                event_id=event.id,
            )
    except ValueError as error:
        reason = (
            "RECEIPT_REUSED"
            if isinstance(error, ReceiptAlreadyUsed)
            else "PLAN_SOLD_OUT"
            if isinstance(error, SoldOut)
            else "SETTLEMENT_BLOCKED"
        )
        ensure_review(session, eligible, [reason], event.id)
        result.reasons = sorted({*result.reasons, reason})
        return False
    close_review_notice(session, review.id)
    return True


def reevaluate_amount(session: Session, attempt: PaymentAttempt) -> None:
    """After an attempt is paid it no longer competes for credits of its amount on its card."""
    results = session.scalars(
        select(SmsProcessing)
        .where(
            SmsProcessing.destination_id == attempt.destination_id,
            SmsProcessing.amount_rial == attempt.expected_amount_rial,
            SmsProcessing.outcome.in_(["REVIEW", "UNMATCHED"]),
            SmsProcessing.bank_at >= attempt.created_at - BANK_MINUTE,
            SmsProcessing.bank_at < attempt.deadline + timedelta(seconds=PRIOR_PAYER_SECONDS),
        )
        .order_by(SmsProcessing.created_at)
        .limit(50)
    )
    for result in list(results):
        event = session.get(SmsEvent, result.event_id)
        assert event is not None
        evaluate(session, event, result, cascade=False)


def _late_evidence(session: Session, attempt: PaymentAttempt) -> bool:
    return (
        session.scalar(
            select(LatePaymentClaim.id).where(LatePaymentClaim.attempt_id == attempt.id).limit(1)
        )
        is not None
        or session.scalar(
            select(PaymentReceipt.id)
            .where(
                PaymentReceipt.attempt_id == attempt.id, PaymentReceipt.submission_type == "late"
            )
            .limit(1)
        )
        is not None
    )


def _credit_seen(session: Session, attempt: PaymentAttempt, current: datetime) -> bool:
    """A credit SMS of this exact amount reached this card for this window (matched or not)."""
    return (
        session.scalar(
            select(SmsProcessing.event_id)
            .where(
                SmsProcessing.destination_id == attempt.destination_id,
                SmsProcessing.category == "CREDIT",
                SmsProcessing.amount_rial == attempt.expected_amount_rial,
                SmsProcessing.bank_at >= attempt.created_at - BANK_MINUTE,
                SmsProcessing.bank_at < current,
            )
            .limit(1)
        )
        is not None
    )


def reevaluate_attempt(session: Session, attempt_id: UUID) -> None:
    pipeline_lock(session)
    attempt = session.get(PaymentAttempt, attempt_id)
    if attempt is None:
        raise LookupError("Attempt not found")
    current = now(session)
    if has_receipt(session, attempt_id):
        reasons = ["MANUAL_MODE"] if policy(session).verification_mode == "MANUAL" else []
        destination = session.get(BankDestination, attempt.destination_id)
        parser = session.get(BankParser, destination.bank_id) if destination else None
        if parser and parser.suspended:
            reasons.append("PARSER_DRIFT")
        elif parser and parser.mode != "AUTO":
            reasons.append("PARSER_SHADOW_MODE")
        mapped_devices = list(
            session.scalars(
                select(SmsDevice)
                .join(SmsDestinationMapping, SmsDestinationMapping.device_id == SmsDevice.id)
                .where(
                    SmsDestinationMapping.destination_id == attempt.destination_id,
                    SmsDestinationMapping.enabled,
                )
            )
        )
        if (
            attempt.status in LIVE
            and mapped_devices
            and not any(
                device_health(device, current, policy(session)) == "ONLINE"
                for device in mapped_devices
            )
        ):
            reasons.append("DEVICE_OFFLINE")
        if attempt.status == "expired":
            reasons.append("ATTEMPT_EXPIRED")
            # Only once the window (and a timely receipt's SMS grace) is over, and only if no
            # credit of this amount reached this card at all; matched-but-blocked SMS carry
            # their own reasons.
            if not _credit_seen(session, attempt, current):
                reasons.append("NO_SMS")
        # Late means a late claim or late-receipt path, never merely a later expiry.
        if _late_evidence(session, attempt):
            reasons.append("RECEIPT_LATE")
        ensure_review(session, attempt, reasons)
    # Credits that can involve this attempt: from its creation minute up to now (bounded).
    for result in session.scalars(
        select(SmsProcessing)
        .where(
            SmsProcessing.destination_id == attempt.destination_id,
            or_(
                and_(
                    SmsProcessing.bank_at >= attempt.created_at - BANK_MINUTE,
                    SmsProcessing.bank_at <= current,
                ),
                and_(
                    SmsProcessing.bank_at.is_(None),
                    SmsProcessing.created_at >= attempt.created_at,
                ),
            ),
        )
        .order_by(SmsProcessing.created_at)
    ):
        event = session.get(SmsEvent, result.event_id)
        assert event is not None
        evaluate(session, event, result)


def maintenance(session: Session) -> None:
    """Periodic DB operation; deadlines also checked synchronously by the matcher."""
    from flexvpn.payments import _close, release_expired_amounts

    pipeline_lock(session)
    refresh_health(session)
    release_expired_amounts(session)
    attempts = list(
        session.scalars(
            select(PaymentAttempt).where(
                PaymentAttempt.status.in_(["awaiting_evidence", "evidence_submitted"]),
                PaymentAttempt.deadline <= now(session),
            )
        )
    )
    for attempt in attempts:
        from flexvpn.payment_settlement import lock_order, lock_topup

        if attempt.topup_id is not None:
            owner = lock_topup(session, attempt.topup_id).user_id
        else:
            assert attempt.order_id is not None
            owner = lock_order(session, attempt.order_id).purchaser_user_id
        session.refresh(attempt, with_for_update=True)
        _close(session, attempt, owner, "expired")
        reevaluate_attempt(session, attempt.id)
    from flexvpn.customer_wallet import expire_abandoned_topups

    expire_abandoned_topups(session)
