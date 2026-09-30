from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode, require_permission
from flexvpn.models import Admin, AdminAuditLog, Installation, Permission, TelegramIdentity, User

pytestmark = pytest.mark.integration


def test_upgrade_preserves_phase1_owner_and_round_trip(engine: Engine) -> None:
    """Exercise real upgrades on the guarded, disposable *_test database only."""
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    user_id, admin_id, role_id = uuid4(), uuid4(), uuid4()
    try:
        command.downgrade(config, "0001_foundation")
        with engine.begin() as connection:
            # Explicit Phase 1 columns: runtime models now also contain Phase 2 columns.
            connection.execute(text("INSERT INTO users (id) VALUES (:id)"), {"id": user_id})
            connection.execute(
                text("INSERT INTO telegram_identities (telegram_id, user_id) VALUES (601, :id)"),
                {"id": user_id},
            )
            connection.execute(
                text("INSERT INTO admins (id, user_id) VALUES (:id, :user)"),
                {"id": admin_id, "user": user_id},
            )
            connection.execute(
                text("INSERT INTO roles (id, name) VALUES (:id, 'owner')"), {"id": role_id}
            )
            connection.execute(text("INSERT INTO permissions (key) VALUES ('*')"))
            connection.execute(
                text("INSERT INTO role_permissions (role_id, permission_key) VALUES (:id, '*')"),
                {"id": role_id},
            )
            connection.execute(
                text("INSERT INTO admin_roles (admin_id, role_id) VALUES (:admin, :role)"),
                {"admin": admin_id, "role": role_id},
            )
            connection.execute(
                text(
                    "INSERT INTO installation (id, owner_admin_id, payment_url, admin_url) "
                    "VALUES (1, :admin, 'https://pay.example.test', 'https://admin.example.test')"
                ),
                {"admin": admin_id},
            )
        command.upgrade(config, "head")
        command.upgrade(config, "head")
        command.check(config)
        with Session(engine) as session:
            identity = session.get(TelegramIdentity, 601)
            assert (
                identity is not None and identity.user_id == user_id and identity.username is None
            )
            user = session.get(User, user_id)
            admin = session.get(Admin, admin_id)
            installation = session.get(Installation, 1)
            assert user is not None and user.is_active and user.created_at.tzinfo is not None
            assert admin is not None and admin.is_active and admin.user_id == user_id
            assert installation is not None and installation.owner_admin_id == admin_id
            assert set(PermissionCode).issubset(set(session.scalars(select(Permission.key))))
            for code in PermissionCode:
                require_permission(session, admin_id, code)
            # Do not invent historical audit entries for preexisting installations.
            assert session.scalar(select(AdminAuditLog)) is None
        db = inspect(engine)
        expected = {
            "admin_roles": "ix_admin_roles_role_admin",
            "role_permissions": "ix_role_permissions_permission_role",
            "admin_audit_logs": "ix_admin_audit_actor_time",
        }
        for table, index in expected.items():
            assert index in {item["name"] for item in db.get_indexes(table)}
        assert "ix_admin_audit_target_time" in {
            item["name"] for item in db.get_indexes("admin_audit_logs")
        }
        command.downgrade(config, "0001_foundation")
        assert "admin_audit_logs" not in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT owner_admin_id FROM installation")) == admin_id
        command.upgrade(config, "head")
        command.check(config)
    finally:
        command.upgrade(config, "head")
