"""BUG-006: the server console counts Telegram notices apart from internal background jobs."""

import importlib.util
from pathlib import Path
from uuid import uuid4

from sqlalchemy import func, text
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401

from flexvpn.models import NotificationDelivery
from flexvpn.notifications import DELIVERABLE_EVENTS
from flexvpn.outbox import enqueue

MODULE = (
    Path(__file__).resolve().parents[2] / "scripts/installer/flexvpn_ops/notification_metrics.py"
)
spec = importlib.util.spec_from_file_location("notification_metrics", MODULE)
assert spec and spec.loader
metrics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(metrics)

WAITING, FAILED, QUEUED, RETRYING = metrics.NOTIFICATION_SQL


def test_console_event_list_matches_deliverable_events():
    assert set(metrics.NOTIFICATION_EVENTS) == set(DELIVERABLE_EVENTS)


def counts(engine):
    with engine.connect() as connection:
        return {
            label: connection.scalar(text(sql)) for label, sql in metrics.NOTIFICATION_SQL.items()
        }


def test_pending_sms_processing_is_background_work_not_a_notification(engine, data):  # noqa: F811
    before = counts(engine)
    with Session(engine) as session, session.begin():
        enqueue(
            session,
            event_type="sms.process",
            aggregate_type="sms_event",
            aggregate_id=uuid4(),
            payload={},
            deduplication_key=f"test.sms.{uuid4()}",
        )
    after = counts(engine)
    assert after[WAITING] == before[WAITING] and after[QUEUED] == before[QUEUED] + 1
    with Session(engine) as session, session.begin():
        notice = enqueue(
            session,
            event_type="payment.review_required",
            aggregate_type="payment_operations",
            aggregate_id=uuid4(),
            payload={},
            deduplication_key=f"test.review.{uuid4()}",
        ).id
    # An unplanned notice waits; once planned, its recipients are what wait or fail.
    assert counts(engine)[WAITING] == before[WAITING] + 1
    with Session(engine) as session, session.begin():
        session.add(NotificationDelivery(event_id=notice, recipient_user_id=data.actor.user_id))
        session.add(
            NotificationDelivery(
                event_id=notice,
                recipient_user_id=data.recipient.user_id,
                status="failed",
                completed_at=func.clock_timestamp(),
                error_code="telegram.forbidden",
            )
        )
    final = counts(engine)
    assert final[WAITING] == before[WAITING] + 1  # one planned recipient still pending
    assert final[FAILED] == before[FAILED] + 1 and final[QUEUED] == before[QUEUED] + 1
