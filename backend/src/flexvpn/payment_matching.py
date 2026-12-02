"""Single deterministic parser/matcher; uncertain evidence remains reviewable."""

import json
import logging
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.bank_parsers import StructuredProfile, parse, sender_identity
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
    SmsDismissal,
    SmsEvent,
    SmsEvidenceConsumption,
    SmsProcessing,
    SmsSender,
    WalletTopup,
)
from flexvpn.outbox import enqueue
from flexvpn.payments import PAID_DECISIONS, PRIOR_PAYER_SECONDS, unpaid_engaged
from flexvpn.sms_config import SmsPolicyInput, account_hash, now, pipeline_lock, policy
from flexvpn.sms_readiness import needs_manual_review
from flexvpn.storage import FileService

# Supported bank SMS state the transfer time to the minute: "10:00" means [10:00:00, 10:01:00).
BANK_MINUTE = timedelta(seconds=60)
# A bank minute starting this long after the SMS reached us contradicts causality (bad clock).
CLOCK_SKEW = timedelta(seconds=120)

logger = logging.getLogger(__name__)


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
    """Stored health label of the live connectivity (Issue #44); never a payment input (#40)."""
    from flexvpn.sms_connectivity import CONNECTED, DISABLED, SUSPECT, connectivity

    state = connectivity(device, current, settings)
    return {CONNECTED: "ONLINE", SUSPECT: "STALE", DISABLED: "DISABLED"}.get(state, "OFFLINE")


def refresh_health(session: Session) -> None:
    """Connectivity is reported in one editable incident per outage episode (#44), never
    turned into payment reviews: a credit is evaluated on its own evidence."""
    from flexvpn.sms_connectivity import observe

    pipeline_lock(session)
    settings, current = policy(session), now(session)
    for device in session.scalars(select(SmsDevice).order_by(SmsDevice.id)):
        observe(session, device, current, settings)
        device.health, device.updated_at = device_health(device, current, settings), current


def has_receipt(session: Session, attempt_id: UUID, *, timely: bool = False) -> bool:
    query = select(PaymentReceipt.id).where(PaymentReceipt.attempt_id == attempt_id)
    if timely:
        attempt = session.get(PaymentAttempt, attempt_id)
        assert attempt is not None
        query = query.where(
            PaymentReceipt.submission_type == "normal", PaymentReceipt.created_at < attempt.deadline
        )
    return session.scalar(query.limit(1)) is not None


def latest_receipt_id(session: Session, attempt_id: UUID) -> UUID | None:
    return session.scalar(
        select(PaymentReceipt.id)
        .where(PaymentReceipt.attempt_id == attempt_id)
        .order_by(PaymentReceipt.created_at.desc(), PaymentReceipt.id.desc())
        .limit(1)
    )


def refresh_receipt_notice(session: Session, review: PaymentReview) -> None:
    """A later receipt replaces the photo in every sent copy of the review notice, never a new
    message (Stage 3B): queued once per receipt, only while the review is open."""
    if review.decision is not None:
        return
    notice = session.scalar(
        select(OutboxEvent).where(OutboxEvent.deduplication_key == f"review.required.{review.id}")
    )
    receipt = latest_receipt_id(session, review.attempt_id)
    if notice is None or receipt is None:
        return
    if notice.payload.get("receipt_id") in (None, str(receipt)):
        return  # the first receipt, or a notice from before receipt photos
    notify(
        session,
        "payment.review_notice_refresh",
        review.id,
        f"review.notice_refresh.{receipt}",
        review_id=str(review.id),
        receipt_id=str(receipt),
    )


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
    if reasons and review.decision is None:
        receipt = latest_receipt_id(session, attempt.id)
        if receipt is not None:
            notify(
                session,
                "payment.review_required",
                review.id,
                f"review.required.{review.id}",
                review_id=str(review.id),
                attempt_id=str(attempt.id),
                receipt_id=str(receipt),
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
    session: Session,
    destination_id: UUID,
    amount: int,
    start: datetime,
    end: datetime,
    received_at: datetime | None = None,
) -> tuple[list[PaymentAttempt], list[PaymentAttempt]]:
    """Attempts that could own a credit of exactly ``amount`` made in [start, end).

    Only the same exact integer-rial amount on the same card is ever a candidate (#41).
    ``owners``: attempts whose own window overlaps the transfer minute, except attempts already
    settled with their own bank SMS. ``prior``: earlier unpaid holders of the amount whose
    customer saw the payment details within PRIOR_PAYER_SECONDS; they become candidates only for
    a credit no current owner can take (a late transfer, manual only). An attempt created after
    the SMS reached the server never owns it: the transfer provably predates the order.
    Bounded by indexed time ranges.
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
            PaymentAttempt.created_at < (end if received_at is None else min(end, received_at)),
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


def evaluate(
    session: Session, event: SmsEvent, result: SmsProcessing, *, cascade: bool = True
) -> None:
    pipeline_lock(session)
    claim = session.get(SmsEvidenceConsumption, event.id)
    if claim is not None:
        result.outcome = "SETTLED" if claim.payment_id else "RECONCILED"
        return
    if session.get(SmsDismissal, event.id) is not None:
        return  # removed by an admin: never evidence again
    parser = session.get(BankParser, event.bank_id) if event.bank_id else None
    sender = session.scalar(
        select(SmsSender).where(SmsSender.identity == sender_identity(event.sender or ""))
    )
    if (
        parser is None
        or parser.mode == "OFF"
        or event.mode_at_ingest == "OFF"
        # Authorization holds at ingest and again now: a sender disabled meanwhile is not evidence.
        or sender is None
        or not sender.enabled
        or sender.bank_id != event.bank_id
    ):
        result.outcome, result.reasons = "RETAINED", ["SENDER_OR_BANK_OFF"]
        return
    settings = policy(session)
    device = session.get(SmsDevice, event.device_id)
    assert device is not None
    reasons: list[str] = []
    if result.category != "CREDIT" or result.amount_rial is None:
        reasons.append("UNSUPPORTED_SMS_FORMAT")
    if result.destination_id is not None:
        # Spec §6.3 (G1/G2): an SMS keeps the card it was resolved to when it was first
        # processed. A later mapping move or card replacement never re-attributes historical
        # evidence on re-evaluation; only an SMS that never resolved (unmapped or ambiguous)
        # is resolved again through the current mappings.
        destinations = [result.destination_id]
    else:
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
    if not device.enabled:
        # An admin revoked the phone after this event was authenticated. Ping age, warn/fail
        # status and battery are telemetry and never block an authenticated credit.
        reasons.append("DEVICE_DISABLED")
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
        owners, prior = _claimants(
            session, result.destination_id, result.amount_rial, start, end, event.received_at
        )
    # Owner policy 2026-10-21 (#41): once an amount is reassigned after its 15 minutes, the one
    # attempt whose own window holds the transfer minute takes the credit (its timely receipt and
    # every other gate still apply); an earlier holder who may have paid late does not block it.
    # This is the owner's precedence rule, not proof of who sent the money. Earlier holders are
    # candidates only for a credit no current owner can take.
    candidates = owners or prior
    eligible = owners[0] if len(owners) == 1 else None
    if not candidates:
        reasons.append("NO_CANDIDATE")
    elif eligible is None:
        if len(owners) > 1:
            reasons.append("MULTIPLE_CANDIDATES")
        else:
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
    # A credit of another amount is never linked to an invoice, even on the same card at the
    # same time (#41); without an exact candidate it stays an independent UNMATCHED deposit.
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
        # An SMS the deciding admin documented as another transfer (it was linked to the review
        # when the payment was accepted without SMS) stays free for its real payer.
        disowned = bool(
            review
            and review.override_reason
            and session.get(ReviewSmsEvidence, (review.id, event.id)) is not None
        )
        if (
            not timing
            and not disowned
            and payment
            and payment.amount_rial == result.amount_rial
            and review
        ):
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
    # Spec §4.5/§4.6 (#48): a deposit without a matching order stays in the Admin Web only,
    # and in MANUAL mode bank SMS never notifies; an order-related credit in SMS_ASSISTED does.
    if (
        result.category == "CREDIT"
        and result.amount_rial is not None
        and candidates
        and settings.verification_mode == "SMS_ASSISTED"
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
        if not reasons and needs_manual_review(session, attempt.destination_id):
            # #42: no bank-SMS route for this card, so the receipt is reviewed now, not at expiry.
            reasons.append("NO_SMS_ROUTE")
        if attempt.status == "expired":
            reasons.append("ATTEMPT_EXPIRED")
            # Only once the window (and a timely receipt's SMS grace) is over, and only if no
            # credit of this amount reached this card at all; matched-but-blocked SMS carry
            # their own reasons.
            # With automatic approval off no SMS was expected, so it is not named as missing.
            if "MANUAL_MODE" not in reasons and not _credit_seen(session, attempt, current):
                reasons.append("NO_SMS")
        # Late means a late claim or late-receipt path, never merely a later expiry.
        if _late_evidence(session, attempt):
            reasons.append("RECEIPT_LATE")
        refresh_receipt_notice(session, ensure_review(session, attempt, reasons))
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

        attempt_id = attempt.id
        try:
            # One attempt's fault rolls back only its own work: the others still expire.
            with session.begin_nested():
                if attempt.topup_id is not None:
                    owner = lock_topup(session, attempt.topup_id).user_id
                else:
                    assert attempt.order_id is not None
                    owner = lock_order(session, attempt.order_id).purchaser_user_id
                session.refresh(attempt, with_for_update=True)
                _close(session, attempt, owner, "expired")
                reevaluate_attempt(session, attempt.id)
        except Exception as error:  # noqa: BLE001 - only the class is logged, never its text
            logger.error(
                "Expiring payment attempt %s failed exception_class=%s",
                attempt_id,
                type(error).__name__,
            )
    from flexvpn.customer_wallet import expire_abandoned_topups
    from flexvpn.orders import expire_abandoned_orders, prune_checkout_offers

    expire_abandoned_topups(session)
    expire_abandoned_orders(session)
    prune_checkout_offers(session)
