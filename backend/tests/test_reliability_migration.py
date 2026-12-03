import json
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session
from test_subscriptions import seed

from flexvpn import subscriptions
from flexvpn.models import ProviderOperation
from flexvpn.schema import migration_heads


def test_phase2d_seeded_upgrade_preserves_provider_and_prior_history(engine, phase2_owner):
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        subscriptions.prepare_paid_subscription(
            session, user_id=data.user, product_id=data.product, source_ref=uuid4()
        )
        operation = session.scalar(select(ProviderOperation))
        subscriptions.start_operation(session, operation.id)
        subscriptions.record_operation_problem(
            session,
            operation.id,
            status=subscriptions.OperationStatus.UNCERTAIN,
            evidence_ref="fixture:uncertain",
            error_code="provider.timeout",
        )
        # This fixture represents history created before 0016. Current helpers
        # create a valid Profile mapping, so remove only that newly introduced
        # field before exercising the historical downgrade/upgrade path.
        session.execute(
            text(
                "ALTER TABLE product_provider_mappings "
                "DISABLE TRIGGER protect_product_provider_mappings"
            )
        )
        session.execute(text("UPDATE product_provider_mappings SET profile_id = NULL"))
        session.execute(
            text(
                "ALTER TABLE product_provider_mappings "
                "ENABLE TRIGGER protect_product_provider_mappings"
            )
        )
        session.execute(text("ALTER TABLE provisioning_profiles DISABLE TRIGGER guard_e1_profile"))
        session.execute(text("DELETE FROM provisioning_profiles"))
        session.execute(text("ALTER TABLE provisioning_profiles ENABLE TRIGGER guard_e1_profile"))
        # Likewise pre-0027: every historical version sold decimal GB.
        session.execute(
            text("ALTER TABLE product_versions DISABLE TRIGGER protect_product_versions")
        )
        session.execute(text("UPDATE product_versions SET traffic_unit_bytes = 1000000000"))
        session.execute(
            text("ALTER TABLE product_versions ENABLE TRIGGER protect_product_versions")
        )
    previous = [
        "users",
        "admins",
        "admin_sessions",
        "admin_audit_logs",
        "role_permissions",
        "product_versions",
        "subscriptions",
        "subscription_terms",
        "provider_operations",
        "provider_operation_events",
    ]

    def snapshot():
        def canonical(table, raw):
            row = json.loads(raw)
            if table in {"roles", "role_permissions"}:
                # Phase 5-B1 adds scope/version with defaults; older schemas never had them.
                row.pop("scope", None)
                row.pop("version", None)
            # P5 Part 3 (0027) adds the traffic unit; this history predates it.
            row.pop("traffic_unit_bytes", None)
            if table == "admins":
                # 0040 (R11) adds the nullable removal marker; no earlier admin is removed.
                assert row.pop("removed_at", None) is None
            if table == "subscriptions":
                # 0049 (Issue #110), nullable; no earlier service was added from a panel.
                assert row.pop("imported_at", None) is None
            if table == "subscription_terms" and "duration_days" in row:
                row["duration_seconds"] = row.pop("duration_days") * 86400
            if table == "subscription_terms":
                # Older schemas encode initial versus renewal timing in grant_kind.
                expected_start = "renewal" if row["grant_kind"] == "renewal" else "first_connection"
                assert row.setdefault("validity_start", expected_start) == expected_start
            return json.dumps(row, sort_keys=True)

        with engine.connect() as connection:
            return {
                table: sorted(
                    canonical(table, raw)
                    for raw in connection.execute(
                        text(f"SELECT row_to_json(t)::text FROM {table} t")
                    ).scalars()
                )
                for table in previous
            }

    before = snapshot()
    expected = {
        "ledger_accounts",
        "journal_entries",
        "journal_lines",
        "idempotency_records",
        "outbox_events",
        "stored_files",
    }
    try:
        command.downgrade(config, "0005_subscriptions_provider")
        assert not expected & set(inspect(engine).get_table_names())
        assert snapshot() == before
        command.upgrade(config, "head")
        command.upgrade(config, "head")
        command.check(config)
        assert migration_heads() == frozenset({"0050_service_end_safety"})
        assert expected <= set(inspect(engine).get_table_names())
        assert snapshot() == before
        db = inspect(engine)
        assert (
            str(
                next(c for c in db.get_columns("journal_lines") if c["name"] == "amount_rials")[
                    "type"
                ]
            )
            == "BIGINT"
        )
        assert "uq_idempotency_scope_key" in {
            c["name"] for c in db.get_unique_constraints("idempotency_records")
        }
        with engine.connect() as connection:
            guards = set(
                connection.scalars(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal"))
            )
        assert {f"protect_{table}" for table in expected} <= guards
        command.downgrade(config, "0005_subscriptions_provider")
        command.upgrade(config, "head")
        command.check(config)
        assert snapshot() == before
    finally:
        command.upgrade(config, "head")
