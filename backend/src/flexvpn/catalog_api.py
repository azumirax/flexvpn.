"""Minimal authenticated administration primitives, with existing cookie/CSRF ingress."""

from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn import catalog
from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.admin_auth import AdminDatabase, CurrentAdmin
from flexvpn.admin_sessions import AuthenticationRequired, require_admin_permission
from flexvpn.models import Product, ProductCategory, ProductVersion

router = APIRouter(prefix="/admin/catalog", tags=["catalog"])
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]


def catalog_database(session: AdminDatabase) -> Iterator[Session]:
    try:
        yield session
    except AuthenticationRequired:
        raise HTTPException(401, "Admin authentication required") from None
    except PermissionDenied:
        raise HTTPException(403, "Admin permission required") from None
    except LookupError:
        raise HTTPException(404, "Catalog record not found") from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from None


CatalogDatabase = Annotated[Session, Depends(catalog_database, scope="function")]


class CategoryView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    description: str | None
    display_order: int
    state: str
    created_at: datetime
    updated_at: datetime


class ProductView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    category_id: UUID
    name: str
    state: str
    created_at: datetime
    updated_at: datetime


class VersionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    product_id: UUID
    version_number: int
    duration_days: int
    traffic_bytes: int
    selling_price_rials: int
    cost_per_gb_rials: int
    traffic_unit_bytes: int
    availability: str
    is_current: bool
    created_at: datetime


class StateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: catalog.Availability
    # The state the editor saw: a stale or repeated submit gets 409 instead of a silent change.
    expected_state: catalog.Availability | None = None


class ReadinessView(BaseModel):
    product_id: UUID
    product_name: str
    product_state: str
    category_id: UUID
    category_name: str
    category_state: str
    version_number: int | None
    traffic_bytes: int | None
    traffic_unit_bytes: int | None
    sellable: bool
    reasons: list[str]
    notes: list[str]


class SelectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_id: UUID | None


@router.get("/categories", response_model=list[CategoryView])
def categories(
    session: CatalogDatabase,
    actor: CurrentAdmin,
    include_unavailable: bool = False,
    include_archived: bool = False,
) -> list[ProductCategory]:
    require_admin_permission(session, actor, PermissionCode.CATALOG_READ)
    if include_unavailable:
        # Issue #78: archived categories appear only through the archive filter.
        query = select(ProductCategory)
        if not include_archived:
            query = query.where(ProductCategory.state != catalog.Availability.ARCHIVED)
        return list(
            session.scalars(query.order_by(ProductCategory.display_order, ProductCategory.id))
        )
    return catalog.list_enabled_categories(session)


@router.post("/categories", response_model=CategoryView, status_code=201)
def create_category(
    data: catalog.CategoryInput, session: CatalogDatabase, actor: CurrentAdmin
) -> ProductCategory:
    return catalog.create_category(session, actor, data)


@router.post("/categories/{category_id}/details", response_model=CategoryView)
def update_category(
    category_id: UUID, data: catalog.CategoryInput, session: CatalogDatabase, actor: CurrentAdmin
) -> ProductCategory:
    return catalog.update_category(session, actor, category_id, data)


@router.post("/categories/{category_id}/state", response_model=CategoryView)
def category_state(
    category_id: UUID, data: StateInput, session: CatalogDatabase, actor: CurrentAdmin
) -> ProductCategory:
    return catalog.set_category_state(session, actor, category_id, data.state)


@router.get("/categories/{category_id}/products", response_model=list[ProductView])
def products(
    category_id: UUID,
    session: CatalogDatabase,
    actor: CurrentAdmin,
    include_unavailable: bool = False,
    include_archived: bool = False,
) -> list[Product]:
    require_admin_permission(session, actor, PermissionCode.CATALOG_READ)
    if include_unavailable:
        query = select(Product).where(Product.category_id == category_id)
        if not include_archived:
            query = query.where(Product.state != catalog.Availability.ARCHIVED)
        return list(session.scalars(query.order_by(Product.name, Product.id)))
    return catalog.list_selectable_products(session, category_id)


@router.get("/products/{product_id}", response_model=ProductView)
def product_detail(product_id: UUID, session: CatalogDatabase, actor: CurrentAdmin) -> Product:
    require_admin_permission(session, actor, PermissionCode.CATALOG_READ)
    product = session.get(Product, product_id, populate_existing=True)
    if product is None:
        raise LookupError("Product not found")
    return product


@router.post("/categories/{category_id}/products", response_model=ProductView, status_code=201)
def create_product(
    category_id: UUID, data: catalog.ProductInput, session: CatalogDatabase, actor: CurrentAdmin
) -> Product:
    return catalog.create_product(session, actor, category_id, data)


@router.post("/products/{product_id}/details", response_model=ProductView)
def update_product(
    product_id: UUID, data: catalog.ProductInput, session: CatalogDatabase, actor: CurrentAdmin
) -> Product:
    return catalog.update_product(session, actor, product_id, data)


@router.post("/products/{product_id}/state", response_model=ProductView)
def product_state(
    product_id: UUID, data: StateInput, session: CatalogDatabase, actor: CurrentAdmin
) -> Product:
    return catalog.set_product_state(
        session, actor, product_id, data.state, expected=data.expected_state
    )


@router.post("/products/{product_id}/versions", response_model=VersionView, status_code=201)
def publish_version(
    product_id: UUID, data: catalog.VersionInput, session: CatalogDatabase, actor: CurrentAdmin
) -> ProductVersion:
    return catalog.publish_version(session, actor, product_id, data)


class DestinationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_group_id: UUID


@router.post("/products/{product_id}/destination", response_model=VersionView, status_code=201)
def change_destination(
    product_id: UUID, data: DestinationInput, session: CatalogDatabase, actor: CurrentAdmin
) -> ProductVersion:
    """Issue #101: sell the product on another Group or X-UI Inbound (new sales only)."""
    return catalog.change_destination(session, actor, product_id, data.provider_group_id)


@router.post("/products/{product_id}/selection", response_model=VersionView | None)
def select_version(
    product_id: UUID, data: SelectionInput, session: CatalogDatabase, actor: CurrentAdmin
) -> ProductVersion | None:
    return catalog.select_version(session, actor, product_id, data.version_id)


@router.get("/products/{product_id}/current", response_model=VersionView)
def current_version(
    product_id: UUID, session: CatalogDatabase, actor: CurrentAdmin
) -> ProductVersion:
    require_admin_permission(session, actor, PermissionCode.PRICING_READ)
    version = catalog.resolve_current_version(session, product_id)
    if version is None:
        raise LookupError("No selectable version")
    return version


@router.get("/products/{product_id}/versions", response_model=list[VersionView])
def versions(
    product_id: UUID, session: CatalogDatabase, actor: CurrentAdmin, include_archived: bool = False
) -> list[ProductVersion]:
    require_admin_permission(session, actor, PermissionCode.PRICING_READ)
    query = select(ProductVersion).where(ProductVersion.product_id == product_id)
    if not include_archived:
        query = query.where(ProductVersion.availability != catalog.Availability.ARCHIVED)
    return list(session.scalars(query.order_by(ProductVersion.version_number)))


@router.get("/readiness", response_model=list[ReadinessView])
def readiness(session: CatalogDatabase, actor: CurrentAdmin) -> list[dict[str, object]]:
    return catalog.product_readiness(session, actor)


@router.get("/versions/{version_id}", response_model=VersionView)
def historical_version(
    version_id: UUID, session: CatalogDatabase, actor: CurrentAdmin
) -> ProductVersion:
    return catalog.read_historical_version(session, actor, version_id)


# ------------------------------------------- Issue #78 R6–R8 (spec §6.4): remove, restore, move


class RemoveInput(BaseModel):
    """The outcome the admin was shown; any other outcome now is refused as ``stale``."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_outcome: Literal["delete", "archive"]
    reason: str | None = Field(default=None, max_length=1000)


class RestoreInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str | None = Field(default=None, max_length=1000)


class MoveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category_id: UUID
    expected_category_id: UUID


def _once(
    session: Session,
    actor: CurrentAdmin,
    scope: str,
    key: str,
    identity: UUID,
    request: dict[str, object],
    effect: Callable[[], str],
) -> dict[str, object]:
    from flexvpn.idempotency import Outcome, execute_once

    outcome = execute_once(
        session,
        scope=f"{scope}.{actor.admin_id}",
        key=key,
        request={"id": str(identity), **request},
        effect=lambda: Outcome(f"catalog.{effect()}", identity),
    )
    return {"id": identity, "outcome": outcome.result_type.removeprefix("catalog.")}


@router.get("/categories/{category_id}/removal")
def category_removal(
    category_id: UUID, session: CatalogDatabase, actor: CurrentAdmin
) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.CATALOG_MANAGE)
    return catalog.category_removal_plan(session, category_id).view()


@router.post("/categories/{category_id}/remove")
def remove_category(
    category_id: UUID, data: RemoveInput, key: Key, session: CatalogDatabase, actor: CurrentAdmin
) -> dict[str, object]:
    return _once(
        session,
        actor,
        "catalog.category.remove",
        key,
        category_id,
        data.model_dump(mode="json"),
        lambda: catalog.remove_category(
            session, actor, category_id, expected_outcome=data.expected_outcome
        ),
    )


@router.post("/categories/{category_id}/restore")
def restore_category(
    category_id: UUID, data: RestoreInput, key: Key, session: CatalogDatabase, actor: CurrentAdmin
) -> dict[str, object]:
    def effect() -> str:
        catalog.restore_category(session, actor, category_id)
        return "restored"

    return _once(
        session,
        actor,
        "catalog.category.restore",
        key,
        category_id,
        data.model_dump(mode="json"),
        effect,
    )


@router.get("/products/{product_id}/removal")
def product_removal(
    product_id: UUID, session: CatalogDatabase, actor: CurrentAdmin
) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.CATALOG_MANAGE)
    return catalog.product_removal_plan(session, product_id).view()


@router.post("/products/{product_id}/remove")
def remove_product(
    product_id: UUID, data: RemoveInput, key: Key, session: CatalogDatabase, actor: CurrentAdmin
) -> dict[str, object]:
    return _once(
        session,
        actor,
        "catalog.product.remove",
        key,
        product_id,
        data.model_dump(mode="json"),
        lambda: catalog.remove_product(
            session, actor, product_id, expected_outcome=data.expected_outcome
        ),
    )


@router.post("/products/{product_id}/restore")
def restore_product(
    product_id: UUID, data: RestoreInput, key: Key, session: CatalogDatabase, actor: CurrentAdmin
) -> dict[str, object]:
    def effect() -> str:
        catalog.restore_product(session, actor, product_id)
        return "restored"

    return _once(
        session,
        actor,
        "catalog.product.restore",
        key,
        product_id,
        data.model_dump(mode="json"),
        effect,
    )


@router.post("/products/{product_id}/category", response_model=ProductView)
def move_product(
    product_id: UUID, data: MoveInput, session: CatalogDatabase, actor: CurrentAdmin
) -> Product:
    return catalog.move_product(
        session,
        actor,
        product_id,
        category_id=data.category_id,
        expected_category_id=data.expected_category_id,
    )


@router.get("/versions/{version_id}/removal")
def version_removal(
    version_id: UUID, session: CatalogDatabase, actor: CurrentAdmin
) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.PRICING_MANAGE)
    return catalog.version_removal_plan(session, version_id).view()


@router.post("/versions/{version_id}/remove")
def remove_version(
    version_id: UUID, data: RemoveInput, key: Key, session: CatalogDatabase, actor: CurrentAdmin
) -> dict[str, object]:
    return _once(
        session,
        actor,
        "catalog.version.remove",
        key,
        version_id,
        data.model_dump(mode="json"),
        lambda: catalog.remove_version(
            session, actor, version_id, expected_outcome=data.expected_outcome
        ),
    )
