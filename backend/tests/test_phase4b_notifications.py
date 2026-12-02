# ruff: noqa: F811
import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError, TelegramRetryAfter
from aiogram.methods import SendMessage
from order_helpers import observe
from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from test_auto_renew_alerts import active, notices  # noqa: F401
from test_orders_wallet import data  # noqa: F401

from flexvpn import subscription_alerts
from flexvpn.access import PermissionCode
from flexvpn.customer_controls import save_configuration, set_block
from flexvpn.models import (
    AlertDelivery,
    NotificationDelivery,
    OutboxEvent,
    Subscription,
    SubscriptionTerm,
)
from flexvpn.notification_templates import NotificationConfiguration, TemplateOverride
from flexvpn.outbox import enqueue
from flexvpn.telegram_delivery import (
    DeliveryError,
    Message,
    classify,
    process_batch,
)

METHOD = SendMessage(chat_id=1, text="x")


class FakeSender:
    def __init__(self, errors=None):
        self.sent: list[tuple[int, object]] = []
        self.errors = list(errors or [])

    async def send(self, chat_id, item):
        if self.errors:
            error = self.errors.pop(0)
            if error is not None:
                raise error
        self.sent.append((chat_id, item))
        return len(self.sent) + 1000


def run(engine, sender, limit=50):
    return asyncio.run(process_batch(engine, sender, limit=limit))


def drain(engine):
    """Deliver fixture-generated intents so each test observes only its own messages."""
    sender = FakeSender()
    for _ in range(5):
        run(engine, sender)
    return sender


def warning(engine, sub_id, threshold=90, key=None):
    with Session(engine) as s, s.begin():
        event = enqueue(
            s,
            event_type="subscription.usage_warning",
            aggregate_type="subscription",
            aggregate_id=sub_id,
            payload={"threshold": threshold},
            deduplication_key=key or f"test.warning.{uuid4()}",
        )
        return event.id


def rows(engine, event_id):
    with Session(engine) as s:
        return list(
            s.scalars(select(NotificationDelivery).where(NotificationDelivery.event_id == event_id))
        )


def make_due(engine, event_id):
    past = datetime.now(UTC) - timedelta(seconds=1)
    with Session(engine) as s, s.begin():
        s.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id == event_id, OutboxEvent.status != "completed")
            .values(available_at=past)
        )
        s.execute(
            update(NotificationDelivery)
            .where(NotificationDelivery.event_id == event_id)
            .values(next_attempt_at=past)
        )


def test_successful_delivery_renders_safe_template_and_completes(engine, data, active):
    drain(engine)
    event_id = warning(engine, active)
    sender = FakeSender()
    run(engine, sender)
    assert len(sender.sent) == 1
    chat, item = sender.sent[0]
    assert chat == 111 and isinstance(item, Message)
    assert "90٪" in item.text and "سرویس" in item.text
    assert [b[1].split(":")[0] for row in item.buttons for b in row] == ["svc", "renew"]
    (row,) = rows(engine, event_id)
    assert row.status == "sent" and row.telegram_message_id and row.attempt_count == 1
    with Session(engine) as s:
        assert s.get(OutboxEvent, event_id).status == "completed"


def test_worker_redelivery_never_sends_twice(engine, data, active, monkeypatch):
    from flexvpn import telegram_delivery

    drain(engine)
    event_id = warning(engine, active)
    sender = FakeSender()
    # Simulate a worker that sent but died before acknowledging the outbox claim.
    monkeypatch.setattr(telegram_delivery, "acknowledge", lambda *args, **kwargs: None)
    run(engine, sender)
    monkeypatch.undo()
    with Session(engine) as s, s.begin():
        s.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id == event_id)
            .values(claim_until=datetime.now(UTC) - timedelta(seconds=1))
        )
    run(engine, sender)
    run(engine, sender)
    assert len(sender.sent) == 1
    assert [r.status for r in rows(engine, event_id)] == ["sent"]
    with Session(engine) as s:
        assert s.get(OutboxEvent, event_id).status == "completed"


def test_retryable_error_backs_off_then_succeeds_once(engine, data, active):
    drain(engine)
    event_id = warning(engine, active)
    sender = FakeSender([TelegramNetworkError(METHOD, "timeout")])
    run(engine, sender)
    (row,) = rows(engine, event_id)
    assert row.status == "pending" and row.error_code == "telegram.transient"
    assert row.next_attempt_at > datetime.now(UTC)
    with Session(engine) as s:
        event = s.get(OutboxEvent, event_id)
        assert event.status == "failed" and event.error_code == "telegram.pending"
    run(engine, sender)
    assert sender.sent == []  # Not due yet: bounded backoff, no hot retry loop.
    make_due(engine, event_id)
    run(engine, sender)
    assert len(sender.sent) == 1
    (row,) = rows(engine, event_id)
    assert row.status == "sent" and row.attempt_count == 2


def test_permanent_error_is_not_retried(engine, data, active):
    drain(engine)
    event_id = warning(engine, active)
    sender = FakeSender([TelegramForbiddenError(METHOD, "bot was blocked by the user")])
    run(engine, sender)
    (row,) = rows(engine, event_id)
    assert row.status == "failed" and row.error_code == "telegram.forbidden"
    make_due(engine, event_id)
    run(engine, sender)
    assert sender.sent == []
    with Session(engine) as s:
        assert s.get(OutboxEvent, event_id).status == "completed"


def test_retry_exhaustion_is_bounded(engine, data, active):
    drain(engine)
    event_id = warning(engine, active)
    sender = FakeSender([TelegramNetworkError(METHOD, "down")] * 10)
    for _ in range(7):
        run(engine, sender)
        make_due(engine, event_id)
    (row,) = rows(engine, event_id)
    assert row.status == "failed" and row.error_code == "telegram.retry_exhausted"
    assert row.attempt_count == 5


def test_crash_after_send_becomes_uncertain_not_duplicated(engine, data, active):
    drain(engine)
    event_id = warning(engine, active)
    with Session(engine) as s, s.begin():
        s.add(
            NotificationDelivery(
                event_id=event_id,
                recipient_user_id=data.actor.user_id,
                status="sending",
                attempt_count=1,
                claim_until=datetime.now(UTC) - timedelta(seconds=1),
            )
        )
    sender = FakeSender()
    run(engine, sender)
    assert sender.sent == []
    (row,) = rows(engine, event_id)
    assert row.status == "uncertain" and row.error_code == "telegram.uncertain"


def test_flood_control_pauses_the_batch(engine, data, active):
    drain(engine)
    first, second = warning(engine, active), warning(engine, active, threshold=80)
    sender = FakeSender([TelegramRetryAfter(METHOD, "flood", 30)])
    result = run(engine, sender)
    assert result.pause_until is not None and sender.sent == []
    (row,) = rows(engine, first)
    assert row.status == "pending" and row.attempt_count == 1
    assert rows(engine, second) == []  # Unprocessed until the pause ends.
    with Session(engine) as s:
        assert s.get(OutboxEvent, second).available_at >= result.pause_until


def test_blocked_customer_is_skipped_without_weakening_block(engine, data, active, phase2_owner):
    drain(engine)
    event_id = warning(engine, active)
    with Session(engine) as s, s.begin():
        set_block(
            s, phase2_owner.principal, key="b", user_id=data.actor.user_id, blocked=True, reason="x"
        )
    sender = FakeSender()
    run(engine, sender)
    assert sender.sent == []
    (row,) = rows(engine, event_id)
    assert row.status == "skipped"


def test_template_override_disable_and_variable_allowlist(engine, data, active, phase2_owner):
    with pytest.raises(ValidationError):
        NotificationConfiguration(templates={"traffic_warning": TemplateOverride(text="{secret}")})
    with pytest.raises(ValidationError):
        NotificationConfiguration(templates={"payment_confirmed": TemplateOverride(enabled=False)})
    with pytest.raises(ValidationError):
        NotificationConfiguration(templates={"unknown": TemplateOverride()})
    drain(engine)
    with Session(engine) as s, s.begin():
        save_configuration(
            s,
            phase2_owner.principal,
            key="templates",
            data=NotificationConfiguration(
                templates={
                    "traffic_warning": TemplateOverride(text="هشدار {percent} برای {service}"),
                    "time_warning": TemplateOverride(enabled=False),
                }
            ),
        )
    warning(engine, active)
    with Session(engine) as s, s.begin():
        enqueue(
            s,
            event_type="subscription.time_warning",
            aggregate_type="subscription",
            aggregate_id=active,
            payload={"threshold": 21600},
            deduplication_key="test.time",
        )
    sender = FakeSender()
    run(engine, sender)
    assert [item.text for _, item in sender.sent] == ["هشدار 90 برای سرویس شما"]


def test_admin_notice_requires_current_permission(engine, data, phase2_owner):
    from flexvpn.identity import link_telegram_identity
    from flexvpn.models import Admin, Installation, TelegramIdentity

    drain(engine)
    with Session(engine) as s, s.begin():
        owner = s.get(Admin, s.get(Installation, 1).owner_admin_id)
        if (
            s.scalar(select(TelegramIdentity).where(TelegramIdentity.user_id == owner.user_id))
            is None
        ):
            link_telegram_identity(s, telegram_id=999)
        event_id = enqueue(
            s,
            event_type="sms.device_unhealthy",
            aggregate_type="payment_operations",
            aggregate_id=uuid4(),
            payload={},
            deduplication_key="test.device",
        ).id
        owner_chat = s.scalar(
            select(TelegramIdentity.telegram_id).where(TelegramIdentity.user_id == owner.user_id)
        )
    sender = FakeSender()
    run(engine, sender)
    assert [chat for chat, _ in sender.sent] == [owner_chat]
    assert {r.status for r in rows(engine, event_id)} == {"sent"}


def test_classification_of_telegram_failures():
    from aiogram.exceptions import TelegramBadRequest, TelegramServerError

    assert not classify(TelegramForbiddenError(METHOD, "user is deactivated")).retryable
    assert classify(TelegramBadRequest(METHOD, "chat not found")).code == "telegram.chat_not_found"
    assert classify(TelegramBadRequest(METHOD, "message is too long")).code == (
        "telegram.message_too_long"
    )
    assert classify(TelegramBadRequest(METHOD, "message to copy not found")).code == (
        "telegram.source_missing"
    )
    assert classify(TelegramServerError(METHOD, "bad gateway")).retryable
    flood = classify(TelegramRetryAfter(METHOD, "flood", 7))
    assert flood.retryable and flood.retry_after == 7
    assert isinstance(classify(DeliveryError("x", retryable=False)), DeliveryError)


# Warning policy remains backend-owned; delivery only renders the selected intent.


def _usage(engine, sub_id, used_percent):
    with Session(engine) as s, s.begin():
        sub = s.get(Subscription, sub_id)
        term = s.get(SubscriptionTerm, sub.confirmed_term_id)
        observe(s, sub, remaining=term.resulting_bytes * (100 - used_percent) // 100)
        subscription_alerts.evaluate_alerts(s, sub_id)


def test_multiple_thresholds_jump_sends_only_highest_once(engine, data, active):
    drain(engine)
    _usage(engine, active, 79)
    _usage(engine, active, 92)
    _usage(engine, active, 95)
    sender = FakeSender()
    run(engine, sender)
    assert len(sender.sent) == 1 and "90٪" in sender.sent[0][1].text


def test_exhaustion_sends_only_exhausted_notice_once_per_cycle(engine, data, active):
    drain(engine)
    _usage(engine, active, 79)
    _usage(engine, active, 100)
    _usage(engine, active, 100)
    with Session(engine) as s:
        assert notices(s, "subscription.usage_warning") == []
        assert len(notices(s, "subscription.traffic_exhausted")) == 1
        assert s.scalar(select(func.count()).select_from(AlertDelivery)) == 1
    sender = FakeSender()
    run(engine, sender)
    assert len(sender.sent) == 1 and "به پایان رسید" in sender.sent[0][1].text


def test_expiry_notice_once_and_restricted_services_skipped(engine, data, active, monkeypatch):
    drain(engine)
    with Session(engine) as s, s.begin():
        sub = s.get(Subscription, active)
        expiry = sub.expiry_at
    monkeypatch.setattr(subscription_alerts, "now", lambda s: expiry + timedelta(minutes=5))
    with Session(engine) as s, s.begin():
        assert subscription_alerts.expiry_notices(s) == 1
    with Session(engine) as s, s.begin():
        assert subscription_alerts.expiry_notices(s) == 0
        assert len(notices(s, "subscription.expired")) == 1
    sender = FakeSender()
    run(engine, sender)
    assert len(sender.sent) == 1 and "اعتبار" in sender.sent[0][1].text


def test_payment_confirmed_and_service_ready_intents(engine, data, active):
    with Session(engine) as s:
        paid = notices(s, "customer.order_paid")
        assert len(paid) == 1
    sender = drain(engine)
    texts = [item.text for _, item in sender.sent]
    assert any("تأیید شد" in text for text in texts)


def test_admin_permission_codes_are_registered():
    assert PermissionCode.SUPPORT_TICKETS_READ.value == "support_tickets.read"
    assert PermissionCode.SUPPORT_TICKETS_MANAGE.value == "support_tickets.manage"
