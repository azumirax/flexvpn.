"""Minimal admin configuration/history primitives, using existing sessions and CSRF."""

from collections.abc import Iterator
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from flexvpn import provider_config as config
from flexvpn import subscriptions
from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.admin_auth import AdminDatabase, CurrentAdmin
from flexvpn.admin_sessions import (
    AuthenticationRequired,
    require_admin_permission,
    require_admin_scope,
)
from flexvpn.customer_admin_api import Key
from flexvpn.models import (
    ProductProviderMapping,
    ProviderConnection,
    ProviderGroup,
    ProviderOperation,
    ProviderOperationEvent,
    Subscription,
    SubscriptionEvent,
    SubscriptionTerm,
    UsageSnapshot,
)
from flexvpn.provisioning import ManualServiceInput

router = APIRouter(prefix="/admin", tags=["subscriptions/providers"])
Limit = Annotated[int, Query(ge=1, le=200)]
OperationStatus = Literal["pending", "running", "succeeded", "failed", "uncertain", "refunded"]
Offset = Annotated[int, Query(ge=0)]


def phase_database(session: AdminDatabase) -> Iterator[Session]:
    try:
        yield session
    except AuthenticationRequired:
        raise HTTPException(401, "Admin authentication required") from None
    except PermissionDenied:
        raise HTTPException(403, "Admin permission required") from None
    except LookupError:
        raise HTTPException(404, "Record not found") from None
    except IntegrityError:
        raise HTTPException(
            409, "Configuration or operation conflicts with existing data"
        ) from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from None


Database = Annotated[Session, Depends(phase_database, scope="function")]


class View(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ConnectionView(View):
    id: UUID
    provider_type: str
    name: str
    endpoint: str
    enabled: bool
    created_at: datetime
    updated_at: datetime
    # Issue #78: one connection takes new services; archived ones are listed on request.
    new_services: bool = False
    archived_at: datetime | None = None


class GroupView(View):
    id: UUID
    provider_connection_id: UUID
    external_id: str
    name: str
    enabled: bool
    verified_at: datetime | None
    verified_origin: str | None
    created_at: datetime
    updated_at: datetime


class MappingView(View):
    id: UUID
    product_version_id: UUID
    provider_group_id: UUID
    profile_id: UUID | None
    enabled: bool
    created_at: datetime
    updated_at: datetime


class SubscriptionView(View):
    id: UUID
    user_id: UUID
    kind: str
    state: str
    provider_connection_id: UUID
    provider_group_id: UUID
    provider_account_id: str | None
    confirmed_term_id: UUID | None
    activation_at: datetime | None
    expiry_at: datetime | None
    sync_status: str
    last_synced_at: datetime | None
    last_error_code: str | None
    created_at: datetime
    updated_at: datetime


class TermView(View):
    id: UUID
    subscription_id: UUID
    grant_kind: str
    source_ref: UUID
    product_version_id: UUID | None
    mapping_id: UUID | None
    usage_snapshot_id: UUID | None
    traffic_bytes: int
    duration_seconds: int | None  # None: an added service already in use (Issue #110)
    duration_days: int | None
    carried_bytes: int
    resulting_bytes: int
    effective_at: datetime
    intended_expiry_at: datetime | None
    created_at: datetime


class UsageView(View):
    id: UUID
    subscription_id: UUID
    remaining_bytes: int
    used_bytes: int | None
    observed_at: datetime
    recorded_at: datetime
    fresh_until: datetime
    observation_ref: str


class OperationView(View):
    id: UUID
    subscription_id: UUID
    business_key: UUID
    term_id: UUID | None
    operation_type: str
    status: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    evidence_ref: str | None
    error_code: str | None


class OperationEventView(View):
    id: UUID
    operation_id: UUID
    status: str
    evidence_ref: str | None
    error_code: str | None
    created_at: datetime


class SubscriptionEventView(View):
    id: UUID
    subscription_id: UUID
    state: str
    evidence_ref: str
    effective_at: datetime
    created_at: datetime


class MappingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_version_id: UUID
    provider_group_id: UUID
    profile_id: UUID | None = None


class EnabledInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(strict=True)


class OperationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    business_key: UUID


@router.get("/providers/connections")
def connections(
    session: Database,
    actor: CurrentAdmin,
    limit: Limit = 50,
    offset: Offset = 0,
    include_archived: bool = False,
) -> list[dict[str, object]]:
    """Each connection with its state (primary, legacy, off, archived) and server slot status;
    a key is never returned."""
    from flexvpn.provider_cutover import connection_view

    require_admin_permission(session, actor, PermissionCode.PROVIDERS_READ)
    query = select(ProviderConnection)
    if not include_archived:
        query = query.where(ProviderConnection.archived_at.is_(None))
    return [
        connection_view(session, connection)
        for connection in session.scalars(
            query.order_by(ProviderConnection.created_at, ProviderConnection.id)
            .limit(limit)
            .offset(offset)
        )
    ]


@router.get("/providers/secret-slots")
def secret_slots(session: Database, actor: CurrentAdmin) -> list[dict[str, object]]:
    """Server secret slots (configured, panel origin, which connection uses each); never a key."""
    from flexvpn.provisioning import secret_slots as slots
    from flexvpn.provisioning import slot_number

    require_admin_permission(session, actor, PermissionCode.PROVIDERS_READ)
    used: dict[object, UUID] = {
        (connection.provider_type, slot_number(connection.secret_ref)): connection.id
        for connection in session.scalars(
            select(ProviderConnection).where(ProviderConnection.enabled.is_(True))
        )
    }
    return [
        {**slot, "connection_id": used.get((slot["provider_type"], slot["slot"]))}
        for slot in slots()
    ]


class EndpointInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    endpoint: str = Field(max_length=2048)
    expected_endpoint: str = Field(max_length=2048)
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/providers/connections/{connection_id}/endpoint", response_model=ConnectionView)
async def change_endpoint(
    connection_id: UUID,
    data: EndpointInput,
    session: Database,
    actor: CurrentAdmin,
    request: Request,
) -> ProviderConnection:
    """Issue #78 Operation A: the same panel at a new address, after proof."""
    from flexvpn.provider_cutover import change_endpoint as change
    from flexvpn.providers.base import ProviderError
    from flexvpn.provisioning import runtime_adapter

    try:
        return await change(
            session,
            actor,
            connection_id,
            endpoint=data.endpoint,
            expected_endpoint=data.expected_endpoint,
            reason=data.reason,
            factory=getattr(request.app.state, "provider_factory", runtime_adapter),
        )
    except ProviderError as error:
        raise HTTPException(503, error.code.value) from None


@router.get("/providers/connections/{connection_id}/cutover")
def cutover_preview(
    connection_id: UUID, session: Database, actor: CurrentAdmin
) -> dict[str, object]:
    from flexvpn.provider_cutover import cutover_preview as preview

    return preview(session, actor, connection_id)


class PrimaryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_primary_id: UUID | None
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/providers/connections/{connection_id}/primary")
def set_primary(
    connection_id: UUID, data: PrimaryInput, key: Key, session: Database, actor: CurrentAdmin
) -> dict[str, object]:
    """Issue #78 Operation B: this connection takes new services from now on."""
    from flexvpn.idempotency import Outcome, execute_once
    from flexvpn.provider_cutover import set_primary as switch

    outcome = execute_once(
        session,
        scope=f"connection.primary.{actor.admin_id}",
        key=key,
        request={"id": str(connection_id), **data.model_dump(mode="json")},
        effect=lambda: Outcome(
            "provider_cutover",
            switch(
                session,
                actor,
                connection_id,
                expected_primary_id=data.expected_primary_id,
                reason=data.reason,
            )
            or connection_id,
        ),
    )
    return {"id": connection_id, "cutover_id": outcome.result_id}


class ConnectionRemoveInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_outcome: Literal["delete", "archive"]
    reason: str = Field(min_length=1, max_length=1000)


class ReasonInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=1, max_length=1000)


@router.get("/providers/connections/{connection_id}/removal")
def connection_removal(
    connection_id: UUID, session: Database, actor: CurrentAdmin
) -> dict[str, object]:
    from flexvpn.provider_cutover import connection_removal_plan

    require_admin_permission(session, actor, PermissionCode.PROVIDERS_MANAGE)
    return connection_removal_plan(session, connection_id).view()


@router.post("/providers/connections/{connection_id}/remove")
def remove_connection(
    connection_id: UUID,
    data: ConnectionRemoveInput,
    key: Key,
    session: Database,
    actor: CurrentAdmin,
) -> dict[str, object]:
    from flexvpn.idempotency import Outcome, execute_once
    from flexvpn.provider_cutover import remove_connection as remove

    outcome = execute_once(
        session,
        scope=f"connection.remove.{actor.admin_id}",
        key=key,
        request={"id": str(connection_id), **data.model_dump(mode="json")},
        effect=lambda: Outcome(
            "removal."
            + remove(
                session,
                actor,
                connection_id,
                expected_outcome=data.expected_outcome,
                reason=data.reason,
            ),
            connection_id,
        ),
    )
    return {"id": connection_id, "outcome": outcome.result_type.removeprefix("removal.")}


@router.post("/providers/connections/{connection_id}/restore", response_model=ConnectionView)
def restore_connection(
    connection_id: UUID, data: ReasonInput, session: Database, actor: CurrentAdmin
) -> ProviderConnection:
    from flexvpn.provider_cutover import restore_connection as restore

    return restore(session, actor, connection_id, reason=data.reason)


@router.get("/providers/cutover-holds")
def cutover_holds(
    session: Database,
    actor: CurrentAdmin,
    state: Literal["held", "delivered", "released"] = "held",
) -> list[dict[str, object]]:
    from flexvpn.provider_cutover import list_holds

    return list_holds(session, actor, state=state)


class HoldDeliveryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    product_id: UUID
    profile_id: UUID
    customer_confirmed: bool = Field(strict=True)
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/providers/cutover-holds/{order_id}/deliver")
def deliver_hold(
    order_id: UUID, data: HoldDeliveryInput, key: Key, session: Database, actor: CurrentAdmin
) -> dict[str, object]:
    from flexvpn.provider_cutover import deliver_hold as deliver

    subscription_id = deliver(
        session,
        actor,
        order_id,
        product_id=data.product_id,
        profile_id=data.profile_id,
        customer_confirmed=data.customer_confirmed,
        reason=data.reason,
        key=key,
    )
    return {"order_id": order_id, "subscription_id": subscription_id}


@router.post("/providers/cutover-holds/{order_id}/release", status_code=204)
def release_hold(order_id: UUID, data: ReasonInput, session: Database, actor: CurrentAdmin) -> None:
    from flexvpn.provider_cutover import release_hold as release

    release(session, actor, order_id, reason=data.reason)


@router.get("/providers/connections/{connection_id}/plan-copies")
def plan_copy_candidates(
    connection_id: UUID, session: Database, actor: CurrentAdmin
) -> list[dict[str, object]]:
    from flexvpn.provider_cutover import copy_candidates

    return copy_candidates(session, actor, connection_id)


class PlanCopyItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: UUID
    profile_id: UUID
    category_id: UUID | None = None


class PlanCopyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[PlanCopyItem] = Field(min_length=1, max_length=100)


@router.post("/providers/plan-copies")
def copy_plans(
    data: PlanCopyInput, session: Database, actor: CurrentAdmin
) -> list[dict[str, object]]:
    """Copy bot plans to profiles of another panel. Each copy is independent: a plan already
    copied to that profile is reported (`already_copied`), never duplicated."""
    from flexvpn.admin_directory import ManagementError
    from flexvpn.provider_cutover import copy_plan

    results: list[dict[str, object]] = []
    for item in data.items:
        try:
            with session.begin_nested():
                copy_id = copy_plan(
                    session,
                    actor,
                    product_id=item.product_id,
                    profile_id=item.profile_id,
                    category_id=item.category_id,
                )
            results.append({"source_product_id": item.product_id, "product_id": copy_id})
        except ManagementError as error:
            results.append({"source_product_id": item.product_id, "error": error.code})
    return results


@router.post("/providers/connections", response_model=ConnectionView, status_code=201)
def create_connection(
    data: config.ConnectionInput, session: Database, actor: CurrentAdmin
) -> ProviderConnection:
    return config.create_connection(session, actor, data)


@router.post("/providers/connections/{connection_id}/subscription-bases")
def subscription_bases(
    connection_id: UUID,
    data: config.SubscriptionBasesInput,
    session: Database,
    actor: CurrentAdmin,
) -> dict[str, list[str]]:
    """Issue #110: replace this connection's subscription base addresses (detection only)."""
    return {"bases": config.set_subscription_bases(session, actor, connection_id, data)}


@router.post("/providers/connections/{connection_id}/details", response_model=ConnectionView)
def update_connection(
    connection_id: UUID, data: config.ConnectionInput, session: Database, actor: CurrentAdmin
) -> ProviderConnection:
    return config.update_connection(session, actor, connection_id, data)


@router.get("/providers/connections/{connection_id}/groups", response_model=list[GroupView])
def groups(
    connection_id: UUID,
    session: Database,
    actor: CurrentAdmin,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[ProviderGroup]:
    require_admin_permission(session, actor, PermissionCode.PROVIDERS_READ)
    return list(
        session.scalars(
            select(ProviderGroup)
            .where(ProviderGroup.provider_connection_id == connection_id)
            .order_by(ProviderGroup.id)
            .limit(limit)
            .offset(offset)
        )
    )


@router.post(
    "/providers/connections/{connection_id}/groups", response_model=GroupView, status_code=201
)
def create_group(
    connection_id: UUID, data: config.GroupInput, session: Database, actor: CurrentAdmin
) -> ProviderGroup:
    require_admin_permission(session, actor, PermissionCode.PROVIDERS_MANAGE)
    raise HTTPException(410, "Refresh provider Groups and select a fetched Group")


@router.post("/providers/groups/{group_id}/details", response_model=GroupView)
def update_group(
    group_id: UUID, data: config.GroupDetails, session: Database, actor: CurrentAdmin
) -> ProviderGroup:
    require_admin_permission(session, actor, PermissionCode.PROVIDERS_MANAGE)
    raise HTTPException(410, "Group properties come from provider refresh")


@router.get("/providers/mappings", response_model=list[MappingView])
def mappings(
    session: Database, actor: CurrentAdmin, limit: Limit = 50, offset: Offset = 0
) -> list[ProductProviderMapping]:
    require_admin_permission(session, actor, PermissionCode.PROVIDERS_READ)
    return list(
        session.scalars(
            select(ProductProviderMapping)
            .order_by(ProductProviderMapping.id)
            .limit(limit)
            .offset(offset)
        )
    )


@router.post("/providers/mappings", response_model=MappingView, status_code=201)
def create_mapping(
    data: MappingInput, session: Database, actor: CurrentAdmin
) -> ProductProviderMapping:
    return config.create_mapping(
        session, actor, data.product_version_id, data.provider_group_id, profile_id=data.profile_id
    )


@router.post("/providers/mappings/{mapping_id}/enabled", response_model=MappingView)
def mapping_enabled(
    mapping_id: UUID, data: EnabledInput, session: Database, actor: CurrentAdmin
) -> ProductProviderMapping:
    return config.set_mapping_enabled(session, actor, mapping_id, data.enabled)


@router.get("/subscriptions", response_model=list[SubscriptionView])
def subscription_list(
    session: Database,
    actor: CurrentAdmin,
    user_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[Subscription]:
    scope = require_admin_scope(session, actor, PermissionCode.SUBSCRIPTIONS_READ)
    query = (
        select(Subscription)
        .where(scope.user_filter(Subscription.user_id))
        .order_by(Subscription.created_at, Subscription.id)
    )
    if user_id is not None:
        query = query.where(Subscription.user_id == user_id)
    return list(session.scalars(query.limit(limit).offset(offset)))


def _read_subscription(
    session: Session, actor: CurrentAdmin, subscription_id: UUID
) -> Subscription:
    scope = require_admin_scope(session, actor, PermissionCode.SUBSCRIPTIONS_READ)
    subscription = session.get(Subscription, subscription_id, populate_existing=True)
    if subscription is None:
        raise LookupError("Subscription not found")
    scope.ensure(session, subscription.user_id)
    return subscription


@router.get("/subscriptions/{subscription_id}", response_model=SubscriptionView)
def subscription_detail(
    subscription_id: UUID, session: Database, actor: CurrentAdmin
) -> Subscription:
    return _read_subscription(session, actor, subscription_id)


@router.get("/subscriptions/{subscription_id}/terms", response_model=list[TermView])
def terms(
    subscription_id: UUID,
    session: Database,
    actor: CurrentAdmin,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[SubscriptionTerm]:
    _read_subscription(session, actor, subscription_id)
    return list(
        session.scalars(
            select(SubscriptionTerm)
            .where(SubscriptionTerm.subscription_id == subscription_id)
            .order_by(SubscriptionTerm.created_at, SubscriptionTerm.id)
            .limit(limit)
            .offset(offset)
        )
    )


@router.get("/subscriptions/{subscription_id}/usage", response_model=list[UsageView])
def usage(
    subscription_id: UUID,
    session: Database,
    actor: CurrentAdmin,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[UsageSnapshot]:
    _read_subscription(session, actor, subscription_id)
    return list(
        session.scalars(
            select(UsageSnapshot)
            .where(UsageSnapshot.subscription_id == subscription_id)
            .order_by(
                UsageSnapshot.observed_at.desc(),
                UsageSnapshot.recorded_at.desc(),
                UsageSnapshot.id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
    )


@router.get("/subscriptions/{subscription_id}/history", response_model=list[SubscriptionEventView])
def history(
    subscription_id: UUID,
    session: Database,
    actor: CurrentAdmin,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[SubscriptionEvent]:
    _read_subscription(session, actor, subscription_id)
    return list(
        session.scalars(
            select(SubscriptionEvent)
            .where(SubscriptionEvent.subscription_id == subscription_id)
            .order_by(SubscriptionEvent.created_at, SubscriptionEvent.id)
            .limit(limit)
            .offset(offset)
        )
    )


@router.post(
    "/subscriptions/{subscription_id}/disable-intent", response_model=OperationView, status_code=201
)
def disable_intent(
    subscription_id: UUID, data: OperationInput, session: Database, actor: CurrentAdmin
) -> ProviderOperation:
    return subscriptions.request_disable(session, actor, subscription_id, data.business_key)


@router.get("/providers/operations", response_model=list[OperationView])
def operations(
    session: Database,
    actor: CurrentAdmin,
    subscription_id: UUID | None = None,
    status: OperationStatus | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[ProviderOperation]:
    require_admin_permission(session, actor, PermissionCode.PROVIDERS_READ)
    query = select(ProviderOperation).order_by(ProviderOperation.created_at, ProviderOperation.id)
    if subscription_id is not None:
        query = query.where(ProviderOperation.subscription_id == subscription_id)
    if status is not None:
        # Lets Mission Control's "uncertain operations" signal open exactly those operations.
        query = query.where(ProviderOperation.status == status)
    return list(session.scalars(query.limit(limit).offset(offset)))


@router.get("/providers/operations/{operation_id}/history", response_model=list[OperationEventView])
def operation_history(
    operation_id: UUID,
    session: Database,
    actor: CurrentAdmin,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[ProviderOperationEvent]:
    require_admin_permission(session, actor, PermissionCode.PROVIDERS_READ)
    return list(
        session.scalars(
            select(ProviderOperationEvent)
            .where(ProviderOperationEvent.operation_id == operation_id)
            .order_by(ProviderOperationEvent.created_at, ProviderOperationEvent.id)
            .limit(limit)
            .offset(offset)
        )
    )


@router.post(
    "/providers/connections/{connection_id}/groups/refresh", response_model=list[GroupView]
)
async def refresh_provider_groups(
    connection_id: UUID, session: Database, actor: CurrentAdmin, request: Request
) -> list[ProviderGroup]:
    from flexvpn.providers.base import ProviderError
    from flexvpn.providers.compatibility import public_code
    from flexvpn.provisioning import refresh_groups, runtime_adapter

    try:
        return await refresh_groups(
            session,
            actor,
            connection_id,
            getattr(request.app.state, "provider_factory", runtime_adapter),
        )
    except ProviderError as error:
        # Issue #83: a sanitized code per cause (missing_scope, schema_incompatible,
        # rate_limited, panel_unreachable, ...); the stored groups are unchanged.
        raise HTTPException(503, public_code(error.code)) from None


@router.get("/providers/connections/{connection_id}/inbounds")
async def xui_inbounds(
    connection_id: UUID,
    session: Database,
    actor: CurrentAdmin,
    offset: Offset = 0,
    limit: int = Query(20, ge=1, le=100),
) -> dict[str, object]:
    """Issue #101: the X-UI panel's inbounds as they are now (one read, paged here): name, ID,
    protocol, port, on/off, client count and whether a new independent Shadowsocks client may be
    sold there (else a stable reason). Never a key, client or link. Choosing one for a product
    uses the synchronized destinations (`groups/refresh`)."""
    from flexvpn import xui_service
    from flexvpn.providers.base import ProviderError
    from flexvpn.providers.compatibility import public_code

    require_admin_permission(session, actor, PermissionCode.PROVIDERS_READ)
    connection = session.get(ProviderConnection, connection_id)
    if connection is None or connection.provider_type != "xui":
        raise HTTPException(404, "Record not found")
    endpoint, secret_ref = connection.endpoint, connection.secret_ref
    session.rollback()  # no transaction stays open during panel I/O
    try:
        page = await xui_service.adapter(endpoint, secret_ref).list_inbounds(
            offset=offset, limit=limit
        )
    except ProviderError as error:
        raise HTTPException(503, public_code(error.code)) from None
    return {
        "total": page.total,
        "offset": page.offset,
        "items": [
            {
                "inbound_id": item.inbound_id,
                "name": item.remark or item.tag,
                "protocol": item.protocol,
                "port": item.port,
                "enabled": item.enabled,
                "clients": item.client_count,
                "sellable": item.ineligible is None,
                "reason": item.ineligible,
                "external_id": xui_service.external_id(item) if item.fingerprint else None,
            }
            for item in page.inbounds
        ],
    }


@router.get("/providers/compatibility")
def provider_compatibility(session: Database, actor: CurrentAdmin) -> list[dict[str, object]]:
    """Issue #83: per connection, the reported version (metadata), each READ capability's latest
    result (stale when older, from another origin/slot or before a new version), each WRITE
    capability's state from real outcomes (never from the version), the group synchronization
    and the groups a complete sync found removed. Never a key, link or account field."""
    from flexvpn import provider_compatibility as compat

    require_admin_permission(session, actor, PermissionCode.PROVIDERS_READ)
    return [
        compat.view(session, connection)
        for connection in session.scalars(
            select(ProviderConnection)
            .where(ProviderConnection.archived_at.is_(None))
            .order_by(ProviderConnection.created_at, ProviderConnection.id)
        )
    ]


@router.post("/providers/connections/{connection_id}/compatibility/check")
async def check_provider_compatibility(
    connection_id: UUID, session: Database, actor: CurrentAdmin, request: Request
) -> dict[str, object]:
    """Read-only check now (never a write or a test user); serialized per connection and at most
    once per 30 seconds (409 compatibility_check_in_progress / compatibility_check_too_soon)."""
    from flexvpn import provider_compatibility as compat
    from flexvpn.provisioning import runtime_adapter

    require_admin_permission(session, actor, PermissionCode.PROVIDERS_MANAGE)
    stored = await compat.run_check(
        session.get_bind().engine,
        connection_id,
        getattr(request.app.state, "provider_factory", runtime_adapter),
        trigger="manual",
        actor_admin_id=actor.admin_id,
    )
    if not stored:
        raise HTTPException(409, "provider_configuration_changed")
    session.expire_all()
    connection = session.get(ProviderConnection, connection_id)
    if connection is None:
        raise HTTPException(404, "Record not found")
    return compat.view(session, connection)


@router.post("/providers/connections/{connection_id}/compatibility/{capability}/clear")
def clear_provider_restriction(
    connection_id: UUID, capability: str, session: Database, actor: CurrentAdmin
) -> dict[str, object]:
    """Allow the next real attempt of one restricted write capability on one connection
    (audited). Nothing is sent now; 409 capability_not_restricted when there is nothing to clear."""
    from flexvpn import provider_compatibility as compat

    compat.clear_restriction(session, actor, connection_id, capability)
    connection = session.get(ProviderConnection, connection_id)
    assert connection is not None
    return compat.view(session, connection)


@router.post("/subscriptions/manual", response_model=SubscriptionView, status_code=201)
def create_manual(
    data: ManualServiceInput, key: Key, session: Database, actor: CurrentAdmin
) -> Subscription:
    from flexvpn.provisioning import create_manual_service

    identity = create_manual_service(session, actor, key=key, data=data)
    result = session.get(Subscription, identity)
    assert result is not None
    return result


@router.post(
    "/subscriptions/{subscription_id}/enable-intent", response_model=OperationView, status_code=201
)
def enable_intent(
    subscription_id: UUID, data: OperationInput, session: Database, actor: CurrentAdmin
) -> ProviderOperation:
    return subscriptions.request_enable(session, actor, subscription_id, data.business_key)
