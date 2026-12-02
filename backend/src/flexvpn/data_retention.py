"""Bounded history: each service keeps its latest provider state and its evidence (Issue #102).

Runs from the worker's maintenance schedule (`flexvpn.data_retention`, one instance by
advisory lock), in small batches so locks, WAL and autovacuum stay bounded:

- usage snapshots first, then provider observations (an observation a usage row refers to
  becomes removable only after that row), per service, inside that service's provider mutex
  (`pg_try_advisory_xact_lock`, the key provider operations and revocations hold), so it never
  runs while a provider read or paid mutation of the same service is in flight; a busy service
  is skipped until the next round. What may go is decided by the database functions of
  migration 0044, which the DELETE triggers enforce again, so this code cannot remove evidence
  even by mistake;
- services that no longer poll (expired, disabled, removed) are cleaned up the same way: the
  candidate query looks at every service with removable rows, not only polled ones;
- rows from before retention was installed (the backlog) go only after a verified backup
  finished after the installation; that backup is held from backup retention until the
  backlog is gone and `BACKUP_HOLD` has passed;
- expired payment-page sessions are removed once `telegram_init_data_max_age_seconds` plus 30
  minutes have passed after their expiry (their initData can no longer authenticate anyway),
  except the first session of each payment attempt: payment attribution treats a session as
  proof that the customer saw the card and amount (`payments.unpaid_engaged`);
- X-UI client keys kept for a retry (`xui_pending_identities`) of settled operations;
- private files nothing refers to (owner decision 2026-12-02), e.g. a card's details or an
  upload whose transaction then failed: only after `ORPHAN_FILE_AGE`, so nothing still being
  processed is touched. Every reference to `stored_files` is a foreign key (receipts, SMS,
  card details, keys, media, ticket attachments), so a referenced file, and with it every
  receipt and financial record, always stays; the `protect_payment_files` trigger refuses
  payment evidence again.

`python -m flexvpn.data_retention --dry-run` prints what one round would remove.
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from flexvpn.storage import FileService, LocalPrivateStorage

logger = logging.getLogger(__name__)

SERVICES_PER_ROUND = 200
ROWS_PER_SERVICE = 2_000
SESSION_BATCH = 1_000
SESSION_MARGIN = timedelta(minutes=30)
BACKUP_HOLD = timedelta(days=30)
ZERO = "00000000-0000-0000-0000-000000000000"
PAUSE_SECONDS = 0.05  # between services: lets WAL writers and autovacuum keep up
ORPHAN_FILE_AGE = timedelta(days=7)
FILE_BATCH = 200


def _mutex(subscription_id: Any) -> int:
    """The provider mutex key of provisioning.execute_operation and
    service_lifecycle.revoke_provider: the id's first eight bytes as a signed bigint."""
    uuid = subscription_id if isinstance(subscription_id, UUID) else UUID(str(subscription_id))
    return int.from_bytes(uuid.bytes[:8], "big", signed=True)


@dataclass
class Result:
    usage_deleted: int = 0
    observations_deleted: int = 0
    services: int = 0
    services_busy: int = 0
    sessions_deleted: int = 0
    files_deleted: int = 0
    backlog_allowed: bool = False
    backlog_cleared: bool = False
    dry_run: bool = False


def _state(connection: Connection) -> dict[str, Any]:
    # Migration 0044 inserts the row; recreated if it ever went missing (installed "now", so
    # older history waits for a fresh verified backup again).
    connection.execute(
        text("INSERT INTO data_retention_state (id) VALUES (1) ON CONFLICT (id) DO NOTHING")
    )
    row = (
        connection.execute(
            text(
                "SELECT installed_at, backlog_backup_id, backlog_cleared_at, "
                "last_result ->> 'cursor' AS cursor FROM data_retention_state WHERE id = 1"
            )
        )
        .mappings()
        .one()
    )
    return dict(row)


def _backlog_backup(connection: Connection, installed_at: datetime) -> Any:
    """A verified backup (succeeded: checksums and `pg_restore --list` passed) taken after
    retention was installed, whose archive still exists."""
    return connection.scalar(
        text(
            "SELECT id FROM backup_runs WHERE state = 'succeeded' AND finished_at >= :at "
            "ORDER BY finished_at LIMIT 1"
        ),
        {"at": installed_at},
    )


def _candidates(
    connection: Connection, cutoff: datetime | None, after: str, limit: int
) -> list[Any]:
    """Services that may have a removable row, after `after` in id order (a rotating cursor:
    services whose rows are all protected cannot starve the others). Cheap on purpose: the
    per-row evidence check runs per service in `_clean_service`."""
    parts = []
    for table, column in (
        ("usage_snapshots", "recorded_at"),
        ("provider_observations", "observed_at"),
    ):
        age = "" if cutoff is None else f"AND t.{column} >= :cutoff"
        parts.append(
            f"SELECT t.subscription_id AS s FROM {table} t "
            f"WHERE t.{column} < clock_timestamp() - interval '1 hour' {age} "
            "AND t.subscription_id > CAST(:after AS uuid) GROUP BY t.subscription_id "
            "HAVING count(*) > 1 OR EXISTS (SELECT 1 FROM service_revocations r "
            "WHERE r.subscription_id = t.subscription_id AND r.status = 'succeeded')"
        )
    params: dict[str, Any] = {"limit": limit, "after": after}
    if cutoff is not None:
        params["cutoff"] = cutoff
    return list(
        connection.scalars(
            text(f"SELECT s FROM ({' UNION '.join(parts)}) c ORDER BY s LIMIT :limit"), params
        )
    )


def _clean_service(
    connection: Connection, subscription_id: Any, cutoff: datetime | None, dry_run: bool
) -> tuple[int, int] | None:
    """One service in one short transaction; None when its provider mutex is busy."""
    with connection.begin():
        connection.execute(text("SET LOCAL lock_timeout = '2s'"))
        connection.execute(text("SET LOCAL statement_timeout = '60s'"))
        busy = not connection.scalar(
            text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _mutex(subscription_id)}
        )
        if busy:
            return None
        connection.execute(text("SET LOCAL flexvpn.retention = 'on'"))
        age = "" if cutoff is None else "AND {time} >= :cutoff"
        params: dict[str, Any] = {"sub": subscription_id, "limit": ROWS_PER_SERVICE}
        if cutoff is not None:
            params["cutoff"] = cutoff
        verb = "SELECT count(*) FROM" if dry_run else "DELETE FROM"
        usage_sql = (
            f"{verb} usage_snapshots WHERE id IN (SELECT id FROM usage_snapshots "
            "WHERE subscription_id = :sub "
            + age.format(time="recorded_at")
            + " AND flexvpn_usage_deletable(id) ORDER BY observed_at LIMIT :limit)"
        )
        observation_sql = (
            f"{verb} provider_observations WHERE id IN (SELECT id FROM provider_observations "
            "WHERE subscription_id = :sub "
            + age.format(time="observed_at")
            + " AND flexvpn_observation_deletable(id) ORDER BY observed_at LIMIT :limit)"
        )
        if dry_run:
            usage = int(connection.scalar(text(usage_sql), params) or 0)
            observations = int(connection.scalar(text(observation_sql), params) or 0)
        else:
            usage = connection.execute(text(usage_sql), params).rowcount
            observations = connection.execute(text(observation_sql), params).rowcount
        return usage, observations


def _sessions(connection: Connection, max_age_seconds: int, dry_run: bool) -> int:
    margin = timedelta(seconds=max_age_seconds) + SESSION_MARGIN
    # only a session with an earlier one for the same attempt: the first one always stays
    keep_first = (
        "EXISTS (SELECT 1 FROM customer_payment_sessions f WHERE f.attempt_id = s.attempt_id "
        "AND (f.created_at, f.id) < (s.created_at, s.id))"
    )
    where = f"s.expires_at < clock_timestamp() - :margin AND {keep_first}"
    with connection.begin():
        if dry_run:
            return int(
                connection.scalar(
                    text(f"SELECT count(*) FROM customer_payment_sessions s WHERE {where}"),
                    {"margin": margin},
                )
                or 0
            )
        return connection.execute(
            text(
                "DELETE FROM customer_payment_sessions WHERE id IN (SELECT s.id FROM "
                f"customer_payment_sessions s WHERE {where} LIMIT :limit)"
            ),
            {"margin": margin, "limit": SESSION_BATCH},
        ).rowcount


def _orphan_files(connection: Connection) -> list[UUID]:
    """Stored files older than `ORPHAN_FILE_AGE` that no foreign key refers to."""
    with connection.begin():
        references = connection.execute(
            text(
                "SELECT c.conrelid::regclass::text, a.attname FROM pg_constraint c "
                "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey) "
                "WHERE c.contype = 'f' AND c.confrelid = 'stored_files'::regclass ORDER BY 1, 2"
            )
        ).all()
        unused = " ".join(
            f'AND NOT EXISTS (SELECT 1 FROM {table} r WHERE r."{column}" = f.id)'
            for table, column in references
        )
        return list(
            connection.scalars(
                text(
                    "SELECT f.id FROM stored_files f WHERE f.status = 'stored' "
                    f"AND f.created_at < clock_timestamp() - :age {unused} "
                    "ORDER BY f.created_at LIMIT :limit"
                ),
                {"age": ORPHAN_FILE_AGE, "limit": FILE_BATCH},
            )
        )


def run(
    engine: Engine,
    *,
    dry_run: bool = False,
    init_data_max_age: int = 300,
    files: FileService | None = None,
) -> Result:
    result = Result(dry_run=dry_run)
    with engine.connect() as connection:
        with connection.begin():
            state = _state(connection)
            backup = state["backlog_backup_id"]
            if backup is None and state["backlog_cleared_at"] is None:
                backup = _backlog_backup(connection, state["installed_at"])
                if backup is not None and not dry_run:
                    connection.execute(
                        text("UPDATE backup_runs SET retention_hold = true WHERE id = :id"),
                        {"id": backup},
                    )
                    connection.execute(
                        text(
                            "UPDATE data_retention_state SET backlog_backup_id = :id, "
                            "backlog_started_at = clock_timestamp() WHERE id = 1"
                        ),
                        {"id": backup},
                    )
        result.backlog_allowed = backup is not None or state["backlog_cleared_at"] is not None
        cutoff = None if result.backlog_allowed else state["installed_at"]
        after = state["cursor"] or ZERO
        with connection.begin():
            services = _candidates(connection, cutoff, after, SERVICES_PER_ROUND)
            if len(services) < SERVICES_PER_ROUND and after != ZERO:
                services += _candidates(
                    connection, cutoff, ZERO, SERVICES_PER_ROUND - len(services)
                )
        cursor = str(services[-1]) if len(services) == SERVICES_PER_ROUND else ZERO
        for subscription_id in dict.fromkeys(services):
            counts = _clean_service(connection, subscription_id, cutoff, dry_run)
            if counts is None:
                result.services_busy += 1
                continue
            result.services += 1
            result.usage_deleted += counts[0]
            result.observations_deleted += counts[1]
            if not dry_run:
                time.sleep(PAUSE_SECONDS)
        result.sessions_deleted = _sessions(connection, init_data_max_age, dry_run)
        orphans = _orphan_files(connection) if dry_run or files is not None else []
        result.files_deleted = len(orphans)
        if files is not None and not dry_run:
            for file_id in orphans:
                try:
                    files.delete(file_id)  # tombstone first; a later round resumes a failure
                except Exception as error:  # noqa: BLE001 - one file never stops the round
                    result.files_deleted -= 1
                    logger.warning(
                        "Orphan file %s kept exception_class=%s", file_id, type(error).__name__
                    )
        if not dry_run:
            # Issue #101: an X-UI client key kept for a retry is never needed once its operation
            # is settled (normally deleted right then; this also covers refunded operations).
            with connection.begin():
                connection.execute(
                    text(
                        "DELETE FROM xui_pending_identities i USING provider_operations o "
                        "WHERE o.id = i.operation_id "
                        "AND o.status IN ('succeeded', 'failed', 'refunded')"
                    )
                )
        if dry_run:
            return result
        with connection.begin():
            if (
                result.backlog_allowed
                and state["backlog_cleared_at"] is None
                and not connection.scalar(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM usage_snapshots u WHERE u.recorded_at < "
                        ":at AND flexvpn_usage_deletable(u.id)) OR EXISTS (SELECT 1 FROM "
                        "provider_observations o WHERE o.observed_at < :at AND "
                        "flexvpn_observation_deletable(o.id))"
                    ),
                    {"at": state["installed_at"]},
                )
            ):
                connection.execute(
                    text(
                        "UPDATE data_retention_state SET backlog_cleared_at = clock_timestamp() "
                        "WHERE id = 1"
                    )
                )
                result.backlog_cleared = True
            # The guarding backup returns to normal retention 30 days after the backlog is gone.
            connection.execute(
                text(
                    "UPDATE backup_runs b SET retention_hold = false FROM data_retention_state s "
                    "WHERE s.id = 1 AND b.id = s.backlog_backup_id AND b.retention_hold "
                    "AND s.backlog_cleared_at < clock_timestamp() - :hold"
                ),
                {"hold": BACKUP_HOLD},
            )
            connection.execute(
                text(
                    "UPDATE data_retention_state SET last_run_at = clock_timestamp(), "
                    "last_result = CAST(:result AS jsonb) WHERE id = 1"
                ),
                {"result": json.dumps({**asdict(result), "cursor": cursor})},
            )
    if (
        result.usage_deleted
        or result.observations_deleted
        or result.sessions_deleted
        or result.files_deleted
    ):
        logger.info("History retention removed %s", json.dumps(asdict(result)))
    return result


def main() -> None:
    from sqlalchemy import create_engine

    from flexvpn.settings import Settings

    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--dry-run", action="store_true", help="count, change nothing")
    args = parser.parse_args()
    settings = Settings()
    engine = create_engine(settings.database_url.get_secret_value())
    try:
        result = run(
            engine,
            dry_run=args.dry_run,
            init_data_max_age=settings.telegram_init_data_max_age_seconds,
            files=FileService(engine, LocalPrivateStorage(settings.private_storage_root)),
        )
    finally:
        engine.dispose()
    print(json.dumps(asdict(result), indent=2))


if __name__ == "__main__":
    main()
