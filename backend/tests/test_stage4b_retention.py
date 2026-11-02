# ruff: noqa: F811
"""Stage 4B retention (owner decisions D-09 and 2026-11-02): STATUS messages leave the chat
3 hours after delivery, a payment rejection 1 hour after delivery; protected messages are never
tracked; explicit settings win and rows already scheduled keep their time. Synthetic data."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_p5_part3_chat import BOT, FakeBot, TrackingSender, rows
from test_payments import data, setup, submit  # noqa: F401
from test_phase4b_notifications import drain
from test_review_customer_reason import EXPLAINED, customer_views, rejected

from flexvpn import chat_retention as cr
from flexvpn import telegram_delivery as delivery
from flexvpn.models import BotMessage
from flexvpn.notification_templates import TEMPLATES
from flexvpn.notifications import Message
from flexvpn.settings import Settings


def test_defaults_are_three_hours_status_and_one_hour_rejection():
    fields = Settings.model_fields
    assert fields["chat_status_retention_seconds"].default == 10_800
    assert fields["chat_rejection_retention_seconds"].default == 3_600
    assert fields["chat_short_retention_seconds"].default == 600
    policy = cr.Policy()  # the fallback deliver() uses must equal the settings defaults
    assert (policy.short_seconds, policy.status_seconds, policy.rejection_seconds) == (
        600,
        10_800,
        3_600,
    )
    assert policy.delay(cr.Retention.STATUS) == timedelta(hours=3)
    assert policy.delay(cr.Retention.REJECTION) == timedelta(hours=1)
    for key in ("service_ready", "test_ready", "service_activated", "link_rotated"):
        assert cr.notice_retention(key) is cr.Retention.STATUS
    assert cr.notice_retention("payment_rejected") is cr.Retention.REJECTION
    assert TEMPLATES["payment_rejected"].mandatory  # delivery stays mandatory


def test_explicit_settings_win_and_rejection_is_independent_of_status():
    configured = SimpleNamespace(
        chat_short_retention_seconds=600,
        chat_status_retention_seconds=43_200,  # an operator who kept 12 hours
        chat_rejection_retention_seconds=3_600,
    )
    policy = cr.Policy.from_settings(configured)
    assert policy.delay(cr.Retention.STATUS) == timedelta(hours=12)
    assert policy.delay(cr.Retention.REJECTION) == timedelta(hours=1)
    sender = TrackingSender()
    status = delivery.cleanup_for(sender, 7, Message("x", key="service_ready"), cr.Policy())
    rejection = delivery.cleanup_for(sender, 7, Message("x", key="payment_rejected"), policy)
    assert status.delay == timedelta(hours=3) and status.category == "notice.service_ready"
    assert rejection.delay == timedelta(hours=1)
    for kept in ("payment_confirmed", "payment_cash_credited", "support_reply", "refund_update"):
        assert delivery.cleanup_for(sender, 7, Message("x", key=kept), policy) is None


@pytest.mark.integration
def test_rejection_leaves_the_chat_at_sixty_minutes_and_history_keeps_the_reason(
    engine, setup, data, phase2_owner, monkeypatch, db_clock
):
    rid, view = rejected(engine, setup, data, phase2_owner.principal, monkeypatch, note=EXPLAINED)
    db_clock.freeze()
    sender = TrackingSender()
    for _ in range(3):
        asyncio.run(delivery.process_batch(engine, sender, limit=50))
    notices = [item for _, item in sender.sent if getattr(item, "key", None) == "payment_rejected"]
    assert len(notices) == 1 and EXPLAINED in notices[0].text  # delivered once, mandatory
    (row,) = [r for r in rows(engine) if r.category == "notice.payment_rejected"]
    assert row.sent_at == db_clock.value  # successful delivery time
    assert row.delete_after - row.sent_at == timedelta(hours=1)
    bot = FakeBot()
    db_clock.advance(59 * 60)
    assert asyncio.run(cr.Cleaner(engine, bot).run_once()) == 0 and bot.deleted() == []
    db_clock.advance(60)
    assert asyncio.run(cr.Cleaner(engine, bot).run_once()) == 1
    assert bot.deleted() == [row.message_id]
    with Session(engine) as s:
        assert s.scalar(select(BotMessage.status)) == "deleted"
    # The chat copy is gone; the payment page and the order history still show the reason.
    page, _, detail = customer_views(engine, setup, data, rid, view)
    assert page == detail == EXPLAINED


@pytest.mark.integration
def test_rows_scheduled_before_the_change_keep_their_time(engine, db_clock):
    db_clock.freeze()
    with Session(engine) as s, s.begin():
        # Tracked by the previous release with the old 12-hour default.
        cr.track(
            s,
            bot_id=BOT,
            chat_id=7,
            message_id=1,
            category="notice.service_ready",
            delay=timedelta(hours=12),
        )
    bot = FakeBot()
    db_clock.advance(3 * 3600 + 60)
    assert asyncio.run(cr.Cleaner(engine, bot, policy=cr.Policy()).run_once()) == 0
    db_clock.advance(9 * 3600)
    assert asyncio.run(cr.Cleaner(engine, bot).run_once()) == 1


@pytest.mark.integration
def test_a_failed_delete_is_never_recorded_as_deleted(
    engine, setup, data, phase2_owner, monkeypatch, db_clock
):
    from aiogram.exceptions import TelegramNetworkError
    from aiogram.methods import DeleteMessage

    drain(engine)
    rejected(engine, setup, data, phase2_owner.principal, monkeypatch, note=EXPLAINED)
    db_clock.freeze()
    for _ in range(3):
        asyncio.run(delivery.process_batch(engine, TrackingSender(), limit=50))
    db_clock.advance(3600)
    bot = FakeBot()
    error = TelegramNetworkError(method=DeleteMessage(chat_id=1, message_id=1), message="down")
    bot.batch = [error]
    bot.single = {r.message_id: error for r in rows(engine)}
    asyncio.run(cr.Cleaner(engine, bot).run_once())
    assert {r.status for r in rows(engine)} == {"pending"}  # retried later, not "deleted"
