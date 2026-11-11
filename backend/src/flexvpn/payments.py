"""Payment-only internal application contract. Receipt evidence never settles money.

Like orders.py, verified ingress supplies the customer principal. Public tokens
are unpredictable order-scoped locators, never a substitute for authentication.
Domain mutations own no commit. File staging has separate short transactions.
"""

import hashlib
import io
import random
import secrets
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, BinaryIO
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, and_, exists, func, not_, or_, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from flexvpn.paid_checkout import VerifiedAvailability

from flexvpn.audit import AuditAction, AuditTarget, record_payment_action
from flexvpn.idempotency import IdempotencyConflict, Outcome, execute_once, fingerprint
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.ledger import require_transaction
from flexvpn.models import (
    AmountReservation,
    Bank,
    BankDestination,
    CustomerPaymentSession,
    IdempotencyRecord,
    LatePaymentClaim,
    OrderFunding,
    OutboxEvent,
    PaymentAttempt,
    PaymentPolicyVersion,
    PaymentReceipt,
    PaymentReview,
    ServiceOrder,
    WalletTopup,
)
from flexvpn.payment_config import MAX_UPLIFT_RIAL, UPLOAD_RECEIPT_TYPES, read_transfer_details
from flexvpn.sms_readiness import destination_readiness, needs_manual_review
from flexvpn.storage import FileService

LIVE = ("awaiting_evidence", "evidence_submitted")
PAID_DECISIONS = ("ACCEPT", "AUTO_ACCEPT", "CASH_CREDIT")
# Bank SMS carry no payer reference. An earlier unpaid holder of an amount whose customer saw
# the payment details (or sent a receipt/claim) may still transfer it late, without a claim,
# within this horizon; reusing such an amount is only a last resort and its credits go to review.
PRIOR_PAYER_SECONDS = 86_400
# Fresh-first, non-sequential selection among the cheapest free offsets of the best rank.
QUOTE_SPREAD = 100
QUOTE_RANDOM: random.Random = random.SystemRandom()


class PaymentUnavailable(ValueError):
    """All eligible destination/amount combinations are temporarily occupied."""


class NormalWindowExpired(ValueError):
    code = "normal_window_expired_use_late_payment"

    def __init__(self) -> None:
        super().__init__(self.code)


class AttemptView(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)
    public_token: str
    status: str
    base_remainder_rial: int
    uplift_rial: int
    expected_amount_rial: int
    created_at: datetime
    deadline: datetime
    closed_at: datetime | None


class CheckoutView(BaseModel):
    model_config = ConfigDict(frozen=True)
    public_token: str
    status: str
    purpose: str
    title: str
    rejection_reason: str | None = None
    late_claimed: bool = False
    bank_name: str
    bank_icon_asset_id: UUID | None
    destination_kind: str
    recipient_name: str
    destination_copy_value: str
    payable_amount_rial: int
    payable_amount_toman: int | None
    exact_amount_toman: str
    rial_copy_value: str
    toman_copy_value: str
    deadline: datetime
    server_now: datetime
    normal_receipt_allowed: bool
    late_payment_applicable: bool
    # No bank-SMS approval is possible for this card now; shown as «نیازمند بررسی دستی» (#42).
    manual_verification: bool = False


class ReceiptView(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)
    id: UUID
    submission_type: str
    content_type: str
    byte_size: int
    checksum_sha256: str
    created_at: datetime


class LateClaimView(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)
    id: UUID
    status: str
    created_at: datetime


def _now(session: Session) -> datetime:
    value = session.scalar(select(func.clock_timestamp()))
    assert isinstance(value, datetime)
    return value


def _owned(
    session: Session, actor: VerifiedCustomerPrincipal, token: str, *, lock: bool = False
) -> PaymentAttempt:
    if lock:
        from flexvpn.sms_config import pipeline_lock

        pipeline_lock(session)
    user_id = require_customer(session, actor)
    query = (
        select(PaymentAttempt)
        .outerjoin(ServiceOrder, ServiceOrder.id == PaymentAttempt.order_id)
        .outerjoin(WalletTopup, WalletTopup.id == PaymentAttempt.topup_id)
        .where(
            PaymentAttempt.public_token == token,
            or_(ServiceOrder.purchaser_user_id == user_id, WalletTopup.user_id == user_id),
        )
    )
    if lock:
        query = query.with_for_update(of=PaymentAttempt)
    attempt = session.scalar(query.execution_options(populate_existing=True))
    if attempt is None:
        raise LookupError("Payment attempt not found")
    return attempt


def _event(
    session: Session, user_id: UUID, action: AuditAction, target: AuditTarget, identity: UUID
) -> None:
    record_payment_action(
        session, actor_user_id=user_id, action=action, target_type=target, target_id=identity
    )


def unpaid_engaged(attempt: Any = PaymentAttempt) -> ColumnElement[bool]:
    """SQL: the attempt is unpaid and its customer saw the card and exact amount.

    Only the payment page (behind a payment session) shows the card and exact amount, so an
    attempt without a session, receipt or late claim cannot be the source of a transfer.
    """
    paid = or_(
        attempt.status == "accepted",
        exists().where(
            PaymentReview.attempt_id == attempt.id, PaymentReview.decision.in_(PAID_DECISIONS)
        ),
    )
    engaged = or_(
        exists().where(CustomerPaymentSession.attempt_id == attempt.id),
        exists().where(PaymentReceipt.attempt_id == attempt.id),
        exists().where(LatePaymentClaim.attempt_id == attempt.id),
    )
    return and_(not_(paid), engaged)


def release_expired_amounts(session: Session, destination_id: UUID | None = None) -> None:
    """End exclusive amount ownership exactly at each deadline, independent of worker timing.

    Releasing a number does not close its attempt: a timely receipt keeps its SMS grace, and
    settlement eligibility is decided from bank-time evidence (payment_matching). Database time
    decides, the same clock the reservation triggers enforce.
    """
    query = (
        update(AmountReservation)
        .where(
            AmountReservation.status == "held",
            AmountReservation.attempt_id == PaymentAttempt.id,
            PaymentAttempt.deadline <= func.clock_timestamp(),
        )
        .values(status="released", released_at=PaymentAttempt.deadline)
        .execution_options(synchronize_session=False)
    )
    if destination_id is not None:
        query = query.where(AmountReservation.destination_id == destination_id)
    session.execute(query)


def release_amount(session: Session, attempt: PaymentAttempt) -> None:
    """Release this attempt's amount once its own window has ended (database time); never
    earlier."""
    reservation = session.scalar(
        select(AmountReservation)
        .where(AmountReservation.attempt_id == attempt.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    assert reservation is not None
    ended = session.scalar(select(func.clock_timestamp() >= attempt.deadline))
    if reservation.status == "held" and ended:
        reservation.status, reservation.released_at = "released", attempt.deadline
        session.flush()


def _close(
    session: Session,
    attempt: PaymentAttempt,
    user_id: UUID,
    status: str,
    *,
    force_manual: bool = False,
) -> None:
    if attempt.status not in LIVE:
        return
    now = _now(session)
    if status == "expired" and now < attempt.deadline:
        raise ValueError("Payment window is still valid")
    if status == "expired" and not force_manual and attempt.evidence_submitted_at is not None:
        policy = session.get(PaymentPolicyVersion, attempt.policy_version_id)
        assert policy is not None
        if now < attempt.deadline + timedelta(seconds=policy.sms_grace_seconds):
            # The SMS grace keeps the attempt open, never its exclusive amount.
            release_amount(session, attempt)
            return
    attempt.status, attempt.closed_at = status, now
    session.flush()
    # A cancelled attempt keeps its amount until its own deadline (it may already be paid).
    release_amount(session, attempt)
    if attempt.order_id is not None:
        from flexvpn.inventory import release

        release(session, attempt.order_id)
    _event(
        session,
        user_id,
        AuditAction.ATTEMPT_EXPIRED if status == "expired" else AuditAction.ATTEMPT_CANCELLED,
        AuditTarget.ATTEMPT,
        attempt.id,
    )


def close_topup_attempts(session: Session, topup_id: UUID, user_id: UUID) -> None:
    """Called under the top-up lock when it closes; retained evidence stays reviewable."""
    for attempt in session.scalars(
        select(PaymentAttempt)
        .where(PaymentAttempt.topup_id == topup_id, PaymentAttempt.status.in_(LIVE))
        .with_for_update()
    ):
        _close(session, attempt, user_id, "cancelled")


def close_order_attempts(session: Session, order_id: UUID, user_id: UUID) -> None:
    """Called under the Phase 3-A order lock; wallet/funding history remains untouched."""
    for attempt in session.scalars(
        select(PaymentAttempt)
        .where(PaymentAttempt.order_id == order_id, PaymentAttempt.status.in_(LIVE))
        .with_for_update()
    ):
        _close(session, attempt, user_id, "cancelled")


def create_attempt(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    order_id: UUID,
    *,
    key: str,
    avoid_amount: tuple[UUID, int] | None = None,
    verification: "VerifiedAvailability | None" = None,
) -> AttemptView:
    require_transaction(session)
    user_id = require_customer(session, actor)

    def effect() -> Outcome:
        from flexvpn.inventory import reserve
        from flexvpn.sms_config import pipeline_lock

        pipeline_lock(session)
        order = session.scalar(
            select(ServiceOrder)
            .where(ServiceOrder.id == order_id, ServiceOrder.purchaser_user_id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if order is None:
            raise LookupError("Order not found")
        funding = session.get(OrderFunding, order.id)
        if order.status != "reserved" or funding is None:
            raise ValueError("Reserved Phase 3-A funding required")
        from flexvpn.renewal_codes import require_code_available

        require_code_available(session, order)  # Issue #95: never pay for a used code
        base = funding.bank_base_remainder_rial
        if base == 0:
            raise ValueError("Fully wallet-funded order needs no bank attempt")
        existing = session.scalar(
            select(PaymentAttempt)
            .where(PaymentAttempt.order_id == order.id, PaymentAttempt.status.in_(LIVE))
            .with_for_update()
        )
        if existing:
            if _now(session) < existing.deadline:
                return Outcome("payment_attempt", existing.id)
        from flexvpn.orders import require_renewal_group

        require_renewal_group(
            session,
            version_id=order.product_version_id,
            subscription_id=order.target_subscription_id,
        )
        from flexvpn.paid_checkout import require_verification

        require_verification(session, order, verification)
        if existing:
            _close(session, existing, user_id, "expired", force_manual=True)
        reserve(session, order)
        return quote_attempt(session, user_id, base, order_id=order.id, avoid_amount=avoid_amount)

    result = execute_once(
        session,
        scope=f"payment.create.{user_id}",
        key=key,
        request={
            "order_id": str(order_id),
            "avoid_amount": [str(avoid_amount[0]), avoid_amount[1]] if avoid_amount else None,
        },
        effect=effect,
    )
    attempt = session.get(PaymentAttempt, result.result_id)
    assert attempt is not None
    return AttemptView.model_validate(attempt)


def _amount_ranks(session: Session, destination_id: UUID, current: datetime) -> dict[int, int]:
    """Recent exact amounts on one card: 1 = used, 2 = a prior holder may still pay late.

    The late-payer horizon ends PRIOR_PAYER_SECONDS after the holder's deadline, as in the
    matcher's ``_claimants``; "used" counts quotes created within PRIOR_PAYER_SECONDS.
    """
    horizon = timedelta(seconds=PRIOR_PAYER_SECONDS)
    longest = session.scalar(select(func.max(PaymentPolicyVersion.window_seconds))) or 0
    ranks: dict[int, int] = {}
    for amount, risky, created_at, deadline in session.execute(
        select(
            PaymentAttempt.expected_amount_rial,
            unpaid_engaged(),
            PaymentAttempt.created_at,
            PaymentAttempt.deadline,
        ).where(
            PaymentAttempt.destination_id == destination_id,
            PaymentAttempt.created_at >= current - horizon - timedelta(seconds=longest),
        )
    ):
        if risky and current < deadline + horizon:
            rank = 2
        elif created_at >= current - horizon:
            rank = 1
        else:
            continue
        ranks[amount] = max(ranks.get(amount, 0), rank)
    return ranks


def quote_attempt(
    session: Session,
    user_id: UUID,
    base: int,
    *,
    order_id: UUID | None = None,
    topup_id: UUID | None = None,
    avoid_amount: tuple[UUID, int] | None = None,
) -> Outcome:
    """Reserve one unique exact amount on an eligible destination for an order or a top-up.

    Orders and top-ups share one reservation space, so attempts whose windows overlap never
    quote the same exact amount on a destination; an amount becomes reusable exactly at its
    previous deadline. Among free offsets (never above the 1,500-toman ceiling) unused amounts
    rank first, then used ones, then amounts a prior unpaid holder may still pay; one of the
    cheapest of the best rank is drawn at random. Caller holds the pipeline lock.
    """
    policy = session.scalar(select(PaymentPolicyVersion).where(PaymentPolicyVersion.is_current))
    if policy is None:
        raise PaymentUnavailable("Payment policy is not configured")
    # Only card destinations are quoted to customers; existing attempts on legacy account/IBAN
    # destinations keep settling and matching through their own destination_id.
    destinations = session.execute(
        select(BankDestination, Bank)
        .join(Bank)
        .where(
            BankDestination.is_active,
            BankDestination.payment_eligible,
            BankDestination.kind == "card",
            Bank.is_active,
        )
        .order_by(BankDestination.priority, BankDestination.id)
        .with_for_update(read=True)
    ).all()
    if not destinations:
        raise PaymentUnavailable("No active card destination is configured")
    from flexvpn.sms_config import policy as sms_policy

    assisted = sms_policy(session).verification_mode == "SMS_ASSISTED"
    ready: set[UUID] = set()
    if assisted:
        ready = {
            destination_id
            for destination_id, readiness in destination_readiness(
                session, [destination.id for destination, _ in destinations]
            ).items()
            if readiness.ready
        }
        # #42: cards with a complete SMS route first, the admin's priority order within each
        # group. A card without a route is a last resort, announced to the customer as manual.
        destinations = sorted(destinations, key=lambda row: row[0].id not in ready)
    current = _now(session)
    # Policies stored before the ceiling existed are capped here, never above it.
    ceiling = min(policy.max_uplift_rial, MAX_UPLIFT_RIAL)
    for destination, bank in destinations:
        release_expired_amounts(session, destination.id)
        held = set(
            session.scalars(
                select(AmountReservation.exact_amount_rial).where(
                    AmountReservation.destination_id == destination.id,
                    AmountReservation.status == "held",
                )
            )
        )
        ranks = _amount_ranks(session, destination.id, current)
        buckets: dict[int, list[int]] = {0: [], 1: [], 2: []}
        for uplift in range(policy.initial_uplift_rial, ceiling + 1, policy.step_rial):
            amount = base + uplift
            if amount in held or (avoid_amount is not None and avoid_amount[1] == amount):
                continue
            if amount > 2**63 - 1:
                raise ValueError("Payable amount exceeds integer rial storage")
            bucket = buckets[ranks.get(amount, 0)]
            if len(bucket) < QUOTE_SPREAD:
                bucket.append(uplift)
            if len(buckets[0]) >= QUOTE_SPREAD:
                break
        for rank in (0, 1, 2):
            choices = buckets[rank]
            while choices:
                uplift = QUOTE_RANDOM.choice(choices)
                choices.remove(uplift)
                try:
                    with session.begin_nested():
                        attempt = PaymentAttempt(
                            order_id=order_id,
                            topup_id=topup_id,
                            destination_id=destination.id,
                            policy_version_id=policy.id,
                            bank_name=bank.name,
                            bank_icon_asset_id=bank.icon_asset_id,
                            destination_kind=destination.kind,
                            base_remainder_rial=base,
                            uplift_rial=uplift,
                            expected_amount_rial=base + uplift,
                            public_token=secrets.token_urlsafe(32),
                            created_at=current,
                            deadline=current + timedelta(seconds=policy.window_seconds),
                        )
                        session.add(attempt)
                        session.flush()
                        session.add(
                            AmountReservation(
                                attempt_id=attempt.id,
                                destination_id=destination.id,
                                exact_amount_rial=base + uplift,
                            )
                        )
                        session.flush()
                        _event(
                            session,
                            user_id,
                            AuditAction.ATTEMPT_CREATED,
                            AuditTarget.ATTEMPT,
                            attempt.id,
                        )
                    if assisted and destination.id not in ready:
                        _alert_no_sms_route(session, destination.id)
                    return Outcome("payment_attempt", attempt.id)
                except IntegrityError as exc:
                    if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) != (
                        "uq_reservation_held_amount"
                    ):
                        raise
    _alert_exhausted(session, policy.id)
    raise PaymentUnavailable("Exact payment amounts are temporarily unavailable")


def _alert_exhausted(session: Session, policy_id: UUID) -> None:
    """Tell payment admins, at most hourly, in its own short transaction: the customer's
    transaction rolls back with the unavailable quote."""
    from flexvpn.outbox import enqueue

    try:
        with Session(session.get_bind().engine) as alert, alert.begin():
            hour = alert.scalar(select(func.to_char(func.clock_timestamp(), "YYYYMMDDHH24")))
            key = f"payment.amounts_exhausted.{hour}"
            if alert.scalar(select(OutboxEvent.id).where(OutboxEvent.deduplication_key == key)):
                return
            enqueue(
                alert,
                event_type="payment.amounts_exhausted",
                aggregate_type="payment_operations",
                aggregate_id=policy_id,
                payload={},
                deduplication_key=key,
            )
    except IntegrityError:
        pass  # a concurrent quote already raised this hour's alert


def _alert_no_sms_route(session: Session, destination_id: UUID) -> None:
    """Tell payment admins, at most hourly, that a checkout went to a card without an SMS route.
    Rides the customer's committed quote; a concurrent quote's alert this hour wins quietly."""
    from flexvpn.outbox import enqueue

    hour = session.scalar(select(func.to_char(func.clock_timestamp(), "YYYYMMDDHH24")))
    key = f"payment.no_sms_route.{hour}"
    if session.scalar(select(OutboxEvent.id).where(OutboxEvent.deduplication_key == key)):
        return
    try:
        with session.begin_nested():
            enqueue(
                session,
                event_type="payment.no_sms_route",
                aggregate_type="bank_destination",
                aggregate_id=destination_id,
                payload={},
                deduplication_key=key,
            )
    except IntegrityError:
        pass


def attempt_purpose(session: Session, attempt: PaymentAttempt) -> tuple[str, str]:
    """(purpose, short Persian title) shown on the payment page; never service details."""
    if attempt.topup_id is not None:
        return "topup", "شارژ کیف پول"
    order = session.get(ServiceOrder, attempt.order_id)
    assert order is not None
    from flexvpn.models import GiftConfirmation, Product

    plan = session.scalar(select(Product.name).where(Product.id == order.product_id)) or ""
    gift = session.get(GiftConfirmation, order.id) is not None
    if gift or order.purchaser_user_id != order.beneficiary_user_id:
        return "gift", f"هدیه — {plan}" if plan else "هدیه"
    if order.kind == "renewal":
        return "renewal", f"تمدید — {plan}" if plan else "تمدید سرویس"
    return "purchase", f"خرید — {plan}" if plan else "خرید سرویس"


def read_checkout(
    session: Session, actor: VerifiedCustomerPrincipal, token: str, files: FileService
) -> CheckoutView:
    attempt = _owned(session, actor, token)
    destination = session.get(BankDestination, attempt.destination_id)
    assert destination is not None
    details = read_transfer_details(files, destination.details_file_id)
    order = session.get(ServiceOrder, attempt.order_id) if attempt.order_id else None
    topup = session.get(WalletTopup, attempt.topup_id) if attempt.topup_id else None
    # Settled target / still open for this payment, for an order or a wallet top-up alike.
    settled = (order is not None and order.status == "paid") or (
        topup is not None and topup.status == "credited"
    )
    target_open = (order is not None and order.status == "reserved") or (
        topup is not None and topup.status == "pending"
    )
    now = _now(session)
    review = session.scalar(select(PaymentReview).where(PaymentReview.attempt_id == attempt.id))
    decision = review.decision if review else None
    review_final = decision is not None
    # A receipt sent inside the normal window stays under review after the deadline; the
    # customer is never told "expired, pay again" (double-payment risk) or offered a late claim.
    in_review = attempt.evidence_submitted_at is not None and not review_final
    expired = not in_review and (
        attempt.status == "expired" or (attempt.status in LIVE and now >= attempt.deadline)
    )
    status = (
        "accepted"
        if settled and attempt.status == "accepted"
        else "rejected"
        if decision == "REJECT"
        else "cash_credited"
        if decision == "CASH_CREDIT"
        else "expired"
        if expired
        else (
            "accepted"
            if settled
            else "cancelled"
            if not target_open
            else "evidence_submitted"
            if in_review
            else attempt.status
        )
    )
    purpose, title = attempt_purpose(session, attempt)
    policy = session.get(PaymentPolicyVersion, attempt.policy_version_id)
    assert policy is not None
    whole, fraction = divmod(attempt.expected_amount_rial, 10)
    toman = str(whole) + (f".{fraction}" if fraction else "")
    return CheckoutView(
        public_token=attempt.public_token,
        status=status,
        purpose=purpose,
        title=title,
        # Spec §4 visible reason: the customer reason, never an internal-only note.
        rejection_reason=review.customer_visible_reason() if review else None,
        late_claimed=session.scalar(
            select(LatePaymentClaim.id).where(LatePaymentClaim.attempt_id == attempt.id)
        )
        is not None,
        bank_name=attempt.bank_name,
        bank_icon_asset_id=attempt.bank_icon_asset_id,
        destination_kind=attempt.destination_kind,
        recipient_name=details.recipient_name,
        destination_copy_value=details.number.get_secret_value(),
        payable_amount_rial=attempt.expected_amount_rial,
        payable_amount_toman=None if fraction else whole,
        exact_amount_toman=toman,
        rial_copy_value=str(attempt.expected_amount_rial),
        toman_copy_value=toman,
        deadline=attempt.deadline,
        server_now=now,
        normal_receipt_allowed=not expired
        and now < attempt.deadline
        and not review_final
        and attempt.status in LIVE
        and target_open,
        late_payment_applicable=expired
        and not review_final
        and now < attempt.deadline + timedelta(seconds=(policy.late_window_seconds)),
        manual_verification=status in {"awaiting_evidence", "evidence_submitted"}
        and needs_manual_review(session, attempt.destination_id),
    )


def expire_attempt(
    session: Session, actor: VerifiedCustomerPrincipal, token: str, *, key: str
) -> AttemptView:
    require_transaction(session)
    attempt = _owned(session, actor, token, lock=True)

    def effect() -> Outcome:
        _close(session, attempt, actor.user_id, "expired")
        return Outcome("payment_attempt", attempt.id)

    execute_once(
        session,
        scope=f"payment.expire.{actor.user_id}",
        key=key,
        request={"token": token},
        effect=effect,
    )
    return AttemptView.model_validate(attempt)


def create_late_claim(
    session: Session, actor: VerifiedCustomerPrincipal, token: str, *, key: str
) -> LateClaimView:
    require_transaction(session)
    attempt = _owned(session, actor, token, lock=True)

    def effect() -> Outcome:
        if (
            session.scalar(
                select(PaymentReview.decision).where(PaymentReview.attempt_id == attempt.id)
            )
            is not None
        ):
            raise ValueError("Review is finalized; contact payment support")
        if attempt.evidence_submitted_at is not None:
            # Closing here would cut the timely receipt's SMS grace short.
            raise ValueError("Timely receipt is under review; contact payment support")
        if attempt.status in LIVE and _now(session) >= attempt.deadline:
            _close(session, attempt, actor.user_id, "expired", force_manual=True)
        if attempt.status != "expired":
            raise ValueError("Late payment requires an expired attempt")
        claim = session.scalar(
            select(LatePaymentClaim).where(LatePaymentClaim.attempt_id == attempt.id)
        )
        policy = session.get(PaymentPolicyVersion, attempt.policy_version_id)
        assert policy is not None
        if _now(session) >= attempt.deadline + timedelta(seconds=policy.late_window_seconds):
            raise ValueError("Late-payment window has ended; contact payment support")
        if claim is None:
            claim = LatePaymentClaim(attempt_id=attempt.id, claimant_user_id=actor.user_id)
            session.add(claim)
            session.flush()
            _event(
                session,
                actor.user_id,
                AuditAction.LATE_CLAIM_CREATED,
                AuditTarget.LATE_CLAIM,
                claim.id,
            )
        return Outcome("late_payment_claim", claim.id)

    result = execute_once(
        session,
        scope=f"payment.late.{actor.user_id}",
        key=key,
        request={"token": token},
        effect=effect,
    )
    return LateClaimView.model_validate(session.get(LatePaymentClaim, result.result_id))


def _receipt_context(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    token: str,
    submission_type: str,
    *,
    lock: bool = False,
) -> tuple[PaymentAttempt, PaymentPolicyVersion, LatePaymentClaim | None]:
    attempt = _owned(session, actor, token, lock=lock)
    policy = session.get(PaymentPolicyVersion, attempt.policy_version_id)
    assert policy is not None
    claim = None
    if (
        session.scalar(select(PaymentReview.decision).where(PaymentReview.attempt_id == attempt.id))
        is not None
    ):
        raise ValueError("Review is finalized; contact payment support")
    if submission_type == "normal":
        if attempt.status == "expired" or _now(session) >= attempt.deadline:
            raise NormalWindowExpired()
        order = session.get(ServiceOrder, attempt.order_id) if attempt.order_id else None
        topup = session.get(WalletTopup, attempt.topup_id) if attempt.topup_id else None
        target_open = (order is not None and order.status == "reserved") or (
            topup is not None and topup.status == "pending"
        )
        if attempt.status not in LIVE or not target_open:
            raise ValueError("Attempt is not open for normal evidence")
    elif submission_type == "late":
        if _now(session) >= attempt.deadline + timedelta(seconds=policy.late_window_seconds):
            raise ValueError("Late-payment window has ended; contact payment support")
        claim = session.scalar(
            select(LatePaymentClaim).where(LatePaymentClaim.attempt_id == attempt.id)
        )
        if attempt.status != "expired" or claim is None:
            raise ValueError("Separate late-payment claim required before late receipt")
    else:
        raise ValueError("Invalid receipt submission type")
    return attempt, policy, claim


def _content_matches(content: bytes, content_type: str) -> bool:
    return (content_type == "image/png" and content.startswith(b"\x89PNG\r\n\x1a\n")) or (
        content_type == "image/jpeg" and content.startswith(b"\xff\xd8\xff")
    )


def submit_receipt(
    engine: Engine,
    files: FileService,
    actor: VerifiedCustomerPrincipal,
    token: str,
    *,
    key: str,
    source: BinaryIO,
    content_type: str,
    submission_type: str = "normal",
) -> ReceiptView:
    """Authorize, validate bounded bytes, stage privately, then register atomically.

    Same-key replay returns existing evidence even after expiry. Concurrent staging
    or a crash can leave an unreferenced private file, as in Phase 2 storage; it
    cannot duplicate receipt evidence or mutate financial state. No file ID from
    customer input is accepted, and no storage key/path is returned.
    """
    scope = f"payment.receipt.{actor.user_id}"
    with Session(engine) as session, session.begin():
        attempt = _owned(session, actor, token)
        policy = session.get(PaymentPolicyVersion, attempt.policy_version_id)
        assert policy is not None
        maximum = policy.receipt_max_bytes
        # A policy version published before 2026-11-01 may still list PDF: new uploads are
        # images only, for every entry point (payment page, late receipt, bot).
        allowed_types = tuple(
            kind for kind in policy.receipt_content_types if kind in UPLOAD_RECEIPT_TYPES
        )
    content = source.read(maximum + 1)
    if not 0 < len(content) <= maximum or content_type not in allowed_types:
        raise ValueError("Receipt file size or type is not permitted")
    if not _content_matches(content, content_type):
        raise ValueError("Receipt content does not match declared type")
    request = {
        "token": token,
        "submission_type": submission_type,
        "content_type": content_type,
        "byte_size": len(content),
        "checksum": hashlib.sha256(content).hexdigest(),
    }
    with Session(engine) as session, session.begin():
        _owned(session, actor, token)
        record = session.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.scope == scope, IdempotencyRecord.key == key
            )
        )
        if record:
            if record.fingerprint != fingerprint(request):
                raise IdempotencyConflict("Key was used for a different logical request")
            if record.status == "completed":
                return ReceiptView.model_validate(session.get(PaymentReceipt, record.result_id))
        _receipt_context(session, actor, token, submission_type)
    file_id = files.store(io.BytesIO(content), content_type=content_type)
    with Session(engine) as session, session.begin():
        require_customer(session, actor)

        def effect() -> Outcome:
            attempt, _, claim = _receipt_context(session, actor, token, submission_type, lock=True)
            receipt = PaymentReceipt(
                attempt_id=attempt.id,
                uploader_user_id=actor.user_id,
                file_id=file_id,
                submission_type=submission_type,
                late_claim_id=claim.id if claim else None,
                content_type=content_type,
                byte_size=len(content),
                checksum_sha256=hashlib.sha256(content).hexdigest(),
            )
            session.add(receipt)
            session.flush()
            if submission_type == "normal" and attempt.status == "awaiting_evidence":
                attempt.status, attempt.evidence_submitted_at = "evidence_submitted", _now(session)
            _event(
                session,
                actor.user_id,
                AuditAction.RECEIPT_SUBMITTED,
                AuditTarget.RECEIPT,
                receipt.id,
            )
            from flexvpn.outbox import enqueue

            enqueue(
                session,
                event_type="payment.reevaluate",
                aggregate_type="payment_attempt",
                aggregate_id=attempt.id,
                payload={"attempt_id": str(attempt.id)},
                deduplication_key=f"receipt.reevaluate.{receipt.id}",
            )
            return Outcome("payment_receipt", receipt.id)

        result = execute_once(session, scope=scope, key=key, request=request, effect=effect)
        return ReceiptView.model_validate(session.get(PaymentReceipt, result.result_id))


def prepare_new_purchase(
    session: Session, actor: VerifiedCustomerPrincipal, token: str, *, key: str
) -> UUID:
    """Persist the replacement quote before the external provider verification."""
    from flexvpn.orders import OrderInput, OrderKind, create_order

    require_transaction(session)
    require_customer(session, actor)
    original = _owned(session, actor, token)
    if _now(session) < original.deadline or original.status not in (*LIVE, "expired"):
        raise ValueError("New purchase from an expired checkout required")
    if original.order_id is None:
        raise ValueError("A top-up is paid again from the wallet screen")
    old_order = session.get(ServiceOrder, original.order_id)
    assert old_order is not None
    return create_order(
        session,
        actor,
        key=f"new-purchase.{original.id}.{key}",
        data=OrderInput(
            product_id=old_order.product_id,
            beneficiary_user_id=old_order.beneficiary_user_id,
            kind=OrderKind(old_order.kind),
            target_subscription_id=old_order.target_subscription_id,
        ),
    ).id


def new_purchase(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    token: str,
    *,
    key: str,
    verification: "VerifiedAvailability | None" = None,
) -> AttemptView:
    """Start a fresh current-price order immediately after the original normal deadline.

    The previous order/claim/evidence remains historical; no old wallet hold is stolen.
    Capacity exhaustion is explicit, never a reused exact amount for this action.
    """
    from flexvpn.orders import FundingMode, reserve_funding
    from flexvpn.sms_config import pipeline_lock

    require_transaction(session)
    require_customer(session, actor)
    pipeline_lock(session)
    original = _owned(session, actor, token)

    def effect() -> Outcome:
        if _now(session) < original.deadline or original.status not in (*LIVE, "expired"):
            raise ValueError("New purchase from an expired checkout required")
        fresh_order_id = prepare_new_purchase(session, actor, token, key=key)
        reserve_funding(
            session,
            actor,
            fresh_order_id,
            key=f"new-funding.{fresh_order_id}",
            mode=FundingMode.CASH,
            use_wallet=False,
            verification=verification,
        )
        view = create_attempt(
            session,
            actor,
            fresh_order_id,
            key=f"new-attempt.{fresh_order_id}",
            avoid_amount=(original.destination_id, original.expected_amount_rial),
            verification=verification,
        )
        fresh = session.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
        )
        assert fresh is not None
        return Outcome("payment_attempt", fresh.id)

    outcome = execute_once(
        session,
        scope=f"payment.new.{actor.user_id}",
        key=key,
        request={"token": token},
        effect=effect,
    )
    return AttemptView.model_validate(session.get(PaymentAttempt, outcome.result_id))
