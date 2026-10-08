"""One financial settlement operation. Only trusted matcher/review callers enter it.

All mutations share the caller's transaction; nested rollback also protects callers
which catch an error. No storage, provider or other external I/O is performed here.
"""

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from flexvpn.ledger import LineInput, create_entry, post_entry
from flexvpn.models import (
    AcceptedPayment,
    AmountReservation,
    JournalEntry,
    LedgerAccount,
    OrderFunding,
    OrderSettlement,
    PaymentAllocation,
    PaymentAttempt,
    PaymentReceipt,
    PaymentReceiptConsumption,
    PaymentReview,
    ServiceOrder,
    SmsEvent,
    SmsEvidenceConsumption,
    WalletHold,
)
from flexvpn.outbox import enqueue
from flexvpn.sms_config import now, pipeline_lock
from flexvpn.wallet import lock_wallets

if TYPE_CHECKING:
    from flexvpn.paid_checkout import VerifiedAvailability


def accounting_account(session: Session, code: str, classification: str) -> UUID:
    from uuid import uuid4

    session.execute(
        insert(LedgerAccount)
        .values(
            id=uuid4(),
            code=code,
            name=code,
            classification=classification,
        )
        .on_conflict_do_nothing(index_elements=["code"])
    )
    account = session.scalar(select(LedgerAccount).where(LedgerAccount.code == code))
    if account is None or account.classification != classification or not account.enabled:
        raise ValueError("Settlement account unavailable")
    return account.id


def lock_order(session: Session, order_id: UUID) -> ServiceOrder:
    pipeline_lock(session)
    order = session.scalar(
        select(ServiceOrder)
        .where(ServiceOrder.id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if order is None:
        raise LookupError("Order not found")
    return order


def _bank_payment(
    session: Session,
    order: ServiceOrder,
    attempt: PaymentAttempt,
    review: PaymentReview,
    entry: JournalEntry,
    amount: int,
    event_id: UUID | None,
    actor_id: UUID | None,
    purpose: str,
    bank_reference: str | None,
) -> AcceptedPayment:
    receipts = list(
        session.scalars(select(PaymentReceipt).where(PaymentReceipt.attempt_id == attempt.id))
    )
    if not receipts or review.decision is not None:
        raise ValueError("Open review with durable receipts required")
    if event_id:
        event = session.get(SmsEvent, event_id, with_for_update=True)
        if event is None or event.is_test or event.event_type != "sms:received":
            raise ValueError("Test/non-SMS evidence cannot fund payments")
    payment = AcceptedPayment(
        review_id=review.id,
        sms_event_id=event_id,
        destination_id=attempt.destination_id,
        user_id=order.purchaser_user_id,
        amount_rial=amount,
        purpose=purpose,
        provenance="MANUAL" if actor_id else "AUTO",
        actor_admin_id=actor_id,
        journal_entry_id=entry.id,
        bank_reference=bank_reference,
    )
    session.add(payment)
    session.flush()
    if event_id:
        session.add(SmsEvidenceConsumption(event_id=event_id, payment_id=payment.id))
    distinct_receipts = {r.checksum_sha256: r for r in receipts}
    session.add_all(
        PaymentReceiptConsumption(
            receipt_id=r.id, payment_id=payment.id, checksum_sha256=r.checksum_sha256
        )
        for r in distinct_receipts.values()
    )
    return payment


def settle_order(
    session: Session,
    order_id: UUID,
    *,
    attempt_id: UUID | None = None,
    review_id: UUID | None = None,
    event_id: UUID | None = None,
    actor_id: UUID | None = None,
    bank_reference: str | None = None,
    verification: "VerifiedAvailability | None" = None,
) -> OrderSettlement:
    with session.begin_nested():
        order = lock_order(session, order_id)
        existing = session.get(OrderSettlement, order.id)
        if existing:
            return existing
        from flexvpn.refunds import assert_service_available

        if order.target_subscription_id:
            assert_service_available(session, order.target_subscription_id)
        if order.status != "reserved":
            raise ValueError("Only reserved unpaid orders may settle")
        if attempt_id is None and order.purchaser_user_id == order.beneficiary_user_id:
            from flexvpn.models import AutoRenewAttempt
            from flexvpn.paid_checkout import require_verification

            if (
                session.scalar(
                    select(AutoRenewAttempt.id).where(AutoRenewAttempt.order_id == order.id)
                )
                is None
            ):
                require_verification(session, order, verification)
        from flexvpn.auto_renew import accept_order_cycle
        from flexvpn.inventory import consume

        accept_order_cycle(session, order)
        consume(session, order)
        funding = session.get(OrderFunding, order.id)
        assert funding is not None
        attempt = (
            session.get(PaymentAttempt, attempt_id, with_for_update=True) if attempt_id else None
        )
        review = session.get(PaymentReview, review_id, with_for_update=True) if review_id else None
        if funding.bank_base_remainder_rial:
            if (
                attempt is None
                or review is None
                or attempt.order_id != order.id
                or review.attempt_id != attempt.id
                or attempt.status not in {"awaiting_evidence", "evidence_submitted", "expired"}
            ):
                raise ValueError("Bank settlement requires original attempt and review")
        elif any((attempt_id, review_id, event_id)):
            raise ValueError("Wallet-only settlement has no bank evidence")
        wallets = lock_wallets(session, order.purchaser_user_id)
        wallet_ids = {w.source: w.account_id for w in wallets}
        holds = list(
            session.scalars(
                select(WalletHold)
                .where(WalletHold.order_id == order.id)
                .order_by(WalletHold.source)
                .with_for_update()
            )
        )
        if any(h.status != "active" for h in holds):
            raise ValueError("Frozen wallet funding is no longer available")
        lines = [
            LineInput(account_id=wallet_ids[h.source], side="debit", amount_rials=h.amount_rial)
            for h in holds
        ]
        if attempt:
            lines.append(
                LineInput(
                    account_id=accounting_account(
                        session, f"bank.{attempt.destination_id.hex}", "asset"
                    ),
                    side="debit",
                    amount_rials=attempt.expected_amount_rial,
                )
            )
            if attempt.uplift_rial:
                lines.append(
                    LineInput(
                        account_id=accounting_account(
                            session, "payments.matching_uplift", "liability"
                        ),
                        side="credit",
                        amount_rials=attempt.uplift_rial,
                    )
                )
        if order.discount_amount_rial:
            lines.append(
                LineInput(
                    account_id=accounting_account(session, "orders.discounts", "expense"),
                    side="debit",
                    amount_rials=order.discount_amount_rial,
                )
            )
        lines.append(
            LineInput(
                account_id=accounting_account(session, "orders.awaiting_fulfillment", "liability"),
                side="credit",
                amount_rials=order.selling_price_rial,
            )
        )
        entry = create_entry(
            session,
            description="Order payment awaiting fulfillment",
            lines=lines,
            business_reference=f"order.settle.{order.id}",
        )
        payment = None
        if attempt and review:
            payment = _bank_payment(
                session,
                order,
                attempt,
                review,
                entry,
                attempt.expected_amount_rial,
                event_id,
                actor_id,
                "ORDER",
                bank_reference,
            )
            session.add(
                PaymentAllocation(
                    payment_id=payment.id,
                    attempt_id=attempt.id,
                    order_id=order.id,
                    bank_base_rial=attempt.base_remainder_rial,
                    uplift_rial=attempt.uplift_rial,
                )
            )
        result = OrderSettlement(
            order_id=order.id, payment_id=payment.id if payment else None, journal_entry_id=entry.id
        )
        session.add(result)
        order.status = "paid"
        session.flush()
        for hold in holds:
            hold.status, hold.closed_at, hold.consumed_entry_id = "consumed", now(session), entry.id
        session.flush()
        post_entry(session, entry.id)
        from flexvpn.promotions import redeem_discount
        from flexvpn.referrals import commission_at_settlement

        redeem_discount(session, order)
        commission_at_settlement(session, order, funding)
        if attempt and review:
            attempt.status, attempt.closed_at = "accepted", now(session)
            session.flush()
            reservation = session.scalar(
                select(AmountReservation)
                .where(AmountReservation.attempt_id == attempt.id)
                .with_for_update()
            )
            assert reservation is not None
            if reservation.status == "held":
                reservation.status, reservation.released_at = "released", now(session)
            review.decision = "ACCEPT" if actor_id else "AUTO_ACCEPT"
            review.actor_admin_id, review.actual_amount_rial, review.decided_at = (
                actor_id,
                attempt.expected_amount_rial,
                now(session),
            )
            # An old manual attempt can pay its order only once; close any newer open attempt.
            from flexvpn.payments import close_order_attempts

            close_order_attempts(session, order.id, order.purchaser_user_id)
        enqueue(
            session,
            event_type="order.fulfillment_requested",
            aggregate_type="order",
            aggregate_id=order.id,
            payload={"order_id": str(order.id)},
            deduplication_key=f"order.fulfill.{order.id}",
        )
        from flexvpn.gifts import notify_gift

        notify_gift(session, order.id, "settled")
        session.flush()
        return result


def credit_cash(
    session: Session,
    order: ServiceOrder,
    attempt: PaymentAttempt,
    review: PaymentReview,
    *,
    amount_rial: int,
    event_id: UUID | None,
    actor_id: UUID,
    bank_reference: str | None,
) -> AcceptedPayment:
    wallets = lock_wallets(session, order.purchaser_user_id)
    cash = next(w for w in wallets if w.source == "cash")
    entry = create_entry(
        session,
        description="Manually verified bank-to-cash-wallet credit",
        business_reference=f"review.cash.{review.id}",
        lines=[
            LineInput(
                account_id=accounting_account(
                    session, f"bank.{attempt.destination_id.hex}", "asset"
                ),
                side="debit",
                amount_rials=amount_rial,
            ),
            LineInput(account_id=cash.account_id, side="credit", amount_rials=amount_rial),
        ],
    )
    payment = _bank_payment(
        session,
        order,
        attempt,
        review,
        entry,
        amount_rial,
        event_id,
        actor_id,
        "CASH_WALLET",
        bank_reference,
    )
    post_entry(session, entry.id)
    review.decision, review.actor_admin_id = "CASH_CREDIT", actor_id
    review.actual_amount_rial, review.decided_at = amount_rial, now(session)
    return payment


def settle_wallet_order(
    session: Session,
    actor: object,
    order_id: UUID,
    *,
    key: str,
    verification: "VerifiedAvailability | None" = None,
) -> UUID:
    from flexvpn.idempotency import Outcome, execute_once
    from flexvpn.identity import VerifiedCustomerPrincipal, require_customer

    if not isinstance(actor, VerifiedCustomerPrincipal):
        raise TypeError("Verified customer required")
    user = require_customer(session, actor)
    from flexvpn.customer_controls import require_membership

    require_membership(session, user)
    order = lock_order(session, order_id)
    if order.purchaser_user_id != user:
        raise LookupError("Order not found")
    funding = session.get(OrderFunding, order_id)
    if funding is None or funding.bank_base_remainder_rial:
        raise ValueError("Full wallet funding required")
    result = execute_once(
        session,
        scope=f"wallet.settle.{user}",
        key=key,
        request={"order_id": str(order_id)},
        effect=lambda: Outcome(
            "order_settlement", settle_order(session, order_id, verification=verification).order_id
        ),
    )
    return result.result_id
