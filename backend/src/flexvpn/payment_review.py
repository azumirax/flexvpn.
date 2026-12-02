"""Single-admin, durable review decisions using the shared settlement service."""

import re
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AdminActor, AuthenticatedAdmin
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.models import (
    AcceptedPayment,
    LatePaymentClaim,
    OrderSettlement,
    PaymentAttempt,
    PaymentPolicyVersion,
    PaymentReceipt,
    PaymentReceiptExclusion,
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
from flexvpn.payment_settlement import (
    credit_cash,
    lock_order,
    lock_topup,
    reused_receipts,
    settle_order,
    settle_topup,
)
from flexvpn.sms_config import authorize, now, pipeline_lock, policy


class DecisionConflict(ValueError):
    """The decision cannot apply as asked; ``code`` is a stable machine code for clients."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# Neutral customer text for a rejection without an explanation (Stage 3A one-tap «رد واریزی»,
# owner decision 2026-11-01): the internal note is never shown in its place.
GENERIC_CUSTOMER_REASON = "پرداخت شما تأیید نشد. اگر مبلغی واریز کرده‌اید، از پشتیبانی پیگیری کنید."


class DecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    action: Literal["ACCEPT", "CASH_CREDIT", "REJECT"]
    # Internal reviewer note, kept for audit.
    note: str = Field(min_length=1, max_length=2000)
    # REJECT only: the text the customer sees. Omitted, the note is also the customer reason,
    # which is how the existing Telegram wizard and Admin Web rejections have always worked.
    customer_reason: str | None = Field(default=None, min_length=1, max_length=2000)
    actual_amount_toman: int | None = Field(default=None, strict=True, gt=0, le=(2**63 - 1) // 10)
    actual_amount_rial: int | None = Field(default=None, strict=True, gt=0, le=2**63 - 1)
    sms_event_id: UUID | None = None
    bank_reference: str | None = Field(default=None, min_length=1, max_length=200)
    override_reason: str | None = Field(default=None, min_length=1, max_length=2000)
    # Receipts whose exact bytes already funded another payment, set aside by the admin after
    # independently verifying a separate bank deposit (Admin Web only; never in AUTO).
    excluded_receipt_ids: tuple[UUID, ...] = Field(default=(), max_length=20)
    exclusion_reason: str | None = Field(default=None, min_length=10, max_length=2000)

    @model_validator(mode="after")
    def _customer_reason_only_rejects(self) -> "DecisionInput":
        if self.customer_reason is not None and self.action != "REJECT":
            raise ValueError("customer_reason applies to REJECT only")
        return self


class ReviewView(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: UUID
    attempt_id: UUID
    order_id: UUID | None
    topup_id: UUID | None = None
    customer_id: UUID
    destination_id: UUID
    expected_amount_rial: int
    deadline: datetime
    receipt_ids: list[UUID]
    receipt_times: list[datetime]
    sms: list[dict[str, object]]
    late_claim_at: datetime | None
    reasons: list[str]
    # When each reason was first recorded; reasons are history, not current state.
    reason_seen_at: dict[str, str] = {}
    attempt_status: str = ""
    attempt_created_at: datetime | None = None
    receipt_types: list[str] = []
    receipt_reused: list[UUID] = []
    receipt_exclusions: list[dict[str, object]] = []
    # Read-only context, never selectable: bank credits of another amount on this card around
    # this window (including any linked by the old any-amount rule).
    other_credits: list[dict[str, object]] = []
    # Current facts, read now: SMS phone health for this card and unlinked same-amount credits.
    device_health: list[str] = []
    unlinked_credits: int = 0
    decision: str | None
    actor_admin_id: UUID | None
    note: str | None
    actual_amount_rial: int | None
    decided_at: datetime | None


def read_review(session: Session, actor: AdminActor, review_id: UUID) -> ReviewView:
    authorize(session, actor, PermissionCode.PAYMENT_REVIEW_READ)
    review = session.get(PaymentReview, review_id)
    if review is None:
        raise LookupError("Review not found")
    attempt = session.get(PaymentAttempt, review.attempt_id)
    assert attempt is not None
    customer_id = payer(session, attempt)
    receipts = list(
        session.scalars(
            select(PaymentReceipt)
            .where(PaymentReceipt.attempt_id == attempt.id)
            .order_by(PaymentReceipt.created_at)
        )
    )
    sms: list[dict[str, object]] = []
    other: list[dict[str, object]] = []
    linked: set[UUID] = set()
    for event, result in session.execute(
        select(SmsEvent, SmsProcessing)
        .join(ReviewSmsEvidence, ReviewSmsEvidence.event_id == SmsEvent.id)
        .outerjoin(SmsProcessing, SmsProcessing.event_id == SmsEvent.id)
        .where(ReviewSmsEvidence.review_id == review.id)
        .order_by(SmsEvent.received_at, SmsEvent.id)  # a stable numbering for the admin
    ):
        linked.add(event.id)
        consumed = session.get(SmsEvidenceConsumption, event.id) is not None
        item = {
            "event_id": str(event.id),
            "sender": event.sender,
            "device_received_at": event.device_received_at,
            "ingested_at": event.received_at,
            "bank_at": result.bank_at if result else None,
            "is_test": event.is_test,
            "parsed": result.interpretation if result else None,
            "mode": event.mode_at_ingest,
            "consumed": consumed,
            "selectable": _selectable(event, result, consumed, attempt.expected_amount_rial),
        }
        if result is not None and result.amount_rial != attempt.expected_amount_rial:
            # Linked by the pre-2026-10-21 any-amount fallback: history, never evidence (#41).
            other.append({**item, "linked_by_old_rule": True, "amount_rial": result.amount_rial})
        else:
            sms.append(item)
    other += _other_credits(session, attempt, linked)
    claim = session.scalar(
        select(LatePaymentClaim).where(LatePaymentClaim.attempt_id == attempt.id)
    )
    return ReviewView(
        id=review.id,
        attempt_id=attempt.id,
        order_id=attempt.order_id,
        topup_id=attempt.topup_id,
        customer_id=customer_id,
        destination_id=attempt.destination_id,
        expected_amount_rial=attempt.expected_amount_rial,
        deadline=attempt.deadline,
        receipt_ids=[r.id for r in receipts],
        receipt_times=[r.created_at for r in receipts],
        sms=sms,
        late_claim_at=claim.created_at if claim else None,
        reasons=review.reasons,
        reason_seen_at=review.reason_seen_at,
        attempt_status=attempt.status,
        attempt_created_at=attempt.created_at,
        receipt_types=[r.submission_type for r in receipts],
        receipt_reused=reused_receipts(session, attempt.id),
        receipt_exclusions=[
            {"receipt_id": str(x.receipt_id), "reason": x.reason, "created_at": x.created_at}
            for x in session.scalars(
                select(PaymentReceiptExclusion).where(
                    PaymentReceiptExclusion.review_id == review.id
                )
            )
        ],
        other_credits=other,
        device_health=_device_health(session, attempt),
        unlinked_credits=0 if review.decision else _unlinked_credits(session, review, attempt),
        decision=review.decision,
        actor_admin_id=review.actor_admin_id,
        note=review.note,
        actual_amount_rial=review.actual_amount_rial,
        decided_at=review.decided_at,
    )


def _selectable(
    event: SmsEvent, result: SmsProcessing | None, consumed: bool, expected_rial: int
) -> bool:
    """Linked SMS an admin may spend on this decision: genuine, unconsumed bank credits of
    exactly this attempt's amount. A credit of another amount is never this invoice's evidence;
    if it is the customer's money, it is reconciled from «واریزهای بدون سفارش»."""
    return (
        not consumed
        and not event.is_test
        and event.event_type == "sms:received"
        and result is not None
        and result.category == "CREDIT"
        and result.amount_rial == expected_rial
    )


def _selectable_ids(session: Session, review_id: UUID, expected_rial: int) -> set[UUID]:
    return {
        event.id
        for event, result in session.execute(
            select(SmsEvent, SmsProcessing)
            .join(ReviewSmsEvidence, ReviewSmsEvidence.event_id == SmsEvent.id)
            .outerjoin(SmsProcessing, SmsProcessing.event_id == SmsEvent.id)
            .where(ReviewSmsEvidence.review_id == review_id)
        )
        if _selectable(
            event,
            result,
            session.get(SmsEvidenceConsumption, event.id) is not None,
            expected_rial,
        )
    }


def _other_credits(
    session: Session, attempt: PaymentAttempt, linked: set[UUID]
) -> list[dict[str, object]]:
    """Production credits of another amount on this card from the attempt's creation minute to
    its late window: diagnostic only (bounded, indexed by destination and bank time)."""
    from flexvpn.payment_matching import BANK_MINUTE

    payment_policy = session.get(PaymentPolicyVersion, attempt.policy_version_id)
    assert payment_policy is not None
    rows = session.execute(
        select(SmsEvent, SmsProcessing)
        .join(SmsProcessing, SmsProcessing.event_id == SmsEvent.id)
        .where(
            SmsProcessing.destination_id == attempt.destination_id,
            SmsProcessing.category == "CREDIT",
            SmsProcessing.amount_rial != attempt.expected_amount_rial,
            SmsProcessing.bank_at >= attempt.created_at - BANK_MINUTE,
            SmsProcessing.bank_at
            < attempt.deadline + timedelta(seconds=payment_policy.late_window_seconds),
            SmsEvent.is_test.is_(False),
        )
        .order_by(SmsProcessing.bank_at)
        .limit(20)
    ).tuples()
    return [
        {
            "event_id": str(event.id),
            "amount_rial": result.amount_rial,
            "bank_at": result.bank_at,
            "ingested_at": event.received_at,
            "outcome": result.outcome,
            "consumed": session.get(SmsEvidenceConsumption, event.id) is not None,
            "selectable": False,
            "linked_by_old_rule": False,
        }
        for event, result in rows
        if event.id not in linked
    ]


def _device_health(session: Session, attempt: PaymentAttempt) -> list[str]:
    from flexvpn.payment_matching import device_health

    settings, current = policy(session), now(session)
    return [
        device_health(device, current, settings)
        for device in session.scalars(
            select(SmsDevice)
            .join(SmsDestinationMapping, SmsDestinationMapping.device_id == SmsDevice.id)
            .where(
                SmsDestinationMapping.destination_id == attempt.destination_id,
                SmsDestinationMapping.enabled,
            )
            .distinct()
        )
    ]


def _unlinked_credits(session: Session, review: PaymentReview, attempt: PaymentAttempt) -> int:
    """Unspent credits of exactly this amount on this card around this window, not linked here."""
    from flexvpn.payment_matching import BANK_MINUTE

    payment_policy = session.get(PaymentPolicyVersion, attempt.policy_version_id)
    assert payment_policy is not None
    linked = exists().where(
        ReviewSmsEvidence.review_id == review.id,
        ReviewSmsEvidence.event_id == SmsProcessing.event_id,
    )
    spent = exists().where(SmsEvidenceConsumption.event_id == SmsProcessing.event_id)
    return int(
        session.scalar(
            select(func.count())
            .select_from(SmsProcessing)
            .join(SmsEvent, SmsEvent.id == SmsProcessing.event_id)
            .where(
                SmsProcessing.destination_id == attempt.destination_id,
                SmsProcessing.category == "CREDIT",
                SmsProcessing.amount_rial == attempt.expected_amount_rial,
                SmsProcessing.bank_at >= attempt.created_at - BANK_MINUTE,
                SmsProcessing.bank_at
                < attempt.deadline + timedelta(seconds=payment_policy.late_window_seconds),
                ~linked,
                ~spent,
                SmsEvent.is_test.is_(False),
            )
        )
        or 0
    )


def payer(session: Session, attempt: PaymentAttempt) -> UUID:
    """The customer who owns the order or top-up an attempt pays for."""
    if attempt.topup_id is not None:
        topup = session.get(WalletTopup, attempt.topup_id)
        assert topup is not None
        return topup.user_id
    order = session.get(ServiceOrder, attempt.order_id)
    assert order is not None
    return order.purchaser_user_id


def decide_review(
    session: Session, actor: AdminActor, review_id: UUID, data: DecisionInput, *, key: str
) -> UUID:
    data = DecisionInput.model_validate(data)
    permission = {
        "ACCEPT": PermissionCode.PAYMENT_ACCEPT,
        "CASH_CREDIT": PermissionCode.PAYMENT_CASH_CREDIT,
        "REJECT": PermissionCode.PAYMENT_REJECT,
    }[data.action]
    authorize(session, actor, permission)
    pipeline_lock(session)

    def effect() -> Outcome:
        review = session.get(PaymentReview, review_id)
        if review is None:
            raise LookupError("Review not found")
        attempt = session.get(PaymentAttempt, review.attempt_id)
        assert attempt is not None
        if attempt.topup_id is not None:
            lock_topup(session, attempt.topup_id)
        else:
            assert attempt.order_id is not None
            lock_order(session, attempt.order_id)
        session.refresh(attempt, with_for_update=True)
        session.refresh(review, with_for_update=True)
        if review.decision is not None:
            # Another admin (or AUTO) already decided; this request changed nothing.
            raise DecisionConflict("already_decided")
        review.note, review.override_reason = data.note, data.override_reason
        if data.bank_reference and session.scalar(
            select(AcceptedPayment.id).where(
                AcceptedPayment.destination_id == attempt.destination_id,
                AcceptedPayment.bank_reference == data.bank_reference,
            )
        ):
            raise DecisionConflict("bank_reference_conflict")
        excluded = _exclude_receipts(session, actor, review, attempt, data)
        selectable = _selectable_ids(session, review.id, attempt.expected_amount_rial)
        event_id = data.sms_event_id
        parsed_amount = None
        if event_id:
            event = session.get(SmsEvent, event_id, with_for_update=True)
            if (
                event is None
                or event.is_test
                or session.get(ReviewSmsEvidence, (review_id, event_id)) is None
            ):
                raise DecisionConflict("evidence_unavailable")
            if session.get(SmsEvidenceConsumption, event_id):
                raise DecisionConflict("evidence_consumed")
            if event_id not in selectable:
                raise DecisionConflict("evidence_unavailable")
            parsed = session.get(SmsProcessing, event_id)
            parsed_amount = parsed.amount_rial if parsed else None
        elif data.action != "REJECT" and selectable and not data.override_reason:
            # An unspent linked credit must be spent by the decision it funds, unless the admin
            # documents that it belongs to another transfer and the deposit was checked directly.
            raise DecisionConflict("evidence_required")
        if data.action == "REJECT":
            review.decision, review.actor_admin_id, review.decided_at = (
                "REJECT",
                actor.admin_id,
                now(session),
            )
            review.customer_reason = (
                data.customer_reason if data.customer_reason is not None else data.note
            )
        elif data.action == "CASH_CREDIT":
            if data.actual_amount_toman is None or data.actual_amount_rial is not None:
                raise DecisionConflict("cash_amount_invalid")
            actual = data.actual_amount_toman * 10
            # A reliable linked amount must not be bypassed merely by omitting sms_event_id.
            reliable = [
                parsed.amount_rial
                for parsed in session.scalars(
                    select(SmsProcessing).where(SmsProcessing.event_id.in_(selectable))
                )
            ]
            if any(amount != actual for amount in reliable) and not data.override_reason:
                raise DecisionConflict("amount_mismatch")
            credit_cash(
                session,
                payer(session, attempt),
                attempt,
                review,
                amount_rial=actual,
                event_id=event_id,
                actor_id=actor.admin_id,
                bank_reference=data.bank_reference,
                excluded_receipts=excluded,
            )
        else:
            if (
                data.actual_amount_rial != attempt.expected_amount_rial
                or data.actual_amount_toman is not None
            ):
                raise DecisionConflict("exact_amount_required")
            if (
                parsed_amount is not None
                and parsed_amount != data.actual_amount_rial
                and not data.override_reason
            ):
                raise DecisionConflict("amount_mismatch")
            if attempt.topup_id is not None:
                settle_topup(
                    session,
                    attempt.topup_id,
                    attempt_id=attempt.id,
                    review_id=review.id,
                    event_id=event_id,
                    actor_id=actor.admin_id,
                    bank_reference=data.bank_reference,
                    excluded_receipts=excluded,
                )
            else:
                assert attempt.order_id is not None
                if session.get(OrderSettlement, attempt.order_id) is not None:
                    # Another attempt already paid this order; this transfer needs CASH_CREDIT.
                    raise DecisionConflict("order_already_paid")
                settle_order(
                    session,
                    attempt.order_id,
                    attempt_id=attempt.id,
                    review_id=review.id,
                    event_id=event_id,
                    actor_id=actor.admin_id,
                    bank_reference=data.bank_reference,
                    excluded_receipts=excluded,
                )
        session.flush()
        if data.action in {"REJECT", "CASH_CREDIT"} and attempt.order_id is not None:
            from flexvpn.inventory import release
            from flexvpn.payments import LIVE

            # A newer live attempt of the same order still owns the order's stock unit.
            if not session.scalar(
                select(PaymentAttempt.id)
                .where(
                    PaymentAttempt.order_id == attempt.order_id,
                    PaymentAttempt.id != attempt.id,
                    PaymentAttempt.status.in_(LIVE),
                )
                .limit(1)
            ):
                release(session, attempt.order_id)
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.REVIEW_DECIDED,
            target_type=AuditTarget.PAYMENT_REVIEW,
            target_id=review.id,
        )
        from flexvpn.payment_matching import close_review_notice, notify, reevaluate_amount

        notify(
            session,
            "payment.review_completed",
            review.id,
            f"review.completed.{review.id}",
            review_id=str(review.id),
        )
        close_review_notice(session, review.id)
        if data.action != "REJECT":
            # A paid attempt no longer competes for other credits of its amount on its card.
            reevaluate_amount(session, attempt)
        return Outcome("payment_review", review.id)

    request: dict[str, object] = data.model_dump(
        mode="json", exclude={"excluded_receipt_ids", "exclusion_reason", "customer_reason"}
    )
    if data.customer_reason is not None:
        # Only present when supplied, so fingerprints of earlier requests stay unchanged.
        request["customer_reason"] = data.customer_reason
    if data.excluded_receipt_ids:
        # Only present when used, so fingerprints of earlier requests stay unchanged.
        request["excluded_receipt_ids"] = sorted(str(x) for x in data.excluded_receipt_ids)
        request["exclusion_reason"] = data.exclusion_reason
    return execute_once(
        session,
        scope=f"payment.review.{actor.admin_id}",
        key=key,
        request={"review_id": str(review_id), **request},
        effect=effect,
    ).result_id


# ------------------------------------------------------------------ one-tap decisions (Stage 3A)

QuickAction = Literal["ACCEPT", "REJECT", "REJECT_WITH_REASON"]
# Internal notes of one-tap decisions (audit only, never customer-visible).
QUICK_ACCEPT_NOTE = "تأیید یک‌لمسی از اعلان؛ مدیر واریز را مستقیم در حساب بانکی بررسی کرد."
QUICK_REJECT_NOTE = "رد یک‌لمسی از اعلان؛ متن عمومی برای مشتری."
QUICK_REASON_NOTE = "رد با دلیل از اعلان؛ دلیل نوشته‌شدهٔ مدیر برای مشتری."
QUICK_REASON_MIN, QUICK_REASON_MAX = 3, 500
_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f‎‏‪-‮⁦-⁩]")


def quick_reason(text: str | None) -> str:
    """The admin's customer-visible rejection reason: plain text, bounded, no control or
    bidi-override characters (customer views render it as text, never as markup)."""
    value = _CONTROL.sub("", (text or "").replace("\r\n", "\n").replace("\r", "\n"))
    value = re.sub(r"\n{3,}", "\n\n", value).strip()
    if not QUICK_REASON_MIN <= len(value) <= QUICK_REASON_MAX:
        raise DecisionConflict("reason_invalid")
    return value


def quick_evidence(session: Session, review: PaymentReview, attempt: PaymentAttempt) -> UUID | None:
    """SMS evidence a one-tap approval may spend, chosen inside the guarded transaction.

    Only a linked, genuine, exact-amount bank credit counts. None linked: the admin's own bank
    check decides, as in the wizard's documented no-SMS path. Exactly one, unconsumed and owned
    by this attempt alone: it is spent by this decision (single-use, like the wizard's choice).
    Anything else fails closed: a consumed credit may be the same transfer that already paid
    someone else, and several credits or a credit shared with another open review need a
    human choice in the guarded wizard or the Admin Web."""
    credits = [
        event.id
        for event, result in session.execute(
            select(SmsEvent, SmsProcessing)
            .join(ReviewSmsEvidence, ReviewSmsEvidence.event_id == SmsEvent.id)
            .join(SmsProcessing, SmsProcessing.event_id == SmsEvent.id)
            .where(ReviewSmsEvidence.review_id == review.id)
            .order_by(SmsEvent.id)
        ).tuples()
        if not event.is_test
        and event.event_type == "sms:received"
        and result.category == "CREDIT"
        and result.amount_rial == attempt.expected_amount_rial
    ]
    if any(session.get(SmsEvidenceConsumption, event_id) is not None for event_id in credits):
        raise DecisionConflict("quick_evidence_consumed")
    if not credits:
        return None
    if len(credits) > 1:
        raise DecisionConflict("quick_evidence_ambiguous")
    (event_id,) = credits
    result = session.get(SmsProcessing, event_id)
    assert result is not None
    shared = session.scalar(
        select(ReviewSmsEvidence.review_id)
        .join(PaymentReview, PaymentReview.id == ReviewSmsEvidence.review_id)
        .where(
            ReviewSmsEvidence.event_id == event_id,
            ReviewSmsEvidence.review_id != review.id,
            PaymentReview.decision.is_(None),
        )
        .limit(1)
    )
    if list(result.candidate_ids or []) != [str(attempt.id)] or shared is not None:
        raise DecisionConflict("quick_evidence_ambiguous")
    return event_id


def quick_accept_ready(session: Session, review: PaymentReview) -> bool:
    """Whether a one-tap approval can apply now (presentation only; the tap rechecks under
    the pipeline lock): a receipt exists and the linked SMS evidence is unambiguous."""
    attempt = session.get(PaymentAttempt, review.attempt_id)
    if attempt is None or not session.scalar(
        select(PaymentReceipt.id).where(PaymentReceipt.attempt_id == attempt.id).limit(1)
    ):
        return False
    try:
        quick_evidence(session, review, attempt)
    except DecisionConflict:
        return False
    return True


def quick_decide(
    session: Session,
    actor: AdminActor,
    review_id: UUID,
    action: QuickAction,
    *,
    reason: str | None = None,
) -> UUID:
    """One-tap «تأیید واریزی» / «رد واریزی» / «رد واریزی با دلیل» in either payment mode.

    A thin layer over `decide_review`: the same permission, pipeline lock, row locks,
    single-winner check, idempotency, single-use receipt and evidence rules apply. ACCEPT
    settles the attempt's authoritative expected amount; it never asks for an amount or SMS.
    A second tap, a stale button or a decision another admin or AUTO already made raises
    ``already_decided`` before anything is written."""
    if action not in ("ACCEPT", "REJECT", "REJECT_WITH_REASON"):
        raise ValueError("Unknown quick decision")
    authorize(
        session,
        actor,
        PermissionCode.PAYMENT_ACCEPT if action == "ACCEPT" else PermissionCode.PAYMENT_REJECT,
    )
    text = quick_reason(reason) if action == "REJECT_WITH_REASON" else None
    # Held to commit: AUTO matching and every other decision path take this fence first, so
    # the decision and evidence read here cannot change before decide_review commits.
    pipeline_lock(session)
    review = session.get(PaymentReview, review_id, populate_existing=True)
    if review is None:
        raise LookupError("Review not found")
    if review.decision is not None:
        raise DecisionConflict("already_decided")
    attempt = session.get(PaymentAttempt, review.attempt_id, populate_existing=True)
    assert attempt is not None
    if action == "ACCEPT":
        if not session.scalar(
            select(PaymentReceipt.id).where(PaymentReceipt.attempt_id == attempt.id).limit(1)
        ):
            raise DecisionConflict("quick_receipt_missing")
        data = DecisionInput(
            action="ACCEPT",
            note=QUICK_ACCEPT_NOTE,
            actual_amount_rial=attempt.expected_amount_rial,
            sms_event_id=quick_evidence(session, review, attempt),
        )
    elif text is None:
        data = DecisionInput(
            action="REJECT", note=QUICK_REJECT_NOTE, customer_reason=GENERIC_CUSTOMER_REASON
        )
    else:
        data = DecisionInput(action="REJECT", note=QUICK_REASON_NOTE, customer_reason=text)
    return decide_review(session, actor, review_id, data, key=f"quick-decision:{review_id}")


def _exclude_receipts(
    session: Session,
    actor: AdminActor,
    review: PaymentReview,
    attempt: PaymentAttempt,
    data: DecisionInput,
) -> frozenset[UUID]:
    """Record the admin's explicit, reasoned exclusion of already-used receipt bytes."""
    excluded = frozenset(data.excluded_receipt_ids)
    if not excluded:
        return excluded
    if data.action == "REJECT" or not excluded <= set(reused_receipts(session, attempt.id)):
        # Only bytes that already funded another payment may be set aside, and only to pay.
        raise DecisionConflict("receipt_not_excludable")
    if not data.exclusion_reason:
        raise DecisionConflict("exclusion_reason_required")
    receipts = set(
        session.scalars(select(PaymentReceipt.id).where(PaymentReceipt.attempt_id == attempt.id))
    )
    if not receipts - excluded:
        raise DecisionConflict("receipt_required")
    for receipt_id in sorted(excluded):
        session.add(
            PaymentReceiptExclusion(
                review_id=review.id,
                receipt_id=receipt_id,
                actor_admin_id=actor.admin_id,
                reason=data.exclusion_reason,
            )
        )
    session.flush()
    return excluded


def link_review_evidence(
    session: Session, actor: AuthenticatedAdmin, review_id: UUID, event_id: UUID
) -> None:
    authorize(session, actor, PermissionCode.PAYMENT_ACCEPT)
    pipeline_lock(session)
    review, event = session.get(PaymentReview, review_id), session.get(SmsEvent, event_id)
    if review is None or event is None or event.is_test or event.event_type != "sms:received":
        raise ValueError("Production review/evidence required")
    claimed = session.get(SmsEvidenceConsumption, event_id)
    payment = session.scalar(select(AcceptedPayment).where(AcceptedPayment.review_id == review_id))
    if claimed and (payment is None or claimed.payment_id != payment.id):
        raise ValueError("Evidence is already financially consumed")
    if payment and claimed is None:
        session.add(SmsEvidenceConsumption(event_id=event_id, payment_id=payment.id))
    if session.get(ReviewSmsEvidence, (review_id, event_id)) is None:
        session.add(ReviewSmsEvidence(review_id=review_id, event_id=event_id))
