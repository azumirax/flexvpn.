"""Single-admin, durable review decisions using the shared settlement service."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AdminActor, AuthenticatedAdmin
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.models import (
    AcceptedPayment,
    LatePaymentClaim,
    PaymentAttempt,
    PaymentReceipt,
    PaymentReview,
    ReviewSmsEvidence,
    ServiceOrder,
    SmsEvent,
    SmsEvidenceConsumption,
    SmsProcessing,
    WalletTopup,
)
from flexvpn.payment_settlement import (
    credit_cash,
    lock_order,
    lock_topup,
    settle_order,
    settle_topup,
)
from flexvpn.sms_config import authorize, now, pipeline_lock


class DecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    action: Literal["ACCEPT", "CASH_CREDIT", "REJECT"]
    note: str = Field(min_length=1, max_length=2000)
    actual_amount_toman: int | None = Field(default=None, strict=True, gt=0, le=(2**63 - 1) // 10)
    actual_amount_rial: int | None = Field(default=None, strict=True, gt=0, le=2**63 - 1)
    sms_event_id: UUID | None = None
    bank_reference: str | None = Field(default=None, min_length=1, max_length=200)
    override_reason: str | None = Field(default=None, min_length=1, max_length=2000)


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
    for event, result in session.execute(
        select(SmsEvent, SmsProcessing)
        .join(ReviewSmsEvidence, ReviewSmsEvidence.event_id == SmsEvent.id)
        .outerjoin(SmsProcessing, SmsProcessing.event_id == SmsEvent.id)
        .where(ReviewSmsEvidence.review_id == review.id)
    ):
        sms.append(
            {
                "event_id": str(event.id),
                "sender": event.sender,
                "device_received_at": event.device_received_at,
                "ingested_at": event.received_at,
                "is_test": event.is_test,
                "parsed": result.interpretation if result else None,
                "mode": event.mode_at_ingest,
            }
        )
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
        decision=review.decision,
        actor_admin_id=review.actor_admin_id,
        note=review.note,
        actual_amount_rial=review.actual_amount_rial,
        decided_at=review.decided_at,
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
            return Outcome("payment_review", review.id)
        review.note, review.override_reason = data.note, data.override_reason
        if data.bank_reference and session.scalar(
            select(AcceptedPayment.id).where(
                AcceptedPayment.destination_id == attempt.destination_id,
                AcceptedPayment.bank_reference == data.bank_reference,
            )
        ):
            raise ValueError("BANK_REFERENCE_CONFLICT")
        event_id = data.sms_event_id
        parsed_amount = None
        if event_id:
            event = session.get(SmsEvent, event_id, with_for_update=True)
            if (
                event is None
                or event.is_test
                or session.get(ReviewSmsEvidence, (review_id, event_id)) is None
            ):
                raise ValueError("Only linked production evidence may fund review")
            if session.get(SmsEvidenceConsumption, event_id):
                raise ValueError("Evidence already consumed")
            parsed = session.get(SmsProcessing, event_id)
            parsed_amount = parsed.amount_rial if parsed and parsed.category == "CREDIT" else None
        if (
            data.action != "REJECT"
            and event_id is None
            and session.scalar(
                select(ReviewSmsEvidence.event_id).where(ReviewSmsEvidence.review_id == review_id)
            )
            is not None
        ):
            raise ValueError("Select linked bank evidence for its single-use claim")
        if data.action == "REJECT":
            review.decision, review.actor_admin_id, review.decided_at = (
                "REJECT",
                actor.admin_id,
                now(session),
            )
        elif data.action == "CASH_CREDIT":
            if data.actual_amount_toman is None or data.actual_amount_rial is not None:
                raise ValueError("Cash credit requires a positive whole-toman input")
            actual = data.actual_amount_toman * 10
            # A reliable linked amount must not be bypassed merely by omitting sms_event_id.
            reliable = list(
                session.scalars(
                    select(SmsProcessing.amount_rial)
                    .join(ReviewSmsEvidence, ReviewSmsEvidence.event_id == SmsProcessing.event_id)
                    .where(
                        ReviewSmsEvidence.review_id == review_id, SmsProcessing.category == "CREDIT"
                    )
                )
            )
            if any(amount != actual for amount in reliable) and not data.override_reason:
                raise ValueError("Parsed amount mismatch requires explicit override reason")
            if event_id is None and reliable:
                raise ValueError("Select the linked bank evidence for its single-use claim")
            credit_cash(
                session,
                payer(session, attempt),
                attempt,
                review,
                amount_rial=actual,
                event_id=event_id,
                actor_id=actor.admin_id,
                bank_reference=data.bank_reference,
            )
        else:
            if (
                data.actual_amount_rial != attempt.expected_amount_rial
                or data.actual_amount_toman is not None
            ):
                raise ValueError(
                    "Order acceptance requires the exact verified rial amount; "
                    "otherwise credit cash"
                )
            if (
                parsed_amount is not None
                and parsed_amount != data.actual_amount_rial
                and not data.override_reason
            ):
                raise ValueError("Parsed amount mismatch requires explicit override reason")
            if attempt.topup_id is not None:
                settle_topup(
                    session,
                    attempt.topup_id,
                    attempt_id=attempt.id,
                    review_id=review.id,
                    event_id=event_id,
                    actor_id=actor.admin_id,
                    bank_reference=data.bank_reference,
                )
            else:
                assert attempt.order_id is not None
                settle_order(
                    session,
                    attempt.order_id,
                    attempt_id=attempt.id,
                    review_id=review.id,
                    event_id=event_id,
                    actor_id=actor.admin_id,
                    bank_reference=data.bank_reference,
                )
        session.flush()
        if data.action in {"REJECT", "CASH_CREDIT"} and attempt.order_id is not None:
            from flexvpn.inventory import release

            release(session, attempt.order_id)
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.REVIEW_DECIDED,
            target_type=AuditTarget.PAYMENT_REVIEW,
            target_id=review.id,
        )
        from flexvpn.payment_matching import notify

        notify(
            session,
            "payment.review_completed",
            review.id,
            f"review.completed.{review.id}",
            review_id=str(review.id),
        )
        return Outcome("payment_review", review.id)

    return execute_once(
        session,
        scope=f"payment.review.{actor.admin_id}",
        key=key,
        request={"review_id": str(review_id), **data.model_dump(mode="json")},
        effect=effect,
    ).result_id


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
