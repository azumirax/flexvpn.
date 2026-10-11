"""Controlled provider delivery through durable operations and the existing outbox."""

import asyncio
import hashlib
import os
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn import inventory, subscriptions
from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import (
    AdminActor,
    AuthenticatedAdmin,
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
from flexvpn.outbox import acknowledge, claim_events, enqueue
from flexvpn.providers.base import (
    ProviderAccountSnapshot,
    ProviderError,
    VerifiedFirstConnection,
    VerifiedOperationSuccess,
    VerifiedUsageObservation,
)
from flexvpn.providers.base import (
    ProviderErrorCode as Code,
)
from flexvpn.providers.pasarguard import PasarGuardAdapter
from flexvpn.sms_config import pipeline_lock

AdapterFactory = Callable[[str, str], PasarGuardAdapter]


def runtime_adapter(endpoint: str, secret_ref: str) -> PasarGuardAdapter:
    def resolve(reference: str) -> SecretStr:
        # Explicit binding; DB configuration cannot select arbitrary environment secrets.
        if reference != "secret://pasarguard/e2-test":
            raise ProviderError(Code.AUTH_CONFIGURATION)
        if endpoint != os.environ.get("PASARGUARD_E2_TEST_PANEL_ORIGIN"):
            raise ProviderError(Code.AUTH_CONFIGURATION)
        return SecretStr(os.environ["PASARGUARD_E2_TEST_API_KEY"])

    return PasarGuardAdapter(endpoint, secret_ref, resolve)


async def refresh_groups(
    session: Session,
    actor: AuthenticatedAdmin,
    connection_id: UUID,
    factory: AdapterFactory = runtime_adapter,
) -> list[ProviderGroup]:
    require_admin_permission(session, actor, PermissionCode.PROVIDERS_MANAGE)
    connection = session.get(ProviderConnection, connection_id)
    if connection is None or not connection.enabled:
        raise ValueError("Provider unavailable")
    origin, secret_ref = connection.endpoint, connection.secret_ref
    adapter = factory(origin, secret_ref)
    await adapter.health()
    found = {}
    offset = 0
    for _ in range(100):
        page = await adapter.list_groups(offset=offset)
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
    connection = session.get(ProviderConnection, connection_id, populate_existing=True)
    if (
        connection is None
        or not connection.enabled
        or (connection.endpoint, connection.secret_ref) != (origin, secret_ref)
    ):
        raise ValueError("Provider configuration changed during discovery")
    rows = {
        g.external_id: g
        for g in session.scalars(
            select(ProviderGroup)
            .where(ProviderGroup.provider_connection_id == connection_id)
            .with_for_update()
        )
    }
    now = datetime.now(UTC)
    for external_id, descriptor in found.items():
        row = rows.get(external_id)
        if row is None:
            row = ProviderGroup(provider_connection_id=connection_id, external_id=external_id)
            rows[external_id] = row
            session.add(row)
        row.name, row.enabled = descriptor.label, descriptor.enabled
        row.verified_at, row.verified_origin = now, origin
    for external_id, row in rows.items():
        if external_id not in found:
            row.enabled = False
            row.verified_at, row.verified_origin = now, origin
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.PROVIDER_GROUPS_REFRESHED,
        target_type=AuditTarget.PROVIDER,
        target_id=connection_id,
    )
    return list(rows.values())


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


def bind_operation(session: Session, operation: ProviderOperation) -> ProviderBinding:
    subscription = session.get(Subscription, operation.subscription_id)
    assert subscription is not None
    existing = session.get(ProviderBinding, subscription.id)
    if existing:
        return existing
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
    binding = ProviderBinding(
        subscription_id=subscription.id,
        operation_id=operation.id,
        provider_connection_id=connection.id,
        endpoint=connection.endpoint,
        group_external_id=group.external_id,
        username="fx_" + hashlib.sha256(operation.id.bytes).hexdigest()[:29],
        ownership_marker=f"flexvpn:{operation.id}",
    )
    session.add(binding)
    session.flush()
    return binding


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
    bind_operation(session, op)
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
        bind_operation(session, op)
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


def _owned(
    snapshot: ProviderAccountSnapshot, binding: ProviderBinding, expected_id: str | None = None
) -> None:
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
    session: Session, sub: Subscription, snapshot: ProviderAccountSnapshot
) -> ProviderObservation:
    observation = ProviderObservation(
        subscription_id=sub.id,
        external_id=snapshot.external_id,
        state=snapshot.state,
        used_bytes=snapshot.usage.used_bytes,
        lifetime_bytes=snapshot.usage.lifetime_used_bytes,
        limit_bytes=snapshot.usage.limit_bytes,
        observed_traffic_at=snapshot.connection.latest_traffic_at,
        expires_at=snapshot.expires_at,
        observed_at=snapshot.observed_at,
    )
    session.add(observation)
    session.flush()
    return observation


async def execute_operation(
    engine: Engine, operation_id: UUID, factory: AdapterFactory = runtime_adapter
) -> None:
    with Session(engine) as session:
        operation = session.get(ProviderOperation, operation_id)
        if operation is None:
            raise LookupError("Provider operation not found")
        subscription_id = operation.subscription_id
    # Session-level advisory mutex, separate from financial transaction locks.
    # It survives short commits and is released automatically if the worker dies.
    key = int.from_bytes(subscription_id.bytes[:8], "big", signed=True)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as mutex:
        if not mutex.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}):
            raise ValueError("Provider operation already in progress")
        try:
            await _execute_operation(engine, operation_id, factory)
        finally:
            mutex.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})


async def _execute_operation(
    engine: Engine, operation_id: UUID, factory: AdapterFactory = runtime_adapter
) -> None:
    from flexvpn import paid_mutations

    if not _paid_selection_safe(engine, operation_id):
        return

    # Only pending -> running acquires permission to start a new external intent.
    # Recovered running/uncertain work always looks up its durable create identity first.
    with Session(engine, expire_on_commit=False) as session, session.begin():
        sub, op = subscriptions._locked_operation(session, operation_id)
        if op.status in ("succeeded", "failed", "refunded"):
            return
        binding = session.get(ProviderBinding, sub.id)
        if binding is None:
            raise ValueError("Controlled provider binding required")
        connection = session.get(ProviderConnection, binding.provider_connection_id)
        if connection is None or not connection.enabled or connection.endpoint != binding.endpoint:
            raise ValueError("Provider configuration changed")
        if op.operation_type in ("provision", "enable") and not recipient_available(
            session, sub.user_id
        ):
            raise ValueError("Customer unavailable")
        term = session.get(SubscriptionTerm, op.term_id) if op.term_id else None
        previous = op.status
        if previous == "pending":
            subscriptions.start_operation(session, op.id)
        endpoint, secret_ref = connection.endpoint, connection.secret_ref
        pending_renewal = op.operation_type == "enable" and paid_mutations.pending_reenable(
            session, sub
        )
        affected_reenable = (
            op.operation_type == "enable"
            and not pending_renewal
            and paid_mutations.affected_later_reenable(session, sub)
        )
    adapter = factory(endpoint, secret_ref)
    mutation_possible = previous != "pending"
    try:
        await adapter.health()
        await _fresh_group(adapter, binding)
        snapshot = await adapter.find_account(binding.username)
        if op.operation_type == "provision":
            mutation_possible = mutation_possible or snapshot is not None
            assert term is not None
            if snapshot is None:
                # The same unique username is used even after a lost response: never a new identity.
                await _fresh_group(adapter, binding)
                if not _paid_selection_safe(engine, operation_id):
                    return
                try:
                    mutation_possible = True
                    snapshot = await adapter.create_account(
                        username=binding.username,
                        group_id=binding.group_external_id,
                        traffic_bytes=term.resulting_bytes,
                        duration_seconds=term.duration_seconds,
                        ownership_marker=binding.ownership_marker,
                    )
                except ProviderError as error:
                    if (
                        error.code in (Code.INVALID_REQUEST, Code.AUTH_CONFIGURATION)
                        and previous == "pending"
                    ):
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
                    if error.code in (Code.INVALID_REQUEST, Code.AUTH_CONFIGURATION):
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
                    if (
                        error.code in (Code.INVALID_REQUEST, Code.AUTH_CONFIGURATION)
                        and previous == "pending"
                    ):
                        mutation_possible = False
                    raise
            snapshot = await adapter.read_account(snapshot.external_id)
            _owned(snapshot, binding, sub.provider_account_id)
            expected = (
                "disabled"
                if disabled
                else (
                    "on_hold"
                    if sub.activation_at is None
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
        with Session(engine) as session, session.begin():
            _, current = subscriptions._locked_operation(
                session, operation_id, check_beneficiary=False
            )
            if current.status not in ("running", "uncertain"):
                return
            # Reads and lost-response conflicts cannot prove an earlier write did not happen.
            definitive = (
                not mutation_possible
                and previous == "pending"
                and error.code
                in (
                    Code.INVALID_REQUEST,
                    Code.AUTH_CONFIGURATION,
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
        raise
    with Session(engine) as session, session.begin():
        current_sub, current_op = subscriptions._locked_operation(session, operation_id)
        if current_op.status == "succeeded":
            return
        observation = _observation(session, current_sub, snapshot)
        paid_mutations.retain_result(session, current_sub, current_op, snapshot, observation)
        subscriptions.apply_verified_operation_success(
            session,
            VerifiedOperationSuccess(
                operation_id,
                binding.provider_connection_id,
                snapshot.external_id,
                snapshot.observed_at,
                str(observation.id),
                reconciled=current_op.status == "uncertain",
            ),
        )
        if current_op.operation_type == "rotate_link":
            from flexvpn import link_rotation

            link_rotation.notify(session, current_op, succeeded=True)
        else:
            inventory.finish_manual(session, current_sub.id, success=True)
        if session.get(ProviderPoll, current_sub.id) is None:
            session.add(
                ProviderPoll(
                    subscription_id=current_sub.id,
                    next_poll_at=datetime.now(UTC) + timedelta(seconds=60),
                )
            )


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


async def poll_subscription(
    engine: Engine, subscription_id: UUID, factory: AdapterFactory = runtime_adapter
) -> None:
    key = int.from_bytes(subscription_id.bytes[:8], "big", signed=True)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as mutex:
        if not mutex.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}):
            return
        try:
            await _poll_subscription(engine, subscription_id, factory)
        finally:
            mutex.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})


async def _poll_subscription(
    engine: Engine, subscription_id: UUID, factory: AdapterFactory = runtime_adapter
) -> None:
    from flexvpn import paid_mutations

    with Session(engine, expire_on_commit=False) as session, session.begin():
        poll = session.get(ProviderPoll, subscription_id, with_for_update=True)
        now = datetime.now(UTC)
        if poll is None or poll.next_poll_at > now:
            return
        poll.next_poll_at = now + timedelta(seconds=60)
        sub = session.get(Subscription, subscription_id)
        binding = session.get(ProviderBinding, subscription_id)
        assert sub is not None and binding is not None
        connection = session.get(ProviderConnection, binding.provider_connection_id)
        if connection is None or not connection.enabled or connection.endpoint != binding.endpoint:
            raise ValueError("Provider configuration changed")
        endpoint, secret_ref = connection.endpoint, connection.secret_ref
    if sub.provider_account_id is None:
        return
    try:
        snapshot = await factory(endpoint, secret_ref).read_account(sub.provider_account_id)
        _owned(snapshot, binding, sub.provider_account_id)
        activation_error = None
        with Session(engine) as session, session.begin():
            current = subscriptions._subscription(session, subscription_id)
            poll = session.get(ProviderPoll, subscription_id, with_for_update=True)
            assert poll is not None
            if poll.last_observed_at and snapshot.observed_at <= poll.last_observed_at:
                return
            if session.scalar(
                select(ProviderOperation.id).where(
                    ProviderOperation.subscription_id == subscription_id,
                    ProviderOperation.status.in_(("pending", "running", "uncertain")),
                )
            ):
                return
            observation = _observation(session, current, snapshot)
            poll.last_observed_at = snapshot.observed_at
            term = session.get(SubscriptionTerm, current.confirmed_term_id)
            if term is None or snapshot.usage.limit_bytes != paid_mutations.confirmed_limit(
                session, current
            ):
                raise ProviderError(Code.CONFLICT)
            if current.state == "on_hold":
                traffic_at = snapshot.connection.latest_traffic_at
                if (
                    paid_mutations.qualifying_cycle_usage(session, current, snapshot)
                    and traffic_at
                    and traffic_at >= max(binding.created_at, term.effective_at)
                ):
                    if poll.observed_activation_at is None:
                        poll.observed_activation_at = traffic_at
                    if snapshot.state == "active":
                        if (
                            snapshot.expires_at is None
                            or snapshot.expires_at <= poll.observed_activation_at
                        ):
                            activation_error = ProviderError(Code.UNSUPPORTED)
                        else:
                            subscriptions.apply_verified_first_connection(
                                session,
                                VerifiedFirstConnection(
                                    current.id,
                                    current.provider_connection_id,
                                    snapshot.external_id,
                                    poll.observed_activation_at,
                                    str(observation.id),
                                    snapshot.expires_at,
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
            if snapshot.usage.remaining_bytes is not None:
                subscriptions.append_verified_usage(
                    session,
                    VerifiedUsageObservation(
                        current.id,
                        current.provider_connection_id,
                        snapshot.external_id,
                        snapshot.usage.remaining_bytes,
                        snapshot.observed_at,
                        snapshot.observed_at + timedelta(seconds=120),
                        str(observation.id),
                        snapshot.usage.used_bytes,
                    ),
                )
            if current.state != snapshot.state:
                subscriptions.mark_sync_problem(
                    session, current.id, error_code="provider_divergence"
                )
        # Retain the first observed traffic evidence even when expiry blocks activation.
        if activation_error is not None:
            raise activation_error
    except ProviderError as error:
        with Session(engine) as session, session.begin():
            subscriptions.mark_sync_problem(session, subscription_id, error_code=error.code.value)
        raise


def maintenance(engine: Engine, factory: AdapterFactory = runtime_adapter) -> None:
    claims = claim_events(
        engine,
        limit=20,
        lease=timedelta(minutes=2),
        event_types=("provider.execute", "test_grant.fulfillment_requested"),
    )
    for claim in claims:
        try:
            if claim.event_type == "test_grant.fulfillment_requested":
                with Session(engine) as session, session.begin():
                    prepare_test_grant(session, claim.aggregate_id)
            else:
                asyncio.run(execute_operation(engine, claim.aggregate_id, factory))
            acknowledge(engine, claim)
        except (ProviderError, ValueError):
            acknowledge(
                engine,
                claim,
                failure="provider_pending",
                retry_at=datetime.now(UTC) + timedelta(seconds=60),
            )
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
        except (ProviderError, ValueError):
            continue
