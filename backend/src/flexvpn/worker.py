import contextlib
import logging
import threading
import traceback
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from celery import Celery
from celery.signals import task_postrun, worker_process_init, worker_ready
from sqlalchemy import Engine, create_engine, text

from flexvpn.settings import Settings

if TYPE_CHECKING:
    from flexvpn.outbox import Claim

logger = logging.getLogger(__name__)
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
    # Issue #102: bounded provider history and expired payment-page sessions (data_retention).
    "data-retention": {"task": "flexvpn.data_retention", "schedule": 600.0},
}

# Liveness for the container healthcheck: refreshed whenever a task finishes (beat sends the
# payment task every 30 seconds), so a stale file means beat, broker or pool stopped working.
HEARTBEAT = Path("/tmp/flexvpn-worker-heartbeat")
# Two-key advisory locks live in a key space separate from the single-key financial locks.
# Key 3 belongs to the `flexvpn.ops` provider executor (the pre-P5 provider task used it), so
# alerts take key 5 and an old worker image left running cannot start provider writes.
TASK_LOCK_CLASS = 830010
TASK_LOCKS = {"payment": 1, "customer": 2, "backup": 4, "alerts": 5, "retention": 6}

_engines: dict[str, Engine] = {}
_engines_lock = threading.Lock()


def _engine() -> Engine:
    """One pooled engine per worker process (created after fork) instead of one per run."""
    url = settings.database_url.get_secret_value()
    with _engines_lock:
        engine = _engines.get(url)
        if engine is None:
            # Parameters can carry SMS text, receipt and customer data; keep them out of errors.
            engine = _engines[url] = create_engine(
                url, pool_pre_ping=True, pool_size=2, hide_parameters=True
            )
        return engine


def _class_name(error: BaseException) -> str:
    return f"{type(error).__module__}.{type(error).__qualname__}"


def _safe_trace(error: BaseException) -> str:
    """Exception classes and frame locations only: messages, arguments and source lines can
    embed SMS bodies, receipts, customer or bank data and SQL parameters, so none is kept."""
    chain: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen and len(chain) < 5:
        seen.add(id(current))
        frames = " <- ".join(
            f"{Path(frame.f_code.co_filename).name}:{line}:{frame.f_code.co_name}"
            for frame, line in reversed(list(traceback.walk_tb(current.__traceback__)))
        )
        name = _class_name(current)
        chain.append(f"{name} at {frames}" if frames else name)
        current = current.__cause__ or (
            None if current.__suppress_context__ else current.__context__
        )
    return " | caused by ".join(chain)


def _log_failure(task: str, claim: "Claim", error: Exception) -> None:
    fields = {
        "task": task,
        "event_id": str(claim.event_id),
        "event_type": claim.event_type,
        "aggregate_id": str(claim.aggregate_id),
        "attempt_count": claim.attempt_count,
        "exception_class": _class_name(error),
        "traceback": _safe_trace(error),
    }
    # No exc_info: the standard formatter would print the raw exception message.
    logger.error(
        "Worker event failed task=%(task)s event_id=%(event_id)s event_type=%(event_type)s "
        "aggregate_id=%(aggregate_id)s attempt_count=%(attempt_count)d "
        "exception_class=%(exception_class)s traceback=%(traceback)s",
        fields,
        extra={"flexvpn_event": fields},
    )


def _log_lost_claim(task: str, claim: "Claim") -> None:
    # Not a completion: another run reclaims the event and its consumer deduplicates.
    logger.warning(
        "Worker claim expired before settlement; the event will be reclaimed "
        "task=%s event_id=%s event_type=%s aggregate_id=%s attempt_count=%d",
        task,
        claim.event_id,
        claim.event_type,
        claim.aggregate_id,
        claim.attempt_count,
    )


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


@app.task(name="flexvpn.data_retention")  # type: ignore[untyped-decorator]
def data_retention() -> None:
    """One bounded retention round (one instance at a time; a busy service waits a round)."""
    from flexvpn import data_retention as retention
    from flexvpn.storage import FileService, LocalPrivateStorage

    engine = _engine()
    with _exclusive(engine, "retention") as acquired:
        if acquired:
            retention.run(
                engine,
                init_data_max_age=settings.telegram_init_data_max_age_seconds,
                files=FileService(engine, LocalPrivateStorage(settings.private_storage_root)),
            )


@app.task(name="flexvpn.subscription_operations")  # type: ignore[untyped-decorator]
def subscription_operations() -> None:
    """Usage/time alerts, expiry notices and auto-renew evaluation only.

    Every PasarGuard write and status poll runs in the separate `flexvpn.ops` service, the
    single authoritative provider executor; this worker never calls the provider for writes.
    """
    from flexvpn.subscription_alerts import maintenance

    engine = _engine()
    with _exclusive(engine, "alerts") as acquired:
        if acquired:
            maintenance(engine)


@app.task(name="flexvpn.payment_operations")  # type: ignore[untyped-decorator]
def payment_operations() -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy.orm import Session

    from flexvpn.outbox import claim_events, settle
    from flexvpn.payment_matching import maintenance, process_event, reevaluate_attempt
    from flexvpn.storage import FileService, LocalPrivateStorage

    engine = _engine()
    files = FileService(engine, LocalPrivateStorage(settings.private_storage_root))
    with _exclusive(engine, "payment") as acquired:
        if not acquired:
            return
        try:  # a maintenance fault never stops the bank SMS and receipt work below
            with Session(engine) as session, session.begin():
                maintenance(session)
        except Exception as error:
            logger.error(
                "Payment maintenance failed exception_class=%s traceback=%s",
                _class_name(error),
                _safe_trace(error),
            )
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
            except Exception as error:
                _log_failure("payment_operations", claim, error)
                settled = settle(
                    engine,
                    claim,
                    failure="payment.processing_failed",
                    retry_at=datetime.now(UTC) + timedelta(seconds=60),
                )
            else:
                settled = settle(engine, claim)
            if not settled:
                _log_lost_claim("payment_operations", claim)


@app.task(name="flexvpn.customer_operations")  # type: ignore[untyped-decorator]
def customer_operations() -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy.orm import Session

    from flexvpn.customer_controls import expand_broadcast
    from flexvpn.outbox import claim_events, settle
    from flexvpn.promotions import expire_promotional_batch
    from flexvpn.scheduled_reports import enqueue_due

    engine = _engine()
    with _exclusive(engine, "customer") as acquired:
        if not acquired:
            return
        # Each step fails on its own: an expiry fault never stops broadcasts or reports.
        try:
            with Session(engine) as session, session.begin():
                expire_promotional_batch(session)
        except Exception as error:
            logger.error(
                "Promotional expiry failed exception_class=%s traceback=%s",
                _class_name(error),
                _safe_trace(error),
            )
        for claim in claim_events(
            engine, limit=20, lease=timedelta(minutes=2), event_types=("broadcast.expand",)
        ):
            try:
                with Session(engine) as session, session.begin():
                    expand_broadcast(session, claim.aggregate_id)
            except Exception as error:
                _log_failure("customer_operations", claim, error)
                settled = settle(
                    engine,
                    claim,
                    failure="broadcast.expansion_failed",
                    retry_at=datetime.now(UTC) + timedelta(seconds=60),
                )
            else:
                settled = settle(engine, claim)
            if not settled:
                _log_lost_claim("customer_operations", claim)
        # Spec §3.2: queue the business report of a period that just ended (once per period).
        try:
            with Session(engine) as session, session.begin():
                enqueue_due(session)
        except Exception as error:
            logger.error(
                "Business report scheduling failed exception_class=%s traceback=%s",
                _class_name(error),
                _safe_trace(error),
            )
