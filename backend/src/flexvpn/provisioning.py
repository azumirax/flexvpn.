"""Controlled provider delivery through durable operations and the existing outbox."""

import asyncio
import logging
import os
import secrets
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, undefer

from flexvpn import inventory, subscriptions
from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import (
    AdminActor,
    require_admin_permission,
    require_admin_scope,
)
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.gifts import recipient_available
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.models import (
    Admin,
    ManualService,
    ProviderBinding,
    ProviderConnection,
    ProviderGroup,
    ProviderObservation,
    ProviderOperation,
    ProviderPoll,
    ProvisioningProfile,
    Subscription,
    SubscriptionTerm,
    TelegramIdentity,
    TestGrant,
    TestGrantOperation,
)
from flexvpn.outbox import Claim, claim_events, enqueue, settle
from flexvpn.providers.base import (
    AccountReading,
    ProviderAccountSnapshot,
    ProviderError,
    ProviderGroupDescriptor,
    VerifiedFirstConnection,
    VerifiedOperationSuccess,
    VerifiedUsageObservation,
    account_reading,
)
from flexvpn.providers.base import (
    ProviderErrorCode as Code,
)
from flexvpn.providers.pasarguard import PasarGuardAdapter
from flexvpn.sms_config import pipeline_lock

logger = logging.getLogger(__name__)

AdapterFactory = Callable[[str, str], PasarGuardAdapter]

USERNAME_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
USERNAME_ATTEMPTS = 5
PROVIDER_EVENTS = ("provider.execute", "test_grant.fulfillment_requested")
PROVIDER_LEASE = timedelta(minutes=5)
# Panel types whose writes are ready (set by the ops executor in automatic mode, Issue #101);
# None: no per-type gate (operator forced writes on, tests, maintenance sweeps).
READY_TYPES: frozenset[str] | None = None
POLL_LEASE = timedelta(seconds=60)
RESTRICTED_POLL = timedelta(minutes=30)


class OperationBusy(ValueError):
    """The subscription's provider mutex is held elsewhere; retry shortly, nothing failed."""


def new_username() -> str:
    """Panel username for NEW accounts only; existing `fx_` bindings are never renamed."""
    return "".join(secrets.choice(USERNAME_ALPHABET) for _ in range(8))


# Issue #78 (spec §6.4): one fixed server secret slot per panel. The API key is set with
# `sudo flexvpn config set-pasarguard [--slot N]` and never enters the database, the panel, logs
# or audit; a connection names only its slot's reference. Slot 1 keeps the original names.
SECRET_SLOTS: dict[str, tuple[str, str]] = {
    "secret://pasarguard/e2-test": (
        "PASARGUARD_E2_TEST_PANEL_ORIGIN",
        "PASARGUARD_E2_TEST_API_KEY",
    ),
    "secret://pasarguard/panel-2": ("PASARGUARD_PANEL_2_ORIGIN", "PASARGUARD_PANEL_2_API_KEY"),
    "secret://pasarguard/panel-3": ("PASARGUARD_PANEL_3_ORIGIN", "PASARGUARD_PANEL_3_API_KEY"),
}


def slot_origin(reference: str) -> str | None:
    from flexvpn import xui_service

    if reference == xui_service.SECRET_REF:
        return xui_service.slot_origin()
    names = SECRET_SLOTS.get(reference)
    return (os.environ.get(names[0]) or None) if names else None


def slot_configured(reference: str) -> bool:
    from flexvpn import xui_service

    if reference == xui_service.SECRET_REF:
        return xui_service.slot_configured()
    names = SECRET_SLOTS.get(reference)
    return bool(names and os.environ.get(names[0]) and os.environ.get(names[1]))


def slot_number(reference: str) -> int | None:
    """The slot's number within its panel type (PasarGuard 1–3 as in `set-pasarguard --slot N`,
    X-UI 1 as in `set-xui`); responses name only this and the type."""
    from flexvpn import xui_service

    if reference == xui_service.SECRET_REF:
        return 1
    return list(SECRET_SLOTS).index(reference) + 1 if reference in SECRET_SLOTS else None


def secret_slots() -> list[dict[str, object]]:
    """Each slot's type, number, whether the server configured it and its panel URL; never a
    key, password or the internal secret reference."""
    from flexvpn import xui_service

    slots: list[dict[str, object]] = [
        {
            "provider_type": "pasarguard",
            "slot": index,
            "configured": slot_configured(reference),
            "origin": slot_origin(reference),
        }
        for index, reference in enumerate(SECRET_SLOTS, start=1)
    ]
    slots.append(
        {
            "provider_type": "xui",
            "slot": 1,
            "configured": xui_service.slot_configured(),
            "origin": xui_service.slot_origin(),
        }
    )
    return slots


def runtime_adapter(
    endpoint: str, secret_ref: str, client: httpx.AsyncClient | None = None
) -> PasarGuardAdapter:
    def resolve(reference: str) -> SecretStr:
        # Explicit binding; DB configuration cannot select arbitrary environment secrets, and a
        # slot's key is used only for the panel origin saved with it on the server.
        names = SECRET_SLOTS.get(reference)
        if names is None or endpoint != os.environ.get(names[0]):
            raise ProviderError(Code.AUTH_CONFIGURATION)
        key = os.environ.get(names[1])
        if not key:
            raise ProviderError(Code.AUTH_CONFIGURATION)
        return SecretStr(key)

    return PasarGuardAdapter(endpoint, secret_ref, resolve, client=client)


def same_panel(session: Session, connection: ProviderConnection | None, endpoint: str) -> bool:
    """True when ``endpoint`` is the connection's address now or a verified earlier address of
    the SAME panel (Issue #78 Operation A). Bindings and frozen selections keep the address they
    were made with and are never rewritten; this is how they keep matching after a move."""
    if connection is None:
        return False
    if endpoint == connection.endpoint:
        return True
    from flexvpn.models import ProviderConnectionEndpoint

    return (
        session.scalar(
            select(ProviderConnectionEndpoint.id)
            .where(
                ProviderConnectionEndpoint.connection_id == connection.id,
                ProviderConnectionEndpoint.endpoint == endpoint,
            )
            .limit(1)
        )
        is not None
    )


async def refresh_groups(
    session: Session,
    actor: AdminActor,
    connection_id: UUID,
    factory: AdapterFactory = runtime_adapter,
) -> list[ProviderGroup]:
    require_admin_permission(session, actor, PermissionCode.PROVIDERS_MANAGE)
    connection = session.get(ProviderConnection, connection_id)
    if connection is None or not connection.enabled:
        raise ValueError("Provider unavailable")
    from flexvpn import provider_compatibility as compat

    origin, secret_ref = connection.endpoint, connection.secret_ref
    if connection.provider_type == "xui":
        found, version, key_revision = await _xui_inbounds(
            session, connection_id, origin, secret_ref
        )
    else:
        found, version, key_revision = await _pasarguard_groups(
            session, connection_id, origin, secret_ref, factory
        )
    connection = session.get(ProviderConnection, connection_id, populate_existing=True)
    if (
        connection is None
        or not connection.enabled
        or (connection.endpoint, connection.secret_ref) != (origin, secret_ref)
    ):
        raise ValueError("Provider configuration changed during discovery")
    # Before 0042 (upgrade window) there is no removal marker: groups are only disabled.
    tracked = compat.schema_ready(session)
    query = (
        select(ProviderGroup)
        .where(ProviderGroup.provider_connection_id == connection_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if tracked:
        query = query.options(undefer(ProviderGroup.removed_at))
    rows = {g.external_id: g for g in session.scalars(query)}
    now = datetime.now(UTC)
    removed: list[ProviderGroup] = []
    restored: list[tuple[ProviderGroup, datetime]] = []
    for external_id, descriptor in found.items():
        row = rows.get(external_id)
        if row is None:
            row = ProviderGroup(provider_connection_id=connection_id, external_id=external_id)
            rows[external_id] = row
            session.add(row)
        elif tracked and row.removed_at is not None:
            # Listed again: its state is the panel's now; plans an admin disabled stay disabled.
            restored.append((row, row.removed_at))
            row.removed_at = None
        row.name, row.enabled = descriptor.label, descriptor.enabled
        row.verified_at, row.verified_origin = now, origin
    for external_id, row in rows.items():
        if external_id not in found:
            # Only a complete, validated snapshot of this connection marks a group removed; the
            # row stays (bindings, orders, history) and only its own plans stop selling.
            row.enabled = False
            row.verified_at, row.verified_origin = now, origin
            if tracked and row.removed_at is None:
                row.removed_at = now
                removed.append(row)
    session.flush()
    compat.record_sync(
        session,
        connection,
        at=now,
        count=len(found),
        version=version,
        key_revision=key_revision,
    )
    if tracked:
        compat.group_changes(session, connection, removed, restored)
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.PROVIDER_GROUPS_REFRESHED,
        target_type=AuditTarget.PROVIDER,
        target_id=connection_id,
    )
    return list(rows.values())


async def _pasarguard_groups(
    session: Session,
    connection_id: UUID,
    origin: str,
    secret_ref: str,
    factory: AdapterFactory,
) -> tuple[dict[str, ProviderGroupDescriptor], str | None, str | None]:
    from flexvpn import provider_compatibility as compat

    adapter = factory(origin, secret_ref)
    # Issue #83: group synchronization is separate from the API compatibility check (its own
    # attempt/success times and error). The reported version is recorded as metadata and never
    # refuses the sync; a missing `system.read` scope does not block `groups.read`.
    version: str | None = None
    try:
        version = (await adapter.health()).version
    except ProviderError as error:
        if compat.sanitized(error) in compat.TRANSIENT:
            # Unreachable or rate limited: no further burst; stored groups stay unchanged.
            compat.record_sync_failure(
                session, connection_id, origin, secret_ref, compat.sanitized(error), None
            )
            raise
    found = {}
    offset = 0
    total: int | None = None
    try:
        for _ in range(100):
            page = await adapter.list_groups(offset=offset)
            if total is not None and page.total != total:
                # The list changed between pages: no partial snapshot is committed.
                raise ProviderError(Code.MALFORMED_RESPONSE)
            total = page.total
            for group in page.groups:
                if group.external_id in found:
                    raise ProviderError(Code.MALFORMED_RESPONSE)
                found[group.external_id] = group
            offset += len(page.groups)
            if offset == page.total:
                break
            if not page.groups or offset > page.total:
                raise ProviderError(Code.MALFORMED_RESPONSE)
        else:
            raise ProviderError(Code.MALFORMED_RESPONSE)
    except ProviderError as error:
        compat.record_sync_failure(
            session, connection_id, origin, secret_ref, compat.sanitized(error), version
        )
        raise
    return found, version, compat._key_revision(adapter)


async def _xui_inbounds(
    session: Session, connection_id: UUID, origin: str, secret_ref: str
) -> tuple[dict[str, ProviderGroupDescriptor], str | None, str | None]:
    """X-UI destinations: every Shadowsocks inbound (one list request); only a sellable one is
    enabled. A deleted and recreated inbound has a new identity, so the old group is removed."""
    from flexvpn import provider_compatibility as compat
    from flexvpn import xui_service

    try:
        listed = await xui_service.groups(xui_service.adapter(origin, secret_ref))
    except ProviderError as error:
        compat.record_sync_failure(
            session, connection_id, origin, secret_ref, compat.sanitized(error), None
        )
        raise
    return {group.external_id: group for group in listed}, None, None


def _profile(session: Session, profile_id: UUID, *, lock: bool = False) -> ProvisioningProfile:
    profile = session.get(
        ProvisioningProfile, profile_id, with_for_update=lock, populate_existing=lock
    )
    if profile is None or not profile.enabled or profile.provider_group_id is None:
        raise ValueError("Enabled profile with a fetched provider Group required")
    group = session.get(
        ProviderGroup, profile.provider_group_id, with_for_update=lock, populate_existing=lock
    )
    connection = session.get(
        ProviderConnection,
        profile.provider_connection_id,
        with_for_update=lock,
        populate_existing=lock,
    )
    if (
        group is None
        or not group.enabled
        or group.verified_at is None
        or connection is None
        or not connection.enabled
        or group.verified_origin != connection.endpoint
        or group.provider_connection_id != connection.id
    ):
        raise ValueError("Verified provider Group selection required")
    return profile


def _bindable(session: Session, subscription: Subscription) -> tuple[ProviderConnection, str]:
    group = session.get(ProviderGroup, subscription.provider_group_id)
    connection = session.get(ProviderConnection, subscription.provider_connection_id)
    if (
        group is None
        or connection is None
        or not group.enabled
        or not connection.enabled
        or group.verified_at is None
        or group.verified_origin != connection.endpoint
    ):
        raise ValueError("Fetched provider Group required")
    return connection, group.external_id


def bind_operation(
    session: Session, operation: ProviderOperation, *, username: str | None = None
) -> ProviderBinding:
    """Freeze the create identity. The executor passes a name the panel just reported free and
    commits it before the first (and only) create request."""
    subscription = session.get(Subscription, operation.subscription_id)
    assert subscription is not None
    existing = session.get(ProviderBinding, subscription.id)
    if existing:
        return existing
    connection, group_external_id = _bindable(session, subscription)
    binding = ProviderBinding(
        subscription_id=subscription.id,
        operation_id=operation.id,
        provider_connection_id=connection.id,
        endpoint=connection.endpoint,
        group_external_id=group_external_id,
        username=username or new_username(),
        ownership_marker=f"flexvpn:{operation.id}",
    )
    session.add(binding)
    session.flush()
    return binding


async def _allocate_binding(
    engine: Engine,
    operation_id: UUID,
    adapter: PasarGuardAdapter,
    connection_id: UUID,
    group_external_id: str,
) -> ProviderBinding:
    """Pick a free 8-character name while nothing was sent, then bind and start atomically.

    A name in use locally or at the panel is simply skipped: no create was ever sent with it.
    Exhaustion or an unreachable panel leaves the operation pending (fail-closed).
    """
    await adapter.health()
    group = await adapter.read_group(group_external_id)
    if not group.enabled or group.external_id != group_external_id:
        raise ProviderError(Code.INVALID_REQUEST)
    for _ in range(USERNAME_ATTEMPTS):
        candidate = new_username()
        with Session(engine) as session:
            taken = session.scalar(
                select(ProviderBinding.subscription_id).where(
                    ProviderBinding.provider_connection_id == connection_id,
                    ProviderBinding.username == candidate,
                )
            )
        if taken is not None or await adapter.find_account(candidate) is not None:
            continue
        try:
            with Session(engine, expire_on_commit=False) as session, session.begin():
                sub, op = subscriptions._locked_operation(session, operation_id)
                if op.status != "pending" or session.get(ProviderBinding, sub.id) is not None:
                    raise OperationBusy("Provider operation changed during allocation")
                binding = bind_operation(session, op, username=candidate)
                subscriptions.start_operation(session, op.id)
                session.refresh(binding)
            return binding
        except IntegrityError:
            continue
    raise ProviderError(Code.CONFLICT)


def queue_operation(session: Session, operation: ProviderOperation) -> None:
    enqueue(
        session,
        event_type="provider.execute",
        aggregate_type="provider_operation",
        aggregate_id=operation.id,
        payload={},
        deduplication_key=f"provider:{operation.id}",
    )


def prepare_test_grant(session: Session, grant_id: UUID) -> UUID:
    pipeline_lock(session)
    link = session.get(TestGrantOperation, grant_id)
    if link:
        return link.operation_id
    grant = session.get(TestGrant, grant_id)
    if grant is None or grant.provider_group_id is None:
        raise ValueError("Grant requires a provider Group")
    profile = _profile(session, grant.profile_id)
    if (profile.provider_connection_id, profile.provider_group_id) != (
        grant.provider_connection_id,
        grant.provider_group_id,
    ):
        raise ValueError("Grant frozen target differs from profile")
    subscriptions._user(session, grant.user_id)
    sub = subscriptions._create_grant(
        session,
        user_id=grant.user_id,
        kind=subscriptions.SubscriptionKind.TRIAL,
        group_id=grant.provider_group_id,
        traffic_bytes=grant.traffic_bytes,
        duration_seconds=grant.duration_seconds,
        source_ref=grant.source_id,
    )
    op = session.scalar(
        select(ProviderOperation).where(ProviderOperation.subscription_id == sub.id)
    )
    assert op is not None
    session.add(TestGrantOperation(grant_id=grant.id, operation_id=op.id))
    session.flush()
    queue_operation(session, op)
    return op.id


class ManualServiceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    product_id: UUID
    profile_id: UUID
    reason: str = Field(min_length=1, max_length=1000)


MANUAL_SERVICE_PERMISSIONS = frozenset(
    {PermissionCode.SUBSCRIPTIONS_MANAGE, PermissionCode.SUBSCRIPTIONS_MANUAL_FREE}
)


def create_manual_service(
    session: Session,
    actor: AdminActor,
    *,
    key: str,
    data: ManualServiceInput,
    permission: PermissionCode = PermissionCode.SUBSCRIPTIONS_MANAGE,
) -> UUID:
    """One admin-granted service on the plan's exact mapping: no order, payment or wallet effect.

    The Web panel authorizes with subscriptions.manage; the Telegram quick panel passes the
    dedicated subscriptions.manual_free, whose OWN scope also covers the admin's own account.
    """
    if permission not in MANUAL_SERVICE_PERMISSIONS:
        raise ValueError("Unsupported manual-service authority")
    scope = require_admin_scope(session, actor, permission)
    if permission is PermissionCode.SUBSCRIPTIONS_MANUAL_FREE and not scope.is_global:
        own_user = session.scalar(select(Admin.user_id).where(Admin.id == actor.admin_id))
        scope = replace(scope, self_user_id=own_user)
    scope.ensure(session, data.user_id)  # before any idempotent replay; re-checked under lock
    pipeline_lock(session)

    def effect() -> Outcome:
        scope.ensure(session, data.user_id)
        subscriptions._user(session, data.user_id)
        if not recipient_available(session, data.user_id):
            raise ValueError("Customer unavailable")
        if (
            session.scalar(
                select(TelegramIdentity.user_id).where(TelegramIdentity.user_id == data.user_id)
            )
            is None
        ):
            raise ValueError("Verified Telegram customer required")
        from flexvpn.provider_config import resolve_mapping

        version, mapping, group = resolve_mapping(session, data.product_id)
        if mapping.profile_id is None or mapping.profile_id != data.profile_id:
            raise ValueError("Manual service requires the product's exact mapped Profile")
        profile = _profile(session, mapping.profile_id, lock=True)
        if (profile.provider_group_id, profile.provider_connection_id) != (
            group.id,
            group.provider_connection_id,
        ):
            raise ValueError("Mapped Profile and Group must match")
        from flexvpn.provider_config import require_new_services

        # Issue #78: an admin-created service is a new service (also a cutover delivery).
        require_new_services(session, profile.provider_connection_id)
        stock = inventory.locked_inventory(session, data.product_id)
        if stock.enabled and stock.available == 0:
            raise inventory.SoldOut("Plan stock is exhausted")
        assert profile.provider_group_id is not None
        source = uuid4()
        sub = subscriptions._create_grant(
            session,
            user_id=data.user_id,
            kind=subscriptions.SubscriptionKind.PAID,
            group_id=profile.provider_group_id,
            traffic_bytes=version.traffic_bytes,
            duration_days=version.duration_days,
            source_ref=source,
            product_version_id=version.id,
            grant_kind="manual",
            mapping_id=mapping.id,
        )
        op = session.scalar(
            select(ProviderOperation).where(ProviderOperation.subscription_id == sub.id)
        )
        assert op is not None
        inventory.reserve_manual(
            session,
            ManualService(
                id=source,
                subscription_id=sub.id,
                product_id=data.product_id,
                profile_id=profile.id,
                actor_admin_id=actor.admin_id,
                reason=data.reason,
            ),
        )
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.SUBSCRIPTION_MANUAL_CREATED,
            target_type=AuditTarget.SUBSCRIPTION,
            target_id=sub.id,
        )
        queue_operation(session, op)
        return Outcome("subscription", sub.id)

    return execute_once(
        session,
        scope=f"manual.service.{actor.admin_id}",
        key=key,
        request=data.model_dump(mode="json"),
        effect=effect,
    ).result_id


async def bound_account(
    adapter: PasarGuardAdapter, binding: ProviderBinding, account_id: str | None
) -> ProviderAccountSnapshot | None:
    """The bound PasarGuard account, None when it is gone. An added account (Issue #110) is
    read by its stable numeric id (`/api/user/by-id/{id}`), so any username the panel allows
    works; an account the bot created keeps its lookup by its own 8-character username."""
    if binding.operation_id is not None or account_id is None:
        return await adapter.find_account(binding.username)
    try:
        return await adapter.read_account(account_id)
    except ProviderError as error:
        if error.code == Code.NOT_FOUND:
            return None
        raise


def created_marker(created_at: datetime) -> str:
    """Issue #110: the identity of a PasarGuard account a customer added (its creation time in
    whole microseconds, as the panel reports it); see `ProviderBinding`."""
    return (
        f"imported:{(created_at - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1)}"
    )


def _owned(
    snapshot: ProviderAccountSnapshot, binding: ProviderBinding, expected_id: str | None = None
) -> None:
    if binding.operation_id is None:
        # An added account (Issue #110): the same account (id, username, single group and the
        # panel's own creation time, so a recreated one never matches) with fixed rights.
        if (
            snapshot.username != binding.username
            or created_marker(snapshot.created_at) != binding.ownership_marker
            or snapshot.group_ids != (binding.group_external_id,)
            or (expected_id is not None and snapshot.external_id != expected_id)
            or snapshot.usage.reset_strategy != "no_reset"
        ):
            raise ProviderError(Code.CONFLICT)
        return
    if (
        snapshot.username != binding.username
        or snapshot.ownership_marker != binding.ownership_marker
        or snapshot.group_ids != (binding.group_external_id,)
        or (expected_id is not None and snapshot.external_id != expected_id)
        or snapshot.created_at < binding.created_at - timedelta(seconds=5)
        or snapshot.usage.reset_strategy != "no_reset"
    ):
        raise ProviderError(Code.CONFLICT)


async def _fresh_group(adapter: PasarGuardAdapter, binding: ProviderBinding) -> None:
    group = await adapter.read_group(binding.group_external_id)
    if not group.enabled or group.external_id != binding.group_external_id:
        raise ProviderError(Code.INVALID_REQUEST)


def _observation(
    session: Session, sub: Subscription, snapshot: ProviderAccountSnapshot | AccountReading
) -> ProviderObservation:
    reading = account_reading(snapshot)
    observation = ProviderObservation(
        subscription_id=sub.id,
        external_id=reading.external_id,
        state=reading.state,
        used_bytes=reading.used_bytes,
        lifetime_bytes=reading.lifetime_used_bytes,
        limit_bytes=reading.limit_bytes,
        observed_traffic_at=reading.latest_traffic_at,
        expires_at=reading.expires_at,
        observed_at=reading.observed_at,
    )
    session.add(observation)
    session.flush()
    return observation


def provider_type(engine: Engine, operation_id: UUID) -> str:
    """The panel type of the operation's service (fixed when the service was created)."""
    with Session(engine) as session:
        value = session.scalar(
            select(ProviderConnection.provider_type)
            .join(Subscription, Subscription.provider_connection_id == ProviderConnection.id)
            .join(ProviderOperation, ProviderOperation.subscription_id == Subscription.id)
            .where(ProviderOperation.id == operation_id)
        )
    if value is None:
        raise LookupError("Provider operation not found")
    return value


async def execute_operation(
    engine: Engine, operation_id: UUID, factory: AdapterFactory = runtime_adapter
) -> None:
    with Session(engine) as session:
        operation = session.get(ProviderOperation, operation_id)
        if operation is None:
            raise LookupError("Provider operation not found")
        if operation.status in ("succeeded", "failed", "refunded"):
            return  # already final (e.g. ended by a refund): its event settles, nothing is sent
        subscription_id = operation.subscription_id
    # Session-level advisory mutex, separate from financial transaction locks.
    # It survives short commits and is released automatically if the worker dies.
    key = int.from_bytes(subscription_id.bytes[:8], "big", signed=True)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as mutex:
        if not mutex.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}):
            raise OperationBusy("Provider operation already in progress")
        try:
            await _execute_operation(engine, operation_id, factory)
        finally:
            mutex.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})


async def _execute_operation(
    engine: Engine, operation_id: UUID, factory: AdapterFactory = runtime_adapter
) -> None:
    from flexvpn import paid_mutations

    kind = provider_type(engine, operation_id)
    if READY_TYPES is not None and kind not in READY_TYPES:
        # Nothing sent: retried with backoff until this panel type is ready again.
        raise ValueError("Provider writes are not ready for this panel")
    if kind == "xui":
        from flexvpn import xui_service

        await xui_service.execute_operation(engine, operation_id)
        return
    if not _paid_selection_safe(engine, operation_id):
        return

    # Only pending -> running acquires permission to start a new external intent.
    # Recovered running/uncertain work always looks up its durable create identity first.
    with Session(engine, expire_on_commit=False) as session, session.begin():
        sub, op = subscriptions._locked_operation(session, operation_id)
        if op.status in ("succeeded", "failed", "refunded"):
            return
        binding = session.get(ProviderBinding, sub.id)
        allocate = binding is None
        if allocate:
            # New provisions bind only here, after the panel confirms the name is free.
            if op.operation_type != "provision" or op.status != "pending":
                raise ValueError("Controlled provider binding required")
            connection, group_external_id = _bindable(session, sub)
        else:
            assert binding is not None
            bound = session.get(ProviderConnection, binding.provider_connection_id)
            if (
                bound is None
                or not bound.enabled
                or not same_panel(session, bound, binding.endpoint)
            ):
                raise ValueError("Provider configuration changed")
            connection = bound
        if op.operation_type in ("provision", "enable") and not recipient_available(
            session, sub.user_id
        ):
            raise ValueError("Customer unavailable")
        term = session.get(SubscriptionTerm, op.term_id) if op.term_id else None
        # A create the panel rejects restricts only this plan version (or test-grant terms).
        create_scope = (
            _term_scope(term) if op.operation_type == "provision" and term is not None else None
        )
        previous = op.status
        endpoint, secret_ref = connection.endpoint, connection.secret_ref
        connection_id = connection.id
        pending_renewal = op.operation_type == "enable" and paid_mutations.pending_reenable(
            session, sub
        )
        affected_reenable = (
            op.operation_type == "enable"
            and not pending_renewal
            and paid_mutations.affected_later_reenable(session, sub)
        )
    adapter = factory(endpoint, secret_ref)
    try:
        if previous == "pending":
            # Issue #83: the panel version never gates a write. Only a capability with a current
            # recorded real failure on this connection keeps a new intent pending (queued, retried
            # with backoff; paid orders reach manual review): nothing sent, nothing charged again.
            _write_preflight(
                engine,
                connection_id,
                write_capabilities(op.operation_type, pending_renewal=pending_renewal),
                create_scope,
            )
            if not allocate:
                with Session(engine) as session, session.begin():
                    _, current = subscriptions._locked_operation(session, operation_id)
                    if current.status != "pending":
                        raise OperationBusy("Provider operation changed before it started")
                    subscriptions.start_operation(session, operation_id)
        if allocate:
            # Errors here leave the operation pending; nothing was sent to the panel yet.
            binding = await _allocate_binding(
                engine, operation_id, adapter, connection_id, group_external_id
            )
        assert binding is not None
        mutation_possible = previous != "pending"
        try:
            if allocate:
                # Allocation just read health, the Group and the (absent) account by this name.
                snapshot = None
            else:
                await adapter.health()
                await _fresh_group(adapter, binding)
                snapshot = await bound_account(adapter, binding, sub.provider_account_id)
            if op.operation_type == "provision":
                mutation_possible = mutation_possible or snapshot is not None
                assert term is not None
                if snapshot is None:
                    # The same unique username is used even after a lost response: never a new
                    # identity.
                    await _fresh_group(adapter, binding)
                    if not _paid_selection_safe(engine, operation_id):
                        return
                    try:
                        mutation_possible = True
                        snapshot = await adapter.create_account(
                            username=binding.username,
                            group_id=binding.group_external_id,
                            traffic_bytes=term.resulting_bytes,
                            # A create term always has one; 0 is refused before any request.
                            duration_seconds=term.duration_seconds or 0,
                            ownership_marker=binding.ownership_marker,
                        )
                    except ProviderError as error:
                        if error.code in NOTHING_SENT and previous == "pending":
                            mutation_possible = False
                        if error.code != Code.CONFLICT:
                            raise
                        snapshot = await adapter.find_account(binding.username)
                        if snapshot is None:
                            raise ProviderError(Code.UNCERTAIN_MUTATION) from None
                _owned(snapshot, binding)
                snapshot = await adapter.read_account(snapshot.external_id)
                _owned(snapshot, binding)
                if (
                    snapshot.usage.limit_bytes != term.resulting_bytes
                    or snapshot.on_hold_timeout is not None
                    or snapshot.state != "on_hold"
                    or snapshot.expires_at is not None
                    or snapshot.on_hold_duration_seconds != term.duration_seconds
                    or snapshot.usage.used_bytes != 0
                    or snapshot.connection.latest_traffic_at is not None
                ):
                    raise ProviderError(Code.UNCERTAIN_MUTATION)
            elif op.operation_type == "renew" or pending_renewal:
                if snapshot is None or sub.provider_account_id is None:
                    raise ProviderError(Code.NOT_FOUND)
                _owned(snapshot, binding, sub.provider_account_id)
                if not _paid_selection_safe(engine, operation_id):
                    return
                mutation_possible = True
                snapshot = await (
                    paid_mutations.reenable(engine, op, binding, adapter, snapshot)
                    if pending_renewal
                    else paid_mutations.renew(engine, op, binding, adapter, snapshot)
                )
            elif op.operation_type == "rotate_link":
                from flexvpn import link_rotation

                if snapshot is None or sub.provider_account_id is None:
                    raise ProviderError(Code.NOT_FOUND)
                _owned(snapshot, binding, sub.provider_account_id)
                if not snapshot.credentials:
                    raise ProviderError(Code.UNSUPPORTED)
                with Session(engine) as session, session.begin():
                    dispatch, baseline = link_rotation.record_baseline(
                        session, operation_id, snapshot, datetime.now(UTC)
                    )
                if dispatch:
                    # The baseline commit above precedes the only revoke_sub call for this intent.
                    await _fresh_group(adapter, binding)
                    mutation_possible = True
                    try:
                        await adapter.revoke_subscription(snapshot.external_id)
                    except ProviderError as error:
                        if error.code in NOTHING_SENT:
                            mutation_possible = False
                        raise
                snapshot = await adapter.read_account(sub.provider_account_id)
                _owned(snapshot, binding, sub.provider_account_id)
                outcome = link_rotation.verdict(*baseline, snapshot)
                if outcome == "unchanged" and not dispatch:
                    raise ProviderError(Code.ROTATION_NOT_APPLIED)
                if outcome != "rotated":
                    with Session(engine) as session, session.begin():
                        link_rotation.note_ambiguous(session, operation_id)
                    raise ProviderError(Code.UNCERTAIN_MUTATION)
            elif op.operation_type in ("disable", "enable"):
                if snapshot is None or sub.provider_account_id is None:
                    raise ProviderError(Code.NOT_FOUND)
                _owned(snapshot, binding, sub.provider_account_id)
                if affected_reenable:
                    # v5.4.1 cannot clear the retained duration without changing validity.
                    with Session(engine) as session, session.begin():
                        from flexvpn.payment_matching import notify

                        current_sub, _ = subscriptions._locked_operation(session, operation_id)
                        _observation(session, current_sub, snapshot)
                        notify(
                            session,
                            "provider.reenable_manual_review",
                            sub.id,
                            f"provider.reenable_manual_review:{sub.id}",
                            subscription_id=str(sub.id),
                            reason="retained_on_hold_duration",
                        )
                    raise ProviderError(Code.REENABLE_MANUAL_REVIEW)
                before = snapshot
                disabled = op.operation_type == "disable"
                if not disabled and snapshot.usage.remaining_bytes == 0:
                    raise ProviderError(Code.INVALID_REQUEST)
                if (disabled and snapshot.state != "disabled") or (
                    not disabled and snapshot.state == "disabled"
                ):
                    await _fresh_group(adapter, binding)
                    mutation_possible = True
                    try:
                        await adapter.set_disabled(snapshot.external_id, disabled=disabled)
                    except ProviderError as error:
                        if error.code in NOTHING_SENT and previous == "pending":
                            mutation_possible = False
                        raise
                snapshot = await adapter.read_account(snapshot.external_id)
                _owned(snapshot, binding, sub.provider_account_id)
                expected = (
                    "disabled"
                    if disabled
                    else (
                        "on_hold"
                        if sub.expiry_at is None  # never activated (an added one may lack it)
                        else "expired"
                        if sub.expiry_at and sub.expiry_at <= snapshot.observed_at
                        else "active"
                    )
                )
                if (
                    snapshot.state != expected
                    or snapshot.expires_at != before.expires_at
                    or snapshot.usage.limit_bytes != before.usage.limit_bytes
                ):
                    raise ProviderError(Code.UNCERTAIN_MUTATION)
            else:
                raise ProviderError(Code.UNSUPPORTED)
        except ProviderError as error:
            if (
                settle_problem(
                    engine,
                    operation_id,
                    error,
                    mutation_possible=mutation_possible,
                    previous=previous,
                    affected_reenable=affected_reenable,
                )
                is None
            ):
                return
            raise

        def retain(
            session: Session,
            sub: Subscription,
            op: ProviderOperation,
            observation: ProviderObservation,
        ) -> None:
            assert snapshot is not None
            paid_mutations.retain_result(session, sub, op, snapshot, observation)

        assert snapshot is not None
        settle_success(engine, operation_id, binding, account_reading(snapshot), retain)
    finally:
        _record_outcomes(
            engine, adapter, connection_id, endpoint, secret_ref, create_scope=create_scope
        )


def settle_problem(
    engine: Engine,
    operation_id: UUID,
    error: ProviderError,
    *,
    mutation_possible: bool,
    previous: str,
    affected_reenable: bool = False,
) -> bool | None:
    """Record a failed or uncertain provider operation (shared by every panel). Returns True
    when the failure is definitive (nothing can have been applied), None when the operation
    was already settled elsewhere (the caller then stops quietly)."""
    with Session(engine) as session, session.begin():
        _, current = subscriptions._locked_operation(session, operation_id, check_beneficiary=False)
        if current.status not in ("running", "uncertain"):
            return None
        # Reads and lost-response conflicts cannot prove an earlier write did not happen.
        definitive = (
            not mutation_possible
            and previous == "pending"
            and error.code
            in (
                Code.INVALID_REQUEST,
                Code.AUTH_CONFIGURATION,
                Code.PERMISSION_DENIED,
                Code.UNSUPPORTED,
                Code.REENABLE_MANUAL_REVIEW,
            )
        )
        if error.code == Code.REENABLE_MANUAL_REVIEW and affected_reenable:
            # This proven lifecycle never dispatches a write, including on recovery.
            definitive = True
        if error.code == Code.ROTATION_NOT_APPLIED:
            # Read-back after a lost response proves no credential changed.
            definitive = True
        if error.code == Code.RENEWAL_MANUAL_REVIEW:
            from flexvpn.models import PaidMutationDispatch

            definitive = session.get(PaidMutationDispatch, (operation_id, "renew")) is None
        status = (
            subscriptions.OperationStatus.FAILED
            if definitive
            else subscriptions.OperationStatus.UNCERTAIN
        )
        if current.status == "running" or status == subscriptions.OperationStatus.FAILED:
            subscriptions.record_operation_problem(
                session,
                operation_id,
                status=status,
                evidence_ref=f"provider:{operation_id}",
                error_code=error.code.value,
                reconciled=current.status == "uncertain",
            )
        if definitive:
            inventory.finish_manual(session, current.subscription_id, success=False)
            if current.operation_type == "rotate_link":
                from flexvpn import link_rotation

                link_rotation.notify(session, current, succeeded=False)
    return definitive


def settle_success(
    engine: Engine,
    operation_id: UUID,
    binding: ProviderBinding,
    reading: AccountReading,
    retain: Callable[[Session, Subscription, ProviderOperation, ProviderObservation], None],
) -> None:
    """Record a verified provider operation (shared by every panel): the observation, the
    panel's retained paid result (`retain`), the confirmed state and a prompt status poll."""
    with Session(engine) as session, session.begin():
        current_sub, current_op = subscriptions._locked_operation(session, operation_id)
        if current_op.status == "succeeded":
            return
        observation = _observation(session, current_sub, reading)
        retain(session, current_sub, current_op, observation)
        subscriptions.apply_verified_operation_success(
            session,
            VerifiedOperationSuccess(
                operation_id,
                binding.provider_connection_id,
                reading.external_id,
                reading.observed_at,
                str(observation.id),
                reconciled=current_op.status == "uncertain",
            ),
        )
        if current_op.operation_type == "rotate_link":
            from flexvpn import link_rotation

            link_rotation.notify(session, current_op, succeeded=True)
        else:
            inventory.finish_manual(session, current_sub.id, success=True)
        soon = datetime.now(UTC) + timedelta(seconds=60)
        poll = session.get(ProviderPoll, current_sub.id, with_for_update=True)
        if poll is None:
            session.add(ProviderPoll(subscription_id=current_sub.id, next_poll_at=soon))
        elif poll.next_poll_at > soon:
            # A changed lifecycle (renewal, re-enable) is observed promptly, not in 30 minutes.
            poll.next_poll_at = soon


# A write request that was refused this way was never applied by the panel.
NOTHING_SENT = (
    Code.INVALID_REQUEST,
    Code.AUTH_CONFIGURATION,
    Code.PERMISSION_DENIED,
    Code.CAPABILITY_RESTRICTED,
)


def write_capabilities(operation_type: str, *, pending_renewal: bool = False) -> tuple[str, ...]:
    """The write contracts (providers.compatibility) an operation may send."""
    if operation_type == "enable" and pending_renewal:
        return ("next_plan", "activate_next")
    return {
        "provision": ("create",),
        "renew": ("modify",),
        "rotate_link": ("revoke_sub",),
        "disable": ("disable",),
        "enable": ("disable",),
    }.get(operation_type, ())


def _term_scope(term: SubscriptionTerm) -> str:
    from flexvpn.provider_compatibility import term_scope

    return term_scope(term)


def _write_preflight(
    engine: Engine, connection_id: UUID, capabilities: tuple[str, ...], scope: str | None
) -> None:
    from flexvpn.provider_compatibility import require_writable

    if capabilities:
        require_writable(engine, connection_id, *capabilities, scope=scope)


def _record_outcomes(
    engine: Engine,
    adapter: PasarGuardAdapter,
    connection_id: UUID,
    endpoint: str,
    secret_ref: str,
    *,
    create_scope: str | None = None,
) -> None:
    """Keep what this operation proved about the panel: the version it reported (metadata)
    and each write's real outcome. Never fails the operation itself."""
    from flexvpn import provider_compatibility as compat

    try:
        version = getattr(adapter, "observed_version", None)
        if isinstance(version, str):
            compat.note_version(engine, connection_id, endpoint, secret_ref, version)
        events = getattr(adapter, "write_events", None)
        if isinstance(events, list) and events:
            compat.record_writes(
                engine, connection_id, endpoint, secret_ref, events, create_scope=create_scope
            )
    except Exception:  # noqa: BLE001 - diagnostics must never change the operation's outcome
        logger.warning("Provider compatibility outcome not recorded", exc_info=True)


def _paid_selection_safe(engine: Engine, operation_id: UUID) -> bool:
    from flexvpn.models import OrderProviderSelection, PaidFulfillment, ServiceOrder
    from flexvpn.paid_checkout import SelectionChanged, selected
    from flexvpn.paid_fulfillment import record_problem

    with Session(engine) as session, session.begin():
        operation = session.get(ProviderOperation, operation_id)
        if operation is None:
            raise LookupError("Provider operation not found")
        order = session.get(ServiceOrder, operation.business_key)
        if order is None or session.get(OrderProviderSelection, order.id) is None:
            return True
        delivery = session.get(PaidFulfillment, order.id)
        if delivery is not None and delivery.state == "manual_review":
            return False
        try:
            selected(session, order, lock=True)
        except SelectionChanged:
            record_problem(session, order.id, definitive=True)
            return False
        return True


def poll_interval(
    state: str, subscription_id: UUID, bound_at: datetime, now: datetime
) -> timedelta:
    """State-aware cadence: prompt first-connection detection, 2.5-3.5 min for active use.

    The active spread is deterministic per subscription so polls do not bunch together.
    """
    if state == "on_hold":
        return timedelta(seconds=60 if now - bound_at < timedelta(days=3) else 120)
    if state == "active":
        return timedelta(seconds=150 + subscription_id.int % 61)
    if state in ("expired", "disabled"):
        return timedelta(minutes=30)
    return timedelta(minutes=10)


def _natural_end(local: Subscription, reading: AccountReading) -> bool:
    """The panel ended the confirmed cycle on its own: traffic used up (`limited`) or the
    confirmed validity elapsed (`expired`). A normal end, never a divergence."""
    if local.state not in ("active", "expired"):
        return False
    if reading.state == "limited":
        return reading.limit_bytes is not None and reading.used_bytes >= reading.limit_bytes
    return (
        reading.state == "expired"
        and local.expiry_at is not None
        and local.expiry_at <= reading.observed_at
    )


def failure_backoff(failures: int) -> timedelta:
    return timedelta(seconds=min(60 * 2 ** min(max(failures, 1) - 1, 5), 1800))


def _defer_poll(
    engine: Engine, subscription_id: UUID, delay: timedelta, *, busy: bool = False
) -> None:
    with Session(engine) as session, session.begin():
        poll = session.get(ProviderPoll, subscription_id, with_for_update=True)
        if poll is not None:
            at = datetime.now(UTC)
            poll.next_poll_at = max(poll.next_poll_at, at + delay)
            if (
                busy
                and poll.refresh_requested_at is not None
                and (
                    poll.last_observed_at is None
                    or poll.last_observed_at < poll.refresh_requested_at
                )
            ):
                # The account mutex is held by a provider mutation. Do not leave an
                # explicit customer refresh pending until its two-minute timeout.
                poll.last_error_code, poll.last_error_at = "operation_in_progress", at


async def poll_subscription(
    engine: Engine, subscription_id: UUID, factory: AdapterFactory = runtime_adapter
) -> bool:
    """True when a new verified observation was recorded."""
    key = int.from_bytes(subscription_id.bytes[:8], "big", signed=True)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as mutex:
        if not mutex.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}):
            # A provider operation owns the account right now; its own read-back records state.
            _defer_poll(engine, subscription_id, timedelta(seconds=15), busy=True)
            return False
        try:
            return await _poll_subscription(engine, subscription_id, factory)
        finally:
            mutex.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})


async def _poll_subscription(
    engine: Engine, subscription_id: UUID, factory: AdapterFactory = runtime_adapter
) -> bool:
    from flexvpn import paid_mutations

    with Session(engine, expire_on_commit=False) as session, session.begin():
        poll = session.get(ProviderPoll, subscription_id, with_for_update=True)
        now = datetime.now(UTC)
        if poll is None or poll.next_poll_at > now:
            return False
        poll.next_poll_at = now + POLL_LEASE  # lease; the outcome sets the real schedule
        sub = session.get(Subscription, subscription_id)
        binding = session.get(ProviderBinding, subscription_id)
        assert sub is not None and binding is not None
        from flexvpn.subscriptions import assert_service_available

        try:
            assert_service_available(session, subscription_id)
        except ValueError:
            # Suspended or ended by a refund, deletion or removal: a read could never be
            # recorded (the service is fenced), so the panel is not asked every minute.
            poll.next_poll_at = now + RESTRICTED_POLL
            return False
        connection = session.get(ProviderConnection, binding.provider_connection_id)
        changed = (
            connection is None
            or not connection.enabled
            or not same_panel(session, connection, binding.endpoint)
        )
        if changed:
            poll.next_poll_at = now + timedelta(minutes=10)
            poll.last_error_code, poll.last_error_at = "provider_configuration_changed", now
        else:
            assert connection is not None
            endpoint, secret_ref = connection.endpoint, connection.secret_ref
            kind = connection.provider_type
    if changed:
        raise ValueError("Provider configuration changed")
    if sub.provider_account_id is None:
        return False
    try:
        if kind == "xui":
            from flexvpn import xui_service

            reading = await xui_service.read_status(endpoint, secret_ref, binding)
        else:
            snapshot = await factory(endpoint, secret_ref).read_account(sub.provider_account_id)
            _owned(snapshot, binding, sub.provider_account_id)
            reading = account_reading(snapshot)
        activation_error = None
        with Session(engine) as session, session.begin():
            current = subscriptions._subscription(session, subscription_id)
            poll = session.get(ProviderPoll, subscription_id, with_for_update=True)
            assert poll is not None
            if poll.last_observed_at and reading.observed_at <= poll.last_observed_at:
                return False
            if session.scalar(
                select(ProviderOperation.id).where(
                    ProviderOperation.subscription_id == subscription_id,
                    ProviderOperation.status.in_(("pending", "running", "uncertain")),
                )
            ):
                # The operation's own verified read-back owns this account's state for now.
                at = datetime.now(UTC)
                poll.next_poll_at = at + timedelta(seconds=30)
                poll.last_error_code, poll.last_error_at = "operation_in_progress", at
                return False
            observation = _observation(session, current, reading)
            poll.last_observed_at = reading.observed_at
            term = session.get(SubscriptionTerm, current.confirmed_term_id)
            if term is None or reading.limit_bytes != paid_mutations.confirmed_limit(
                session, current
            ):
                raise ProviderError(Code.CONFLICT)
            if current.state == "on_hold":
                traffic_at = reading.latest_traffic_at
                if (
                    paid_mutations.qualifying_cycle_usage(session, current, reading)
                    and traffic_at
                    and traffic_at >= max(binding.created_at, term.effective_at)
                ):
                    if poll.observed_activation_at is None:
                        poll.observed_activation_at = traffic_at
                    if reading.state == "active":
                        if (
                            reading.expires_at is None
                            or reading.expires_at <= poll.observed_activation_at
                        ):
                            activation_error = ProviderError(Code.UNSUPPORTED)
                        else:
                            subscriptions.apply_verified_first_connection(
                                session,
                                VerifiedFirstConnection(
                                    current.id,
                                    current.provider_connection_id,
                                    reading.external_id,
                                    poll.observed_activation_at,
                                    str(observation.id),
                                    reading.expires_at,
                                ),
                            )
                            enqueue(
                                session,
                                event_type="subscription.activated",
                                aggregate_type="subscription",
                                aggregate_id=current.id,
                                payload={},
                                deduplication_key=f"activated:{current.id}:{term.id}",
                            )
            if reading.remaining_bytes is not None:
                # The freshness window is unchanged: a 2-5 minute cadence never widens trust.
                subscriptions.append_verified_usage(
                    session,
                    VerifiedUsageObservation(
                        current.id,
                        current.provider_connection_id,
                        reading.external_id,
                        reading.remaining_bytes,
                        reading.observed_at,
                        reading.observed_at + timedelta(seconds=120),
                        str(observation.id),
                        reading.used_bytes,
                    ),
                )
            if current.state != reading.state:
                if not _natural_end(current, reading):
                    subscriptions.mark_sync_problem(
                        session, current.id, error_code="provider_divergence"
                    )
                elif (
                    current.state == "active"
                    and current.expiry_at is not None
                    and current.expiry_at <= reading.observed_at
                ):
                    # The confirmed validity elapsed and the panel agrees: the service ends
                    # normally (the Issue #102 policy then reminds and removes it).
                    subscriptions.expire_subscription(
                        session, current.id, effective_at=current.expiry_at
                    )
            at = datetime.now(UTC)
            poll.failure_count, poll.last_error_code = 0, None
            poll.next_poll_at = (
                at  # a manual request arrived after this read started: serve it again
                if poll.refresh_requested_at and poll.refresh_requested_at > reading.observed_at
                else at + poll_interval(current.state, current.id, binding.created_at, at)
            )
        # Retain the first observed traffic evidence even when expiry blocks activation.
        if activation_error is not None:
            raise activation_error
        return True
    except ProviderError as error:
        with Session(engine) as session, session.begin():
            subscriptions.mark_sync_problem(session, subscription_id, error_code=error.code.value)
            poll = session.get(ProviderPoll, subscription_id, with_for_update=True)
            if poll is not None:
                at = datetime.now(UTC)
                poll.failure_count += 1
                poll.last_error_code, poll.last_error_at = error.code.value, at
                poll.next_poll_at = at + failure_backoff(poll.failure_count)
        raise


def _retry_delay(claim: Claim, error: Exception) -> timedelta:
    if isinstance(error, OperationBusy):
        return timedelta(seconds=3)
    return timedelta(seconds=min(15 * 2 ** min(claim.attempt_count - 1, 6), 600))


async def handle_claim(engine: Engine, claim: Claim, factory: AdapterFactory) -> None:
    """One provider event. Any fault is isolated to this claim and retried with backoff;
    the durable operation state, not this retry, decides whether a write may be sent."""
    try:
        if claim.event_type == "test_grant.fulfillment_requested":

            def prepare() -> None:
                with Session(engine) as session, session.begin():
                    prepare_test_grant(session, claim.aggregate_id)

            await asyncio.to_thread(prepare)
        else:
            await execute_operation(engine, claim.aggregate_id, factory)
    except Exception as error:
        if not isinstance(error, ProviderError | ValueError | LookupError):
            logger.exception("Provider event %s failed unexpectedly", claim.event_id)
        settle(
            engine,
            claim,
            failure="provider_pending",
            retry_at=datetime.now(UTC) + _retry_delay(claim, error),
        )
    else:
        settle(engine, claim)


def maintenance(engine: Engine, factory: AdapterFactory = runtime_adapter) -> None:
    """One synchronous sweep for tests and the live harness; production runs `flexvpn.ops`."""
    for claim in claim_events(engine, limit=20, lease=PROVIDER_LEASE, event_types=PROVIDER_EVENTS):
        asyncio.run(handle_claim(engine, claim, factory))
    with Session(engine) as session:
        due = list(
            session.scalars(
                select(ProviderPoll.subscription_id)
                .where(ProviderPoll.next_poll_at <= datetime.now(UTC))
                .order_by(ProviderPoll.next_poll_at)
                .limit(20)
            )
        )
    for subscription_id in due:
        try:
            asyncio.run(poll_subscription(engine, subscription_id, factory))
        except Exception:  # noqa: BLE001 - recorded on the poll row; one account never blocks others
            continue
