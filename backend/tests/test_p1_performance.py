# ruff: noqa: F811
"""P1 regressions: lock-free navigation, off-loop checkout, render cache and worker guards."""

import asyncio
import hashlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Chat, Message, TelegramObject
from aiogram.types import User as TelegramUser
from sqlalchemy import event, func, select, text, update
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data  # noqa: F401
from test_paid_checkout import configured  # noqa: F401
from test_phase4a_bot import phase_data  # noqa: F401
from test_promotions_controls import channel_config

from flexvpn import customer_controls as controls
from flexvpn import orders
from flexvpn import paid_checkout as checkout
from flexvpn.bot_appearance import DEFAULT_EMOJIS, effective, effective_many
from flexvpn.channel_membership import verify_telegram_membership
from flexvpn.customer_controls import set_block
from flexvpn.identity import USERNAME_REFRESH
from flexvpn.models import (
    BotAppearanceSetting,
    OrderSettlement,
    ServicePresentation,
    TelegramIdentity,
)
from flexvpn.telegram_bot.dashboard import (
    DashboardStats,
    ServiceCardStats,
    render_png,
    render_service_card,
)
from flexvpn.telegram_bot.media_cache import Photo, PhotoCache, _Bounded
from flexvpn.telegram_bot.middleware import TrustedIdentityMiddleware
from flexvpn.telegram_bot.routers.common import MAIN_MENU_EMOJI_KEYS
from flexvpn.telegram_bot.ui import dashboard_message


class Statements:
    def __init__(self, engine):
        self.items: list[str] = []
        self._engine = engine

    def __enter__(self):
        event.listen(self._engine, "before_cursor_execute", self._record)
        return self

    def __exit__(self, *_):
        event.remove(self._engine, "before_cursor_execute", self._record)

    def _record(self, _conn, _cursor, statement, *_args):
        self.items.append(statement)

    @property
    def writes(self) -> list[str]:
        return [s for s in self.items if s.lstrip().upper().startswith(("INSERT", "UPDATE"))]

    @property
    def locks(self) -> list[str]:
        return [s for s in self.items if "advisory" in s or "FOR UPDATE" in s]


def _ingress(engine, username="phase_user"):
    middleware = TrustedIdentityMiddleware(engine)
    handler = AsyncMock(return_value="handled")
    data = {
        "event_from_user": TelegramUser(
            id=700000001, is_bot=False, first_name="x", username=username
        ),
        "event_chat": Chat(id=700000001, type="private"),
    }
    result = asyncio.run(middleware(handler, TelegramObject(), data))
    return result, data


# -- renderer -----------------------------------------------------------------------------

# Hashes of the P2 renderer output, approved after inspecting the rendered images (Latin
# digits, oval zero, unit labels). Any visual change must be inspected and re-approved.
GOLDEN_DASHBOARD = {
    (0, 0, 0): "226c2b45087c0b45",
    (12_500_000, 3, 12): "dbf1be3267de9647",
    (9_999_999_995, 1234, 56789): "2bcd97b79fd1a057",
    (5, 1, 0): "1cf87103ef5ef404",
    (123_456_789_012_345, 99_999, 1): "4aea5b8938ad738d",
}
GOLDEN_CARD = {
    (37_000_000_000, 50_000_000_000, 20 * 86400, 30 * 86400, "active"): "a887d1e5fa145fea",
    (None, None, None, None, "on_hold"): "9ee9cc18f2fa54c8",
    (0, 10**10, 0, 86400, "expired"): "5586f7b8237156b5",
    (1_500_000_000, 10**11, 3600, 30 * 86400, "disabled"): "d02896e9cf04477f",
    (10**12, 10**12, 10**7, 10**7, "active"): "3978c49437f11238",
    (5 * 10**9, 10**10, 86400 * 15 + 1, 86400 * 30, "on_hold"): "afceff3dfd572c4e",
}


def test_renderer_output_is_deterministic_and_cheap():
    for values, digest in GOLDEN_DASHBOARD.items():
        assert hashlib.sha256(render_png(DashboardStats(*values))).hexdigest()[:16] == digest
    for values, digest in GOLDEN_CARD.items():
        assert hashlib.sha256(render_service_card(ServiceCardStats(*values))).hexdigest()[:16] == (
            digest
        )
    started = time.process_time()
    for _ in range(5):
        render_png(DashboardStats(12_500_000, 3, 12))
    # The pre-P1 renderer needed ~0.9s CPU per image; P2 measures ~35-80ms. Loose bound.
    assert (time.process_time() - started) / 5 < 0.3


def test_photo_cache_is_bounded_and_renders_once():
    lru: _Bounded[bytes] = _Bounded(3, max_bytes=10)
    for key in "abc":
        lru.put(key, b"xxx")
    lru.get("a")
    lru.put("d", b"xxx")  # 12 bytes > 10: evicts least recently used "b"
    assert lru.get("b") is None and lru.get("a") == b"xxx" and len(lru) == 3
    lru.put("huge", b"x" * 11)  # larger than the whole budget is never stored
    assert lru.get("huge") is None

    cache = PhotoCache(images=2)
    calls = []

    def slow() -> bytes:
        calls.append(1)
        time.sleep(0.05)
        return b"png"

    photo = Photo(("dashboard", 1), slow)
    with ThreadPoolExecutor(8) as pool:
        assert set(pool.map(lambda _: cache.content(photo), range(8))) == {b"png"}
    assert len(calls) == 1
    banner = Photo(("banner", 1), lambda: b"large", keep=False)
    assert cache.content(banner) == b"large" and cache.images.get(("banner", 1)) is None


def _callback(edit_media):
    message = MagicMock(spec=Message)
    message.edit_media = edit_media
    message.answer_photo = AsyncMock(
        side_effect=TelegramBadRequest(method=MagicMock(), message="wrong file identifier")
    )
    callback = MagicMock(spec=CallbackQuery)
    callback.message = message
    callback.answer = AsyncMock()
    return callback


def _sent(file_id):
    sent = MagicMock(spec=Message)
    sent.photo = [SimpleNamespace(file_id=file_id)]
    return sent


def test_dashboard_reuses_file_id_and_recovers_from_rejected_id(monkeypatch):
    from flexvpn.telegram_bot import ui

    cache = PhotoCache()
    monkeypatch.setattr(ui, "photos", cache)
    loads = []
    photo = Photo(("dashboard", "k"), lambda: loads.append(1) or b"png-bytes")

    first = _callback(AsyncMock(return_value=_sent("F1")))
    asyncio.run(dashboard_message(first, caption="c", image=photo, reply_markup=MagicMock()))
    assert first.answer.await_count == 1 and loads == [1]
    assert cache.file_ids.get(("dashboard", "k")) == "F1"

    second = _callback(AsyncMock(return_value=_sent("F1")))
    asyncio.run(dashboard_message(second, caption="c", image=photo, reply_markup=MagicMock()))
    media = second.message.edit_media.await_args.args[0].media
    assert media == "F1" and second.answer.await_count == 1 and loads == [1]

    rejected = TelegramBadRequest(method=MagicMock(), message="wrong file identifier")
    third = _callback(AsyncMock(side_effect=[rejected, _sent("F2")]))
    asyncio.run(dashboard_message(third, caption="c", image=photo, reply_markup=MagicMock()))
    retried = third.message.edit_media.await_args_list[-1].args[0].media
    assert not isinstance(retried, str)  # uploaded again from the cached bytes
    assert loads == [1] and cache.file_ids.get(("dashboard", "k")) == "F2"


# -- identity, labels and navigation never wait for the payment pipeline lock ---------------


def test_known_user_ingress_is_one_lock_free_read(phase_data, engine):
    _ingress(engine)  # settle any first-observation refresh
    with Statements(engine) as seen:
        result, data = _ingress(engine)
    assert result == "handled" and data["customer"] == phase_data.actor
    assert data["bot_availability"][0] is True
    assert not seen.writes and not seen.locks and len(seen.items) <= 3


def test_username_change_and_stale_observation_take_the_locked_path(phase_data, engine):
    with Statements(engine) as seen:
        _ingress(engine, username="renamed_user")
    assert any("830009" in s for s in seen.items) and seen.writes
    with Session(engine) as s:
        identity = s.get(TelegramIdentity, 700000001)
        assert identity.username == "renamed_user" and identity.user_id == phase_data.actor.user_id
    with Session(engine) as s, s.begin():
        s.execute(
            update(TelegramIdentity)
            .where(TelegramIdentity.telegram_id == 700000001)
            .values(username_verified_at=func.now() - USERNAME_REFRESH - timedelta(minutes=1))
        )
    with Statements(engine) as seen:
        _ingress(engine, username="renamed_user")
    assert seen.writes
    with Session(engine) as s:
        fresh = s.scalar(
            select(TelegramIdentity.username_verified_at > func.now() - timedelta(minutes=1))
        )
        assert fresh


def test_blocked_customer_rejected_on_fast_path(phase_data, engine, phase2_owner):
    _ingress(engine)
    with Session(engine) as s, s.begin():
        set_block(
            s,
            phase2_owner.principal,
            key="p1-block",
            user_id=phase_data.actor.user_id,
            blocked=True,
            reason="fixture",
        )
    with Statements(engine) as seen:
        result, _ = _ingress(engine)
    assert result is None and not seen.writes


def test_concurrent_first_contact_creates_one_user(engine, phase2_owner):
    barrier = threading.Barrier(8)

    def contact(_):
        barrier.wait()
        middleware = TrustedIdentityMiddleware(engine)
        data = {
            "event_from_user": TelegramUser(id=700000777, is_bot=False, first_name="n"),
            "event_chat": Chat(id=700000777, type="private"),
        }
        asyncio.run(middleware(AsyncMock(), TelegramObject(), data))
        return data["customer"]

    with ThreadPoolExecutor(8) as pool:
        principals = set(pool.map(contact, range(8)))
    assert len(principals) == 1
    with Session(engine) as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(TelegramIdentity)
                .where(TelegramIdentity.telegram_id == 700000777)
            )
            == 1
        )


def test_navigation_proceeds_while_payment_lock_is_held(phase_data, engine):
    domain, actor = phase_data.domain, phase_data.actor
    _ingress(engine)
    domain.services_page(actor, 0)  # allocate first labels (the only locked step)
    with Session(engine) as s:
        labels_before = s.scalar(select(func.count()).select_from(ServicePresentation))
    reads = {
        "ingress": lambda: _ingress(engine)[0],
        "home": lambda: domain.home_screen(actor, MAIN_MENU_EMOJI_KEYS, ("dashboard_title",)),
        "services": lambda: domain.services_page(actor, 0),
        "detail": lambda: domain.service_detail(actor, phase_data.first_service),
        "referral": lambda: domain.referral(actor),
        "wallet": lambda: domain.wallet(actor),
    }
    holder = engine.connect()
    transaction = holder.begin()
    holder.execute(text("SELECT pg_advisory_xact_lock(830009)"))
    pool = ThreadPoolExecutor(len(reads))
    try:
        futures = {name: pool.submit(read) for name, read in reads.items()}
        for name, future in futures.items():
            assert future.result(timeout=10) is not None, name
    finally:
        # Release before joining so a regression fails instead of hanging.
        transaction.rollback()
        holder.close()
        pool.shutdown(wait=True)
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ServicePresentation)) == labels_before


def test_checkout_waits_for_payment_lock_without_blocking_event_loop(engine, data, configured):
    panel, order_id = configured
    with Session(engine) as s, s.begin():
        credit(s, data, cash=500001)
    holder = engine.connect()
    transaction = holder.begin()
    holder.execute(text("SELECT pg_advisory_xact_lock(830009)"))
    release = threading.Timer(1.5, lambda: (transaction.rollback(), holder.close()))

    async def scenario():
        task = asyncio.create_task(
            checkout.fund_order(
                engine,
                data.actor,
                order_id,
                key="p1-fund",
                mode=orders.FundingMode.CASH,
                factory=panel.factory,
            )
        )
        release.start()
        started = time.perf_counter()
        gaps, last, waiting = [], started, None
        for _ in range(20):
            await asyncio.sleep(0.05)
            now = time.perf_counter()
            gaps.append(now - last)
            last = now
            # Observed well before the 1.5 s release, however slow a loaded machine runs.
            if waiting is None and now - started >= 0.5:
                waiting = not task.done() and now - started < 1.4
        view = await asyncio.wait_for(task, 20)
        return gaps, waiting, view

    try:
        gaps, waiting, view = asyncio.run(scenario())
    finally:
        release.join()
    assert waiting  # the financial transaction really waited for the lock
    assert max(gaps) < 0.5  # while other coroutines kept running
    assert view.status == "paid"
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 1


# -- membership cache -----------------------------------------------------------------------


def test_membership_cache_policy(engine, phase_data, phase2_owner, monkeypatch):
    from aiogram import Bot

    with Session(engine) as s, s.begin():
        controls.save_configuration(
            s, phase2_owner.principal, key="p1-channels", data=channel_config()
        )
    bot = Bot("123456:" + "synthetic_test_token_" * 2)
    answers = {"status": "member"}

    async def member(**_):
        if answers["status"] == "error":
            raise RuntimeError("synthetic outage")
        return SimpleNamespace(status=answers["status"])

    transport = AsyncMock(side_effect=member)
    monkeypatch.setattr(bot, "get_chat_member", transport)
    actor = phase_data.actor

    def check(fresh):
        return asyncio.run(verify_telegram_membership(engine, actor, bot, fresh=fresh))

    assert check(True) and transport.await_count == 2  # two required channels
    assert check(False) and transport.await_count == 2  # reused: no Telegram call
    assert check(True) and transport.await_count == 4  # sensitive checkpoints stay fresh
    answers["status"] = "left"
    assert not check(True)
    calls = transport.await_count
    assert not check(False) and transport.await_count > calls  # unverified is never reused
    answers["status"] = "member"
    assert check(True)
    # A new configuration invalidates earlier checks; a zero-second window expires at once.
    with Session(engine) as s, s.begin():
        controls.save_configuration(
            s,
            phase2_owner.principal,
            key="p1-channels-zero",
            data=channel_config().model_copy(update={"cache_seconds": 0}),
        )
    calls = transport.await_count
    assert check(False) and transport.await_count == calls + 2
    time.sleep(1.1)
    assert check(False) and transport.await_count == calls + 4
    answers["status"] = "error"
    time.sleep(1.1)
    assert not check(False)  # fail closed


# -- emoji reads ----------------------------------------------------------------------------


def test_emoji_reads_are_batched_and_never_insert(engine):
    with Session(engine) as s:
        assert s.get(BotAppearanceSetting, 1) is None
    with Statements(engine) as seen, Session(engine) as s:
        values = effective_many(s, MAIN_MENU_EMOJI_KEYS)
    assert not seen.writes and len(seen.items) <= 2
    assert {k: v.fallback for k, v in values.items()} == {
        k: DEFAULT_EMOJIS[k][0] for k in MAIN_MENU_EMOJI_KEYS
    }
    with Session(engine) as s, pytest.raises(LookupError):
        effective(s, "not-a-key")


# -- worker ---------------------------------------------------------------------------------


def test_worker_skips_overlapping_run_and_releases_its_lock(engine, monkeypatch):
    from pydantic import SecretStr

    from flexvpn import worker
    from flexvpn.settings import Settings

    monkeypatch.setattr(
        worker,
        "settings",
        Settings(database_url=SecretStr(engine.url.render_as_string(hide_password=False))),
    )
    shared = worker._engine()
    assert worker._engine() is shared  # one engine per process, not one per run
    with worker._exclusive(shared, "payment") as first:
        assert first
        with worker._exclusive(shared, "payment") as overlapping:
            assert not overlapping
        with worker._exclusive(shared, "customer") as other:
            assert other
    with worker._exclusive(shared, "payment") as again:
        assert again
    with Session(engine) as s:
        assert not s.scalar(
            text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = 830010")
        )
    for item in worker._engines.values():
        item.dispose()
    worker._engines.clear()


def test_worker_heartbeat_touches_file_and_payment_schedule_is_unchanged(tmp_path, monkeypatch):
    from flexvpn import worker

    assert worker.app.conf.beat_schedule["payment-operations"]["schedule"] == 30.0

    target = tmp_path / "heartbeat"
    monkeypatch.setattr(worker, "HEARTBEAT", target)
    worker._heartbeat()
    assert target.exists()
