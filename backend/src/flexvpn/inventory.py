"""Order-bound stock reservations. Caller owns the transaction; no external I/O."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.models import (
    InventoryEvent,
    InventoryReservation,
    ManualService,
    Product,
    ProductInventory,
    ServiceOrder,
)
from flexvpn.sms_config import pipeline_lock


class SoldOut(ValueError):
    code = "plan_sold_out"


class InventoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: bool = Field(strict=True)
    count_renewals: bool = Field(default=False, strict=True)
    add_units: int = Field(default=0, strict=True, ge=0, le=2**31 - 1)
    # Audited correction of an over-count; only free stock, never reserved or sold units.
    remove_units: int = Field(default=0, strict=True, ge=0, le=2**31 - 1)

    @model_validator(mode="after")
    def one_direction(self) -> "InventoryInput":
        if self.add_units and self.remove_units:
            raise ValueError("Add or remove units, not both")
        return self


def locked_inventory(session: Session, product_id: UUID) -> ProductInventory:
    pipeline_lock(session)
    if session.get(Product, product_id) is None:
        raise LookupError("Product not found")
    session.execute(insert(ProductInventory).values(product_id=product_id).on_conflict_do_nothing())
    row = session.scalar(
        select(ProductInventory)
        .where(ProductInventory.product_id == product_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    assert row is not None
    return row


def _event(
    session: Session,
    row: ProductInventory,
    kind: str,
    *,
    order_id: UUID | None = None,
    actor_id: UUID | None = None,
    added: int = 0,
    manual_service_id: UUID | None = None,
) -> InventoryEvent:
    event = InventoryEvent(
        product_id=row.product_id,
        manual_service_id=manual_service_id,
        kind=kind,
        order_id=order_id,
        actor_admin_id=actor_id,
        added=added,
        available=row.available,
        reserved=row.reserved,
        consumed=row.consumed,
        enabled=row.enabled,
        count_renewals=row.count_renewals,
    )
    session.add(event)
    session.flush()
    return event


def configure(
    session: Session, actor: AuthenticatedAdmin, product_id: UUID, *, key: str, data: InventoryInput
) -> UUID:
    require_admin_permission(session, actor, PermissionCode.INVENTORY_MANAGE)
    data = InventoryInput.model_validate(data)
    pipeline_lock(session)

    def effect() -> Outcome:
        row = locked_inventory(session, product_id)
        if data.remove_units > row.available:
            from flexvpn.admin_directory import ManagementError

            raise ManagementError("remove_exceeds_available")
        row.enabled, row.count_renewals = data.enabled, data.count_renewals
        change = data.add_units - data.remove_units
        row.available += change
        # A negative `added` keeps available + reserved + consumed equal to the event total.
        event = _event(session, row, "configured", actor_id=actor.admin_id, added=change)
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.INVENTORY_CONFIGURED,
            target_type=AuditTarget.PRODUCT,
            target_id=product_id,
        )
        return Outcome("inventory_event", event.id)

    return execute_once(
        session,
        scope=f"inventory.configure.{actor.admin_id}",
        key=key,
        # remove_units only when used, so earlier request fingerprints stay unchanged.
        request={
            "product_id": str(product_id),
            **data.model_dump(exclude=set() if data.remove_units else {"remove_units"}),
        },
        effect=effect,
    ).result_id


def reserve(session: Session, order: ServiceOrder) -> InventoryReservation:
    row = locked_inventory(session, order.product_id)
    reservation = session.get(InventoryReservation, order.id, populate_existing=True)
    if reservation and reservation.state != "released":
        return reservation
    # Released reservations must reacquire under current policy; valid holds survive
    # later policy changes, including disabling the limit.
    units = int(row.enabled and (order.kind == "purchase" or row.count_renewals))
    if units and row.available == 0:
        raise SoldOut("Plan stock is exhausted")
    row.available -= units
    row.reserved += units
    if reservation is None:
        reservation = InventoryReservation(
            order_id=order.id, product_id=order.product_id, units=units, state="reserved"
        )
        session.add(reservation)
    else:
        reservation.state, reservation.units = "reserved", units
    _event(session, row, "reserved", order_id=order.id)
    return reservation


def release(session: Session, order_id: UUID) -> None:
    pipeline_lock(session)
    reservation = session.get(InventoryReservation, order_id, populate_existing=True)
    if reservation is None or reservation.state != "reserved":
        return
    row = locked_inventory(session, reservation.product_id)
    row.available += reservation.units
    row.reserved -= reservation.units
    reservation.state = "released"
    _event(session, row, "released", order_id=order_id)


def consume(session: Session, order: ServiceOrder) -> None:
    reservation = reserve(session, order)
    if reservation.state == "consumed":
        return
    row = locked_inventory(session, reservation.product_id)
    row.reserved -= reservation.units
    row.consumed += reservation.units
    reservation.state = "consumed"
    _event(session, row, "consumed", order_id=order.id)


def view(session: Session, product_id: UUID) -> dict[str, object]:
    if session.get(Product, product_id) is None:
        raise LookupError("Product not found")
    row = session.get(ProductInventory, product_id)
    return {
        "product_id": product_id,
        "enabled": row.enabled if row else False,
        "count_renewals": row.count_renewals if row else False,
        "available": row.available if row else 0,
        "reserved": row.reserved if row else 0,
        "consumed": row.consumed if row else 0,
        "sold_out": bool(row and row.enabled and row.available == 0),
    }


def reserve_manual(session: Session, service: ManualService) -> None:
    """Same product lock/accounting as orders, without creating a paid order."""
    row = locked_inventory(session, service.product_id)
    units = int(row.enabled)
    if units and row.available == 0:
        raise SoldOut("Plan stock is exhausted")
    service.units, service.inventory_state = units, "reserved"
    row.available -= units
    row.reserved += units
    session.add(service)
    session.flush()
    _event(session, row, "reserved", actor_id=service.actor_admin_id, manual_service_id=service.id)


def finish_manual(session: Session, subscription_id: UUID, *, success: bool) -> None:
    service = session.scalar(
        select(ManualService)
        .where(ManualService.subscription_id == subscription_id)
        .with_for_update()
    )
    if service is None or service.inventory_state != "reserved":
        return
    row = locked_inventory(session, service.product_id)
    row.reserved -= service.units
    if success:
        row.consumed += service.units
        service.inventory_state = "consumed"
    else:
        row.available += service.units
        service.inventory_state = "released"
    _event(
        session,
        row,
        service.inventory_state,
        actor_id=service.actor_admin_id,
        manual_service_id=service.id,
    )
