from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.models import AdminAuditLog, Permission


def test_phase2c_seeded_upgrade_retains_catalog_identity_sessions_grants_audit(
    engine: Engine,
) -> None:
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    user, admin, category, product, version, event, login, role = [uuid4() for _ in range(8)]
    try:
        command.downgrade(config, "0004_catalog_pricing")
        with engine.begin() as c:
            c.execute(text("INSERT INTO users (id) VALUES (:id)"), {"id": user})
            c.execute(
                text("INSERT INTO admins (id, user_id) VALUES (:id, :user)"),
                {"id": admin, "user": user},
            )
            c.execute(
                text("INSERT INTO roles (id,name) VALUES (:id,'phase2c_migration')"), {"id": role}
            )
            c.execute(
                text("INSERT INTO admin_roles (admin_id,role_id) VALUES (:admin,:role)"),
                {"admin": admin, "role": role},
            )
            c.execute(
                text(
                    "INSERT INTO role_permissions (role_id,permission_key) VALUES "
                    "(:role,'pricing.read')"
                ),
                {"role": role},
            )
            c.execute(
                text(
                    "INSERT INTO admin_sessions "
                    "(id,admin_id,credential_digest,created_at,expires_at) VALUES "
                    "(:id,:admin,:digest,now(),now()+interval '1 hour')"
                ),
                {"id": login, "admin": admin, "digest": "a" * 64},
            )
            c.execute(
                text("INSERT INTO product_categories (id,name) VALUES (:id,'old category')"),
                {"id": category},
            )
            c.execute(
                text(
                    "INSERT INTO products (id,category_id,name) VALUES (:id,:category,'old "
                    "product')"
                ),
                {"id": product, "category": category},
            )
            c.execute(
                text(
                    "INSERT INTO product_versions "
                    "(id,product_id,version_number,duration_days,traffic_bytes,selling_pric"
                    "e_rials,cost_per_gb_rials,availability,is_current) VALUES "
                    "(:id,:product,1,30,50000000000,500000,15000,'available',true)"
                ),
                {"id": version, "product": product},
            )
            c.execute(
                text(
                    "INSERT INTO admin_audit_logs "
                    "(id,actor_admin_id,action,target_type,target_id) VALUES "
                    "(:id,:admin,'version.published','product_version',:version)"
                ),
                {"id": event, "admin": admin, "version": version},
            )
            before = c.execute(
                text("SELECT * FROM product_versions WHERE id=:id"), {"id": version}
            ).one()
        command.upgrade(config, "head")
        command.upgrade(config, "head")
        command.check(config)
        db = inspect(engine)
        expected = {
            "provider_connections",
            "provider_groups",
            "product_provider_mappings",
            "subscriptions",
            "subscription_terms",
            "usage_snapshots",
            "provider_operations",
            "provider_operation_events",
            "subscription_events",
            "trial_policies",
            "trial_grants",
        }
        assert expected <= set(db.get_table_names())
        # Issue #78 R9 (0041, spec §6.4): one connection holds new services and one enabled
        # connection uses each secret slot; this replaces the single enabled master. Issue #101
        # (0048): one new-services connection per provider type.
        assert {"uq_new_services_per_type", "uq_provider_secret_slot"} <= {
            i["name"] for i in db.get_indexes("provider_connections")
        }
        assert "uq_unresolved_subscription_operation" in {
            i["name"] for i in db.get_indexes("provider_operations")
        }
        assert "uq_enabled_version_mapping" in {
            i["name"] for i in db.get_indexes("product_provider_mappings")
        }
        assert "fk_subscription_confirmed_term" in {
            i["name"] for i in db.get_foreign_keys("subscriptions")
        }
        assert "fk_term_usage_subscription" in {
            i["name"] for i in db.get_foreign_keys("subscription_terms")
        }
        assert "fk_trial_subscription_user" in {
            i["name"] for i in db.get_foreign_keys("trial_grants")
        }
        assert "uq_trial_user_issuance" in {
            i["name"] for i in db.get_unique_constraints("trial_grants")
        }
        assert "ck_subscription_hold_time" in {
            i["name"] for i in db.get_check_constraints("subscriptions")
        }
        for table in [
            "provider_connections",
            "provider_groups",
            "product_provider_mappings",
            "trial_grants",
            "subscription_terms",
            "usage_snapshots",
            "provider_operations",
        ]:
            assert db.get_foreign_keys(table) or table == "provider_connections"
        for table in ["subscription_terms", "usage_snapshots", "trial_grants"]:
            columns = {c["name"]: c for c in db.get_columns(table)}
            assert (
                str(
                    columns["traffic_bytes" if table != "usage_snapshots" else "remaining_bytes"][
                        "type"
                    ]
                )
                == "BIGINT"
            )
        with engine.connect() as c:
            assert (
                # 0027 appends the defaulted traffic unit; the historic columns are unchanged.
                c.execute(
                    text("SELECT * FROM product_versions WHERE id=:id"), {"id": version}
                ).one()[: len(before)]
                == before
            )
            assert (
                c.scalar(text("SELECT admin_id FROM admin_sessions WHERE id=:id"), {"id": login})
                == admin
            )
            assert (
                c.scalar(
                    text("SELECT permission_key FROM role_permissions WHERE role_id=:id"),
                    {"id": role},
                )
                == "pricing.read"
            )
            guards = set(c.scalars(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")))
            assert {f"protect_{table}" for table in expected} <= guards
        with engine.begin() as c:
            c.execute(
                text(
                    "INSERT INTO admin_audit_logs "
                    "(id,actor_admin_id,action,target_type,target_id) VALUES "
                    "(:id,:admin,'provider.created','provider',:target)"
                ),
                {"id": uuid4(), "admin": admin, "target": uuid4()},
            )
        command.downgrade(config, "0004_catalog_pricing")
        assert not expected & set(inspect(engine).get_table_names())
        with Session(engine) as session:
            assert "provider.created" in set(session.scalars(select(AdminAuditLog.action)))
        command.upgrade(config, "head")
        command.check(config)
        with Session(engine) as session:
            assert set(PermissionCode) <= set(session.scalars(select(Permission.key)))
            assert "provider.created" in set(session.scalars(select(AdminAuditLog.action)))
        with engine.connect() as c:
            assert (
                # 0027 appends the defaulted traffic unit; the historic columns are unchanged.
                c.execute(
                    text("SELECT * FROM product_versions WHERE id=:id"), {"id": version}
                ).one()[: len(before)]
                == before
            )
    finally:
        command.upgrade(config, "head")
