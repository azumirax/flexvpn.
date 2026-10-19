"""Internal pre-payment services. Caller owns commit; no customer HTTP auth is implied.

The principal must come from independently verified ingress. Return explicit safe DTOs,
never a beneficiary subscription, provider account, configuration or cost basis.
"""

from enum import StrEnum
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flexvpn.audit import AuditAction, record_order_action
from flexvpn.catalog import resolve_current_version
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer, require_verified_user
from flexvpn.ledger import require_transaction
from flexvpn.models import OrderFunding, ServiceOrder, Subscription, WalletHold
from flexvpn.wallet import lock_wallets, spendable

if TYPE_CHECKING:
    from flexvpn.gifts import ConfirmedGift
    from flexvpn.paid_checkout import VerifiedAvailability


class OrderKind(StrEnum):
    PURCHASE = "purchase"
    RENEWAL = "renewal"


class FundingMode(StrEnum):
    CASH = "cash"
    BONUS = "bonus"
    COMBINED = "combined"


class RenewalGroupUnavailable(ValueError):
    code = "renewal_group_unavailable"

    def __init__(self) -> None:
        super().__init__(
            "این طرح برای تمدید سرویس فعلی قابل استفاده نیست. "
            "لطفاً یکی از طرح‌های سازگار با همین سرویس رو انتخاب کن."
        )


def require_renewal_group(
    session: Session, *, version_id: UUID, subscription_id: UUID | None
) -> None:
    """Check the quoted version before reserving money; never select a replacement Group."""
    if subscription_id is None:
        return
    from flexvpn.models import ProductProviderMapping

    target = session.get(Subscription, subscription_id, populate_existing=True)
    mapping = session.scalar(
        select(ProductProviderMapping)
        .where(
            ProductProviderMapping.product_version_id == version_id,
            ProductProviderMapping.enabled.is_(True),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if target is None or mapping is None or mapping.provider_group_id != target.provider_group_id:
        raise RenewalGroupUnavailable()


class OrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    product_id: UUID
    beneficiary_user_id: UUID
    kind: OrderKind = OrderKind.PURCHASE
    target_subscription_id: UUID | None = None

    @model_validator(mode="after")
    def validate_target(self) -> "OrderInput":
        if (self.kind == OrderKind.RENEWAL) != (self.target_subscription_id is not None):
            raise ValueError("Only renewal requires a target subscription")
        return self


class FundingView(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)
    mode: FundingMode
    service_amount_rial: int
    cash_contribution_rial: int
    promotional_contribution_rial: int
    bank_base_remainder_rial: int


class DiscountView(BaseModel):
    model_config = ConfigDict(frozen=True)
    code: str
    kind: str
    configured_value: int
    amount_rial: int
    policy_version: UUID


class OrderView(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)
    id: UUID
    purchaser_user_id: UUID
    beneficiary_user_id: UUID
    kind: OrderKind
    target_subscription_id: UUID | None
    status: str
    product_id: UUID
    product_version_id: UUID
    traffic_bytes: int
    duration_days: int
    service_amount_rial: int
    price_policy: str = "catalog_version"
    discount: DiscountView | None = None
    discount_amount_rial: int = 0
    discount_snapshot_id: UUID | None = None
    funding: FundingView | None = None
    renewal_warning: str | None = None


def _owned(session: Session, user_id: UUID, order_id: UUID, *, lock: bool = False) -> ServiceOrder:
    query = select(ServiceOrder).where(
        ServiceOrder.id == order_id, ServiceOrder.purchaser_user_id == user_id
    )
    if lock:
        query = query.with_for_update()
    order = session.scalar(query.execution_options(populate_existing=True))
    if order is None:
        raise LookupError("Order not found")
    return order


def read_order(session: Session, actor: VerifiedCustomerPrincipal, order_id: UUID) -> OrderView:
    order = _owned(session, require_customer(session, actor), order_id)
    funding = session.get(OrderFunding, order.id)
    discount = None
    warning = None
    if order.target_subscription_id and order.purchaser_user_id == order.beneficiary_user_id:
        from flexvpn.paid_fulfillment import ON_HOLD_WARNING

        target = session.get(Subscription, order.target_subscription_id)
        if target is not None and target.state == "on_hold" and target.activation_at is None:
            warning = ON_HOLD_WARNING
    if order.discount_snapshot_id:
        from flexvpn.models import DiscountPolicy, DiscountSnapshot
        from flexvpn.promotions import DiscountInput

        snapshot = session.get(DiscountSnapshot, order.discount_snapshot_id)
        assert snapshot is not None
        policy = session.get(DiscountPolicy, snapshot.policy_id)
        assert policy is not None
        settings = DiscountInput.model_validate(policy.settings)
        discount = DiscountView(
            code=settings.code,
            kind=settings.kind,
            configured_value=settings.value,
            amount_rial=snapshot.amount_rial,
            policy_version=policy.id,
        )
    return OrderView.model_validate(order).model_copy(
        update={
            "target_subscription_id": (
                order.target_subscription_id
                if order.purchaser_user_id == order.beneficiary_user_id
                else None
            ),
            "funding": FundingView.model_validate(funding) if funding else None,
            "discount": discount,
            "renewal_warning": warning,
        }
    )


def create_order(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    *,
    key: str,
    data: OrderInput,
    confirmation: "ConfirmedGift | None" = None,
    _automatic: bool = False,
) -> OrderView:
    require_transaction(session)
    user_id = require_customer(session, actor)
    from flexvpn.customer_controls import require_membership

    if not _automatic:
        require_membership(session, user_id)
    data = OrderInput.model_validate(data)

    def effect() -> Outcome:
        from flexvpn.refunds import assert_service_available
        from flexvpn.sms_config import pipeline_lock

        pipeline_lock(session)
        if data.target_subscription_id:
            assert_service_available(session, data.target_subscription_id)
        require_verified_user(session, data.beneficiary_user_id)
        if user_id != data.beneficiary_user_id:
            from flexvpn.gifts import validate_confirmation

            validate_confirmation(
                session,
                user_id,
                data.beneficiary_user_id,
                data.target_subscription_id,
                confirmation,
            )
        elif confirmation is not None:
            raise PermissionError("Self gifts are unavailable")
        if (
            data.kind == OrderKind.RENEWAL
            and session.scalar(
                select(Subscription.id).where(
                    Subscription.id == data.target_subscription_id,
                    Subscription.user_id == data.beneficiary_user_id,
                )
            )
            is None
        ):
            raise ValueError("Renewal target must belong to the beneficiary")
        # A single catalog query selects a consistent, immutable quote at this instant.
        version = resolve_current_version(session, data.product_id)
        if version is None:
            raise ValueError("Product is unavailable")
        if data.kind == OrderKind.RENEWAL:
            require_renewal_group(
                session, version_id=version.id, subscription_id=data.target_subscription_id
            )
        from flexvpn.reseller_pricing import quote

        # Purchaser eligibility only; the frozen order price is never repriced afterwards.
        price = quote(session, user_id, version, lock=True)
        order = ServiceOrder(
            purchaser_user_id=user_id,
            beneficiary_user_id=data.beneficiary_user_id,
            kind=data.kind.value,
            target_subscription_id=data.target_subscription_id,
            product_id=version.product_id,
            product_version_id=version.id,
            traffic_bytes=version.traffic_bytes,
            duration_days=version.duration_days,
            selling_price_rial=price.price_rial,
            cost_per_gb_rial=version.cost_per_gb_rials,
            # traffic_unit_bytes is copied from the version by the database (0027 trigger).
            service_amount_rial=price.price_rial,
        )
        if price.reseller_price_id is not None:
            order.price_policy = price.policy.value
        session.add(order)
        session.flush()
        if price.reseller_price_id is not None:
            from flexvpn.models import OrderResellerQuote

            session.add(
                OrderResellerQuote(order_id=order.id, reseller_price_id=price.reseller_price_id)
            )
            session.flush()
        from flexvpn.paid_checkout import freeze_selection

        freeze_selection(session, order)
        if order.target_subscription_id:
            from flexvpn.auto_renew import bind_order_cycle

            bind_order_cycle(session, order)
        record_order_action(
            session, actor_user_id=user_id, action=AuditAction.ORDER_CREATED, order_id=order.id
        )
        if confirmation is not None:
            from flexvpn.gifts import save_confirmation

            save_confirmation(session, order, confirmation)
        return Outcome("service_order", order.id)

    result = execute_once(
        session,
        scope=f"order.create.{user_id}",
        key=key,
        request={
            **data.model_dump(mode="json"),
            **({"gift": confirmation.fingerprint()} if confirmation else {}),
        },
        effect=effect,
    )
    return read_order(session, actor, result.result_id)


def reserve_funding(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    order_id: UUID,
    *,
    key: str,
    mode: FundingMode,
    use_wallet: bool = True,
    _automatic: bool = False,
    verification: "VerifiedAvailability | None" = None,
) -> OrderView:
    require_transaction(session)
    user_id = require_customer(session, actor)
    from flexvpn.customer_controls import require_membership
    from flexvpn.promotions import allocate_promotional, eligible_cash, promotional_available

    if not _automatic:
        require_membership(session, user_id)
    mode = FundingMode(mode)
    if type(use_wallet) is not bool:
        raise TypeError("use_wallet must be boolean")

    def effect() -> Outcome:
        from flexvpn.refunds import assert_service_available
        from flexvpn.sms_config import pipeline_lock

        pipeline_lock(session)
        order = _owned(session, user_id, order_id, lock=True)
        if order.target_subscription_id:
            assert_service_available(session, order.target_subscription_id)
        if order.status != "pending":
            raise ValueError("Only an unfunded pending order can reserve funding")
        require_renewal_group(
            session,
            version_id=order.product_version_id,
            subscription_id=order.target_subscription_id,
        )
        from flexvpn.paid_checkout import require_verification

        require_verification(session, order, verification)
        is_gift = order.purchaser_user_id != order.beneficiary_user_id
        if is_gift and mode == FundingMode.BONUS:
            raise ValueError("Gifts require cash or bank funding")
        from flexvpn.inventory import reserve

        reserve(session, order)
        wallets = {w.source: w for w in lock_wallets(session, user_id)}
        remaining = order.service_amount_rial
        promotional = cash = 0
        if use_wallet and not is_gift and mode in (FundingMode.BONUS, FundingMode.COMBINED):
            promotional = min(
                remaining,
                spendable(session, wallets["promotional"]),
                promotional_available(session, user_id),
            )
            remaining -= promotional
        if use_wallet and mode in (FundingMode.CASH, FundingMode.COMBINED):
            cash = min(remaining, spendable(session, wallets["cash"]))
            remaining -= cash
        funding = OrderFunding(
            order_id=order.id,
            mode=mode.value,
            service_amount_rial=order.service_amount_rial,
            cash_contribution_rial=cash,
            promotional_contribution_rial=promotional,
            bank_base_remainder_rial=remaining,
            cash_real_money_rial=min(cash, eligible_cash(session, wallets["cash"])),
        )
        session.add(funding)
        for source, amount in (("cash", cash), ("promotional", promotional)):
            if amount:
                hold = WalletHold(
                    order_id=order.id, user_id=user_id, source=source, amount_rial=amount
                )
                session.add(hold)
                session.flush()
                if source == "promotional":
                    allocate_promotional(session, hold)
        order.status = "reserved"
        session.flush()
        record_order_action(
            session, actor_user_id=user_id, action=AuditAction.ORDER_FUNDED, order_id=order.id
        )
        return Outcome("service_order", order.id)

    result = execute_once(
        session,
        scope=f"order.fund.{user_id}",
        key=key,
        request={
            "order_id": str(order_id),
            "mode": mode.value,
            **({"use_wallet": False} if not use_wallet else {}),
        },
        effect=effect,
    )
    return read_order(session, actor, result.result_id)


def close_order(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    order_id: UUID,
    *,
    key: str,
    invalidate: bool = False,
) -> OrderView:
    """Cancel or explicitly invalidate an abandoned unpaid quote; retain all history.

    No bank timeout is assumed. A fresh quote requires a new order, never rewriting
    the frozen allocation. Consumption/settlement is deliberately not exposed.
    """
    require_transaction(session)
    user_id = require_customer(session, actor)
    if type(invalidate) is not bool:
        raise TypeError("invalidate must be boolean")
    status = "invalidated" if invalidate else "cancelled"

    def effect() -> Outcome:
        from flexvpn.sms_config import pipeline_lock

        pipeline_lock(session)
        order = _owned(session, user_id, order_id, lock=True)
        if order.status in ("cancelled", "invalidated"):
            return Outcome("service_order", order.id)
        from flexvpn.payments import close_order_attempts

        close_order_attempts(session, order.id, user_id)
        from flexvpn.inventory import release

        release(session, order.id)
        lock_wallets(session, user_id)
        now = session.scalar(select(func.clock_timestamp()))
        for hold in session.scalars(select(WalletHold).where(WalletHold.order_id == order.id)):
            if hold.status != "active":
                raise ValueError("Only unpaid active funding can be released")
            hold.status, hold.closed_at = "released", now
        order.status, order.closed_at = status, now
        session.flush()
        record_order_action(
            session,
            actor_user_id=user_id,
            action=AuditAction.ORDER_INVALIDATED if invalidate else AuditAction.ORDER_CANCELLED,
            order_id=order.id,
        )
        return Outcome("service_order", order.id)

    result = execute_once(
        session,
        scope=f"order.close.{user_id}",
        key=key,
        request={"order_id": str(order_id), "status": status},
        effect=effect,
    )
    return read_order(session, actor, result.result_id)
