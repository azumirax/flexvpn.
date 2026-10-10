"""Reseller eligibility and per-version reseller prices (owner decisions R1-R3).

`quote` is the single price-selection policy for every order-creation route and price preview.
Eligibility belongs to the purchaser, never the beneficiary. A reseller price is attached to one
immutable product version, so a newly published version never inherits an older price; a
version without a reseller price quotes the ordinary catalog price. Orders freeze the selected
revision (`ServiceOrder.reseller_price_id`); later changes only affect new quotes.
"""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode, require_permission
from flexvpn.admin_directory import ManagementError, Stale
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.identity import require_verified_user
from flexvpn.ledger import require_transaction
from flexvpn.models import Product, ProductVersion, Reseller, ResellerPrice

MAX_RIAL = 2**63 - 1


class PricePolicy(StrEnum):
    CATALOG = "catalog_version"
    RESELLER = "reseller_price"


@dataclass(frozen=True)
class Quote:
    price_rial: int
    list_price_rial: int
    policy: PricePolicy
    reseller_price_id: UUID | None


class ResellerDiscountUnavailable(ValueError):
    code = "reseller_discount_unavailable"

    def __init__(self) -> None:
        super().__init__("کد تخفیف روی قیمت ویژهٔ نمایندگان اعمال نمی‌شود.")


def is_active_reseller(session: Session, user_id: UUID, *, lock: bool = False) -> bool:
    query = select(Reseller.active).where(Reseller.user_id == user_id)
    if lock:
        # Shares the row with other quotes; revocation waits for in-flight quotes to commit.
        query = query.with_for_update(read=True)
    return bool(session.scalar(query.execution_options(populate_existing=True)))


def current_price(
    session: Session, version_id: UUID, *, lock: bool = False
) -> ResellerPrice | None:
    query = select(ResellerPrice).where(
        ResellerPrice.product_version_id == version_id, ResellerPrice.is_current.is_(True)
    )
    if lock:
        query = query.with_for_update(read=True)
    return session.scalar(query.execution_options(populate_existing=True))


def quote(
    session: Session, purchaser_user_id: UUID, version: ProductVersion, *, lock: bool = False
) -> Quote:
    """Authoritative price for this purchaser and immutable version; `lock` when ordering."""
    ordinary = Quote(
        version.selling_price_rials, version.selling_price_rials, PricePolicy.CATALOG, None
    )
    if not is_active_reseller(session, purchaser_user_id, lock=lock):
        return ordinary
    price = current_price(session, version.id, lock=lock)
    if price is None or price.price_rial is None:
        return ordinary
    return Quote(price.price_rial, version.selling_price_rials, PricePolicy.RESELLER, price.id)


def set_reseller(
    session: Session, admin_id: UUID, user_id: UUID, *, active: bool, expected_revision: int
) -> Reseller:
    """Grant or revoke eligibility; `expected_revision` 0 means "not yet a reseller"."""
    require_transaction(session)
    require_permission(session, admin_id, PermissionCode.RESELLERS_MANAGE)
    if type(active) is not bool:
        raise TypeError("active must be boolean")
    row = session.scalar(
        select(Reseller)
        .where(Reseller.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (row.revision if row else 0) != expected_revision:
        raise Stale()
    if active:
        try:
            require_verified_user(session, user_id)
        except PermissionError:
            raise ManagementError("identity_inactive") from None
    if row is None:
        if not active:
            raise ManagementError("unavailable")
        row = Reseller(user_id=user_id, active=True, revision=1, changed_by_admin_id=admin_id)
        session.add(row)
    else:
        if row.active == active:
            raise ManagementError("unavailable")
        row.active, row.revision, row.changed_by_admin_id = active, row.revision + 1, admin_id
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=admin_id,
        action=AuditAction.RESELLER_CHANGED,
        target_type=AuditTarget.RESELLER,
        target_id=user_id,
    )
    return row


def set_price(
    session: Session,
    admin_id: UUID,
    product_id: UUID,
    *,
    version_id: UUID,
    expected_revision: int,
    price_rial: int | None,
) -> ResellerPrice:
    """Append a revision for the product's current version; `None` clears the reseller price.

    The editor names the version and revision it read, so a newly published version or a
    concurrent edit is reported as stale instead of silently applied.
    """
    require_transaction(session)
    require_permission(session, admin_id, PermissionCode.RESELLERS_MANAGE)
    if price_rial is not None and (type(price_rial) is not int or not 0 < price_rial <= MAX_RIAL):
        raise ManagementError("invalid")
    # Serializes editors of this product with catalog version selection.
    product = session.scalar(
        select(Product)
        .where(Product.id == product_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if product is None:
        raise LookupError("Product not found")
    version = session.scalar(
        select(ProductVersion).where(
            ProductVersion.product_id == product_id, ProductVersion.is_current.is_(True)
        )
    )
    if version is None or version.id != version_id:
        raise Stale()
    previous = session.scalar(
        select(ResellerPrice)
        .where(ResellerPrice.product_version_id == version.id, ResellerPrice.is_current.is_(True))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (previous.revision if previous else 0) != expected_revision:
        raise Stale()
    if price_rial is not None and price_rial > version.selling_price_rials:
        raise ManagementError("reseller_price_above_list")
    if (previous.price_rial if previous else None) == price_rial:
        raise ManagementError("unavailable")
    if previous is not None:
        previous.is_current = False
        session.flush()
    row = ResellerPrice(
        product_version_id=version.id,
        revision=expected_revision + 1,
        price_rial=price_rial,
        list_price_rial=version.selling_price_rials,
        is_current=True,
        created_by_admin_id=admin_id,
    )
    session.add(row)
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=admin_id,
        action=AuditAction.RESELLER_PRICE_SET,
        target_type=AuditTarget.RESELLER_PRICE,
        target_id=row.id,
    )
    return row
