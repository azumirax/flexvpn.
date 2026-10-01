from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from flexvpn.models import OutboxEvent, User
from flexvpn.outbox import acknowledge, claim_events, enqueue

LEASE = timedelta(minutes=5)


def event(session):
    user = User()
    session.add(user)
    session.flush()
    return enqueue(
        session,
        event_type="test.created",
        aggregate_type="user",
        aggregate_id=user.id,
        payload={"version": 1},
        deduplication_key=f"test:{user.id}",
    )


def test_business_and_intent_commit_together(engine):
    with Session(engine) as session, session.begin():
        event_id = event(session).id
    with Session(engine) as session:
        saved = session.get(OutboxEvent, event_id)
        assert saved.status == "pending" and saved.attempt_count == 0
        assert saved.payload == {"version": 1}
        assert session.get(User, saved.aggregate_id) is not None


def test_business_and_intent_rollback_together(engine):
    with pytest.raises(RuntimeError), Session(engine) as session, session.begin():
        event(session)
        raise RuntimeError("injected")
    with Session(engine) as session:
        for model in (OutboxEvent, User):
            assert session.scalar(select(func.count()).select_from(model)) == 0


def test_failed_enqueue_cannot_commit_business_mutation(engine):
    with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
        user = User()
        session.add(user)
        session.flush()
        enqueue(
            session,
            event_type="invalid type",
            aggregate_type="user",
            aggregate_id=user.id,
            payload={},
        )
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 0


def test_claim_acknowledge_and_completed_exclusion(engine):
    with Session(engine) as session, session.begin():
        event_id = event(session).id
    claims = claim_events(engine, limit=10, lease=LEASE)
    assert len(claims) == 1 and claims[0].event_id == event_id and claims[0].attempt_count == 1
    # A second connection can acquire this row immediately: claim committed before dispatch.
    with engine.begin() as c:
        c.execute(
            select(OutboxEvent.id).where(OutboxEvent.id == event_id).with_for_update(nowait=True)
        )
    assert claim_events(engine, limit=1, lease=LEASE) == []
    acknowledge(engine, claims[0])
    assert claim_events(engine, limit=1, lease=LEASE) == []
    with Session(engine) as session:
        saved = session.get(OutboxEvent, event_id)
        assert saved.status == "completed" and saved.completed_at is not None
        assert saved.claim_token is None


def test_concurrent_claims_are_disjoint(engine):
    with Session(engine) as session, session.begin():
        for _ in range(20):
            event(session)
    with ThreadPoolExecutor(8) as pool:
        batches = list(pool.map(lambda _: claim_events(engine, limit=3, lease=LEASE), range(8)))
    ids = [claim.event_id for batch in batches for claim in batch]
    assert len(ids) == len(set(ids)) == 20


def test_retry_records_error_attempt_and_availability(engine):
    with Session(engine) as session, session.begin():
        event_id = event(session).id
    first = claim_events(engine, limit=1, lease=LEASE)[0]
    retry = datetime.now(UTC) + timedelta(hours=1)
    acknowledge(engine, first, failure="transport.unavailable", retry_at=retry)
    assert claim_events(engine, limit=1, lease=LEASE) == []
    with Session(engine) as session, session.begin():
        saved = session.get(OutboxEvent, event_id)
        assert saved.status == "failed" and saved.error_code == "transport.unavailable"
        assert saved.attempt_count == 1 and saved.available_at == retry
        saved.available_at = datetime.now(UTC) - timedelta(seconds=1)
    second = claim_events(engine, limit=1, lease=LEASE)[0]
    assert second.event_id == first.event_id and second.token != first.token
    assert second.payload == first.payload and second.attempt_count == 2
    acknowledge(engine, second)


def test_abandoned_claim_recovers_at_least_once_and_fences_stale_ack(engine):
    with Session(engine) as session, session.begin():
        event_id = event(session).id
    first = claim_events(engine, limit=1, lease=LEASE)[0]
    with Session(engine) as session, session.begin():
        session.get(OutboxEvent, event_id).claim_until = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(ValueError, match="stale"):
        acknowledge(engine, first)
    second = claim_events(engine, limit=1, lease=LEASE)[0]
    assert first.event_id == second.event_id and second.attempt_count == 2
    with pytest.raises(ValueError, match="stale"):
        acknowledge(engine, first)
    acknowledge(engine, second)


@pytest.mark.parametrize(
    "field,value",
    [
        ("payload", {"version": 2}),
        ("event_type", "other.event"),
        ("aggregate_id", uuid4()),
        ("deduplication_key", "changed"),
    ],
)
def test_intent_identity_and_snapshot_immutable(engine, field, value):
    with Session(engine) as session, session.begin():
        event_id = event(session).id
    with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
        session.execute(
            update(OutboxEvent).where(OutboxEvent.id == event_id).values(**{field: value})
        )


def test_completed_cannot_reset_to_pending(engine):
    with Session(engine) as session, session.begin():
        event_id = event(session).id
    acknowledge(engine, claim_events(engine, limit=1, lease=LEASE)[0])
    with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
        session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id == event_id)
            .values(status="pending", completed_at=None)
        )


def test_requires_explicit_transaction_and_safe_retry_metadata(engine):
    with Session(engine) as session, pytest.raises(ValueError, match="transaction"):
        enqueue(
            session,
            event_type="test.event",
            aggregate_type="user",
            aggregate_id=uuid4(),
            payload={},
        )
    with Session(engine) as session, session.begin():
        event(session)
    claim = claim_events(engine, limit=1, lease=LEASE)[0]
    with pytest.raises(ValueError, match="sanitized"):
        acknowledge(engine, claim, failure="raw private response body")
    with pytest.raises(ValueError, match="retry time"):
        acknowledge(engine, claim, failure="safe.code")
