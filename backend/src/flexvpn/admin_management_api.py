"""Phase 5-B1 Admin Mini App management APIs: admins, roles, customers, services.

Every route authenticates the cookie session, re-checks permission and object scope on the
database, and reports only generic error codes. Customer access goes through
`CustomerScope`; customers outside it behave as nonexistent.
"""

from collections.abc import Iterator
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ColumnElement, Select, and_, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from flexvpn import admin_directory as directory
from flexvpn import catalog
from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.admin_auth import AdminDatabase, CurrentAdmin
from flexvpn.admin_sessions import (
    AuthenticationRequired,
    require_admin_permission,
    require_admin_scope,
)
from flexvpn.models import (
    Product,
    ProductCategory,
    ProductInventory,
    ProductProviderMapping,
    ProductVersion,
    ProviderConnection,
    ProviderGroup,
    ProviderOperation,
    ProvisioningProfile,
    ServicePresentation,
    Subscription,
    SubscriptionRestriction,
    SubscriptionTerm,
    TelegramIdentity,
    UsageSnapshot,
)
from flexvpn.service_labels import shown_label
from flexvpn.service_lifecycle import TIMELINE_LABELS, milestones

router = APIRouter(prefix="/admin", tags=["admin management"])
UNRESOLVED = ("pending", "running", "uncertain")


def management_database(session: AdminDatabase) -> Iterator[Session]:
    try:
        yield session
    except AuthenticationRequired:
        raise HTTPException(401, "Admin authentication required") from None
    except PermissionDenied:
        raise HTTPException(403, "Admin permission required") from None
    except LookupError:
        raise HTTPException(404, "not_found") from None
    except directory.ManagementError as error:
        raise HTTPException(409, error.code) from None
    except IntegrityError:
        raise HTTPException(409, "conflict") from None
    except ValueError:
        raise HTTPException(409, "unavailable") from None


Database = Annotated[Session, Depends(management_database, scope="function")]
PageNumber = Annotated[int, Query(ge=1, le=10_000)]
PageSize = Annotated[int, Query(ge=1, le=directory.MAX_PAGE_SIZE)]
TelegramId = Annotated[int, Query(gt=0, le=2**63 - 1)]


class Reference(BaseModel):
    id: UUID


class TelegramIdInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_id: int = Field(strict=True, gt=0, le=2**63 - 1)


class ActiveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool = Field(strict=True)


class VersionOnly(BaseModel):
    version: int


# ---------------------------------------------------------------- RBAC


@router.get("/permissions")
def permissions(session: Database, actor: CurrentAdmin) -> list[dict[str, object]]:
    require_admin_permission(session, actor, PermissionCode.ROLES_READ)
    return directory.permission_registry()


@router.get("/admins")
def list_admins(
    session: Database,
    actor: CurrentAdmin,
    page: PageNumber = 1,
    page_size: PageSize = 25,
    telegram_id: TelegramId | None = None,
    state: Literal["removed"] | None = None,
) -> directory.Page[directory.AdminSummary]:
    return directory.list_admins(
        session, actor, page=page, page_size=page_size, telegram_id=telegram_id, state=state
    )


@router.post("/admins/resolve")
def resolve_identity(
    data: TelegramIdInput, session: Database, actor: CurrentAdmin
) -> directory.IdentityView:
    return directory.resolve_identity(session, actor, data.telegram_id)


@router.post("/admins", status_code=201)
def create_admin(data: directory.AdminCreate, session: Database, actor: CurrentAdmin) -> Reference:
    return Reference(id=directory.create_admin(session, actor, data))


@router.get("/admins/{admin_id}")
def admin_detail(admin_id: UUID, session: Database, actor: CurrentAdmin) -> directory.AdminDetail:
    return directory.admin_detail(session, actor, admin_id)


@router.post("/admins/{admin_id}/active", status_code=204)
def admin_active(admin_id: UUID, data: ActiveInput, session: Database, actor: CurrentAdmin) -> None:
    directory.set_admin_active(session, actor, admin_id, active=data.active)


class AdminRemoveInput(BaseModel):
    """Issue #78 R11: an admin is always archived (logical removal), never deleted."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_outcome: Literal["archive"]
    reason: str = Field(min_length=1, max_length=1000)


@router.get("/admins/{admin_id}/removal")
def admin_removal(admin_id: UUID, session: Database, actor: CurrentAdmin) -> dict[str, object]:
    plan = directory.admin_removal_plan(session, actor, admin_id)
    view: dict[str, object] = plan.view()
    return view


@router.post("/admins/{admin_id}/remove")
def remove_admin(
    admin_id: UUID,
    data: AdminRemoveInput,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)],
    session: Database,
    actor: CurrentAdmin,
) -> dict[str, object]:
    from flexvpn.idempotency import Outcome, execute_once

    outcome = execute_once(
        session,
        scope=f"admin.remove.{actor.admin_id}",
        key=key,
        request={"id": str(admin_id), **data.model_dump(mode="json")},
        effect=lambda: Outcome(
            "removal."
            + directory.remove_admin(
                session,
                actor,
                admin_id,
                expected_outcome=data.expected_outcome,
                reason=data.reason,
            ),
            admin_id,
        ),
    )
    return {"id": admin_id, "outcome": outcome.result_type.removeprefix("removal.")}


@router.post("/admins/{admin_id}/roles", status_code=204)
def admin_roles(
    admin_id: UUID, data: directory.AdminRolesUpdate, session: Database, actor: CurrentAdmin
) -> None:
    directory.set_admin_roles(session, actor, admin_id, data)


@router.get("/roles")
def list_roles(
    session: Database, actor: CurrentAdmin, include_archived: bool = False
) -> list[directory.RoleView]:
    return directory.list_roles(session, actor, include_archived=include_archived)


@router.post("/roles", status_code=201)
def create_role(data: directory.RoleInput, session: Database, actor: CurrentAdmin) -> Reference:
    return Reference(id=directory.create_role(session, actor, data))


@router.get("/roles/{role_id}")
def role_detail(role_id: UUID, session: Database, actor: CurrentAdmin) -> directory.RoleDetail:
    return directory.role_detail(session, actor, role_id)


@router.post("/roles/{role_id}")
def update_role(
    role_id: UUID, data: directory.RoleUpdate, session: Database, actor: CurrentAdmin
) -> VersionOnly:
    return VersionOnly(version=directory.update_role(session, actor, role_id, data))


@router.post("/roles/{role_id}/archive")
def archive_role(
    role_id: UUID, data: directory.RoleStateInput, session: Database, actor: CurrentAdmin
) -> VersionOnly:
    return VersionOnly(version=directory.archive_role(session, actor, role_id, data))


@router.post("/roles/{role_id}/restore")
def restore_role(
    role_id: UUID, data: directory.RoleStateInput, session: Database, actor: CurrentAdmin
) -> VersionOnly:
    return VersionOnly(version=directory.restore_role(session, actor, role_id, data))


# ------------------------------------------------------------ customers


@router.get("/customers")
def list_customers(
    session: Database,
    actor: CurrentAdmin,
    page: PageNumber = 1,
    page_size: PageSize = 25,
    telegram_id: TelegramId | None = None,
    username: Annotated[str | None, Query(max_length=33, pattern=r"^@?[A-Za-z0-9_]*$")] = None,
    blocked: bool | None = None,
) -> directory.Page[directory.CustomerView]:
    return directory.list_customers(
        session,
        actor,
        page=page,
        page_size=page_size,
        telegram_id=telegram_id,
        username=username,
        blocked=blocked,
    )


@router.post("/customers/resolve")
def resolve_customer(
    data: TelegramIdInput, session: Database, actor: CurrentAdmin
) -> directory.CustomerView:
    return directory.resolve_customer(session, actor, data.telegram_id)


@router.get("/customers/{user_id}")
def customer_detail(
    user_id: UUID, session: Database, actor: CurrentAdmin
) -> directory.CustomerView:
    return directory.customer_detail(session, actor, user_id)


# ------------------------------------------------------------- services


class ServiceSummary(BaseModel):
    id: UUID
    user_id: UUID
    telegram_id: int | None
    username: str | None
    label: str | None
    kind: str
    state: str
    plan_name: str | None
    traffic_bytes: int | None
    activation_at: datetime | None
    expiry_at: datetime | None
    created_at: datetime
    pending_operation: str | None
    suspended_reason: str | None


class ServicePage(BaseModel):
    items: list[ServiceSummary]
    page: int
    page_size: int
    total: int


class ServiceMilestone(BaseModel):
    kind: str
    label: str
    at: datetime


class ServiceDetail(ServiceSummary):
    provider_name: str
    group_name: str
    duration_days: int | None
    duration_seconds: int | None
    sync_status: str
    last_synced_at: datetime | None
    remaining_bytes: int | None
    usage_observed_at: datetime | None
    can_disable: bool
    can_enable: bool
    # The same latest milestones as the customer's bot, newest first (owner decision 2026-12-02).
    history: list[ServiceMilestone]


def _service_query(scope_filter: ColumnElement[bool]) -> Select[Any]:
    pending = (
        select(ProviderOperation.operation_type)
        .where(
            ProviderOperation.subscription_id == Subscription.id,
            ProviderOperation.status.in_(UNRESOLVED),
        )
        .order_by(ProviderOperation.created_at)
        .limit(1)
        .scalar_subquery()
    )
    # Confirmed term when present; while still provisioning, the first requested term.
    first_term = aliased(SubscriptionTerm)
    latest_term = (
        select(first_term.id)
        .where(first_term.subscription_id == Subscription.id)
        .order_by(first_term.created_at.desc(), first_term.id)
        .limit(1)
        .scalar_subquery()
    )
    columns: list[Any] = [
        Subscription,
        TelegramIdentity.telegram_id,
        TelegramIdentity.username,
        ServicePresentation.label,
        Product.name,
        SubscriptionTerm.resulting_bytes,
        SubscriptionTerm.duration_seconds,
        ProviderConnection.name,
        ProviderGroup.name,
        pending,
        SubscriptionRestriction.reason,
    ]
    return (
        select(*columns)
        .outerjoin(TelegramIdentity, TelegramIdentity.user_id == Subscription.user_id)
        .outerjoin(
            ServicePresentation,
            and_(
                ServicePresentation.subscription_id == Subscription.id,
                ServicePresentation.released_at.is_(None),
            ),
        )
        .outerjoin(
            SubscriptionTerm,
            SubscriptionTerm.id == func.coalesce(Subscription.confirmed_term_id, latest_term),
        )
        .outerjoin(ProductVersion, ProductVersion.id == SubscriptionTerm.product_version_id)
        .outerjoin(Product, Product.id == ProductVersion.product_id)
        .join(ProviderConnection, ProviderConnection.id == Subscription.provider_connection_id)
        .join(ProviderGroup, ProviderGroup.id == Subscription.provider_group_id)
        .outerjoin(
            SubscriptionRestriction, SubscriptionRestriction.subscription_id == Subscription.id
        )
        .where(scope_filter)
    )


def _summary(row: tuple[Any, ...]) -> ServiceSummary:
    sub: Subscription = row[0]
    return ServiceSummary(
        id=sub.id,
        user_id=sub.user_id,
        telegram_id=row[1],
        username=row[2],
        label=shown_label(row[3]),
        kind=sub.kind,
        state=sub.state,
        plan_name=shown_label(row[4]),
        traffic_bytes=row[5],
        activation_at=sub.activation_at,
        expiry_at=sub.expiry_at,
        created_at=sub.created_at,
        pending_operation=row[9],
        suspended_reason=row[10],
    )


@router.get("/services")
def list_services(
    session: Database,
    actor: CurrentAdmin,
    page: PageNumber = 1,
    page_size: PageSize = 25,
    user_id: UUID | None = None,
    telegram_id: TelegramId | None = None,
    state: Literal["provisioning", "on_hold", "active", "expired", "disabled", "error"]
    | None = None,
    kind: Literal["paid", "trial"] | None = None,
    product_id: UUID | None = None,
) -> ServicePage:
    scope = require_admin_scope(session, actor, PermissionCode.SUBSCRIPTIONS_READ)
    filters = []
    if user_id is not None:
        filters.append(Subscription.user_id == user_id)
    if telegram_id is not None:
        filters.append(TelegramIdentity.telegram_id == telegram_id)
    if state is not None:
        filters.append(Subscription.state == state)
    if kind is not None:
        filters.append(Subscription.kind == kind)
    if product_id is not None:
        filters.append(Product.id == product_id)
    query = _service_query(scope.user_filter(Subscription.user_id)).where(*filters)
    rows = session.execute(
        query.order_by(Subscription.created_at.desc(), Subscription.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    total = session.scalar(
        select(func.count()).select_from(query.with_only_columns(Subscription.id).subquery())
    )
    return ServicePage(
        items=[_summary(tuple(row)) for row in rows],
        page=page,
        page_size=page_size,
        total=total or 0,
    )


@router.get("/services/{subscription_id}")
def service_detail(subscription_id: UUID, session: Database, actor: CurrentAdmin) -> ServiceDetail:
    scope = require_admin_scope(session, actor, PermissionCode.SUBSCRIPTIONS_READ)
    row = session.execute(
        _service_query(scope.user_filter(Subscription.user_id)).where(
            Subscription.id == subscription_id
        )
    ).one_or_none()
    if row is None:
        raise LookupError("Record not found")
    values = tuple(row)
    sub: Subscription = values[0]
    usage = session.execute(
        select(UsageSnapshot.remaining_bytes, UsageSnapshot.observed_at)
        .where(UsageSnapshot.subscription_id == sub.id, UsageSnapshot.fresh_until > func.now())
        .order_by(UsageSnapshot.observed_at.desc(), UsageSnapshot.id.desc())
        .limit(1)
    ).one_or_none()
    settled = values[9] is None and values[10] is None
    summary = _summary(values)
    return ServiceDetail(
        **summary.model_dump(),
        provider_name=values[7],
        group_name=values[8],
        duration_days=values[6] // 86400 if values[6] and values[6] % 86400 == 0 else None,
        duration_seconds=values[6],
        sync_status=sub.sync_status,
        last_synced_at=sub.last_synced_at,
        remaining_bytes=usage[0] if usage else None,
        usage_observed_at=usage[1] if usage else None,
        can_disable=settled and sub.state in {"on_hold", "active", "expired", "error"},
        can_enable=settled and sub.state == "disabled",
        history=[
            ServiceMilestone(kind=kind, label=TIMELINE_LABELS.get(kind, kind), at=at)
            for kind, at in milestones(session, sub)
        ],
    )


# --------------------------------------------------- manual creation form


class ManualOption(BaseModel):
    product_id: UUID
    plan_name: str
    category_name: str
    traffic_bytes: int
    duration_days: int
    profile_id: UUID
    profile_label: str
    group_name: str
    group_verified_at: datetime | None
    stock_limited: bool
    stock_available: int


@router.get("/manual-service/options")
def manual_options(session: Database, actor: CurrentAdmin) -> list[ManualOption]:
    """Normal sellable plans with their exact mapped Profile; creation revalidates anyway."""
    require_admin_scope(session, actor, PermissionCode.SUBSCRIPTIONS_MANAGE)
    rows = session.execute(
        select(
            Product.id,
            Product.name,
            ProductCategory.name,
            ProductVersion.traffic_bytes,
            ProductVersion.duration_days,
            ProvisioningProfile.id,
            ProvisioningProfile.label,
            ProviderGroup.name,
            ProviderGroup.verified_at,
            ProductInventory.enabled,
            ProductInventory.available,
        )
        .join(ProductCategory, ProductCategory.id == Product.category_id)
        .join(ProductVersion, ProductVersion.product_id == Product.id)
        .join(
            ProductProviderMapping,
            and_(
                ProductProviderMapping.product_version_id == ProductVersion.id,
                ProductProviderMapping.enabled.is_(True),
            ),
        )
        .join(ProvisioningProfile, ProvisioningProfile.id == ProductProviderMapping.profile_id)
        .join(ProviderGroup, ProviderGroup.id == ProductProviderMapping.provider_group_id)
        .outerjoin(ProductInventory, ProductInventory.product_id == Product.id)
        .where(
            Product.state == catalog.Availability.AVAILABLE,
            ProductCategory.state == catalog.Availability.AVAILABLE,
            ProductVersion.is_current.is_(True),
            ProductVersion.availability == catalog.Availability.AVAILABLE,
            catalog._configured_version(),
            # Issue #78: manual services only on the connection taking new services.
            ProviderGroup.provider_connection_id.in_(
                select(ProviderConnection.id).where(
                    ProviderConnection.enabled.is_(True), ProviderConnection.new_services.is_(True)
                )
            ),
        )
        .order_by(ProductCategory.display_order, Product.name, Product.id)
        .limit(200)
    ).all()
    return [
        ManualOption(
            product_id=pid,
            plan_name=name,
            category_name=category,
            traffic_bytes=traffic,
            duration_days=days,
            profile_id=profile_id,
            profile_label=label,
            group_name=group,
            group_verified_at=verified,
            stock_limited=bool(limited),
            stock_available=available or 0,
        )
        for (
            pid,
            name,
            category,
            traffic,
            days,
            profile_id,
            label,
            group,
            verified,
            limited,
            available,
        ) in rows
    ]


# ------------------------------------------------------------- inventory


class InventoryRow(BaseModel):
    product_id: UUID
    plan_name: str
    category_name: str
    product_state: str
    limited: bool
    count_renewals: bool
    available: int
    reserved: int
    consumed: int


class InventoryPage(BaseModel):
    items: list[InventoryRow]
    page: int
    page_size: int
    total: int


@router.get("/inventory")
def list_inventory(
    session: Database, actor: CurrentAdmin, page: PageNumber = 1, page_size: PageSize = 25
) -> InventoryPage:
    """Flat stock overview: one query for the page, no per-product lookups."""
    require_admin_permission(session, actor, PermissionCode.INVENTORY_READ)
    rows = session.execute(
        select(
            Product.id,
            Product.name,
            ProductCategory.name,
            Product.state,
            ProductInventory.enabled,
            ProductInventory.count_renewals,
            ProductInventory.available,
            ProductInventory.reserved,
            ProductInventory.consumed,
        )
        .join(ProductCategory, ProductCategory.id == Product.category_id)
        .outerjoin(ProductInventory, ProductInventory.product_id == Product.id)
        .order_by(ProductCategory.display_order, Product.name, Product.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    total = session.scalar(select(func.count()).select_from(Product))
    return InventoryPage(
        items=[
            InventoryRow(
                product_id=pid,
                plan_name=name,
                category_name=category,
                product_state=state,
                limited=bool(enabled),
                count_renewals=bool(renewals),
                available=available or 0,
                reserved=reserved or 0,
                consumed=consumed or 0,
            )
            for pid, name, category, state, enabled, renewals, available, reserved, consumed in rows
        ],
        page=page,
        page_size=page_size,
        total=total or 0,
    )
