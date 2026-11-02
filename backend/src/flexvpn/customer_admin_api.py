"""Protected Phase 3-D.1 management surfaces using existing cookie/session/CSRF rules."""

from collections.abc import Iterator
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn import customer_controls as controls
from flexvpn import promotions, referrals
from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.admin_auth import AdminDatabase, CurrentAdmin
from flexvpn.admin_sessions import (
    AuthenticationRequired,
    require_admin_permission,
    require_admin_scope,
)
from flexvpn.models import CustomerBlock, DiscountPolicy, PromotionalGrant, ReferralPolicy
from flexvpn.notification_templates import TEMPLATES, NotificationConfiguration

router = APIRouter(prefix="/admin/customer-controls", tags=["customer management"])
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=200)]


def control_database(session: AdminDatabase) -> Iterator[Session]:
    try:
        yield session
    except AuthenticationRequired:
        raise HTTPException(401, "Admin authentication required") from None
    except PermissionDenied:
        raise HTTPException(403, "Admin permission required") from None
    except LookupError:
        raise HTTPException(404, "Record not found") from None
    except (ValueError, PermissionError) as error:
        # Domain errors with a stable machine code (e.g. plan_sold_out) relay it; others stay
        # generic so no internal text reaches the browser.
        code = getattr(error, "code", None)
        detail = code if isinstance(code, str) else "Operation unavailable"
        raise HTTPException(409, detail) from None


Database = Annotated[Session, Depends(control_database, scope="function")]


class Reference(BaseModel):
    id: UUID


class BlockInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    blocked: bool = Field(strict=True)
    reason: str = Field(min_length=1, max_length=1000)


class BroadcastInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    audience: Literal["all", "buyers"]
    message: str = Field(min_length=1, max_length=4096)


@router.post("/discounts", response_model=Reference)
def save_discount(
    data: promotions.DiscountInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(id=promotions.save_discount(session, actor, key=key, data=data))


@router.get("/discounts")
def discounts(
    session: Database, actor: CurrentAdmin, limit: int = Query(100, ge=1, le=500)
) -> list[dict[str, object]]:
    require_admin_permission(session, actor, PermissionCode.DISCOUNTS_READ)
    return [
        {"id": str(p.id), "settings": p.settings, "created_at": p.created_at.isoformat()}
        for p in session.scalars(
            select(DiscountPolicy).order_by(DiscountPolicy.created_at.desc()).limit(limit)
        )
    ]


@router.post("/referral-rate", response_model=Reference)
def save_rate(
    data: referrals.ReferralRateInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(id=referrals.publish_rate(session, actor, key=key, data=data))


@router.get("/referral-rate")
def rate(session: Database, actor: CurrentAdmin) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.REFERRAL_READ)
    policy = session.scalar(
        select(ReferralPolicy)
        .order_by(ReferralPolicy.created_at.desc(), ReferralPolicy.id.desc())
        .limit(1)
    )
    return {"id": str(policy.id) if policy else None, "rate_bps": policy.rate_bps if policy else 0}


@router.get("/wallets", response_model=list[controls.BalanceView])
def wallets(
    session: Database,
    actor: CurrentAdmin,
    after: UUID | None = None,
    search: str | None = None,
    limit: int = Query(100, ge=1, le=500),
) -> list[controls.BalanceView]:
    return controls.list_balances(session, actor, after=after, search=search, limit=limit)


@router.post("/wallet-adjustments", response_model=Reference)
def adjust_wallet(
    data: controls.WalletAdjustmentInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(id=controls.adjust_wallet(session, actor, key=key, data=data))


@router.post("/wallet-adjustments/{event_id}/reverse", response_model=Reference)
def reverse_wallet_adjustment(
    event_id: UUID,
    data: controls.AdjustmentReversalInput,
    key: Key,
    session: Database,
    actor: CurrentAdmin,
) -> Reference:
    """G5: reverse one mistaken manual cash or promotional grant exactly (spec §6.3)."""
    return Reference(
        id=controls.reverse_wallet_adjustment(session, actor, event_id, key=key, data=data)
    )


@router.get("/promotional-grants/{user_id}")
def grants(
    user_id: UUID, session: Database, actor: CurrentAdmin, limit: int = Query(100, ge=1, le=500)
) -> list[dict[str, object]]:
    require_admin_permission(session, actor, PermissionCode.PROMOTIONAL_READ)
    return [
        {
            "id": str(g.id),
            "amount_rial": g.amount_rial,
            "remaining_rial": promotions.grant_remaining(session, g),
            "source": g.source,
            "reason": g.reason,
            "expires_at": g.expires_at.isoformat() if g.expires_at else None,
        }
        for g in session.scalars(
            select(PromotionalGrant)
            .where(PromotionalGrant.user_id == user_id)
            .order_by(PromotionalGrant.created_at.desc())
            .limit(limit)
        )
    ]


@router.post("/users/{user_id}/block", response_model=Reference)
def block(
    user_id: UUID, data: BlockInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(
        id=controls.set_block(
            session, actor, key=key, user_id=user_id, blocked=data.blocked, reason=data.reason
        )
    )


@router.get("/users/{user_id}/block")
def block_state(user_id: UUID, session: Database, actor: CurrentAdmin) -> dict[str, bool]:
    require_admin_scope(session, actor, PermissionCode.USERS_READ).ensure(session, user_id)
    return {
        "blocked": bool(
            session.scalar(select(CustomerBlock.blocked).where(CustomerBlock.user_id == user_id))
        )
    }


@router.post("/channels", response_model=Reference)
def channels(
    data: controls.ChannelConfiguration, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(id=controls.save_configuration(session, actor, key=key, data=data))


@router.post("/guides", response_model=Reference)
def guides(
    data: controls.GuideConfiguration, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(id=controls.save_configuration(session, actor, key=key, data=data))


@router.post("/support", response_model=Reference)
def support(
    data: controls.SupportConfiguration, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(id=controls.save_configuration(session, actor, key=key, data=data))


@router.get("/chat-retention")
def chat_retention_settings(
    request: Request, session: Database, actor: CurrentAdmin
) -> dict[str, object]:
    """Stage 5E: the retention in force, its source per value and the published panel values."""
    from flexvpn.chat_retention import effective_policy

    require_admin_permission(session, actor, PermissionCode.NOTIFICATION_SETTINGS_READ)
    policy, sources = effective_policy(session, request.app.state.settings)
    row = controls.latest_configuration(session, "chat_retention")
    return {
        "effective": {name: getattr(policy, name) for name in sources},
        "sources": sources,
        "panel": row.settings if row else None,
        "revision": str(row.id) if row else None,
        "limits": {
            "short_seconds": [60, 3600],
            "status_seconds": [600, 165_600],
            "rejection_seconds": [600, 165_600],
        },
    }


@router.post("/chat-retention", response_model=Reference)
def save_chat_retention(
    data: controls.ChatRetentionConfiguration, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(id=controls.save_configuration(session, actor, key=key, data=data))


@router.post("/notifications", response_model=Reference)
def notifications(
    data: NotificationConfiguration, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(id=controls.save_configuration(session, actor, key=key, data=data))


@router.get("/notification-templates")
def notification_templates(session: Database, actor: CurrentAdmin) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.NOTIFICATION_SETTINGS_READ)
    row = controls.latest_configuration(session, "notifications")
    return {
        "catalog": {
            key: {
                "default": template.default,
                "variables": sorted(template.variables),
                "mandatory": template.mandatory,
            }
            for key, template in TEMPLATES.items()
        },
        "overrides": row.settings.get("templates", {}) if row else {},
        # Optimistic-concurrency token for per-template saves; null before the first save.
        "revision": str(row.id) if row else None,
        "updated_at": row.created_at.isoformat() if row else None,
    }


@router.get("/configuration/{kind}")
def configuration(
    kind: Literal["channels", "guides", "support", "wallet", "checkout"],
    session: Database,
    actor: CurrentAdmin,
) -> dict[str, object]:
    require_admin_permission(session, actor, controls.CONFIG_PERMISSIONS[kind])
    row = controls.latest_configuration(session, kind)
    return row.settings if row else controls.CONFIG_TYPES[kind]().model_dump(mode="json")


@router.post("/broadcasts", response_model=Reference)
def broadcast(data: BroadcastInput, key: Key, session: Database, actor: CurrentAdmin) -> Reference:
    return Reference(
        id=controls.create_broadcast(
            session, actor, key=key, audience=data.audience, message=data.message
        )
    )


@router.post("/broadcasts/{job_id}/stop", response_model=Reference)
def stop_broadcast(job_id: UUID, key: Key, session: Database, actor: CurrentAdmin) -> Reference:
    return Reference(id=controls.stop_broadcast(session, actor, job_id, key=key))
