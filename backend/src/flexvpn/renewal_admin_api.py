"""Session/RBAC protected operational views; final management UI is deferred."""

from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from flexvpn import inventory, renewal_settings
from flexvpn.access import PermissionCode
from flexvpn.admin_auth import CurrentAdmin
from flexvpn.admin_sessions import require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.customer_admin_api import Database, Key, Reference
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.models import (
    AutoRenewAttempt,
    AutoRenewEvent,
    AutoRenewPreference,
    InventoryEvent,
    Subscription,
)

router = APIRouter(prefix="/admin", tags=["renewal inventory alerts"])


@router.get("/service-validity/settings")
def validity_settings(session: Database, actor: CurrentAdmin) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.SUBSCRIPTIONS_READ)
    revision, config = renewal_settings.current(session)
    return {
        "version": revision,
        "settings": config.validity.model_dump(),
        "help": renewal_settings.ValidityConfiguration.model_json_schema()["properties"],
    }


@router.post("/service-validity/settings", response_model=Reference)
def save_validity_settings(
    data: renewal_settings.ValidityConfiguration,
    key: Key,
    session: Database,
    actor: CurrentAdmin,
) -> Reference:
    return Reference(id=renewal_settings.configure(session, actor, key=key, data=data))


@router.get("/inventory/{product_id}")
def read_inventory(product_id: UUID, session: Database, actor: CurrentAdmin) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.INVENTORY_READ)
    return inventory.view(session, product_id)


@router.post("/inventory/{product_id}", response_model=Reference)
def configure_inventory(
    product_id: UUID,
    data: inventory.InventoryInput,
    key: Key,
    session: Database,
    actor: CurrentAdmin,
) -> Reference:
    return Reference(id=inventory.configure(session, actor, product_id, key=key, data=data))


@router.get("/inventory/{product_id}/history")
def stock_history(
    product_id: UUID,
    session: Database,
    actor: CurrentAdmin,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> list[dict[str, object]]:
    require_admin_permission(session, actor, PermissionCode.INVENTORY_READ)
    return [
        {
            "id": e.id,
            "kind": e.kind,
            "order_id": e.order_id,
            "actor_admin_id": e.actor_admin_id,
            "added": e.added,
            "available": e.available,
            "reserved": e.reserved,
            "consumed": e.consumed,
            "enabled": e.enabled,
            "count_renewals": e.count_renewals,
            "created_at": e.created_at,
        }
        for e in session.scalars(
            select(InventoryEvent)
            .where(InventoryEvent.product_id == product_id)
            .order_by(InventoryEvent.created_at.desc(), InventoryEvent.id)
            .limit(limit)
            .offset(offset)
        )
    ]


@router.get("/auto-renew/settings")
def auto_settings(session: Database, actor: CurrentAdmin) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.AUTO_RENEW_READ)
    revision, config = renewal_settings.current(session)
    return {"version": revision, "settings": config.auto.model_dump()}


@router.post("/auto-renew/settings", response_model=Reference)
def save_auto_settings(
    data: renewal_settings.AutoRenewConfiguration, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(id=renewal_settings.configure(session, actor, key=key, data=data))


@router.get("/notification-settings")
def notification_settings(session: Database, actor: CurrentAdmin) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.NOTIFICATION_SETTINGS_READ)
    revision, config = renewal_settings.current(session)
    return {"version": revision, "settings": config.alerts.model_dump()}


@router.post("/notification-settings", response_model=Reference)
def save_notification_settings(
    data: renewal_settings.AlertConfiguration, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(id=renewal_settings.configure(session, actor, key=key, data=data))


# Issue #102: what happens to a service whose traffic or validity ended (reminder times,
# removal after the grace period, the buy button). The message texts are notification
# templates (first: traffic_exhausted / service_expired / test_expired, then
# service_end_reminder and service_end_final), edited in the notification studio.
SERVICE_END_TEMPLATES = (
    ("traffic_exhausted", "service_expired", "test_expired"),
    ("service_end_reminder",),
    ("service_end_final",),
)


@router.get("/service-end-settings")
def service_end_settings(session: Database, actor: CurrentAdmin) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.SUBSCRIPTIONS_READ)
    revision, config = renewal_settings.current(session)
    return {
        "version": revision,
        "settings": config.service_end.model_dump(),
        "templates": [list(keys) for keys in SERVICE_END_TEMPLATES],
    }


@router.post("/service-end-settings", response_model=Reference)
def save_service_end_settings(
    data: renewal_settings.ServiceEndConfiguration,
    key: Key,
    session: Database,
    actor: CurrentAdmin,
) -> Reference:
    return Reference(id=renewal_settings.configure(session, actor, key=key, data=data))


def _view(sub: Subscription, pref: AutoRenewPreference) -> dict[str, object]:
    return {
        "subscription_id": sub.id,
        "user_id": sub.user_id,
        "cycle_id": sub.confirmed_term_id,
        "desired_enabled": pref.desired_enabled,
        "admin_paused": pref.admin_paused,
        "operational_state": pref.operational_state,
        "reason": pref.reason,
        "last_evaluated_at": pref.last_evaluated_at,
    }


@router.get("/auto-renew")
def list_auto_renew(
    session: Database,
    actor: CurrentAdmin,
    state: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.AUTO_RENEW_READ)
    query = select(Subscription, AutoRenewPreference).join(AutoRenewPreference)
    if state:
        query = query.where(AutoRenewPreference.operational_state == state)
    return {
        "counts": {
            state: count
            for state, count in session.execute(
                select(AutoRenewPreference.operational_state, func.count()).group_by(
                    AutoRenewPreference.operational_state
                )
            ).all()
        },
        "items": [
            _view(sub, pref)
            for sub, pref in session.execute(
                query.order_by(Subscription.id).limit(limit).offset(offset)
            )
        ],
    }


@router.get("/auto-renew/{subscription_id}")
def auto_details(
    subscription_id: UUID, session: Database, actor: CurrentAdmin
) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.AUTO_RENEW_READ)
    sub, pref = (
        session.get(Subscription, subscription_id),
        session.get(AutoRenewPreference, subscription_id),
    )
    if sub is None:
        raise LookupError("Subscription not found")
    if pref is None:
        return {
            "subscription_id": sub.id,
            "desired_enabled": False,
            "operational_state": "DISABLED_BY_USER",
        }
    attempts = session.scalars(
        select(AutoRenewAttempt)
        .where(AutoRenewAttempt.subscription_id == sub.id)
        .order_by(AutoRenewAttempt.created_at.desc(), AutoRenewAttempt.id)
        .limit(50)
    )
    events = session.scalars(
        select(AutoRenewEvent)
        .where(AutoRenewEvent.subscription_id == sub.id)
        .order_by(AutoRenewEvent.created_at.desc(), AutoRenewEvent.id)
        .limit(50)
    )
    return {
        **_view(sub, pref),
        "attempts": [
            {
                "id": a.id,
                "cycle_id": a.cycle_id,
                "state": a.state,
                "order_id": a.order_id,
                "created_at": a.created_at,
            }
            for a in attempts
        ],
        "history": [
            {
                "id": e.id,
                "state": e.state,
                "reason": e.reason,
                "cycle_id": e.cycle_id,
                "created_at": e.created_at,
            }
            for e in events
        ],
    }


class PauseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paused: bool = Field(strict=True)


@router.post("/auto-renew/{subscription_id}/pause", response_model=Reference)
def pause(
    subscription_id: UUID, data: PauseInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    require_admin_permission(session, actor, PermissionCode.AUTO_RENEW_MANAGE)
    from flexvpn.auto_renew import _preference, _state, _subscription

    sub = _subscription(session, subscription_id)

    def effect() -> Outcome:
        pref = _preference(session, sub)
        pref.admin_paused = data.paused
        _state(
            session, sub, pref, "ADMIN_PAUSED" if data.paused else "ACTIVE", "admin_pause_changed"
        )
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.RENEWAL_CONFIGURED,
            target_type=AuditTarget.SUBSCRIPTION,
            target_id=sub.id,
        )
        return Outcome("auto_renew_preference", sub.id)

    result = execute_once(
        session,
        scope=f"auto.pause.{actor.admin_id}",
        key=key,
        request={"subscription_id": str(sub.id), **data.model_dump()},
        effect=effect,
    )
    return Reference(id=result.result_id)
