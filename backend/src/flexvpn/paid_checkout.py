"""Fresh provider verification outside the caller-owned financial transaction.

The async entry points serve the bot and API event loops: every database transaction (which
may wait on the payment pipeline lock) runs in a worker thread that owns its session, and
provider I/O is awaited on the loop with no transaction open.
"""

import asyncio
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    IdempotencyRecord,
    OrderProviderSelection,
    Product,
    ProductProviderMapping,
    ProviderBinding,
    ProviderConnection,
    ProviderGroup,
    ProviderSaleHealth,
    ProvisioningProfile,
    ServiceOrder,
    Subscription,
)
from flexvpn.provider_compatibility import require_writable, version_scope
from flexvpn.providers.base import ProviderError, ProviderErrorCode
from flexvpn.provisioning import AdapterFactory, runtime_adapter, same_panel
from flexvpn.xui_service import is_xui_ref

if TYPE_CHECKING:
    from flexvpn.orders import ExpectedFunding, FundingMode, OrderView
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
        # Issue #78 Operation A: a frozen selection keeps the address it was made with; it still
        # matches when that address is a verified earlier address of the SAME panel.
        not same_panel(session, connection, frozen.endpoint)
        if field == "endpoint"
        else getattr(frozen, field) != value
        for field, value in asdict(result).items()
    ):
        raise SelectionChanged()
    if frozen is None and _connections_schema(session) and not connection.new_services:
        # Issue #78 Operation B: new checkouts (purchases, gifts) only on the connection taking
        # new services; a legacy service is never renewed. Already frozen orders are decided by
        # paid fulfillment (cutover review), never silently moved.
        if order.target_subscription_id is not None:
            from flexvpn.orders import LegacyRenewalClosed

            raise LegacyRenewalClosed()
        raise SelectionChanged()
    if order.target_subscription_id is not None:
        target = session.get(Subscription, order.target_subscription_id, populate_existing=True)
        if target is None or target.provider_group_id != group.id:
            from flexvpn.orders import RenewalGroupUnavailable

            raise RenewalGroupUnavailable()
    return result


def _connections_schema(session: Session) -> bool:
    """True once 0041 (Issue #78) is applied. Checkout also runs on a database still at an older
    revision while it is upgraded (release gate); such a schema has one enabled master and no
    legacy connection, so there is nothing to refuse. Never cached: it must see the upgrade."""
    return bool(
        session.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = "
                "to_regclass('provider_connections') AND attname = 'new_services' "
                "AND NOT attisdropped)"
            )
        )
    )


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
    started_at = datetime.now(UTC)

    def owned_product() -> tuple[UUID, UUID | None]:
        with Session(engine) as session, session.begin():
            user_id = require_customer(session, actor)
            order = session.get(ServiceOrder, order_id)
            if order is None or order.purchaser_user_id != user_id:
                raise LookupError("Order not found")
            return order.product_id, order.target_subscription_id

    def renewal_target(subscription_id: UUID) -> tuple[ProviderBinding, str]:
        with Session(engine) as session:
            sub = session.get(Subscription, subscription_id)
            binding = session.get(ProviderBinding, subscription_id)
            if sub is None or binding is None or sub.provider_account_id is None:
                raise ProviderError(ProviderErrorCode.NOT_FOUND)
            from flexvpn.xui_service import refund_unsettled

            if refund_unsettled(session, subscription_id):
                # Not paid for until the earlier refund is applied to the panel.
                raise ProviderError(ProviderErrorCode.CONFLICT)
            session.expunge(binding)
            return binding, sub.state

    def current_selection() -> Selection:
        with Session(engine) as session, session.begin():
            order = session.get(ServiceOrder, order_id)
            assert order is not None
            return selected(session, order)

    def unchanged(selection: Selection) -> None:
        with Session(engine) as session, session.begin():
            order = session.get(ServiceOrder, order_id)
            assert order is not None
            if selected(session, order, lock=True) != selection:
                raise SelectionChanged()

    product_id, target_id = await asyncio.to_thread(owned_product)
    renewal = target_id is not None
    try:
        selection = await asyncio.to_thread(current_selection)
    except SelectionChanged:
        await asyncio.to_thread(_sale_health, engine, product_id, started_at, healthy=False)
        raise
    # The read transaction and its connection are closed before any provider I/O.
    try:
        if is_xui_ref(selection.secret_ref):
            # X-UI: the recorded inbound (id + identity) still exists and sells (one request).
            from flexvpn.xui_service import verify_destination

            if target_id is None:
                await verify_destination(
                    selection.endpoint, selection.secret_ref, selection.group_external_id
                )
            else:
                # A renewal is paid for only while its own client can really be renewed.
                from flexvpn.xui_service import verify_renewal_target

                binding, state = await asyncio.to_thread(renewal_target, target_id)
                await verify_renewal_target(
                    selection.endpoint, selection.secret_ref, binding, state
                )
        else:
            await _pasarguard_ready(engine, selection, factory, renewal)
    except ProviderError:
        await asyncio.to_thread(_sale_health, engine, product_id, started_at, healthy=False)
        raise ProviderUnavailable() from None
    try:
        await asyncio.to_thread(unchanged, selection)
    except SelectionChanged:
        await asyncio.to_thread(_sale_health, engine, product_id, started_at, healthy=False)
        raise
    if datetime.now(UTC) > started_at + timedelta(seconds=120):
        raise VerificationExpired()
    await asyncio.to_thread(_sale_health, engine, product_id, started_at, healthy=True)
    return VerifiedAvailability(selection, started_at)


async def _pasarguard_ready(
    engine: Engine, selection: Selection, factory: AdapterFactory, renewal: bool
) -> None:
    adapter = factory(selection.endpoint, selection.secret_ref)
    # Issue #83: the reported version is metadata and never closes a sale; a missing
    # `system.read` scope neither. Only a real recorded failure of the write this order
    # needs, on this connection (for a create: panel-wide or this plan version), closes this
    # plan's sale before any money is taken; the group's other plans keep selling.
    try:
        await adapter.health()
    except ProviderError as error:
        if error.code != ProviderErrorCode.PERMISSION_DENIED:
            raise
    await asyncio.to_thread(
        partial(require_writable, scope=version_scope(selection.product_version_id)),
        engine,
        selection.provider_connection_id,
        "modify" if renewal else "create",
    )
    group = await adapter.read_group(selection.group_external_id)
    if group.external_id != selection.group_external_id or not group.enabled:
        raise ProviderError(ProviderErrorCode.CONFLICT)


def _sale_health(engine: Engine, product_id: UUID, checked_at: datetime, *, healthy: bool) -> None:
    """Commit one outage/recovery intent outside the rejected financial transaction."""
    from flexvpn.outbox import enqueue

    with Session(engine) as session, session.begin():
        session.get(Product, product_id, with_for_update=True)
        state = session.get(ProviderSaleHealth, product_id)
        if state is not None and state.checked_at >= checked_at:
            return
        if state is None:
            state = ProviderSaleHealth(product_id=product_id, checked_at=checked_at)
            session.add(state)
        state.checked_at = checked_at
        payload: dict[str, str | int | bool | None] = {
            "product_id": str(product_id),
            "audience": "owner_or_service_provider_managers",
            "permission_any": "subscriptions.manage,providers.manage",
        }
        if not healthy and state.incident_id is None:
            event = enqueue(
                session,
                event_type="provider.presale_unavailable",
                aggregate_type="product",
                aggregate_id=product_id,
                payload=payload,
            )
            state.incident_id = event.id
        elif healthy and state.incident_id is not None:
            enqueue(
                session,
                event_type="provider.presale_resolved",
                aggregate_type="product",
                aggregate_id=product_id,
                payload={**payload, "incident_id": str(state.incident_id)},
                deduplication_key=f"provider.presale_resolved:{state.incident_id}",
            )
            state.incident_id = None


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
    def replay() -> list[T]:
        with Session(engine) as session, session.begin():
            require_customer(session, actor)
            completed = session.scalar(
                select(IdempotencyRecord.id).where(
                    IdempotencyRecord.scope == scope,
                    IdempotencyRecord.key == key,
                    IdempotencyRecord.status == "completed",
                )
            )
            if completed is None:
                return []
            # The domain still checks the original request fingerprint and ownership.
            return [effect(session, None)]

    def apply(evidence: VerifiedAvailability) -> T:
        with Session(engine) as session, session.begin():
            return effect(session, evidence)

    def product() -> UUID:
        with Session(engine) as session:
            order = session.get(ServiceOrder, order_id)
            assert order is not None
            return order.product_id

    replayed = await asyncio.to_thread(replay)
    if replayed:
        return replayed[0]
    for _ in range(3):
        try:
            evidence = await verify(engine, actor, order_id, factory)
            return await asyncio.to_thread(apply, evidence)
        except VerificationExpired:
            # Roll back every local effect before another network request.
            continue
        except SelectionChanged:
            product_id = await asyncio.to_thread(product)
            await asyncio.to_thread(
                _sale_health, engine, product_id, datetime.now(UTC), healthy=False
            )
            raise
    raise VerificationExpired()


async def fund_order(
    engine: Engine,
    actor: VerifiedCustomerPrincipal,
    order_id: UUID,
    *,
    key: str,
    mode: "FundingMode",
    use_wallet: bool = True,
    expected: "ExpectedFunding | None" = None,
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
            expected=expected,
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

    def prepare() -> "AttemptView | UUID":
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
            return payments.prepare_new_purchase(session, actor, token, key=key)

    prepared = await asyncio.to_thread(prepare)
    if not isinstance(prepared, UUID):
        return prepared
    order_id = prepared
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
