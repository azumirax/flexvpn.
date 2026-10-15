"""P5-X03: urgent notices are not queued behind bulk broadcasts."""

# ruff: noqa: F811
import asyncio
import time
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_auto_renew_alerts import active  # noqa: F401
from test_orders_wallet import data  # noqa: F401
from test_phase4b_notifications import FakeSender, drain, warning

from flexvpn import subscription_alerts
from flexvpn import telegram_delivery as delivery
from flexvpn.customer_controls import create_broadcast
from flexvpn.models import NotificationDelivery, SubscriptionEvaluation
from flexvpn.notifications import DELIVERABLE_EVENTS
from flexvpn.outbox import enqueue

BACKLOG = 120


class SlowSender(FakeSender):
    async def send(self, chat_id, item):
        await asyncio.sleep(0.01)
        return await super().send(chat_id, item)


def backlog(engine, phase2_owner, user_id):
    with Session(engine) as s, s.begin():
        job = create_broadcast(
            s, phase2_owner.principal, key=str(uuid4()), audience="all", message="اطلاعیه"
        )
        for _ in range(BACKLOG):
            enqueue(
                s,
                event_type="broadcast.deliver",
                aggregate_type="user",
                aggregate_id=user_id,
                payload={"job_id": str(job)},
                deduplication_key=f"test.broadcast.{uuid4()}",
            )


def sent_count(engine, event_id):
    with Session(engine) as s:
        return s.scalar(
            select(func.count())
            .select_from(NotificationDelivery)
            .where(NotificationDelivery.event_id == event_id, NotificationDelivery.status == "sent")
        )


def test_lanes_partition_every_deliverable_event():
    assert set(delivery.URGENT_EVENTS) | {"broadcast.deliver"} == set(DELIVERABLE_EVENTS)
    assert not set(delivery.URGENT_EVENTS) & set(delivery.BULK_EVENTS)


def test_single_queue_baseline_keeps_urgent_notice_behind_broadcast(
    engine, data, active, phase2_owner
):
    drain(engine)
    backlog(engine, phase2_owner, data.actor.user_id)
    urgent = warning(engine, active)
    # The pre-P5 consumer claimed every type oldest-first, 50 at a time.
    asyncio.run(delivery.process_batch(engine, FakeSender(), limit=50))
    assert sent_count(engine, urgent) == 0


def test_urgent_lane_delivers_while_bulk_backlog_drains(engine, data, active, phase2_owner):
    drain(engine)
    backlog(engine, phase2_owner, data.actor.user_id)
    urgent = warning(engine, active)
    sender, gate = SlowSender(), delivery.FloodGate()

    async def main():
        wake_urgent, wake_bulk = asyncio.Event(), asyncio.Event()
        lanes = [
            asyncio.create_task(
                delivery._lane(
                    engine,
                    sender,
                    gate,
                    wake_bulk,
                    event_types=delivery.BULK_EVENTS,
                    idle_seconds=0.2,
                    limit=20,
                    pace=1 / delivery.BULK_PER_SECOND,
                )
            ),
            asyncio.create_task(
                delivery._lane(
                    engine,
                    sender,
                    gate,
                    wake_urgent,
                    event_types=delivery.URGENT_EVENTS,
                    idle_seconds=0.2,
                    limit=50,
                )
            ),
        ]
        started = time.perf_counter()
        while sent_count(engine, urgent) == 0:
            assert time.perf_counter() - started < 3
            await asyncio.sleep(0.02)
        elapsed = time.perf_counter() - started
        broadcasts_sent = sum(1 for _, item in sender.sent if item.text == "اطلاعیه")
        for lane in lanes:
            lane.cancel()
        await asyncio.gather(*lanes, return_exceptions=True)
        return elapsed, broadcasts_sent

    elapsed, broadcasts_sent = asyncio.run(main())
    assert elapsed < 1.5
    assert broadcasts_sent < BACKLOG  # the urgent notice did not wait for the backlog


def test_flood_wait_in_one_lane_pauses_both():
    gate = delivery.FloodGate()
    assert gate.remaining() == 0
    from datetime import UTC, datetime, timedelta

    gate.until = datetime.now(UTC) + timedelta(seconds=30)
    assert 29 < gate.remaining() <= 30


def test_fresh_observation_is_evaluated_for_alerts_immediately(engine, data, active):
    """Alerts accept only 120-second-fresh usage; the ops poll evaluates right after reading."""
    asyncio.run(subscription_alerts.evaluate_fresh(engine, active, factory=None))
    with Session(engine) as s:
        assert s.get(SubscriptionEvaluation, active) is not None
