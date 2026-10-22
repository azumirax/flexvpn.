"""Customer wallet top-up, cash transfers, history and account summary (Phase 6).

Top-ups reuse the existing payment attempt, receipt, review, SMS matching and settlement
pipeline; transfers are one balanced cash journal between two verified customers. Every
amount is an integer rial read from posted ledger rows. Caller owns the transaction.
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AdminActor, require_admin_permission
from flexvpn.audit import (
    AuditAction,
    AuditTarget,
    record_admin_action,
    record_payment_action,
)
from flexvpn.customer_controls import (
    WalletConfiguration,
    latest_configuration,
    require_membership,
)
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.ledger import LineInput, create_entry, post_entry, require_transaction, reverse_entry
from flexvpn.models import (
    AcceptedPayment,
    CustomerBlock,
    CustomerControlEvent,
    JournalEntry,
    JournalLine,
    OrderSettlement,
    PaymentAttempt,
    PaymentReview,
    ReferralRelationship,
    ServiceOrder,
    Subscription,
    SubscriptionRestriction,
    TelegramIdentity,
    User,
    WalletAccount,
    WalletHold,
    WalletTopup,
    WalletTransfer,
)
from flexvpn.outbox import enqueue
from flexvpn.sms_config import now, pipeline_lock
from flexvpn.wallet import lock_wallets, spendable

# Open (unpaid) top-up requests per customer (owner decision P6-7).
MAX_PENDING_TOPUPS = 3
# A request never opened for payment holds no amount and no reservation; it lapses after this.
UNPAID_TOPUP_LIFETIME = timedelta(hours=1)
TRANSFER_WINDOW = timedelta(hours=24)


class WalletFeatureUnavailable(ValueError):
    """The owner has not enabled this wallet feature."""


class TransferLimit(ValueError):
    """Amount outside the configured bounds or the daily transfer limit was reached."""


def wallet_configuration(session: Session) -> tuple[UUID | None, WalletConfiguration]:
    row = latest_configuration(session, "wallet")
    if row is None:
        return None, WalletConfiguration()
    return row.id, WalletConfiguration.model_validate(row.settings)


# ---------------------------------------------------------------- top-up


@dataclass(frozen=True)
class TopupView:
    id: UUID
    amount_rial: int
    bonus_rial: int
    bonus_rate_bps: int
    status: str
    created_at: datetime
    # Latest attempt state for the customer: None (not started), awaiting_evidence, ...
    payment_state: str | None


def _topup_view(session: Session, topup: WalletTopup) -> TopupView:
    attempt = session.scalar(
        select(PaymentAttempt)
        .where(PaymentAttempt.topup_id == topup.id)
        .order_by(PaymentAttempt.created_at.desc())
        .limit(1)
    )
    state = None
    if attempt is not None:
        decision = session.scalar(
            select(PaymentReview.decision).where(PaymentReview.attempt_id == attempt.id)
        )
        state = (
            "rejected"
            if decision == "REJECT"
            else "in_review"
            if attempt.evidence_submitted_at is not None and decision is None
            else attempt.status
        )
    return TopupView(
        topup.id,
        topup.amount_rial,
        topup.bonus_rial,
        topup.bonus_rate_bps,
        topup.status,
        topup.created_at,
        state,
    )


def topup_quote(session: Session, amount_rial: int) -> tuple[int, int]:
    """(bonus_rate_bps, bonus_rial) the current settings would freeze for this amount."""
    _, config = wallet_configuration(session)
    _validate_topup(config, amount_rial)
    return config.bonus_for(amount_rial)


def _validate_topup(config: WalletConfiguration, amount_rial: int) -> None:
    if not config.topup_enabled:
        raise WalletFeatureUnavailable("Wallet top-up is disabled")
    assert config.topup_min_rial is not None and config.topup_max_rial is not None
    if (
        type(amount_rial) is not int
        or amount_rial % 10
        or not config.topup_min_rial <= amount_rial <= config.topup_max_rial
    ):
        raise TransferLimit("Top-up amount outside the allowed range")


def create_topup(
    session: Session, actor: VerifiedCustomerPrincipal, *, key: str, amount_rial: int
) -> TopupView:
    require_transaction(session)
    user_id = require_customer(session, actor)
    require_membership(session, user_id)

    def effect() -> Outcome:
        pipeline_lock(session)
        session.execute(select(User.id).where(User.id == user_id).with_for_update())
        config_id, config = wallet_configuration(session)
        _validate_topup(config, amount_rial)
        assert config_id is not None
        pending = session.scalar(
            select(func.count())
            .select_from(WalletTopup)
            .where(WalletTopup.user_id == user_id, WalletTopup.status == "pending")
        )
        if (pending or 0) >= MAX_PENDING_TOPUPS:
            raise PermissionError("Too many open top-up requests")
        rate, bonus = config.bonus_for(amount_rial)
        topup = WalletTopup(
            user_id=user_id,
            amount_rial=amount_rial,
            configuration_id=config_id,
            bonus_rate_bps=rate,
            bonus_rial=bonus,
            bonus_expiry_days=config.bonus_expiry_days if bonus else None,
        )
        session.add(topup)
        session.flush()
        record_payment_action(
            session,
            actor_user_id=user_id,
            action=AuditAction.TOPUP_CREATED,
            target_type=AuditTarget.WALLET_TOPUP,
            target_id=topup.id,
        )
        return Outcome("wallet_topup", topup.id)

    result = execute_once(
        session,
        scope=f"wallet.topup.{user_id}",
        key=key,
        request={"amount_rial": amount_rial},
        effect=effect,
    )
    topup = session.get(WalletTopup, result.result_id)
    assert topup is not None
    return _topup_view(session, topup)


def _owned_topup(
    session: Session, user_id: UUID, topup_id: UUID, *, lock: bool = False
) -> WalletTopup:
    query = select(WalletTopup).where(WalletTopup.id == topup_id, WalletTopup.user_id == user_id)
    if lock:
        query = query.with_for_update()
    topup = session.scalar(query.execution_options(populate_existing=True))
    if topup is None:
        raise LookupError("Top-up not found")
    return topup


def read_topup(session: Session, actor: VerifiedCustomerPrincipal, topup_id: UUID) -> TopupView:
    return _topup_view(session, _owned_topup(session, require_customer(session, actor), topup_id))


def recent_topups(
    session: Session, actor: VerifiedCustomerPrincipal, *, limit: int = 5
) -> list[TopupView]:
    user_id = require_customer(session, actor)
    return [
        _topup_view(session, topup)
        for topup in session.scalars(
            select(WalletTopup)
            .where(WalletTopup.user_id == user_id)
            .order_by(WalletTopup.created_at.desc())
            .limit(limit)
        )
    ]


def topup_attempt_key(session: Session, actor: VerifiedCustomerPrincipal, topup_id: UUID) -> str:
    """One key per attempt generation: double taps replay, an expired window gets a new one."""
    user_id = require_customer(session, actor)
    _owned_topup(session, user_id, topup_id)
    at = now(session)
    closed = sum(
        1
        for attempt in session.scalars(
            select(PaymentAttempt).where(PaymentAttempt.topup_id == topup_id)
        )
        if attempt.status in {"expired", "cancelled"}
        or (
            attempt.status == "awaiting_evidence"
            and attempt.evidence_submitted_at is None
            and attempt.deadline <= at
        )
    )
    return f"topup-attempt:{topup_id}:{closed}"


def create_topup_attempt(
    session: Session, actor: VerifiedCustomerPrincipal, topup_id: UUID, *, key: str
) -> UUID:
    """Quote (or replay) the live exact-amount attempt for a pending top-up; returns its id."""
    from flexvpn.payments import LIVE, _close, quote_attempt

    require_transaction(session)
    user_id = require_customer(session, actor)
    require_membership(session, user_id)

    def effect() -> Outcome:
        pipeline_lock(session)
        topup = _owned_topup(session, user_id, topup_id, lock=True)
        if topup.status != "pending":
            raise ValueError("Only a pending top-up can be paid")
        existing = session.scalar(
            select(PaymentAttempt)
            .where(PaymentAttempt.topup_id == topup.id, PaymentAttempt.status.in_(LIVE))
            .with_for_update()
        )
        if existing:
            if now(session) < existing.deadline or existing.evidence_submitted_at is not None:
                # A timely receipt stays in review; never quote a second payment beside it.
                return Outcome("payment_attempt", existing.id)
            _close(session, existing, user_id, "expired", force_manual=True)
        return quote_attempt(session, user_id, topup.amount_rial, topup_id=topup.id)

    return execute_once(
        session,
        scope=f"payment.topup.{user_id}",
        key=key,
        request={"topup_id": str(topup_id)},
        effect=effect,
    ).result_id


def cancel_topup(
    session: Session, actor: VerifiedCustomerPrincipal, topup_id: UUID, *, key: str
) -> TopupView:
    """Withdraw an unpaid request; a submitted receipt keeps it open for review."""
    from flexvpn.payments import close_topup_attempts

    require_transaction(session)
    user_id = require_customer(session, actor)

    def effect() -> Outcome:
        pipeline_lock(session)
        topup = _owned_topup(session, user_id, topup_id, lock=True)
        if topup.status == "cancelled":
            return Outcome("wallet_topup", topup.id)
        if topup.status != "pending":
            raise ValueError("Only a pending top-up can be cancelled")
        if session.scalar(
            select(PaymentAttempt.id)
            .outerjoin(PaymentReview, PaymentReview.attempt_id == PaymentAttempt.id)
            .where(
                PaymentAttempt.topup_id == topup.id,
                PaymentAttempt.evidence_submitted_at.is_not(None),
                PaymentReview.decision.is_(None),
            )
            .limit(1)
        ):
            raise ValueError("A submitted receipt is under review")
        close_topup_attempts(session, topup.id, user_id)
        topup.status, topup.closed_at = "cancelled", now(session)
        session.flush()
        record_payment_action(
            session,
            actor_user_id=user_id,
            action=AuditAction.TOPUP_CANCELLED,
            target_type=AuditTarget.WALLET_TOPUP,
            target_id=topup.id,
        )
        return Outcome("wallet_topup", topup.id)

    execute_once(
        session,
        scope=f"wallet.topup.cancel.{user_id}",
        key=key,
        request={"topup_id": str(topup_id)},
        effect=effect,
    )
    return read_topup(session, actor, topup_id)


def expire_abandoned_topups(session: Session, *, limit: int = 200) -> int:
    """Close pending top-ups that nothing can still pay, so they stop counting toward P6-7.

    A request stays open while an attempt is live, any review is undecided, any receipt lacks
    a decided review (reviews are created asynchronously) or a late claim is still possible.
    After the late window no receipt can be submitted for any of its attempts, so closing
    removes no payment path (later money follows the order rule: support + wallet credit).
    """
    from flexvpn.models import PaymentPolicyVersion, PaymentReceipt
    from flexvpn.payment_settlement import lock_topup
    from flexvpn.payments import LIVE

    require_transaction(session)
    pipeline_lock(session)
    current = now(session)
    live = (
        select(PaymentAttempt.id)
        .where(PaymentAttempt.topup_id == WalletTopup.id, PaymentAttempt.status.in_(LIVE))
        .exists()
    )
    undecided = (
        select(PaymentReview.id)
        .join(PaymentAttempt, PaymentAttempt.id == PaymentReview.attempt_id)
        .where(PaymentAttempt.topup_id == WalletTopup.id, PaymentReview.decision.is_(None))
        .exists()
    )
    # No request closes before UNPAID_TOPUP_LIFETIME; a short payment policy only delays it.
    candidates = list(
        session.scalars(
            select(WalletTopup.id)
            .where(
                WalletTopup.status == "pending",
                WalletTopup.created_at <= current - UNPAID_TOPUP_LIFETIME,
                ~live,
                ~undecided,
            )
            .order_by(WalletTopup.created_at)
            .limit(limit)
        )
    )
    closed = 0
    # The pipeline lock is held from the query on, so its live/undecided filters stay true.
    for topup_id in candidates:
        topup = lock_topup(session, topup_id)
        ids = list(
            session.scalars(select(PaymentAttempt.id).where(PaymentAttempt.topup_id == topup.id))
        )
        if ids:
            decided = set(
                session.scalars(
                    select(PaymentReview.attempt_id).where(
                        PaymentReview.attempt_id.in_(ids), PaymentReview.decision.is_not(None)
                    )
                )
            )
            receipts = session.scalars(
                select(PaymentReceipt.attempt_id).where(PaymentReceipt.attempt_id.in_(ids))
            )
            if any(attempt_id not in decided for attempt_id in receipts):
                continue
            windows = session.execute(
                select(PaymentAttempt.deadline, PaymentPolicyVersion.late_window_seconds)
                .join(
                    PaymentPolicyVersion,
                    PaymentPolicyVersion.id == PaymentAttempt.policy_version_id,
                )
                .where(PaymentAttempt.id.in_(ids))
            ).all()
            horizon = max(deadline + timedelta(seconds=late) for deadline, late in windows)
        else:
            horizon = topup.created_at + UNPAID_TOPUP_LIFETIME
        if current < horizon:
            continue
        topup.status, topup.closed_at = "expired", current
        session.flush()
        closed += 1
    return closed


# ---------------------------------------------------------------- transfers


@dataclass(frozen=True)
class TransferRecipient:
    user_id: UUID
    telegram_id: int
    username: str | None


@dataclass(frozen=True)
class TransferView:
    id: UUID
    amount_rial: int
    recipient_telegram_id: int
    recipient_username: str | None
    created_at: datetime


def _transfer_config(session: Session) -> tuple[UUID, WalletConfiguration]:
    config_id, config = wallet_configuration(session)
    if config_id is None or not config.transfer_enabled:
        raise WalletFeatureUnavailable("Wallet transfer is disabled")
    return config_id, config


def resolve_transfer_recipient(
    session: Session, actor: VerifiedCustomerPrincipal, telegram_id: int
) -> TransferRecipient:
    """Exact numeric Telegram ID of another active, unblocked customer; failures are generic."""
    sender = require_customer(session, actor)
    _transfer_config(session)
    if type(telegram_id) is not int or not 0 < telegram_id < 2**63:
        raise LookupError("Recipient unavailable")
    identity = session.scalar(
        select(TelegramIdentity).where(TelegramIdentity.telegram_id == telegram_id)
    )
    if identity is None or identity.user_id == sender:
        raise LookupError("Recipient unavailable")
    try:
        require_customer(session, VerifiedCustomerPrincipal(identity.user_id))
    except PermissionError:
        raise LookupError("Recipient unavailable") from None
    if session.scalar(
        select(CustomerBlock.blocked).where(CustomerBlock.user_id == identity.user_id)
    ):
        raise LookupError("Recipient unavailable")
    return TransferRecipient(identity.user_id, identity.telegram_id, identity.username)


def transfer_allowance(session: Session, actor: VerifiedCustomerPrincipal) -> dict[str, int]:
    """Bounds and what remains of today's (rolling 24 h) allowance for the sender."""
    user_id = require_customer(session, actor)
    _, config = _transfer_config(session)
    assert config.transfer_min_rial and config.transfer_max_rial and config.transfer_daily_count
    count, total = _recent_transfers(session, user_id)
    return {
        "min_rial": config.transfer_min_rial,
        "max_rial": config.transfer_max_rial,
        "remaining_count": max(0, config.transfer_daily_count - count),
        "remaining_rial": (
            max(0, config.transfer_daily_max_rial - total) if config.transfer_daily_max_rial else -1
        ),
    }


def _recent_transfers(session: Session, user_id: UUID) -> tuple[int, int]:
    count, total = session.execute(
        select(func.count(), func.coalesce(func.sum(WalletTransfer.amount_rial), 0)).where(
            WalletTransfer.sender_user_id == user_id,
            WalletTransfer.created_at > now(session) - TRANSFER_WINDOW,
        )
    ).one()
    return int(count), int(total)


def create_transfer(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    *,
    key: str,
    recipient_telegram_id: int,
    amount_rial: int,
) -> TransferView:
    """Move available CASH only; promotional credit is never transferable (spec §3)."""
    require_transaction(session)
    sender = require_customer(session, actor)
    require_membership(session, sender)

    def effect() -> Outcome:
        pipeline_lock(session)
        config_id, config = _transfer_config(session)
        assert config.transfer_min_rial and config.transfer_max_rial and config.transfer_daily_count
        if (
            type(amount_rial) is not int
            or amount_rial % 10
            or not config.transfer_min_rial <= amount_rial <= config.transfer_max_rial
        ):
            raise TransferLimit("Transfer amount outside the allowed range")
        recipient = resolve_transfer_recipient(session, actor, recipient_telegram_id)
        # Users first, then wallets, both in ascending order: concurrent mutual transfers
        # cannot deadlock, and a stale balance snapshot fails on the wallet revision fence.
        for user in sorted((sender, recipient.user_id)):
            session.execute(select(User.id).where(User.id == user).with_for_update())
        count, total = _recent_transfers(session, sender)
        if count >= config.transfer_daily_count or (
            config.transfer_daily_max_rial is not None
            and total + amount_rial > config.transfer_daily_max_rial
        ):
            raise TransferLimit("Daily transfer limit reached")
        wallets = {
            (w.user_id, w.source): w
            for user in sorted((sender, recipient.user_id))
            for w in lock_wallets(session, user)
        }
        source, target = wallets[(sender, "cash")], wallets[(recipient.user_id, "cash")]
        if spendable(session, source) < amount_rial:
            raise ValueError("Insufficient cash balance")
        transfer_id = uuid4()
        entry = create_entry(
            session,
            description="Customer cash wallet transfer",
            business_reference=f"transfer.{transfer_id}",
            lines=[
                LineInput(account_id=source.account_id, side="debit", amount_rials=amount_rial),
                LineInput(account_id=target.account_id, side="credit", amount_rials=amount_rial),
            ],
        )
        post_entry(session, entry.id)
        transfer = WalletTransfer(
            id=transfer_id,
            sender_user_id=sender,
            recipient_user_id=recipient.user_id,
            amount_rial=amount_rial,
            configuration_id=config_id,
            journal_entry_id=entry.id,
        )
        session.add(transfer)
        session.flush()
        record_payment_action(
            session,
            actor_user_id=sender,
            action=AuditAction.TRANSFER_CREATED,
            target_type=AuditTarget.WALLET_TRANSFER,
            target_id=transfer.id,
        )
        enqueue(
            session,
            event_type="customer.transfer_received",
            aggregate_type="wallet_transfer",
            aggregate_id=transfer.id,
            payload={"transfer_id": str(transfer.id)},
            deduplication_key=f"customer.transfer_received.{transfer.id}",
        )
        return Outcome("wallet_transfer", transfer.id)

    result = execute_once(
        session,
        scope=f"wallet.transfer.{sender}",
        key=key,
        request={"recipient": recipient_telegram_id, "amount_rial": amount_rial},
        effect=effect,
    )
    transfer = session.get(WalletTransfer, result.result_id)
    assert transfer is not None
    identity = session.scalar(
        select(TelegramIdentity).where(TelegramIdentity.user_id == transfer.recipient_user_id)
    )
    assert identity is not None
    return TransferView(
        transfer.id,
        transfer.amount_rial,
        identity.telegram_id,
        identity.username,
        transfer.created_at,
    )


def reverse_transfer(
    session: Session, actor: AdminActor, transfer_id: UUID, *, key: str, reason: str
) -> UUID:
    """Audited administrative reversal; refused when the recipient no longer holds the cash.

    The reversal never creates a negative balance or debt (the posting guard enforces it).
    """
    require_admin_permission(session, actor, PermissionCode.WALLET_ADMIN_ADJUST)
    if not reason.strip() or len(reason) > 1000:
        raise ValueError("Reason is required")

    def effect() -> Outcome:
        pipeline_lock(session)
        transfer = session.get(WalletTransfer, transfer_id, with_for_update=True)
        if transfer is None:
            raise LookupError("Transfer not found")
        if transfer.reversed_at is not None:
            raise ValueError("Transfer already reversed")
        for user in sorted((transfer.sender_user_id, transfer.recipient_user_id)):
            lock_wallets(session, user)
        recipient_cash = session.scalar(
            select(WalletAccount).where(
                WalletAccount.user_id == transfer.recipient_user_id,
                WalletAccount.source == "cash",
            )
        )
        assert recipient_cash is not None
        if spendable(session, recipient_cash) < transfer.amount_rial:
            raise ValueError("Recipient no longer holds the transferred cash")
        try:
            with session.begin_nested():
                reversal = reverse_entry(
                    session,
                    transfer.journal_entry_id,
                    description="Administrative reversal of a customer transfer",
                    business_reference=f"transfer.reversal.{transfer.id}",
                )
        except DBAPIError:
            raise ValueError("Recipient no longer holds the transferred cash") from None
        transfer.reversed_at = now(session)
        transfer.reversal_entry_id = reversal.id
        transfer.reversal_admin_id = actor.admin_id
        transfer.reversal_reason = reason.strip()
        event = CustomerControlEvent(
            user_id=transfer.sender_user_id,
            actor_admin_id=actor.admin_id,
            action="transfer_reversal",
            reason=reason.strip(),
            details={
                "transfer_id": str(transfer.id),
                "amount_rial": transfer.amount_rial,
                "recipient_user_id": str(transfer.recipient_user_id),
                "journal_entry_id": str(reversal.id),
            },
        )
        session.add(event)
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.CUSTOMER_CONTROLLED,
            target_type=AuditTarget.CUSTOMER_CONTROL,
            target_id=event.id,
        )
        return Outcome("wallet_transfer", transfer.id)

    return execute_once(
        session,
        scope=f"wallet.transfer.reverse.{actor.admin_id}",
        key=key,
        request={"transfer_id": str(transfer_id), "reason": reason.strip()},
        effect=effect,
    ).result_id


# ---------------------------------------------------------------- history and summary

HISTORY_LABELS = (
    ("order.settle.", "پرداخت سفارش"),
    ("review.cash.", "واریز بانکی به کیف پول"),
    ("sms.reconcile.", "واریز بانکی به کیف پول"),
    ("topup.settle.", "شارژ کیف پول"),
    ("topup.bonus.", "پاداش شارژ"),
    ("referral.commission.", "پورسانت زیرمجموعه"),
    ("refund.payout.", "بازپرداخت بانکی"),
    ("refund.", "بازپرداخت"),
    ("transfer.reversal.", "برگشت انتقال توسط پشتیبانی"),
    ("transfer.", "انتقال کیف پول"),
)
DESCRIPTION_LABELS = {
    "Authorized wallet credit": "اعتبار از طرف پشتیبانی",
    "Authorized cash availability zeroing": "اصلاح موجودی توسط پشتیبانی",
    "Promotional availability adjustment": "انقضا یا اصلاح اعتبار هدیه",
}


@dataclass(frozen=True)
class HistoryItem:
    at: datetime
    source: str  # cash | promotional
    signed_rial: int  # positive = credit to the customer
    label: str


def history(
    session: Session, actor: VerifiedCustomerPrincipal, *, limit: int = 10, offset: int = 0
) -> tuple[list[HistoryItem], bool]:
    """Posted wallet movements, newest first; (items, more pages exist)."""
    user_id = require_customer(session, actor)
    if not 1 <= limit <= 50 or offset < 0:
        raise ValueError("Bounded page required")
    rows = session.execute(
        select(JournalEntry, JournalLine, WalletAccount.source)
        .join(JournalLine, JournalLine.entry_id == JournalEntry.id)
        .join(WalletAccount, WalletAccount.account_id == JournalLine.account_id)
        .where(WalletAccount.user_id == user_id, JournalEntry.status == "posted")
        .order_by(JournalEntry.posted_at.desc(), JournalLine.id)
        .offset(offset)
        .limit(limit + 1)
    ).all()
    items = []
    for entry, line, source in rows[:limit]:
        reference = entry.business_reference or ""
        label = next(
            (text for prefix, text in HISTORY_LABELS if reference.startswith(prefix)),
            DESCRIPTION_LABELS.get(entry.description, "تراکنش کیف پول"),
        )
        if reference.startswith("transfer.") and not reference.startswith("transfer.reversal."):
            label = "انتقال به کاربر دیگر" if line.side == "debit" else "دریافت از کاربر دیگر"
        signed = line.amount_rials if line.side == "credit" else -line.amount_rials
        assert entry.posted_at is not None
        items.append(HistoryItem(entry.posted_at, source, signed, label))
    return items, len(rows) > limit


def held_cash(session: Session, actor: VerifiedCustomerPrincipal) -> int:
    user_id = require_customer(session, actor)
    return int(
        session.scalar(
            select(func.coalesce(func.sum(WalletHold.amount_rial), 0)).where(
                WalletHold.user_id == user_id, WalletHold.status == "active"
            )
        )
        or 0
    )


@dataclass(frozen=True)
class AccountSummary:
    telegram_id: int
    username: str | None
    joined_at: datetime
    total_purchase_rial: int
    subscriptions_created: int
    transactions: int
    referrals: int
    active_services: int
    awaiting_first_connection: int


def account_summary(session: Session, actor: VerifiedCustomerPrincipal) -> AccountSummary:
    """Historical totals and current active services kept distinct (spec §8.1)."""
    user_id = require_customer(session, actor)
    identity = session.scalar(select(TelegramIdentity).where(TelegramIdentity.user_id == user_id))
    user = session.get(User, user_id)
    assert identity is not None and user is not None
    settled = (
        select(ServiceOrder)
        .join(OrderSettlement, OrderSettlement.order_id == ServiceOrder.id)
        .where(ServiceOrder.purchaser_user_id == user_id)
        .subquery()
    )
    purchases, purchase_total = session.execute(
        select(func.count(), func.coalesce(func.sum(settled.c.service_amount_rial), 0))
    ).one()
    other_movements = session.scalar(
        select(func.count(func.distinct(JournalEntry.id)))
        .join(JournalLine, JournalLine.entry_id == JournalEntry.id)
        .join(WalletAccount, WalletAccount.account_id == JournalLine.account_id)
        .where(
            WalletAccount.user_id == user_id,
            JournalEntry.status == "posted",
            or_(
                JournalEntry.business_reference.is_(None),
                ~JournalEntry.business_reference.like("order.settle.%"),
            ),
        )
    )
    at = now(session)
    restricted = (
        select(SubscriptionRestriction.subscription_id)
        .where(
            SubscriptionRestriction.subscription_id == Subscription.id,
            SubscriptionRestriction.reason.in_(["REFUND_PENDING", "REFUNDED", "VOLUNTARY_DELETE"]),
        )
        .exists()
    )
    active = session.scalar(
        select(func.count())
        .select_from(Subscription)
        .where(
            Subscription.user_id == user_id,
            Subscription.state == "active",
            Subscription.expiry_at > at,
            ~restricted,
        )
    )
    holding = session.scalar(
        select(func.count())
        .select_from(Subscription)
        .where(Subscription.user_id == user_id, Subscription.state == "on_hold", ~restricted)
    )
    return AccountSummary(
        telegram_id=identity.telegram_id,
        username=identity.username,
        joined_at=user.created_at,
        total_purchase_rial=int(purchase_total),
        subscriptions_created=int(
            session.scalar(
                select(func.count())
                .select_from(Subscription)
                .where(Subscription.user_id == user_id)
            )
            or 0
        ),
        transactions=int(purchases) + int(other_movements or 0),
        referrals=int(
            session.scalar(
                select(func.count())
                .select_from(ReferralRelationship)
                .where(ReferralRelationship.referrer_id == user_id)
            )
            or 0
        ),
        active_services=int(active or 0),
        awaiting_first_connection=int(holding or 0),
    )


def successful_payments(session: Session, user_id: UUID) -> int:
    """Verified bank payments of this customer (receipts alone or rejections never count)."""
    return int(
        session.scalar(
            select(func.count())
            .select_from(AcceptedPayment)
            .where(AcceptedPayment.user_id == user_id)
        )
        or 0
    )


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()
