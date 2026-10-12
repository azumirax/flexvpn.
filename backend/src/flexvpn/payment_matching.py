"""Single deterministic parser/matcher; uncertain evidence remains reviewable."""

import json
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.bank_parsers import StructuredProfile, parse
from flexvpn.models import (
    AcceptedPayment,
    AmountReservation,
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
from flexvpn.sms_config import SmsPolicyInput, account_hash, now, pipeline_lock, policy
from flexvpn.storage import FileService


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
                    PaymentAttempt.status.in_(
                        ["awaiting_evidence", "evidence_submitted", "expired"]
                    ),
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
    if review is None:
        review = PaymentReview(attempt_id=attempt.id, reasons=sorted(set(reasons)))
        session.add(review)
        session.flush()
    elif review.decision is None:
        review.reasons = sorted(set(review.reasons + reasons))
    if event_id and session.get(ReviewSmsEvidence, (review.id, event_id)) is None:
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


def evaluate(session: Session, event: SmsEvent, result: SmsProcessing) -> None:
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
    possible = (
        list(
            session.scalars(
                select(PaymentAttempt)
                .where(PaymentAttempt.destination_id.in_(destinations))
                .order_by(PaymentAttempt.created_at)
            )
        )
        if destinations
        else []
    )
    exact = [a for a in possible if a.expected_amount_rial == result.amount_rial]
    # Retained reservation history detects reuse, including historical expired candidates.
    candidates = [
        a
        for a in exact
        if a.status != "cancelled"
        and (
            a.deadline >= current - timedelta(seconds=settings.recent_attempt_seconds)
            or has_receipt(session, a.id)
            or session.scalar(
                select(LatePaymentClaim.id).where(LatePaymentClaim.attempt_id == a.id)
            )
        )
    ]
    if len(candidates) != 1:
        reasons.append("MULTIPLE_CANDIDATES" if len(candidates) > 1 else "NO_CANDIDATE")
    eligible = candidates[0] if len(candidates) == 1 else None
    if eligible:
        if len(exact) > 1:
            reasons.append("RESERVATION_REUSED")
        payment_policy = session.get(PaymentPolicyVersion, eligible.policy_version_id)
        assert payment_policy is not None
        if not has_receipt(session, eligible.id, timely=True):
            reasons.append("NO_VALID_RECEIPT")
        if eligible.status not in {"awaiting_evidence", "evidence_submitted"}:
            reasons.append("ATTEMPT_EXPIRED")
        if session.scalar(
            select(LatePaymentClaim.id).where(LatePaymentClaim.attempt_id == eligible.id)
        ):
            reasons.append("RECEIPT_LATE")
        if current >= eligible.deadline + timedelta(seconds=payment_policy.sms_grace_seconds):
            reasons.append("SMS_LATE")
        if result.bank_at is None or not eligible.created_at <= result.bank_at < eligible.deadline:
            reasons.append("BANK_TIME_OUTSIDE_WINDOW")
        reservation = session.scalar(
            select(AmountReservation).where(AmountReservation.attempt_id == eligible.id)
        )
        if reservation is None or reservation.status != "held":
            reasons.append("RESERVATION_REUSED")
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
    if result.category == "CREDIT" and not candidates:
        related = [
            a
            for a in possible
            if a.status not in {"accepted", "cancelled"}
            and (
                a.deadline >= current - timedelta(seconds=settings.recent_attempt_seconds)
                or has_receipt(session, a.id)
            )
        ]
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
            if eligible and not substantive
            else "WOULD_REVIEW"
            if candidates
            else "WOULD_REJECT"
        )
        return
    for candidate in candidates:
        linked_review = ensure_review(session, candidate, reasons, event.id)
        if (
            len(candidates) == 1
            and len(exact) == 1
            and result.bank_at is not None
            and candidate.created_at <= result.bank_at < candidate.deadline
        ):
            existing_payment = session.scalar(
                select(AcceptedPayment).where(AcceptedPayment.review_id == linked_review.id)
            )
            if (
                existing_payment
                and existing_payment.amount_rial == result.amount_rial
                and not event.is_test
            ):
                session.add(
                    SmsEvidenceConsumption(event_id=event.id, payment_id=existing_payment.id)
                )
                result.outcome = "ATTACHED_TO_PAYMENT"
                session.flush()
                return
    if eligible and not reasons:
        from flexvpn.payment_settlement import lock_order, lock_topup, settle_order, settle_topup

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
        result.outcome = "SETTLED"
    else:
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


def reevaluate_attempt(session: Session, attempt_id: UUID) -> None:
    pipeline_lock(session)
    attempt = session.get(PaymentAttempt, attempt_id)
    if attempt is None:
        raise LookupError("Attempt not found")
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
        if mapped_devices and not any(
            device_health(device, now(session), policy(session)) == "ONLINE"
            for device in mapped_devices
        ):
            reasons.append("DEVICE_OFFLINE")
        if attempt.status == "expired":
            reasons += ["RECEIPT_LATE", "ATTEMPT_EXPIRED"]
        if now(session) >= attempt.deadline:
            reasons.append("NO_SMS")
        ensure_review(session, attempt, reasons)
    for result in session.scalars(
        select(SmsProcessing)
        .where(SmsProcessing.destination_id == attempt.destination_id)
        .order_by(SmsProcessing.created_at)
    ):
        event = session.get(SmsEvent, result.event_id)
        assert event is not None
        evaluate(session, event, result)


def maintenance(session: Session) -> None:
    """Periodic DB operation; deadlines also checked synchronously by the matcher."""
    from flexvpn.payments import _close

    pipeline_lock(session)
    refresh_health(session)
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
