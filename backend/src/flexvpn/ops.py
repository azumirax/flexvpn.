"""Provider operations service: the single authoritative executor of PasarGuard work.

One asyncio loop per deployment (`python -m flexvpn.ops`). It owns a dedicated PostgreSQL
connection holding executor lock (830010, 3) - the same key the pre-P5 Celery provider task
took, so a stale old worker that is still running skips its provider sweep instead of racing
this one - and LISTENs for commit-time outbox notifications. Work comes only from durable
rows: outbox claims (leases, fencing tokens) and due `provider_polls`; per-subscription
advisory mutexes and the operation state machine still prevent duplicate writes during
failover. NOTIFY only shortens the wait; a 5-second sweep recovers anything missed.

Provider-writing work starts automatically once the panel taking new services is ready (its
key is configured, its last compatibility check succeeded and its groups were synchronized).
FLEXVPN_PROVIDER_MUTATIONS_ENABLED=0 is the operator's emergency stop and always wins; =1 forces
writes on. Read-only status polls, customer-requested refreshes and the bounded compatibility
checks (Issue #83: one connection at a time, at most every COMPAT_SWEEP seconds) run regardless.
If the control connection is lost, no new work starts; in-flight jobs finish under their own locks
and the process exits so the container restarts and re-acquires (or waits for) the lock.
"""

import asyncio
import contextlib
import logging
import os
import signal
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from uuid import UUID

import httpx
import psycopg
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn import (
    paid_fulfillment,
    pg_wakeup,
    provider_compatibility,
    provisioning,
    service_lifecycle,
    xui_service,
)
from flexvpn.models import ProviderPoll
from flexvpn.outbox import Claim, claim_events, settle
from flexvpn.providers.base import ProviderError
from flexvpn.providers.pasarguard import PasarGuardAdapter, pooled_client

logger = logging.getLogger("flexvpn.ops")

EXECUTOR_LOCK = (830010, 3)
CHANNEL = "flexvpn_ops"
SWEEP_SECONDS = 5.0
HEARTBEAT = Path("/tmp/flexvpn-ops-heartbeat")
PROVIDER_JOBS = 4
POLL_JOBS = 4
DRAIN_SECONDS = 25.0
COMPAT_SWEEP = 60.0
# Automatic mode re-reads provider readiness at most this often.
READY_CHECK_SECONDS = 30.0

Handler = Callable[[Engine, Claim, provisioning.AdapterFactory], Awaitable[None]]
# Highest priority first: accepted purchases, then trials/admin services/rotations/renewals,
# then voluntary deletions. Each class keeps its established lease.
WORK_CLASSES: tuple[tuple[timedelta, tuple[str, ...], bool, Handler], ...] = (
    (
        paid_fulfillment.PAID_LEASE,
        ("order.fulfillment_requested",),
        True,
        paid_fulfillment.handle_claim,
    ),
    (provisioning.PROVIDER_LEASE, provisioning.PROVIDER_EVENTS, False, provisioning.handle_claim),
    (
        service_lifecycle.REVOCATION_LEASE,
        # Issue #102: automatic removal of an ended service reuses the same executor
        ("subscription.voluntary_delete", "subscription.ended_removal"),
        False,
        service_lifecycle.handle_revocation_claim,
    ),
    # Issue #101: a decided refund of an X-UI service applied to the panel.
    (
        xui_service.REFUND_LEASE,
        (xui_service.REFUND_EVENT,),
        False,
        xui_service.handle_refund_claim,
    ),
)


def mutations_enabled() -> bool | None:
    """False: emergency stop (0). True: forced on (1). None: automatic (unset or anything else)."""
    value = os.environ.get("FLEXVPN_PROVIDER_MUTATIONS_ENABLED", "").strip()
    return {"0": False, "1": True}.get(value)


def ready_types(engine: Engine) -> frozenset[str]:
    """Automatic mode, per panel type (Issue #101): the enabled connection taking new services
    has its credentials configured, a completed compatibility check without error for its
    current address and slot, and a successful group (X-UI: inbound) synchronization. Per-write
    gates (restricted capabilities, presale checks) still apply to every operation."""
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from flexvpn.models import ProviderCompatibility, ProviderConnection

    with Session(engine) as session:
        rows = session.execute(
            select(ProviderConnection, ProviderCompatibility)
            .join(
                ProviderCompatibility,
                ProviderCompatibility.connection_id == ProviderConnection.id,
            )
            .where(ProviderConnection.enabled, ProviderConnection.new_services)
        ).all()
    return frozenset(
        connection.provider_type
        for connection, check in rows
        if provisioning.slot_configured(connection.secret_ref)
        and (check.endpoint, check.secret_ref) == (connection.endpoint, connection.secret_ref)
        and check.completed_at is not None
        and check.last_error_code is None
        and check.group_sync_success_at is not None
    )


def writes_ready(engine: Engine) -> bool:
    """At least one panel type is ready (see `ready_types`)."""
    return bool(ready_types(engine))


class Clients:
    """One keep-alive pool per panel origin, owned by the ops event loop."""

    def __init__(self, max_connections: int = PROVIDER_JOBS + POLL_JOBS) -> None:
        self._pools: dict[str, httpx.AsyncClient] = {}
        self._max = max_connections

    def factory(self, endpoint: str, secret_ref: str) -> PasarGuardAdapter:
        pool = self._pools.get(endpoint)
        if pool is None:
            pool = self._pools[endpoint] = pooled_client(max_connections=self._max)
        return provisioning.runtime_adapter(endpoint, secret_ref, client=pool)

    async def close(self) -> None:
        for pool in self._pools.values():
            await pool.aclose()
        self._pools.clear()


class Executor:
    """Bounded dispatch: provider writes and status polls have separate slots, so a burst
    of polls never delays a trial, purchase or link rotation, and vice versa."""

    def __init__(
        self,
        engine: Engine,
        factory: provisioning.AdapterFactory,
        *,
        mutations: bool | None,
        provider_jobs: int = PROVIDER_JOBS,
        poll_jobs: int = POLL_JOBS,
    ) -> None:
        self.engine, self.factory, self.switch = engine, factory, mutations
        self.provider_jobs, self.poll_jobs = provider_jobs, poll_jobs
        self._ready, self._ready_at = False, -READY_CHECK_SECONDS
        self.wake = asyncio.Event()
        self._provider: set[asyncio.Task[None]] = set()
        self._polls: dict[UUID, asyncio.Task[None]] = {}
        self._compat: asyncio.Task[None] | None = None
        self._compat_due_at = 0.0

    async def mutations(self) -> bool:
        """The operator switch, else automatic readiness (re-read at most every 30 seconds)."""
        if self.switch is not None:
            return self.switch
        if time.monotonic() - self._ready_at >= READY_CHECK_SECONDS:
            types = await asyncio.to_thread(ready_types, self.engine)
            # One panel that is not ready never holds back the other one's work.
            provisioning.READY_TYPES = types
            self._ready = bool(types)
            self._ready_at = time.monotonic()
        return self._ready

    async def _check(self, connection_id: UUID) -> None:
        try:
            await provider_compatibility.run_check(
                self.engine, connection_id, self.factory, trigger="auto"
            )
        except (LookupError, ValueError):
            return  # busy, changed or removed meanwhile; the next sweep decides again

    def _spawn(self, name: str, work: Awaitable[None]) -> asyncio.Task[None]:
        async def run() -> None:
            started = time.perf_counter()
            try:
                await work
            except Exception:
                # Handlers settle their own claims; this only keeps one fault from spreading.
                logger.exception("ops job %s failed", name)
            finally:
                elapsed = (time.perf_counter() - started) * 1000
                level = logging.DEBUG if name.startswith("poll:") else logging.INFO
                logger.log(level, "ops job %s %.0fms", name, elapsed)
                self.wake.set()

        return asyncio.create_task(run(), name=name)

    def _claims(self, limit: int) -> list[tuple[Claim, Handler]]:
        found: list[tuple[Claim, Handler]] = []
        for lease, event_types, paid_only, handler in WORK_CLASSES:
            if len(found) >= limit:
                break
            claims = claim_events(
                self.engine,
                limit=limit - len(found),
                lease=lease,
                event_types=event_types,
                ordinary_paid_orders=paid_only,
            )
            found += [(claim, handler) for claim in claims]
        return found

    def _due_polls(self, limit: int) -> list[UUID]:
        with Session(self.engine) as session:
            return list(
                session.scalars(
                    select(ProviderPoll.subscription_id)
                    .where(
                        ProviderPoll.next_poll_at <= datetime.now(UTC),
                        ProviderPoll.subscription_id.not_in(list(self._polls)),
                    )
                    .order_by(ProviderPoll.next_poll_at)  # manual refreshes are backdated
                    .limit(limit)
                )
            )

    async def _poll(self, subscription_id: UUID) -> None:
        try:
            observed = await provisioning.poll_subscription(
                self.engine, subscription_id, self.factory
            )
        except (ProviderError, ValueError):
            return  # recorded on the poll row with backoff
        if not observed:
            return
        from flexvpn import subscription_alerts

        # Alerts and auto-renew triggers need a fresh observation; evaluate while it is.
        await subscription_alerts.evaluate_fresh(self.engine, subscription_id, self.factory)

    async def dispatch(self, *, control_ok: Callable[[], bool] | None = None) -> int:
        """Do not launch newly claimed work if the executor lost its control session.

        Claiming and discovering due rows happen off-loop. The LISTEN task may fail during
        either database query; check again before scheduling AND at task entry. Previously
        claimed but unstarted intents are promptly released to the durable queue.
        """

        def active() -> bool:
            return control_ok is None or control_ok()

        async def release(claim: Claim) -> None:
            await asyncio.to_thread(
                settle,
                self.engine,
                claim,
                failure="provider_pending",
                retry_at=datetime.now(UTC) + timedelta(seconds=3),
            )

        async def guarded_claim(claim: Claim, handler: Handler) -> None:
            if not active():
                await release(claim)
                return
            await handler(self.engine, claim, self.factory)

        async def guarded_poll(subscription_id: UUID) -> None:
            if active():
                await self._poll(subscription_id)

        started = 0
        if not active():
            return 0
        free = self.provider_jobs - len(self._provider)
        if free > 0 and await self.mutations():
            for claim, handler in await asyncio.to_thread(self._claims, free):
                if not active():
                    await release(claim)
                    continue
                task = self._spawn(
                    f"{claim.event_type}:{claim.aggregate_id}", guarded_claim(claim, handler)
                )
                self._provider.add(task)
                task.add_done_callback(self._provider.discard)
                started += 1
        if (
            (self._compat is None or self._compat.done())
            and time.monotonic() >= self._compat_due_at
            and active()
        ):
            # Read-only, one connection at a time; due rows carry their own TTL and backoff.
            self._compat_due_at = time.monotonic() + COMPAT_SWEEP
            # A key rotated in the same slot (local keyed digest, no request) is checked first.
            due = await asyncio.to_thread(
                provider_compatibility.due_connections, self.engine, 1, self.factory
            )
            if due and active():
                self._compat = self._spawn(f"compat:{due[0]}", self._check(due[0]))
                started += 1
        free = self.poll_jobs - len(self._polls)
        if free > 0 and active():
            for subscription_id in await asyncio.to_thread(self._due_polls, free):
                if not active():
                    break
                task = self._spawn(f"poll:{subscription_id}", guarded_poll(subscription_id))
                self._polls[subscription_id] = task
                task.add_done_callback(partial(self._forget_poll, subscription_id))
                started += 1
        return started

    def _forget_poll(self, subscription_id: UUID, _: object) -> None:
        self._polls.pop(subscription_id, None)

    async def drain(self, timeout: float = DRAIN_SECONDS) -> None:
        tasks = [*self._provider, *self._polls.values()]
        if self._compat is not None and not self._compat.done():
            tasks.append(self._compat)
        if tasks:
            await asyncio.wait(tasks, timeout=timeout)


async def _acquire(
    engine: Engine, stopping: asyncio.Event
) -> psycopg.AsyncConnection[tuple[object, ...]] | None:
    """Standby until this process holds the executor lock; None when asked to stop."""
    announced = ""
    while not stopping.is_set():
        try:
            connection = await pg_wakeup.connect(engine)
            # A database restored to an older schema never gets this executor: it would hold
            # the key that an older worker image needs for its own provider sweep.
            cursor = await connection.execute(
                "SELECT CASE WHEN to_regprocedure('flexvpn_outbox_wakeup()') IS NULL THEN false"
                " ELSE pg_try_advisory_lock(%s, %s) END",
                EXECUTOR_LOCK,
            )
            row = await cursor.fetchone()
            if row and row[0]:
                logger.warning("ops executor active")
                return connection
            await connection.close()
            reason = "executor lock held elsewhere or schema not upgraded"
        except psycopg.Error:
            reason = "PostgreSQL unreachable"
        if announced != reason:
            logger.warning("ops standing by: %s", reason)
            announced = reason
        await pg_wakeup.wait(stopping, SWEEP_SECONDS)
    return None


def _heartbeat() -> None:
    with contextlib.suppress(OSError):
        HEARTBEAT.touch()


async def run(
    engine: Engine,
    factory: provisioning.AdapterFactory,
    *,
    mutations: bool | None,
    stopping: asyncio.Event,
    sweep_seconds: float = SWEEP_SECONDS,
) -> int:
    """Returns the process exit status: 0 after a requested stop, 1 after losing control."""
    control = await _acquire(engine, stopping)
    if control is None:
        return 0
    executor = Executor(engine, factory, mutations=mutations)
    listener = asyncio.create_task(pg_wakeup.listen(control, CHANNEL, executor.wake))
    # Issue #101: X-UI writes are possible only in this process and only while it holds the
    # executor lock; the scope ends with it (every other process builds read-only adapters).
    xui_service.set_writer(True)
    stop_wait = asyncio.create_task(stopping.wait())
    if mutations is False:
        logger.warning("provider mutations stopped; running read-only status polls only")
    status = 0
    try:
        while not stopping.is_set():
            if listener.done():
                error = None if listener.cancelled() else listener.exception()
                logger.error("ops lost its control connection; no new work starts: %r", error)
                status = 1
                break
            executor.wake.clear()
            try:
                await executor.dispatch(
                    control_ok=lambda: not listener.done() and not stopping.is_set()
                )
            except Exception:
                # A database outage: back off; durable claims and leases recover the work.
                logger.exception("ops dispatch failed")
                await pg_wakeup.wait(stopping, sweep_seconds)
                continue
            _heartbeat()
            waiter = asyncio.create_task(executor.wake.wait())
            await asyncio.wait(
                [waiter, listener, stop_wait],
                timeout=sweep_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            waiter.cancel()
    finally:
        await executor.drain()
        xui_service.set_writer(False)
        provisioning.READY_TYPES = None
        listener.cancel()
        stop_wait.cancel()
        with contextlib.suppress(Exception):
            await control.close()
    return status


def main() -> None:
    from flexvpn.settings import Settings

    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    logger.setLevel(logging.INFO)  # provider job timings; polls log at DEBUG
    settings = Settings()
    engine = create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        pool_size=2 * (PROVIDER_JOBS + POLL_JOBS) + 2,
        max_overflow=4,
        # Some handlers issue short synchronous statements on the loop; a lock wait that
        # never ends must fail (and be retried) instead of freezing every job.
        connect_args={"options": "-c lock_timeout=15s"},
    )
    clients = Clients()

    async def serve() -> int:
        stopping = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stopping.set)
        try:
            return await run(
                engine, clients.factory, mutations=mutations_enabled(), stopping=stopping
            )
        finally:
            await clients.close()

    status = asyncio.run(serve())
    engine.dispose()
    raise SystemExit(status)


if __name__ == "__main__":
    main()
