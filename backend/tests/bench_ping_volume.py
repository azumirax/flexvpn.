"""Ping volume cost (owner condition 4, 2026-10-21; not part of the default suite).

One phone-day of authenticated stock Pings at the fixed 45 s interval (86,400 / 45 = 1,920),
ingested through the real gateway path, then one worker pass over the jobs they queued:

    BENCH_OUT=<dir> BENCH_PINGS=1920 uv run pytest -q tests/bench_ping_volume.py

Reports DB growth per table (heap + indexes + TOAST), private-storage bytes (logical and
allocated blocks), queued jobs, ingest latency and worker time. Synthetic device and key only.
"""

import hashlib
import hmac
import json
import os
import statistics
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from test_payments import setup  # noqa: F401
from test_sms_settlement import KEY, raw_event, sms_setup  # noqa: F401

from flexvpn.models import OutboxEvent
from flexvpn.outbox import acknowledge, claim_events
from flexvpn.payment_matching import maintenance, process_event
from flexvpn.sms_gateway import ingest

TABLES = (
    "sms_events",
    "stored_files",
    "outbox_events",
    "sms_devices",
    "sms_device_pings",
    "sms_processing",
    "sms_connectivity_incidents",
)


def sizes(engine):
    with engine.connect() as connection:
        present = set(
            connection.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
        )
        return {
            table: connection.scalar(text(f"SELECT pg_total_relation_size('{table}')"))
            for table in TABLES
            if table in present
        }


def storage(root: Path):
    logical = allocated = count = 0
    for path in root.rglob("*"):
        if path.is_file():
            stat = path.stat()
            logical, allocated, count = (
                logical + stat.st_size,
                allocated + stat.st_blocks * 512,
                count + 1,
            )
    return {"files": count, "logical_bytes": logical, "allocated_bytes": allocated}


def jobs(engine):
    with Session(engine) as session:
        return dict(
            session.execute(
                select(OutboxEvent.event_type, func.count()).group_by(OutboxEvent.event_type)
            ).all()
        )


def test_one_phone_day_of_pings(engine, setup, sms_setup, tmp_path):  # noqa: F811
    pings = int(os.environ.get("BENCH_PINGS", "1920"))
    root = tmp_path / "private"
    with engine.begin() as connection:
        connection.execute(text("ANALYZE"))
    before = sizes(engine), storage(root), jobs(engine)
    latencies = []
    for _ in range(pings):
        raw = raw_event(event="system:ping", event_id=str(uuid4()))
        stamp = str(int(datetime.now(UTC).timestamp()))
        signature = hmac.new(KEY, raw + stamp.encode(), hashlib.sha256).hexdigest()
        started = time.perf_counter()
        ingest(
            engine, setup.files, sms_setup, raw, timestamp=stamp, signature=signature, https=True
        )
        latencies.append(time.perf_counter() - started)
    after_ingest = sizes(engine), storage(root), jobs(engine)
    started = time.perf_counter()
    processed = 0
    while claims := claim_events(
        engine, limit=50, lease=timedelta(minutes=5), event_types=("sms.process",)
    ):
        for claim in claims:
            process_event(engine, setup.files, claim.aggregate_id)
            acknowledge(engine, claim)
            processed += 1
    worker_seconds = time.perf_counter() - started
    started = time.perf_counter()
    with Session(engine) as session, session.begin():
        maintenance(session)
    maintenance_seconds = time.perf_counter() - started
    after = sizes(engine), storage(root)
    raw_bytes = len(raw_event(event="system:ping"))
    result = {
        "pings": pings,
        "raw_ping_bytes": raw_bytes,
        "db_bytes_after_ingest": {
            t: after_ingest[0][t] - before[0].get(t, 0) for t in after_ingest[0]
        },
        "db_bytes_after_worker": {t: after[0][t] - before[0].get(t, 0) for t in after[0]},
        "storage": {k: after[1][k] - before[1][k] for k in before[1]},
        "jobs_queued": {
            k: after_ingest[2].get(k, 0) - before[2].get(k, 0) for k in after_ingest[2]
        },
        "jobs_processed": processed,
        "ingest_ms": {
            "p50": round(statistics.median(latencies) * 1000, 2),
            "p95": round(sorted(latencies)[int(len(latencies) * 0.95) - 1] * 1000, 2),
            "max": round(max(latencies) * 1000, 2),
        },
        "worker_seconds_for_ping_jobs": round(worker_seconds, 3),
        "maintenance_pass_ms": round(maintenance_seconds * 1000, 2),
    }
    out = Path(os.environ.get("BENCH_OUT", "bench-ping-volume"))
    out.mkdir(parents=True, exist_ok=True)
    (out / "ping-volume.json").write_text(json.dumps(result, indent=1))
    print(json.dumps(result, indent=1))
