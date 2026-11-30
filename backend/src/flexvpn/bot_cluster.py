"""Multi-process bot: one receiver/supervisor process and N worker processes (Issue #102).

Supervisor (the container's main process):
- receives updates with `getUpdates`, queues each one durably (bot_queue: deduplicated and
  appended in one Lua script, then `WAITAOF` until it is on disk) and only then confirms the
  offset to Telegram by asking for the next batch. If Redis cannot take the batch, the offset
  is not confirmed and Telegram keeps the updates (at most 24 h) for the next attempt;
- runs the single-instance background work exactly once: outbox delivery, the chat-cleanup
  executor, the liveness heartbeat and the queue status (`flexvpn:bot:<id>:status`, read by
  `flexvpn watch`);
- starts the workers, restarts a worker that exits, and kills and restarts one whose event
  loop stopped answering. A shard's replacement starts only after the previous process is
  gone, so two processes never handle the same chat at once;
- holds the bot's receiver lease (`bot_queue.RECEIVER`) before it changes the layout or starts
  a worker, so a second bot process (an overlapping restart) waits instead of moving entries
  under running workers; it stops if another process holds the lease;
- stops fetching while `QUEUE_LIMIT` updates are queued: the backlog stays bounded and
  nothing is dropped, since Telegram keeps the unfetched updates.

Worker `i` owns shard `i` under a Redis lease. It first handles what it left pending before a
restart, then new entries, one at a time per chat (in order) and concurrently across chats,
and acknowledges each update only after its handler finished. A crash therefore redelivers an
update rather than losing it; handlers that move money are idempotent by key (confirmation
nonces, offer ids), so a redelivered update cannot create a second order, payment or wallet
movement. An update delivered `MAX_DELIVERIES` times without being acknowledged is parked in
the dead-letter stream instead of blocking its chat. A handler that fails is logged and
acknowledged, as the single-process bot does.

Changing the worker count moves queued updates to the new layout before anything starts;
`single` handles every leftover update before polling (`drain_queue`).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import multiprocessing
import os
import signal
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from multiprocessing.sharedctypes import Synchronized
from typing import TYPE_CHECKING, Any

from aiogram.exceptions import TelegramConflictError, TelegramUnauthorizedError
from aiogram.methods import GetUpdates
from aiogram.types import Update

from flexvpn import bot_plan
from flexvpn.bot_queue import (
    LEASE_MS,
    MAX_DELIVERIES,
    QUEUE_LIMIT,
    RECEIVER,
    Entry,
    Queue,
    QueueUnavailable,
)

if TYPE_CHECKING:
    from flexvpn.bootstrap import BootstrapConfig
    from flexvpn.bot import Runtime
    from flexvpn.settings import Settings

logger = logging.getLogger("flexvpn.bot")

POLL_TIMEOUT = 25
CONFIRM_POLL = 0.05
WORKER_STALL_SECONDS = 20.0  # a worker loop silent this long is killed and restarted
STATUS_SECONDS = 15.0
STATUS_LOG_SECONDS = 300.0
SHUTDOWN_SECONDS = 8.0
LEASE_REFRESH_SECONDS = 5.0
# A worker that could not refresh its lease for this long exits before the lease can expire
# (refresh interval plus its timeout leave this margin), so no two processes ever hold a shard.
LEASE_FENCE_SECONDS = LEASE_MS / 1000 - 3 * LEASE_REFRESH_SECONDS


def choose_plan(settings: Settings) -> bot_plan.Plan:
    from sqlalchemy import create_engine, text

    max_connections: int | None = None
    if settings.bot_workers.strip().lower() not in ("single", "0"):
        try:
            engine = create_engine(settings.database_url.get_secret_value())
            with engine.connect() as connection:
                max_connections = int(connection.execute(text("SHOW max_connections")).scalar_one())
            engine.dispose()
        except Exception:  # noqa: BLE001 - unknown: the single-process budget applies
            logger.warning("Could not read max_connections; using the default bot budget")
    return bot_plan.plan(
        settings.bot_workers,
        cpus=bot_plan.usable_cpus(),
        memory=bot_plan.memory_budget(),
        max_connections=max_connections,
    )


# ------------------------------------------------------------------------------- supervisor


@dataclass
class _Worker:
    shard: int
    token: str
    beat: Synchronized[float]
    process: Any = None
    restarts: int = 0
    next_start: float = 0.0


@dataclass
class Supervisor:
    config: BootstrapConfig
    settings: Settings
    plan: bot_plan.Plan
    runtime: Runtime
    queue: Queue
    writers: list[Queue] = field(default_factory=list)  # two single-connection writers
    workers: list[_Worker] = field(default_factory=list)
    stopping: asyncio.Event = field(default_factory=asyncio.Event)
    received: int = 0
    token: str = ""  # the receiver lease
    full: bool = False

    def _spawn(self, worker: _Worker) -> None:
        context = multiprocessing.get_context("spawn")
        worker.token = uuid.uuid4().hex
        worker.process = context.Process(
            target=worker_main,
            args=(worker.shard, self.plan, worker.token, worker.beat),
            name=f"flexvpn-bot-worker-{worker.shard}",
            daemon=False,
        )
        worker.beat.value = time.time()
        worker.process.start()

    async def _replace(self, worker: _Worker, why: str) -> None:
        process = worker.process
        if process is not None and process.is_alive():
            process.kill()  # SIGKILL: its threads and open transactions end with it
        if process is not None:
            await asyncio.to_thread(process.join, 10)
        # The dead process cannot refresh its lease; release it so the replacement need not
        # wait for the lease to expire (a process that is somehow still alive keeps it).
        if process is None or not process.is_alive():
            with contextlib.suppress(Exception):
                await self.queue.release_lease(worker.shard, worker.token)
        worker.restarts += 1
        delay = min(30.0, 2.0 ** min(worker.restarts, 5))
        worker.next_start = time.monotonic() + delay
        logger.warning(
            "Bot worker %d %s; restarting in %.0fs (restart %d)",
            worker.shard,
            why,
            delay,
            worker.restarts,
        )
        worker.process = None

    async def monitor(self) -> None:
        while not self.stopping.is_set():
            for worker in self.workers:
                process = worker.process
                if process is None:
                    if time.monotonic() >= worker.next_start:
                        self._spawn(worker)
                    continue
                if not process.is_alive():
                    await self._replace(worker, f"exited with code {process.exitcode}")
                elif time.time() - worker.beat.value > WORKER_STALL_SECONDS:
                    await self._replace(worker, "stopped answering")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.stopping.wait(), 1.0)

    async def receive(self) -> None:
        bot = self.runtime.bot
        allowed = self.runtime.dispatcher.resolve_used_update_types()
        while True:
            try:
                me = await bot.me()
                break
            except TelegramUnauthorizedError:
                raise
            except Exception:  # noqa: BLE001 - Telegram not reachable yet: keep trying
                logger.warning("Telegram is not reachable; retrying getMe")
                await self._pause(5)
                if self.stopping.is_set():
                    return
        logger.info(
            "Run polling for bot @%s id=%d with %d worker process(es)",
            me.username,
            me.id,
            self.plan.workers,
        )
        # Durability without waiting in line: an update is handed to the workers as soon as it
        # is queued; the offset that confirms it to Telegram advances only after WAITAOF says
        # it is on disk (with `appendfsync everysec` within about a second). WAITAOF covers the
        # writes of its own connection, so two dedicated connections take turns: new updates
        # go to one while the other waits for its fsync. Until then getUpdates keeps returning
        # the unconfirmed updates (filtered here, and by the watermark after a restart), polled
        # every CONFIRM_POLL seconds instead of long-polling.
        offset: int | None = None  # next update id Telegram may forget
        queued: int | None = None  # newest update id queued
        written: list[int | None] = [None, None]  # newest id written by each writer
        active = 0
        confirming: asyncio.Task[bool] | None = None
        target: int | None = None
        failures = 0
        while not self.stopping.is_set():
            if confirming is not None and confirming.done():
                if confirming.result():
                    assert target is not None
                    offset = target + 1
                    confirming = None
                else:
                    await self._pause(1)
                    confirming = asyncio.create_task(self._confirm(1 - active))
            unconfirmed = queued is not None and (offset is None or queued >= offset)
            if unconfirmed and confirming is not None:
                await asyncio.wait([confirming], timeout=CONFIRM_POLL)
                if confirming.done():
                    continue
            if not unconfirmed and await self._full():
                await self._pause(1)
                continue
            try:
                updates = await bot(
                    GetUpdates(
                        offset=offset,
                        timeout=0 if unconfirmed else POLL_TIMEOUT,
                        allowed_updates=allowed,
                    ),
                    request_timeout=POLL_TIMEOUT + 10,
                )
            except TelegramUnauthorizedError:
                raise
            except TelegramConflictError:
                logger.error("Another process polls this bot token; retrying in 10s")
                await self._pause(10)
                continue
            except Exception:  # noqa: BLE001 - network or Telegram outage: back off
                failures += 1
                logger.warning("getUpdates failed (attempt %d)", failures, exc_info=failures == 1)
                await self._pause(min(30.0, 2.0**failures))
                continue
            failures = 0
            new = [u for u in updates if queued is None or u.update_id > queued]
            if new:
                raw = [u.model_dump(mode="json", exclude_none=True, by_alias=True) for u in new]
                try:
                    self.received += await self.writers[active].enqueue(raw, self.plan.workers)
                except Exception:  # noqa: BLE001 - Redis down: Telegram keeps the updates
                    logger.warning("Update queue unavailable; Telegram keeps the updates")
                    await self._pause(2)
                    continue
                queued = new[-1].update_id
                written[active] = queued
            if confirming is None and written[active] is not None:
                if offset is None or written[active] >= offset:  # type: ignore[operator]
                    target, active = written[active], 1 - active
                    confirming = asyncio.create_task(self._confirm(1 - active))

    async def _full(self) -> bool:
        try:
            full = await self.queue.depth(self.plan.workers) >= QUEUE_LIMIT
        except Exception:  # noqa: BLE001 - Redis down: enqueue reports it
            return False
        if full != self.full:
            self.full = full
            if full:
                logger.warning("Bot queue holds %d+ updates; Telegram keeps the rest", QUEUE_LIMIT)
            else:
                logger.info("Bot queue below its limit; fetching updates again")
        return full

    async def keep_receiver_lease(self) -> None:
        while not self.stopping.is_set():
            await self._pause(LEASE_REFRESH_SECONDS)
            try:
                held = await asyncio.wait_for(
                    self.queue.take_lease(RECEIVER, self.token), LEASE_REFRESH_SECONDS
                )
            except Exception:  # noqa: BLE001 - Redis blip: the workers fence themselves
                continue
            if not held:
                logger.critical("Another bot process took over the update queue; stopping")
                self.stopping.set()

    async def _confirm(self, writer: int) -> bool:
        try:
            await self.writers[writer].durable()
        except Exception:  # noqa: BLE001 - not durable (yet): the offset stays where it is
            logger.warning("Queued updates not yet confirmed on disk; retrying")
            return False
        return True

    async def _pause(self, seconds: float) -> None:
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self.stopping.wait(), seconds)

    async def status(self) -> None:
        last_log = 0.0
        while not self.stopping.is_set():
            try:
                backlog = await self.queue.backlog(self.plan.workers)
                now = time.time()
                workers = [
                    {
                        "shard": w.shard,
                        "pid": w.process.pid if w.process is not None else None,
                        "alive": bool(w.process is not None and w.process.is_alive()),
                        "beat_age_s": round(now - w.beat.value, 1),
                        "restarts": w.restarts,
                        "rss_mib": _rss_mib(w.process.pid) if w.process is not None else None,
                    }
                    for w in self.workers
                ]
                oldest = backlog.pop("oldest_ms")
                report = {
                    "at": int(now),
                    "mode": "workers",
                    "workers": workers,
                    "plan": self.plan.reason,
                    "received": self.received,
                    "oldest_wait_s": round(now - oldest / 1000, 1) if oldest else 0.0,
                    "supervisor_rss_mib": _rss_mib(os.getpid()),
                    **backlog,
                }
                await self.queue.redis.set(self.queue.key("status"), json.dumps(report), ex=120)
                if now - last_log >= STATUS_LOG_SECONDS or backlog["queued"] > 100:
                    last_log = now
                    logger.info("Bot queue status %s", json.dumps(report, separators=(",", ":")))
            except Exception:  # noqa: BLE001 - observability only
                logger.debug("Bot queue status unavailable", exc_info=True)
            await self._pause(STATUS_SECONDS)

    async def cleanup_wakeups(self) -> None:
        """Workers publish a hint when a screen should be cleaned up now; the executor runs
        here only (one per bot)."""
        channel = self.queue.key("cleanup")
        while not self.stopping.is_set():
            pubsub = self.runtime.limits_redis.pubsub()
            try:
                await pubsub.subscribe(channel)
                async for message in pubsub.listen():
                    if message.get("type") == "message":
                        self.runtime.cleaner.wake.set()
            except Exception:  # noqa: BLE001 - the executor still polls on its timer
                await self._pause(5)
            finally:
                with contextlib.suppress(Exception):
                    await pubsub.aclose()  # type: ignore[no-untyped-call]

    async def stop_workers(self) -> None:
        for worker in self.workers:
            if worker.process is not None and worker.process.is_alive():
                worker.process.terminate()  # SIGTERM: finish in-flight updates, then exit
        deadline = time.monotonic() + SHUTDOWN_SECONDS
        for worker in self.workers:
            if worker.process is None:
                continue
            await asyncio.to_thread(worker.process.join, max(0.0, deadline - time.monotonic()))
            if worker.process.is_alive():
                worker.process.kill()
                await asyncio.to_thread(worker.process.join, 5)


async def run_cluster(config: BootstrapConfig, settings: Settings, plan: bot_plan.Plan) -> bool:
    """Run the multi-process bot; False when the queue cannot be durable (run single)."""
    from flexvpn.bot import build_runtime, database_engine, heartbeat
    from flexvpn.telegram_delivery import AiogramSender, run_forever

    engine = database_engine(settings, pool_size=2, max_overflow=plan.supervisor_connections - 2)
    runtime = build_runtime(config, settings, engine)
    queue = Queue(runtime.limits_redis, runtime.bot.id)
    try:
        await queue.durable()
    except QueueUnavailable as error:
        logger.error(
            "Redis cannot keep the update queue on disk (%s); running the single-process bot",
            error,
        )
        await runtime.close()
        return False
    token = uuid.uuid4().hex
    waiting = False
    while not await queue.take_lease(RECEIVER, token):
        if not waiting:
            waiting = True
            logger.warning("Another bot process holds the update queue; waiting for it to stop")
        await asyncio.sleep(1.0)
    moved = await queue.prepare(plan.workers)
    if moved:
        logger.warning("Moved %d queued update(s) to the new worker layout", moved)
    from redis.asyncio import Redis

    url = settings.redis_url.get_secret_value()
    writers = [
        Queue(Redis.from_url(url, single_connection_client=True), runtime.bot.id) for _ in range(2)
    ]
    supervisor = Supervisor(config, settings, plan, runtime, queue, writers, token=token)
    context = multiprocessing.get_context("spawn")
    supervisor.workers = [
        _Worker(shard, "", context.Value("d", time.time())) for shard in range(plan.workers)
    ]
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, supervisor.stopping.set)
    tasks = [
        asyncio.create_task(supervisor.monitor(), name="workers"),
        asyncio.create_task(supervisor.keep_receiver_lease(), name="receiver-lease"),
        asyncio.create_task(supervisor.status(), name="queue-status"),
        asyncio.create_task(supervisor.cleanup_wakeups(), name="cleanup-wakeups"),
        asyncio.create_task(runtime.policy.run_forever(), name="chat-retention-policy"),
        asyncio.create_task(runtime.cleaner.run_forever(), name="chat-cleanup"),
        asyncio.create_task(heartbeat(runtime.bot), name="heartbeat"),
        asyncio.create_task(
            run_forever(
                engine,
                AiogramSender(runtime.bot, files=runtime.domain.files),
                policy=runtime.policy,
                limits=runtime.limits,
            ),
            name="delivery",
        ),
    ]
    receiver = asyncio.create_task(supervisor.receive(), name="receiver")
    try:
        done, _ = await asyncio.wait(
            [receiver, asyncio.create_task(supervisor.stopping.wait())],
            return_when=asyncio.FIRST_COMPLETED,
        )
        if receiver in done and not supervisor.stopping.is_set():
            receiver.result()  # an unexpected end (e.g. a revoked token) is fatal
    finally:
        supervisor.stopping.set()
        receiver.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await receiver
        await supervisor.stop_workers()
        for task in tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        for writer in writers:
            with contextlib.suppress(Exception):
                await writer.redis.aclose()
        with contextlib.suppress(Exception):
            await queue.release_lease(RECEIVER, token)
        await runtime.close()
    return True


def _rss_mib(pid: int | None) -> float | None:
    if pid is None:
        return None
    try:
        with open(f"/proc/{pid}/statm") as handle:
            pages = int(handle.read().split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return round(pages * os.sysconf("SC_PAGE_SIZE") / 2**20, 1)


# ----------------------------------------------------------------------------------- worker


def worker_main(shard: int, plan: bot_plan.Plan, token: str, beat: Synchronized[float]) -> None:
    logging.basicConfig(
        level=logging.INFO, format=f"%(asctime)s %(levelname)s worker-{shard} %(name)s %(message)s"
    )
    from flexvpn.bootstrap import load_config
    from flexvpn.settings import Settings

    settings = Settings()
    config = load_config(settings.config_file)
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_worker(shard, plan, token, beat, config, settings))


@dataclass
class _Chats:
    """In-order handling per chat, concurrent across chats."""

    limit: asyncio.Semaphore
    tails: dict[int, asyncio.Task[None]] = field(default_factory=dict)

    def submit(self, chat: int, work: Any) -> None:
        previous = self.tails.get(chat)

        async def run() -> None:
            if previous is not None:
                await asyncio.wait([previous])
            async with self.limit:
                await work()

        task = asyncio.create_task(run())
        self.tails[chat] = task

        def forget(done: asyncio.Task[None]) -> None:
            if self.tails.get(chat) is done:
                del self.tails[chat]

        task.add_done_callback(forget)

    @property
    def busy(self) -> int:
        return len(self.tails)

    async def settle(self) -> None:
        while tails := list(self.tails.values()):
            await asyncio.wait(tails)


async def _worker(
    shard: int,
    plan: bot_plan.Plan,
    token: str,
    beat: Synchronized[float],
    config: BootstrapConfig,
    settings: Settings,
) -> None:
    from flexvpn.bot import build_runtime, database_engine

    loop = asyncio.get_running_loop()
    loop.set_default_executor(
        ThreadPoolExecutor(max_workers=plan.worker_threads, thread_name_prefix="flexvpn-bot")
    )
    pool = max(1, plan.worker_connections // 2)
    engine = database_engine(
        settings, pool_size=pool, max_overflow=max(0, plan.worker_connections - pool)
    )
    runtime: Runtime | None = None
    queue_holder: list[Queue] = []

    async def notify_cleanup() -> None:
        if queue_holder:
            await queue_holder[0].redis.publish(queue_holder[0].key("cleanup"), "1")

    runtime = build_runtime(config, settings, engine, cleanup_notify=notify_cleanup)
    queue = Queue(runtime.limits_redis, runtime.bot.id)
    queue_holder.append(queue)
    consumer = f"shard-{shard}"
    stopping = asyncio.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stopping.set)

    async def keep_beating() -> None:
        while True:
            beat.value = time.time()
            await asyncio.sleep(1.0)

    beating = asyncio.create_task(keep_beating())
    policy = asyncio.create_task(runtime.policy.run_forever())
    while not await queue.take_lease(shard, token):
        if stopping.is_set():
            return
        await asyncio.sleep(1.0)  # the previous holder's lease has not expired yet

    async def keep_lease() -> None:
        renewed = time.monotonic()
        while True:
            await asyncio.sleep(LEASE_REFRESH_SECONDS)
            started = time.monotonic()
            try:
                held = await asyncio.wait_for(queue.take_lease(shard, token), LEASE_REFRESH_SECONDS)
            except Exception:  # noqa: BLE001 - Redis blip: the lease outlives a short outage
                if time.monotonic() - renewed > LEASE_FENCE_SECONDS:
                    # The lease may expire before Redis answers again: stop before another
                    # process could take the shard (the supervisor restarts this worker).
                    logger.critical("Bot worker %d cannot refresh its lease; exiting", shard)
                    os._exit(70)
                continue
            renewed = started
            if not held:
                # Someone else owns the shard now: stop at once rather than handle a chat
                # concurrently with it.
                logger.critical("Bot worker %d lost its shard lease; exiting", shard)
                os._exit(70)

    leasing = asyncio.create_task(keep_lease())
    await queue.adopt(shard, consumer)
    chats = _Chats(asyncio.Semaphore(max(1, plan.worker_threads * 2)))
    backlog_limit = max(8, plan.worker_threads * 4)

    async def handle(entry: Entry) -> None:
        if entry.deliveries > MAX_DELIVERIES:
            logger.error(
                "Update %d delivered %d times without completing; moved to dead letters",
                entry.update_id,
                entry.deliveries,
            )
            await _settle(queue, entry, dead=f"delivered {entry.deliveries} times")
            return
        try:
            update = Update.model_validate_json(entry.data, context={"bot": runtime.bot})
        except Exception:  # noqa: BLE001 - malformed entry: never retried
            logger.exception("Queued update %d cannot be parsed", entry.update_id)
            await _settle(queue, entry, dead="unparseable")
            return
        try:
            await runtime.dispatcher.feed_update(runtime.bot, update, bot_domain=runtime.domain)
        except Exception:  # noqa: BLE001 - as the polling bot: log, then acknowledge
            logger.exception("Update %d failed in its handler", entry.update_id)
        await _settle(queue, entry)

    pending = True
    try:
        while not stopping.is_set():
            if chats.busy >= backlog_limit:
                await asyncio.sleep(0.01)
                continue
            try:
                entries = await queue.read(shard, consumer, pending=pending, block_ms=2000)
            except Exception:  # noqa: BLE001 - Redis down: retry; nothing is acknowledged
                logger.warning("Bot worker %d cannot read its queue; retrying", shard)
                await asyncio.sleep(2.0)
                continue
            if pending and not entries:
                pending = False  # own leftovers handled; continue with new updates
                continue
            for entry in entries:
                chats.submit(entry.chat, lambda entry=entry: handle(entry))
            if pending:
                await chats.settle()  # re-reading "0" would return them again until acked
    finally:
        await chats.settle()
        for task in (beating, policy, leasing):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        with contextlib.suppress(Exception):
            await queue.release_lease(shard, token)
        await runtime.close()


async def _settle(queue: Queue, entry: Entry, *, dead: str | None = None) -> None:
    """Acknowledge (or dead-letter) until Redis takes it; an unacknowledged entry would run
    again after a restart."""
    for attempt in range(30):
        try:
            if dead is not None:
                await queue.dead_letter(entry, dead)
            else:
                await queue.done(entry)
            return
        except Exception:  # noqa: BLE001 - Redis blip
            await asyncio.sleep(min(5.0, 0.2 * 2**attempt))
    logger.error("Update %d could not be acknowledged; it may be handled again", entry.update_id)


# ------------------------------------------------------------------------ single-process mode


async def drain_queue(runtime: Runtime) -> int:
    """Single-process start: handle what a multi-process run left queued, in order per chat,
    under the receiver lease (a multi-process run still stopping keeps its own entries)."""
    token = uuid.uuid4().hex
    try:
        queue = Queue(runtime.limits_redis, runtime.bot.id)
        if not await queue.leftovers():
            return 0
        while not await queue.take_lease(RECEIVER, token):
            await asyncio.sleep(1.0)  # a multi-process run has not stopped yet
        entries = await queue.leftovers()
    except Exception:  # noqa: BLE001 - Redis unavailable: nothing to drain we can see
        logger.warning("Could not check for queued updates from a multi-process run")
        return 0
    if not entries:
        with contextlib.suppress(Exception):
            await queue.release_lease(RECEIVER, token)
        return 0
    logger.warning("Handling %d update(s) queued by a multi-process run", len(entries))
    chats = _Chats(asyncio.Semaphore(16))

    async def handle(entry: Entry) -> None:
        try:
            update = Update.model_validate_json(entry.data, context={"bot": runtime.bot})
            await runtime.dispatcher.feed_update(runtime.bot, update, bot_domain=runtime.domain)
        except Exception:  # noqa: BLE001 - as the polling bot: log, then remove
            logger.exception("Queued update %d failed", entry.update_id)
        await queue.redis.xdel(entry.stream, entry.entry_id)
        await queue.take_lease(RECEIVER, token)  # refresh while draining

    for entry in entries:
        chats.submit(entry.chat, lambda entry=entry: handle(entry))
    try:
        await chats.settle()
        await queue.forget_layout()
    finally:
        with contextlib.suppress(Exception):
            await queue.release_lease(RECEIVER, token)
    return len(entries)
