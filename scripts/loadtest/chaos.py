"""Failure and recovery run: steady customers while services crash or dependencies fail.

Runs the loadgen customers (default 10) against the bench stack and, on a fixed timeline,
injects one fault at a time:

* `kill:<service>`: SIGKILL of the container's main process from the host (a crash, not a
  `docker stop`), so the container's own restart policy has to bring it back;
* `pause:<service>:<s>`: the container is frozen (`docker pause`) for s seconds, like a hung
  database host, then thawed;
* `tg-down:<s>`: the mock Bot API answers every call with HTTP 502 for s seconds;
* `tg-429:<s>`: the mock Bot API answers sends and edits with 429 `retry_after` for s seconds.

Every reply and failure is recorded with its wall-clock time, and every second the Celery queue
length, so recovery is read from the timeline: for each fault the failures from its start until
`--window` seconds after it ends, the first normal reply after it ends and the time until the
affected container reports healthy again. Writes JSON to --out. Synthetic data, loopback only.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import time
from pathlib import Path
from typing import Any

from aiohttp import ClientSession, ClientTimeout, web
from loadgen import VISIBLE, Customer, MockTelegram, Stats

PROJECT = "fvbench"
DEFAULT_PLAN = (
    "kill:bot,kill:api,kill:worker,kill:ops,kill:payment,kill:redis,kill:db,"
    "pause:db:120,tg-down:60,tg-429:60"
)


def sh(*command: str) -> str:
    return subprocess.run(command, capture_output=True, text=True, check=False).stdout.strip()


def container(service: str) -> str:
    return sh(
        "docker", "ps", "-aq", "--no-trunc",
        "--filter", f"label=com.docker.compose.project={PROJECT}",
        "--filter", f"label=com.docker.compose.service={service}",
    )  # fmt: skip


class FaultyTelegram(MockTelegram):
    def __init__(self) -> None:
        super().__init__()
        self.mode: str | None = None
        self.rejected: dict[str, int] = {}

    async def handle(self, request: web.Request) -> web.Response:
        method = request.match_info["method"].lower()
        if self.mode == "down":
            self.rejected[method] = self.rejected.get(method, 0) + 1
            return web.Response(status=502, text="Bad Gateway")
        if self.mode == "429" and (method in VISIBLE or method.startswith("edit")):
            self.rejected[method] = self.rejected.get(method, 0) + 1
            return web.json_response(
                {
                    "ok": False,
                    "error_code": 429,
                    "description": "Too Many Requests: retry after 5",
                    "parameters": {"retry_after": 5},
                },
                status=429,
            )
        return await super().handle(request)


class Timeline(Stats):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[tuple[float, str, float | None]] = []

    def ok(self, action: str, seconds: float) -> None:
        self.events.append((time.time(), action, seconds))

    def fail(self, action: str) -> None:
        self.events.append((time.time(), action, None))


def health(cid: str) -> str:
    return sh(
        "docker", "inspect", "-f",
        "{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.RestartCount}}",
        cid,
    )  # fmt: skip


async def wait_healthy(cid: str, since: float, limit: float = 300) -> dict[str, Any]:
    """Seconds from the fault until the container runs (and is healthy, if it has a check)."""
    while time.time() - since < limit:
        status, check, restarts = (health(cid).split("|") + ["", "", ""])[:3]
        if status == "running" and check in ("", "healthy"):
            return {"healthy_after_s": round(time.time() - since, 1), "restarts": int(restarts)}
        await asyncio.sleep(0.5)
    return {"healthy_after_s": None, "last": health(cid)}


async def inject(fault: str, tg: FaultyTelegram) -> dict[str, Any]:
    kind, _, rest = fault.partition(":")
    started = time.time()
    record: dict[str, Any] = {"fault": fault, "start": started}
    if kind == "kill":
        cid = container(rest)
        pid = sh("docker", "inspect", "-f", "{{.State.Pid}}", cid)
        record["before"] = health(cid)
        sh("kill", "-9", pid)
        await asyncio.sleep(1)
        record["end"] = time.time()
        record.update(await wait_healthy(cid, started))
    elif kind == "pause":
        service, seconds = rest.split(":")
        cid = container(service)
        sh("docker", "pause", cid)
        await asyncio.sleep(float(seconds))
        sh("docker", "unpause", cid)
        record["end"] = time.time()
        record.update(await wait_healthy(cid, record["end"]))
    elif kind in ("tg-down", "tg-429"):
        tg.mode = "down" if kind == "tg-down" else "429"
        await asyncio.sleep(float(rest))
        tg.mode = None
        record["end"] = time.time()
    else:
        raise SystemExit(f"unknown fault {fault}")
    return record


def summarize(record: dict[str, Any], events: list[tuple[float, str, float | None]], window: float):
    start, end = record["start"], record["end"]
    during = [e for e in events if start <= e[0] <= end + window]
    record["failed"] = sum(1 for e in during if e[2] is None)
    record["ok"] = sum(1 for e in during if e[2] is not None)
    # first reply after the fault ended whose whole round trip started after it ended
    normal = [e for e in events if e[2] is not None and e[0] - e[2] >= end]
    record["first_normal_reply_after_s"] = round(normal[0][0] - end, 1) if normal else None
    late = [e for e in events if e[0] > end + window]
    record["failed_after_window"] = sum(1 for e in late[:200] if e[2] is None)
    return record


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", default=DEFAULT_PLAN)
    parser.add_argument("--users", type=int, default=10)
    parser.add_argument("--warmup", type=float, default=60)
    parser.add_argument("--gap", type=float, default=120, help="seconds between faults")
    parser.add_argument("--window", type=float, default=60)
    parser.add_argument("--data", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--payment", default="http://127.0.0.1:13002")
    parser.add_argument("--think-min", type=float, default=1.0)
    parser.add_argument("--think-max", type=float, default=3.0)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--port", type=int, default=18081)
    args = parser.parse_args()
    data = Path(args.data)
    seeded = json.loads((data / "users.json").read_text())
    args.bot_token = json.loads((data / "bootstrap.json").read_text())["bot_token"]
    ids = sorted(int(k) for k in seeded)[: args.users]
    tg = FaultyTelegram()
    app = web.Application(client_max_size=64 * 2**20)
    app.router.add_route("*", "/bot{token}/{method}", tg.handle)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", args.port).start()
    await asyncio.sleep(10)
    timeline = Timeline()
    queue: list[tuple[float, int]] = []
    done = asyncio.Event()

    async def watch_queue() -> None:
        while not done.is_set():
            value = await asyncio.to_thread(
                sh, "docker", "exec", container("redis"), "redis-cli", "LLEN", "celery"
            )
            queue.append((time.time(), int(value) if value.isdigit() else -1))
            await asyncio.sleep(1)

    watcher = asyncio.create_task(watch_queue())
    faults: list[dict[str, Any]] = []
    async with ClientSession(timeout=ClientTimeout(total=args.timeout)) as http:
        stops = []
        for telegram_id in ids:
            stop = asyncio.Event()
            customer = Customer(tg, telegram_id, seeded[str(telegram_id)], args, http)
            asyncio.create_task(customer.run(stop, [timeline], [True]))
            stops.append(stop)
        await asyncio.sleep(args.warmup)
        for fault in args.plan.split(","):
            print(f"fault {fault}", flush=True)
            faults.append(await inject(fault, tg))
            await asyncio.sleep(args.gap)
        for stop in stops:
            stop.set()
    done.set()
    watcher.cancel()
    for record in faults:
        summarize(record, timeline.events, args.window)
        within = [q for t, q in queue if record["start"] <= t <= record["end"] + args.window]
        record["celery_queue_max"] = max(within) if within else None
    baseline = [e for e in timeline.events if e[0] < faults[0]["start"]] if faults else []
    result = {
        "faults": faults,
        "baseline": {
            "ok": sum(1 for e in baseline if e[2] is not None),
            "failed": sum(1 for e in baseline if e[2] is None),
        },
        "telegram_rejected": tg.rejected,
        "telegram_calls": tg.calls,
        "events": timeline.events,
        "queue": queue,
    }
    Path(args.out).write_text(json.dumps(result))
    for record in faults:
        print(json.dumps({k: v for k, v in record.items() if k not in ("start", "end")}))
    await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
