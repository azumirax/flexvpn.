import contextlib
import threading
from collections.abc import Iterator
from pathlib import Path

from celery import Celery
from celery.signals import task_postrun, worker_process_init, worker_ready
from sqlalchemy import Engine, create_engine, text

from flexvpn.settings import Settings

settings = Settings()
app = Celery("flexvpn", broker=settings.redis_url.get_secret_value())
app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    timezone="UTC",
)

# Redis is only a wakeup transport. Durable work and retries remain in PostgreSQL.
app.conf.beat_schedule = {
    "payment-operations": {"task": "flexvpn.payment_operations", "schedule": 30.0},
    "customer-operations": {"task": "flexvpn.customer_operations", "schedule": 60.0},
    "subscription-operations": {"task": "flexvpn.subscription_operations", "schedule": 60.0},
    "backup-operations": {"task": "flexvpn.backup_operations", "schedule": 60.0},
}

# Liveness for the container healthcheck: refreshed whenever a task finishes (beat sends the
# payment task every 30 seconds), so a stale file means beat, broker or pool stopped working.
HEARTBEAT = Path("/tmp/flexvpn-worker-heartbeat")
# Two-key advisory locks live in a key space separate from the single-key financial locks.
TASK_LOCK_CLASS = 830010
TASK_LOCKS = {"payment": 1, "customer": 2, "subscription": 3, "backup": 4}

_engines: dict[str, Engine] = {}
_engines_lock = threading.Lock()


def _engine() -> Engine:
    """One pooled engine per worker process (created after fork) instead of one per run."""
    url = settings.database_url.get_secret_value()
    with _engines_lock:
        engine = _engines.get(url)
        if engine is None:
            engine = _engines[url] = create_engine(url, pool_pre_ping=True, pool_size=2)
        return engine


@worker_process_init.connect  # type: ignore[untyped-decorator]
def _forget_inherited_engines(**_: object) -> None:
    # A forked child must never reuse its parent's pooled connections.
    for engine in _engines.values():
        engine.dispose(close=False)
    _engines.clear()


@worker_ready.connect  # type: ignore[untyped-decorator]
@task_postrun.connect  # type: ignore[untyped-decorator]
def _heartbeat(**_: object) -> None:
    with contextlib.suppress(OSError):
        HEARTBEAT.touch()


@contextlib.contextmanager
def _exclusive(engine: Engine, name: str) -> Iterator[bool]:
    """Yield False when the same task is still running elsewhere; that run is then skipped.

    Durable work is claimed in PostgreSQL, so skipping an overlapping run loses nothing and
    keeps a slow run from occupying every worker slot. The schedule itself is unchanged.
    """
    with engine.connect() as connection:
        acquired = bool(
            connection.scalar(
                text("SELECT pg_try_advisory_lock(:a, :b)"),
                {"a": TASK_LOCK_CLASS, "b": TASK_LOCKS[name]},
            )
        )
        connection.commit()
        try:
            yield acquired
        finally:
            if acquired:
                try:
                    connection.execute(
                        text("SELECT pg_advisory_unlock(:a, :b)"),
                        {"a": TASK_LOCK_CLASS, "b": TASK_LOCKS[name]},
                    )
                    connection.commit()
                except Exception:
                    # Closing the invalidated connection ends the session and its lock; do not
                    # mask the task's own outcome with the unlock failure.
                    connection.invalidate()


@app.task(name="flexvpn.backup_operations")  # type: ignore[untyped-decorator]
def backup_operations() -> None:
    """Queued/scheduled backups (DB-locked, one at a time) and optional Telegram delivery."""
    from flexvpn.backups import process, telegram_sender

    engine = _engine()
    with _exclusive(engine, "backup") as acquired:
        if acquired:
            process(engine, settings, telegram_sender(settings))


@app.task(name="flexvpn.subscription_operations")  # type: ignore[untyped-decorator]
def subscription_operations() -> None:
    from flexvpn.subscription_alerts import maintenance

    engine = _engine()
    with _exclusive(engine, "subscription") as acquired:
        if not acquired:
            return
        maintenance(engine)
        import os

        from flexvpn.provisioning import maintenance as provider_maintenance

        if os.environ.get("FLEXVPN_PROVIDER_MUTATIONS_ENABLED") == "1":
            from flexvpn.paid_fulfillment import maintenance as paid_maintenance

            paid_maintenance(engine)
            provider_maintenance(engine)
            from flexvpn.service_lifecycle import revocation_maintenance

            revocation_maintenance(engine)


@app.task(name="flexvpn.payment_operations")  # type: ignore[untyped-decorator]
def payment_operations() -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy.orm import Session

    from flexvpn.outbox import acknowledge, claim_events
    from flexvpn.payment_matching import maintenance, process_event, reevaluate_attempt
    from flexvpn.storage import FileService, LocalPrivateStorage

    engine = _engine()
    files = FileService(engine, LocalPrivateStorage(settings.private_storage_root))
    with _exclusive(engine, "payment") as acquired:
        if not acquired:
            return
        with Session(engine) as session, session.begin():
            maintenance(session)
        claims = claim_events(
            engine,
            limit=50,
            lease=timedelta(minutes=5),
            event_types=("sms.process", "payment.reevaluate"),
        )
        for claim in claims:
            try:
                if claim.event_type == "sms.process":
                    process_event(engine, files, claim.aggregate_id)
                else:
                    with Session(engine) as session, session.begin():
                        reevaluate_attempt(session, claim.aggregate_id)
            except Exception:
                acknowledge(
                    engine,
                    claim,
                    failure="payment.processing_failed",
                    retry_at=datetime.now(UTC) + timedelta(seconds=60),
                )
            else:
                acknowledge(engine, claim)


@app.task(name="flexvpn.customer_operations")  # type: ignore[untyped-decorator]
def customer_operations() -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy.orm import Session

    from flexvpn.customer_controls import expand_broadcast
    from flexvpn.outbox import acknowledge, claim_events
    from flexvpn.promotions import expire_promotional_batch

    engine = _engine()
    with _exclusive(engine, "customer") as acquired:
        if not acquired:
            return
        with Session(engine) as session, session.begin():
            expire_promotional_batch(session)
        for claim in claim_events(
            engine, limit=20, lease=timedelta(minutes=2), event_types=("broadcast.expand",)
        ):
            try:
                with Session(engine) as session, session.begin():
                    expand_broadcast(session, claim.aggregate_id)
            except Exception:
                acknowledge(
                    engine,
                    claim,
                    failure="broadcast.expansion_failed",
                    retry_at=datetime.now(UTC) + timedelta(seconds=60),
                )
            else:
                acknowledge(engine, claim)
