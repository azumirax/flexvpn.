# ruff: noqa: E501
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from flexvpn.access import effective_access
from flexvpn.models import Admin, Role
from flexvpn.schema import migration_heads

pytestmark = pytest.mark.integration


def config():
    return Config(str(Path(__file__).parents[1] / "alembic.ini"))


def test_empty_roundtrip_head_and_drift(engine):
    assert engine.url.database.startswith("flexvpn_migration_")
    command.downgrade(config(), "0019_renewal_codes")
    columns = {c["name"] for c in inspect(engine).get_columns("role_permissions")}
    assert "scope" not in columns
    assert "customer_assignments" not in inspect(engine).get_table_names()
    command.upgrade(config(), "head")
    command.check(config())
    assert migration_heads() == frozenset({"0050_service_end_safety"})
    names = set(inspect(engine).get_table_names())
    assert "admin_login_proofs" in names
    assert "customer_assignments" not in names  # removed with customer assignment (0050)


def test_existing_grants_stay_global_and_owner_is_not_narrowed(engine):
    command.downgrade(config(), "0019_renewal_codes")
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO users(id) VALUES ('00000000-0000-0000-0000-000000000001')")
        )
        connection.execute(
            text(
                "INSERT INTO admins(id, user_id) VALUES ('00000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-000000000001')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO roles(id, name) VALUES ('00000000-0000-0000-0000-000000000003', 'legacy')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO admin_roles(admin_id, role_id) VALUES ('00000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-000000000003')"
            )
        )
        connection.execute(
            text("INSERT INTO permissions(key) VALUES ('users.read') ON CONFLICT DO NOTHING")
        )
        connection.execute(
            text(
                "INSERT INTO role_permissions(role_id, permission_key) VALUES ('00000000-0000-0000-0000-000000000003', 'users.read')"
            )
        )
    command.upgrade(config(), "head")
    with Session(engine) as session:
        admin = session.get(Admin, UUID("00000000-0000-0000-0000-000000000002"))
        access = effective_access(session, admin.id)
        assert {c: s.value for c, s in access.scopes.items()} == {"users.read": "global"}
        assert session.get(Role, UUID("00000000-0000-0000-0000-000000000003")).version == 1


def test_downgrade_refuses_to_discard_scope_history(engine):
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO users(id) VALUES ('00000000-0000-0000-0000-000000000011')")
        )
        connection.execute(
            text(
                "INSERT INTO admins(id, user_id) VALUES ('00000000-0000-0000-0000-000000000012', '00000000-0000-0000-0000-000000000011')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO roles(id, name) VALUES ('00000000-0000-0000-0000-000000000013', 'scoped')"
            )
        )
        connection.execute(
            text("INSERT INTO permissions(key) VALUES ('users.read') ON CONFLICT DO NOTHING")
        )
        connection.execute(
            text(
                "INSERT INTO role_permissions(role_id, permission_key, scope) VALUES ('00000000-0000-0000-0000-000000000013', 'users.read', 'own')"
            )
        )
    with pytest.raises(DBAPIError, match="forward recovery"):
        command.downgrade(config(), "0019_renewal_codes")
    with engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version"))
            == "0050_service_end_safety"
        )


def test_role_archive_rules_live_in_the_database_and_guard_downgrade(engine):
    """0034 (G4): the database itself refuses archiving the owner role or an assigned role, and
    assigning an archived role; the downgrade keeps recorded archives."""
    ids = {
        "user": "00000000-0000-0000-0000-000000000021",
        "admin": "00000000-0000-0000-0000-000000000022",
        "held": "00000000-0000-0000-0000-000000000023",
        "spare": "00000000-0000-0000-0000-000000000024",
        "owner": "00000000-0000-0000-0000-000000000025",
    }
    with engine.begin() as connection:
        connection.execute(text(f"INSERT INTO users(id) VALUES ('{ids['user']}')"))
        connection.execute(
            text(f"INSERT INTO admins(id, user_id) VALUES ('{ids['admin']}', '{ids['user']}')")
        )
        connection.execute(
            text(
                f"INSERT INTO roles(id, name) VALUES ('{ids['held']}', 'held'), "
                f"('{ids['spare']}', 'spare'), ('{ids['owner']}', 'owner')"
            )
        )
        connection.execute(
            text(
                f"INSERT INTO admin_roles(admin_id, role_id) VALUES ('{ids['admin']}', '{ids['held']}')"
            )
        )
    archive = "UPDATE roles SET archived_at = now(), archived_by_admin_id = '{a}' WHERE id = '{r}'"
    for role, message in (("held", "assigned role"), ("owner", "owner role")):
        with pytest.raises(DBAPIError, match=message), engine.begin() as connection:
            connection.execute(text(archive.format(a=ids["admin"], r=ids[role])))
    with pytest.raises(DBAPIError, match="ck_role_archive"), engine.begin() as connection:
        connection.execute(
            text(f"UPDATE roles SET archived_at = now() WHERE id = '{ids['spare']}'")
        )
    with engine.begin() as connection:
        connection.execute(text(archive.format(a=ids["admin"], r=ids["spare"])))
    with pytest.raises(DBAPIError, match="archived role"), engine.begin() as connection:
        connection.execute(
            text(
                f"INSERT INTO admin_roles(admin_id, role_id) VALUES ('{ids['admin']}', '{ids['spare']}')"
            )
        )
    with pytest.raises(DBAPIError, match="forward recovery"):
        command.downgrade(config(), "0033_order_status_notices")
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE roles SET archived_at = NULL, archived_by_admin_id = NULL "
                f"WHERE id = '{ids['spare']}'"
            )
        )
    command.downgrade(config(), "0033_order_status_notices")
    assert "archived_at" not in {c["name"] for c in inspect(engine).get_columns("roles")}
    command.upgrade(config(), "head")
    command.check(config())
