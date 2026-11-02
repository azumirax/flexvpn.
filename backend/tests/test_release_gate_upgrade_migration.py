# ruff: noqa: F811
"""Release gate: a live 0027 database upgraded through 0028/0029, and their downgrade limits.

Production-shaped data at 0027: settled, cancelled and expired history (ledger, receipts,
consumed SMS), open attempts on both sides of their deadline, a queued SMS and queued
re-evaluations, pre-ceiling policy versions (+5/+5/+15 toman and a maximum above 1,500 toman)
and a running broadcast. Fresh-install drift (`alembic check`) is already asserted by
test_p5_ops_migration / test_phase6_migration and CI; it is re-run here on upgraded data.
"""

import time
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_broadcast_stop import broadcast, stop
from test_payment_decisions import accept, decide, review_for
from test_payments import RECEIPT, attempt, configure, data, expired, setup, submit  # noqa: F401
from test_sms_settlement import body, deliver, new_attempt, sms_setup  # noqa: F401

from flexvpn import customer_controls, orders, payments, sms_gateway
from flexvpn.models import PaymentPolicyVersion
from flexvpn.outbox import acknowledge, claim_events
from flexvpn.payment_matching import maintenance, process_event, reevaluate_attempt

CONFIG = Config(str(Path(__file__).parents[1] / "alembic.ini"))
FINANCIAL = (
    "service_orders",
    "order_funding",
    "wallet_accounts",
    "wallet_holds",
    "payment_policy_versions",
    "payment_attempts",
    "amount_reservations",
    "customer_payment_sessions",
    "payment_receipts",
    "late_payment_claims",
    "payment_reviews",
    "review_sms_evidence",
    "accepted_payments",
    "payment_allocations",
    "payment_receipt_consumptions",
    "order_settlements",
    "sms_events",
    "sms_processing",
    "sms_evidence_consumptions",
    "journal_entries",
    "journal_lines",
    "stored_files",
    "outbox_events",
    "idempotency_records",
    "admin_audit_logs",
    "broadcast_jobs",
)
IMMUTABLE = (
    "payment_policy_versions",
    "payment_receipts",
    "accepted_payments",
    "payment_allocations",
    "payment_receipt_consumptions",
    "order_settlements",
    "sms_events",
    "sms_evidence_consumptions",
    "journal_entries",
    "journal_lines",
)
# Columns 0028-0031 add; everything else must be byte-identical across a migration.
ADDED = (
    "reason_seen_at",
    "stopped_at",
    "stopped_by_admin_id",
    "reconciliation_id",
    "customer_reason",
)


class Highest:
    """0027 code had no ceiling: emulate it quoting above 1,500 toman."""

    def choice(self, values: list[int]) -> int:
        return max(values)


def snapshot(engine, tables=FINANCIAL, strip=ADDED):
    minus = "".join(f" - '{column}'" for column in strip)
    with engine.connect() as connection:
        return {
            table: sorted(
                connection.scalars(text(f"SELECT (to_jsonb(r){minus})::text FROM {table} r"))
            )
            for table in tables
        }


def version(engine):
    with engine.connect() as connection:
        return connection.scalar(text("SELECT version_num FROM alembic_version"))


def state(engine, view):
    """(reservation status, released_at, attempt status, deadline), schema-version agnostic."""
    with engine.connect() as connection:
        return tuple(
            connection.execute(
                text(
                    "SELECT r.status, r.released_at, a.status, a.deadline FROM payment_attempts a "
                    "JOIN amount_reservations r ON r.attempt_id = a.id WHERE a.public_token = :t"
                ),
                {"t": view.public_token},
            ).one()
        )


def count(engine, table, where="true"):
    with engine.connect() as connection:
        return connection.scalar(text(f"SELECT count(*) FROM {table} WHERE {where}"))


def pre_ceiling_policy(engine, initial=14_900, step=50, maximum=20_000):
    """A policy version as 0027 allowed it (default: start +1,490, step +5, max +2,000 toman)."""
    with Session(engine) as session, session.begin():
        current = session.scalar(
            select(PaymentPolicyVersion).where(PaymentPolicyVersion.is_current)
        )
        current.is_current = False
        session.flush()
        session.add(
            PaymentPolicyVersion(
                window_seconds=900,
                sms_grace_seconds=900,
                late_window_seconds=3600,
                initial_uplift_rial=initial,
                step_rial=step,
                max_uplift_rial=maximum,
                receipt_max_bytes=current.receipt_max_bytes,
                receipt_content_types=list(current.receipt_content_types),
            )
        )


def lapse(engine, *views):
    with engine.connect() as connection:
        wait = connection.scalar(
            text(
                "SELECT extract(epoch FROM max(deadline) - clock_timestamp()) "
                "FROM payment_attempts WHERE public_token = ANY(:t)"
            ),
            {"t": [view.public_token for view in views]},
        )
    if wait > 0:
        time.sleep(float(wait) + 0.05)


def work(engine, files):
    """One payment worker cycle (worker.payment_operations) without Celery."""
    with Session(engine) as session, session.begin():
        maintenance(session)
    for claim in claim_events(
        engine,
        limit=50,
        lease=timedelta(minutes=5),
        event_types=("sms.process", "payment.reevaluate"),
    ):
        if claim.event_type == "sms.process":
            process_event(engine, files, claim.aggregate_id)
        else:
            with Session(engine) as session, session.begin():
                reevaluate_attempt(session, claim.aggregate_id)
        acknowledge(engine, claim)


def test_upgrade_from_0027_keeps_in_flight_payments_and_history(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    admin = phase2_owner.principal
    # A. History made by real flows, then carried down to 0027 as an older installation holds it.
    _, paid = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, paid)
    deliver(engine, setup, sms_setup, body=body(paid.expected_amount_rial))
    with Session(engine) as session, session.begin():
        cancelled_order, cancelled = attempt(session, data)
        orders.close_order(session, data.actor, cancelled_order.id, key="close")
    job = broadcast(engine, admin, "running")
    with Session(engine) as session, session.begin():
        customer_controls.expand_broadcast(session, job, limit=1)
    _, lapsed = expired(engine, data, phase2_owner)
    assert state(engine, paid)[:3] == ("held", None, "accepted")
    assert state(engine, cancelled)[:3] == ("held", None, "cancelled")
    head = snapshot(engine)
    head_amounts = snapshot(engine, ("amount_reservations",), ADDED + ("status", "released_at"))

    command.downgrade(CONFIG, "0027_p5_part3")
    low = snapshot(engine)
    assert {t: rows for t, rows in low.items() if t != "amount_reservations"} == {
        t: rows for t, rows in head.items() if t != "amount_reservations"
    }
    # The only data change: 0027 cannot keep a closed attempt's hold, so 0028's downgrade ends it.
    assert (
        snapshot(engine, ("amount_reservations",), ADDED + ("status", "released_at"))
        == head_amounts
    )
    assert [state(engine, v)[0] for v in (paid, cancelled, lapsed)] == ["released"] * 3

    # B. In flight at 0027 when the upgrade starts.
    pre_ceiling_policy(engine)
    with monkeypatch.context() as patch:
        patch.setattr(payments, "MAX_UPLIFT_RIAL", 20_000)
        patch.setattr(payments, "QUOTE_RANDOM", Highest())
        _, over = new_attempt(engine, data, monkeypatch)
    assert over.uplift_rial > 15_000
    # Distinct receipt bytes: a reused receipt would rightly go to review instead.
    submit(engine, setup, data, over, key="over", content=RECEIPT + b"\nover")
    with monkeypatch.context() as patch:
        patch.setattr(sms_gateway, "observe", lambda *args, **kwargs: None)  # no #44 at 0027
        deliver(engine, setup, sms_setup, body=body(over.expected_amount_rial), process=False)
    with Session(engine) as session, session.begin():
        _, live = attempt(session, data)
    assert live.uplift_rial == 14_900
    # 0027 cannot even store "closed but still held": its deferred coherence trigger refuses it.
    with pytest.raises(DBAPIError, match="coherent reservation"), engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE payment_attempts SET status = 'cancelled', "
                "closed_at = clock_timestamp() WHERE public_token = :t"
            ),
            {"t": live.public_token},
        )
    configure(
        engine,
        phase2_owner,
        window_seconds=5,
        initial_uplift_toman=5,
        step_toman=5,
        max_uplift_toman=15,
    )
    with Session(engine) as session, session.begin():
        _, waiting = attempt(session, data)  # timely receipt, then an SMS outage
        _, idle = attempt(session, data)  # no receipt; the worker is down at its deadline
    submit(engine, setup, data, waiting, key="waiting", content=RECEIPT + b"\nwaiting")
    pre_ceiling_policy(engine)  # the active policy at upgrade time is above the ceiling
    lapse(engine, waiting, idle)
    assert state(engine, waiting)[::2] == ("held", "evidence_submitted")
    assert state(engine, idle)[::2] == ("held", "awaiting_evidence")
    before = snapshot(engine)

    # C. Upgrade: schema only. Nothing is deleted, rewritten or normalized.
    command.upgrade(CONFIG, "head")
    assert snapshot(engine) == before
    for view in (over, live):
        assert state(engine, view)[0] == "held"
    for view in (waiting, idle):
        assert state(engine, view)[0] == "held"  # past deadline, open: coherent under 0028 too
    assert count(engine, "payment_reviews") == count(
        engine, "payment_reviews", "reason_seen_at = '{}'::jsonb"
    )
    command.check(CONFIG)

    # A new quote caps the legacy +2,000 maximum at +1,500 toman and skips held amounts.
    with Session(engine) as session, session.begin():
        assert [attempt(session, data)[1].uplift_rial for _ in range(2)] == [14_950, 15_000]
    with pytest.raises(payments.PaymentUnavailable), Session(engine) as session, session.begin():
        attempt(session, data)
    # The quote path itself ended the expired holds exactly at their deadlines.
    for view in (waiting, idle):
        status, released_at, _, deadline = state(engine, view)
        assert (status, released_at) == ("released", deadline)

    work(engine, setup.files)
    assert state(engine, over)[:3] == ("held", None, "accepted")  # paid before its deadline
    assert state(engine, live)[::2] == ("held", "awaiting_evidence")
    assert state(engine, waiting)[::2] == ("released", "evidence_submitted")  # SMS grace only
    assert state(engine, idle)[::2] == ("released", "expired")
    # The queued pre-upgrade jobs (including the already processed first SMS) settle once each.
    assert count(engine, "accepted_payments") == count(engine, "order_settlements") == 2
    assert count(engine, "service_orders", "status = 'paid'") == 2
    assert count(engine, "sms_evidence_consumptions") == 2
    after = snapshot(engine)
    for table in IMMUTABLE:
        assert set(before[table]) <= set(after[table]), table
    for table in ("payment_attempts", "amount_reservations", "service_orders", "outbox_events"):
        assert len(after[table]) >= len(before[table]), table

    # D. Downgrade limits.
    command.downgrade(CONFIG, "0028_payment_ownership")  # no broadcast stop recorded yet
    kept = snapshot(engine)
    with pytest.raises(DBAPIError, match="Exact-ownership data exists"):
        command.downgrade(CONFIG, "0027_p5_part3")  # `waiting` was released while still open
    assert version(engine) == "0028_payment_ownership"
    assert snapshot(engine) == kept
    command.upgrade(CONFIG, "head")
    stop(engine, admin, job, "stop")
    kept = snapshot(engine, strip=())
    with pytest.raises(DBAPIError, match="Stopped broadcast history exists"):
        command.downgrade(CONFIG, "0028_payment_ownership")
    assert version(engine) == "0037_chat_retention_settings"
    assert snapshot(engine, strip=()) == kept


def test_receipt_exclusion_history_refuses_downgrade_below_0028(
    engine, setup, data, phase2_owner, monkeypatch
):
    actor = phase2_owner.principal
    _, first = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, first)
    decide(engine, actor, review_for(engine, first), "first", **accept(first))
    _, second = new_attempt(engine, data, monkeypatch)
    reused = submit(engine, setup, data, second, key="second")
    submit(engine, setup, data, second, key="fresh", content=RECEIPT + b"\nseparate")
    reason = "Bank statement shows a separate deposit"
    rid = review_for(engine, second)
    decide(
        engine,
        actor,
        rid,
        "excluded",
        **accept(second, excluded_receipt_ids=(reused.id,), exclusion_reason=reason),
    )
    tables = (*FINANCIAL, "payment_receipt_exclusions")
    kept = snapshot(engine, tables)
    assert len(kept["payment_receipt_exclusions"]) == 1
    command.downgrade(CONFIG, "0028_payment_ownership")
    with pytest.raises(DBAPIError, match="Exact-ownership data exists"):
        command.downgrade(CONFIG, "0027_p5_part3")
    assert version(engine) == "0028_payment_ownership"
    assert snapshot(engine, tables) == kept
    command.upgrade(CONFIG, "head")
    assert snapshot(engine, tables) == kept


def test_legacy_policy_starting_above_the_ceiling_never_quotes_over_it(
    engine, setup, data, phase2_owner
):
    command.downgrade(CONFIG, "0027_p5_part3")
    pre_ceiling_policy(engine, initial=20_000, maximum=30_000)
    command.upgrade(CONFIG, "head")
    # No permitted amount exists: checkout is temporarily unavailable and payment admins are told.
    with pytest.raises(payments.PaymentUnavailable), Session(engine) as session, session.begin():
        attempt(session, data)
    assert count(engine, "payment_attempts") == 0
    assert count(engine, "outbox_events", "event_type = 'payment.amounts_exhausted'") == 1
    configure(engine, phase2_owner)  # republishing within the ceiling restores checkout
    with Session(engine) as session, session.begin():
        assert attempt(session, data)[1].uplift_rial == 10


def test_downgrade_restores_the_exact_0027_schema(engine):
    def schema():
        queries = {
            "functions": "SELECT p.proname, pg_get_functiondef(p.oid) FROM pg_proc p "
            "WHERE p.pronamespace = 'public'::regnamespace ORDER BY 1, 2",
            "triggers": "SELECT tgrelid::regclass::text, tgname, pg_get_triggerdef(oid) "
            "FROM pg_trigger WHERE NOT tgisinternal ORDER BY 1, 2",
            "constraints": "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) "
            "FROM pg_constraint WHERE connamespace = 'public'::regnamespace ORDER BY 1, 2",
            "indexes": "SELECT tablename, indexname, indexdef FROM pg_indexes "
            "WHERE schemaname = 'public' ORDER BY 1, 2",
            "columns": "SELECT table_name, column_name, data_type, is_nullable, column_default "
            "FROM information_schema.columns WHERE table_schema = 'public' ORDER BY 1, 2",
        }
        with engine.connect() as connection:
            return {key: connection.execute(text(sql)).all() for key, sql in queries.items()}

    command.downgrade(CONFIG, "base")
    command.upgrade(CONFIG, "0027_p5_part3")
    pristine = schema()
    command.upgrade(CONFIG, "head")
    command.check(CONFIG)
    command.downgrade(CONFIG, "0027_p5_part3")
    restored = schema()
    for key in pristine:
        assert restored[key] == pristine[key], key
    command.upgrade(CONFIG, "head")
