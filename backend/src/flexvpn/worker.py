from celery import Celery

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


@app.task(name="flexvpn.backup_operations")  # type: ignore[untyped-decorator]
def backup_operations() -> None:
    """Queued/scheduled backups (DB-locked, one at a time) and optional Telegram delivery."""
    from sqlalchemy import create_engine

    from flexvpn.backups import process, telegram_sender

    engine = create_engine(settings.database_url.get_secret_value())
    try:
        process(engine, settings, telegram_sender(settings))
    finally:
        engine.dispose()


@app.task(name="flexvpn.subscription_operations")  # type: ignore[untyped-decorator]
def subscription_operations() -> None:
    from sqlalchemy import create_engine

    from flexvpn.subscription_alerts import maintenance

    engine = create_engine(settings.database_url.get_secret_value())
    try:
        maintenance(engine)
        import os

        from flexvpn.provisioning import maintenance as provider_maintenance

        if os.environ.get("FLEXVPN_PROVIDER_MUTATIONS_ENABLED") == "1":
            from flexvpn.paid_fulfillment import maintenance as paid_maintenance

            paid_maintenance(engine)
            provider_maintenance(engine)
            from flexvpn.service_lifecycle import revocation_maintenance

            revocation_maintenance(engine)
    finally:
        engine.dispose()


@app.task(name="flexvpn.payment_operations")  # type: ignore[untyped-decorator]
def payment_operations() -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from flexvpn.outbox import acknowledge, claim_events
    from flexvpn.payment_matching import maintenance, process_event, reevaluate_attempt
    from flexvpn.storage import FileService, LocalPrivateStorage

    engine = create_engine(settings.database_url.get_secret_value())
    files = FileService(engine, LocalPrivateStorage(settings.private_storage_root))
    try:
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
    finally:
        engine.dispose()


@app.task(name="flexvpn.customer_operations")  # type: ignore[untyped-decorator]
def customer_operations() -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from flexvpn.customer_controls import expand_broadcast
    from flexvpn.outbox import acknowledge, claim_events
    from flexvpn.promotions import expire_promotional_batch

    engine = create_engine(settings.database_url.get_secret_value())
    try:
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
    finally:
        engine.dispose()
