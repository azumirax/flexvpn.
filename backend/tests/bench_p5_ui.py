"""Opt-in P5 Part 2 UI latency benchmark (synthetic data; not collected by default).

Run: FLEXVPN_BENCH=1 TEST_DATABASE_URL=... uv run pytest -q -s tests/bench_p5_ui.py

Real middleware chain, real PostgreSQL, fake Telegram with BENCH_RTT seconds per Bot API call
and BENCH_PROVIDER_RTT for the (mocked) PasarGuard link read. One customer presses each button
sequentially BENCH_ROUNDS times. For every press it records when the callback was
acknowledged and when the first screen-changing call completed, plus process CPU. "cold"
clears the bot's in-process image caches before each press (as when traffic changed since the
last render); "warm" keeps them. Runs unchanged on main for same-machine before/after.
"""

import asyncio
import os
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from aiogram.types import CallbackQuery, Chat, Message
from aiogram.types import User as TelegramUser
from pydantic import SecretStr
from sqlalchemy.orm import Session
from test_phase4a_bot import phase_data  # noqa: F401
from test_promotions_controls import channel_config

from flexvpn import customer_controls as controls
from flexvpn.service_lifecycle import ServiceLinks
from flexvpn.telegram_bot.callbacks import pack_uuid
from flexvpn.telegram_bot.media_cache import photos
from flexvpn.telegram_bot.middleware import MaintenanceMiddleware, TrustedIdentityMiddleware
from flexvpn.telegram_bot.routers import services, start

pytestmark = pytest.mark.skipif(
    os.environ.get("FLEXVPN_BENCH") != "1", reason="Set FLEXVPN_BENCH=1 to run the benchmark"
)
RTT = float(os.environ.get("BENCH_RTT", "0"))
PROVIDER_RTT = float(os.environ.get("BENCH_PROVIDER_RTT", "0"))
ROUNDS = int(os.environ.get("BENCH_ROUNDS", "40"))
VISIBLE = {"editMessageText", "editMessageMedia", "sendMessage", "sendPhoto"}


class Fake:
    def __init__(self) -> None:
        self.began = 0.0
        self.ack: float | None = None
        self.visible: float | None = None
        self.calls: list[str] = []

    async def call(self, name: str, result: object = True) -> object:
        self.calls.append(name)
        await asyncio.sleep(RTT)
        at = time.perf_counter() - self.began
        if name == "answerCallbackQuery" and self.ack is None:
            self.ack = at
        if name in VISIBLE and self.visible is None:
            self.visible = at
        return result


def _message(fake: Fake, *, photo: bool, message_id: int) -> MagicMock:
    message = MagicMock(spec=Message)
    message.photo = [SimpleNamespace(file_id=f"file-{message_id}")] if photo else None
    message.chat = SimpleNamespace(id=730000001)
    message.message_id = message_id

    def sent(photo: bool) -> MagicMock:
        return _message(fake, photo=photo, message_id=message_id + 1)

    async def edit_media(*_a, **_k):
        return await fake.call("editMessageMedia", sent(True))

    async def edit_text(*_a, **_k):
        return await fake.call("editMessageText", sent(False))

    async def answer(*_a, **_k):
        return await fake.call("sendMessage", sent(False))

    async def answer_photo(*_a, **_k):
        return await fake.call("sendPhoto", sent(True))

    async def delete(*_a, **_k):
        return await fake.call("deleteMessage")

    async def edit_reply_markup(*_a, **_k):
        return await fake.call("editMessageReplyMarkup")

    message.edit_media, message.edit_text, message.answer = edit_media, edit_text, answer
    message.answer_photo, message.delete = answer_photo, delete
    message.edit_reply_markup = edit_reply_markup
    return message


def _pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))] * 1000


def test_p5_ui_benchmark(phase_data, engine, phase2_owner, monkeypatch):  # noqa: F811
    with Session(engine) as s, s.begin():
        controls.save_configuration(s, phase2_owner.principal, key="bench", data=channel_config())
    domain = phase_data.domain

    async def link(*_a, **_k):
        await asyncio.sleep(PROVIDER_RTT)
        return ServiceLinks(SecretStr("https://panel.invalid/sub/bench-only-token"))

    monkeypatch.setattr(domain, "access_link", link)
    fake = Fake()
    bot = MagicMock()

    async def get_chat_member(**_kwargs):
        return await fake.call("getChatMember", SimpleNamespace(status="member"))

    bot.get_chat_member = get_chat_member
    chain = [TrustedIdentityMiddleware(engine), MaintenanceMiddleware()]
    try:
        from flexvpn.telegram_bot.presentation import PresentationMiddleware

        chain.insert(1, PresentationMiddleware(engine))
    except ImportError:
        pass
    service = pack_uuid(phase_data.first_service)
    with Session(engine) as s:
        from flexvpn.models import TelegramIdentity

        telegram_id = s.query(TelegramIdentity).filter_by(user_id=phase_data.actor.user_id).one()
        telegram_id = telegram_id.telegram_id
    steps = {
        "home": ("nav:home", lambda e, d: start.home(e, bot, d["customer"], d["bot_domain"])),
        "service_detail": (
            f"svc:{service}",
            lambda e, d: services.service_detail(e, d["customer"], d["bot_domain"]),
        ),
        "qr": (
            f"svc-qr:{service}",
            lambda e, d: services.service_qr(e, bot, d["customer"], d["bot_domain"]),
        ),
    }

    async def press(step: str, index: int, cold: bool) -> tuple[float | None, float | None, float]:
        data_value, handler = steps[step]
        callback = MagicMock(spec=CallbackQuery)
        callback.id = f"{step}-{index}-{cold}"
        callback.message = _message(fake, photo=step == "home", message_id=1000 + index * 10)
        callback.data = data_value

        async def answer(*_a, **_k):
            return await fake.call("answerCallbackQuery")

        callback.answer = answer
        data = {
            "event_from_user": TelegramUser(id=telegram_id, is_bot=False, first_name="b"),
            "event_chat": Chat(id=telegram_id, type="private"),
            "bot_domain": domain,
        }

        async def through(position: int, e, d):
            if position == len(chain):
                return await handler(e, d)
            return await chain[position](lambda e2, d2: through(position + 1, e2, d2), e, d)

        if cold:
            photos.clear()
        fake.ack = fake.visible = None
        cpu = time.process_time()
        fake.began = time.perf_counter()
        await through(0, callback, data)
        from flexvpn.telegram_bot import ui

        await ui.settle()
        return fake.ack, fake.visible, time.process_time() - cpu

    async def run() -> dict[tuple[str, bool], list[tuple[float | None, float | None, float]]]:
        from concurrent.futures import ThreadPoolExecutor

        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=16))
        for step in steps:  # warm imports, pools and fonts
            await press(step, 0, False)
        results = {}
        for step in steps:
            for cold in (True, False):
                results[(step, cold)] = [await press(step, i, cold) for i in range(1, ROUNDS + 1)]
        return results

    results = asyncio.run(run())
    print(f"\nBENCH-P5-UI rounds={ROUNDS} telegram_rtt={RTT}s provider_rtt={PROVIDER_RTT}s")
    for (step, cold), rows in results.items():
        acks = [row[0] for row in rows if row[0] is not None]
        visible = [row[1] for row in rows if row[1] is not None]
        cpu = sum(row[2] for row in rows) / len(rows) * 1000
        ack = f"ack p50={_pct(acks, 0.5):.0f} p95={_pct(acks, 0.95):.0f}" if acks else "ack none"
        shown = (
            f"visible p50={_pct(visible, 0.5):.0f} p95={_pct(visible, 0.95):.0f} "
            f"p99={_pct(visible, 0.99):.0f}"
            if visible
            else "visible none"
        )
        print(
            f"  {step:<15} {'cold' if cold else 'warm'} n={len(rows)} {ack}ms "
            f"{shown}ms cpu={cpu:.1f}ms"
        )
