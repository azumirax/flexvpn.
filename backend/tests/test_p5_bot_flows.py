# ruff: noqa: F811
"""P5 Part 2 end-to-end bot flows through the real Dispatcher, middleware and Redis FSM:
gift renewal by code (X01), restart persistence (X04), universal cancel (X11)."""

import asyncio
import re

import pytest
from bot_harness import Harness, detached_routers, fsm_storage  # noqa: F401
from paid_fixtures import no_provider_io  # noqa: F401
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_gifts import delivered
from test_orders_wallet import data  # noqa: F401
from test_payments import setup  # noqa: F401

from flexvpn import renewal_codes
from flexvpn.models import RenewalCode, ServiceOrder
from flexvpn.telegram_bot.callbacks import pack_uuid
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.middleware import FLOW_CALLBACKS

pytestmark = pytest.mark.integration
PAYER, OWNER = 111, 222  # Telegram IDs of the `data` fixture's actor and recipient


def _code(engine, phase2_owner, data):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        return renewal_codes.issue_code(s, data.recipient, sub.id).raw, sub.id


def _orders(engine, data) -> int:
    with Session(engine) as s:
        return s.scalar(
            select(func.count())
            .select_from(ServiceOrder)
            .where(
                ServiceOrder.purchaser_user_id == data.actor.user_id,
                ServiceOrder.kind == "renewal",
            )
        )


def _button(harness: Harness, prefix: str) -> str:
    matches = [value for value in harness.buttons() if value.startswith(prefix)]
    assert matches, (prefix, harness.buttons())
    return matches[0]


def test_every_callback_flow_group_names_a_real_states_group():
    from flexvpn.telegram_bot.routers import (
        admin_emoji,
        admin_panel,
        admin_quick,
        commerce,
        services,
        support,
        wallet,
    )

    groups = {
        cls.__name__
        for module in (admin_emoji, admin_panel, admin_quick, commerce, services, support, wallet)
        for cls in vars(module).values()
        if isinstance(cls, type)
        and hasattr(cls, "__all_states__")
        and cls.__module__ == module.__name__
    }
    # Every StatesGroup is explicit about which buttons continue it (P5-X01 was a missing one).
    assert groups == set(FLOW_CALLBACKS)


def test_gift_renewal_by_code_completes_once_and_survives_restart(
    engine, setup, data, phase2_owner, bootstrap_config, fsm_storage, no_provider_io
):
    raw, _ = _code(engine, phase2_owner, data)
    domain = BotDomain(engine, bootstrap_config)

    async def scenario() -> None:
        h = Harness(engine, domain)
        await h.press(PAYER, "giftcode:start")
        sent = await h.text(PAYER, raw)
        assert "تمدید هدیه" in h.last_text()
        # The typed code is a one-time secret: deleted once it was accepted (P5-U13).
        deleted = h.session.named("DeleteMessage")
        assert any(c.params["message_id"] == sent.message_id for c in deleted)
        # Old code: the middleware cleared GiftRenewal here and this press hit the fallback.
        await h.press(PAYER, "giftcode:plans")
        assert "پلن تمدید هدیه" in h.last_text(), h.answers()
        plan = _button(h, "giftcode-plan:")
        await h.restart()  # P5-X04: the selected code survives a bot restart
        await h.press(PAYER, plan)
        buy = _button(h, "giftcode-buy:")
        await h.press(PAYER, buy)
        # #51: no usable balance, so the order goes straight to card-to-card.
        assert "پرداخت کارت‌به‌کارت" in h.last_text()
        assert _orders(engine, data) == 1
        await h.press(PAYER, buy)  # double tap / redelivery: the same intent, no new order
        assert _orders(engine, data) == 1
        # The flow ended; an old plan button cannot reopen it or create anything.
        await h.press(PAYER, plan)
        assert _orders(engine, data) == 1
        assert h.answers()[-1].get("show_alert") is True

    asyncio.run(scenario())
    with Session(engine) as s:
        code = s.scalar(select(RenewalCode))
        # Issue #95 (spec §6.5): the unpaid order names the code but does not consume it;
        # only its settlement does (test_renewal_codes.py).
        assert code is not None and code.bound_order_id is None


def test_cancel_words_and_commands_leave_any_input_step(
    engine, data, phase2_owner, bootstrap_config, fsm_storage
):
    raw, sub_id = _code(engine, phase2_owner, data)
    domain = BotDomain(engine, bootstrap_config)

    async def state_of(h: Harness, telegram_id: int) -> str | None:
        from aiogram.fsm.storage.base import StorageKey

        key = StorageKey(bot_id=h.bot.id, chat_id=telegram_id, user_id=telegram_id)
        return await h.storage.get_state(key)

    async def scenario() -> None:
        h = Harness(engine, domain)
        for word in ("/cancel", "لغو", "انصراف", " Cancel "):
            await h.press(PAYER, "giftcode:start")
            assert await state_of(h, PAYER) == "GiftRenewal:code"
            await h.text(PAYER, word)
            assert await state_of(h, PAYER) is None, word
            assert "عملیات لغو شد" in h.last_text()
            assert "nav:home" in h.buttons()
        # The cancelled prompt never consumes a later message as its answer.
        await h.text(PAYER, raw)
        assert "منقضی" in h.last_text() and "تمدید هدیه" not in h.last_text()
        assert _orders(engine, data) == 0
        # Another command closes the step instead of being read as a code.
        await h.press(PAYER, "giftcode:start")
        await h.text(PAYER, "/help")
        assert await state_of(h, PAYER) is None
        assert "مرحلهٔ قبلی بسته شد" in h.last_text()
        # Without an active step /cancel says so instead of pretending to cancel.
        await h.text(PAYER, "/cancel")
        assert "کاری در جریان نیست" in h.last_text()
        # A menu button leaves the rename step (it is not one of the step's own buttons).
        await h.press(OWNER, f"label:{pack_uuid(sub_id)}")
        assert await state_of(h, OWNER) == "RenameService:waiting_label"
        await h.press(OWNER, "menu:services")
        assert await state_of(h, OWNER) is None

    asyncio.run(scenario())


def test_conversation_state_is_isolated_per_user_and_expires(
    engine, data, phase2_owner, bootstrap_config, fsm_storage
):
    import redis

    domain = BotDomain(engine, bootstrap_config)

    async def scenario() -> None:
        h = Harness(engine, domain)
        await h.press(PAYER, "giftcode:start")
        # The other customer's text is not taken as the payer's code.
        await h.text(OWNER, "FX-NOT-A-CODE")
        assert "منقضی" in h.last_text()

    asyncio.run(scenario())
    client = redis.Redis.from_url(fsm_storage)
    keys = [key.decode() for key in client.scan_iter("flexvpn:fsm:v1:*")]
    assert keys and all(re.fullmatch(r"flexvpn:fsm:v1:42:111:111:(state|data)", k) for k in keys)
    assert all(0 < client.ttl(key) <= 6 * 3600 for key in keys)
    client.close()


def test_gift_code_of_a_legacy_service_says_buy_a_new_plan(
    engine, setup, data, phase2_owner, bootstrap_config, fsm_storage, no_provider_io, monkeypatch
):
    """Issue #78: once the service's panel was replaced, the payer of an earlier code gets the
    legacy message with «خرید سرویس», not "invalid code" and never the old panel's plans.
    (The real cutover is in `test_issue78_providers.py`.)"""
    from flexvpn import orders

    raw, _ = _code(engine, phase2_owner, data)
    monkeypatch.setattr(orders, "renewal_closed", lambda session, subscription_id: True)
    domain = BotDomain(engine, bootstrap_config)

    async def scenario() -> None:
        h = Harness(engine, domain)
        await h.press(PAYER, "giftcode:start")
        await h.text(PAYER, raw)
        assert "پلن فعلی دیگر قابل تمدید نیست" in h.last_text()
        assert "menu:buy" in h.buttons()
        assert not any(value.startswith("giftcode") for value in h.buttons())
        await h.press(PAYER, "giftcode:plans")  # the code was not taken: no plans step
        assert "پلن تمدید هدیه" not in h.last_text()

    asyncio.run(scenario())
    assert _orders(engine, data) == 0


def test_redis_outage_fails_safe(engine, data, phase2_owner, bootstrap_config, monkeypatch):
    """Unreachable Redis: navigation still works, starting a step gives a visible error."""
    from bot_harness import Harness as H

    from flexvpn.telegram_bot import fsm

    domain = BotDomain(engine, bootstrap_config)

    async def scenario() -> None:
        h = H(engine, domain, storage=fsm.redis_storage("redis://127.0.0.1:1/0"))
        await h.press(PAYER, "menu:services")
        assert "سرویس‌های من" in h.last_text()
        await h.press(PAYER, "giftcode:start")
        assert h.answers()[-1] == {
            "callback_query_id": h.answers()[-1]["callback_query_id"],
            "text": "خطای موقتی رخ داد؛ کمی بعد دوباره تلاش کنید.",
            "show_alert": True,
        }
        await h.text(PAYER, "some text")
        assert "برای ادامه از دکمه‌های ربات" in h.last_text()

    asyncio.run(scenario())


def test_trial_double_tap_shows_the_existing_request_not_unavailable(
    engine, phase2_owner, bootstrap_config, fsm_storage
):
    """P5-X05 (customer UI): two taps, one grant, the second tap reads «قبلاً ثبت شده»."""
    from test_test_offers import foundation as _foundation

    from flexvpn.models import TestGrant

    user, _, offers = _foundation.__wrapped__(engine, phase2_owner)
    domain = BotDomain(engine, bootstrap_config)

    async def scenario() -> None:
        h = Harness(engine, domain)
        data = f"test-claim:{pack_uuid(offers[0])}"
        await asyncio.gather(h.press(100000009, data), h.press(100000009, data, message_id=901))
        await h.press(100000009, data, message_id=902)
        texts = [
            c.params["text"]
            for c in h.session.calls
            if c.method in ("EditMessageText", "SendMessage")
        ]
        assert sum("درخواست تست ثبت شد" in text for text in texts) == 1
        assert sum("درخواست تست قبلاً ثبت شده" in text for text in texts) == 2
        assert not any("در دسترس نیست" in (a.get("text") or "") for a in h.answers())

    asyncio.run(scenario())
    with Session(engine) as s:
        grants = s.scalars(select(TestGrant).where(TestGrant.user_id == user)).all()
        assert len(grants) == 1
