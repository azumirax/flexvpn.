"""Admin Web broadcast history/audience and per-template notification saves (Phase 5-B2B).

Broadcast creation stays `POST /admin/customer-controls/broadcasts` (text) and the bot's verified
copy/forward flow; delivery stays the existing durable outbox consumer. Everything here is a
bounded read of authoritative job/delivery rows or a validated, versioned configuration write.
"""

from collections.abc import Iterator
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flexvpn import brand_guard
from flexvpn import customer_controls as controls
from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.admin_auth import AdminDatabase, CurrentAdmin
from flexvpn.admin_sessions import (
    AuthenticatedAdmin,
    AuthenticationRequired,
    require_admin_permission,
)
from flexvpn.customer_admin_api import Key, Reference
from flexvpn.idempotency import IdempotencyConflict, OperationInProgress
from flexvpn.models import Admin, BroadcastJob, NotificationDelivery, TelegramIdentity
from flexvpn.notification_templates import TEMPLATES, placeholders

router = APIRouter(prefix="/admin", tags=["communications"])
MAX_PAGE_SIZE = 50


def communications_database(session: AdminDatabase) -> Iterator[Session]:
    try:
        yield session
    except AuthenticationRequired:
        raise HTTPException(401, "Admin authentication required") from None
    except PermissionDenied:
        raise HTTPException(403, "Admin permission required") from None
    except LookupError:
        raise HTTPException(404, "not_found") from None
    except controls.StaleConfiguration:
        raise HTTPException(409, "stale") from None
    except IdempotencyConflict:
        raise HTTPException(409, "idempotency_conflict") from None
    except OperationInProgress:
        raise HTTPException(409, "in_progress") from None
    except brand_guard.InternalNameError:
        raise HTTPException(409, brand_guard.INTERNAL_NAME_CODE) from None  # Issue #93
    except (ValueError, PermissionError):
        raise HTTPException(409, "unavailable") from None


Database = Annotated[Session, Depends(communications_database, scope="function")]


class Audiences(BaseModel):
    observed_at: datetime
    all: int
    buyers: int


@router.get("/broadcasts/audiences")
def audiences(session: Database, actor: CurrentAdmin) -> Audiences:
    """Current estimates; each job freezes its recipients at creation (users created before it)."""
    return Audiences(
        observed_at=session.scalar(select(func.now())) or datetime.now(),
        all=controls.audience_count(session, actor, "all"),
        buyers=controls.audience_count(session, actor, "buyers"),
    )


class BroadcastItem(controls.BroadcastProgress):
    actor_label: str | None
    preview: str | None


class BroadcastPage(BaseModel):
    items: list[BroadcastItem]
    page: int
    page_size: int
    total: int


class FailureReason(BaseModel):
    status: str
    code: str | None
    count: int


class BroadcastDetail(BroadcastItem):
    message: str | None
    reasons: list[FailureReason]


def _actor_label(session: Session, admin_id: UUID) -> str | None:
    row = session.execute(
        select(TelegramIdentity.telegram_id, TelegramIdentity.username)
        .join(Admin, Admin.user_id == TelegramIdentity.user_id)
        .where(Admin.id == admin_id)
    ).first()
    if row is None:
        return None
    return f"@{row.username}" if row.username else str(row.telegram_id)


def _item(session: Session, actor: AuthenticatedAdmin, job: BroadcastJob) -> BroadcastItem:
    progress = controls.broadcast_progress(session, actor, job.id)
    return BroadcastItem(
        **progress.model_dump(),
        actor_label=_actor_label(session, job.actor_admin_id),
        preview=job.message[:160] if job.message else None,
    )


@router.get("/broadcasts")
def broadcasts(
    session: Database,
    actor: CurrentAdmin,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 10,
) -> BroadcastPage:
    require_admin_permission(session, actor, PermissionCode.BROADCASTS_MANAGE)
    jobs = list(
        session.scalars(
            select(BroadcastJob)
            .order_by(BroadcastJob.created_at.desc(), BroadcastJob.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    total = session.scalar(select(func.count()).select_from(BroadcastJob)) or 0
    return BroadcastPage(
        items=[_item(session, actor, job) for job in jobs],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/broadcasts/{job_id}")
def broadcast(job_id: UUID, session: Database, actor: CurrentAdmin) -> BroadcastDetail:
    require_admin_permission(session, actor, PermissionCode.BROADCASTS_MANAGE)
    job = session.get(BroadcastJob, job_id)
    if job is None:
        raise LookupError("Broadcast not found")
    reasons = [
        FailureReason(status=status, code=code, count=count)
        for status, code, count in session.execute(
            select(NotificationDelivery.status, NotificationDelivery.error_code, func.count())
            .where(
                NotificationDelivery.broadcast_id == job.id,
                NotificationDelivery.status.in_(("failed", "uncertain", "skipped")),
            )
            .group_by(NotificationDelivery.status, NotificationDelivery.error_code)
            .order_by(func.count().desc())
            .limit(20)
        ).tuples()
    ]
    return BroadcastDetail(
        **_item(session, actor, job).model_dump(), message=job.message, reasons=reasons
    )


class TemplateSave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: UUID | None
    enabled: bool = Field(strict=True)
    text: str | None = Field(default=None, min_length=1, max_length=1500)


@router.post("/customer-controls/notification-templates/{event}", response_model=Reference)
def save_template(
    event: Annotated[str, Path(pattern=r"^[a-z][a-z0-9_]{0,63}$")],
    data: TemplateSave,
    key: Key,
    session: Database,
    actor: CurrentAdmin,
) -> Reference:
    require_admin_permission(session, actor, PermissionCode.NOTIFICATION_SETTINGS_MANAGE)
    template = TEMPLATES.get(event)
    if template is None:
        raise LookupError("Unknown notification template")
    if not data.enabled and template.mandatory:
        raise HTTPException(409, "mandatory_template")
    if data.text is not None:
        if brand_guard.contains_internal(data.text, strict=True):
            raise HTTPException(409, brand_guard.INTERNAL_NAME_CODE)  # Issue #93: use {brand}
        try:
            placeholders(data.text, template.variables)
        except ValueError:
            raise HTTPException(409, "invalid_placeholder") from None
    return Reference(
        id=controls.save_notification_template(
            session,
            actor,
            key=key,
            event=event,
            expected_revision=data.expected_revision,
            enabled=data.enabled,
            text=data.text,
        )
    )
