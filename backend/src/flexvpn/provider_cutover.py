"""Several PasarGuard connections with one taking new services (Issue #78 R9, spec §6.4).

Operation A — the SAME panel at a new address (or with a new key): the move is accepted only
with proof that the panel is the same one (health, every used group, ownership markers of recent
accounts). The old address is recorded; bindings and frozen selections are never rewritten and
keep matching through `provisioning.same_panel`. Orders, renewals and queued work continue.

Operation B — a NEW panel: it is prepared beside the current one (its own secret slot, groups,
profiles, copied plans) and then made the connection for new services in one serialized,
audited transaction with an immutable cutover record. The previous connection becomes legacy:
link, usage and permitted management of its existing services, never renewal or auto-renew.
Nothing on either panel is created, moved or deleted by the switch. A paid order of the previous
connection that was not delivered at the cutover is held for an explicit admin decision
(`paid_fulfillment.hold_for_cutover`): one delivery on the new panel, or a manual resolution.

Keys stay in the server's secret slots; nothing here reads, returns or logs one.
"""

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_directory import ManagementError, Stale
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.models import (
    AutoRenewPreference,
    CutoverFulfillmentHold,
    OrderProviderSelection,
    PaidFulfillment,
    Product,
    ProductCategory,
    ProductCopy,
    ProductProviderMapping,
    ProductVersion,
    ProviderBinding,
    ProviderConnection,
    ProviderConnectionEndpoint,
    ProviderCutover,
    ProviderGroup,
    ProviderOperation,
    ProvisioningProfile,
    ServiceOrder,
    Subscription,
    TestGrant,
    TestOffer,
    TestOfferVersion,
)
from flexvpn.provider_config import ConnectionInput, authorize
from flexvpn.removal import RemovalPlan, check_expected, count, guarded_delete, reason_text

if TYPE_CHECKING:
    from flexvpn.provisioning import AdapterFactory

SERVICE_STATES = ("on_hold", "active", "expired", "disabled")


def _event(
    session: Session,
    actor: AuthenticatedAdmin,
    action: AuditAction,
    target: AuditTarget,
    identity: UUID,
) -> None:
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=action,
        target_type=target,
        target_id=identity,
    )


def _locked(session: Session, connection_id: UUID) -> ProviderConnection:
    connection = session.scalar(
        select(ProviderConnection)
        .where(ProviderConnection.id == connection_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if connection is None:
        raise LookupError("Provider connection not found")
    return connection


def _now(session: Session) -> datetime:
    value = session.scalar(select(func.clock_timestamp()))
    assert isinstance(value, datetime)
    return value


def manageable_services(session: Session, connection_id: UUID) -> int:
    return count(
        session,
        Subscription,
        Subscription.provider_connection_id == connection_id,
        Subscription.state.in_(SERVICE_STATES),
        Subscription.provider_account_id.is_not(None),
    )


# ------------------------------------------------------------- Operation A: same panel, moved


@dataclass(frozen=True)
class PanelProof:
    """What must be found at the new address for it to be the same panel."""

    group_ids: tuple[str, ...]
    accounts: tuple[tuple[str, str, str, str], ...]


def _proof(session: Session, connection_id: UUID) -> PanelProof:
    used_groups = set(
        session.scalars(
            select(ProviderGroup.external_id).where(
                ProviderGroup.provider_connection_id == connection_id,
                or_(
                    ProviderGroup.id.in_(select(ProvisioningProfile.provider_group_id)),
                    ProviderGroup.id.in_(select(ProductProviderMapping.provider_group_id)),
                    ProviderGroup.id.in_(select(Subscription.provider_group_id)),
                ),
            )
        )
    )
    rows = session.execute(
        select(
            Subscription.provider_account_id,
            ProviderBinding.username,
            ProviderBinding.ownership_marker,
            ProviderBinding.group_external_id,
        )
        .join(ProviderBinding, ProviderBinding.subscription_id == Subscription.id)
        .where(
            ProviderBinding.provider_connection_id == connection_id,
            ProviderBinding.operation_id.is_not(None),  # created here, not added (Issue #110)
            Subscription.provider_account_id.is_not(None),
            Subscription.state.in_(SERVICE_STATES),
        )
        .order_by(ProviderBinding.created_at.desc())
        .limit(3)
    ).all()
    accounts = tuple(
        (str(account), str(username), str(marker), str(group))
        for account, username, marker, group in rows
    )
    return PanelProof(tuple(sorted(used_groups)), accounts)


async def _prove_pasarguard(
    endpoint: str, secret_ref: str, proof: PanelProof, factory: "AdapterFactory"
) -> None:
    from flexvpn.providers.base import ProviderError, ProviderErrorCode

    adapter = factory(endpoint, secret_ref)
    try:
        await adapter.health()
        found: set[str] = set()
        offset = 0
        for _page in range(100):
            page = await adapter.list_groups(offset=offset)
            found |= {item.external_id for item in page.groups}
            offset += len(page.groups)
            if offset >= page.total or not page.groups:
                break
        if not set(proof.group_ids) <= found:
            raise ManagementError("panel_identity_unproven")
        for account, username, marker, group_id in proof.accounts:
            snapshot = await adapter.read_account(account)
            if (
                snapshot.external_id != account
                or snapshot.username != username
                or snapshot.ownership_marker != marker
                or snapshot.group_ids != (group_id,)
            ):
                raise ManagementError("panel_identity_unproven")
    except ProviderError as error:
        if error.code in (
            ProviderErrorCode.AUTH_CONFIGURATION,
            ProviderErrorCode.PERMISSION_DENIED,
            ProviderErrorCode.RATE_LIMITED,
            ProviderErrorCode.TIMEOUT,
            ProviderErrorCode.NETWORK,
            ProviderErrorCode.PROVIDER_UNAVAILABLE,
        ):
            raise
        raise ManagementError("panel_identity_unproven") from None


async def _prove_xui(endpoint: str, secret_ref: str, proof: PanelProof) -> None:
    """X-UI: every used inbound with the SAME identity (its fingerprint is keyed by the
    inbound's own server key) and recent clients with this service's ownership markers."""
    from flexvpn import xui_service
    from flexvpn.providers.base import ProviderError, ProviderErrorCode

    try:
        panel = xui_service.adapter(endpoint, secret_ref)
        found = {group.external_id for group in await xui_service.groups(panel)}
        if not set(proof.group_ids) <= found:
            raise ManagementError("panel_identity_unproven")
        for _account, username, marker, group_id in proof.accounts:
            inbound_id, fingerprint = xui_service.destination_of(group_id)
            await panel.read_owned(inbound_id, fingerprint, username, marker)
    except ProviderError as error:
        if error.code in (
            ProviderErrorCode.AUTH_CONFIGURATION,
            ProviderErrorCode.TIMEOUT,
            ProviderErrorCode.NETWORK,
            ProviderErrorCode.PROVIDER_UNAVAILABLE,
        ):
            raise
        raise ManagementError("panel_identity_unproven") from None


async def change_endpoint(
    session: Session,
    actor: AuthenticatedAdmin,
    connection_id: UUID,
    *,
    endpoint: str,
    expected_endpoint: str,
    reason: str,
    factory: "AdapterFactory",
) -> ProviderConnection:
    """Operation A. The server's slot must already carry the new address (installer), and the
    panel there must prove it is the same panel; otherwise nothing changes
    (`panel_identity_unproven`). Provider I/O happens before the row is re-locked."""
    from flexvpn.provisioning import slot_origin

    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    reason = reason_text(reason)
    connection = session.get(ProviderConnection, connection_id, populate_existing=True)
    if connection is None:
        raise LookupError("Provider connection not found")
    endpoint = ConnectionInput(
        provider_type=connection.provider_type, name="x", endpoint=endpoint, secret_ref="secret://x"
    ).endpoint
    if connection.archived_at is not None or not connection.enabled:
        raise ManagementError("connection_unavailable")
    if connection.endpoint != expected_endpoint:
        raise Stale()
    if endpoint == connection.endpoint:
        raise ManagementError("unchanged")
    if slot_origin(connection.secret_ref) != endpoint:
        raise ManagementError("slot_origin_mismatch")
    proof = _proof(session, connection_id)
    secret_ref = connection.secret_ref
    if connection.provider_type == "xui":
        await _prove_xui(endpoint, secret_ref, proof)
    else:
        await _prove_pasarguard(endpoint, secret_ref, proof, factory)
    connection = _locked(session, connection_id)
    if connection.endpoint != expected_endpoint or connection.secret_ref != secret_ref:
        raise Stale()
    previous = connection.endpoint
    recorded = session.scalar(
        select(ProviderConnectionEndpoint.id).where(
            ProviderConnectionEndpoint.connection_id == connection_id,
            ProviderConnectionEndpoint.endpoint == previous,
        )
    )
    if recorded is None:
        session.add(
            ProviderConnectionEndpoint(
                connection_id=connection_id,
                endpoint=previous,
                actor_admin_id=actor.admin_id,
                reason=reason,
            )
        )
    connection.endpoint = endpoint
    now = datetime.now(UTC)
    for group in session.scalars(
        select(ProviderGroup)
        .where(
            ProviderGroup.provider_connection_id == connection_id,
            ProviderGroup.verified_at.is_not(None),
        )
        .with_for_update()
    ):
        group.verified_origin, group.verified_at = endpoint, now
    session.flush()
    _event(
        session, actor, AuditAction.PROVIDER_ENDPOINT_CHANGED, AuditTarget.PROVIDER, connection_id
    )
    return connection


# ---------------------------------------------------------- Operation B: switch new services


def _sellable_on(session: Session, connection_id: UUID) -> int:
    from flexvpn.catalog import Availability, _configured_version

    return count(
        session,
        Product,
        Product.state == Availability.AVAILABLE,
        Product.id.in_(
            select(ProductVersion.product_id)
            .join(ProductCategory, ProductCategory.id == Product.category_id)
            .join(
                ProductProviderMapping,
                ProductProviderMapping.product_version_id == ProductVersion.id,
            )
            .join(ProviderGroup, ProviderGroup.id == ProductProviderMapping.provider_group_id)
            .where(
                ProductVersion.product_id == Product.id,
                ProductVersion.is_current.is_(True),
                ProductVersion.availability == Availability.AVAILABLE,
                ProductCategory.state == Availability.AVAILABLE,
                ProviderGroup.provider_connection_id == connection_id,
                _configured_version(),
            )
        ),
    )


def cutover_preview(
    session: Session, actor: AuthenticatedAdmin, connection_id: UUID
) -> dict[str, object]:
    """What switching new services to this connection changes; `blocker` explains a refusal."""
    from flexvpn.provisioning import slot_configured

    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    target = session.get(ProviderConnection, connection_id, populate_existing=True)
    if target is None:
        raise LookupError("Provider connection not found")
    from flexvpn.provider_config import _primary

    current = _primary(session, target.provider_type)
    counts: dict[str, int] = {"sellable_plans": _sellable_on(session, connection_id)}
    if current is not None and current.id != connection_id:
        sold = select(ProductProviderMapping.product_version_id).join(
            ProviderGroup, ProviderGroup.id == ProductProviderMapping.provider_group_id
        )
        counts |= {
            "services": manageable_services(session, current.id),
            "unpaid_orders": count(
                session,
                ServiceOrder,
                ServiceOrder.status == "pending",
                ServiceOrder.id.in_(
                    select(OrderProviderSelection.order_id).where(
                        OrderProviderSelection.provider_connection_id == current.id
                    )
                ),
            ),
            # Paid, nothing sent to the panel yet: held for review after the switch.
            "undelivered_orders": count(
                session,
                ServiceOrder,
                ServiceOrder.status == "paid",
                ServiceOrder.id.in_(
                    select(OrderProviderSelection.order_id).where(
                        OrderProviderSelection.provider_connection_id == current.id
                    )
                ),
                ~ServiceOrder.id.in_(
                    select(PaidFulfillment.order_id).where(PaidFulfillment.state == "delivered")
                ),
                ~ServiceOrder.id.in_(select(ProviderOperation.business_key)),
            ),
            "auto_renew": count(
                session,
                AutoRenewPreference,
                AutoRenewPreference.desired_enabled.is_(True),
                AutoRenewPreference.subscription_id.in_(
                    select(Subscription.id).where(Subscription.provider_connection_id == current.id)
                ),
            ),
            "renewal_plans": count(
                session,
                Product,
                Product.id.in_(
                    select(ProductVersion.product_id).where(
                        ProductVersion.is_current.is_(True),
                        ProductVersion.id.in_(
                            sold.where(ProviderGroup.provider_connection_id == current.id)
                        ),
                    )
                ),
            ),
            "test_offers": count(
                session,
                TestOffer,
                TestOffer.enabled.is_(True),
                TestOffer.id.in_(
                    select(TestOfferVersion.offer_id)
                    .join(
                        ProvisioningProfile, ProvisioningProfile.id == TestOfferVersion.profile_id
                    )
                    .where(ProvisioningProfile.provider_connection_id == current.id)
                ),
            ),
        }
    blocker = None
    if target.new_services:
        blocker = "already_primary"
    elif target.archived_at is not None or not target.enabled:
        blocker = "connection_unavailable"
    elif not slot_configured(target.secret_ref):
        blocker = "secret_slot_unconfigured"
    elif counts["sellable_plans"] == 0:
        blocker = "no_sellable_plan"
    return {
        "current_primary_id": current.id if current else None,
        "current_primary_name": current.name if current else None,
        "counts": counts,
        "blocker": blocker,
    }


def set_primary(
    session: Session,
    actor: AuthenticatedAdmin,
    connection_id: UUID,
    *,
    expected_primary_id: UUID | None,
    reason: str,
) -> UUID | None:
    """Operation B, one serialized transaction: the previous connection stops taking new
    services (legacy), this one takes them, and an immutable cutover is recorded. No account,
    binding or service on either panel is created, moved, disabled or deleted."""
    from flexvpn.provider_config import _primary
    from flexvpn.sms_config import pipeline_lock

    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    reason = reason_text(reason)
    # Serialized with checkout, matching and fulfillment decisions.
    pipeline_lock(session)
    target = _locked(session, connection_id)
    # Issue #101: one connection per provider type takes new services; switching the X-UI
    # panel never touches PasarGuard and vice versa.
    current = _primary(session, target.provider_type, lock=True)
    if (current.id if current else None) != expected_primary_id:
        raise Stale()
    preview = cutover_preview(session, actor, connection_id)
    if preview["blocker"] is not None:
        raise ManagementError(str(preview["blocker"]))
    cutover_id = None
    if current is not None:
        current.new_services = False
        session.flush()
        cutover = ProviderCutover(
            from_connection_id=current.id,
            to_connection_id=target.id,
            actor_admin_id=actor.admin_id,
            reason=reason,
        )
        session.add(cutover)
        session.flush()
        cutover_id = cutover.id
    target.new_services = True
    session.flush()
    _event(session, actor, AuditAction.PROVIDER_PRIMARY_CHANGED, AuditTarget.PROVIDER, target.id)
    return cutover_id


# ---------------------------------------------------------------- removing a connection


def connection_removal_plan(session: Session, connection_id: UUID) -> RemovalPlan:
    connection = session.get(ProviderConnection, connection_id)
    if connection is None:
        raise LookupError("Provider connection not found")
    groups = select(ProviderGroup.id).where(ProviderGroup.provider_connection_id == connection_id)
    counts = {
        "subscriptions": count(
            session, Subscription, Subscription.provider_connection_id == connection_id
        ),
        "bindings": count(
            session, ProviderBinding, ProviderBinding.provider_connection_id == connection_id
        ),
        "selections": count(
            session,
            OrderProviderSelection,
            OrderProviderSelection.provider_connection_id == connection_id,
        ),
        "test_grants": count(session, TestGrant, TestGrant.provider_connection_id == connection_id),
        "profiles": count(
            session,
            ProvisioningProfile,
            ProvisioningProfile.provider_connection_id == connection_id,
        ),
        "provider_mappings": count(
            session, ProductProviderMapping, ProductProviderMapping.provider_group_id.in_(groups)
        ),
        "panel_history": count(
            session,
            ProviderConnectionEndpoint,
            ProviderConnectionEndpoint.connection_id == connection_id,
        )
        + count(
            session,
            ProviderCutover,
            or_(
                ProviderCutover.from_connection_id == connection_id,
                ProviderCutover.to_connection_id == connection_id,
            ),
        )
        + count(
            session,
            CutoverFulfillmentHold,
            CutoverFulfillmentHold.connection_id == connection_id,
        ),
        "groups": count(
            session, ProviderGroup, ProviderGroup.provider_connection_id == connection_id
        ),
    }
    blocker = None
    if connection.new_services:
        # Also while Off: the designation moves only through Operation B (a recorded cutover),
        # never by removing its holder and letting another connection take it silently.
        blocker = "connection_primary"
    elif connection.archived_at is not None:
        blocker = "already_archived"
    used = [name for name in counts if name != "groups" and counts[name]]
    if not used:
        effects = ("no_panel_call",) + (("groups_deleted",) if counts["groups"] else ())
        return RemovalPlan("delete", counts, effects, blocker)
    services = manageable_services(session, connection_id)
    counts["manageable_services"] = services
    effects = ("history_kept", "no_panel_call") + (("management_unavailable",) if services else ())
    return RemovalPlan("archive", counts, effects, blocker)


def remove_connection(
    session: Session,
    actor: AuthenticatedAdmin,
    connection_id: UUID,
    *,
    expected_outcome: str,
    reason: str,
) -> str:
    """Never calls the panel and never touches server secrets; the owner clears a slot with the
    installer when wanted."""
    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    reason_text(reason)
    connection = _locked(session, connection_id)
    plan = connection_removal_plan(session, connection_id)
    check_expected(plan, expected_outcome)
    if plan.outcome == "archive":
        connection.enabled, connection.new_services = False, False
        connection.archived_at = _now(session)
        session.flush()
        _event(session, actor, AuditAction.PROVIDER_ARCHIVED, AuditTarget.PROVIDER, connection_id)
        return "archived"

    def drop() -> None:
        session.execute(
            delete(ProviderGroup).where(ProviderGroup.provider_connection_id == connection_id)
        )
        session.delete(connection)

    guarded_delete(session, drop)
    _event(session, actor, AuditAction.PROVIDER_DELETED, AuditTarget.PROVIDER, connection_id)
    return "deleted"


def restore_connection(
    session: Session, actor: AuthenticatedAdmin, connection_id: UUID, *, reason: str
) -> ProviderConnection:
    """An archived connection comes back enabled as legacy (never taking new services)."""
    from flexvpn.provider_config import _slot_taken

    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    reason_text(reason)
    connection = _locked(session, connection_id)
    if connection.archived_at is None:
        raise ManagementError("not_archived")
    if _slot_taken(session, connection.secret_ref, connection_id):
        raise ManagementError("secret_slot_in_use")
    connection.archived_at = None
    connection.enabled = True
    session.flush()
    _event(session, actor, AuditAction.PROVIDER_RESTORED, AuditTarget.PROVIDER, connection_id)
    return connection


def connection_view(session: Session, connection: ProviderConnection) -> dict[str, object]:
    from flexvpn.provisioning import slot_configured, slot_number, slot_origin

    origin = slot_origin(connection.secret_ref)
    state = (
        "archived"
        if connection.archived_at is not None
        else "off"
        if not connection.enabled
        else "primary"
        if connection.new_services
        else "legacy"
    )
    return {
        "id": connection.id,
        "provider_type": connection.provider_type,
        "name": connection.name,
        "endpoint": connection.endpoint,
        "enabled": connection.enabled,
        "new_services": connection.new_services,
        "archived_at": connection.archived_at,
        "state": state,
        # The slot number only: the secret reference itself never leaves the server.
        "slot": slot_number(connection.secret_ref),
        "slot_configured": slot_configured(connection.secret_ref),
        # The server slot was moved to another address (Operation A, step 1) and the panel
        # still has the old one: management actions fail until «تغییر آدرس پنل».
        "slot_origin_mismatch": origin is not None and origin != connection.endpoint,
        "services": manageable_services(session, connection.id),
        # Issue #110: detection-only addresses of this connection's subscription links.
        "subscription_bases": list(connection.subscription_bases or []),
        "created_at": connection.created_at,
        "updated_at": connection.updated_at,
    }


# ----------------------------------------------------------- cutover delivery review queue


def list_holds(
    session: Session, actor: AuthenticatedAdmin, *, state: str = "held"
) -> list[dict[str, object]]:
    require_admin_permission(session, actor, PermissionCode.PROVIDERS_MANAGE)
    rows = session.execute(
        select(CutoverFulfillmentHold, ServiceOrder, Product.name, ProviderConnection.name)
        .join(ServiceOrder, ServiceOrder.id == CutoverFulfillmentHold.order_id)
        .join(Product, Product.id == ServiceOrder.product_id)
        .join(ProviderConnection, ProviderConnection.id == CutoverFulfillmentHold.connection_id)
        .where(CutoverFulfillmentHold.state == state)
        .order_by(CutoverFulfillmentHold.created_at, CutoverFulfillmentHold.order_id)
        .limit(200)
    ).all()
    return [
        {
            "order_id": hold.order_id,
            "state": hold.state,
            "kind": order.kind,
            "plan": plan,
            "connection": connection,
            "traffic_bytes": order.traffic_bytes,
            "duration_days": order.duration_days,
            "amount_rial": order.service_amount_rial,
            "order_created_at": order.created_at,
            "held_at": hold.created_at,
            "subscription_id": hold.subscription_id,
            "decided_at": hold.decided_at,
        }
        for hold, order, plan, connection in rows
    ]


def _held(session: Session, order_id: UUID) -> CutoverFulfillmentHold:
    hold = session.get(
        CutoverFulfillmentHold, order_id, with_for_update=True, populate_existing=True
    )
    if hold is None:
        raise LookupError("Cutover hold not found")
    if hold.state != "held":
        raise ManagementError("hold_decided")
    return hold


def deliver_hold(
    session: Session,
    actor: AuthenticatedAdmin,
    order_id: UUID,
    *,
    product_id: UUID,
    profile_id: UUID,
    customer_confirmed: bool,
    reason: str,
    key: str,
) -> UUID:
    """Approve ONE delivery of a held order on the connection now taking new services: an
    admin-created service (no order, payment or wallet effect) for the order's beneficiary,
    linked to the original order here. The original order, its price, payment, evidence and
    frozen selection are never rewritten. Terms below the purchase, or a renewal delivered as a
    new service, need the customer's confirmation."""
    from flexvpn.provider_config import resolve_mapping
    from flexvpn.provisioning import ManualServiceInput, create_manual_service

    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    require_admin_permission(session, actor, PermissionCode.SUBSCRIPTIONS_MANAGE)
    reason = reason_text(reason)
    hold = _held(session, order_id)
    order = session.get(ServiceOrder, order_id, populate_existing=True)
    if order is None or order.status != "paid":
        raise ManagementError("order_not_paid")
    version, _, _ = resolve_mapping(session, product_id)
    weaker = version.traffic_bytes < order.traffic_bytes or (
        version.duration_days < order.duration_days
    )
    if (weaker or order.kind != "purchase") and not customer_confirmed:
        raise ManagementError("customer_confirmation_required")
    subscription_id = create_manual_service(
        session,
        actor,
        key=key,
        data=ManualServiceInput(
            user_id=order.beneficiary_user_id,
            product_id=product_id,
            profile_id=profile_id,
            reason=f"Cutover delivery of order {order_id}: {reason}"[:1000],
        ),
    )
    hold.state, hold.subscription_id, hold.product_id = "delivered", subscription_id, product_id
    hold.customer_confirmed = customer_confirmed
    hold.decided_by_admin_id, hold.decided_at, hold.reason = actor.admin_id, _now(session), reason
    delivery = session.get(PaidFulfillment, order_id, with_for_update=True)
    if delivery is not None:
        delivery.state = "delivered"
    session.flush()
    _event(session, actor, AuditAction.FULFILLMENT_APPROVED, AuditTarget.ORDER, order_id)
    return subscription_id


def release_hold(
    session: Session, actor: AuthenticatedAdmin, order_id: UUID, *, reason: str
) -> None:
    """The order will not be delivered: it stays undelivered (manual review) for an admin's
    manual resolution (a wallet credit or a free service). Nothing financial happens here."""
    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    reason = reason_text(reason)
    hold = _held(session, order_id)
    hold.state = "released"
    hold.decided_by_admin_id, hold.decided_at, hold.reason = actor.admin_id, _now(session), reason
    session.flush()
    _event(session, actor, AuditAction.FULFILLMENT_RELEASED, AuditTarget.ORDER, order_id)


# --------------------------------------------------------- copy bot plans to a new panel


@dataclass(frozen=True)
class CopyCandidate:
    product_id: UUID
    name: str
    category_id: UUID
    category: str
    version_id: UUID
    traffic_bytes: int
    duration_days: int
    selling_price_rials: int
    connection_id: UUID | None
    reseller_prices: int
    stock_managed: bool
    copied_to: list[str]

    def view(self) -> dict[str, object]:
        return asdict(self)


def copy_candidates(
    session: Session, actor: AuthenticatedAdmin, connection_id: UUID
) -> list[dict[str, object]]:
    """Plans whose current version is on another connection, with what a copy will not carry
    (reseller prices, stock) and the profiles of this connection they were already copied to."""
    from flexvpn.catalog import Availability
    from flexvpn.models import ProductInventory, ResellerPrice

    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    if session.get(ProviderConnection, connection_id) is None:
        raise LookupError("Provider connection not found")
    rows = session.execute(
        select(Product, ProductCategory, ProductVersion, ProviderGroup.provider_connection_id)
        .join(ProductCategory, ProductCategory.id == Product.category_id)
        .join(
            ProductVersion,
            (ProductVersion.product_id == Product.id) & ProductVersion.is_current.is_(True),
        )
        .outerjoin(
            ProductProviderMapping,
            (ProductProviderMapping.product_version_id == ProductVersion.id)
            & ProductProviderMapping.enabled.is_(True),
        )
        .outerjoin(ProviderGroup, ProviderGroup.id == ProductProviderMapping.provider_group_id)
        .where(
            Product.state != Availability.ARCHIVED,
            ProductCategory.state != Availability.ARCHIVED,
        )
        .order_by(ProductCategory.display_order, Product.name, Product.id)
    ).all()
    result = []
    for product, category, version, source_connection in rows:
        if source_connection == connection_id:
            continue
        copied = list(
            session.scalars(
                select(ProvisioningProfile.label)
                .join(ProductCopy, ProductCopy.profile_id == ProvisioningProfile.id)
                .where(
                    ProductCopy.source_version_id == version.id,
                    ProvisioningProfile.provider_connection_id == connection_id,
                )
            )
        )
        stock = session.get(ProductInventory, product.id)
        result.append(
            CopyCandidate(
                product.id,
                product.name,
                category.id,
                category.name,
                version.id,
                version.traffic_bytes,
                version.duration_days,
                version.selling_price_rials,
                source_connection,
                count(session, ResellerPrice, ResellerPrice.product_version_id == version.id),
                bool(stock and stock.enabled),
                copied,
            ).view()
        )
    return result


def copy_plan(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    product_id: UUID,
    profile_id: UUID,
    category_id: UUID | None = None,
) -> UUID:
    """Copy one bot plan to a profile of another panel: a NEW, separate product (disabled until
    an admin activates it) with a version of the same duration, traffic, price and cost mapped to
    that profile. Nothing on any panel is created; no stock, reservation, reseller price or
    service is copied. A second copy to the same profile is refused (`already_copied`)."""
    from flexvpn import catalog
    from flexvpn.provisioning import _profile

    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    require_admin_permission(session, actor, PermissionCode.CATALOG_MANAGE)
    require_admin_permission(session, actor, PermissionCode.PRICING_MANAGE)
    source = session.get(Product, product_id, with_for_update=True)
    if source is None:
        raise LookupError("Product not found")
    # The current version, even while the plan is disabled for sale.
    version = session.scalar(
        select(ProductVersion).where(
            ProductVersion.product_id == product_id, ProductVersion.is_current.is_(True)
        )
    )
    if version is None:
        raise ManagementError("no_current_version")
    profile = _profile(session, profile_id, lock=True)
    source_connection = session.scalar(
        select(ProviderGroup.provider_connection_id)
        .join(ProductProviderMapping, ProductProviderMapping.provider_group_id == ProviderGroup.id)
        .where(
            ProductProviderMapping.product_version_id == version.id,
            ProductProviderMapping.enabled.is_(True),
        )
        .limit(1)
    )
    if source_connection == profile.provider_connection_id:
        raise ManagementError("same_connection")
    if (
        session.scalar(
            select(ProductCopy.id).where(
                ProductCopy.source_version_id == version.id, ProductCopy.profile_id == profile_id
            )
        )
        is not None
    ):
        raise ManagementError("already_copied")
    copy = catalog.create_product(
        session,
        actor,
        category_id or source.category_id,
        catalog.ProductInput(name=source.name),
    )
    copied = catalog.publish_version(
        session,
        actor,
        copy.id,
        catalog.VersionInput(
            duration_days=version.duration_days,
            traffic_bytes=version.traffic_bytes,
            selling_price_rials=version.selling_price_rials,
            cost_per_gb_rials=version.cost_per_gb_rials,
            profile_id=profile_id,
        ),
    )
    session.add(
        ProductCopy(
            source_product_id=source.id,
            source_version_id=version.id,
            product_id=copy.id,
            version_id=copied.id,
            profile_id=profile_id,
            actor_admin_id=actor.admin_id,
        )
    )
    session.flush()
    _event(session, actor, AuditAction.PRODUCT_COPIED, AuditTarget.PRODUCT, copy.id)
    return copy.id
