# ruff: noqa: F811
"""P5 Part 3 chat hygiene: routine messages leave the chat durably; evidence never does."""

import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
)
from aiogram.methods import DeleteMessage
from bot_harness import detached_routers, fsm_storage  # noqa: F401
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from test_auto_renew_alerts import active  # noqa: F401
from test_orders_wallet import data  # noqa: F401
from test_phase4b_notifications import FakeSender, drain, warning

from flexvpn import chat_retention as cr
from flexvpn import telegram_delivery as delivery
from flexvpn.models import BotMessage, NotificationDelivery
from flexvpn.notification_templates import TEMPLATES
from flexvpn.notifications import ADMIN_EVENTS
from flexvpn.outbox import enqueue

BOT = 42
EPHEMERAL = {"service_deleted", "test_ready", "service_ready", "service_activated", "link_rotated"}
# #50A (owner D-09): the rejection notice is delivered as before; its chat copy goes after 1 h.
EPHEMERAL |= {"payment_rejected"}
METHOD = DeleteMessage(chat_id=1, message_id=1)


def _bad(text: str) -> TelegramBadRequest:
    return TelegramBadRequest(method=METHOD, message=f"Bad Request: {text}")


class TrackingSender(FakeSender):
    bot_id = BOT


class FakeBot:
    """Records Bot API cleanup calls; `batch`/`single` queue outcomes (an exception or None)."""

    def __init__(self, bot_id: int = BOT) -> None:
        self.id = bot_id
        self.batches: list[tuple[int, list[int]]] = []
        self.singles: list[tuple[int, int]] = []
        self.disarmed: list[tuple[int, int]] = []
        self.batch: list[Exception | None] = []
        self.single: dict[int, Exception] = {}
        self.disarm_error: Exception | None = None

    async def delete_messages(self, chat_id: int, message_ids: list[int]) -> bool:
        await asyncio.sleep(0)
        if self.batch and (error := self.batch.pop(0)) is not None:
            raise error
        self.batches.append((chat_id, list(message_ids)))
        return True

    async def delete_message(self, chat_id: int, message_id: int) -> bool:
        if message_id in self.single:
            raise self.single[message_id]
        self.singles.append((chat_id, message_id))
        return True

    async def edit_message_reply_markup(self, *, chat_id: int, message_id: int) -> bool:
        if self.disarm_error is not None:
            raise self.disarm_error
        self.disarmed.append((chat_id, message_id))
        return True

    def deleted(self) -> list[int]:
        return [m for _, ids in self.batches for m in ids] + [m for _, m in self.singles]


def rows(engine) -> list[BotMessage]:
    with Session(engine) as s:
        return list(s.scalars(select(BotMessage).order_by(BotMessage.message_id)))


def make_due(engine, *, age: timedelta | None = None) -> None:
    with Session(engine) as s, s.begin():
        now = s.scalar(select(func.clock_timestamp()))
        values = {"delete_after": now}
        if age is not None:
            values["sent_at"] = now - age
        s.execute(update(BotMessage).where(BotMessage.status == "pending").values(**values))


def test_policy_keeps_money_support_evidence_alerts_and_failures():
    assert {key for key in TEMPLATES if cr.notice_retention(key) is not cr.Retention.KEEP} == (
        EPHEMERAL
    )
    for key in (
        "payment_confirmed",
        "payment_cash_credited",
        "topup_credited",
        "support_reply",
        "support_closed",
        "traffic_warning",
        "time_warning",
        "traffic_exhausted",
        "service_expired",
        "test_expired",
        "link_rotation_failed",
        "fulfillment_delayed",
        "renewal_succeeded",
        "auto_renew_succeeded",
        "gift_recipient",
    ):
        assert cr.notice_retention(key) is cr.Retention.KEEP, key
    kept_admin = {key for key in ADMIN_EVENTS if cr.notice_retention(key) is cr.Retention.KEEP}
    assert {"payment.review_required", "support.customer_message", "sms.parser_suspended"} <= (
        kept_admin
    )
    policy = cr.Policy(short_seconds=600, status_seconds=43_200)
    assert policy.delay(cr.Retention.SHORT) == timedelta(minutes=10)
    assert policy.delay(cr.Retention.STATUS) == timedelta(hours=12)
    assert policy.delay(cr.Retention.KEEP) is None and policy.delay(cr.Retention.REPLACED) is None
    # Every configurable window stays inside Telegram's 48-hour deletion limit.
    from flexvpn.customer_controls import ChatRetentionConfiguration

    for field in ChatRetentionConfiguration.model_fields.values():
        assert any(getattr(m, "le", 0) and m.le < 48 * 3600 for m in field.metadata)


def _revoked(engine, sub_id, count):
    with Session(engine) as s, s.begin():
        for _ in range(count):
            enqueue(
                s,
                event_type="subscription.revoked",
                aggregate_type="subscription",
                aggregate_id=sub_id,
                payload={},
                deduplication_key=f"test.revoked.{uuid4()}",
            )


@pytest.mark.integration
def test_five_service_deleted_confirmations_are_delivered_then_leave_the_chat(engine, data, active):
    """The owner's screenshot: five «سرویس … به‌طور کامل حذف شد» stacked in the chat."""
    drain(engine)
    _revoked(engine, active, 5)
    urgent = warning(engine, active)  # a usage warning in between: protected
    sender = TrackingSender()
    asyncio.run(delivery.process_batch(engine, sender, limit=50))
    texts = [item.text for _, item in sender.sent]
    assert sum("به‌طور کامل حذف شد" in text for text in texts) == 5  # delivery unchanged
    tracked = rows(engine)
    assert len(tracked) == 5
    assert {row.category for row in tracked} == {"notice.service_deleted"}
    assert all(row.status == "pending" and row.notification_delivery_id for row in tracked)
    for row in tracked:
        assert timedelta(minutes=9) < row.delete_after - row.sent_at <= timedelta(minutes=10)
    with Session(engine) as s:
        warning_ids = set(
            s.scalars(
                select(NotificationDelivery.telegram_message_id).where(
                    NotificationDelivery.event_id == urgent
                )
            )
        )
    assert warning_ids and not warning_ids & {row.message_id for row in tracked}

    # Not due yet: a cleanup round touches nothing.
    bot = FakeBot()
    assert asyncio.run(cr.Cleaner(engine, bot).run_once()) == 0 and bot.deleted() == []
    # A bot restart before the deadline: a fresh process finds the durable schedule.
    make_due(engine)
    restarted = FakeBot()
    assert asyncio.run(cr.Cleaner(engine, restarted).run_once()) == 5
    assert len(restarted.batches) == 1  # one deleteMessages call per chat
    assert sorted(restarted.deleted()) == sorted(row.message_id for row in tracked)
    assert {row.status for row in rows(engine)} == {"deleted"}
    # Replays (outbox redelivery, another round) never send or delete again.
    assert asyncio.run(cr.Cleaner(engine, restarted).run_once()) == 0
    asyncio.run(delivery.process_batch(engine, sender, limit=50))
    assert len(sender.sent) == 6


@pytest.mark.integration
def test_untracked_sender_and_protected_notices_are_never_scheduled(engine, data, active):
    drain(engine)
    _revoked(engine, active, 1)
    asyncio.run(delivery.process_batch(engine, FakeSender(), limit=50))  # bot unknown
    warning(engine, active)
    asyncio.run(delivery.process_batch(engine, TrackingSender(), limit=50))
    assert rows(engine) == []


def _schedule(engine, chat, message, *, bot=BOT, outgoing=True, category=cr.SCREEN):
    cr.schedule(engine, bot, chat, message, category, timedelta(0), outgoing=outgoing)


@pytest.mark.integration
def test_cleanup_outcomes_old_gone_forbidden_and_other_bot(engine):
    for message in (1, 2, 3):
        _schedule(engine, 7, message)
    _schedule(engine, 8, 10)  # chat that blocked the bot
    _schedule(engine, 9, 20, bot=43)  # another bot's row: never touched by bot 42
    make_due(engine)
    bot = FakeBot()
    # One undeletable message fails the batch: each is then classified individually.
    bot.batch = [_bad("message can't be deleted"), TelegramForbiddenError(METHOD, "Forbidden")]
    bot.single = {2: _bad("message to delete not found"), 3: _bad("message can't be deleted")}
    asyncio.run(cr.Cleaner(engine, bot).run_once())
    by_id = {(row.bot_id, row.message_id): row for row in rows(engine)}
    assert (by_id[(BOT, 1)].status, by_id[(BOT, 1)].error_code) == ("deleted", None)
    assert (by_id[(BOT, 2)].status, by_id[(BOT, 2)].error_code) == (
        "deleted",
        "telegram.already_gone",
    )
    # Not deletable: the keyboard is removed instead and the row says so (never "deleted").
    assert by_id[(BOT, 3)].status == "disarmed" and (7, 3) in bot.disarmed
    assert by_id[(BOT, 10)].status == "failed"
    assert by_id[(BOT, 10)].error_code == "telegram.forbidden"
    assert by_id[(43, 20)].status == "pending" and 20 not in bot.deleted()


@pytest.mark.integration
def test_older_than_48_hours_is_disarmed_or_left_never_deleted(engine):
    _schedule(engine, 7, 1)  # bot screen with a keyboard
    _schedule(engine, 7, 2, outgoing=False, category=cr.INPUT)  # customer's own text
    make_due(engine, age=timedelta(hours=49))
    bot = FakeBot()
    asyncio.run(cr.Cleaner(engine, bot).run_once())
    assert bot.deleted() == []
    status = {row.message_id: (row.status, row.error_code) for row in rows(engine)}
    assert status == {1: ("disarmed", "telegram.too_old"), 2: ("expired", "telegram.too_old")}


@pytest.mark.integration
def test_flood_and_network_errors_retry_later_and_then_fail_bounded(engine):
    _schedule(engine, 7, 1)
    _schedule(engine, 8, 2)
    make_due(engine)
    bot = FakeBot()
    bot.batch = [TelegramRetryAfter(METHOD, "Too Many Requests", retry_after=30)]
    asyncio.run(cr.Cleaner(engine, bot).run_once())
    with Session(engine) as s:
        now = s.scalar(select(func.clock_timestamp()))
        pending = list(s.scalars(select(BotMessage)))
    assert {row.status for row in pending} == {"pending"}  # both chats returned, none lost
    assert all(row.next_attempt_at > now + timedelta(seconds=20) for row in pending)
    assert bot.deleted() == []
    for _attempt in range(cr.MAX_ATTEMPTS):
        with Session(engine) as s, s.begin():
            s.execute(update(BotMessage).values(next_attempt_at=func.clock_timestamp()))
        bot.batch = [TelegramNetworkError(METHOD, "timeout")] * 2
        asyncio.run(cr.Cleaner(engine, bot).run_once())
    assert {(row.status, row.error_code) for row in rows(engine)} == {
        ("failed", "telegram.transient")
    }


@pytest.mark.integration
def test_concurrent_cleaners_and_expired_claims_delete_each_message_once(engine):
    for message in range(1, 151):
        _schedule(engine, 7, message)
    make_due(engine)
    first, second = FakeBot(), FakeBot()

    async def both():
        await asyncio.gather(
            cr.Cleaner(engine, first).run_once(), cr.Cleaner(engine, second).run_once()
        )

    asyncio.run(both())
    deleted = first.deleted() + second.deleted()
    assert sorted(deleted) == list(range(1, 151))  # each exactly once, batches of <= 100
    assert all(len(ids) <= cr.BATCH for _, ids in first.batches + second.batches)
    # A crash after claiming (no outcome written): the claim expires and the row is retried.
    _schedule(engine, 7, 500)
    make_due(engine)
    _, claimed = cr.claim_due(engine, BOT)
    assert [item.message_id for item in claimed] == [500]
    with Session(engine) as s, s.begin():
        s.execute(
            update(BotMessage)
            .where(BotMessage.message_id == 500)
            .values(claim_until=func.clock_timestamp() - timedelta(seconds=1))
        )
    third = FakeBot()
    asyncio.run(cr.Cleaner(engine, third).run_once())
    assert third.deleted() == [500]


@pytest.mark.integration
def test_new_screen_retires_older_screens_and_errors_but_not_notices(engine):
    cr.screen_shown(engine, BOT, 7, 100)
    cr.schedule(engine, BOT, 7, 101, cr.INPUT_ERROR, timedelta(minutes=10))
    cr.schedule(engine, BOT, 7, 102, "notice.service_ready", timedelta(hours=12))
    cr.schedule(engine, BOT, 7, 103, cr.QR, timedelta(minutes=10))
    cr.screen_shown(engine, BOT, 8, 200)  # another chat is untouched
    cr.screen_shown(engine, BOT, 7, 104, retire=(99,))  # 99: sent before tracking existed
    with Session(engine) as s:
        now = s.scalar(select(func.clock_timestamp()))
    due = {row.message_id for row in rows(engine) if row.delete_after and row.delete_after <= now}
    assert due == {99, 100, 101}
    state = {row.message_id: row.delete_after for row in rows(engine)}
    assert state[104] is None and state[200] is None  # current screens stay
    bot = FakeBot()
    asyncio.run(cr.Cleaner(engine, bot).run_once())
    assert sorted(bot.deleted()) == [99, 100, 101]


def test_late_bookkeeping_of_an_older_screen_never_removes_the_newer_one(engine):
    """Screens A (301) then B (302) are sent; their background registrations commit B first."""
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace

    from flexvpn.telegram_bot import ui

    cr.screen_shown(engine, BOT, 9, 300)
    cr.screen_shown(engine, BOT, 9, 302, retire=(301,))
    cr.screen_shown(engine, BOT, 9, 301, retire=(300,))  # late, and repeated: idempotent
    cr.screen_shown(engine, BOT, 9, 301, retire=(300,))
    cr.screen_shown(engine, BOT, 9, 302, retire=(301,))
    # Truly simultaneous registrations (both transactions in flight) settle the same way.
    with ThreadPoolExecutor(8) as pool:
        for chat in range(20, 28):
            list(pool.map(lambda m, c=chat: cr.screen_shown(engine, BOT, c, m), (2, 1)))
    with Session(engine) as s:
        now = s.scalar(select(func.clock_timestamp()))
    due = {
        (row.chat_id, row.message_id)
        for row in rows(engine)
        if row.delete_after is not None and row.delete_after <= now
    }
    assert due == {(9, 300), (9, 301)} | {(chat, 1) for chat in range(20, 28)}
    current = {(r.chat_id, r.message_id) for r in rows(engine) if r.delete_after is None}
    assert current == {(9, 302)} | {(chat, 2) for chat in range(20, 28)}
    bot = FakeBot()
    asyncio.run(cr.Cleaner(engine, bot).run_once())
    assert 302 not in bot.deleted() and 2 not in bot.deleted()

    # The in-memory current screen never regresses to an older message either.
    calls = []
    ui.configure_cleanup(SimpleNamespace(shown=lambda *a: calls.append(a)))
    try:
        ui._remember(9, SimpleNamespace(message_id=402))
        ui._remember(9, SimpleNamespace(message_id=401))
        assert ui._screens.get(9) == 402
        assert calls[-1] == (9, 401)  # registered durably, where the newer screen wins
    finally:
        ui.configure_cleanup(None)
        ui.reset_state()


@pytest.mark.integration
def test_diagnostics_are_counts_only_and_prune_is_bounded(engine):
    _schedule(engine, 7, 1)
    _schedule(engine, 7, 2, category=cr.QR)
    make_due(engine)
    with Session(engine) as s:
        report = cr.diagnostics(s)
    assert report["due_now"] == 2
    assert report["categories"] == {"qr": {"pending": 1}, "screen": {"pending": 1}}
    assert "7" not in repr(report["categories"]) and "chat" not in repr(report)
    asyncio.run(cr.Cleaner(engine, FakeBot()).run_once())
    assert cr.prune(engine) == 0  # settled rows are kept a week for diagnostics
    with Session(engine) as s, s.begin():
        s.execute(
            update(BotMessage).values(completed_at=func.clock_timestamp() - timedelta(days=8))
        )
    assert cr.prune(engine) == 2 and rows(engine) == []


@pytest.mark.integration
def test_admin_diagnostic_is_counts_only_and_permission_gated(engine, phase2_browser):
    from test_admin_core import as_admin, make_admin

    from flexvpn.access import PermissionCode as P

    _schedule(engine, 7, 1)
    report = phase2_browser.get("/admin/operations/chat-cleanup")
    assert report.status_code == 200
    assert report.json()["categories"] == {"screen": {"pending": 1}}
    stranger, _ = make_admin(engine, [(P.CONTENT_MANAGE, "global")])
    as_admin(phase2_browser, stranger)
    assert phase2_browser.get("/admin/operations/chat-cleanup").status_code == 403


@pytest.mark.integration
def test_real_dispatcher_keeps_one_home_screen_and_removes_processed_starts(
    engine, data, bootstrap_config, fsm_storage
):
    from bot_harness import Harness

    from flexvpn.telegram_bot import ui
    from flexvpn.telegram_bot.domain import BotDomain

    domain = BotDomain(engine, bootstrap_config)

    async def scenario():
        h = Harness(engine, domain)
        cleaner = cr.Cleaner(engine, h.bot)
        ui.configure_cleanup(cleaner)
        try:
            first = await h.text(111, "/start")
            await cleaner.settle()
            second = await h.text(111, "/start")
            await cleaner.settle()
            # Home is one Rich message with the table and the dashboard image (spec §6.7).
            assert len(h.session.named("SendRichMessage")) == 2
            assert h.session.named("SendPhoto") == []
            await cleaner.run_once()
            deleted = [
                m for call in h.session.named("DeleteMessages") for m in call.params["message_ids"]
            ]
            return first.message_id, second.message_id, deleted
        finally:
            ui.configure_cleanup(None)

    first, second, deleted = asyncio.run(scenario())
    # Both processed /start inputs and the first Home screen are gone; the latest Home stays.
    assert {first, second} <= set(deleted)
    with Session(engine) as s:
        screens = s.execute(
            select(BotMessage.message_id, BotMessage.status).where(BotMessage.category == "screen")
        ).all()
    assert sorted(status for _, status in screens) == ["deleted", "pending"]
    current = next(message for message, status in screens if status == "pending")
    assert current not in deleted
