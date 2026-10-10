"""Cookie-authenticated admin request boundary, separate from customer transports."""

from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from flexvpn.access import PermissionDenied
from flexvpn.admin_sessions import (
    AuthenticatedAdmin,
    AuthenticationRequired,
    IssuedAdminSession,
    authenticate_admin_session,
    revoke_admin_session,
)

ADMIN_COOKIE = "__Host-flexvpn_admin_session"
router = APIRouter(prefix="/admin/session", tags=["admin session"])


def http_error(status_code: int, detail: str) -> HTTPException:
    return HTTPException(status_code, detail, headers={"Cache-Control": "no-store"})


def set_admin_session_cookie(response: Response, issued: IssuedAdminSession) -> None:
    """Verified login ingress only; never put the credential in a JSON body."""
    response.set_cookie(
        ADMIN_COOKIE,
        issued.credential.get_secret_value(),
        expires=issued.principal.expires_at,
        secure=True,
        httponly=True,
        samesite="strict",
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"


def admin_database_session(request: Request) -> Iterator[Session]:
    with Session(request.app.state.database_engine) as session, session.begin():
        yield session


AdminDatabase = Annotated[Session, Depends(admin_database_session, scope="function")]


def require_csrf(request: Request) -> None:
    # Exact Origin plus a custom header blocks CSRF including same-site sibling
    # origins. Cross-origin JavaScript must pass our explicit CORS preflight.
    origins = request.app.state.settings.admin_session_origins
    if request.headers.get("origin") not in origins or request.headers.get("x-flexvpn-csrf") != "1":
        raise http_error(403, "Admin CSRF validation required")


def current_admin(
    request: Request, response: Response, session: AdminDatabase
) -> AuthenticatedAdmin:
    response.headers["Cache-Control"] = "no-store"
    try:
        principal = authenticate_admin_session(session, request.cookies.get(ADMIN_COOKIE))
    except AuthenticationRequired:
        raise http_error(401, "Admin authentication required") from None
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        require_csrf(request)
    return principal


CurrentAdmin = Annotated[AuthenticatedAdmin, Depends(current_admin)]


class AdminSessionView(BaseModel):
    admin_id: UUID
    session_id: UUID
    expires_at: str


@router.get("/current")
def resolve_current_admin(principal: CurrentAdmin) -> AdminSessionView:
    return AdminSessionView(
        admin_id=principal.admin_id,
        session_id=principal.session_id,
        expires_at=principal.expires_at.isoformat(),
    )


def _revoke(
    session: Session, principal: AuthenticatedAdmin, target: UUID, *, logout: bool = False
) -> None:
    try:
        revoke_admin_session(session, principal, target, logout=logout)
    except AuthenticationRequired:
        raise http_error(401, "Admin authentication required") from None
    except PermissionDenied:
        raise http_error(403, "Admin permission required") from None
    except LookupError:
        raise http_error(404, "Admin session not found") from None


@router.post("/logout", status_code=204)
def logout_current_admin(
    response: Response, principal: CurrentAdmin, session: AdminDatabase
) -> None:
    _revoke(session, principal, principal.session_id, logout=True)
    response.delete_cookie(ADMIN_COOKIE, path="/", secure=True, httponly=True, samesite="strict")


@router.delete("/{session_id}", status_code=204)
def revoke_session(
    session_id: UUID, response: Response, principal: CurrentAdmin, session: AdminDatabase
) -> None:
    _revoke(session, principal, session_id)
    if session_id == principal.session_id:
        response.delete_cookie(
            ADMIN_COOKIE, path="/", secure=True, httponly=True, samesite="strict"
        )
