"""Mock Telegram Bot API, simulated customers and resource sampling for the bench stack.

One asyncio process (pin it to a CPU the stack does not use, e.g. `taskset -c 3`):
- serves the Bot API methods the bot calls (getUpdates long polling, send/edit/answer/...)
  on :18081 and never contacts Telegram;
- runs N closed-loop customers: each sends /start once, then repeatedly picks an action
  (catalog, plans, services, wallet, orders, account, payment Mini App), waits for the bot's
  first visible reply (or the Mini App's HTTP responses), thinks THINK_MIN..THINK_MAX seconds
  and goes on; or, with --rates, an open-loop arrival process (Poisson, R requests per second
  over a pool of idle customers) that does not slow down when the bot does;
- latency runs from the moment the update is queued for getUpdates (what a customer waits),
  and the time it waited before the bot fetched it is reported separately as queue_wait;
  a reply that arrives for an update that timed out or was not fetched yet is counted as late
  and never completes a later request;
- a request belongs to the window it started in: requests begun during the measurement are
  waited for (up to --timeout) after it ends, and requests begun during warm-up are not counted;
- samples every container of the compose project from cgroup v1 files (CPU ns, memory) once
  per second, and reports per phase CPU-seconds, mean/peak CPU, mean/peak memory per
  container, requests per second, latency percentiles and failures.

Usage: loadgen.py --users 1,10,50 --warmup 20 --measure 60 --repeat 3 --out results.json
Synthetic data only; the Telegram ids and checkout tokens come from the seed (users.json).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import itertools
import json
import random
import re
import statistics
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from aiohttp import ClientSession, ClientTimeout, web

BOT = {"id": 42, "is_bot": True, "first_name": "Shop", "username": "shop_bench_bot"}
VISIBLE = {
    "sendmessage",
    "sendphoto",
    "editmessagetext",
    "editmessagemedia",
    "editmessagecaption",
    "sendrichmessage",
    "senddocument",
}
# Read-only navigation the customers perform (everything else is never pressed).
HOME_ACTIONS = [
    ("menu:buy", 25),
    ("menu:services", 20),
    ("menu:wallet", 15),
    ("menu:history", 15),
    ("menu:more", 10),
    ("miniapp", 10),
    ("home", 5),
]
# Second-level presses: catalog categories/plans, a service's page, the account screen.
DEEPER = re.compile(r"^(cat|plan|svc|svcs|oh|oh-o|wallet:hist|menu:account)(:|$)")
NEVER = re.compile(
    r"(confirm|pay|delete|remove|cancel|test|topup|gift|renew|admin|emoji|support|rename"
    r"|receipt|claim|transfer|refund|referral|svc-)"
)


@dataclass
class Chat:
    message_id: int = 0
    markup: list[str] = field(default_factory=list)
    photo: bool = False
    waiter: asyncio.Future[float] | None = None
    waiting_for: int = 0  # the update the waiter answers
    timed_out: bool = False  # the last request of this chat got no reply in time


class MockTelegram:
    def __init__(self) -> None:
        self.updates: list[dict[str, Any]] = []
        self.new = asyncio.Event()
        self.ids = itertools.count(1)
        self.messages = itertools.count(10_000)
        self.chats: dict[int, Chat] = {}
        self.calls: dict[str, int] = {}
        self.offered: dict[int, float] = {}
        self.queued: dict[int, float] = {}
        self.callbacks: dict[str, int] = {}
        self.late = 0  # replies for a timed-out update, or before the current one was fetched
        self.extra = 0  # further messages of an update whose first reply already counted

    def chat(self, chat_id: int) -> Chat:
        return self.chats.setdefault(chat_id, Chat())

    def push(self, update: dict[str, Any]) -> None:
        update["update_id"] = next(self.ids)
        self.queued[update["update_id"]] = time.perf_counter()
        self.updates.append(update)
        self.new.set()

    async def handle(self, request: web.Request) -> web.Response:
        method = request.match_info["method"].lower()
        self.calls[method] = self.calls.get(method, 0) + 1
        if request.content_type == "application/json":
            params: dict[str, Any] = await request.json()
        else:
            form = await request.post()
            params = {k: v for k, v in form.items() if isinstance(v, str)}
        if method == "getupdates":
            return self.ok(await self.get_updates(params))
        if method == "getme":
            return self.ok(BOT)
        if method == "getchatmember":
            user_id = int(params.get("user_id", 0))
            return self.ok(
                {"status": "member", "user": {"id": user_id, "is_bot": False, "first_name": "c"}}
            )
        if method in VISIBLE or method.startswith("edit"):
            return self.ok(self.visible(method, params))
        return self.ok(True)

    @staticmethod
    def ok(result: Any) -> web.Response:
        return web.json_response({"ok": True, "result": result})

    async def get_updates(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        offset = int(params.get("offset") or 0)
        self.updates = [u for u in self.updates if u["update_id"] >= offset]
        if not self.updates:
            self.new.clear()
            try:
                await asyncio.wait_for(
                    self.new.wait(), timeout=min(float(params.get("timeout") or 0), 25)
                )
            except TimeoutError:
                return []
        batch = self.updates[:100]
        now = time.perf_counter()
        for update in batch:
            self.offered.setdefault(update["update_id"], now)
        return batch

    def visible(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        chat_id = int(params.get("chat_id") or 0)
        chat = self.chat(chat_id)
        markup = params.get("reply_markup")
        if isinstance(markup, str):
            try:
                markup = json.loads(markup)
            except ValueError:
                markup = None
        photo = method in ("sendphoto", "editmessagemedia") or (
            method.startswith("edit") and chat.photo and method != "editmessagetext"
        )
        message_id = int(params.get("message_id") or 0) or next(self.messages)
        if method.startswith("send"):
            chat.message_id = message_id
            chat.photo = photo
        elif method in ("editmessagetext", "editmessagemedia"):
            chat.photo = photo
        if isinstance(markup, dict) and "inline_keyboard" in markup:
            chat.markup = [
                b.get("callback_data", "") for row in markup["inline_keyboard"] for b in row
            ]
            for data in chat.markup:
                key = re.sub(r"[A-Za-z0-9_-]{16,}", "<id>", data)
                self.callbacks[key] = self.callbacks.get(key, 0) + 1
        waiter = chat.waiter
        if waiter is not None and not waiter.done() and chat.waiting_for in self.offered:
            waiter.set_result(time.perf_counter())
        elif waiter is not None or chat.timed_out:
            # an answer to an update that timed out (or to an earlier one, before the bot even
            # fetched the current update) must not complete the request now waiting
            self.late += 1
        else:
            self.extra += 1  # e.g. /start's second message, after its first one counted
        message: dict[str, Any] = {
            "message_id": message_id,
            "date": int(time.time()),
            "chat": {"id": chat_id, "type": "private", "first_name": "c"},
            "from": BOT,
        }
        if photo:
            message["photo"] = [
                {
                    "file_id": f"ph-{message_id}",
                    "file_unique_id": f"u{message_id}",
                    "width": 1,
                    "height": 1,
                }
            ]
            message["caption"] = str(params.get("caption") or "")
        else:
            message["text"] = str(params.get("text") or "screen")
        return message


@dataclass
class Stats:
    latencies: dict[str, list[float]] = field(default_factory=dict)
    failures: dict[str, int] = field(default_factory=dict)
    queue_waits: list[float] = field(default_factory=list)
    in_flight: int = 0  # counted requests that have not finished yet
    skipped: int = 0  # open-loop arrivals that found no idle customer

    def ok(self, action: str, seconds: float) -> None:
        self.latencies.setdefault(action, []).append(seconds)

    def fail(self, action: str) -> None:
        self.failures[action] = self.failures.get(action, 0) + 1


class Customer:
    def __init__(
        self, tg: MockTelegram, telegram_id: int, token: str | None, args: Any, http: ClientSession
    ) -> None:
        self.tg = tg
        self.id = telegram_id
        self.token = token
        self.args = args
        self.http = http
        self.rng = random.Random(telegram_id)
        self.chat = tg.chat(telegram_id)
        self.busy = False
        self.started = False
        self.queue_wait: float | None = None
        self.user = {
            "id": telegram_id,
            "is_bot": False,
            "first_name": "کاربر",
            "username": f"u{telegram_id}",
            "language_code": "fa",
        }

    async def _await_reply(self, update: dict[str, Any]) -> float | None:
        loop = asyncio.get_running_loop()
        waiter: asyncio.Future[float] = loop.create_future()
        self.chat.waiter = waiter
        self.tg.push(update)
        uid = update["update_id"]
        self.chat.waiting_for = uid
        self.chat.timed_out = False
        self.queue_wait = None
        try:
            done = await asyncio.wait_for(waiter, timeout=self.args.timeout)
        except TimeoutError:
            self.chat.timed_out = True
            return None
        finally:
            self.chat.waiter = None
            queued = self.tg.queued.pop(uid, None)
            offered = self.tg.offered.pop(uid, None)
        if queued is None or offered is None:
            return None
        self.queue_wait = offered - queued
        return done - queued

    async def text(self, value: str) -> float | None:
        message = {
            "message_id": next(self.tg.messages),
            "date": int(time.time()),
            "chat": {"id": self.id, "type": "private", "first_name": "c"},
            "from": self.user,
            "text": value,
        }
        if value.startswith("/"):
            message["entities"] = [
                {"type": "bot_command", "offset": 0, "length": len(value.split()[0])}
            ]
        return await self._await_reply({"message": message})

    async def press(self, data: str) -> float | None:
        screen: dict[str, Any] = {
            "message_id": self.chat.message_id or next(self.tg.messages),
            "date": int(time.time()),
            "chat": {"id": self.id, "type": "private", "first_name": "c"},
            "from": BOT,
        }
        if self.chat.photo:
            screen["photo"] = [{"file_id": "ph", "file_unique_id": "u", "width": 1, "height": 1}]
            screen["caption"] = "screen"
        else:
            screen["text"] = "screen"
        query = {
            "id": f"cb-{self.id}-{next(self.tg.ids)}",
            "from": self.user,
            "chat_instance": f"ci{self.id}",
            "message": screen,
            "data": data,
        }
        return await self._await_reply({"callback_query": query})

    async def miniapp(self) -> float | None:
        base = self.args.payment
        values = {
            "auth_date": str(int(time.time())),
            "query_id": f"q-{self.id}-{time.time_ns()}",
            "user": json.dumps(
                {"id": self.id, "first_name": "کاربر", "username": f"u{self.id}"},
                ensure_ascii=False,
                separators=(",", ":"),
            ),
        }
        check = "\n".join(f"{k}={values[k]}" for k in sorted(values))
        secret = hmac.new(b"WebAppData", self.args.bot_token.encode(), hashlib.sha256).digest()
        values["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        started = time.perf_counter()
        host = base.split("://", 1)[1]
        async with self.http.get(f"{base}/?checkout={self.token}") as page:
            await page.read()
            if page.status != 200:
                return None
        async with self.http.post(
            f"{base}/api/session",
            json={"init_data": urlencode(values), "checkout": self.token},
            headers={"Origin": base, "Host": host, "Sec-Fetch-Site": "same-origin"},
        ) as session:
            await session.read()
            cookie = session.headers.get("Set-Cookie", "").split(";", 1)[0]
            if session.status != 200 or not cookie:
                return None
        async with self.http.get(f"{base}/api/checkout", headers={"Cookie": cookie}) as checkout:
            await checkout.read()
            if checkout.status != 200:
                return None
        return time.perf_counter() - started

    def pick_home(self) -> str:
        actions = [(a, w) for a, w in HOME_ACTIONS if a != "miniapp" or self.token]
        return self.rng.choices([a for a, _ in actions], weights=[w for _, w in actions])[0]

    async def request(
        self, action: str, stats_ref: list[Stats], measuring: list[bool], data: str | None = None
    ) -> float | None:
        """One request, counted in the window it starts in (whatever happens meanwhile)."""
        stats, counted = stats_ref[0], measuring[0]
        if counted:
            stats.in_flight += 1
        self.busy = True
        latency: float | None = None
        try:
            if action == "miniapp":
                self.queue_wait = None
                latency = await self.miniapp()
            elif action in ("home", "start"):
                latency = await self.text("/start")
                self.started = True
            elif data is None and action == "back_home":
                latency = await self.text("/start")
            else:
                latency = await self.press(data or action)
        except Exception:  # noqa: BLE001 - a failed HTTP call is a recorded failure
            action, latency = "error", None
        finally:
            self.busy = False
            if counted:
                stats.in_flight -= 1
        record(stats, counted, action, latency, self.queue_wait)
        return latency

    async def step(self, stats_ref: list[Stats], measuring: list[bool]) -> None:
        action = self.pick_home()
        latency = await self.request(action, stats_ref, measuring)
        if latency is None or action in ("miniapp", "home"):
            return
        await self.think()
        deeper = [d for d in self.chat.markup if DEEPER.match(d) and not NEVER.search(d)]
        if deeper and self.rng.random() < 0.6:
            await self.request("deeper", stats_ref, measuring, self.rng.choice(deeper))
            await self.think()
        home = "nav:home" if "nav:home" in self.chat.markup else None
        await self.request("back_home", stats_ref, measuring, home)

    async def once(self, stats_ref: list[Stats], measuring: list[bool]) -> None:
        """Open loop: one action (the first is /start), no thinking, no follow-up."""
        if not self.started:
            await self.request("start", stats_ref, measuring)
            return
        action = self.pick_home()
        if action not in ("miniapp", "home") and self.rng.random() < 0.4:
            deeper = [d for d in self.chat.markup if DEEPER.match(d) and not NEVER.search(d)]
            if deeper:
                await self.request("deeper", stats_ref, measuring, self.rng.choice(deeper))
                return
        await self.request(action, stats_ref, measuring)

    async def think(self) -> None:
        await asyncio.sleep(self.rng.uniform(self.args.think_min, self.args.think_max))

    async def run(self, stop: asyncio.Event, stats_ref: list[Stats], measuring: list[bool]) -> None:
        await asyncio.sleep(self.rng.uniform(0, self.args.think_max))
        await self.request("start", stats_ref, measuring)
        while not stop.is_set():
            await self.think()
            if not stop.is_set():
                await self.step(stats_ref, measuring)


def record(
    stats: Stats,
    measuring: bool,
    action: str,
    latency: float | None,
    queue_wait: float | None = None,
) -> None:
    if not measuring:
        return
    if latency is None:
        stats.fail(action)
    else:
        stats.ok(action, latency)
        if queue_wait is not None:
            stats.queue_waits.append(queue_wait)


class Sampler:
    """cgroup v1 CPU (ns) and memory (usage minus inactive file, like `docker stats`)."""

    def __init__(self, project: str) -> None:
        ids = subprocess.run(
            [
                "docker",
                "ps",
                "-q",
                "--no-trunc",
                "--filter",
                f"label=com.docker.compose.project={project}",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
        self.names: dict[str, str] = {}
        for cid in ids:
            name = subprocess.run(
                [
                    "docker",
                    "inspect",
                    "-f",
                    '{{index .Config.Labels "com.docker.compose.service"}}',
                    cid,
                ],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            self.names[cid] = name
        self.samples: list[dict[str, Any]] = []

    @staticmethod
    def _read(path: str) -> str:
        with open(path) as handle:
            return handle.read()

    def sample(self) -> dict[str, Any]:
        now = time.time()
        row: dict[str, Any] = {"t": now, "cpu": {}, "mem": {}}
        for cid, name in self.names.items():
            try:
                cpu = int(self._read(f"/sys/fs/cgroup/cpuacct/docker/{cid}/cpuacct.usage"))
                usage = int(self._read(f"/sys/fs/cgroup/memory/docker/{cid}/memory.usage_in_bytes"))
                stat = dict(
                    line.split()
                    for line in self._read(
                        f"/sys/fs/cgroup/memory/docker/{cid}/memory.stat"
                    ).splitlines()
                )
                inactive = int(stat.get("total_inactive_file", 0))
            except OSError:
                continue
            row["cpu"][name] = cpu
            row["mem"][name] = max(0, usage - inactive)
        self.samples.append(row)
        return row

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            self.sample()
            await asyncio.sleep(1)


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def summarize(
    samples: list[dict[str, Any]], stats: Stats, seconds: float, cores: int
) -> dict[str, Any]:
    first, last = samples[0], samples[-1]
    span = last["t"] - first["t"]
    per: dict[str, Any] = {}
    for name in last["cpu"]:
        if name not in first["cpu"]:
            continue
        cpu_s = (last["cpu"][name] - first["cpu"][name]) / 1e9
        rates = [
            (b["cpu"][name] - a["cpu"][name]) / 1e9 / (b["t"] - a["t"]) * 100
            for a, b in zip(samples, samples[1:], strict=False)
            if name in a["cpu"] and name in b["cpu"] and b["t"] > a["t"]
        ]
        mems = [s["mem"][name] for s in samples if name in s["mem"]]
        per[name] = {
            "cpu_seconds": round(cpu_s, 3),
            "cpu_mean_pct_of_one_core": round(cpu_s / span * 100, 1),
            "cpu_peak_pct_of_one_core": round(max(rates), 1) if rates else None,
            "mem_mean_mib": round(statistics.mean(mems) / 2**20, 1),
            "mem_peak_mib": round(max(mems) / 2**20, 1),
        }
    totals = [sum(s["cpu"].values()) for s in samples]
    total_rates = [
        (b - a) / 1e9 / (samples[i + 1]["t"] - samples[i]["t"]) * 100
        for i, (a, b) in enumerate(zip(totals, totals[1:], strict=False))
    ]
    mem_totals = [sum(s["mem"].values()) for s in samples]
    all_lat = [x for v in stats.latencies.values() for x in v]
    ok = len(all_lat)
    failed = sum(stats.failures.values())
    total_cpu = (totals[-1] - totals[0]) / 1e9
    return {
        "seconds": round(span, 1),
        "stack_cores": cores,
        "total": {
            "cpu_seconds": round(total_cpu, 3),
            "cpu_mean_pct_of_one_core": round(total_cpu / span * 100, 1),
            "cpu_mean_pct_of_stack": round(total_cpu / span / cores * 100, 1),
            "cpu_peak_pct_of_one_core": round(max(total_rates), 1) if total_rates else None,
            "cpu_ms_per_ok_request": round(total_cpu / ok * 1000, 2) if ok else None,
            "mem_mean_mib": round(statistics.mean(mem_totals) / 2**20, 1),
            "mem_peak_mib": round(max(mem_totals) / 2**20, 1),
        },
        "containers": per,
        "requests_ok": ok,
        "requests_failed": failed,
        "rps": round(ok / seconds, 2),  # requests begun in the window that succeeded
        "latency_ms": {
            "mean": round(statistics.mean(all_lat) * 1000, 1) if all_lat else None,
            "p50": round((percentile(all_lat, 0.50) or 0) * 1000, 1),
            "p95": round((percentile(all_lat, 0.95) or 0) * 1000, 1),
            "p99": round((percentile(all_lat, 0.99) or 0) * 1000, 1),
        },
        "per_action": {
            a: {
                "n": len(v),
                "p50_ms": round((percentile(v, 0.5) or 0) * 1000, 1),
                "p95_ms": round((percentile(v, 0.95) or 0) * 1000, 1),
            }
            for a, v in sorted(stats.latencies.items())
        },
        "queue_wait_ms": {
            "p50": round((percentile(stats.queue_waits, 0.50) or 0) * 1000, 1),
            "p95": round((percentile(stats.queue_waits, 0.95) or 0) * 1000, 1),
            "max": round(max(stats.queue_waits, default=0) * 1000, 1),
        },
        "open_loop_skipped": stats.skipped,
        "failures": stats.failures,
    }


async def prime(customers: list[Customer], concurrency: int = 20) -> None:
    gate = asyncio.Semaphore(concurrency)
    unmeasured: list[Stats] = [Stats()]

    async def one(customer: Customer) -> None:
        async with gate:
            await customer.request("start", unmeasured, [False])

    await asyncio.gather(*(one(c) for c in customers))


async def arrivals(
    customers: list[Customer],
    rate: float,
    stop: asyncio.Event,
    stats_ref: list[Stats],
    measuring: list[bool],
) -> None:
    """Poisson arrivals at `rate`/s, each given to an idle customer (one request per chat at a
    time, like a person); an arrival with no idle customer is counted, never delayed."""
    rng = random.Random(102)
    pending: set[asyncio.Task[None]] = set()
    while not stop.is_set():
        await asyncio.sleep(rng.expovariate(rate))
        idle = [c for c in customers if not c.busy]
        if not idle:
            if measuring[0]:
                stats_ref[0].skipped += 1
            continue
        customer = rng.choice(idle)
        customer.busy = True  # taken now, not when its task first runs
        task = asyncio.create_task(customer.once(stats_ref, measuring))
        pending.add(task)
        task.add_done_callback(pending.discard)
    await asyncio.gather(*pending, return_exceptions=True)


def counters(directory: Path) -> dict[str, Any]:
    total: dict[str, Any] = {}
    for path in directory.glob("*.json"):
        try:
            data = json.loads(path.read_text())
        except ValueError:
            continue
        if not isinstance(data, dict) or "service" not in data:
            continue  # not (yet) a counter file
        service = total.setdefault(
            data["service"], {"brand_guard_cpu_ns": 0, "sql_statements": 0, "counts": {}}
        )
        service["brand_guard_cpu_ns"] += data["brand_guard_cpu_ns"]
        service["sql_statements"] += data["sql_statements"]
        for key, value in data["counts"].items():
            service["counts"][key] = service["counts"].get(key, 0) + value
    return total


def diff_counters(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for service, data in after.items():
        old = before.get(service, {"brand_guard_cpu_ns": 0, "sql_statements": 0, "counts": {}})
        out[service] = {
            "brand_guard_cpu_ms": round(
                (data["brand_guard_cpu_ns"] - old["brand_guard_cpu_ns"]) / 1e6, 1
            ),
            "sql_statements": data["sql_statements"] - old["sql_statements"],
            "counts": {
                k: v - old["counts"].get(k, 0)
                for k, v in sorted(data["counts"].items())
                if v - old["counts"].get(k, 0)
            },
        }
    return out


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", default="1,10,50,100,250,500,1000")
    parser.add_argument(
        "--rates", help="open loop instead: comma-separated arrival rates (requests/s)"
    )
    parser.add_argument("--pool", type=int, default=500, help="open-loop customer pool")
    parser.add_argument("--warmup", type=float, default=20)
    parser.add_argument("--measure", type=float, default=60)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--think-min", type=float, default=1.0)
    parser.add_argument("--think-max", type=float, default=3.0)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--data", required=True, help="seed output (users.json, bootstrap.json)")
    parser.add_argument("--counters", help="directory of the stack's counter files")
    parser.add_argument("--payment", default="http://127.0.0.1:13002")
    parser.add_argument("--project", default="fvbench")
    parser.add_argument("--cores", type=int, default=3)
    parser.add_argument("--port", type=int, default=18081)
    parser.add_argument("--out", required=True)
    parser.add_argument("--serve-only", action="store_true", help="only the mock Bot API")
    args = parser.parse_args()
    data = Path(args.data)
    seeded = json.loads((data / "users.json").read_text())
    args.bot_token = json.loads((data / "bootstrap.json").read_text())["bot_token"]
    tg = MockTelegram()
    app = web.Application(client_max_size=64 * 2**20)
    app.router.add_route("*", "/bot{token}/{method}", tg.handle)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", args.port).start()
    if args.serve_only:
        await asyncio.Event().wait()
    sampler = Sampler(args.project)
    results: dict[str, Any] = {
        "args": {k: v for k, v in vars(args).items() if k != "bot_token"},
        "runs": [],
    }
    ids = sorted(int(k) for k in seeded)
    open_loop = bool(args.rates)
    pool: dict[int, Customer] = {}
    levels = [float(x) for x in (args.rates or args.users).split(",")]
    async with ClientSession(timeout=ClientTimeout(total=args.timeout)) as http:
        for level in levels:
            for repeat in range(args.repeat):
                stop = asyncio.Event()
                stats_ref = [Stats()]
                measuring = [False]
                size = min(args.pool, len(ids)) if open_loop else int(level)
                if open_loop:
                    # one pool for every rate: each customer's first /start (several messages)
                    # happens once, before any measurement, never as a measured arrival
                    customers = [
                        pool.setdefault(i, Customer(tg, i, seeded[str(i)], args, http))
                        for i in ids[:size]
                    ]
                    await prime([c for c in customers if not c.started])
                else:
                    customers = [Customer(tg, i, seeded[str(i)], args, http) for i in ids[:size]]
                if open_loop:
                    tasks = [
                        asyncio.create_task(arrivals(customers, level, stop, stats_ref, measuring))
                    ]
                else:
                    tasks = [
                        asyncio.create_task(c.run(stop, stats_ref, measuring)) for c in customers
                    ]
                await asyncio.sleep(args.warmup)
                before = counters(Path(args.counters)) if args.counters else {}
                sampler.samples = []
                sampler.sample()
                sampling = asyncio.Event()
                sampler_task = asyncio.create_task(sampler.run(sampling))
                late_before, extra_before = tg.late, tg.extra
                measuring[0] = True
                started = time.perf_counter()
                await asyncio.sleep(args.measure)
                measuring[0] = False
                elapsed = time.perf_counter() - started
                # requests begun in the window finish (or time out) before it is summarized;
                # the CPU and counter windows stay the measurement window itself
                sampling.set()
                await sampler_task
                sampler.sample()
                await asyncio.sleep(2.5)  # counters are flushed every 2 s
                after = counters(Path(args.counters)) if args.counters else {}
                deadline = time.perf_counter() + args.timeout + 1
                while stats_ref[0].in_flight and time.perf_counter() < deadline:
                    await asyncio.sleep(0.1)
                stop.set()
                await asyncio.gather(*tasks, return_exceptions=True)
                summary = summarize(sampler.samples, stats_ref[0], elapsed, args.cores)
                summary.update(
                    {
                        "mode": "open" if open_loop else "closed",
                        "users": size,
                        "rate": level if open_loop else None,
                        "repeat": repeat,
                        "late_replies": tg.late - late_before,
                        "extra_messages": tg.extra - extra_before,
                        "unfinished": stats_ref[0].in_flight,
                    }
                )
                if args.counters:
                    summary["counters"] = diff_counters(before, after)
                results["runs"].append(summary)
                Path(args.out).write_text(json.dumps(results, indent=1, ensure_ascii=False))
                t, lat = summary["total"], summary["latency_ms"]
                print(
                    f"{'rate' if open_loop else 'users'}={level:g} rep={repeat} "
                    f"ok={summary['requests_ok']} "
                    f"fail={summary['requests_failed']} rps={summary['rps']} "
                    f"cpu={t['cpu_mean_pct_of_one_core']}% cpu_ms/req={t['cpu_ms_per_ok_request']} "
                    f"mem={t['mem_mean_mib']}MiB p50={lat['p50']} p95={lat['p95']} "
                    f"p99={lat['p99']} queue_p95={summary['queue_wait_ms']['p95']} "
                    f"late={summary['late_replies']} skipped={summary['open_loop_skipped']}",
                    flush=True,
                )
                await asyncio.sleep(5)  # idle gap between runs
    results["telegram_calls"] = tg.calls
    results["callbacks_shown"] = dict(sorted(tg.callbacks.items()))
    Path(args.out).write_text(json.dumps(results, indent=1, ensure_ascii=False))
    await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
