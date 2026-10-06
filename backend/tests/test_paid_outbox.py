# ruff: noqa: F811
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session
from test_auto_renew_alerts import active, attempt, configure, enable, trigger  # noqa: F401
from test_gifts import delivered
from test_orders_wallet import credit, data  # noqa: F401

from flexvpn import auto_renew
from flexvpn.models import OutboxEvent
from flexvpn.outbox import claim_events


def test_ordinary_worker_excludes_accepted_automatic_renewal(engine, data, active, phase2_owner):
    with Session(engine) as s, s.begin():
        enable(s, data, active)
        configure(s, phase2_owner, time_enabled=True, remaining_time_threshold_seconds=31 * 86400)
        trigger(s, active)
        credit(s, data, cash=1_000_002)
        auto_renew.evaluate(s, active)
        oid = attempt(s, active).order_id
        event = s.scalar(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_id == oid,
                OutboxEvent.event_type == "order.fulfillment_requested",
            )
        )
        assert event is not None
        event_id = event.id
    claims = claim_events(
        engine,
        limit=100,
        lease=timedelta(minutes=1),
        event_types=("order.fulfillment_requested",),
        ordinary_paid_orders=True,
    )
    assert event_id not in {claim.event_id for claim in claims}
    with Session(engine) as s:
        assert s.get(OutboxEvent, event_id).attempt_count == 0


def test_ordinary_worker_excludes_paid_gift(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        oid, _ = delivered(s, phase2_owner, data)
        event = s.scalar(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_id == oid,
                OutboxEvent.event_type == "order.fulfillment_requested",
            )
        )
        assert event is not None
        event_id = event.id
    claims = claim_events(
        engine,
        limit=100,
        lease=timedelta(minutes=1),
        event_types=("order.fulfillment_requested",),
        ordinary_paid_orders=True,
    )
    assert event_id not in {claim.event_id for claim in claims}
    with Session(engine) as s:
        assert s.get(OutboxEvent, event_id).attempt_count == 0
