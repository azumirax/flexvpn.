"""Versioned discounts and provenance-preserving credit. Caller owns the transaction."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select, true, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action, record_order_action
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.ledger import LineInput, create_entry, post_entry
from flexvpn.models import (
    AcceptedPayment,
    DiscountCode,
    DiscountPolicy,
    DiscountRedemption,
    DiscountSnapshot,
    JournalEntry,
    JournalLine,
    PromotionalAdjustment,
    PromotionalAllocation,
    PromotionalGrant,
    ServiceOrder,
    WalletAccount,
    WalletHold,
)
from flexvpn.payment_settlement import accounting_account
from flexvpn.wallet import balance, lock_wallets


def now(session: Session) -> datetime:
    value = session.scalar(select(func.clock_timestamp()))
    assert isinstance(value, datetime)
    return value


def percentage(amount: int, rate_bps: int) -> int:
    """Floor toward zero to whole rials, using integer basis points (100 bps = 1%)."""
    if (
        type(amount) is not int
        or type(rate_bps) is not int
        or amount < 0
        or not 0 <= rate_bps <= 10000
    ):
        raise ValueError("Nonnegative integer rials and a bounded integer rate required")
    return amount * rate_bps // 10000


class DiscountInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    code: str = Field(pattern=r"^[A-Z0-9_-]{1,64}$")
    kind: Literal["percentage", "fixed"]
    value: int = Field(strict=True, gt=0, le=2**63 - 1)
    product_ids: list[UUID] = Field(default_factory=list, max_length=500)
    order_kind: Literal["purchase", "renewal", "both"] = "both"
    new_user_only: bool = False
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    max_total_uses: int | None = Field(default=None, strict=True, gt=0)
    max_uses_per_user: int | None = Field(default=None, strict=True, gt=0)
    enabled: bool = True

    @model_validator(mode="after")
    def valid(self) -> "DiscountInput":
        if self.kind == "percentage" and self.value > 10000:
            raise ValueError("Percentage value uses basis points, at most 10000")
        if self.starts_at and self.ends_at and self.starts_at >= self.ends_at:
            raise ValueError("Discount end must follow start")
        return self


def save_discount(
    session: Session, actor: AuthenticatedAdmin, *, key: str, data: DiscountInput
) -> UUID:
    require_admin_permission(session, actor, PermissionCode.DISCOUNTS_MANAGE)
    data = DiscountInput.model_validate(data)

    def effect() -> Outcome:
        from uuid import uuid4

        session.execute(
            insert(DiscountCode)
            .values(id=uuid4(), code=data.code)
            .on_conflict_do_nothing(index_elements=["code"])
        )
        code = session.scalar(
            select(DiscountCode).where(DiscountCode.code == data.code).with_for_update()
        )
        assert code is not None
        code.enabled = data.enabled
        code.revision += 1
        policy = DiscountPolicy(
            code_id=code.id, settings=data.model_dump(mode="json"), actor_admin_id=actor.admin_id
        )
        session.add(policy)
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.PROMOTION_CONFIGURED,
            target_type=AuditTarget.DISCOUNT_POLICY,
            target_id=policy.id,
        )
        return Outcome("discount_policy", policy.id)

    return execute_once(
        session,
        scope=f"discount.save.{actor.admin_id}",
        key=key,
        request=data.model_dump(mode="json"),
        effect=effect,
    ).result_id


def has_paid_purchase(session: Session, user_id: UUID, *, exclude: UUID | None = None) -> bool:
    return (
        session.scalar(
            select(ServiceOrder.id)
            .where(
                ServiceOrder.purchaser_user_id == user_id,
                ServiceOrder.status == "paid",
                ServiceOrder.service_amount_rial > 0,
                ServiceOrder.id != exclude if exclude else true(),
            )
            .limit(1)
        )
        is not None
    )


def discount_uses(session: Session, code_id: UUID, order: ServiceOrder) -> tuple[int, int]:
    """(all, this customer's) uses of a code: recorded redemptions plus the shares other open
    orders reserved when their payable amount was issued (status `reserved`). A share returns
    when its order is cancelled or closed; the caller holds the code row lock."""
    reserved = (
        select(ServiceOrder.purchaser_user_id)
        .join(DiscountSnapshot, DiscountSnapshot.id == ServiceOrder.discount_snapshot_id)
        .join(DiscountPolicy, DiscountPolicy.id == DiscountSnapshot.policy_id)
        .where(
            DiscountPolicy.code_id == code_id,
            ServiceOrder.status == "reserved",
            ServiceOrder.id != order.id,
        )
    )
    redeemed = select(DiscountRedemption.user_id).where(DiscountRedemption.code_id == code_id)
    users = list(session.scalars(redeemed.union_all(reserved)))
    return len(users), sum(user == order.purchaser_user_id for user in users)


def reserve_discount(session: Session, order: ServiceOrder) -> None:
    """At the order's final reservation: the code must still be valid and have room; from then
    on the share is the order's until it is paid, cancelled or closed."""
    if order.discount_snapshot_id is None:
        return
    snapshot = session.get(DiscountSnapshot, order.discount_snapshot_id)
    assert snapshot is not None
    policy = session.get(DiscountPolicy, snapshot.policy_id)
    assert policy is not None
    validate_discount(session, order, policy)


def validate_discount(
    session: Session, order: ServiceOrder, policy: DiscountPolicy
) -> DiscountInput:
    data = DiscountInput.model_validate(policy.settings)
    session.execute(
        update(DiscountCode)
        .where(DiscountCode.id == policy.code_id)
        .values(revision=DiscountCode.revision + 1)
    )
    enabled = session.scalar(select(DiscountCode.enabled).where(DiscountCode.id == policy.code_id))
    timestamp = now(session)
    if (
        not enabled
        or (data.starts_at and timestamp < data.starts_at)
        or (data.ends_at and timestamp >= data.ends_at)
    ):
        raise ValueError("Discount is unavailable")
    if data.product_ids and order.product_id not in data.product_ids:
        raise ValueError("Discount is ineligible for this plan")
    if data.order_kind not in ("both", order.kind):
        raise ValueError("Discount is ineligible for this purchase type")
    if data.new_user_only and has_paid_purchase(session, order.purchaser_user_id, exclude=order.id):
        raise ValueError("Discount requires no previous successful paid purchase or renewal")
    total, personal = discount_uses(session, policy.code_id, order)
    if (
        (data.max_total_uses is not None and total >= data.max_total_uses)
        or (data.max_uses_per_user is not None and personal >= data.max_uses_per_user)
        or (data.new_user_only and personal)  # a first-purchase code is used once
    ):
        raise ValueError("Discount usage exhausted")
    return data


def apply_discount(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    order_id: UUID,
    *,
    key: str,
    code: str | None,
) -> UUID:
    from flexvpn.orders import _owned

    user = require_customer(session, actor)

    def effect() -> Outcome:
        order = _owned(session, user, order_id, lock=True)
        if order.status != "pending":
            raise ValueError("Discount changes require an unfunded order")
        if code is not None and order.price_policy != "catalog_version":
            from flexvpn.reseller_pricing import ResellerDiscountUnavailable

            raise ResellerDiscountUnavailable()
        amount = 0
        snapshot_id = None
        if code is not None:
            policy = session.scalar(
                select(DiscountPolicy)
                .join(DiscountCode)
                .where(DiscountCode.code == code.strip().upper())
                .order_by(DiscountPolicy.created_at.desc(), DiscountPolicy.id.desc())
                .limit(1)
            )
            if policy is None:
                raise ValueError("Discount is unavailable")
            data = validate_discount(session, order, policy)
            amount = min(
                order.selling_price_rial,
                percentage(order.selling_price_rial, data.value)
                if data.kind == "percentage"
                else data.value,
            )
            snapshot = DiscountSnapshot(
                order_id=order.id,
                policy_id=policy.id,
                amount_rial=amount,
                eligibility_basis={
                    "purchaser_user_id": str(user),
                    "product_id": str(order.product_id),
                    "kind": order.kind,
                    "new_user": not has_paid_purchase(session, user),
                    "rounding": "floor_rial",
                },
            )
            session.add(snapshot)
            session.flush()
            snapshot_id = snapshot.id
        order.discount_snapshot_id = snapshot_id
        order.discount_amount_rial = amount
        order.service_amount_rial = order.selling_price_rial - amount
        session.flush()
        record_order_action(
            session, actor_user_id=user, action=AuditAction.ORDER_DISCOUNTED, order_id=order.id
        )
        return Outcome("service_order", order.id)

    return execute_once(
        session,
        scope=f"discount.apply.{user}",
        key=key,
        request={"order_id": str(order_id), "code": code},
        effect=effect,
    ).result_id


def redeem_discount(session: Session, order: ServiceOrder) -> None:
    """Records the use at settlement. Never re-validated: the share was reserved when the
    amount was issued, so a code that expired, was disabled or filled up since still holds."""
    if order.discount_snapshot_id is None:
        return
    snapshot = session.get(DiscountSnapshot, order.discount_snapshot_id)
    assert snapshot is not None
    policy = session.get(DiscountPolicy, snapshot.policy_id)
    assert policy is not None
    session.add(
        DiscountRedemption(
            order_id=order.id,
            code_id=policy.code_id,
            user_id=order.purchaser_user_id,
            snapshot_id=snapshot.id,
        )
    )
    session.flush()


def grant_remaining(session: Session, grant: PromotionalGrant) -> int:
    used = (
        session.scalar(
            select(func.coalesce(func.sum(PromotionalAllocation.amount_rial), 0))
            .join(WalletHold)
            .where(
                PromotionalAllocation.grant_id == grant.id,
                WalletHold.status.in_(["active", "consumed"]),
            )
        )
        or 0
    )
    adjusted = (
        session.scalar(
            select(func.coalesce(func.sum(PromotionalAdjustment.amount_rial), 0)).where(
                PromotionalAdjustment.grant_id == grant.id
            )
        )
        or 0
    )
    return grant.amount_rial - int(used) - int(adjusted)


def available_grants(session: Session, user_id: UUID) -> list[tuple[PromotionalGrant, int]]:
    timestamp = now(session)
    grants = session.scalars(
        select(PromotionalGrant)
        .where(
            PromotionalGrant.user_id == user_id,
            (PromotionalGrant.expires_at.is_(None)) | (PromotionalGrant.expires_at > timestamp),
        )
        .order_by(
            PromotionalGrant.expires_at.asc().nulls_last(),
            PromotionalGrant.created_at,
            PromotionalGrant.id,
        )
    )
    return [(grant, amount) for grant in grants if (amount := grant_remaining(session, grant)) > 0]


def promotional_available(session: Session, user_id: UUID) -> int:
    return sum(amount for _, amount in available_grants(session, user_id))


def allocate_promotional(session: Session, hold: WalletHold) -> None:
    remaining = hold.amount_rial
    for grant, available in available_grants(session, hold.user_id):
        amount = min(remaining, available)
        if amount:
            session.add(
                PromotionalAllocation(hold_id=hold.id, grant_id=grant.id, amount_rial=amount)
            )
            remaining -= amount
        if remaining == 0:
            break
    if remaining:
        raise ValueError("Promotional grants are unavailable")
    session.flush()


def adjust_promotional(
    session: Session,
    user_id: UUID,
    *,
    expired_only: bool,
    journal_references: list[UUID] | None = None,
) -> int:
    """Internal locked adjustment. Active order reservations survive expiry/zeroing."""
    wallets = {w.source: w for w in lock_wallets(session, user_id)}
    grants = list(
        session.scalars(
            select(PromotionalGrant)
            .where(PromotionalGrant.user_id == user_id)
            .order_by(PromotionalGrant.id)
        )
    )
    timestamp = now(session)
    amounts = [
        (g, grant_remaining(session, g))
        for g in grants
        if not expired_only or (g.expires_at is not None and g.expires_at <= timestamp)
    ]
    amounts = [(g, n) for g, n in amounts if n > 0]
    total = sum(n for _, n in amounts)
    if not total:
        return 0
    entry = create_entry(
        session,
        description="Promotional availability adjustment",
        lines=[
            LineInput(
                account_id=wallets["promotional"].account_id, side="debit", amount_rials=total
            ),
            LineInput(
                account_id=accounting_account(session, "promotions.adjustments", "expense"),
                side="credit",
                amount_rials=total,
            ),
        ],
    )
    for grant, amount in amounts:
        session.add(
            PromotionalAdjustment(
                grant_id=grant.id,
                amount_rial=amount,
                journal_entry_id=entry.id,
                reason="expiry" if expired_only else "admin_zero",
            )
        )
    session.flush()
    post_entry(session, entry.id)
    if journal_references is not None:
        journal_references.append(entry.id)
    return total


def eligible_cash(session: Session, wallet: WalletAccount) -> int:
    """Conservative lower bound: proven bank deposits minus ALL debits and active holds.

    Proven bank deposits are verified bank money credited to the cash wallet: a wallet top-up
    (`TOPUP`, its bonus excluded) or a verified cash credit (`CASH_WALLET`). Unknown, admin,
    gift, bonus and referral cash is spendable but cannot fabricate real-money attribution.
    Mirrored by the `guard_funding_cash_provenance` trigger (migration 0050).
    """
    bank = (
        session.scalar(
            select(func.coalesce(func.sum(AcceptedPayment.amount_rial), 0)).where(
                AcceptedPayment.user_id == wallet.user_id,
                AcceptedPayment.purpose.in_(("CASH_WALLET", "TOPUP")),
            )
        )
        or 0
    )
    debits = (
        session.scalar(
            select(func.coalesce(func.sum(JournalLine.amount_rials), 0))
            .join(JournalEntry)
            .where(
                JournalLine.account_id == wallet.account_id,
                JournalLine.side == "debit",
                JournalEntry.status == "posted",
            )
        )
        or 0
    )
    return max(0, int(bank) - int(debits) - balance(session, wallet).held_amount_rial)


def expire_promotional_batch(session: Session, *, limit: int = 100) -> int:
    if not 1 <= limit <= 1000:
        raise ValueError("Bounded batch required")
    # Only users with expired unadjusted availability are selected, so batches make progress.
    users = session.scalars(
        select(PromotionalGrant.user_id)
        .where(
            PromotionalGrant.expires_at <= now(session),
            func.promo_remaining(PromotionalGrant.id, True) > 0,
        )
        .distinct()
        .order_by(PromotionalGrant.user_id)
        .limit(limit)
    )
    processed = 0
    for user in users:
        if adjust_promotional(session, user, expired_only=True):
            processed += 1
            if processed >= limit:
                break
    return processed
