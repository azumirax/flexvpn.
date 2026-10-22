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
    assert migration_heads() == frozenset({"0030_payment_sms_reliability"})
    names = set(inspect(engine).get_table_names())
    assert {"customer_assignments", "admin_login_proofs"} <= names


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
            == "0030_payment_sms_reliability"
        )
