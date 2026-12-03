# ruff: noqa: F811
"""Stage 4B #50B: one Telegram status message per order and recipient, edited in place from
payment accepted to the final state; the chat copy leaves 3 hours after the confirmed final
success (owner decision 2026-11-02), and the 48-hour limit counts from the original send.
Synthetic data only."""

import asyncio
from datetime import datetime, timedelta

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText
from order_helpers import wallet_order
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from test_auto_renew_alerts import active  # noqa: F401
from test_orders_wallet import data  # noqa: F401
from test_p5_part3_chat import FakeBot

from flexvpn import chat_retention as cr
from flexvpn import telegram_delivery as delivery
from flexvpn.models import (
    BotMessage,
    NotificationDelivery,
    OrderStatusNotice,
    OutboxEvent,
)
from flexvpn.outbox import enqueue

pytestmark = pytest.mark.integration
BOT = 42
FAR = datetime(2999, 1, 1).astimezone()


def _missing(text="message to edit not found"):
    return TelegramBadRequest(
        method=EditMessageText(text="x", chat_id=1, message_id=1), message=f"Bad Request: {text}"
    )


class EditingSender:
    """Records sends and in-place edits like AiogramSender; message ids grow per send."""

    bot_id = BOT

    def __init__(self):
        self.sent: list[tuple[int, int, object]] = []
        self.edits: list[tuple[int, int, object]] = []
        self.edit_errors: list[Exception] = []
        self._next = 1000

    async def send(self, chat_id, item):
        self._next += 1
        self.sent.append((chat_id, self._next, item))
        return self._next

    async def edit_notice(self, chat_id, message_id, item):
        if self.edit_errors:
            raise self.edit_errors.pop(0)
        self.edits.append((chat_id, message_id, item))


def run(engine, sender, rounds=3):
    for _ in range(rounds):
        asyncio.run(delivery.process_batch(engine, sender, limit=50))


def order_texts(sender):
    keys = {"payment_confirmed", "fulfillment_delayed", "service_ready", "renewal_succeeded"}
    sent = [(m, item.key) for _, m, item in sender.sent if getattr(item, "key", None) in keys]
    edits = [(m, item.key) for _, m, item in sender.edits if getattr(item, "key", None) in keys]
    return sent, edits


def anchors(engine):
    with Session(engine) as s:
        return list(s.scalars(select(OrderStatusNotice)))


def ready(engine, order_id=None, event="customer.service_ready"):
    """What paid_fulfillment emits once the provider confirmed the service."""
    order_id = order_id or paid_order(engine)
    with Session(engine) as s, s.begin():
        enqueue(
            s,
            event_type=event,
            aggregate_type="service_order",
            aggregate_id=order_id,
            payload={},
            deduplication_key=f"test.{event}.{order_id}",
        )


def paid_order(engine):
    with Session(engine) as s:
        return s.scalar(
            select(OutboxEvent.aggregate_id).where(OutboxEvent.event_type == "customer.order_paid")
        )


def hold(engine, event_type):
    with Session(engine) as s, s.begin():
        s.execute(
            update(OutboxEvent).where(OutboxEvent.event_type == event_type).values(available_at=FAR)
        )


def release(engine, event_type):
    with Session(engine) as s, s.begin():
        s.execute(
            update(OutboxEvent)
            .where(OutboxEvent.event_type == event_type)
            .values(available_at=OutboxEvent.created_at)
        )


def test_paid_then_ready_is_one_message_edited_in_place(engine, data, active, db_clock):
    db_clock.freeze()
    ready(engine)
    sender = EditingSender()
    run(engine, sender)
    sent, edits = order_texts(sender)
    assert sent == [(sent[0][0], "payment_confirmed")]  # one message only
    assert edits == [(sent[0][0], "service_ready")]  # the same message became «آماده شد»
    assert "آماده شد" in sender.edits[0][2].text
    (anchor,) = anchors(engine)
    assert (anchor.stage, anchor.status, anchor.replacements) == (3, "sent", 0)
    assert anchor.telegram_message_id == sent[0][0]
    # Cleanup starts at the confirmed final state; the 48-hour limit at the original send.
    (row,) = [r for r in _rows(engine) if r.message_id == sent[0][0]]
    assert row.category == "notice.service_ready"
    assert row.sent_at == anchor.first_sent_at
    assert row.delete_after == anchor.completed_at + timedelta(hours=3)
    # Redelivery never sends or edits again.
    run(engine, sender)
    assert order_texts(sender) == (sent, edits)


def _rows(engine):
    with Session(engine) as s:
        return list(s.scalars(select(BotMessage)))


def test_long_provisioning_counts_three_hours_from_completion(engine, data, active, db_clock):
    """Paid at T, ready 30 h later: kept until T+33 h, never deleted before completion+3 h."""
    db_clock.freeze()
    sender = EditingSender()
    run(engine, sender)
    paid_at = db_clock.value
    assert order_texts(sender)[0] and not order_texts(sender)[1]
    assert _rows(engine) == []  # «در حال آماده‌سازی» is never scheduled for deletion
    db_clock.advance(30 * 3600)
    ready(engine)
    run(engine, sender)
    (row,) = _rows(engine)
    assert row.sent_at == paid_at
    assert row.delete_after == paid_at + timedelta(hours=33)
    bot = FakeBot()
    db_clock.advance(3 * 3600 - 60)  # 2 h 59 min after completion
    assert asyncio.run(cr.Cleaner(engine, bot).run_once()) == 0
    db_clock.advance(60)
    assert asyncio.run(cr.Cleaner(engine, bot).run_once()) == 1
    assert bot.deleted() == [row.message_id]


def test_first_send_older_than_the_delete_window_is_disarmed_never_deleted(
    engine, data, active, db_clock
):
    db_clock.freeze()
    sender = EditingSender()
    run(engine, sender)
    db_clock.advance(46 * 3600)  # ready 46 h after the first send
    ready(engine)
    run(engine, sender)
    db_clock.advance(3 * 3600)
    bot = FakeBot()
    asyncio.run(cr.Cleaner(engine, bot).run_once())
    assert bot.deleted() == []
    (row,) = _rows(engine)
    assert row.status == "disarmed" and row.error_code == "telegram.too_old"


def test_delayed_state_edits_the_same_message_and_is_never_deleted(engine, data, active, db_clock):
    db_clock.freeze()
    ready(engine, event="customer.fulfillment_delayed")
    sender = EditingSender()
    run(engine, sender)
    sent, edits = order_texts(sender)
    assert [key for _, key in sent] == ["payment_confirmed"]
    assert [key for _, key in edits] == ["fulfillment_delayed"]
    delayed = sender.edits[0][2].text
    assert "تأیید شده" in delayed and "پرداخت دوباره" in delayed  # never «payment failed»
    assert _rows(engine) == []  # a follow-up state stays until it is resolved
    ready(engine)
    run(engine, sender)
    assert [key for _, key in order_texts(sender)[1]] == ["fulfillment_delayed", "service_ready"]
    assert {m for m, _ in order_texts(sender)[1]} == {sent[0][0]}


def test_a_later_state_is_never_overwritten_by_an_earlier_one(engine, data, active):
    ready(engine)
    hold(engine, "customer.order_paid")
    sender = EditingSender()
    run(engine, sender)
    release(engine, "customer.order_paid")
    run(engine, sender)
    sent, edits = order_texts(sender)
    assert [key for _, key in sent] == ["service_ready"] and edits == []
    with Session(engine) as s:
        skipped = s.scalar(
            select(NotificationDelivery.error_code)
            .join(OutboxEvent, OutboxEvent.id == NotificationDelivery.event_id)
            .where(OutboxEvent.event_type == "customer.order_paid")
        )
    assert skipped == "notification.superseded"


def test_deleted_message_gets_exactly_one_replacement(engine, data, active):
    sender = EditingSender()
    run(engine, sender)
    sender.edit_errors = [_missing()]  # the customer deleted the message
    ready(engine)
    run(engine, sender)
    sent, edits = order_texts(sender)
    assert [key for _, key in sent] == ["payment_confirmed", "service_ready"] and edits == []
    (anchor,) = anchors(engine)
    assert anchor.replacements == 1 and anchor.telegram_message_id == sent[1][0]
    # The replacement is the tracked one; its own send time bounds the 48-hour limit.
    (row,) = _rows(engine)
    assert row.message_id == sent[1][0] and row.sent_at == anchor.first_sent_at


def test_second_missing_message_is_not_replaced_again(engine, data, active):
    sender = EditingSender()
    run(engine, sender)
    sender.edit_errors = [_missing()]
    ready(engine, event="customer.fulfillment_delayed")
    run(engine, sender)  # first loss: one replacement
    sender.edit_errors = [_missing()]
    ready(engine)
    run(engine, sender)  # second loss: no third message
    sent, _ = order_texts(sender)
    assert [key for _, key in sent] == ["payment_confirmed", "fulfillment_delayed"]
    with Session(engine) as s:
        code = s.scalar(
            select(NotificationDelivery.error_code)
            .join(OutboxEvent, OutboxEvent.id == NotificationDelivery.event_id)
            .where(OutboxEvent.event_type == "customer.service_ready")
        )
    assert code == "telegram.edit_target_missing"


def test_two_orders_have_independent_messages(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        first = wallet_order(s, data, cash=1_000_002)
        second = wallet_order(s, data, cash=0)
    sender = EditingSender()
    run(engine, sender)
    ready(engine, first, event="customer.fulfillment_delayed")
    run(engine, sender)
    sent, edits = order_texts(sender)
    assert [key for _, key in sent] == ["payment_confirmed", "payment_confirmed"]
    assert len({m for m, _ in sent}) == 2
    # Only the first order's message changed; the second is untouched.
    by_order = {a.order_id: a for a in anchors(engine)}
    assert edits == [(by_order[first].telegram_message_id, "fulfillment_delayed")]
    assert (by_order[first].stage, by_order[second].stage) == (2, 1)


def test_senders_without_in_place_edits_keep_sending_messages(engine, data, active):
    from test_phase4b_notifications import FakeSender

    ready(engine)
    sender = FakeSender()
    run(engine, sender)
    keys = [item.key for _, item in sender.sent]
    assert "payment_confirmed" in keys and "service_ready" in keys


def test_gift_buyer_and_recipient_each_have_their_own_message(engine, data, phase2_owner):
    from test_gifts import delivered

    with Session(engine) as s, s.begin():
        order_id, _ = delivered(s, phase2_owner, data)
    # The fixture writes «settled» and «delivered» in one transaction (equal created_at); in
    # production they are separate steps. Deliver them in that order.
    hold(engine, "gift.delivered")
    sender = EditingSender()
    run(engine, sender)
    release(engine, "gift.delivered")
    run(engine, sender)
    gift = [
        (chat, m, item.key)
        for chat, m, item in sender.sent
        if getattr(item, "key", None) in {"gift_purchaser", "gift_recipient"}
    ]
    edited = [
        (chat, m, item.key)
        for chat, m, item in sender.edits
        if getattr(item, "key", None) in {"gift_purchaser", "gift_recipient"}
    ]
    # One message per person, each edited from «settled» to «delivered»; never merged.
    assert sorted(key for *_, key in gift) == ["gift_purchaser", "gift_recipient"]
    assert len({chat for chat, *_ in gift}) == 2
    assert sorted((chat, m) for chat, m, _ in edited) == sorted((chat, m) for chat, m, _ in gift)
    by_user = {a.recipient_user_id: a for a in anchors(engine) if a.order_id == order_id}
    assert set(by_user) == {data.actor.user_id, data.recipient.user_id}
    assert all(a.stage == 3 and a.completed_at is not None for a in by_user.values())


def test_aiogram_sender_edits_text_and_buttons_in_place():
    from aiogram import Bot
    from bot_harness import FakeSession

    from flexvpn.notifications import Message

    session = FakeSession()
    sender = delivery.AiogramSender(Bot(token="42:TEST-ONLY", session=session))
    item = Message("✅ سرویس «x» آماده شد.", ((("سرویس‌های من", "menu:services", "callback"),),))
    asyncio.run(sender.edit_notice(7, 1001, item))
    (call,) = session.named("EditMessageText")
    assert (call.params["chat_id"], call.params["message_id"]) == (7, 1001)
    assert call.params["text"] == item.text
    buttons = call.params["reply_markup"]["inline_keyboard"]
    assert buttons[0][0]["callback_data"] == "menu:services"
