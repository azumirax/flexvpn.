"""Minimal authenticated administration primitives, with existing cookie/CSRF ingress."""

from collections.abc import Iterator
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn import catalog
from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.admin_auth import AdminDatabase, CurrentAdmin
from flexvpn.admin_sessions import AuthenticationRequired, require_admin_permission
from flexvpn.models import Product, ProductCategory, ProductVersion

router = APIRouter(prefix="/admin/catalog", tags=["catalog"])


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
    session: CatalogDatabase, actor: CurrentAdmin, include_unavailable: bool = False
) -> list[ProductCategory]:
    require_admin_permission(session, actor, PermissionCode.CATALOG_READ)
    if include_unavailable:
        return list(
            session.scalars(
                select(ProductCategory).order_by(ProductCategory.display_order, ProductCategory.id)
            )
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
) -> list[Product]:
    require_admin_permission(session, actor, PermissionCode.CATALOG_READ)
    if include_unavailable:
        return list(
            session.scalars(
                select(Product)
                .where(Product.category_id == category_id)
                .order_by(Product.name, Product.id)
            )
        )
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
    product_id: UUID, session: CatalogDatabase, actor: CurrentAdmin
) -> list[ProductVersion]:
    require_admin_permission(session, actor, PermissionCode.PRICING_READ)
    return list(
        session.scalars(
            select(ProductVersion)
            .where(ProductVersion.product_id == product_id)
            .order_by(ProductVersion.version_number)
        )
    )


@router.get("/readiness", response_model=list[ReadinessView])
def readiness(session: CatalogDatabase, actor: CurrentAdmin) -> list[dict[str, object]]:
    return catalog.product_readiness(session, actor)


@router.get("/versions/{version_id}", response_model=VersionView)
def historical_version(
    version_id: UUID, session: CatalogDatabase, actor: CurrentAdmin
) -> ProductVersion:
    return catalog.read_historical_version(session, actor, version_id)
