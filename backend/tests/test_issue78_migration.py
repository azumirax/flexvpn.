"""Issue #78 migrations (spec §6.4): forward-safe upgrades and guarded downgrades."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError
from test_payments import setup  # noqa: F401

pytestmark = pytest.mark.integration

CONFIG = Config(str(Path(__file__).parents[1] / "alembic.ini"))


def version(engine):
    with engine.connect() as connection:
        return connection.scalar(text("SELECT version_num FROM alembic_version"))


def columns(engine, table):
    return {column["name"] for column in inspect(engine).get_columns(table)}


def test_0038_payment_sms_removal_round_trip_and_guarded_downgrade(engine, setup):  # noqa: F811
    head = version(engine)
    command.downgrade(CONFIG, "0037_chat_retention_settings")
    for table in ("bank_destinations", "sms_devices", "bank_parsers", "sms_destination_mappings"):
        assert "archived_at" not in columns(engine, table)
    # 0037 still refuses every card delete.
    with pytest.raises(DBAPIError, match="cannot be deleted"), engine.begin() as c:
        c.execute(text("UPDATE bank_destinations SET is_active = false, payment_eligible = false"))
        c.execute(text("DELETE FROM bank_destinations"))
    command.upgrade(CONFIG, "head")
    command.check(CONFIG)
    with engine.begin() as c:
        c.execute(
            text(
                "UPDATE bank_destinations SET is_active = false, payment_eligible = false, "
                "archived_at = now()"
            )
        )
    with pytest.raises(DBAPIError, match="forward recovery"):
        command.downgrade(CONFIG, "0037_chat_retention_settings")
    assert version(engine) == head
    with engine.begin() as c:
        c.execute(text("UPDATE bank_destinations SET archived_at = NULL"))
        # A card without history is deleted by the database once inactive.
        c.execute(text("DELETE FROM bank_destinations"))
    command.downgrade(CONFIG, "0037_chat_retention_settings")
    command.upgrade(CONFIG, "head")
    command.check(CONFIG)


def test_0039_catalog_removal_round_trip_and_guarded_downgrade(engine, phase2_owner):
    from catalog_fixtures import publish_version
    from sqlalchemy.orm import Session

    from flexvpn import catalog

    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        category = catalog.create_category(s, owner, catalog.CategoryInput(name="c")).id
        product = catalog.create_product(s, owner, category, catalog.ProductInput(name="p")).id
        first = publish_version(
            s,
            owner,
            product,
            catalog.VersionInput(
                duration_days=30, traffic_bytes=2**30, selling_price_rials=10, cost_per_gb_rials=0
            ),
        ).id
        publish_version(
            s,
            owner,
            product,
            catalog.VersionInput(
                duration_days=31, traffic_bytes=2**30, selling_price_rials=10, cost_per_gb_rials=0
            ),
        )
    head = version(engine)
    command.downgrade(CONFIG, "0038_payment_sms_removal")
    # 0038 still retains every catalog row.
    with pytest.raises(DBAPIError, match="retained"), engine.begin() as c:
        c.execute(text("DELETE FROM product_categories"))
    command.upgrade(CONFIG, "head")
    command.check(CONFIG)
    with engine.begin() as c:
        c.execute(
            text("UPDATE product_versions SET availability = 'archived' WHERE id = :id"),
            {"id": first},
        )
    with pytest.raises(DBAPIError, match="forward recovery"):
        command.downgrade(CONFIG, "0038_payment_sms_removal")
    assert version(engine) == head


def test_0040_admin_removal_round_trip_and_guarded_downgrade(engine, phase2_owner):
    from test_admin_core import make_admin

    from flexvpn.access import PermissionCode as P

    staff, _ = make_admin(engine, [(P.USERS_READ, "global")])
    head = version(engine)
    command.downgrade(CONFIG, "0039_catalog_removal")
    assert "removed_at" not in columns(engine, "admins")
    command.upgrade(CONFIG, "head")
    command.check(CONFIG)
    with pytest.raises(DBAPIError, match="ck_admin_removed"), engine.begin() as c:
        c.execute(
            text("UPDATE admins SET removed_at = now() WHERE id = :id"),
            {"id": staff.principal.admin_id},
        )
    with engine.begin() as c:
        c.execute(
            text("UPDATE admins SET is_active = false, removed_at = now() WHERE id = :id"),
            {"id": staff.principal.admin_id},
        )
    with pytest.raises(DBAPIError, match="forward recovery"):
        command.downgrade(CONFIG, "0039_catalog_removal")
    assert version(engine) == head


def test_0041_provider_connections_backfill_round_trip_and_guarded_downgrade(engine, phase2_owner):
    from sqlalchemy.orm import Session

    from flexvpn import provider_config

    with Session(engine) as s, s.begin():
        primary = provider_config.create_connection(
            s,
            phase2_owner.principal,
            provider_config.ConnectionInput(
                name="A",
                endpoint="https://a.example.test",
                secret_ref="secret://pasarguard/e2-test",
            ),
        ).id
    head = version(engine)
    command.downgrade(CONFIG, "0040_admin_removal")
    assert "new_services" not in columns(engine, "provider_connections")
    stamp = "SELECT updated_at FROM provider_connections WHERE id = :id"
    with engine.connect() as c:
        stamped = c.scalar(text(stamp), {"id": primary})
    assert "provider_cutovers" not in inspect(engine).get_table_names()
    command.upgrade(CONFIG, "head")
    command.check(CONFIG)
    with engine.connect() as c:
        # Backfill: the single enabled connection takes new services, without restamping it.
        assert c.scalar(
            text("SELECT new_services FROM provider_connections WHERE id = :id"), {"id": primary}
        )
        assert c.scalar(text(stamp), {"id": primary}) == stamped
    # The database keeps one connection for new services and one enabled connection per slot.
    with pytest.raises(DBAPIError, match="uq_provider_secret_slot"), engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO provider_connections (id, provider_type, name, endpoint, secret_ref, "
                "enabled, new_services) VALUES (gen_random_uuid(), 'pasarguard', 'B', "
                "'https://b.example.test', 'secret://pasarguard/e2-test', true, false)"
            )
        )
    # Issue #101 (0048): the same rule is now one new-services connection per provider type.
    with pytest.raises(DBAPIError, match="uq_new_services_per_type"), engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO provider_connections (id, provider_type, name, endpoint, secret_ref, "
                "enabled, new_services) VALUES (gen_random_uuid(), 'pasarguard', 'B', "
                "'https://b.example.test', 'secret://pasarguard/panel-2', true, true)"
            )
        )
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO provider_connections (id, provider_type, name, endpoint, secret_ref, "
                "enabled, new_services) VALUES (gen_random_uuid(), 'pasarguard', 'B', "
                "'https://b.example.test', 'secret://pasarguard/panel-2', true, false)"
            )
        )
    # Two enabled connections cannot go back to the single-master schema.
    with pytest.raises(DBAPIError, match="forward recovery"):
        command.downgrade(CONFIG, "0040_admin_removal")
    assert version(engine) == head


def test_0042_provider_compatibility_round_trip_and_guarded_downgrade(engine, phase2_owner):
    """Issue #83: diagnostics tables and the group removal marker; dropped on downgrade unless
    a new audit action or a removed group was recorded (history is never dropped)."""
    from datetime import UTC, datetime

    from sqlalchemy.orm import Session

    from flexvpn import provider_compatibility, provider_config
    from flexvpn.audit import AuditAction, AuditTarget, record_admin_action

    with Session(engine) as s, s.begin():
        connection = provider_config.create_connection(
            s,
            phase2_owner.principal,
            provider_config.ConnectionInput(
                name="A",
                endpoint="https://a.example.test",
                secret_ref="secret://pasarguard/e2-test",
            ),
        )
        provider_compatibility.record(
            s,
            connection,
            {"system": ("compatible", None)},
            version="5.6.0",
            at=datetime.now(UTC),
            trigger="auto",
        )
        connection_id = connection.id
    import asyncio

    import httpx
    from test_live_provisioning import Panel

    from flexvpn.models import ProviderGroup
    from flexvpn.provisioning import refresh_groups

    panel = Panel()
    with Session(engine) as s, s.begin():
        asyncio.run(refresh_groups(s, phase2_owner.principal, connection_id, panel.factory))
    head = version(engine)
    command.downgrade(CONFIG, "0041_provider_connections")
    assert "provider_compatibility" not in inspect(engine).get_table_names()
    assert "provider_capability_results" not in inspect(engine).get_table_names()
    assert "removed_at" not in {c["name"] for c in inspect(engine).get_columns("provider_groups")}
    with Session(engine) as s:
        # The checkout/executor paths record nothing on an older schema (upgrade window).
        assert not provider_compatibility.schema_ready(s)
    # A group sync during the upgrade window works without the removal marker: a group the
    # panel no longer lists is only disabled, as before 0042.
    with Session(engine) as s:
        assert s.scalar(select(ProviderGroup.enabled)) is True
    original = panel.handle
    panel.handle = lambda request: (
        httpx.Response(200, json={"groups": [], "total": 0})
        if request.url.path == "/api/groups"
        else original(request)
    )
    with Session(engine) as s, s.begin():
        asyncio.run(refresh_groups(s, phase2_owner.principal, connection_id, panel.factory))
    with Session(engine) as s:
        assert s.scalar(select(ProviderGroup.enabled)) is False
    command.upgrade(CONFIG, "head")
    command.check(CONFIG)
    with pytest.raises(DBAPIError, match="ck_capability_"), engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO provider_capability_results (connection_id, capability, status, "
                "endpoint, secret_ref, checked_at) VALUES (:id, 'groups', 'green', 'x', 'y', now())"
            ),
            {"id": connection_id},
        )
    with pytest.raises(DBAPIError, match="ck_capability_scope"), engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO provider_capability_results (connection_id, capability, scope, "
                "status, endpoint, secret_ref, checked_at) "
                "VALUES (:id, 'modify', '9', 'compatible', 'x', 'y', now())"
            ),
            {"id": connection_id},
        )
    with engine.begin() as c:
        # A WRITE capability result from a real outcome (no version gate is stored).
        c.execute(
            text(
                "INSERT INTO provider_capability_results (connection_id, capability, status, "
                "error_code, endpoint, secret_ref, checked_at, adapter_contract, restricted_at) "
                "VALUES (:id, 'create', 'incompatible', 'request_rejected', 'x', 'y', now(), "
                "'2026-11-04', now())"
            ),
            {"id": connection_id},
        )
        c.execute(
            text(
                "INSERT INTO provider_groups (id, provider_connection_id, external_id, name, "
                "enabled, removed_at) VALUES (gen_random_uuid(), :id, '99', 'Gone', false, now())"
            ),
            {"id": connection_id},
        )
    with pytest.raises(DBAPIError, match="forward recovery"):
        command.downgrade(CONFIG, "0041_provider_connections")
    assert version(engine) == head
    with engine.begin() as c:
        c.execute(text("UPDATE provider_groups SET removed_at = NULL"))
    with Session(engine) as s, s.begin():
        record_admin_action(
            s,
            actor_admin_id=phase2_owner.principal.admin_id,
            action=AuditAction.PROVIDER_COMPATIBILITY_CHECKED,
            target_type=AuditTarget.PROVIDER,
            target_id=connection_id,
        )
    with pytest.raises(DBAPIError, match="forward recovery"):
        command.downgrade(CONFIG, "0041_provider_connections")
    assert version(engine) == head
