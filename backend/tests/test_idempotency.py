from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_ledger import accounts, draft

from flexvpn.idempotency import (
    IdempotencyConflict,
    OperationInProgress,
    Outcome,
    RetryNotSafe,
    execute_once,
    fingerprint,
    provider_operation,
)
from flexvpn.ledger import post_entry
from flexvpn.models import IdempotencyRecord, JournalEntry, OutboxEvent, User
from flexvpn.outbox import enqueue


def effect(session):
    user = User()
    session.add(user)
    session.flush()
    return Outcome("user", user.id)


def execute(session, key="key", request=None):
    return execute_once(
        session,
        scope="test.local",
        key=key,
        request=request or {"a": 1},
        effect=lambda: effect(session),
    )


def test_same_key_same_request_reuses_durable_result(engine):
    with Session(engine) as session, session.begin():
        result = execute(session)
    with Session(engine) as session, session.begin():
        assert execute(session) == result
        assert session.scalar(select(func.count()).select_from(User)) == 1
        record = session.scalar(select(IdempotencyRecord))
        assert record.status == "completed" and record.completed_at is not None
        assert record.result_id == result.result_id


def test_different_request_conflicts(engine):
    with Session(engine) as session, session.begin():
        execute(session)
    with Session(engine) as session, session.begin(), pytest.raises(IdempotencyConflict):
        execute(session, request={"a": 2})


def test_scopes_do_not_collide(engine):
    with Session(engine) as session, session.begin():
        first = execute(session)
        second = execute_once(
            session, scope="test.other", key="key", request={"a": 1}, effect=lambda: effect(session)
        )
        assert first != second


def test_concurrent_same_key_creates_one_effect(engine):
    def run(_):
        with Session(engine) as session, session.begin():
            return execute(session)

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(run, range(16)))
    assert len(set(results)) == 1
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 1
        assert session.scalar(select(func.count()).select_from(IdempotencyRecord)) == 1


@pytest.mark.parametrize(
    "status,error",
    [("in_progress", OperationInProgress), ("failed", RetryNotSafe), ("uncertain", RetryNotSafe)],
)
def test_persisted_unresolved_claim_never_runs_twice(engine, status, error):
    with Session(engine) as session, session.begin():
        session.add(
            IdempotencyRecord(
                scope="test.local",
                key="key",
                fingerprint=fingerprint({"a": 1}),
                status=status,
                error_code="fixture.failure" if status != "in_progress" else None,
            )
        )
    with Session(engine) as session, session.begin(), pytest.raises(error):
        execute(session)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 0


def test_effect_exception_rolls_back_savepoint_and_allows_safe_retry(engine):
    with Session(engine) as session, session.begin():

        def fail():
            effect(session)
            raise RuntimeError("injected")

        with pytest.raises(RuntimeError):
            execute_once(session, scope="test.local", key="key", request={"a": 1}, effect=fail)
        assert session.scalar(select(func.count()).select_from(User)) == 0
        assert session.scalar(select(func.count()).select_from(IdempotencyRecord)) == 0
        execute(session)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 1


def test_outer_rollback_removes_ledger_idempotency_and_outbox(engine):
    with pytest.raises(RuntimeError), Session(engine) as session, session.begin():
        ids = accounts(session)

        def financial_effect():
            entry = post_entry(session, draft(session, ids).id)
            enqueue(
                session,
                event_type="test.posted",
                aggregate_type="journal",
                aggregate_id=entry.id,
                payload={"version": 1},
            )
            return Outcome("journal", entry.id)

        execute_once(
            session, scope="test.ledger", key="key", request={"rials": 100}, effect=financial_effect
        )
        raise RuntimeError("abort outer transaction")
    with Session(engine) as session:
        for model in (IdempotencyRecord, JournalEntry, OutboxEvent):
            assert session.scalar(select(func.count()).select_from(model)) == 0


def test_database_unique_key_and_immutable_completion(engine):
    with Session(engine) as session, session.begin():
        execute(session)
    statements = [
        IdempotencyRecord.__table__.insert().values(
            id=uuid4(), scope="test.local", key="key", fingerprint=fingerprint({"a": 1})
        ),
        update(IdempotencyRecord).values(result_id=uuid4()),
        update(IdempotencyRecord).values(
            status="in_progress", result_id=None, result_type=None, completed_at=None
        ),
        delete(IdempotencyRecord),
    ]
    for statement in statements:
        with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
            session.execute(statement)


def test_provider_scope_cannot_bypass_operation_identity(engine):
    with Session(engine) as session, session.begin():
        with pytest.raises(ValueError, match="ProviderOperation"):
            execute_once(
                session,
                scope="provider.renew",
                key="key",
                request={},
                effect=lambda: effect(session),
            )
        with pytest.raises(LookupError):
            provider_operation(session, uuid4())


def test_existing_uncertain_provider_identity_retained(engine, phase2_owner):
    from test_subscriptions import seed

    from flexvpn import subscriptions as domain
    from flexvpn.models import ProviderOperation

    key = uuid4()
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        domain.prepare_paid_subscription(
            session, user_id=data.user, product_id=data.product, source_ref=key
        )
        operation = provider_operation(session, key)
        operation_id = operation.id
        domain.start_operation(session, operation.id)
        domain.record_operation_problem(
            session,
            operation.id,
            status=domain.OperationStatus.UNCERTAIN,
            evidence_ref="fixture:uncertain",
            error_code="provider.timeout",
        )
    with Session(engine) as session, session.begin():
        operation = provider_operation(session, key)
        assert operation.id == operation_id and operation.status == "uncertain"
        with pytest.raises(ValueError, match="reconcile"):
            domain.start_operation(session, operation.id)
        assert session.scalar(select(func.count()).select_from(ProviderOperation)) == 1
        assert session.scalar(select(func.count()).select_from(IdempotencyRecord)) == 0


def test_idempotent_ledger_and_outbox_commit_one_outcome(engine):
    with Session(engine) as session, session.begin():
        ids = accounts(session)

    def run():
        with Session(engine) as session, session.begin():

            def financial_effect():
                entry = post_entry(session, draft(session, ids).id)
                enqueue(
                    session,
                    event_type="test.posted",
                    aggregate_type="journal",
                    aggregate_id=entry.id,
                    payload={"version": 1},
                )
                return Outcome("journal", entry.id)

            return execute_once(
                session,
                scope="test.ledger",
                key="journal",
                request={"rials": 100},
                effect=financial_effect,
            )

    assert run() == run()
    with Session(engine) as session:
        for model in (IdempotencyRecord, JournalEntry, OutboxEvent):
            assert session.scalar(select(func.count()).select_from(model)) == 1


def test_concurrent_retry_after_winner_transaction_rolls_back(engine):
    from threading import Event

    claimed, attempted = Event(), Event()

    def abort():
        with pytest.raises(RuntimeError), Session(engine) as session, session.begin():
            execute(session)
            claimed.set()
            assert attempted.wait(10)
            raise RuntimeError("rollback winner")

    def retry():
        assert claimed.wait(10)
        with Session(engine) as session, session.begin():
            attempted.set()
            return execute(session)

    with ThreadPoolExecutor(2) as pool:
        aborted, retried = pool.submit(abort), pool.submit(retry)
        aborted.result(timeout=15)
        result = retried.result(timeout=15)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 1
        assert session.scalar(select(IdempotencyRecord.result_id)) == result.result_id
