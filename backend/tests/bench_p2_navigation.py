"""Opt-in P2 navigation benchmark (not collected by default; synthetic data only).

Run: FLEXVPN_BENCH=1 uv run pytest -q -s tests/bench_p2_navigation.py

Same method as bench_p1_navigation (real middleware chain, fake Telegram with BENCH_RTT per
call), over the transitions P2 changed: Home photo -> Account text -> Home photo -> Services
text. Prints per-step latency percentiles, CPU per press and Telegram calls per press. It also
runs unchanged on main (the presentation middleware is optional), for same-machine comparison.
"""

import asyncio
import os
import statistics
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from aiogram.types import CallbackQuery, Chat, Message
from aiogram.types import User as TelegramUser
from sqlalchemy.orm import Session
from test_phase4a_bot import phase_data  # noqa: F401
from test_promotions_controls import channel_config

from flexvpn import customer_controls as controls
from flexvpn.identity import link_telegram_identity
from flexvpn.telegram_bot.middleware import MaintenanceMiddleware, TrustedIdentityMiddleware
from flexvpn.telegram_bot.routers import customer, services, start

pytestmark = pytest.mark.skipif(
    os.environ.get("FLEXVPN_BENCH") != "1", reason="Set FLEXVPN_BENCH=1 to run the benchmark"
)
RTT = float(os.environ.get("BENCH_RTT", "0"))
USERS = int(os.environ.get("BENCH_USERS", "20"))
ROUNDS = int(os.environ.get("BENCH_ROUNDS", "5"))
STEPS = ("home", "account", "home_again", "services")


class FakeTelegram:
    def __init__(self) -> None:
        self.calls: dict[str, int] = {}

    async def call(self, name: str, result: object = True) -> object:
        self.calls[name] = self.calls.get(name, 0) + 1
        await asyncio.sleep(RTT)
        return result


class Chat_:
    """One chat's current screen: a photo (Home) or text message, as Telegram would hold it."""

    def __init__(self, fake: FakeTelegram, telegram_id: int) -> None:
        self.fake, self.telegram_id, self.next_id = fake, telegram_id, 100
        self.current = self._message(photo=True)

    def _message(self, *, photo: bool) -> MagicMock:
        self.next_id += 1
        message = MagicMock(spec=Message)
        message.photo = [SimpleNamespace(file_id=f"f{self.telegram_id}")] if photo else None
        message.chat = SimpleNamespace(id=self.telegram_id)
        message.message_id = self.next_id
        chat = self

        async def edit_media(*_args, **_kwargs):
            chat.current = chat._message(photo=True)
            return await chat.fake.call("editMessageMedia", chat.current)

        async def edit_caption(*_args, **_kwargs):  # main's photo -> text path
            return await chat.fake.call("editMessageCaption", message)

        async def edit_text(*_args, **_kwargs):
            return await chat.fake.call("editMessageText", message)

        async def answer(*_args, **_kwargs):
            chat.current = chat._message(photo=False)
            return await chat.fake.call("sendMessage", chat.current)

        async def answer_photo(*_args, **_kwargs):
            chat.current = chat._message(photo=True)
            return await chat.fake.call("sendPhoto", chat.current)

        async def delete(*_args, **_kwargs):
            return await chat.fake.call("deleteMessage")

        message.edit_media, message.edit_caption, message.edit_text = (
            edit_media,
            edit_caption,
            edit_text,
        )
        message.answer, message.answer_photo, message.delete = answer, answer_photo, delete
        return message

    def press(self, data: str) -> tuple[CallbackQuery, dict]:
        callback = MagicMock(spec=CallbackQuery)
        callback.id = f"{self.telegram_id}-{time.perf_counter_ns()}"
        callback.message = self.current
        callback.data = data

        async def answer(*_args, **_kwargs):
            return await self.fake.call("answerCallbackQuery")

        callback.answer = answer
        user = TelegramUser(
            id=self.telegram_id, is_bot=False, first_name="b", username=f"b{self.telegram_id}"
        )
        chat = Chat(id=self.telegram_id, type="private")
        return callback, {"event_from_user": user, "event_chat": chat}


def test_p2_navigation_benchmark(phase_data, engine, phase2_owner):  # noqa: F811
    ids = [720000000 + index for index in range(USERS)]
    with Session(engine) as s, s.begin():
        for telegram_id in ids:
            link_telegram_identity(s, telegram_id=telegram_id, username=f"b{telegram_id}")
        controls.save_configuration(s, phase2_owner.principal, key="bench", data=channel_config())
    fake = FakeTelegram()
    bot = MagicMock()

    async def get_chat_member(**_kwargs):
        return await fake.call("getChatMember", SimpleNamespace(status="member"))

    bot.get_chat_member = get_chat_member
    chain = [TrustedIdentityMiddleware(engine), MaintenanceMiddleware()]
    try:
        from flexvpn.telegram_bot.presentation import PresentationMiddleware

        chain.insert(1, PresentationMiddleware(engine))
    except ImportError:  # main before P2
        pass

    handlers = {
        "home": lambda e, d: start.home(e, bot, d["customer"], d["bot_domain"]),
        "account": lambda e, d: customer.account_screen(e, d["customer"], d["bot_domain"]),
        "home_again": lambda e, d: start.home(e, bot, d["customer"], d["bot_domain"]),
        "services": lambda e, d: services.services_list(e, d["customer"], d["bot_domain"]),
    }
    data_of = {"home": "nav:home", "account": "menu:account", "home_again": "nav:home"}

    async def through(step: str, event, data):
        async def run(index: int, e, d):
            if index == len(chain):
                return await handlers[step](e, d)
            return await chain[index](lambda e2, d2: run(index + 1, e2, d2), e, d)

        return await run(0, event, data)

    chats = {telegram_id: Chat_(fake, telegram_id) for telegram_id in ids}

    async def one(telegram_id: int, step: str) -> float:
        callback, data = chats[telegram_id].press(data_of.get(step, "menu:services"))
        data["bot_domain"] = phase_data.domain
        began = time.perf_counter()
        await through(step, callback, data)
        return time.perf_counter() - began

    async def run() -> tuple[dict[str, list[float]], dict[str, float], dict[str, dict[str, int]]]:
        from concurrent.futures import ThreadPoolExecutor

        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=16))
        for telegram_id in ids:  # warm-up
            for step in STEPS:
                await one(telegram_id, step)
        latencies: dict[str, list[float]] = {step: [] for step in STEPS}
        cpu: dict[str, float] = dict.fromkeys(STEPS, 0.0)
        calls: dict[str, dict[str, int]] = {}
        for _ in range(ROUNDS):
            for step in STEPS:
                before, began = dict(fake.calls), time.process_time()
                latencies[step] += await asyncio.gather(*(one(t, step) for t in ids))
                cpu[step] += time.process_time() - began
                step_calls = calls.setdefault(step, {})
                for name, count in fake.calls.items():
                    step_calls[name] = step_calls.get(name, 0) + count - before.get(name, 0)
        return latencies, cpu, calls

    latencies, cpu, calls = asyncio.run(run())
    presses = USERS * ROUNDS
    print(f"\nBENCH-P2 users={USERS} rounds={ROUNDS} rtt={RTT}s")
    for step in STEPS:
        values = sorted(latencies[step])
        p50 = values[len(values) // 2] * 1000
        p95 = values[min(len(values) - 1, int(0.95 * len(values)))] * 1000
        per_press = ", ".join(f"{k}:{v / presses:.2f}" for k, v in sorted(calls[step].items()))
        print(
            f"  {step:<10} p50={p50:.0f}ms p95={p95:.0f}ms "
            f"mean={statistics.mean(values) * 1000:.0f}ms "
            f"cpu_per_press={cpu[step] / presses * 1000:.1f}ms calls_per_press={per_press}"
        )
