"""Server-side admin credentials; only trusted, verified ingress may issue them.

VerifiedAdminPrincipal is an internal handoff, not evidence verification. A future
login adapter must verify its external proof first, reuse identity.py for Telegram
linking, and resolve the existing admin. Never construct this from public IDs.
"""

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode, require_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.models import Admin, AdminSession, User


class AuthenticationRequired(Exception):
    pass


@dataclass(frozen=True)
class VerifiedAdminPrincipal:
    admin_id: UUID

    def __post_init__(self) -> None:
        if not isinstance(self.admin_id, UUID):
            raise TypeError("Verified administrative principal required")


@dataclass(frozen=True)
class AuthenticatedAdmin:
    admin_id: UUID
    session_id: UUID
    expires_at: datetime


@dataclass(frozen=True)
class IssuedAdminSession:
    principal: AuthenticatedAdmin
    credential: SecretStr


def create_admin_session(
    session: Session, *, verified_principal: VerifiedAdminPrincipal, lifetime_seconds: int
) -> IssuedAdminSession:
    """Internal-only handoff, in the verified ingress caller's transaction.

    Return the random secret once for HttpOnly transport. SHA-256 is appropriate
    for 256-bit random credentials; password hashing is not needed for these.
    """
    if not session.in_transaction():
        raise ValueError("Session creation requires a caller-owned transaction")
    if not isinstance(verified_principal, VerifiedAdminPrincipal):
        raise TypeError("Verified administrative principal required")
    if type(lifetime_seconds) is not int or not 60 <= lifetime_seconds <= 86400:
        raise ValueError("Admin session lifetime must be 60..86400 seconds")
    admin_id = session.scalar(
        select(Admin.id)
        .join(User, User.id == Admin.user_id)
        .where(
            Admin.id == verified_principal.admin_id,
            Admin.is_active.is_(True),
            User.is_active.is_(True),
        )
    )
    if admin_id is None:
        raise AuthenticationRequired("Admin authentication required")
    credential = "fvas_" + secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    stored = AdminSession(
        admin_id=admin_id,
        credential_digest=hashlib.sha256(credential.encode("ascii")).hexdigest(),
        created_at=now,
        expires_at=now + timedelta(seconds=lifetime_seconds),
    )
    session.add(stored)
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=admin_id,
        action=AuditAction.SESSION_CREATED,
        target_type=AuditTarget.ADMIN_SESSION,
        target_id=stored.id,
    )
    return IssuedAdminSession(
        AuthenticatedAdmin(admin_id, stored.id, stored.expires_at), SecretStr(credential)
    )


def _resolve(
    session: Session, *, digest: str | None = None, session_id: UUID | None = None
) -> AuthenticatedAdmin:
    stored = session.scalar(
        select(AdminSession)
        .join(Admin, Admin.id == AdminSession.admin_id)
        .join(User, User.id == Admin.user_id)
        .where(
            AdminSession.credential_digest == digest if digest else AdminSession.id == session_id,
            AdminSession.revoked_at.is_(None),
            AdminSession.expires_at > datetime.now(UTC),
            Admin.is_active.is_(True),
            User.is_active.is_(True),
        )
        .execution_options(populate_existing=True)
    )
    if stored is None:
        raise AuthenticationRequired("Admin authentication required")
    return AuthenticatedAdmin(stored.admin_id, stored.id, stored.expires_at)


def authenticate_admin_session(session: Session, credential: str | None) -> AuthenticatedAdmin:
    if credential is None or re.fullmatch(r"fvas_[A-Za-z0-9_-]{43}", credential) is None:
        raise AuthenticationRequired("Admin authentication required")
    return _resolve(session, digest=hashlib.sha256(credential.encode("ascii")).hexdigest())


def require_admin_permission(
    session: Session, principal: AuthenticatedAdmin, permission: PermissionCode
) -> None:
    current = _resolve(session, session_id=principal.session_id)
    if current.admin_id != principal.admin_id:
        raise AuthenticationRequired("Admin authentication required")
    require_permission(session, current.admin_id, permission)


def revoke_admin_session(
    session: Session,
    principal: AuthenticatedAdmin,
    target_session_id: UUID,
    *,
    logout: bool = False,
) -> None:
    """Own logout or admin-management revocation; atomic, audited once, no commits."""
    if not session.in_transaction():
        raise ValueError("Session revocation requires a caller-owned transaction")
    current = _resolve(session, session_id=principal.session_id)
    if current.admin_id != principal.admin_id:
        raise AuthenticationRequired("Admin authentication required")
    if logout:
        if target_session_id != current.session_id:
            raise ValueError("Logout only revokes the authenticated session")
    else:
        require_permission(session, current.admin_id, PermissionCode.ADMINS_MANAGE)
    if session.get(AdminSession, target_session_id) is None:
        raise LookupError("Admin session not found")
    changed = session.scalar(
        update(AdminSession)
        .where(AdminSession.id == target_session_id, AdminSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
        .returning(AdminSession.id)
    )
    if changed is not None:
        record_admin_action(
            session,
            actor_admin_id=current.admin_id,
            action=AuditAction.SESSION_LOGGED_OUT if logout else AuditAction.SESSION_REVOKED,
            target_type=AuditTarget.ADMIN_SESSION,
            target_id=target_session_id,
        )
