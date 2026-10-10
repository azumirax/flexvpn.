"""Admin reseller management: eligibility of existing customers and per-version reseller prices.

Reads need `resellers.read`; mutations need `resellers.manage` (CSRF via the cookie session,
Idempotency-Key replay, optimistic revision). Eligibility never grants Admin access. The preview
uses the same `reseller_pricing.quote` as order creation and writes nothing.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ColumnElement, and_, func, select, true
from sqlalchemy.orm import Session

from flexvpn import reseller_pricing
from flexvpn.access import PermissionCode
from flexvpn.admin_auth import CurrentAdmin
from flexvpn.admin_directory import MAX_PAGE_SIZE, Page
from flexvpn.admin_management_api import Database
from flexvpn.admin_sessions import require_admin_permission
from flexvpn.catalog import resolve_current_version
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.models import (
    Product,
    ProductCategory,
    ProductVersion,
    Reseller,
    ResellerPrice,
    TelegramIdentity,
    User,
)

router = APIRouter(prefix="/admin", tags=["admin resellers"])
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]
PageNumber = Annotated[int, Query(ge=1, le=10_000)]
PageSize = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Revision = Annotated[int, Field(strict=True, ge=0, le=2**31 - 1)]


class ResellerView(BaseModel):
    user_id: UUID
    telegram_id: int | None
    username: str | None
    customer_active: bool
    reseller_active: bool
    # 0 when the customer has never been a reseller.
    revision: int
    updated_at: datetime | None


def _view(session: Session, user_id: UUID) -> ResellerView:
    user = session.get(User, user_id)
    if user is None:
        raise LookupError("Customer not found")
    identity = session.scalar(select(TelegramIdentity).where(TelegramIdentity.user_id == user_id))
    row = session.get(Reseller, user_id, populate_existing=True)
    return ResellerView(
        user_id=user_id,
        telegram_id=identity.telegram_id if identity else None,
        username=identity.username if identity else None,
        customer_active=user.is_active and identity is not None,
        reseller_active=bool(row and row.active),
        revision=row.revision if row else 0,
        updated_at=row.updated_at if row else None,
    )


@router.get("/resellers")
def list_resellers(
    session: Database,
    actor: CurrentAdmin,
    page: PageNumber = 1,
    page_size: PageSize = 25,
    status: Literal["active", "revoked"] | None = None,
) -> Page[ResellerView]:
    require_admin_permission(session, actor, PermissionCode.RESELLERS_READ)
    where: ColumnElement[bool] = true()
    if status:
        where = Reseller.active.is_(status == "active")
    total = session.scalar(select(func.count()).select_from(Reseller).where(where)) or 0
    ids = session.scalars(
        select(Reseller.user_id)
        .where(where)
        .order_by(Reseller.updated_at.desc(), Reseller.user_id)
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    return Page(
        items=[_view(session, user_id) for user_id in ids],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/resellers/resolve")
def resolve_customer(
    session: Database,
    actor: CurrentAdmin,
    telegram_id: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
    username: Annotated[str | None, Query(min_length=1, max_length=33, pattern=r"^@?\w+$")] = None,
) -> ResellerView:
    """Find one existing customer by an authoritative Telegram identifier (exact match)."""
    require_admin_permission(session, actor, PermissionCode.RESELLERS_READ)
    if (telegram_id is None) == (username is None):
        raise LookupError("Exactly one identifier is required")
    query = select(TelegramIdentity.user_id)
    if telegram_id is not None:
        query = query.where(TelegramIdentity.telegram_id == telegram_id)
    else:
        assert username is not None
        query = query.where(
            func.lower(TelegramIdentity.username) == username.removeprefix("@").lower()
        )
    user_id = session.scalar(query)
    if user_id is None:
        raise LookupError("Customer not found")
    return _view(session, user_id)


class EligibilityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool = Field(strict=True)
    expected_revision: Revision


@router.post("/resellers/{user_id}")
def set_eligibility(
    user_id: UUID, data: EligibilityInput, key: Key, session: Database, actor: CurrentAdmin
) -> ResellerView:
    require_admin_permission(session, actor, PermissionCode.RESELLERS_MANAGE)

    def effect() -> Outcome:
        reseller_pricing.set_reseller(
            session,
            actor.admin_id,
            user_id,
            active=data.active,
            expected_revision=data.expected_revision,
        )
        return Outcome("reseller", user_id)

    execute_once(
        session,
        scope=f"admin.reseller.{actor.admin_id}",
        key=key,
        request={"user_id": str(user_id), **data.model_dump(mode="json")},
        effect=effect,
    )
    return _view(session, user_id)


class PriceView(BaseModel):
    id: UUID
    revision: int
    price_rial: int | None
    list_price_rial: int
    is_current: bool
    created_at: datetime


class PlanPriceView(BaseModel):
    product_id: UUID
    product_name: str
    category_name: str
    selectable: bool
    version_id: UUID
    version_number: int
    traffic_bytes: int
    duration_days: int
    list_price_rial: int
    reseller: PriceView | None


def _price_view(row: ResellerPrice | None) -> PriceView | None:
    if row is None:
        return None
    return PriceView(
        id=row.id,
        revision=row.revision,
        price_rial=row.price_rial,
        list_price_rial=row.list_price_rial,
        is_current=row.is_current,
        created_at=row.created_at,
    )


@router.get("/reseller-prices")
def list_prices(
    session: Database,
    actor: CurrentAdmin,
    page: PageNumber = 1,
    page_size: PageSize = 25,
) -> Page[PlanPriceView]:
    """Each product's current version with its current reseller price revision (if any)."""
    require_admin_permission(session, actor, PermissionCode.RESELLERS_READ)
    where = and_(ProductVersion.is_current.is_(True))
    total = session.scalar(select(func.count()).select_from(ProductVersion).where(where)) or 0
    rows = session.execute(
        select(Product, ProductCategory.name, ProductVersion, ResellerPrice)
        .join(ProductVersion, ProductVersion.product_id == Product.id)
        .join(ProductCategory, ProductCategory.id == Product.category_id)
        .outerjoin(
            ResellerPrice,
            and_(
                ResellerPrice.product_version_id == ProductVersion.id,
                ResellerPrice.is_current.is_(True),
            ),
        )
        .where(where)
        .order_by(ProductCategory.name, Product.name, Product.id)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).tuples()
    return Page(
        items=[
            PlanPriceView(
                product_id=product.id,
                product_name=product.name,
                category_name=category,
                selectable=resolve_current_version(session, product.id) is not None,
                version_id=version.id,
                version_number=version.version_number,
                traffic_bytes=version.traffic_bytes,
                duration_days=version.duration_days,
                list_price_rial=version.selling_price_rials,
                reseller=_price_view(price),
            )
            for product, category, version, price in rows
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


class PriceHistoryItem(PriceView):
    version_id: UUID
    version_number: int


@router.get("/reseller-prices/{product_id}")
def price_history(
    product_id: UUID, session: Database, actor: CurrentAdmin
) -> list[PriceHistoryItem]:
    """All revisions across every version of one product, newest first (bounded)."""
    require_admin_permission(session, actor, PermissionCode.RESELLERS_READ)
    if session.get(Product, product_id) is None:
        raise LookupError("Product not found")
    rows = session.execute(
        select(ResellerPrice, ProductVersion.version_number)
        .join(ProductVersion, ProductVersion.id == ResellerPrice.product_version_id)
        .where(ProductVersion.product_id == product_id)
        .order_by(ResellerPrice.created_at.desc(), ResellerPrice.id)
        .limit(200)
    ).tuples()
    result = []
    for row, number in rows:
        view = _price_view(row)
        assert view is not None
        result.append(
            PriceHistoryItem(
                **view.model_dump(), version_id=row.product_version_id, version_number=number
            )
        )
    return result


class PriceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_version_id: UUID
    expected_revision: Revision
    # Canonical integer rials; null removes the reseller price (ordinary price applies).
    price_rial: int | None = Field(strict=True, gt=0, le=2**63 - 1)


@router.post("/reseller-prices/{product_id}")
def set_price(
    product_id: UUID, data: PriceInput, key: Key, session: Database, actor: CurrentAdmin
) -> PriceView:
    require_admin_permission(session, actor, PermissionCode.RESELLERS_MANAGE)

    def effect() -> Outcome:
        row = reseller_pricing.set_price(
            session,
            actor.admin_id,
            product_id,
            version_id=data.product_version_id,
            expected_revision=data.expected_revision,
            price_rial=data.price_rial,
        )
        return Outcome("reseller_price", row.id)

    result = execute_once(
        session,
        scope=f"admin.reseller-price.{actor.admin_id}",
        key=key,
        request={"product_id": str(product_id), **data.model_dump(mode="json")},
        effect=effect,
    )
    view = _price_view(session.get(ResellerPrice, result.result_id))
    assert view is not None
    return view


class QuotePreview(BaseModel):
    product_id: UUID
    version_id: UUID | None
    available: bool
    reseller_active: bool
    reseller_price_rial: int | None
    list_price_rial: int | None
    price_rial: int | None
    policy: str | None


@router.get("/resellers/preview")
def preview_quote(
    user_id: UUID, product_id: UUID, session: Database, actor: CurrentAdmin
) -> QuotePreview:
    """What a new order by this purchaser would cost now; creates no order or wallet effect."""
    require_admin_permission(session, actor, PermissionCode.RESELLERS_READ)
    if session.get(User, user_id) is None or session.get(Product, product_id) is None:
        raise LookupError("Not found")
    active = reseller_pricing.is_active_reseller(session, user_id)
    version = resolve_current_version(session, product_id)
    if version is None:
        return QuotePreview(
            product_id=product_id,
            version_id=None,
            available=False,
            reseller_active=active,
            reseller_price_rial=None,
            list_price_rial=None,
            price_rial=None,
            policy=None,
        )
    configured = reseller_pricing.current_price(session, version.id)
    quote = reseller_pricing.quote(session, user_id, version)
    return QuotePreview(
        product_id=product_id,
        version_id=version.id,
        available=True,
        reseller_active=active,
        reseller_price_rial=configured.price_rial if configured else None,
        list_price_rial=quote.list_price_rial,
        price_rial=quote.price_rial,
        policy=quote.policy.value,
    )
