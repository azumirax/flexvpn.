"""Opt-in P1 navigation benchmark (not collected by default; synthetic data only).

Run: FLEXVPN_BENCH=1 uv run pytest -q -s tests/bench_p1_navigation.py

Drives the real middleware chain and Home handler for N distinct users pressing the Home
button concurrently. Telegram is replaced by an in-process fake whose every API call takes
BENCH_RTT seconds (default 0 = internal processing only). Results are per-press wall-clock
latency percentiles, process CPU and Telegram call counts; they are local measurements, not
production or 200-user capacity evidence.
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
from flexvpn.telegram_bot.routers import start

pytestmark = pytest.mark.skipif(
    os.environ.get("FLEXVPN_BENCH") != "1", reason="Set FLEXVPN_BENCH=1 to run the benchmark"
)
RTT = float(os.environ.get("BENCH_RTT", "0"))
USERS = int(os.environ.get("BENCH_USERS", "20"))
ROUNDS = int(os.environ.get("BENCH_ROUNDS", "5"))


class FakeTelegram:
    def __init__(self) -> None:
        self.calls: dict[str, int] = {}

    async def call(self, name: str, result: object = True) -> object:
        self.calls[name] = self.calls.get(name, 0) + 1
        await asyncio.sleep(RTT)
        return result


def _press(fake: FakeTelegram, telegram_id: int) -> tuple[CallbackQuery, dict]:
    sent = MagicMock(spec=Message)
    sent.photo = [SimpleNamespace(file_id=f"file-{telegram_id}")]
    message = MagicMock(spec=Message)
    message.photo = [SimpleNamespace(file_id="old")]

    async def edit_media(*_args, **_kwargs):
        return await fake.call("editMessageMedia", sent)

    async def answer(*_args, **_kwargs):
        return await fake.call("answerCallbackQuery")

    message.edit_media = edit_media
    callback = MagicMock(spec=CallbackQuery)
    callback.message = message
    callback.data = "nav:home"
    callback.answer = answer
    user = TelegramUser(id=telegram_id, is_bot=False, first_name="b", username=f"b{telegram_id}")
    return callback, {"event_from_user": user, "event_chat": Chat(id=telegram_id, type="private")}


def test_home_navigation_benchmark(phase_data, engine, phase2_owner):  # noqa: F811
    ids = [710000000 + index for index in range(USERS)]
    with Session(engine) as s, s.begin():
        for telegram_id in ids:
            link_telegram_identity(s, telegram_id=telegram_id, username=f"b{telegram_id}")
        controls.save_configuration(s, phase2_owner.principal, key="bench", data=channel_config())
    fake = FakeTelegram()
    bot = MagicMock()

    async def get_chat_member(**_kwargs):
        return await fake.call("getChatMember", SimpleNamespace(status="member"))

    bot.get_chat_member = get_chat_member
    identity = TrustedIdentityMiddleware(engine)
    maintenance = MaintenanceMiddleware()

    async def handler(event, data):
        return await start.home(event, bot, data["customer"], data["bot_domain"])

    async def one(telegram_id: int) -> float:
        callback, data = _press(fake, telegram_id)
        data["bot_domain"] = phase_data.domain
        began = time.perf_counter()
        await identity(lambda e, d: maintenance(handler, e, d), callback, data)
        return time.perf_counter() - began

    async def run() -> tuple[list[float], float, list[float]]:
        loop = asyncio.get_running_loop()
        from concurrent.futures import ThreadPoolExecutor

        loop.set_default_executor(ThreadPoolExecutor(max_workers=16))
        for telegram_id in ids:  # warm-up: first observation, label/membership rows
            await one(telegram_id)
        fake.calls.clear()
        lags: list[float] = []

        async def ticker() -> None:
            # Event-loop lag: how late a 10ms sleep wakes up while presses are processed.
            while True:
                began = time.perf_counter()
                await asyncio.sleep(0.01)
                lags.append(time.perf_counter() - began - 0.01)

        probe = asyncio.create_task(ticker())
        latencies: list[float] = []
        cpu = time.process_time()
        for _ in range(ROUNDS):
            latencies += await asyncio.gather(*(one(telegram_id) for telegram_id in ids))
        cpu = time.process_time() - cpu
        probe.cancel()
        return latencies, cpu, sorted(lags)

    measured, cpu, lags = asyncio.run(run())
    latencies = sorted(measured)
    presses = USERS * ROUNDS

    def pct(value: float) -> float:
        return latencies[min(len(latencies) - 1, int(value * len(latencies)))] * 1000

    print(
        f"\nBENCH users={USERS} rounds={ROUNDS} rtt={RTT}s presses={presses} "
        f"p50={pct(0.5):.0f}ms p95={pct(0.95):.0f}ms max={latencies[-1] * 1000:.0f}ms "
        f"mean={statistics.mean(latencies) * 1000:.0f}ms "
        f"cpu_per_press={cpu / presses * 1000:.1f}ms "
        f"loop_lag_p99={lags[int(0.99 * (len(lags) - 1))] * 1000:.0f}ms "
        f"loop_lag_max={lags[-1] * 1000:.0f}ms "
        f"telegram_calls_per_press="
        + ", ".join(f"{k}:{v / presses:.2f}" for k, v in sorted(fake.calls.items()))
    )
