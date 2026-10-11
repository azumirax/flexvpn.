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
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from flexvpn.access import CustomerScope, PermissionCode, customer_scope, require_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import Admin, AdminLoginProof, AdminSession, User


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
class TelegramAdmin:
    """An admin acting through verified Telegram bot ingress, not through a web session.

    Build it only with `telegram_admin` from a VerifiedCustomerPrincipal created by the trusted
    bot middleware. Every permission check re-resolves the Telegram account to the same active,
    unblocked admin, so revocation, deactivation or a customer block apply to the next action.
    """

    admin_id: UUID
    customer: VerifiedCustomerPrincipal


AdminActor = AuthenticatedAdmin | TelegramAdmin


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


def consume_login_proof(session: Session, *, digest: str, expires_at: datetime) -> None:
    """Burn a verified Telegram proof so it can mint at most one session.

    Only the SHA-256 proof digest is kept, until the proof could no longer pass freshness.
    Concurrent duplicates serialize on the primary key; the loser sees no inserted row.
    """
    if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise AuthenticationRequired("Admin authentication required")
    session.execute(delete(AdminLoginProof).where(AdminLoginProof.expires_at < datetime.now(UTC)))
    inserted = session.scalar(
        insert(AdminLoginProof)
        .values(digest=digest, expires_at=expires_at)
        .on_conflict_do_nothing()
        .returning(AdminLoginProof.digest)
    )
    if inserted is None:
        raise AuthenticationRequired("Admin authentication required")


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


def _telegram_admin_id(session: Session, customer: VerifiedCustomerPrincipal) -> UUID:
    user_id = require_customer(session, customer)
    admin_id = session.scalar(
        select(Admin.id)
        .join(User, User.id == Admin.user_id)
        .where(Admin.user_id == user_id, Admin.is_active.is_(True), User.is_active.is_(True))
    )
    if admin_id is None:
        raise AuthenticationRequired("Admin authentication required")
    return admin_id


def telegram_admin(session: Session, customer: VerifiedCustomerPrincipal) -> TelegramAdmin:
    """Resolve the active admin behind a verified Telegram principal (no permission implied)."""
    return TelegramAdmin(_telegram_admin_id(session, customer), customer)


def current_admin_id(session: Session, principal: AdminActor) -> UUID:
    """Fresh identity check for either ingress; raises AuthenticationRequired when stale."""
    if isinstance(principal, AuthenticatedAdmin):
        admin_id = _resolve(session, session_id=principal.session_id).admin_id
    elif isinstance(principal, TelegramAdmin):
        admin_id = _telegram_admin_id(session, principal.customer)
    else:
        raise TypeError("Authenticated admin required")
    if admin_id != principal.admin_id:
        raise AuthenticationRequired("Admin authentication required")
    return admin_id


def require_admin_permission(
    session: Session, principal: AdminActor, permission: PermissionCode
) -> None:
    require_permission(session, current_admin_id(session, principal), permission)


def require_admin_scope(
    session: Session, principal: AdminActor, permission: PermissionCode
) -> CustomerScope:
    """Permission plus its current customer scope, re-read from the database per call."""
    return customer_scope(session, current_admin_id(session, principal), permission)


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
