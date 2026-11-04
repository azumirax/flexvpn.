"""Per-connection PasarGuard compatibility status (Issue #83).

Read-only discovery inside FlexVPN; nothing here calls GitHub or writes to a panel. Each READ
capability is probed independently through the adapter's schema validation, so a missing
`system.read` scope never blocks the groups read and a timeout is `unavailable` (unknown), not
`incompatible`. WRITE trust is never stored: it is computed from the reported version and the
reviewed registry (`providers.compatibility`), and the adapter enforces it again before every
write. Results name only capability, status, a sanitized code, version metadata and times, and
are bound to the origin and secret slot they were observed with.

Automatic checks are bounded: one connection at a time from the ops service, every CHECK_TTL
(with jitter), sooner after a newly reported version, with exponential backoff (and any 429
Retry-After) after transient failures. PasarGuard 5.6.0 can cap an API key's lifetime request
count (`max_requests`, optionally deleting the key at the limit), so probing stays sparse:
at most five GET requests per check, stopping at the first transient failure.
"""

import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.models import (
    ProviderBinding,
    ProviderCapabilityResult,
    ProviderCompatibility,
    ProviderConnection,
    ProviderGroup,
    Subscription,
)
from flexvpn.providers.base import ProviderError
from flexvpn.providers.base import ProviderErrorCode as Code
from flexvpn.providers.compatibility import (
    READ_CAPABILITIES,
    READ_SOURCE_REVIEWED,
    WRITE_CAPABILITIES,
    WRITE_TRUSTED,
    normalize_version,
    public_code,
    read_status,
    valid_version_text,
    write_trusted,
)

if TYPE_CHECKING:
    from flexvpn.providers.pasarguard import PasarGuardAdapter
    from flexvpn.provisioning import AdapterFactory

CHECK_TTL = timedelta(hours=6)
STALE_AFTER = timedelta(hours=24)
JITTER = timedelta(minutes=30)
FAILURE_BASE = timedelta(minutes=10)
MANUAL_MIN_INTERVAL = timedelta(seconds=30)
VERSION_RECHECK_MIN = timedelta(minutes=10)
NOTE_INTERVAL = timedelta(minutes=5)
LOCK_NAMESPACE = 830012
TRANSIENT = frozenset({"panel_unreachable", "rate_limited"})

Result = tuple[str, str | None]  # (status, sanitized error code)


class CheckBusy(ValueError):
    """Another compatibility check of this connection is running; nothing was sent."""


class CheckTooSoon(ValueError):
    """A check of this connection just ran; its stored result is current."""


def schema_ready(session: Session) -> bool:
    """False on a database still at an older revision (upgrade window): record nothing."""
    return bool(session.scalar(text("SELECT to_regclass('provider_compatibility') IS NOT NULL")))


def _jitter() -> timedelta:
    return JITTER * random.random()  # noqa: S311 - scheduling spread, not security


def _locked_row(session: Session, connection: ProviderConnection) -> ProviderCompatibility:
    session.execute(
        insert(ProviderCompatibility)
        .values(
            connection_id=connection.id,
            endpoint=connection.endpoint,
            secret_ref=connection.secret_ref,
        )
        .on_conflict_do_nothing(index_elements=["connection_id"])
    )
    row = session.get(
        ProviderCompatibility, connection.id, with_for_update=True, populate_existing=True
    )
    assert row is not None
    if (row.endpoint, row.secret_ref) != (connection.endpoint, connection.secret_ref):
        # A different origin or secret slot: nothing observed before applies any more.
        row.endpoint, row.secret_ref = connection.endpoint, connection.secret_ref
        row.observed_version = row.version_observed_at = None
        row.previous_version = row.version_changed_at = None
        row.checked_at = row.completed_at = row.last_error_code = None
        row.failure_count = 0
        row.next_check_at = datetime.now(UTC)
        for result in session.scalars(
            select(ProviderCapabilityResult).where(
                ProviderCapabilityResult.connection_id == connection.id
            )
        ):
            session.delete(result)
        session.flush()
    return row


def _observe(row: ProviderCompatibility, version: str, at: datetime) -> None:
    if not valid_version_text(version):
        return
    if row.observed_version is not None and row.observed_version != version:
        row.previous_version, row.version_changed_at = row.observed_version, at
        # A newly reported version gets one prompt (bounded) automatic re-check.
        if row.checked_at is None or at - row.checked_at >= VERSION_RECHECK_MIN:
            row.next_check_at = min(row.next_check_at, at)
    row.observed_version, row.version_observed_at = version, at


def note_version(
    engine: Engine, connection_id: UUID, endpoint: str, secret_ref: str, version: str
) -> None:
    """Record a version an operation's write precondition just observed on this connection."""
    with Session(engine) as session, session.begin():
        if not schema_ready(session):
            return
        connection = session.get(ProviderConnection, connection_id)
        if connection is None or (connection.endpoint, connection.secret_ref) != (
            endpoint,
            secret_ref,
        ):
            return
        now = datetime.now(UTC)
        row = session.get(ProviderCompatibility, connection_id)
        if (
            row is not None
            and (row.endpoint, row.secret_ref, row.observed_version)
            == (endpoint, secret_ref, version)
            and row.version_observed_at is not None
            and now - row.version_observed_at < NOTE_INTERVAL
        ):
            return  # unchanged and recent: no row lock per operation
        _observe(_locked_row(session, connection), version, now)


def record(
    session: Session,
    connection: ProviderConnection,
    results: dict[str, Result],
    *,
    version: str | None,
    at: datetime,
    trigger: str | None = None,
    retry_after: float | None = None,
) -> ProviderCompatibility | None:
    """Store probe results. A full check (`trigger`) also schedules the next automatic one."""
    if not schema_ready(session):
        return None
    row = _locked_row(session, connection)
    if version is not None:
        _observe(row, version, at)
    for capability, (status, code) in results.items():
        assert capability in READ_CAPABILITIES
        item = session.get(
            ProviderCapabilityResult, (connection.id, capability), with_for_update=True
        )
        if item is None:
            item = ProviderCapabilityResult(connection_id=connection.id, capability=capability)
            session.add(item)
        item.status, item.error_code = status, code
        item.observed_version = version if version and valid_version_text(version) else None
        item.endpoint, item.secret_ref = connection.endpoint, connection.secret_ref
        item.checked_at = at
        if status == "compatible":
            item.last_success_at = at
    if trigger is not None:
        failing = [r for r in results.values() if r[0] not in ("compatible", "not_tested")]
        row.check_trigger, row.checked_at = trigger, at
        row.last_error_code = failing[0][1] if failing else None
        if not failing:
            row.completed_at = at
        if any(code in TRANSIENT for _, code in failing):
            row.failure_count += 1
            delay = min(FAILURE_BASE * 2 ** min(row.failure_count - 1, 6), CHECK_TTL)
            if retry_after:
                delay = max(delay, timedelta(seconds=retry_after))
            row.next_check_at = at + delay + _jitter()
        else:
            row.failure_count = 0
            row.next_check_at = at + CHECK_TTL + _jitter()
    session.flush()
    return row


def record_detached(
    session: Session,
    connection_id: UUID,
    endpoint: str,
    secret_ref: str,
    results: dict[str, Result],
    version: str | None,
) -> None:
    """Commit failed-probe results in their own transaction: the caller's transaction rolls
    back with the error, and its stored groups stay unchanged."""
    with Session(session.get_bind().engine) as other, other.begin():
        connection = other.get(ProviderConnection, connection_id)
        if connection is None or (connection.endpoint, connection.secret_ref) != (
            endpoint,
            secret_ref,
        ):
            return
        record(other, connection, results, version=version, at=datetime.now(UTC))


def failure(error: ProviderError) -> Result:
    code = public_code(error.code)
    return read_status(code), code


@dataclass(frozen=True)
class _Sample:
    account_id: str
    binding: ProviderBinding


def _sample(session: Session, connection: ProviderConnection) -> _Sample | None:
    """One existing FlexVPN-owned account of this connection, for the account reads only."""
    from flexvpn.provisioning import same_panel

    rows = session.execute(
        select(ProviderBinding, Subscription.provider_account_id)
        .join(Subscription, Subscription.id == ProviderBinding.subscription_id)
        .where(
            ProviderBinding.provider_connection_id == connection.id,
            Subscription.provider_connection_id == connection.id,
            Subscription.provider_account_id.is_not(None),
        )
        .order_by(ProviderBinding.created_at.desc())
        .limit(5)
    ).all()
    for binding, account in rows:
        if account and same_panel(session, connection, binding.endpoint):
            session.expunge(binding)
            return _Sample(account, binding)
    return None


async def _probe(
    adapter: "PasarGuardAdapter", sample: "_Sample | None", known_group: str | None
) -> tuple[dict[str, Result], str | None, float | None]:
    """At most five GETs in order, stopping at the first transient failure."""
    from flexvpn.provisioning import _owned

    results: dict[str, Result] = {}
    version: str | None = None
    retry_after: float | None = None

    async def probe(name: str, call: Callable[[], Awaitable[None]]) -> bool:
        nonlocal retry_after
        try:
            await call()
        except ProviderError as error:
            results[name] = failure(error)
            retry_after = error.retry_after or retry_after
            # Stop at a transient failure: no burst against a struggling or
            # rate-limited panel; untested capabilities keep their older result.
            return results[name][1] not in TRANSIENT
        results.setdefault(name, ("compatible", None))
        return True

    async def system() -> None:
        nonlocal version
        version = (await adapter.health()).version

    group_id = known_group

    async def groups() -> None:
        nonlocal group_id
        page = await adapter.list_groups(offset=0, limit=100)
        if group_id is None and page.groups:
            group_id = page.groups[0].external_id

    async def group() -> None:
        if group_id is None:
            results["group"] = ("not_tested", "no_sample")
            return
        await adapter.read_group(group_id)

    async def account() -> None:
        if sample is None:
            results["account"] = ("not_tested", "no_sample")
            return
        try:
            snapshot = await adapter.read_account(sample.account_id)
        except ProviderError as error:
            if error.code == Code.NOT_FOUND:
                results["account"] = ("not_tested", "sample_missing")
                return
            raise
        _owned(snapshot, sample.binding, sample.account_id)

    async def account_lookup() -> None:
        if sample is None:
            results["account_lookup"] = ("not_tested", "no_sample")
            return
        snapshot = await adapter.find_account(sample.binding.username)
        if snapshot is None:
            results["account_lookup"] = ("not_tested", "sample_missing")
            return
        if snapshot.external_id != sample.account_id:
            raise ProviderError(Code.CONFLICT)

    probes = (
        ("system", system),
        ("groups", groups),
        ("group", group),
        ("account", account),
        ("account_lookup", account_lookup),
    )
    for name, call in probes:
        if not await probe(name, call):
            break
    return results, version, retry_after


async def run_check(
    engine: Engine,
    connection_id: UUID,
    factory: "AdapterFactory",
    *,
    trigger: str,
    actor_admin_id: UUID | None = None,
) -> bool:
    """One serialized, read-only check of one connection. False when the connection changed or
    went away meanwhile (nothing stored). Raises CheckBusy/CheckTooSoon without any request."""

    key = int.from_bytes(connection_id.bytes[:4], "big", signed=True)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as mutex:
        if not mutex.scalar(
            text("SELECT pg_try_advisory_lock(:ns, :key)"), {"ns": LOCK_NAMESPACE, "key": key}
        ):
            raise CheckBusy("compatibility_check_in_progress")
        try:
            with Session(engine) as session:
                connection = session.get(ProviderConnection, connection_id)
                if connection is None:
                    raise LookupError("Provider connection not found")
                if not connection.enabled or connection.archived_at is not None:
                    raise ValueError("connection_unavailable")
                row = session.get(ProviderCompatibility, connection_id)
                now = datetime.now(UTC)
                if (
                    trigger == "manual"
                    and row is not None
                    and (row.endpoint, row.secret_ref)
                    == (connection.endpoint, connection.secret_ref)
                    and row.checked_at is not None
                    and now - row.checked_at < MANUAL_MIN_INTERVAL
                ):
                    raise CheckTooSoon("compatibility_check_too_soon")
                endpoint, secret_ref = connection.endpoint, connection.secret_ref
                sample = _sample(session, connection)
                known_group = session.scalar(
                    select(ProviderGroup.external_id)
                    .where(
                        ProviderGroup.provider_connection_id == connection_id,
                        ProviderGroup.verified_origin == endpoint,
                    )
                    .order_by(
                        ProviderGroup.enabled.desc(), ProviderGroup.verified_at.desc().nulls_last()
                    )
                    .limit(1)
                )
            try:
                adapter = factory(endpoint, secret_ref)
            except ProviderError as error:
                # Invalid origin or secret slot: recorded once per TTL, no request is possible.
                results: dict[str, Result] = {"system": failure(error)}
                version: str | None = None
                retry_after: float | None = None
            else:
                results, version, retry_after = await _probe(adapter, sample, known_group)
            with Session(engine) as session, session.begin():
                connection = session.get(
                    ProviderConnection, connection_id, with_for_update=True, populate_existing=True
                )
                if (
                    connection is None
                    or not connection.enabled
                    or (connection.endpoint, connection.secret_ref) != (endpoint, secret_ref)
                ):
                    return False
                record(
                    session,
                    connection,
                    results,
                    version=version,
                    at=datetime.now(UTC),
                    trigger=trigger,
                    retry_after=retry_after,
                )
                if actor_admin_id is not None:
                    record_admin_action(
                        session,
                        actor_admin_id=actor_admin_id,
                        action=AuditAction.PROVIDER_COMPATIBILITY_CHECKED,
                        target_type=AuditTarget.PROVIDER,
                        target_id=connection_id,
                    )
            return True
        finally:
            mutex.execute(
                text("SELECT pg_advisory_unlock(:ns, :key)"), {"ns": LOCK_NAMESPACE, "key": key}
            )


def due_connections(engine: Engine, limit: int = 1) -> list[UUID]:
    """Enabled connections whose automatic check is due (or never ran / changed config)."""
    with Session(engine) as session:
        if not schema_ready(session):
            return []
        now = datetime.now(UTC)
        return list(
            session.scalars(
                select(ProviderConnection.id)
                .outerjoin(
                    ProviderCompatibility,
                    ProviderCompatibility.connection_id == ProviderConnection.id,
                )
                .where(
                    ProviderConnection.enabled.is_(True),
                    ProviderConnection.archived_at.is_(None),
                    (ProviderCompatibility.connection_id.is_(None))
                    | (ProviderCompatibility.next_check_at <= now)
                    | (ProviderCompatibility.endpoint != ProviderConnection.endpoint)
                    | (ProviderCompatibility.secret_ref != ProviderConnection.secret_ref),
                )
                .order_by(ProviderCompatibility.next_check_at.nulls_first())
                .limit(limit)
            )
        )


def view(session: Session, connection: ProviderConnection) -> dict[str, object]:
    """Admin view: metadata, per-READ results and the computed WRITE trust. A result observed
    with another origin/slot, older than STALE_AFTER, or before a newly reported version is
    `stale`; never another connection's result."""
    now = datetime.now(UTC)
    row = session.get(ProviderCompatibility, connection.id) if schema_ready(session) else None
    current = row is not None and (row.endpoint, row.secret_ref) == (
        connection.endpoint,
        connection.secret_ref,
    )
    version = row.observed_version if row is not None and current else None
    items = {
        item.capability: item
        for item in (
            session.scalars(
                select(ProviderCapabilityResult).where(
                    ProviderCapabilityResult.connection_id == connection.id
                )
            )
            if row is not None
            else ()
        )
    }
    changed_at = row.version_changed_at if row is not None and current else None

    def stale(at: datetime | None, endpoint: str, secret_ref: str) -> bool:
        return (
            not current
            or at is None
            or now - at > STALE_AFTER
            or (endpoint, secret_ref) != (connection.endpoint, connection.secret_ref)
            or (changed_at is not None and at < changed_at)
        )

    reads: list[dict[str, object]] = []
    for capability in READ_CAPABILITIES:
        item = items.get(capability)
        if item is None:
            reads.append(
                {
                    "capability": capability,
                    "status": "not_tested",
                    "error_code": None,
                    "checked_at": None,
                    "last_success_at": None,
                    "stale": False,
                }
            )
            continue
        is_stale = stale(item.checked_at, item.endpoint, item.secret_ref)
        reads.append(
            {
                "capability": capability,
                "status": "stale" if is_stale else item.status,
                "recorded_status": item.status,
                "error_code": item.error_code,
                "checked_at": item.checked_at,
                "last_success_at": item.last_success_at
                if (item.endpoint, item.secret_ref) == (connection.endpoint, connection.secret_ref)
                else None,
                "stale": is_stale,
            }
        )
    version_stale = row is None or stale(row.version_observed_at, row.endpoint, row.secret_ref)
    normalized = normalize_version(version)
    writes = [
        {
            "capability": capability,
            "status": (
                "not_tested"
                if version is None
                else "stale"
                if version_stale and write_trusted(version, capability)
                else "compatible"
                if write_trusted(version, capability)
                else "not_tested"
            ),
            "error_code": None
            if version is not None and write_trusted(version, capability)
            else "unknown_write_capability",
        }
        for capability in WRITE_CAPABILITIES
    ]
    evidence = WRITE_TRUSTED.get(normalized or "")
    return {
        "connection_id": connection.id,
        "observed_version": version,
        "normalized_version": normalized,
        "read_contract_reviewed": normalized in READ_SOURCE_REVIEWED,
        "write_basis": evidence.basis if evidence else None,
        "version_observed_at": row.version_observed_at if row is not None and current else None,
        "previous_version": row.previous_version if row is not None and current else None,
        "version_changed_at": changed_at,
        "checked_at": row.checked_at if row is not None and current else None,
        "completed_at": row.completed_at if row is not None and current else None,
        "last_error_code": row.last_error_code if row is not None and current else None,
        "next_check_at": row.next_check_at if row is not None and current else None,
        "stale": version_stale,
        "reads": reads,
        "writes": writes,
    }
