"""Authoritative base catalog; writes and their audit share the caller's transaction."""

from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session, undefer
from sqlalchemy.sql.elements import ColumnElement

from flexvpn import brand_guard
from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AdminActor, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.models import (
    CutoverFulfillmentHold,
    Product,
    ProductCategory,
    ProductCopy,
    ProductVersion,
    SubscriptionTerm,
)
from flexvpn.removal import RemovalPlan, check_expected, count, guarded_delete, history_free
from flexvpn.traffic_units import NEW_UNIT


class Availability(StrEnum):
    AVAILABLE = "available"
    DISABLED = "disabled"
    ARCHIVED = "archived"


class CategoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    display_order: int = Field(default=0, strict=True, ge=0, le=2**31 - 1)

    # Issue #93: customers see category names and descriptions exactly as saved here.
    _visible = field_validator("name", "description")(brand_guard.refuse_internal)


class ProductInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)

    # Issue #93: the plan name is shown exactly as saved (bot, service screens, notifications).
    _visible = field_validator("name")(brand_guard.refuse_internal)


class VersionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    duration_days: int = Field(strict=True, gt=0, le=2**31 - 1)
    traffic_bytes: int = Field(strict=True, gt=0, le=2**63 - 1)
    selling_price_rials: int = Field(strict=True, gt=0, le=2**63 - 1)
    # Zero allows an explicitly configured zero cost; no reporting policy is implied.
    cost_per_gb_rials: int = Field(strict=True, ge=0, le=2**63 - 1)
    availability: Availability = Availability.AVAILABLE
    profile_id: UUID | None = None
    # Explicit operator choice to put a disabled (never an archived) product on sale together
    # with this publication; publishing alone never re-enables a product.
    activate_product: bool = Field(default=False, strict=True)


def _authorize(session: Session, actor: AdminActor, permission: PermissionCode) -> None:
    if not session.in_transaction():
        raise ValueError("Catalog management requires a caller-owned transaction")
    require_admin_permission(session, actor, permission)


def _event(
    session: Session,
    actor: AdminActor,
    action: AuditAction,
    target: AuditTarget,
    target_id: UUID,
) -> None:
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=action,
        target_type=target,
        target_id=target_id,
    )


def _category(session: Session, category_id: UUID) -> ProductCategory:
    category = session.scalar(
        select(ProductCategory)
        .where(ProductCategory.id == category_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if category is None:
        raise LookupError("Category not found")
    return category


def _product(session: Session, product_id: UUID) -> Product:
    product = session.scalar(
        select(Product)
        .where(Product.id == product_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if product is None:
        raise LookupError("Product not found")
    return product


def create_category(
    session: Session,
    actor: AdminActor,
    data: CategoryInput,
) -> ProductCategory:
    _authorize(session, actor, PermissionCode.CATALOG_MANAGE)
    category = ProductCategory(**data.model_dump())
    session.add(category)
    session.flush()
    _event(session, actor, AuditAction.CATEGORY_CREATED, AuditTarget.CATEGORY, category.id)
    return category


def update_category(
    session: Session,
    actor: AdminActor,
    category_id: UUID,
    data: CategoryInput,
) -> ProductCategory:
    _authorize(session, actor, PermissionCode.CATALOG_MANAGE)
    category = _category(session, category_id)
    if category.state == Availability.ARCHIVED:
        raise ValueError("Archived category is read-only")
    for key, value in data.model_dump().items():
        setattr(category, key, value)
    session.flush()
    _event(session, actor, AuditAction.CATEGORY_UPDATED, AuditTarget.CATEGORY, category.id)
    return category


def create_product(
    session: Session,
    actor: AdminActor,
    category_id: UUID,
    data: ProductInput,
) -> Product:
    _authorize(session, actor, PermissionCode.CATALOG_MANAGE)
    category = _category(session, category_id)
    if category.state == Availability.ARCHIVED:
        raise ValueError("Archived category cannot receive products")
    product = Product(category_id=category_id, state=Availability.DISABLED, **data.model_dump())
    session.add(product)
    session.flush()
    _event(session, actor, AuditAction.PRODUCT_CREATED, AuditTarget.PRODUCT, product.id)
    return product


def update_product(
    session: Session,
    actor: AdminActor,
    product_id: UUID,
    data: ProductInput,
) -> Product:
    _authorize(session, actor, PermissionCode.CATALOG_MANAGE)
    product = _product(session, product_id)
    if product.state == Availability.ARCHIVED:
        raise ValueError("Archived product is read-only")
    previous, product.name = product.name, data.name
    session.flush()
    if previous != data.name:
        # Issue #93: services named after this plan show the Admin's new name exactly.
        from flexvpn.service_labels import follow_rename

        services = session.scalars(
            select(SubscriptionTerm.subscription_id)
            .join(ProductVersion, ProductVersion.id == SubscriptionTerm.product_version_id)
            .where(ProductVersion.product_id == product.id)
            .distinct()
        ).all()
        follow_rename(session, list(services), previous, data.name)
    _event(session, actor, AuditAction.PRODUCT_UPDATED, AuditTarget.PRODUCT, product.id)
    return product


def set_category_state(
    session: Session,
    actor: AdminActor,
    category_id: UUID,
    state: Availability,
) -> ProductCategory:
    _authorize(session, actor, PermissionCode.CATALOG_MANAGE)
    category = _category(session, category_id)
    if category.state == Availability.ARCHIVED and state != Availability.ARCHIVED:
        raise ValueError("Archival is permanent")
    if state == Availability.AVAILABLE:
        for product in session.scalars(
            select(Product)
            .where(Product.category_id == category.id, Product.state == Availability.AVAILABLE)
            .with_for_update()
        ):
            _current_configuration(session, product.id)
    category.state = Availability(state).value
    session.flush()
    _event(session, actor, AuditAction.CATEGORY_UPDATED, AuditTarget.CATEGORY, category.id)
    return category


def set_product_state(
    session: Session,
    actor: AdminActor,
    product_id: UUID,
    state: Availability,
    *,
    expected: Availability | None = None,
) -> Product:
    _authorize(session, actor, PermissionCode.CATALOG_MANAGE)
    product = _product(session, product_id)
    if expected is not None and product.state != expected:
        raise ValueError("Product state changed; reload and try again")
    if product.state == Availability.ARCHIVED and state != Availability.ARCHIVED:
        raise ValueError("Archival is permanent")
    if state == Availability.AVAILABLE:
        _current_configuration(session, product.id)
    product.state = Availability(state).value
    session.flush()
    _event(session, actor, AuditAction.PRODUCT_UPDATED, AuditTarget.PRODUCT, product.id)
    return product


def publish_version(
    session: Session,
    actor: AdminActor,
    product_id: UUID,
    data: VersionInput,
) -> ProductVersion:
    """Publish a complete mapped version, or save a disabled immutable snapshot.

    Lock the stable product row to serialize numbering and selection across processes.
    Unavailable snapshots withdraw selection; availability changes require a new version.
    New versions sell GiB (P5-U01). The product's own state changes only with
    `activate_product`, which re-runs the same validation as an explicit state change.
    """
    _authorize(session, actor, PermissionCode.PRICING_MANAGE)
    product = _product(session, product_id)
    if product.state == Availability.ARCHIVED:
        raise ValueError("Archived product cannot receive versions")
    if data.activate_product and data.availability != Availability.AVAILABLE:
        raise ValueError("Only a sellable publication can activate the product")
    from flexvpn.provisioning import _profile

    profile = None
    if data.availability == Availability.AVAILABLE:
        if data.profile_id is None:
            raise ValueError("Publication requires an explicit provisioning Profile")
        require_admin_permission(session, actor, PermissionCode.PROVIDERS_MANAGE)
        profile = _profile(session, data.profile_id, lock=True)
    number = (
        session.scalar(
            select(func.max(ProductVersion.version_number)).where(
                ProductVersion.product_id == product_id
            )
        )
        or 0
    )
    session.execute(
        update(ProductVersion)
        .where(ProductVersion.product_id == product_id, ProductVersion.is_current.is_(True))
        .values(is_current=False)
    )
    version = ProductVersion(
        product_id=product_id,
        version_number=number + 1,
        is_current=data.availability == Availability.AVAILABLE,
        traffic_unit_bytes=NEW_UNIT,
        **data.model_dump(exclude={"profile_id", "activate_product"}),
    )
    session.add(version)
    session.flush()
    if data.availability != Availability.AVAILABLE:
        product.state = Availability.DISABLED
    if profile is not None:
        from flexvpn.provider_config import create_mapping

        assert profile.provider_group_id is not None
        create_mapping(session, actor, version.id, profile.provider_group_id, profile_id=profile.id)
    _event(session, actor, AuditAction.VERSION_PUBLISHED, AuditTarget.PRODUCT_VERSION, version.id)
    _event(session, actor, AuditAction.VERSION_SELECTED, AuditTarget.PRODUCT_VERSION, version.id)
    if data.activate_product and product.state != Availability.AVAILABLE:
        set_product_state(session, actor, product_id, Availability.AVAILABLE)
    return version


def select_version(
    session: Session,
    actor: AdminActor,
    product_id: UUID,
    version_id: UUID | None,
) -> ProductVersion | None:
    """Explicitly select an available snapshot, or withdraw selection with None."""
    _authorize(session, actor, PermissionCode.PRICING_MANAGE)
    product = _product(session, product_id)
    version = None
    if version_id is not None:
        category = session.get(ProductCategory, product.category_id)
        if (
            product.state == Availability.ARCHIVED
            or category is None
            or category.state != Availability.AVAILABLE
        ):
            raise ValueError("Product is unavailable")
        version = session.get(ProductVersion, version_id)
        if version is None or version.product_id != product_id:
            raise LookupError("Product version not found")
        if version.availability != Availability.AVAILABLE:
            raise ValueError("Version is unavailable")
        require_configuration(session, version.id)
    session.execute(
        update(ProductVersion)
        .where(ProductVersion.product_id == product_id, ProductVersion.is_current.is_(True))
        .values(is_current=False)
    )
    if version is not None:
        version.is_current = True
    else:
        product.state = Availability.DISABLED
    session.flush()
    _event(
        session,
        actor,
        AuditAction.VERSION_SELECTED,
        AuditTarget.PRODUCT_VERSION if version is not None else AuditTarget.PRODUCT,
        version.id if version is not None else product_id,
    )
    return version


def list_enabled_categories(session: Session) -> list[ProductCategory]:
    return list(
        session.scalars(
            select(ProductCategory)
            .where(ProductCategory.state == Availability.AVAILABLE)
            .order_by(ProductCategory.display_order, ProductCategory.id)
        )
    )


def list_selectable_products(session: Session, category_id: UUID) -> list[Product]:
    return list(
        session.scalars(
            select(Product)
            .join(ProductCategory, Product.category_id == ProductCategory.id)
            .join(ProductVersion, ProductVersion.product_id == Product.id)
            .where(
                Product.category_id == category_id,
                Product.state == Availability.AVAILABLE,
                ProductCategory.state == Availability.AVAILABLE,
                ProductVersion.is_current.is_(True),
                ProductVersion.availability == Availability.AVAILABLE,
                _configured_version(),
            )
            .order_by(Product.name, Product.id)
        )
    )


def resolve_current_version(session: Session, product_id: UUID) -> ProductVersion | None:
    """One authoritative query: category, product and snapshot must all be available."""
    return session.scalar(
        select(ProductVersion)
        .join(Product, Product.id == ProductVersion.product_id)
        .join(ProductCategory, ProductCategory.id == Product.category_id)
        .where(
            Product.id == product_id,
            Product.state == Availability.AVAILABLE,
            ProductCategory.state == Availability.AVAILABLE,
            ProductVersion.is_current.is_(True),
            ProductVersion.availability == Availability.AVAILABLE,
            _configured_version(),
        )
        .execution_options(populate_existing=True)
    )


def _configured_version() -> ColumnElement[bool]:
    from flexvpn.models import (
        ProductProviderMapping,
        ProviderConnection,
        ProviderGroup,
        ProvisioningProfile,
    )

    return (
        select(ProductProviderMapping.id)
        .join(ProvisioningProfile, ProvisioningProfile.id == ProductProviderMapping.profile_id)
        .join(ProviderGroup, ProviderGroup.id == ProductProviderMapping.provider_group_id)
        .join(ProviderConnection, ProviderConnection.id == ProviderGroup.provider_connection_id)
        .where(
            ProductProviderMapping.product_version_id == ProductVersion.id,
            ProductProviderMapping.enabled.is_(True),
            ProvisioningProfile.enabled.is_(True),
            ProvisioningProfile.provider_group_id == ProviderGroup.id,
            ProvisioningProfile.provider_connection_id == ProviderConnection.id,
            ProviderGroup.enabled.is_(True),
            ProviderConnection.enabled.is_(True),
            ProviderGroup.verified_at.is_not(None),
            ProviderGroup.verified_origin == ProviderConnection.endpoint,
        )
        .exists()
    )


def require_configuration(session: Session, version_id: UUID) -> None:
    from flexvpn.models import ProductProviderMapping
    from flexvpn.provisioning import _profile

    mapping = session.scalar(
        select(ProductProviderMapping)
        .where(
            ProductProviderMapping.product_version_id == version_id,
            ProductProviderMapping.enabled.is_(True),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if mapping is None or mapping.profile_id is None:
        raise ValueError("Complete provisioning mapping required")
    profile = _profile(session, mapping.profile_id, lock=True)
    if profile.provider_group_id != mapping.provider_group_id:
        raise ValueError("Mapped Profile and Group must match")


def _current_configuration(session: Session, product_id: UUID) -> None:
    version = session.scalar(
        select(ProductVersion).where(
            ProductVersion.product_id == product_id,
            ProductVersion.is_current.is_(True),
            ProductVersion.availability == Availability.AVAILABLE,
        )
    )
    if version is None:
        raise ValueError("Activation requires a published mapped version")
    require_configuration(session, version.id)


def read_historical_version(
    session: Session,
    actor: AdminActor,
    version_id: UUID,
) -> ProductVersion:
    require_admin_permission(session, actor, PermissionCode.PRICING_READ)
    version = session.get(ProductVersion, version_id, populate_existing=True)
    if version is None:
        raise LookupError("Product version not found")
    return version


# ------------------------------------------------------------------ readiness (A1, Admin only)

# Why a product is not in the customer shop, in the selector's own order. Advisory reasons for
# later checkout stages (stock, bank, provider writes) are reported where they actually apply.
READINESS_LIMIT = 500


def product_readiness(session: Session, actor: AdminActor) -> list[dict[str, object]]:
    """Read-only, bounded explanation of catalog visibility; no endpoints, secrets or bank data.

    `sellable` is the authoritative selector (`resolve_current_version`); `reasons` only
    explains a False, so the two can never disagree silently (tested).
    """
    from flexvpn.models import (
        ProductInventory,
        ProductProviderMapping,
        ProviderConnection,
        ProviderGroup,
        ProvisioningProfile,
    )
    from flexvpn.traffic_units import NEW_UNIT

    require_admin_permission(session, actor, PermissionCode.CATALOG_READ)
    rows = session.execute(
        select(Product, ProductCategory)
        .join(ProductCategory, ProductCategory.id == Product.category_id)
        .where(Product.state != Availability.ARCHIVED)
        .order_by(ProductCategory.display_order, ProductCategory.id, Product.name, Product.id)
        .limit(READINESS_LIMIT)
    ).all()
    result: list[dict[str, object]] = []
    for product, category in rows:
        reasons: list[str] = []
        notes: list[str] = []
        if category.state != Availability.AVAILABLE:
            reasons.append(f"category_{category.state}")
        if product.state != Availability.AVAILABLE:
            reasons.append(f"product_{product.state}")
        version = session.scalar(
            select(ProductVersion).where(
                ProductVersion.product_id == product.id, ProductVersion.is_current.is_(True)
            )
        )
        if version is None:
            reasons.append("no_current_version")
        else:
            if version.traffic_unit_bytes != NEW_UNIT:
                notes.append("legacy_decimal_unit")
            mapping = session.scalar(
                select(ProductProviderMapping).where(
                    ProductProviderMapping.product_version_id == version.id,
                    ProductProviderMapping.enabled.is_(True),
                )
            )
            if mapping is None:
                reasons.append("no_mapping")
            else:
                profile = (
                    session.get(ProvisioningProfile, mapping.profile_id)
                    if mapping.profile_id
                    else None
                )
                group = session.get(ProviderGroup, mapping.provider_group_id)
                connection = (
                    session.get(ProviderConnection, group.provider_connection_id) if group else None
                )
                if profile is None:
                    reasons.append("profile_missing")
                elif not profile.enabled:
                    reasons.append("profile_disabled")
                if profile is not None and profile.provider_group_id != mapping.provider_group_id:
                    reasons.append("profile_group_mismatch")
                if group is None or not group.enabled:
                    reasons.append("group_disabled")
                elif group.verified_at is None:
                    reasons.append("group_unverified")
                if connection is None or not connection.enabled:
                    reasons.append("connection_disabled")
                elif not connection.new_services:
                    # Issue #78: a legacy (previous) or not-yet-switched panel takes no new
                    # purchases; its services keep their link and usage, never renewal.
                    reasons.append("connection_not_primary")
                elif (
                    group is not None
                    and group.verified_at is not None
                    and group.verified_origin != connection.endpoint
                ):
                    reasons.append("group_origin_mismatch")
                if (
                    profile is not None
                    and connection is not None
                    and profile.provider_connection_id != connection.id
                ):
                    reasons.append("profile_connection_mismatch")
        stock = session.get(ProductInventory, product.id)
        if stock is not None and stock.enabled and stock.available <= 0:
            notes.append("sold_out_at_checkout")
        sellable = resolve_current_version(session, product.id) is not None
        if not sellable and not reasons:
            reasons.append("unknown")  # selector and explanation disagree: never hidden
        result.append(
            {
                "product_id": product.id,
                "product_name": product.name,
                "product_state": product.state,
                "category_id": category.id,
                "category_name": category.name,
                "category_state": category.state,
                "version_number": version.version_number if version else None,
                "traffic_bytes": version.traffic_bytes if version else None,
                "traffic_unit_bytes": version.traffic_unit_bytes if version else None,
                "sellable": sellable,
                "reasons": [] if sellable else reasons,
                "notes": notes,
            }
        )
    return result


# ------------------------------------------ Issue #78 R6–R8 (spec §6.4): remove, restore, move


def _blocked(plan: RemovalPlan, archived: bool) -> RemovalPlan:
    if plan.outcome == "archive" and archived:
        return RemovalPlan(plan.outcome, plan.counts, plan.effects, "already_archived")
    return plan


def category_removal_plan(session: Session, category_id: UUID) -> RemovalPlan:
    """R6: delete an empty category; archive one with products (never a cascade)."""
    category = session.get(ProductCategory, category_id)
    if category is None:
        raise LookupError("Category not found")
    counts = {"products": count(session, Product, Product.category_id == category_id)}
    if history_free(counts, "products"):
        return RemovalPlan("delete", counts)
    plan = RemovalPlan("archive", counts, ("products_kept", "history_kept"))
    return _blocked(plan, category.state == Availability.ARCHIVED)


def remove_category(
    session: Session, actor: AdminActor, category_id: UUID, *, expected_outcome: str
) -> str:
    _authorize(session, actor, PermissionCode.CATALOG_MANAGE)
    category = _category(session, category_id)
    plan = category_removal_plan(session, category_id)
    check_expected(plan, expected_outcome)
    if plan.outcome == "archive":
        category.state = Availability.ARCHIVED
        session.flush()
        _event(session, actor, AuditAction.CATEGORY_ARCHIVED, AuditTarget.CATEGORY, category.id)
        return "archived"
    guarded_delete(session, lambda: session.delete(category))
    _event(session, actor, AuditAction.CATEGORY_DELETED, AuditTarget.CATEGORY, category_id)
    return "deleted"


def restore_category(session: Session, actor: AdminActor, category_id: UUID) -> ProductCategory:
    """G11 replaced: an archived category comes back disabled, never straight to sale."""
    from flexvpn.admin_directory import ManagementError

    _authorize(session, actor, PermissionCode.CATALOG_MANAGE)
    category = _category(session, category_id)
    if category.state != Availability.ARCHIVED:
        raise ManagementError("not_archived")
    category.state = Availability.DISABLED
    session.flush()
    _event(session, actor, AuditAction.CATEGORY_RESTORED, AuditTarget.CATEGORY, category.id)
    return category


def product_removal_plan(session: Session, product_id: UUID) -> RemovalPlan:
    """R7: delete a product with no version, order, offer, stock or sale history; else archive."""
    from flexvpn.models import (
        CheckoutOffer,
        ProductInventory,
        ProviderSaleHealth,
        ServiceOrder,
        TestOffer,
    )

    product = session.get(Product, product_id)
    if product is None:
        raise LookupError("Product not found")
    counts = {
        "versions": count(session, ProductVersion, ProductVersion.product_id == product_id),
        "orders": count(session, ServiceOrder, ServiceOrder.product_id == product_id),
        "offers": count(session, CheckoutOffer, CheckoutOffer.product_id == product_id),
        "inventory": count(session, ProductInventory, ProductInventory.product_id == product_id),
        "sale_health": count(
            session, ProviderSaleHealth, ProviderSaleHealth.product_id == product_id
        ),
        # A plan copied to another panel keeps its source (Issue #78 R9); a copy's own
        # provenance goes with it.
        "copies": count(session, ProductCopy, ProductCopy.source_product_id == product_id),
        "deliveries": count(
            session, CutoverFulfillmentHold, CutoverFulfillmentHold.product_id == product_id
        ),
        # Issue #101: the product's own test keeps its grants and history (archive, not delete).
        "tests": count(session, TestOffer, TestOffer.product_id == product_id),
    }
    if history_free(counts, *counts):
        return RemovalPlan("delete", counts)
    plan = RemovalPlan("archive", counts, ("history_kept", "orders_kept"))
    return _blocked(plan, product.state == Availability.ARCHIVED)


def remove_product(
    session: Session, actor: AdminActor, product_id: UUID, *, expected_outcome: str
) -> str:
    _authorize(session, actor, PermissionCode.CATALOG_MANAGE)
    product = _product(session, product_id)
    plan = product_removal_plan(session, product_id)
    check_expected(plan, expected_outcome)
    if plan.outcome == "archive":
        product.state = Availability.ARCHIVED
        session.flush()
        _event(session, actor, AuditAction.PRODUCT_ARCHIVED, AuditTarget.PRODUCT, product.id)
        return "archived"
    guarded_delete(session, lambda: session.delete(product))
    _event(session, actor, AuditAction.PRODUCT_DELETED, AuditTarget.PRODUCT, product_id)
    return "deleted"


def product_restore_blocker(session: Session, product: Product) -> str | None:
    category = session.get(ProductCategory, product.category_id)
    if category is None or category.state == Availability.ARCHIVED:
        return "category_archived"
    return None


def restore_product(session: Session, actor: AdminActor, product_id: UUID) -> Product:
    """G11 replaced: an archived product comes back disabled, after its category."""
    from flexvpn.admin_directory import ManagementError

    _authorize(session, actor, PermissionCode.CATALOG_MANAGE)
    product = _product(session, product_id)
    if product.state != Availability.ARCHIVED:
        raise ManagementError("not_archived")
    _category(session, product.category_id)
    blocker = product_restore_blocker(session, product)
    if blocker is not None:
        raise ManagementError(blocker)
    product.state = Availability.DISABLED
    session.flush()
    _event(session, actor, AuditAction.PRODUCT_RESTORED, AuditTarget.PRODUCT, product.id)
    return product


def move_product(
    session: Session,
    actor: AdminActor,
    product_id: UUID,
    *,
    category_id: UUID,
    expected_category_id: UUID,
) -> Product:
    """R7: move a product to another category. Orders and versions reference the product or
    version, never the category, so nothing sold changes; only shop navigation does."""
    from flexvpn.admin_directory import ManagementError, Stale

    _authorize(session, actor, PermissionCode.CATALOG_MANAGE)
    product = _product(session, product_id)
    if product.category_id != expected_category_id:
        raise Stale()
    if product.category_id == category_id:
        raise ManagementError("unchanged")
    if product.state == Availability.ARCHIVED:
        raise ManagementError("product_archived")
    target = _category(session, category_id)
    if target.state == Availability.ARCHIVED:
        raise ManagementError("category_archived")
    product.category_id = category_id
    session.flush()
    _event(session, actor, AuditAction.PRODUCT_MOVED, AuditTarget.PRODUCT, product.id)
    return product


def _version_mappings(session: Session, version_id: UUID) -> list[UUID]:
    from flexvpn.models import ProductProviderMapping

    return list(
        session.scalars(
            select(ProductProviderMapping.id).where(
                ProductProviderMapping.product_version_id == version_id
            )
        )
    )


def version_removal_plan(session: Session, version_id: UUID) -> RemovalPlan:
    """R8: delete a version nothing ever used (nor its provider mappings); archive any other.

    Removing the current version first withdraws the selection, as `select_version(None)`
    does: the product stays disabled until another version is selected."""
    from flexvpn.models import (
        CheckoutOffer,
        OrderProviderSelection,
        ResellerPrice,
        ServiceOrder,
        SubscriptionTerm,
    )

    version = session.get(ProductVersion, version_id)
    if version is None:
        raise LookupError("Product version not found")
    mappings = _version_mappings(session, version_id)
    counts = {
        "orders": count(session, ServiceOrder, ServiceOrder.product_version_id == version_id),
        "offers": count(session, CheckoutOffer, CheckoutOffer.product_version_id == version_id),
        "subscriptions": count(
            session,
            SubscriptionTerm,
            or_(
                SubscriptionTerm.product_version_id == version_id,
                SubscriptionTerm.mapping_id.in_(mappings),
            ),
        ),
        "reseller_prices": count(
            session, ResellerPrice, ResellerPrice.product_version_id == version_id
        ),
        "selections": count(
            session,
            OrderProviderSelection,
            or_(
                OrderProviderSelection.product_version_id == version_id,
                OrderProviderSelection.mapping_id.in_(mappings),
            ),
        ),
        "copies": count(session, ProductCopy, ProductCopy.source_version_id == version_id),
    }
    effects = ["current_withdrawn"] if version.is_current else []
    if history_free(counts, *counts):
        if mappings:
            effects.append("provider_mappings_deleted")
        return RemovalPlan("delete", {**counts, "provider_mappings": len(mappings)}, tuple(effects))
    effects += ["orders_kept", "history_kept"]
    plan = RemovalPlan("archive", counts, tuple(effects))
    return _blocked(plan, version.availability == Availability.ARCHIVED)


def remove_version(
    session: Session, actor: AdminActor, version_id: UUID, *, expected_outcome: str
) -> str:
    from flexvpn.models import ProductProviderMapping

    _authorize(session, actor, PermissionCode.PRICING_MANAGE)
    version = session.get(ProductVersion, version_id)
    if version is None:
        raise LookupError("Product version not found")
    # The product row serializes numbering and selection with publish/select.
    product = _product(session, version.product_id)
    version = session.get(ProductVersion, version_id, with_for_update=True, populate_existing=True)
    assert version is not None
    plan = version_removal_plan(session, version_id)
    check_expected(plan, expected_outcome)
    if version.is_current:
        version.is_current = False
        if product.state != Availability.ARCHIVED:
            product.state = Availability.DISABLED
        session.flush()
        _event(session, actor, AuditAction.VERSION_SELECTED, AuditTarget.PRODUCT, product.id)
    if plan.outcome == "archive":
        version.availability = Availability.ARCHIVED
        session.flush()
        _event(
            session, actor, AuditAction.VERSION_ARCHIVED, AuditTarget.PRODUCT_VERSION, version.id
        )
        return "archived"

    def drop() -> None:
        session.execute(
            delete(ProductProviderMapping).where(
                ProductProviderMapping.product_version_id == version_id
            )
        )
        session.delete(version)

    guarded_delete(session, drop)
    _event(session, actor, AuditAction.VERSION_DELETED, AuditTarget.PRODUCT_VERSION, version_id)
    return "deleted"


# ------------------------------------------ Issue #101: product destination (Group or Inbound)


def change_destination(
    session: Session, actor: AdminActor, product_id: UUID, group_id: UUID
) -> ProductVersion:
    """Sell a product on another destination (a PasarGuard Group or an X-UI Inbound of the
    connection taking new services of that type). The same terms are published as a new version
    with that destination: only NEW sales use it; earlier orders, services, renewals and tests
    keep their recorded destination. One backend path for the Telegram admin and Flex OS, with
    their RBAC (pricing and providers) and the usual audit records."""
    from flexvpn.models import ProviderConnection, ProviderGroup, ProvisioningProfile
    from flexvpn.provider_config import enabled_group, require_new_services
    from flexvpn.traffic_units import NEW_UNIT

    _authorize(session, actor, PermissionCode.PRICING_MANAGE)
    require_admin_permission(session, actor, PermissionCode.PROVIDERS_MANAGE)
    _product(session, product_id)
    current = session.scalar(
        select(ProductVersion)
        .where(ProductVersion.product_id == product_id, ProductVersion.is_current.is_(True))
        .options(undefer(ProductVersion.traffic_unit_bytes))
        .with_for_update()
    )
    if current is None:
        raise ValueError("A published plan is required")
    if current.traffic_unit_bytes != NEW_UNIT:
        # A plan sold in decimal gigabytes is republished from Flex OS (its cost unit differs).
        raise ValueError("Legacy unit plan: publish a new version instead")
    group: ProviderGroup = enabled_group(session, group_id)
    if group.verified_at is None:
        raise ValueError("Destination not verified by a synchronization")
    connection = session.get(ProviderConnection, group.provider_connection_id)
    assert connection is not None
    if group.verified_origin != connection.endpoint:
        raise ValueError("Destination not verified by a synchronization")
    require_new_services(session, connection.id)
    profile = session.scalar(
        select(ProvisioningProfile)
        .where(
            ProvisioningProfile.provider_group_id == group.id,
            ProvisioningProfile.provider_connection_id == connection.id,
            ProvisioningProfile.enabled.is_(True),
        )
        .order_by(ProvisioningProfile.display_order, ProvisioningProfile.created_at)
        .limit(1)
    )
    if profile is None:
        from flexvpn.test_offers import ProfileInput, save_profile

        profile = save_profile(
            session,
            actor,
            ProfileInput(
                label=group.name,
                provider_connection_id=connection.id,
                provider_group_id=group.id,
            ),
        )
    return publish_version(
        session,
        actor,
        product_id,
        VersionInput(
            duration_days=current.duration_days,
            traffic_bytes=current.traffic_bytes,
            selling_price_rials=current.selling_price_rials,
            cost_per_gb_rials=current.cost_per_gb_rials,
            profile_id=profile.id,
        ),
    )
