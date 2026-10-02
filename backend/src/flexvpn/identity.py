"""Identity persistence for trusted Telegram ingress and the local owner installer.

Numeric IDs and SDK objects are not authentication proofs. Future bot ingress must
verify its source before calling this service. No public linking endpoint exists.
"""

import re
from dataclasses import dataclass
from uuid import UUID

from aiogram.types import User as TelegramUser
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from flexvpn.models import CustomerBlock, TelegramIdentity, User


def link_telegram_identity(
    session: Session, *, telegram_id: int, username: str | None = None
) -> TelegramIdentity:
    """Find or create one user per numeric ID, within the caller's transaction.

    A username is mutable display metadata; never use it to find or merge users.
    PostgreSQL transaction locks serialize concurrent callers, including workers.
    """
    if not session.in_transaction():
        raise ValueError("Identity linking requires a caller-owned transaction")
    if type(telegram_id) is not int or not 0 < telegram_id < 2**63:
        raise ValueError("Invalid Telegram numeric ID")
    if username is not None and not re.fullmatch(r"[A-Za-z0-9_]{1,32}", username):
        raise ValueError("Invalid Telegram username")
    from flexvpn.sms_config import pipeline_lock

    pipeline_lock(session)
    # Negative keys cannot collide with the installer's positive advisory key.
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": -telegram_id})
    identity = session.scalar(
        select(TelegramIdentity)
        .where(TelegramIdentity.telegram_id == telegram_id)
        .execution_options(populate_existing=True)
    )
    if identity is None:
        user = User()
        session.add(user)
        session.flush()
        identity = TelegramIdentity(telegram_id=telegram_id, user_id=user.id, username=username)
        session.add(identity)
    else:
        identity.username = username
    identity.username_verified_at = session.scalar(select(func.clock_timestamp()))
    session.flush()
    return identity


def link_telegram_user(session: Session, telegram_user: TelegramUser) -> TelegramIdentity:
    """Adapter for a user from an authenticated bot update, never a request payload."""
    if telegram_user.is_bot:
        raise ValueError("Bot accounts cannot be customer identities")
    return link_telegram_identity(
        session, telegram_id=telegram_user.id, username=telegram_user.username
    )


@dataclass(frozen=True)
class VerifiedCustomerPrincipal:
    """Internal handoff from verified ingress, never construct from public ID claims.

    Like VerifiedAdminPrincipal, this type does not verify external proof. No HTTP
    issuer exists. TelegramIdentity rows originate exclusively in trusted linking.
    """

    user_id: UUID

    def __post_init__(self) -> None:
        if not isinstance(self.user_id, UUID):
            raise TypeError("Verified customer principal required")


def require_customer(session: Session, actor: VerifiedCustomerPrincipal) -> UUID:
    if not isinstance(actor, VerifiedCustomerPrincipal):
        raise TypeError("Verified customer principal required")
    require_verified_user(session, actor.user_id)
    if session.scalar(select(CustomerBlock.blocked).where(CustomerBlock.user_id == actor.user_id)):
        raise PermissionError("Customer access unavailable")
    return actor.user_id


def require_verified_user(session: Session, user_id: UUID) -> None:
    if (
        session.scalar(
            select(User.id)
            .join(TelegramIdentity, TelegramIdentity.user_id == User.id)
            .where(User.id == user_id, User.is_active.is_(True))
        )
        is None
    ):
        raise PermissionError("An existing active verified FlexVPN user is required")
