"""Admin Mini App ingress and read-only console APIs.

Telegram proof is exchanged once for the existing server-side admin session; a valid
Telegram identity alone never grants access. The credential travels only in the
HttpOnly cookie. The browser-side permission list is presentation; every endpoint
here authorizes again.
"""

from datetime import date, datetime, time, timedelta
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode, PermissionDenied, effective_access
from flexvpn.admin_auth import (
    AdminDatabase,
    CurrentAdmin,
    http_error,
    require_csrf,
    set_admin_session_cookie,
)
from flexvpn.admin_sessions import (
    AuthenticationRequired,
    VerifiedAdminPrincipal,
    consume_login_proof,
    create_admin_session,
    require_admin_permission,
)
from flexvpn.audit import AuditAction
from flexvpn.bootstrap import load_config
from flexvpn.customer_payment_sessions import (
    PaymentAuthenticationRequired,
    VerifiedTelegramWebAppPrincipal,
    verify_telegram_init_data,
)
from flexvpn.models import Admin, AdminAuditLog, TelegramIdentity, User

router = APIRouter(prefix="/admin", tags=["admin console"])
MAX_AUDIT_PAGE = 10_000


def resolve_telegram_admin(
    session: Session, verified: VerifiedTelegramWebAppPrincipal
) -> VerifiedAdminPrincipal:
    """Map verified Telegram proof to an existing active admin; never creates one."""
    admin_id = session.scalar(
        select(Admin.id)
        .join(User, User.id == Admin.user_id)
        .join(TelegramIdentity, TelegramIdentity.user_id == User.id)
        .where(
            TelegramIdentity.telegram_id == verified.user.id,
            Admin.is_active.is_(True),
            User.is_active.is_(True),
        )
    )
    if admin_id is None:
        raise AuthenticationRequired("Admin authentication required")
    return VerifiedAdminPrincipal(admin_id)


class TelegramLoginInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    init_data: str = Field(min_length=1, max_length=8192)


@router.post("/auth/telegram", status_code=204)
def telegram_login(data: TelegramLoginInput, request: Request, response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    require_csrf(request)
    settings = request.app.state.settings
    try:
        config = load_config(settings.config_file)
        verified = verify_telegram_init_data(
            data.init_data,
            config.bot_token,
            max_age_seconds=settings.telegram_init_data_max_age_seconds,
        )
        with Session(request.app.state.database_engine) as session, session.begin():
            principal = resolve_telegram_admin(session, verified)
            consume_login_proof(
                session,
                digest=verified.init_data_digest,
                expires_at=verified.authenticated_at
                + timedelta(seconds=settings.telegram_init_data_max_age_seconds + 60),
            )
            issued = create_admin_session(
                session,
                verified_principal=principal,
                lifetime_seconds=settings.admin_session_lifetime_seconds,
            )
    except (OSError, ValueError, PaymentAuthenticationRequired, AuthenticationRequired):
        # One external answer for bad proof, unknown identity and non-admins alike.
        raise http_error(401, "Admin authentication required") from None
    set_admin_session_cookie(response, issued)


class AdminProfile(BaseModel):
    username: str | None
    # The installation's commercial brand for the Admin shell (P5-U14).
    brand: str
    is_owner: bool
    permissions: list[str]
    scopes: dict[str, str]
    session_expires_at: datetime


@router.get("/me")
def read_profile(principal: CurrentAdmin, session: AdminDatabase) -> AdminProfile:
    access = effective_access(session, principal.admin_id)
    username = session.scalar(
        select(TelegramIdentity.username)
        .join(Admin, Admin.user_id == TelegramIdentity.user_id)
        .where(Admin.id == principal.admin_id)
    )
    from flexvpn.branding import current_brand, public_name

    return AdminProfile(
        username=username,
        # "" without a commercial brand; the console then shows its neutral title (Issue #93).
        brand=public_name(current_brand(session)),
        is_owner=access.is_owner,
        permissions=sorted(code.value for code in access.permissions),
        scopes={code.value: scope.value for code, scope in sorted(access.scopes.items())},
        session_expires_at=principal.expires_at,
    )


class AuditItem(BaseModel):
    id: UUID
    created_at: datetime
    action: str
    actor_kind: str
    actor_username: str | None
    target_type: str
    target_ref: str


class AuditPage(BaseModel):
    items: list[AuditItem]
    page: int
    page_size: int
    has_more: bool


TEHRAN = ZoneInfo("Asia/Tehran")


def day_start(day: date) -> datetime:
    """The start of a calendar day as the admins live it (Tehran, no daylight saving)."""
    return datetime.combine(day, time(), TEHRAN)


@router.get("/audit")
def read_audit(
    principal: CurrentAdmin,
    session: AdminDatabase,
    page: Annotated[int, Query(ge=1, le=MAX_AUDIT_PAGE)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 25,
    action: Annotated[str | None, Query(max_length=64)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> AuditPage:
    try:
        require_admin_permission(session, principal, PermissionCode.AUDIT_READ)
    except PermissionDenied:
        raise http_error(403, "Admin permission required") from None
    except AuthenticationRequired:
        raise http_error(401, "Admin authentication required") from None
    if action is not None and action not in {item.value for item in AuditAction}:
        raise http_error(422, "Unknown audit action")
    query = (
        select(AdminAuditLog, TelegramIdentity.username)
        .outerjoin(Admin, Admin.id == AdminAuditLog.actor_admin_id)
        .outerjoin(TelegramIdentity, TelegramIdentity.user_id == Admin.user_id)
        .order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size + 1)
    )
    if action is not None:
        query = query.where(AdminAuditLog.action == action)
    if date_from is not None:
        query = query.where(AdminAuditLog.created_at >= day_start(date_from))
    if date_to is not None:
        query = query.where(AdminAuditLog.created_at < day_start(date_to + timedelta(days=1)))
    rows = session.execute(query).all()
    items = [
        AuditItem(
            id=event.id,
            created_at=event.created_at,
            action=event.action,
            actor_kind=(
                "admin" if event.actor_admin_id else "customer" if event.actor_user_id else "system"
            ),
            actor_username=username,
            target_type=event.target_type,
            target_ref=event.target_id.hex[:8],
        )
        for event, username in rows[:page_size]
    ]
    return AuditPage(items=items, page=page, page_size=page_size, has_more=len(rows) > page_size)
