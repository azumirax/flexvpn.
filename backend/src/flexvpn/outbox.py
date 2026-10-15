"""At-least-once intent and short claim/ack transactions; no publisher/network calls."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select, true
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.idempotency import error_code
from flexvpn.ledger import require_transaction
from flexvpn.models import OutboxEvent


@dataclass(frozen=True)
class Claim:
    event_id: UUID
    token: UUID
    event_type: str
    aggregate_type: str
    aggregate_id: UUID
    payload: dict[str, str | int | bool | None]
    attempt_count: int


def enqueue(
    session: Session,
    *,
    event_type: str,
    aggregate_type: str,
    aggregate_id: UUID,
    payload: dict[str, str | int | bool | None],
    deduplication_key: str | None = None,
    available_at: datetime | None = None,
) -> OutboxEvent:
    """Caller supplies a minimal safe snapshot and commits it with the business effect."""
    require_transaction(session)
    if any(type(value) not in (str, int, bool, type(None)) for value in payload.values()):
        raise ValueError("Use a flat safe event snapshot")
    event = OutboxEvent(
        event_type=event_type,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        payload=dict(payload),
        deduplication_key=deduplication_key,
    )
    if available_at is not None:
        if available_at.tzinfo is None or available_at.utcoffset() is None:
            raise ValueError("Timezone-aware availability required")
        event.available_at = available_at
    session.add(event)
    session.flush()
    return event


def claim_events(
    engine: Engine,
    *,
    limit: int,
    lease: timedelta,
    event_types: tuple[str, ...] | None = None,
    ordinary_paid_orders: bool = False,
) -> list[Claim]:
    """Returns detached claims only AFTER commit, releasing all database locks.

    Lease expiry allows recovery, so delivery may overlap/repeat after abandonment.
    Consumers must deduplicate by event/business identity; tokens fence stale acks.
    Callers choose lease/retry timing; no production backoff policy is assumed.
    """
    if type(limit) is not int or not 1 <= limit <= 1000 or lease <= timedelta(0):
        raise ValueError("Positive bounded batch size and lease required")
    with Session(engine) as session, session.begin():
        from flexvpn.models import ServiceOrder

        eligible = select(ServiceOrder.id).where(
            ServiceOrder.status == "paid",
        )
        now = session.scalar(select(func.clock_timestamp()))
        assert now is not None
        events = session.scalars(
            select(OutboxEvent)
            .where(
                OutboxEvent.event_type.in_(event_types) if event_types is not None else true(),
                OutboxEvent.aggregate_id.in_(eligible) if ordinary_paid_orders else true(),
                or_(
                    and_(
                        OutboxEvent.status.in_(["pending", "failed"]),
                        OutboxEvent.available_at <= now,
                    ),
                    and_(OutboxEvent.status == "processing", OutboxEvent.claim_until <= now),
                ),
            )
            .order_by(OutboxEvent.created_at, OutboxEvent.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()
        claims = []
        for event in events:
            event.status, event.claim_token, event.claim_until = "processing", uuid4(), now + lease
            event.attempt_count += 1
            claims.append(
                Claim(
                    event.id,
                    event.claim_token,
                    event.event_type,
                    event.aggregate_type,
                    event.aggregate_id,
                    dict(event.payload),
                    event.attempt_count,
                )
            )
        return claims


def acknowledge(
    engine: Engine, claim: Claim, *, failure: str | None = None, retry_at: datetime | None = None
) -> None:
    if failure is not None:
        error_code(failure)
        if retry_at is None or retry_at.tzinfo is None or retry_at.utcoffset() is None:
            raise ValueError("Failure requires an explicit aware retry time")
    elif retry_at is not None:
        raise ValueError("Retry time requires failure")
    with Session(engine) as session, session.begin():
        event = session.scalar(
            select(OutboxEvent).where(OutboxEvent.id == claim.event_id).with_for_update()
        )
        now = session.scalar(select(func.clock_timestamp()))
        assert now is not None
        if (
            event is None
            or event.status != "processing"
            or event.claim_token != claim.token
            or event.claim_until is None
            or event.claim_until <= now
        ):
            raise ValueError("Claim is stale or expired")
        event.claim_token, event.claim_until = None, None
        event.error_code = failure
        if failure is None:
            event.status, event.completed_at = "completed", now
        else:
            assert retry_at is not None
            event.status, event.available_at = "failed", retry_at


def settle(
    engine: Engine, claim: Claim, *, failure: str | None = None, retry_at: datetime | None = None
) -> bool:
    """`acknowledge` for long-running consumers: a lease that expired meanwhile is not an
    error (the event is simply claimed again and the consumer deduplicates); returns False."""
    try:
        acknowledge(engine, claim, failure=failure, retry_at=retry_at)
    except ValueError as error:
        if str(error) != "Claim is stale or expired":
            raise
        return False
    return True
