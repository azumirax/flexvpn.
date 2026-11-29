"""Soak test: the loadgen customers under a varying load for a long time, then idle.

Runs the same mock Bot API and customers as loadgen.py. The load follows --profile
("users:minutes,..."), customers joining and leaving between stages; after the last stage the
customers stop and the stack idles for --idle minutes. Every --every seconds it records per
container CPU (ns), memory, processes, threads and open file descriptors (from cgroup and
/proc), plus PostgreSQL connections and database size, Redis memory and keys, the bench volumes'
disk use, container restart counts and error lines in the logs; every minute, latency and
failures of that minute. Writes everything to --out (JSON lines).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from aiohttp import ClientSession, ClientTimeout, web
from loadgen import Customer, MockTelegram, Sampler, Stats, percentile

PROJECT = "fvbench"


def sh(*command: str) -> str:
    return subprocess.run(command, capture_output=True, text=True, check=False).stdout.strip()


def _procs(cid: str) -> list[int]:
    try:
        with open(f"/sys/fs/cgroup/cpuacct/docker/{cid}/cgroup.procs") as handle:
            return [int(line) for line in handle if line.strip()]
    except OSError:
        return []


def _fds_threads(pids: list[int]) -> tuple[int, int, int]:
    fds = threads = zombies = 0
    for pid in pids:
        try:
            fds += len(os.listdir(f"/proc/{pid}/fd"))
            with open(f"/proc/{pid}/status") as handle:
                for line in handle:
                    if line.startswith("Threads:"):
                        threads += int(line.split()[1])
                    elif line.startswith("State:") and "Z" in line.split()[1]:
                        zombies += 1
        except OSError:
            continue
    return fds, threads, zombies


def system_sample(sampler: Sampler, log_marks: dict[str, str]) -> dict[str, Any]:
    row = sampler.sample()
    out: dict[str, Any] = {"t": row["t"], "cpu_ns": row["cpu"], "mem": row["mem"], "proc": {}}
    for cid, name in sampler.names.items():
        pids = _procs(cid)
        fds, threads, zombies = _fds_threads(pids)
        out["proc"][name] = {"pids": len(pids), "fds": fds, "threads": threads, "zombies": zombies}
    db = "docker compose -p fvbench exec -T db psql -U flexvpn -d flexvpn_test -Atc"
    query = (
        "select (select count(*) from pg_stat_activity where datname='flexvpn_test'),"
        "(select count(*) from pg_stat_activity where datname='flexvpn_test'"
        " and state like 'idle in%'),"
        "pg_database_size('flexvpn_test'),"
        "(select coalesce(max(extract(epoch from now()-xact_start)),0) from pg_stat_activity "
        "where datname='flexvpn_test' and xact_start is not null)"
    )
    values = sh(*db.split(), query).split("|")
    if len(values) == 4:
        out["pg"] = {
            "connections": int(values[0]),
            "idle_in_transaction": int(values[1]),
            "db_bytes": int(values[2]),
            "oldest_xact_s": float(values[3]),
        }
    info = sh("docker", "compose", "-p", PROJECT, "exec", "-T", "redis", "redis-cli", "INFO")
    fields = dict(
        line.split(":", 1) for line in info.splitlines() if ":" in line and not line.startswith("#")
    )
    keys = sh("docker", "compose", "-p", PROJECT, "exec", "-T", "redis", "redis-cli", "DBSIZE")
    queue = sh(
        "docker", "compose", "-p", PROJECT, "exec", "-T", "redis", "redis-cli", "LLEN", "celery"
    )
    out["redis"] = {
        "used_memory": int(fields.get("used_memory", "0").strip() or 0),
        "keys": int(keys or 0),
        "celery_queue": int(queue or 0),
    }
    restarts = {}
    for cid, name in sampler.names.items():
        restarts[name] = int(sh("docker", "inspect", "-f", "{{.RestartCount}}", cid) or 0)
    out["restarts"] = restarts
    errors = {}
    for cid, name in sampler.names.items():
        since = log_marks.get(name)
        logs = subprocess.run(
            ["docker", "logs", "--since", since, cid] if since else ["docker", "logs", cid],
            capture_output=True,
            text=True,
            check=False,
        )
        text = logs.stdout + logs.stderr
        errors[name] = sum(
            1
            for line in text.splitlines()
            if "ERROR" in line or "Traceback" in line or "CRITICAL" in line
        )
        log_marks[name] = str(int(row["t"]))
    out["log_errors"] = errors
    volumes = {}
    for volume in ("postgres", "redis", "private-files", "backups"):
        size = sh(
            "docker", "run", "--rm", "-v", f"{PROJECT}_{volume}:/v:ro", "alpine", "du", "-sb", "/v"
        )
        volumes[volume] = int(size.split()[0]) if size else None
    out["volumes"] = volumes
    return out


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", default="50:10,250:10,100:10,500:10,50:10,250:10")
    parser.add_argument("--idle", type=float, default=10)
    parser.add_argument("--every", type=float, default=30)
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
    ids = sorted(int(k) for k in seeded)
    tg = MockTelegram()
    app = web.Application(client_max_size=64 * 2**20)
    app.router.add_route("*", "/bot{token}/{method}", tg.handle)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", args.port).start()
    await asyncio.sleep(10)  # the bot's next getUpdates reaches this server
    sampler = Sampler(PROJECT)
    out = open(args.out, "w")
    marks: dict[str, str] = {}
    stats_ref = [Stats()]
    measuring = [True]
    stage = {"users": 0, "name": "start"}
    done = asyncio.Event()

    async def sample_forever() -> None:
        while not done.is_set():
            row = await asyncio.to_thread(system_sample, sampler, marks)
            row.update({"kind": "system", "stage": stage["name"], "users": stage["users"]})
            out.write(json.dumps(row) + "\n")
            out.flush()
            await asyncio.sleep(args.every)

    async def minute_stats() -> None:
        while not done.is_set():
            await asyncio.sleep(60)
            current, stats_ref[0] = stats_ref[0], Stats()
            values = [x for v in current.latencies.values() for x in v]
            out.write(
                json.dumps(
                    {
                        "kind": "minute",
                        "t": time.time(),
                        "stage": stage["name"],
                        "users": stage["users"],
                        "ok": len(values),
                        "failed": sum(current.failures.values()),
                        "failures": current.failures,
                        "p50_ms": round((percentile(values, 0.5) or 0) * 1000, 1),
                        "p95_ms": round((percentile(values, 0.95) or 0) * 1000, 1),
                        "p99_ms": round((percentile(values, 0.99) or 0) * 1000, 1),
                    }
                )
                + "\n"
            )
            out.flush()

    background = [asyncio.create_task(sample_forever()), asyncio.create_task(minute_stats())]
    active: dict[int, tuple[asyncio.Task[None], asyncio.Event]] = {}
    async with ClientSession(timeout=ClientTimeout(total=args.timeout)) as http:
        for index, item in enumerate(args.profile.split(",")):
            users, minutes = item.split(":")
            target = int(users)
            stage.update(users=target, name=f"{index}:{target}")
            for telegram_id in ids[:target]:
                if telegram_id not in active:
                    stop = asyncio.Event()
                    customer = Customer(tg, telegram_id, seeded[str(telegram_id)], args, http)
                    task = asyncio.create_task(customer.run(stop, stats_ref, measuring))
                    active[telegram_id] = (task, stop)
            for telegram_id in ids[target:]:
                if telegram_id in active:
                    active.pop(telegram_id)[1].set()
            print(f"stage {index}: {target} users for {minutes} min", flush=True)
            await asyncio.sleep(float(minutes) * 60)
        for _task, stop in active.values():
            stop.set()
        stage.update(users=0, name="idle")
        print(f"idle for {args.idle} min", flush=True)
        await asyncio.sleep(args.idle * 60)
    done.set()
    for task in background:
        task.cancel()
    out.write(json.dumps({"kind": "telegram_calls", "calls": tg.calls}) + "\n")
    out.close()
    await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
