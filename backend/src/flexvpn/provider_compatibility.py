"""Per-connection PasarGuard compatibility and group synchronization status (Issue #83).

Nothing here calls GitHub or writes to a panel. Two independent jobs keep separate state:

- API compatibility check (`run_check`): read-only, at most five GETs, each READ capability
  probed independently through the adapter's schema validation. A missing `system.read` scope
  never blocks the groups read, a timeout is `unavailable` (unknown, never `incompatible`) and
  a group or sample account missing on the panel is `not_tested`, not an incompatible API.
- Group synchronization (`record_sync`, driven by `provisioning.refresh_groups`): every page,
  validated, applied atomically; its own attempt/success times and error.

The reported version is metadata. WRITE capabilities are never gated by it: their results come
only from real outcomes (`record_writes`), and a real failure restricts that one capability on
that one connection (`restricted`) until the version, adapter contract, origin, slot or key
changes, a later write succeeds, or an admin clears it. A create the panel rejected (400/422)
restricts only the plan version (or test-grant terms) it was sent for: PasarGuard answers a
missing group with 404 and rejects with 400/422 only the request's own data, so a rejection
proves nothing about the group's other plans. A group itself stops selling only on proof
about the group: a complete sync without it, or the panel reporting it disabled. Results never
name a key, link or account; they are bound to the origin, slot and key revision they were
observed with.

Automatic checks are bounded: one connection at a time from the ops service, every CHECK_TTL
(with jitter), a short guard after a newly reported version or a rotated key, with exponential
backoff (and any 429 Retry-After) after transient failures; never per customer request.
PasarGuard 5.6.0 keys may carry an optional `max_requests` (default none); no sale depends on it.
"""

import random
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, undefer

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.models import (
    OrderProviderSelection,
    OutboxEvent,
    PaidFulfillment,
    Product,
    ProductProviderMapping,
    ProductVersion,
    ProviderBinding,
    ProviderCapabilityResult,
    ProviderCompatibility,
    ProviderConnection,
    ProviderGroup,
    Subscription,
    SubscriptionTerm,
)
from flexvpn.outbox import enqueue
from flexvpn.providers.base import ProviderError
from flexvpn.providers.base import ProviderErrorCode as Code
from flexvpn.providers.compatibility import (
    ADAPTER_CONTRACT,
    READ_CAPABILITIES,
    SOURCE_REVIEWED,
    WRITE_CAPABILITIES,
    normalize_version,
    public_code,
    read_status,
    valid_version_text,
)

if TYPE_CHECKING:
    from flexvpn.providers.pasarguard import PasarGuardAdapter
    from flexvpn.provisioning import AdapterFactory

CHECK_TTL = timedelta(hours=1)
STALE_AFTER = timedelta(hours=6)
JITTER = timedelta(minutes=10)
FAILURE_BASE = timedelta(minutes=5)
MANUAL_MIN_INTERVAL = timedelta(seconds=30)
# A newly reported version, a rotated key or a real write failure gets its own check after this
# short guard, but never sooner than VERSION_RECHECK_MIN after the previous check.
VERSION_GUARD = timedelta(minutes=2)
VERSION_RECHECK_MIN = timedelta(minutes=10)
NOTE_INTERVAL = timedelta(minutes=5)
LOCK_NAMESPACE = 830012
TRANSIENT = frozenset({"panel_unreachable", "rate_limited"})
RESTRICTING = frozenset({"incompatible", "permission_denied"})
NOTICE_PLANS = 8
XUI_READS = ("system", "groups", "group", "account")
XUI_WRITES = ("create", "modify", "disable", "revoke_sub", "delete")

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


def _drop_results(session: Session, connection_id: UUID) -> None:
    for result in session.scalars(
        select(ProviderCapabilityResult).where(
            ProviderCapabilityResult.connection_id == connection_id
        )
    ):
        session.delete(result)
    session.flush()


def _reset(row: ProviderCompatibility, now: datetime) -> None:
    row.observed_version = row.version_observed_at = None
    row.previous_version = row.version_changed_at = None
    row.checked_at = row.completed_at = row.last_error_code = None
    row.failure_count = 0
    row.next_check_at = now


def _locked_row(
    session: Session, connection: ProviderConnection, *, key_revision: str | None = None
) -> ProviderCompatibility:
    session.execute(
        insert(ProviderCompatibility)
        .values(
            connection_id=connection.id,
            endpoint=connection.endpoint,
            secret_ref=connection.secret_ref,
            key_revision=key_revision,
        )
        .on_conflict_do_nothing(index_elements=["connection_id"])
    )
    row = session.get(
        ProviderCompatibility, connection.id, with_for_update=True, populate_existing=True
    )
    assert row is not None
    now = datetime.now(UTC)
    if (row.endpoint, row.secret_ref) != (connection.endpoint, connection.secret_ref):
        # A different origin or secret slot: nothing observed before applies any more.
        row.endpoint, row.secret_ref = connection.endpoint, connection.secret_ref
        _reset(row, now)
        row.key_revision = key_revision
        row.group_sync_attempt_at = row.group_sync_success_at = None
        row.group_sync_error = row.group_sync_count = None
        _drop_results(session, connection.id)
    elif key_revision is not None and row.key_revision != key_revision:
        if row.key_revision is not None:
            # The same slot now holds another key: API results and write restrictions observed
            # with the old key are dropped (stored groups and their sync times stay).
            _reset(row, now)
            _drop_results(session, connection.id)
        row.key_revision = key_revision
    return row


def _soon(row: ProviderCompatibility, at: datetime) -> None:
    """Bring the next automatic check forward to a short guard (bounded, never a burst)."""
    soonest = at + VERSION_GUARD
    if row.checked_at is not None:
        soonest = max(soonest, row.checked_at + VERSION_RECHECK_MIN)
    row.next_check_at = min(row.next_check_at, soonest)


def _observe(row: ProviderCompatibility, version: str, at: datetime) -> None:
    if not valid_version_text(version):
        return
    if row.observed_version is not None and row.observed_version != version:
        row.previous_version, row.version_changed_at = row.observed_version, at
        # A newly reported version gets one prompt (bounded) automatic check; a full check
        # that observed it reschedules itself in `record`.
        _soon(row, at)
    row.observed_version, row.version_observed_at = version, at


def note_version(
    engine: Engine, connection_id: UUID, endpoint: str, secret_ref: str, version: str
) -> None:
    """Record a version an operation just observed on this connection (metadata only)."""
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
    key_revision: str | None = None,
) -> ProviderCompatibility | None:
    """Store READ probe results. A full check (`trigger`) also schedules the next one."""
    if not schema_ready(session):
        return None
    row = _locked_row(session, connection, key_revision=key_revision)
    if version is not None:
        _observe(row, version, at)
    for capability, (status, code) in results.items():
        assert capability in READ_CAPABILITIES
        item = session.get(
            ProviderCapabilityResult, (connection.id, capability, ""), with_for_update=True
        )
        if item is None:
            item = ProviderCapabilityResult(
                connection_id=connection.id, capability=capability, scope=""
            )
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


def failure(error: ProviderError) -> Result:
    code = public_code(error.code)
    return read_status(code), code


def sanitized(error: ProviderError) -> str:
    """The stable admin-facing code of a provider error (no panel text)."""
    return public_code(error.code)


# --- group synchronization -------------------------------------------------------------------


def record_sync(
    session: Session,
    connection: ProviderConnection,
    *,
    at: datetime,
    error_code: str | None = None,
    count: int | None = None,
    version: str | None = None,
    key_revision: str | None = None,
) -> None:
    """One group synchronization attempt; a success also records the complete group count."""
    if not schema_ready(session):
        return
    row = _locked_row(session, connection, key_revision=key_revision)
    if version is not None:
        _observe(row, version, at)
    row.group_sync_attempt_at, row.group_sync_error = at, error_code
    if error_code is None:
        row.group_sync_success_at, row.group_sync_count = at, count
    session.flush()


def record_sync_failure(
    session: Session,
    connection_id: UUID,
    endpoint: str,
    secret_ref: str,
    error_code: str,
    version: str | None,
) -> None:
    """Commit a failed sync attempt in its own transaction: the caller's transaction rolls back
    with the error, and its stored groups stay unchanged."""
    with Session(session.get_bind().engine) as other, other.begin():
        connection = other.get(ProviderConnection, connection_id)
        if connection is None or (connection.endpoint, connection.secret_ref) != (
            endpoint,
            secret_ref,
        ):
            return
        record_sync(other, connection, at=datetime.now(UTC), error_code=error_code, version=version)


def _notice(
    session: Session,
    kind: str,
    aggregate_type: str,
    aggregate_id: UUID,
    key: str,
    payload: dict[str, str | int | bool | None],
) -> None:
    """At most one admin notice per change event (deduplication key)."""
    if session.scalar(select(OutboxEvent.id).where(OutboxEvent.deduplication_key == key)):
        return
    enqueue(
        session,
        event_type=kind,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        payload=payload,
        deduplication_key=key,
    )


def plans_for_groups(session: Session, group_ids: Iterable[UUID]) -> list[str]:
    """Names of plans whose current version is mapped (enabled) to one of these groups."""
    ids = list(group_ids)
    if not ids:
        return []
    return list(
        session.scalars(
            select(Product.name)
            .join(ProductVersion, ProductVersion.product_id == Product.id)
            .join(
                ProductProviderMapping,
                ProductProviderMapping.product_version_id == ProductVersion.id,
            )
            .where(
                ProductProviderMapping.provider_group_id.in_(ids),
                ProductProviderMapping.enabled.is_(True),
                ProductVersion.is_current.is_(True),
                Product.state != "archived",
            )
            .distinct()
            .order_by(Product.name)
        )
    )


def _plan_fields(names: list[str]) -> dict[str, str | int | bool | None]:
    return {"plans": "، ".join(names[:NOTICE_PLANS]), "plan_count": len(names)}


def group_changes(
    session: Session,
    connection: ProviderConnection,
    removed: list[ProviderGroup],
    restored: list[tuple[ProviderGroup, datetime]],
) -> None:
    """One notice per removal episode of a group and one when it comes back; repeated syncs
    of the same state notify nothing. Plans are only named, never changed: an admin's own
    disable of a plan, mapping or profile stays as it is."""
    for group in removed:
        assert group.removed_at is not None
        open_orders = session.scalar(
            select(func.count())
            .select_from(OrderProviderSelection)
            .join(PaidFulfillment, PaidFulfillment.order_id == OrderProviderSelection.order_id)
            .where(
                OrderProviderSelection.provider_group_id == group.id,
                PaidFulfillment.state.in_(("pending", "manual_review")),
            )
        )
        services = session.scalar(
            select(func.count())
            .select_from(Subscription)
            .where(
                Subscription.provider_group_id == group.id,
                Subscription.state.in_(("provisioning", "on_hold", "active", "disabled")),
            )
        )
        _notice(
            session,
            "provider.group_removed",
            "provider_group",
            group.id,
            f"provider.group_removed:{group.id}:{group.removed_at.isoformat()}",
            {
                "connection": connection.name,
                "group": group.name,
                "external_id": group.external_id,
                **_plan_fields(plans_for_groups(session, [group.id])),
                "open_orders": int(open_orders or 0),
                "services": int(services or 0),
            },
        )
    for group, since in restored:
        _notice(
            session,
            "provider.group_restored",
            "provider_group",
            group.id,
            f"provider.group_restored:{group.id}:{since.isoformat()}",
            {
                "connection": connection.name,
                "group": group.name,
                "external_id": group.external_id,
                **_plan_fields(plans_for_groups(session, [group.id])),
            },
        )


# --- write capabilities ----------------------------------------------------------------------


def _current_write(
    row: ProviderCompatibility, item: ProviderCapabilityResult, connection: ProviderConnection
) -> bool:
    """The write result still describes this connection as it is now."""
    return (
        (row.endpoint, row.secret_ref) == (connection.endpoint, connection.secret_ref)
        and (item.endpoint, item.secret_ref) == (connection.endpoint, connection.secret_ref)
        and item.adapter_contract == ADAPTER_CONTRACT
        and item.observed_version == row.observed_version
    )


def _restricting(
    row: ProviderCompatibility | None,
    item: ProviderCapabilityResult | None,
    connection: ProviderConnection,
) -> bool:
    return (
        row is not None
        and item is not None
        and item.status in RESTRICTING
        and _current_write(row, item, connection)
    )


def _connection_plans(session: Session, connection: ProviderConnection) -> list[str]:
    groups = session.scalars(
        select(ProviderGroup.id).where(ProviderGroup.provider_connection_id == connection.id)
    )
    return plans_for_groups(session, groups)


def version_scope(product_version_id: UUID) -> str:
    """Restriction scope of a create for this plan version (its terms are immutable)."""
    return f"version:{product_version_id}"


def term_scope(term: SubscriptionTerm) -> str:
    """Restriction scope of the create this term is sent with: its plan version, or for a test
    grant (no plan version) exactly its traffic and duration."""
    if term.product_version_id is not None:
        return version_scope(term.product_version_id)
    return f"grant:{term.traffic_bytes}:{term.duration_seconds}"


def _scope_label(session: Session, scope: str) -> str | None:
    """Admin label of a plan-level scope ('' = the panel: None)."""
    kind, _, value = scope.partition(":")
    if kind == "grant":
        return "سرویس تست با همین حجم و مدت"
    if kind != "version":
        return None
    try:
        version_id = UUID(value)
    except ValueError:
        return None
    found = session.execute(
        select(Product.name, ProductVersion.version_number)
        .join(ProductVersion, ProductVersion.product_id == Product.id)
        .where(ProductVersion.id == version_id)
    ).first()
    return f"{found[0]} (نسخهٔ {found[1]})" if found is not None else None


def _scope_plans(session: Session, connection: ProviderConnection, scope: str) -> list[str]:
    """Plans that stop selling while `create` is restricted in this scope: '' = every plan of
    the panel, otherwise only that plan version."""
    if not connection.new_services:
        return []
    if not scope:
        return _connection_plans(session, connection)
    label = _scope_label(session, scope)
    return [label] if label is not None and scope.startswith("version:") else []


def _scope(capability: str, code: str | None, create_scope: str | None) -> str:
    # A create the panel rejected (400/422) concerns that request's own plan/terms, never the
    # group's other plans; a missing key scope or a changed response contract concerns the panel.
    if capability == "create" and code == "request_rejected" and create_scope:
        return create_scope
    return ""


WriteEvent = tuple[str, str, str | None, str | None]  # capability, status, code, create group


def record_writes(
    engine: Engine,
    connection_id: UUID,
    endpoint: str,
    secret_ref: str,
    events: Iterable[WriteEvent],
    *,
    create_scope: str | None = None,
) -> None:
    """Store what real writes proved (adapter `write_events`), in its own transaction. A new
    restriction notifies the admins once and brings the read check forward. `create_scope`
    (`term_scope` of the create's term) bounds a rejected create to that plan version."""
    events = [event for event in events if event[0] in WRITE_CAPABILITIES]
    if not events:
        return
    with Session(engine) as session, session.begin():
        if not schema_ready(session):
            return
        connection = session.get(ProviderConnection, connection_id)
        if connection is None or (connection.endpoint, connection.secret_ref) != (
            endpoint,
            secret_ref,
        ):
            return
        row = _locked_row(session, connection)
        now = datetime.now(UTC)
        for capability, status, code, _group in events:
            if status == "compatible":
                # It works now: for this capability on this panel and, for a create, this plan.
                scopes = ["", create_scope] if capability == "create" and create_scope else [""]
            else:
                scopes = [_scope(capability, code, create_scope)]
            for scope in scopes:
                item = session.get(
                    ProviderCapabilityResult,
                    (connection.id, capability, scope),
                    with_for_update=True,
                )
                was = _restricting(row, item, connection)
                if item is None:
                    item = ProviderCapabilityResult(
                        connection_id=connection.id, capability=capability, scope=scope
                    )
                    session.add(item)
                item.status, item.error_code = status, code
                item.observed_version = row.observed_version
                item.endpoint, item.secret_ref = connection.endpoint, connection.secret_ref
                item.adapter_contract = ADAPTER_CONTRACT
                item.checked_at = now
                if status == "compatible":
                    item.last_success_at, item.restricted_at = now, None
                    continue
                if was:
                    continue
                item.restricted_at = now
                session.flush()
                _notice(
                    session,
                    "provider.capability_restricted",
                    "provider_connection",
                    connection.id,
                    f"provider.capability_restricted:{connection.id}:{capability}:{scope}:"
                    f"{now.isoformat()}",
                    {
                        "connection": connection.name,
                        "capability": capability,
                        "code": code,
                        "plan": _scope_label(session, scope) if scope else None,
                        **_plan_fields(
                            _scope_plans(session, connection, scope)
                            if capability == "create"
                            else []
                        ),
                    },
                )
                _soon(row, now)
        session.flush()


def restricted(
    session: Session,
    connection_id: UUID,
    capabilities: Iterable[str],
    *,
    scope: str | None = None,
) -> str | None:
    """The first of these write capabilities currently restricted on this connection (for a
    create, panel-wide or for this plan scope, `term_scope`/`version_scope`)."""
    wanted = [item for item in capabilities if item in WRITE_CAPABILITIES]
    if not wanted or not schema_ready(session):
        return None
    connection = session.get(ProviderConnection, connection_id)
    row = session.get(ProviderCompatibility, connection_id)
    if connection is None or row is None:
        return None
    for item in session.scalars(
        select(ProviderCapabilityResult).where(
            ProviderCapabilityResult.connection_id == connection_id,
            ProviderCapabilityResult.capability.in_(wanted),
            ProviderCapabilityResult.status.in_(RESTRICTING),
            ProviderCapabilityResult.scope.in_(("", scope) if scope else ("",)),
        )
    ):
        if _current_write(row, item, connection):
            return item.capability
    return None


def require_writable(
    engine: Engine, connection_id: UUID, *capabilities: str, scope: str | None = None
) -> None:
    """Refuse (nothing sent) only a capability with a current recorded real failure."""
    with Session(engine) as session:
        capability = restricted(session, connection_id, capabilities, scope=scope)
    if capability is not None:
        raise ProviderError(Code.CAPABILITY_RESTRICTED, reason=capability)


def clear_restriction(
    session: Session, actor: AuthenticatedAdmin, connection_id: UUID, capability: str
) -> None:
    """An authorized admin allows the next real attempt (e.g. after fixing the key or panel),
    for every plan of a restricted create. A request the panel rejects again creates nothing
    and restricts the capability again."""
    require_admin_permission(session, actor, PermissionCode.PROVIDERS_MANAGE)
    if capability not in WRITE_CAPABILITIES:
        raise ValueError("unknown_capability")
    connection = session.get(ProviderConnection, connection_id)
    if connection is None:
        raise LookupError("Provider connection not found")
    if not schema_ready(session):
        raise ValueError("capability_not_restricted")
    row = _locked_row(session, connection)
    items = [
        item
        for item in session.scalars(
            select(ProviderCapabilityResult)
            .where(
                ProviderCapabilityResult.connection_id == connection_id,
                ProviderCapabilityResult.capability == capability,
            )
            .with_for_update()
        )
        if _restricting(row, item, connection)
    ]
    if not items:
        raise ValueError("capability_not_restricted")
    for item in items:
        session.delete(item)
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.PROVIDER_CAPABILITY_RESTRICTION_CLEARED,
        target_type=AuditTarget.PROVIDER,
        target_id=connection_id,
    )


# --- API compatibility check -----------------------------------------------------------------


@dataclass(frozen=True)
class _Sample:
    account_id: str
    binding: ProviderBinding


def _sample(session: Session, connection: ProviderConnection) -> _Sample | None:
    """One existing account this service created on this connection, for the account reads."""
    from flexvpn.provisioning import same_panel

    rows = session.execute(
        select(ProviderBinding, Subscription.provider_account_id)
        .join(Subscription, Subscription.id == ProviderBinding.subscription_id)
        .where(
            ProviderBinding.provider_connection_id == connection.id,
            ProviderBinding.operation_id.is_not(None),  # created here, not added (Issue #110)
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
    """At most five GETs in order, stopping at the first transient failure. The sample group
    comes from the fresh list (a stored group the panel no longer has is never probed)."""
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

    group_id: str | None = None
    listed = False

    async def groups() -> None:
        nonlocal group_id, listed
        page = await adapter.list_groups(offset=0, limit=100)
        listed = True
        ids = [group.external_id for group in page.groups]
        group_id = known_group if known_group in ids else (ids[0] if ids else None)

    async def group() -> None:
        target = group_id if listed else known_group
        if target is None:
            results["group"] = ("not_tested", "no_sample")
            return
        try:
            await adapter.read_group(target)
        except ProviderError as error:
            if error.code == Code.NOT_FOUND:
                # A group removed from the panel is not an incompatible endpoint.
                results["group"] = ("not_tested", "missing_group")
                return
            raise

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


def _key_revision(adapter: object) -> str | None:
    revision = getattr(adapter, "key_revision", None)
    return revision if isinstance(revision, str) else None


async def run_check(
    engine: Engine,
    connection_id: UUID,
    factory: "AdapterFactory",
    *,
    trigger: str,
    actor_admin_id: UUID | None = None,
) -> bool:
    """One serialized, read-only check of one connection. False when the connection changed or
    went away meanwhile (nothing stored). Raises CheckBusy/CheckTooSoon without any request.
    It never changes stored groups or the group synchronization times."""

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
                        ProviderGroup.enabled.is_(True),
                    )
                    .order_by(
                        ProviderGroup.enabled.desc(), ProviderGroup.verified_at.desc().nulls_last()
                    )
                    .limit(1)
                )
            revision: str | None = None
            results: dict[str, Result]
            version: str | None = None
            retry_after: float | None = None
            if secret_ref.startswith("secret://xui/"):
                # X-UI (Issue #101): its own real reads; no version is reported.
                from flexvpn import xui_service

                try:
                    panel = xui_service.adapter(endpoint, secret_ref)
                except ProviderError as error:
                    results = {"system": failure(error)}
                else:
                    results = await xui_service.probe(
                        panel, sample.binding if sample is not None else None, known_group
                    )
            else:
                try:
                    adapter = factory(endpoint, secret_ref)
                except ProviderError as error:
                    # Invalid origin or secret slot: recorded once per TTL, no request possible.
                    results = {"system": failure(error)}
                else:
                    revision = _key_revision(adapter)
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
                    key_revision=revision,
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


def key_changed(engine: Engine, factory: "AdapterFactory") -> list[UUID]:
    """Enabled connections whose slot now holds another key than the one last checked. Local
    only (environment and a keyed digest): no request to any panel."""
    with Session(engine) as session:
        if not schema_ready(session):
            return []
        rows = session.execute(
            select(
                ProviderConnection.id,
                ProviderConnection.endpoint,
                ProviderConnection.secret_ref,
                ProviderCompatibility.key_revision,
            )
            .join(
                ProviderCompatibility, ProviderCompatibility.connection_id == ProviderConnection.id
            )
            .where(
                ProviderConnection.enabled.is_(True),
                ProviderConnection.archived_at.is_(None),
                ProviderCompatibility.key_revision.is_not(None),
                ProviderCompatibility.endpoint == ProviderConnection.endpoint,
                ProviderCompatibility.secret_ref == ProviderConnection.secret_ref,
            )
        ).all()
    changed = []
    for connection_id, endpoint, secret_ref, stored in rows:
        if secret_ref.startswith("secret://xui/"):
            continue  # no PasarGuard API key in an X-UI slot
        try:
            current = _key_revision(factory(endpoint, secret_ref))
        except ProviderError:
            current = None
        if current is not None and current != stored:
            changed.append(connection_id)
    return changed


def due_connections(
    engine: Engine, limit: int = 1, factory: "AdapterFactory | None" = None
) -> list[UUID]:
    """Enabled connections whose automatic check is due (never ran, changed configuration or
    key, or the scheduled time passed)."""
    if factory is not None:
        changed = key_changed(engine, factory)
        if changed:
            return changed[:limit]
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


# --- admin view ------------------------------------------------------------------------------


def view(session: Session, connection: ProviderConnection) -> dict[str, object]:
    """Admin view: version metadata, per-READ results, per-WRITE state from real outcomes,
    the group synchronization and the groups a sync found removed (with the plans they stop).
    A result observed with another origin/slot, older than STALE_AFTER, or before a newly
    reported version is `stale`; never another connection's result."""
    now = datetime.now(UTC)
    ready = schema_ready(session)
    row = session.get(ProviderCompatibility, connection.id) if ready else None
    current = row is not None and (row.endpoint, row.secret_ref) == (
        connection.endpoint,
        connection.secret_ref,
    )
    version = row.observed_version if row is not None and current else None
    stored = list(
        session.scalars(
            select(ProviderCapabilityResult)
            .where(ProviderCapabilityResult.connection_id == connection.id)
            .order_by(ProviderCapabilityResult.scope)
        )
        if row is not None
        else ()
    )
    items = {item.capability: item for item in stored if item.scope == ""}
    changed_at = row.version_changed_at if row is not None and current else None

    def stale(at: datetime | None, endpoint: str, secret_ref: str) -> bool:
        return (
            not current
            or at is None
            or now - at > STALE_AFTER
            or (endpoint, secret_ref) != (connection.endpoint, connection.secret_ref)
            or (changed_at is not None and at < changed_at)
        )

    xui = connection.provider_type == "xui"
    reads: list[dict[str, object]] = []
    # X-UI (Issue #101) has no account lookup and no next-plan requests: never shown for it.
    for capability in XUI_READS if xui else READ_CAPABILITIES:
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
    writes: list[dict[str, object]] = []
    for capability in XUI_WRITES if xui else WRITE_CAPABILITIES:
        item = items.get(capability)
        same = item is not None and (item.endpoint, item.secret_ref) == (
            connection.endpoint,
            connection.secret_ref,
        )
        # Every current restriction of this capability: panel-wide ('') or, for a create the
        # panel rejected, one plan version (only that plan stops selling).
        active = [
            entry
            for entry in stored
            if entry.capability == capability and current and _restricting(row, entry, connection)
        ]
        first = active[0] if active else None
        blocked: list[str] = []
        if capability == "create":
            for entry in active:
                blocked += _scope_plans(session, connection, entry.scope)
        writes.append(
            {
                "capability": capability,
                # No version gate: `allowed` means sent normally with every safeguard.
                "status": "restricted"
                if active
                else "working"
                if same and item is not None and item.status == "compatible"
                else "allowed",
                "error_code": first.error_code if first is not None else None,
                "restricted_at": first.restricted_at if first is not None else None,
                "restricted_plans": [
                    label
                    for entry in active
                    if entry.scope and (label := _scope_label(session, entry.scope)) is not None
                ],
                "last_success_at": item.last_success_at if same and item is not None else None,
                "blocked_plans": sorted(set(blocked)),
            }
        )
    removed = (
        list(
            session.scalars(
                select(ProviderGroup)
                .where(
                    ProviderGroup.provider_connection_id == connection.id,
                    ProviderGroup.removed_at.is_not(None),
                )
                .options(undefer(ProviderGroup.removed_at))
                .order_by(ProviderGroup.removed_at.desc())
                .limit(200)
            )
        )
        if ready
        else []
    )
    normalized = normalize_version(version)
    sync_current = row is not None and current
    return {
        "connection_id": connection.id,
        "provider_type": connection.provider_type,
        "observed_version": version,
        "normalized_version": normalized,
        "source_reviewed": normalized in SOURCE_REVIEWED,
        "version_observed_at": row.version_observed_at if row is not None and current else None,
        "previous_version": row.previous_version if row is not None and current else None,
        "version_changed_at": changed_at,
        "checked_at": row.checked_at if row is not None and current else None,
        "completed_at": row.completed_at if row is not None and current else None,
        "last_error_code": row.last_error_code if row is not None and current else None,
        "next_check_at": row.next_check_at if row is not None and current else None,
        "stale": row is None or stale(row.version_observed_at, row.endpoint, row.secret_ref),
        "reads": reads,
        "writes": writes,
        "sync": {
            "attempt_at": row.group_sync_attempt_at if row is not None and sync_current else None,
            "success_at": row.group_sync_success_at if row is not None and sync_current else None,
            "error_code": row.group_sync_error if row is not None and sync_current else None,
            "count": row.group_sync_count if row is not None and sync_current else None,
        },
        "removed_groups": [
            {
                "id": group.id,
                "name": group.name,
                "external_id": group.external_id,
                "removed_at": group.removed_at,
                "plans": plans_for_groups(session, [group.id]),
            }
            for group in removed
        ],
    }
