# ruff: noqa: F811
"""Stage 1A: worker failures are logged safely and one lost claim never stops a batch.

Synthetic data only. The worker tasks run without Celery against the test database.
"""

import logging
from datetime import UTC, datetime, timedelta

from pydantic import SecretStr
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_payments import data, setup, submit  # noqa: F401
from test_sms_settlement import ACCOUNT, body, deliver, new_attempt, sms_setup  # noqa: F401

from flexvpn import customer_controls, payment_matching, worker
from flexvpn.models import (
    AcceptedPayment,
    JournalEntry,
    OrderSettlement,
    OutboxEvent,
    ServiceOrder,
    SmsEvidenceConsumption,
    SmsProcessing,
)
from flexvpn.settings import Settings

# Distinctive synthetic markers that must never reach a log line.
SECRET_TEXT = "synthetic-sms-body-marker-7731"
SECRET_PARAM = "synthetic-sql-parameter-4412"


def use_worker(monkeypatch, engine, root):
    monkeypatch.setattr(
        worker,
        "settings",
        Settings(
            database_url=SecretStr(engine.url.render_as_string(hide_password=False)),
            private_storage_root=root,
        ),
    )


def job(session, kind, aggregate_id):
    return session.scalar(
        select(OutboxEvent).where(
            OutboxEvent.event_type == kind, OutboxEvent.aggregate_id == aggregate_id
        )
    )


def expire_claim(engine, event_id):
    """What a slow handler sees: its lease ran out before the result was recorded."""
    with engine.begin() as connection:
        connection.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id == event_id)
            .values(claim_until=func.clock_timestamp() - timedelta(seconds=1))
        )


def sensitive_failure():
    """A database error whose message embeds a statement parameter and an SMS-like body."""
    try:
        raise ValueError(f"inner detail {SECRET_TEXT}")
    except ValueError as inner:
        raise IntegrityError(
            "INSERT INTO sms_events (body) VALUES (%(body)s)", {"body": SECRET_PARAM}, inner
        ) from inner


def all_log_text(caplog):
    parts = []
    for record in caplog.records:
        parts.append(record.getMessage())
        parts.append(logging.Formatter().format(record))
    return "\n".join(parts)


def test_worker_engine_hides_sql_parameters(engine, monkeypatch, tmp_path):
    use_worker(monkeypatch, engine, tmp_path)
    worker_engine = worker._engine()
    assert worker_engine.hide_parameters is True
    try:
        with worker_engine.connect() as connection:
            # PostgreSQL's own message never quotes this parameter; SQLAlchemy's dump would.
            connection.execute(text("SELECT :value, 1 / 0"), {"value": SECRET_PARAM})
    except Exception as error:  # noqa: BLE001 - the message itself is what is checked
        assert SECRET_PARAM not in str(error)
        assert "hidden due to hide_parameters" in str(error)
    else:
        raise AssertionError("the division must fail")


def test_safe_trace_keeps_classes_and_frames_without_messages():
    try:
        sensitive_failure()
    except IntegrityError as error:
        trace = worker._safe_trace(error)
    assert "sqlalchemy.exc.IntegrityError at" in trace
    assert "caused by builtins.ValueError at" in trace
    assert "test_worker_failures.py:" in trace and ":sensitive_failure" in trace
    for secret in (SECRET_TEXT, SECRET_PARAM, "INSERT INTO", "inner detail"):
        assert secret not in trace


def test_payment_failure_is_logged_without_sensitive_data(
    engine, setup, data, sms_setup, monkeypatch, caplog
):
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    event_id = deliver(
        engine, setup, sms_setup, body=body(view.expected_amount_rial), process=False
    )
    use_worker(monkeypatch, engine, setup.files.storage.root)

    def failing(engine_, files, identity):
        sensitive_failure()

    monkeypatch.setattr(payment_matching, "process_event", failing)
    caplog.set_level(logging.DEBUG)
    before = datetime.now(UTC)
    worker.payment_operations.run()

    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1
    record = errors[0]
    assert record.name == "flexvpn.worker" and record.exc_info is None
    with Session(engine) as s:
        outbox = job(s, "sms.process", event_id)
        assert outbox.status == "failed"
        assert outbox.error_code == "payment.processing_failed"
        assert outbox.attempt_count == 1 and outbox.claim_token is None
        # The unchanged 60-second retry interval.
        assert before + timedelta(seconds=55) <= outbox.available_at
        assert outbox.available_at <= datetime.now(UTC) + timedelta(seconds=65)
        assert s.scalar(select(func.count()).select_from(AcceptedPayment)) == 0
    fields = record.flexvpn_event
    assert fields == {
        "task": "payment_operations",
        "event_id": str(outbox.id),
        "event_type": "sms.process",
        "aggregate_id": str(event_id),
        "attempt_count": 1,
        "exception_class": "sqlalchemy.exc.IntegrityError",
        "traceback": fields["traceback"],
    }
    message = record.getMessage()
    for value in (str(outbox.id), str(event_id), "sms.process", "IntegrityError"):
        assert value in message
    assert "caused by builtins.ValueError" in message
    logged = all_log_text(caplog)
    for secret in (
        SECRET_TEXT,
        SECRET_PARAM,
        ACCOUNT,
        f"{view.expected_amount_rial:,}",
        "INSERT INTO",
    ):
        assert secret not in logged


def test_expired_claim_does_not_stop_payment_batch_and_reclaim_is_idempotent(
    engine, setup, data, sms_setup, monkeypatch, caplog
):
    order, view = new_attempt(engine, data, monkeypatch)
    order = order.id
    submit(engine, setup, data, view)
    credit = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial), process=False)
    unrelated = deliver(engine, setup, sms_setup, body="synthetic unsupported text", process=False)
    use_worker(monkeypatch, engine, setup.files.storage.root)
    with Session(engine) as s:
        credit_job = job(s, "sms.process", credit).id

    original = payment_matching.process_event
    calls = []

    def slow(engine_, files, identity):
        calls.append(identity)
        result = original(engine_, files, identity)
        if identity == credit and calls.count(credit) == 1:
            expire_claim(engine, credit_job)
        return result

    monkeypatch.setattr(payment_matching, "process_event", slow)
    caplog.set_level(logging.WARNING)
    worker.payment_operations.run()  # used to raise "Claim is stale or expired" here

    assert calls == [credit, unrelated]
    lost = [r for r in caplog.records if "claim expired before settlement" in r.getMessage()]
    assert len(lost) == 1 and str(credit_job) in lost[0].getMessage()
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    with Session(engine) as s:
        first = s.get(OutboxEvent, credit_job)
        # Lost ownership is not a completion: the event stays claimable.
        assert first.status == "processing" and first.completed_at is None
        assert job(s, "sms.process", unrelated).status == "completed"
        assert s.get(ServiceOrder, order).status == "paid"
        effects = [
            s.scalar(select(func.count()).select_from(model))
            for model in (AcceptedPayment, OrderSettlement, SmsEvidenceConsumption, JournalEntry)
        ]
        fulfilment = s.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.event_type == "order.fulfillment_requested")
        )

    worker.payment_operations.run()  # the expired claim is taken again and deduplicated
    assert calls == [credit, unrelated, credit]
    with Session(engine) as s:
        first = s.get(OutboxEvent, credit_job)
        assert (first.status, first.attempt_count, first.error_code) == ("completed", 2, None)
        assert s.get(SmsProcessing, credit).outcome == "SETTLED"
        assert effects[:3] == [1, 1, 1]
        assert [
            s.scalar(select(func.count()).select_from(model))
            for model in (AcceptedPayment, OrderSettlement, SmsEvidenceConsumption, JournalEntry)
        ] == effects
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "order.fulfillment_requested")
            )
            == fulfilment
            == 1
        )


def test_failure_with_expired_claim_is_retried_by_reclaim(
    engine, setup, data, sms_setup, monkeypatch, caplog
):
    first = deliver(engine, setup, sms_setup, body="synthetic unsupported one", process=False)
    second = deliver(engine, setup, sms_setup, body="synthetic unsupported two", process=False)
    use_worker(monkeypatch, engine, setup.files.storage.root)
    with Session(engine) as s:
        first_job = job(s, "sms.process", first).id
    original = payment_matching.process_event

    def failing_slowly(engine_, files, identity):
        if identity == first:
            expire_claim(engine, first_job)
            raise RuntimeError(SECRET_TEXT)
        return original(engine_, files, identity)

    monkeypatch.setattr(payment_matching, "process_event", failing_slowly)
    caplog.set_level(logging.WARNING)
    worker.payment_operations.run()
    assert len([r for r in caplog.records if r.levelno >= logging.ERROR]) == 1
    assert len([r for r in caplog.records if "claim expired" in r.getMessage()]) == 1
    assert SECRET_TEXT not in all_log_text(caplog)
    with Session(engine) as s:
        # The stale failure did not overwrite the claim; the event is reclaimed, not dropped.
        lost = s.get(OutboxEvent, first_job)
        assert lost.status == "processing" and lost.error_code is None
        assert job(s, "sms.process", second).status == "completed"
    monkeypatch.setattr(payment_matching, "process_event", original)
    worker.payment_operations.run()
    with Session(engine) as s:
        done = s.get(OutboxEvent, first_job)
        assert (done.status, done.attempt_count) == ("completed", 2)


def broadcast(engine, actor, key):
    with Session(engine) as s, s.begin():
        return customer_controls.create_broadcast(
            s, actor, key=key, audience="all", message="اطلاعیهٔ آزمایشی"
        )


def deliveries(engine):
    with Session(engine) as s:
        return s.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.event_type == "broadcast.deliver")
        )


def test_customer_batch_logs_failures_and_survives_lost_claims(
    engine, data, phase2_owner, monkeypatch, caplog, tmp_path
):
    admin = phase2_owner.principal
    failing_job, slow_job, plain_job = (
        broadcast(engine, admin, key) for key in ("failing", "slow", "plain")
    )
    use_worker(monkeypatch, engine, tmp_path)
    with Session(engine) as s:
        slow_event = job(s, "broadcast.expand", slow_job).id
        failing_event = job(s, "broadcast.expand", failing_job).id
    original = customer_controls.expand_broadcast
    calls = []

    def expand(session, job_id, **kwargs):
        calls.append(job_id)
        if job_id == failing_job and calls.count(job_id) == 1:
            sensitive_failure()
        result = original(session, job_id, **kwargs)
        if job_id == slow_job and calls.count(job_id) == 1:
            session.flush()
            expire_claim(engine, slow_event)
        return result

    monkeypatch.setattr(customer_controls, "expand_broadcast", expand)
    caplog.set_level(logging.WARNING)
    worker.customer_operations.run()

    assert sorted(map(str, calls)) == sorted(map(str, (failing_job, slow_job, plain_job)))
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert errors[0].flexvpn_event["event_id"] == str(failing_event)
    assert errors[0].flexvpn_event["event_type"] == "broadcast.expand"
    assert errors[0].flexvpn_event["aggregate_id"] == str(failing_job)
    assert errors[0].flexvpn_event["task"] == "customer_operations"
    assert len([r for r in caplog.records if "claim expired" in r.getMessage()]) == 1
    logged = all_log_text(caplog)
    assert SECRET_TEXT not in logged and SECRET_PARAM not in logged
    with Session(engine) as s:
        failed = s.get(OutboxEvent, failing_event)
        assert (failed.status, failed.error_code) == ("failed", "broadcast.expansion_failed")
        assert s.get(OutboxEvent, slow_event).status == "processing"
        assert job(s, "broadcast.expand", plain_job).status == "completed"
    queued = deliveries(engine)
    assert queued > 0

    # The lost claim is reclaimed; expanding a complete broadcast again queues nothing new.
    worker.customer_operations.run()
    with Session(engine) as s:
        reclaimed = s.get(OutboxEvent, slow_event)
        assert (reclaimed.status, reclaimed.attempt_count) == ("completed", 2)
    assert deliveries(engine) == queued
    # The failed one waits for its unchanged 60-second retry, then expands exactly once.
    with engine.begin() as connection:
        connection.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id == failing_event)
            .values(available_at=func.clock_timestamp())
        )
    worker.customer_operations.run()
    with Session(engine) as s:
        assert s.get(OutboxEvent, failing_event).status == "completed"
    assert deliveries(engine) == queued + queued // 2


def test_a_promotional_expiry_fault_never_stops_broadcasts(
    engine, data, phase2_owner, monkeypatch, caplog, tmp_path
):
    """Pre-sale review: each step of the customer batch fails on its own."""
    from flexvpn import promotions

    job_id = broadcast(engine, phase2_owner.principal, "after-expiry-fault")
    use_worker(monkeypatch, engine, tmp_path)
    monkeypatch.setattr(promotions, "expire_promotional_batch", lambda session: sensitive_failure())
    caplog.set_level(logging.WARNING)
    worker.customer_operations.run()
    with Session(engine) as s:
        assert job(s, "broadcast.expand", job_id).status == "completed"
    assert deliveries(engine) > 0
    logged = all_log_text(caplog)
    assert "Promotional expiry failed" in logged
    assert SECRET_TEXT not in logged and SECRET_PARAM not in logged


def test_a_payment_maintenance_fault_never_stops_bank_sms_processing(
    engine, setup, data, sms_setup, monkeypatch, caplog
):
    """Pre-sale review: a fault in the periodic payment maintenance (e.g. one overdue attempt)
    is logged without its text and the queued bank SMS are still processed."""
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    event_id = deliver(
        engine, setup, sms_setup, body=body(view.expected_amount_rial), process=False
    )
    use_worker(monkeypatch, engine, setup.files.storage.root)
    monkeypatch.setattr(payment_matching, "maintenance", lambda session: sensitive_failure())
    caplog.set_level(logging.WARNING)
    worker.payment_operations.run()
    with Session(engine) as s:
        assert job(s, "sms.process", event_id).status == "completed"
        assert s.get(SmsProcessing, event_id).outcome == "SETTLED"
    logged = all_log_text(caplog)
    assert "Payment maintenance failed" in logged
    assert SECRET_TEXT not in logged and SECRET_PARAM not in logged
