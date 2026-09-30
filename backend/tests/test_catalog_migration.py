from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.models import AdminAuditLog, Permission


def test_upgrade_preserves_identity_sessions_grants_and_round_trip(engine: Engine) -> None:
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    user, admin, role, login = uuid4(), uuid4(), uuid4(), uuid4()
    try:
        command.downgrade(config, "0003_admin_sessions")
        with engine.begin() as c:
            c.execute(text("INSERT INTO users (id) VALUES (:id)"), {"id": user})
            c.execute(
                text("INSERT INTO admins (id, user_id) VALUES (:id, :user)"),
                {"id": admin, "user": user},
            )
            c.execute(
                text("INSERT INTO roles (id, name) VALUES (:id, 'catalog_migration_test')"),
                {"id": role},
            )
            c.execute(
                text("INSERT INTO admin_roles (admin_id, role_id) VALUES (:admin, :role)"),
                {"admin": admin, "role": role},
            )
            c.execute(
                text(
                    "INSERT INTO role_permissions (role_id, permission_key) "
                    "VALUES (:id, 'users.read')"
                ),
                {"id": role},
            )
            c.execute(
                text(
                    "INSERT INTO admin_sessions "
                    "(id, admin_id, credential_digest, created_at, expires_at) "
                    "VALUES (:id, :admin, :digest, now(), now() + interval '1 hour')"
                ),
                {"id": login, "admin": admin, "digest": "a" * 64},
            )
        command.upgrade(config, "head")
        command.upgrade(config, "head")
        command.check(config)
        with engine.connect() as c:
            assert c.scalar(text("SELECT user_id FROM admins WHERE id=:id"), {"id": admin}) == user
            assert (
                c.scalar(text("SELECT admin_id FROM admin_sessions WHERE id=:id"), {"id": login})
                == admin
            )
            assert (
                c.scalar(
                    text("SELECT permission_key FROM role_permissions WHERE role_id=:id"),
                    {"id": role},
                )
                == "users.read"
            )
        db = inspect(engine)
        assert {"product_categories", "products", "product_versions"} <= set(db.get_table_names())
        assert db.get_foreign_keys("products")[0]["referred_table"] == "product_categories"
        assert db.get_foreign_keys("product_versions")[0]["referred_table"] == "products"
        cols = {c["name"]: c for c in db.get_columns("product_versions")}
        assert str(cols["traffic_bytes"]["type"]) == "BIGINT"
        assert str(cols["selling_price_rials"]["type"]) == "BIGINT"
        assert str(cols["cost_per_gb_rials"]["type"]) == "BIGINT"
        assert "uq_product_current_version" in {
            i["name"] for i in db.get_indexes("product_versions")
        }
        with engine.begin() as c:
            c.execute(
                text(
                    "INSERT INTO admin_audit_logs "
                    "(id, actor_admin_id, action, target_type, target_id) "
                    "VALUES (:id, :admin, 'category.created', 'category', :target)"
                ),
                {"id": uuid4(), "admin": admin, "target": uuid4()},
            )
        command.downgrade(config, "0003_admin_sessions")
        assert "products" not in inspect(engine).get_table_names()
        with Session(engine) as session:
            assert session.scalar(select(AdminAuditLog.action)) == "category.created"
        command.upgrade(config, "head")
        command.check(config)
        with Session(engine) as session:
            assert set(PermissionCode) <= set(session.scalars(select(Permission.key)))
            assert session.scalar(select(AdminAuditLog.action)) == "category.created"
    finally:
        command.upgrade(config, "head")
