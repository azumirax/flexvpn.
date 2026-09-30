from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class TelegramIdentity(Base):
    __tablename__ = "telegram_identities"
    __table_args__ = (CheckConstraint("telegram_id > 0"),)
    telegram_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), unique=True)
    username: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Admin(Base):
    __tablename__ = "admins"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class Role(Base):
    __tablename__ = "roles"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(64), unique=True)


class Permission(Base):
    __tablename__ = "permissions"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)


class RolePermission(Base):
    __tablename__ = "role_permissions"
    __table_args__ = (Index("ix_role_permissions_permission_role", "permission_key", "role_id"),)
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"), primary_key=True)
    permission_key: Mapped[str] = mapped_column(ForeignKey("permissions.key"), primary_key=True)


class AdminRole(Base):
    __tablename__ = "admin_roles"
    __table_args__ = (Index("ix_admin_roles_role_admin", "role_id", "admin_id"),)
    admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"), primary_key=True)
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"), primary_key=True)


class Installation(Base):
    __tablename__ = "installation"
    __table_args__ = (CheckConstraint("id = 1"),)
    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    owner_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"), unique=True)
    payment_url: Mapped[str] = mapped_column(String(2048))
    admin_url: Mapped[str] = mapped_column(String(2048))


class AdminAuditLog(Base):
    """Append-only action metadata. Never store credentials or request/response bodies here."""

    __tablename__ = "admin_audit_logs"
    __table_args__ = (
        CheckConstraint(
            "action IN ('owner.initialized', 'admin.created', 'admin.updated', "
            "'admin.roles_changed', 'role.created', 'role.permissions_changed', 'user.updated', "
            "'session.created', 'session.logged_out', 'session.revoked')",
            name="ck_admin_audit_action",
        ),
        CheckConstraint(
            "target_type IN ('user', 'admin', 'role', 'admin_session')",
            name="ck_admin_audit_target",
        ),
        Index("ix_admin_audit_actor_time", "actor_admin_id", "created_at"),
        Index("ix_admin_audit_target_time", "target_type", "target_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    action: Mapped[str] = mapped_column(String(64))
    target_type: Mapped[str] = mapped_column(String(16))
    # Polymorphic reference: retain target identifier even if a role is later removed.
    target_id: Mapped[UUID] = mapped_column()
    correlation_id: Mapped[UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AdminSession(Base):
    __tablename__ = "admin_sessions"
    __table_args__ = (
        CheckConstraint("credential_digest ~ '^[0-9a-f]{64}$'", name="ck_admin_session_digest"),
        CheckConstraint("expires_at > created_at", name="ck_admin_session_expiry"),
        CheckConstraint(
            "revoked_at IS NULL OR revoked_at >= created_at", name="ck_admin_session_revocation"
        ),
        Index("ix_admin_sessions_admin_expiry", "admin_id", "expires_at"),
        Index("ix_admin_sessions_expiry", "expires_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    credential_digest: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
