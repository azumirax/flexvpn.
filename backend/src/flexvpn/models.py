from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)


class TelegramIdentity(Base):
    __tablename__ = "telegram_identities"
    __table_args__ = (CheckConstraint("telegram_id > 0"),)
    telegram_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), unique=True)
    username: Mapped[str | None] = mapped_column(String(32))


class Admin(Base):
    __tablename__ = "admins"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), unique=True)


class Role(Base):
    __tablename__ = "roles"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(64), unique=True)


class Permission(Base):
    __tablename__ = "permissions"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)


class RolePermission(Base):
    __tablename__ = "role_permissions"
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"), primary_key=True)
    permission_key: Mapped[str] = mapped_column(ForeignKey("permissions.key"), primary_key=True)


class AdminRole(Base):
    __tablename__ = "admin_roles"
    admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"), primary_key=True)
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"), primary_key=True)


class Installation(Base):
    __tablename__ = "installation"
    __table_args__ = (CheckConstraint("id = 1"),)
    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    owner_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"), unique=True)
    payment_url: Mapped[str] = mapped_column(String(2048))
    admin_url: Mapped[str] = mapped_column(String(2048))
