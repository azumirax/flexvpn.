"""Issue #102: bounded provider history keeps each service's latest state and its evidence."""
# ruff: noqa: F811

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_payments import setup  # noqa: F401
from test_subscriptions import GB, activate, seed

from flexvpn import data_retention
from flexvpn.admin_sessions import IssuedAdminSession
from flexvpn.models import (
    BackupRun,
    ProviderBinding,
    ProviderObservation,
    ProviderOperation,
    ServiceRevocation,
    Subscription,
    SubscriptionEvent,
    UsageSnapshot,
)

pytestmark = pytest.mark.integration
NOW = datetime.now(UTC)


def _installed(engine: Engine, at: datetime) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO data_retention_state (id, installed_at) VALUES (1, :at) "
                "ON CONFLICT (id) DO UPDATE SET installed_at = :at, backlog_backup_id = NULL, "
                "backlog_started_at = NULL, backlog_cleared_at = NULL, last_result = NULL"
            ),
            {"at": at},
        )


def _history(session: Session, sub: Subscription, hours: list[float]) -> list[ProviderObservation]:
    """One poll per entry: an observation and the usage row that names it, `hours` ago."""
    observations = []
    for age in hours:
        at = NOW - timedelta(hours=age)
        observation = ProviderObservation(
            subscription_id=sub.id,
            external_id=sub.provider_account_id,
            state="active",
            used_bytes=GB,
            lifetime_bytes=GB,
            limit_bytes=50 * GB,
            observed_traffic_at=at,
            expires_at=NOW + timedelta(days=20),
            observed_at=at,
        )
        session.add(observation)
        session.flush()
        session.add(
            UsageSnapshot(
                subscription_id=sub.id,
                remaining_bytes=49 * GB,
                used_bytes=GB,
                observed_at=at,
                recorded_at=at,
                fresh_until=at + timedelta(minutes=2),
                observation_ref=str(observation.id),
            )
        )
        session.flush()
        observations.append(observation)
    return observations


def _never_used(session: Session, sub: Subscription, age: float) -> ProviderObservation:
    at = NOW - timedelta(hours=age)
    observation = ProviderObservation(
        subscription_id=sub.id,
        external_id=sub.provider_account_id,
        state="on_hold",
        used_bytes=0,
        lifetime_bytes=0,
        limit_bytes=50 * GB,
        observed_traffic_at=None,
        expires_at=None,
        observed_at=at,
    )
    session.add(observation)
    session.flush()
    return observation


def _left(engine: Engine, sub_id) -> tuple[set, set]:  # type: ignore[no-untyped-def]
    with Session(engine) as session:
        observations = set(
            session.scalars(
                select(ProviderObservation.id).where(ProviderObservation.subscription_id == sub_id)
            )
        )
        usage = set(
            session.scalars(
                select(UsageSnapshot.observation_ref).where(UsageSnapshot.subscription_id == sub_id)
            )
        )
    return observations, usage


def _service(engine: Engine, owner: IssuedAdminSession):  # type: ignore[no-untyped-def]
    with Session(engine) as session, session.begin():
        data = seed(session, owner)
        sub = activate(session, data)
        operation = session.scalar(
            select(ProviderOperation).where(ProviderOperation.subscription_id == sub.id)
        )
        # live provider history belongs to a frozen binding (provider_observations FK)
        session.add(
            ProviderBinding(
                subscription_id=sub.id,
                operation_id=operation.id,
                provider_connection_id=data.connection,
                endpoint="https://panel.example.test",
                group_external_id="fixture-group",
                username=f"r{sub.id.hex[:7]}",
                ownership_marker=f"flexvpn:{operation.id}",
            )
        )
        session.flush()
        session.expunge(sub)
    return sub


def test_without_the_retention_flag_history_still_cannot_be_deleted(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    sub = _service(engine, phase2_owner)
    with Session(engine) as session, session.begin():
        _history(session, sub, [5, 4])
    for table in ("usage_snapshots", "provider_observations"):
        with engine.begin() as connection, pytest.raises(DBAPIError, match="retained"):
            connection.execute(text(f"DELETE FROM {table}"))


def test_old_polls_go_and_the_latest_state_and_every_evidence_stay(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    _installed(engine, NOW - timedelta(days=30))  # no backlog: everything is newer
    sub = _service(engine, phase2_owner)
    with Session(engine, expire_on_commit=False) as session, session.begin():
        baseline = _never_used(session, sub, 9)
        second_never_used = _never_used(session, sub, 8.5)
        polls = _history(session, sub, [8, 7, 6, 5, 0.5])
        # first-connection style evidence: an event names an old observation
        session.add(
            SubscriptionEvent(
                subscription_id=sub.id,
                state="active",
                effective_at=NOW - timedelta(hours=7),
                evidence_ref=str(polls[1].id),
            )
        )
    dry = data_retention.run(engine, dry_run=True)
    assert dry.usage_deleted == 4 and dry.dry_run  # every usage row but the newest
    assert _left(engine, sub.id)[0] >= {p.id for p in polls}  # a dry run changes nothing
    result = data_retention.run(engine)
    observations, usage = _left(engine, sub.id)
    assert usage == {str(polls[4].id)}  # the latest state
    assert {baseline.id, polls[1].id, polls[4].id} <= observations
    # baseline: the oldest never-used observation (affected_later_reenable);
    # polls[1]: named by an event; polls[4]: the latest state (and its usage row)
    assert observations.isdisjoint({second_never_used.id, polls[0].id, polls[2].id, polls[3].id})
    assert result.usage_deleted == 4 and result.observations_deleted == 4


def test_even_with_the_flag_the_trigger_refuses_evidence(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    sub = _service(engine, phase2_owner)
    with Session(engine, expire_on_commit=False) as session, session.begin():
        polls = _history(session, sub, [6, 5])
        latest_usage = session.scalar(
            select(UsageSnapshot.id).where(UsageSnapshot.observation_ref == str(polls[1].id))
        )
    for statement, params in (
        ("DELETE FROM usage_snapshots WHERE id = :id", {"id": latest_usage}),
        ("DELETE FROM provider_observations WHERE id = :id", {"id": polls[1].id}),
        # still named by its usage row
        ("DELETE FROM provider_observations WHERE id = :id", {"id": polls[0].id}),
    ):
        with engine.begin() as connection, pytest.raises(DBAPIError, match="Retained"):
            connection.execute(text("SET LOCAL flexvpn.retention = 'on'"))
            connection.execute(text(statement), params)


def test_the_backlog_waits_for_a_verified_backup_which_is_then_held(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    sub = _service(engine, phase2_owner)
    with Session(engine, expire_on_commit=False) as session, session.begin():
        polls = _history(session, sub, [9, 8, 7])
    _installed(engine, NOW - timedelta(hours=2))  # the polls predate retention
    assert data_retention.run(engine).usage_deleted == 0
    assert not data_retention.run(engine).backlog_allowed
    with Session(engine) as session, session.begin():
        session.add(
            BackupRun(
                trigger="scheduled",
                state="succeeded",
                archive_name="flexvpn-backup-20261129T120000Z-0000abcd.zip",
                byte_size=1,
                checksum_sha256="0" * 64,
                finished_at=NOW - timedelta(hours=1),
            )
        )
    result = data_retention.run(engine)
    assert result.backlog_allowed and result.usage_deleted == 2 and result.backlog_cleared
    observations, _ = _left(engine, sub.id)
    assert polls[2].id in observations and observations.isdisjoint({polls[0].id, polls[1].id})
    with Session(engine) as session:
        assert session.scalar(select(BackupRun.retention_hold)) is True  # held for 30 days


def test_a_service_in_a_provider_operation_is_skipped(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    _installed(engine, NOW - timedelta(days=30))
    sub = _service(engine, phase2_owner)
    with Session(engine) as session, session.begin():
        _history(session, sub, [6, 5, 4])
    key = int.from_bytes(sub.id.bytes[:8], "big", signed=True)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as mutex:
        assert mutex.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key})
        try:
            result = data_retention.run(engine)
        finally:
            mutex.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
    assert result.services_busy == 1 and result.usage_deleted == 0
    assert data_retention.run(engine).usage_deleted == 2


def test_a_removed_service_keeps_only_its_evidence(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    _installed(engine, NOW - timedelta(days=30))
    sub = _service(engine, phase2_owner)
    with Session(engine, expire_on_commit=False) as session, session.begin():
        polls = _history(session, sub, [6, 5])
        session.add(
            ServiceRevocation(
                subscription_id=sub.id,
                user_id=sub.user_id,
                term_id=sub.confirmed_term_id,
                state_at_request="active",
                status="succeeded",
                provider_removed_at=NOW,
            )
        )
    data_retention.run(engine)
    observations, usage = _left(engine, sub.id)
    assert usage == set() and observations.isdisjoint({p.id for p in polls})
    with Session(engine) as session:
        # the subscription, its terms and events stay
        assert session.get(Subscription, sub.id) is not None
        assert session.scalar(
            select(func.count())
            .select_from(SubscriptionEvent)
            .where(SubscriptionEvent.subscription_id == sub.id)
        )


def test_expired_payment_sessions_go_but_each_attempt_keeps_its_first(
    engine, setup, data, bootstrap_config
) -> None:
    from test_customer_payment_sessions import verified
    from test_payments import attempt

    from flexvpn.customer_payment_sessions import issue_payment_session
    from flexvpn.models import CustomerPaymentSession

    _installed(engine, NOW - timedelta(days=30))
    ages = {"first": 180, "second": 120, "recent": 10}  # minutes since expiry
    ids = {}
    with Session(engine) as session, session.begin():
        _, payment = attempt(session, data)
        for name, minutes in ages.items():
            issued = issue_payment_session(
                session, verified(bootstrap_config, 111, query_id=f"q-{name}"), payment.public_token
            )
            stored = session.get(CustomerPaymentSession, issued.principal.session_id)
            stored.expires_at = NOW - timedelta(minutes=minutes)
            stored.created_at = stored.expires_at - timedelta(minutes=10)
            ids[name] = stored.id
    assert data_retention.run(engine, dry_run=True).sessions_deleted == 1
    assert data_retention.run(engine, init_data_max_age=300).sessions_deleted == 1
    with Session(engine) as session:
        left = set(session.scalars(select(CustomerPaymentSession.id)))
    # the first session is the attempt's proof that the card and amount were shown
    # (payments.unpaid_engaged); the recent one is still inside initData's age + 30 minutes
    assert left == {ids["first"], ids["recent"]}


def test_old_unreferenced_files_are_removed_and_receipts_and_card_details_stay(
    engine, setup, data, db_clock
):
    """Owner decision 2026-12-02: a private file nothing refers to (an upload whose transaction
    failed) goes after a week; a receipt, a card's details or anything referenced stays, and a
    recent unreferenced file may still be in process."""
    import io

    from test_payments import attempt, submit

    from flexvpn.models import BankDestination, PaymentReceipt, StoredFile

    db_clock.freeze()
    old_orphan = setup.files.store(io.BytesIO(b"left behind"), content_type="text/plain")
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
    submit(engine, setup, data, view)
    with Session(engine) as session:
        receipt = session.scalar(select(PaymentReceipt.file_id))
        details = session.scalar(select(BankDestination.details_file_id))
    # A week has not passed: the unreferenced file may still be in process.
    assert data_retention.run(engine, files=setup.files).files_deleted == 0
    db_clock.advance(8 * 24 * 3600)
    assert data_retention.run(engine, dry_run=True, files=setup.files).files_deleted == 1
    assert data_retention.run(engine, files=setup.files).files_deleted == 1
    with Session(engine) as session:
        status = dict(session.execute(select(StoredFile.id, StoredFile.status)).tuples().all())
    assert status[old_orphan] == "deleted"
    assert status[receipt] == status[details] == "stored"
    assert setup.files.exists(receipt)
    assert data_retention.run(engine, files=setup.files).files_deleted == 0
