"""How many bot worker processes this server runs, and their share of resources (Issue #102).

`FLEXVPN_BOT_WORKERS`:
- `auto` (default): one worker per usable CPU minus one (at least one), lowered when memory or
  the PostgreSQL connection budget would not cover more. Typical servers have 2-6 cores;
  nothing caps a larger server: 8 cores give up to 7 workers, 16 cores up to 15, when memory
  and connections allow;
- a number `N >= 1`: exactly N workers (still bounded by the connection budget, so a typo
  cannot exhaust PostgreSQL);
- `single` (or `0`): the original single-process bot, without the update queue.

Usable CPUs honour the process affinity and a cgroup CPU quota (v2 `cpu.max`, v1 CFS). Memory
is the cgroup memory limit, else the host's available memory at start minus a quarter of its
total (headroom for the database, the services still starting and the page cache). The
connection budget is a share of the whole project's PostgreSQL connections, not a fixed amount
per worker: the other services' pools are fixed (see `OTHER_SERVICES_CONNECTIONS`), and the bot
gets exactly what `max_connections` leaves, so the project's pools together never exceed it.
The supervisor keeps a few connections for outbox delivery and chat cleanup, and the workers
divide the rest; each worker runs as many handler threads as it has connections, so a thread
never waits for one.

The worker count does not raise the Telegram send rate: the shared limits (`rate_limits`) hold
every process of the token to Telegram's limits, so the count follows the server's resources.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path

# The single-process bot's pool (pool_size 8 + overflow 16), the budget when max_connections
# cannot be read.
SINGLE_PROCESS_CONNECTIONS = 24
# Maximum pools of the other services in compose.yaml: api 15 (SQLAlchemy 5 + 10), worker
# 2 processes x 12 plus beat 12, ops 18 + 4, migrate/backup tools 4.
OTHER_SERVICES_CONNECTIONS = 15 + 36 + 22 + 4
SUPERUSER_RESERVED = 3  # PostgreSQL superuser_reserved_connections (default)
SUPERVISOR_CONNECTIONS = 4  # outbox delivery lanes, chat cleanup, policy refresh
MIN_WORKER_CONNECTIONS = 3
MAX_WORKER_THREADS = 16  # what the single-process bot used
# Resident memory under load on the bench stack (Issue #102): a worker about 295 MiB, the
# supervisor about 276 MiB (spawned processes share no pages).
WORKER_MEMORY = 300 * 2**20
SUPERVISOR_MEMORY = 280 * 2**20
HOST_MEMORY_RESERVE = 0.25  # of the host's total memory, kept free


@dataclass(frozen=True)
class Plan:
    workers: int  # 0 = single-process bot
    worker_connections: int
    worker_threads: int
    supervisor_connections: int
    reason: str

    @property
    def single(self) -> bool:
        return self.workers == 0


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def usable_cpus() -> float:
    try:
        count: float = len(os.sched_getaffinity(0))
    except AttributeError:  # pragma: no cover - not Linux
        count = float(os.cpu_count() or 1)
    quota = None
    v2 = _read("/sys/fs/cgroup/cpu.max")
    if v2:
        limit, _, period = v2.partition(" ")
        if limit != "max" and period:
            quota = int(limit) / int(period)
    else:
        limit_v1 = _read("/sys/fs/cgroup/cpu/cpu.cfs_quota_us")
        period_v1 = _read("/sys/fs/cgroup/cpu/cpu.cfs_period_us")
        if limit_v1 and period_v1 and int(limit_v1) > 0:
            quota = int(limit_v1) / int(period_v1)
    return min(count, quota) if quota else count


def memory_budget() -> int:
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        value = _read(path)
        if value and value != "max" and int(value) < 2**60:
            return int(value)
    info = {}
    for line in (_read("/proc/meminfo") or "").splitlines():
        name, _, value = line.partition(":")
        if value.strip().endswith("kB"):
            info[name] = int(value.split()[0]) * 1024
    if "MemTotal" in info and "MemAvailable" in info:
        return max(0, info["MemAvailable"] - int(info["MemTotal"] * HOST_MEMORY_RESERVE))
    return SUPERVISOR_MEMORY + WORKER_MEMORY  # unknown: room for one worker


def connection_budget(max_connections: int | None) -> int:
    if not max_connections:
        return SINGLE_PROCESS_CONNECTIONS
    free = max_connections - SUPERUSER_RESERVED - OTHER_SERVICES_CONNECTIONS
    # Below one worker's minimum the server's PostgreSQL is misconfigured for this project;
    # the bot still runs with the smallest pools.
    return max(SUPERVISOR_CONNECTIONS + MIN_WORKER_CONNECTIONS, free)


def plan(
    setting: str,
    *,
    cpus: float,
    memory: int,
    max_connections: int | None,
) -> Plan:
    """The worker plan for `setting` (see the module docstring); pure, for tests."""
    value = setting.strip().lower()
    if value in ("single", "0"):
        return Plan(0, 0, 0, 0, "single-process bot (configured)")
    budget = connection_budget(max_connections)
    by_connections = max(1, (budget - SUPERVISOR_CONNECTIONS) // MIN_WORKER_CONNECTIONS)
    if value == "auto":
        by_cpu = max(1, math.ceil(cpus - 1e-9) - 1)
        by_memory = max(1, (memory - SUPERVISOR_MEMORY) // WORKER_MEMORY)
        workers = int(min(by_cpu, by_memory, by_connections))
        limits = {"cpu": by_cpu, "memory": by_memory, "connections": by_connections}
        bound = min(limits, key=lambda name: limits[name])
        reason = f"auto: {workers} worker(s), bounded by {bound} ({cpus:g} CPU)"
    else:
        try:
            requested = int(value)
        except ValueError:
            raise ValueError("FLEXVPN_BOT_WORKERS must be auto, single or a number") from None
        if requested < 0:
            raise ValueError("FLEXVPN_BOT_WORKERS must be auto, single or a number")
        workers = min(requested, by_connections)
        reason = f"configured: {workers} worker(s)"
        if workers < requested:
            reason += f" (connection budget allows {by_connections})"
    share = (budget - SUPERVISOR_CONNECTIONS) // workers
    connections = max(MIN_WORKER_CONNECTIONS, share)
    threads = min(MAX_WORKER_THREADS, connections)
    return Plan(workers, connections, threads, SUPERVISOR_CONNECTIONS, reason)
