"""Authoritative base catalog; writes and their audit share the caller's transaction."""

from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.models import Product, ProductCategory, ProductVersion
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


class ProductInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)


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


def _authorize(session: Session, actor: AuthenticatedAdmin, permission: PermissionCode) -> None:
    if not session.in_transaction():
        raise ValueError("Catalog management requires a caller-owned transaction")
    require_admin_permission(session, actor, permission)


def _event(
    session: Session,
    actor: AuthenticatedAdmin,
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
    actor: AuthenticatedAdmin,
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
    actor: AuthenticatedAdmin,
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
    actor: AuthenticatedAdmin,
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
    actor: AuthenticatedAdmin,
    product_id: UUID,
    data: ProductInput,
) -> Product:
    _authorize(session, actor, PermissionCode.CATALOG_MANAGE)
    product = _product(session, product_id)
    if product.state == Availability.ARCHIVED:
        raise ValueError("Archived product is read-only")
    product.name = data.name
    session.flush()
    _event(session, actor, AuditAction.PRODUCT_UPDATED, AuditTarget.PRODUCT, product.id)
    return product


def set_category_state(
    session: Session,
    actor: AuthenticatedAdmin,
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
    actor: AuthenticatedAdmin,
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
    actor: AuthenticatedAdmin,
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
    actor: AuthenticatedAdmin,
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
    actor: AuthenticatedAdmin,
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


def product_readiness(session: Session, actor: AuthenticatedAdmin) -> list[dict[str, object]]:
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
