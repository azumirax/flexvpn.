"""Fresh provider verification outside the caller-owned financial transaction."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    IdempotencyRecord,
    OrderProviderSelection,
    ProductProviderMapping,
    ProviderConnection,
    ProviderGroup,
    ProvisioningProfile,
    ServiceOrder,
    Subscription,
)
from flexvpn.providers.base import ProviderError, ProviderErrorCode
from flexvpn.provisioning import AdapterFactory, runtime_adapter

if TYPE_CHECKING:
    from flexvpn.orders import FundingMode, OrderView
    from flexvpn.payments import AttemptView


class ProviderUnavailable(ValueError):
    code = "provider_unavailable"

    def __init__(self) -> None:
        super().__init__("این سرویس فعلاً آماده خرید نیست. لطفاً کمی بعد دوباره تلاش کن.")


class VerificationExpired(ProviderUnavailable):
    pass


class SelectionChanged(ProviderUnavailable):
    """Frozen fulfillment configuration can no longer be used safely."""


@dataclass(frozen=True)
class Selection:
    order_id: UUID
    product_version_id: UUID
    mapping_id: UUID
    profile_id: UUID
    provider_group_id: UUID
    provider_connection_id: UUID
    endpoint: str
    group_external_id: str
    secret_ref: str


@dataclass(frozen=True)
class VerifiedAvailability:
    """Internal evidence from verify(); never deserialize from customer input."""

    selection: Selection
    verified_at: datetime


def selected(session: Session, order: ServiceOrder, *, lock: bool = False) -> Selection:
    query = (
        select(ProductProviderMapping, ProvisioningProfile, ProviderGroup, ProviderConnection)
        .join(ProvisioningProfile, ProvisioningProfile.id == ProductProviderMapping.profile_id)
        .join(ProviderGroup, ProviderGroup.id == ProductProviderMapping.provider_group_id)
        .join(ProviderConnection, ProviderConnection.id == ProviderGroup.provider_connection_id)
        .where(
            ProductProviderMapping.product_version_id == order.product_version_id,
            ProductProviderMapping.enabled.is_(True),
            ProvisioningProfile.enabled.is_(True),
            ProvisioningProfile.provider_group_id == ProviderGroup.id,
            ProvisioningProfile.provider_connection_id == ProviderConnection.id,
            ProviderGroup.enabled.is_(True),
            ProviderConnection.enabled.is_(True),
            ProviderGroup.verified_origin == ProviderConnection.endpoint,
            ProviderGroup.verified_at.is_not(None),
        )
        .execution_options(populate_existing=True)
    )
    if lock:
        query = query.with_for_update()
    row = session.execute(query).one_or_none()
    if row is None:
        raise SelectionChanged()
    mapping, profile, group, connection = row
    result = Selection(
        order.id,
        order.product_version_id,
        mapping.id,
        profile.id,
        group.id,
        connection.id,
        connection.endpoint,
        group.external_id,
        connection.secret_ref,
    )
    frozen = session.get(OrderProviderSelection, order.id)
    if frozen is not None and any(
        getattr(frozen, field) != value for field, value in asdict(result).items()
    ):
        raise SelectionChanged()
    if order.target_subscription_id is not None:
        target = session.get(Subscription, order.target_subscription_id, populate_existing=True)
        if target is None or target.provider_group_id != group.id:
            from flexvpn.orders import RenewalGroupUnavailable

            raise RenewalGroupUnavailable()
    return result


def require_verification(
    session: Session, order: ServiceOrder, evidence: VerifiedAvailability | None
) -> None:
    if not isinstance(evidence, VerifiedAvailability):
        raise ProviderUnavailable()
    if session.get(OrderProviderSelection, order.id) is None:
        raise ProviderUnavailable()
    actual = selected(session, order, lock=True)
    current = session.scalar(select(func.clock_timestamp()))
    assert current is not None
    if evidence.selection != actual:
        raise ProviderUnavailable()
    if evidence.verified_at.tzinfo is None or not (
        evidence.verified_at <= current <= evidence.verified_at + timedelta(seconds=120)
    ):
        raise VerificationExpired()


def freeze_selection(session: Session, order: ServiceOrder) -> None:
    selection = selected(session, order, lock=True)
    group = session.get(ProviderGroup, selection.provider_group_id)
    assert group is not None and group.verified_at is not None
    session.add(OrderProviderSelection(**asdict(selection), verified_at=group.verified_at))
    session.flush()


async def verify(
    engine: Engine,
    actor: VerifiedCustomerPrincipal,
    order_id: UUID,
    factory: AdapterFactory = runtime_adapter,
) -> VerifiedAvailability:
    with Session(engine) as session, session.begin():
        user_id = require_customer(session, actor)
        order = session.get(ServiceOrder, order_id)
        if order is None or order.purchaser_user_id != user_id:
            raise LookupError("Order not found")
        selection = selected(session, order)
    # The read transaction and its connection are closed before any provider I/O.
    adapter = factory(selection.endpoint, selection.secret_ref)
    started_at = datetime.now(UTC)
    try:
        await adapter.health()
        group = await adapter.read_group(selection.group_external_id)
        if group.external_id != selection.group_external_id or not group.enabled:
            raise ProviderError(ProviderErrorCode.CONFLICT)
    except ProviderError:
        raise ProviderUnavailable() from None
    return VerifiedAvailability(selection, started_at)


async def _financial_action[T](
    engine: Engine,
    actor: VerifiedCustomerPrincipal,
    order_id: UUID,
    *,
    scope: str,
    key: str,
    effect: Callable[[Session, VerifiedAvailability | None], T],
    factory: AdapterFactory,
) -> T:
    with Session(engine) as session, session.begin():
        require_customer(session, actor)
        completed = session.scalar(
            select(IdempotencyRecord.id).where(
                IdempotencyRecord.scope == scope,
                IdempotencyRecord.key == key,
                IdempotencyRecord.status == "completed",
            )
        )
        if completed is not None:
            # The domain still checks the original request fingerprint and ownership.
            return effect(session, None)
    for _ in range(3):
        evidence = await verify(engine, actor, order_id, factory)
        try:
            with Session(engine) as session, session.begin():
                return effect(session, evidence)
        except VerificationExpired:
            # Roll back every local effect before another network request.
            continue
    raise VerificationExpired()


async def fund_order(
    engine: Engine,
    actor: VerifiedCustomerPrincipal,
    order_id: UUID,
    *,
    key: str,
    mode: "FundingMode",
    use_wallet: bool = True,
    factory: AdapterFactory = runtime_adapter,
) -> "OrderView":
    from flexvpn import orders
    from flexvpn.payment_settlement import settle_wallet_order

    def effect(session: Session, evidence: VerifiedAvailability | None) -> "OrderView":
        view = orders.reserve_funding(
            session,
            actor,
            order_id,
            key=key,
            mode=mode,
            use_wallet=use_wallet,
            verification=evidence,
        )
        assert view.funding is not None
        if view.funding.bank_base_remainder_rial == 0:
            settle_wallet_order(session, actor, order_id, key=key, verification=evidence)
        return orders.read_order(session, actor, order_id)

    return await _financial_action(
        engine,
        actor,
        order_id,
        scope=f"order.fund.{actor.user_id}",
        key=key,
        effect=effect,
        factory=factory,
    )


async def create_bank_attempt(
    engine: Engine,
    actor: VerifiedCustomerPrincipal,
    order_id: UUID,
    *,
    key: str,
    factory: AdapterFactory = runtime_adapter,
) -> "AttemptView":
    from flexvpn.payments import create_attempt

    return await _financial_action(
        engine,
        actor,
        order_id,
        scope=f"payment.create.{actor.user_id}",
        key=key,
        effect=lambda session, evidence: create_attempt(
            session, actor, order_id, key=key, verification=evidence
        ),
        factory=factory,
    )


async def new_bank_purchase(
    engine: Engine,
    actor: VerifiedCustomerPrincipal,
    token: str,
    *,
    key: str,
    factory: AdapterFactory = runtime_adapter,
) -> "AttemptView":
    from flexvpn import payments

    scope = f"payment.new.{actor.user_id}"
    with Session(engine) as session, session.begin():
        require_customer(session, actor)
        if (
            session.scalar(
                select(IdempotencyRecord.id).where(
                    IdempotencyRecord.scope == scope,
                    IdempotencyRecord.key == key,
                    IdempotencyRecord.status == "completed",
                )
            )
            is not None
        ):
            return payments.new_purchase(session, actor, token, key=key)
        order_id = payments.prepare_new_purchase(session, actor, token, key=key)
    return await _financial_action(
        engine,
        actor,
        order_id,
        scope=scope,
        key=key,
        effect=lambda session, evidence: payments.new_purchase(
            session, actor, token, key=key, verification=evidence
        ),
        factory=factory,
    )
