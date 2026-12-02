"""X-UI (3x-ui v2.8.11, Shadowsocks) inside FlexVPN's existing provider flows (Issue #101 B).

Nothing here is a second order, payment, wallet or worker system: X-UI services use the same
subscriptions, terms, provider operations, bindings, observations, polls, paid intents and
outbox as PasarGuard. Only what the panel really does differently lives here.

- Credentials: one server secret slot (`secret://xui/panel-1`: XUI_PANEL_URL, XUI_USERNAME,
  XUI_PASSWORD, set with `sudo flexvpn config set-xui`), usable only for the panel URL saved
  with it. The password never enters the database, the Admin, logs or audit.
- Writes: an adapter can write only inside `writer_scope()`, which the ops executor enters
  after it holds the executor advisory lock (`ops.EXECUTOR_LOCK`); every other process (API,
  bot, worker) builds read-only adapters, and the adapter refuses a write before any request.
- Destination: an inbound is a provider group whose external id is `<inbound id>:<fingerprint>`
  (`providers.xui.inbound_fingerprint`), so a deleted and recreated inbound is a new group and
  the old destination stops selling instead of being reused.
- Identity: the binding (email = 8 random characters, ownership marker) and the client key and
  subscription id (`XuiPendingIdentity`) are committed with the operation start BEFORE the first
  write; a retry reads first and resends exactly these values. The key row is deleted once the
  operation is settled.
- Renewal: the one shared policy (`paid_provider_contract.plan_reading`) on a neutral reading;
  the absolute quota and validity are persisted (paid intent, replan and dispatch marker) before
  the write and reconciled by reading after an uncertain result.
"""

import asyncio
import contextlib
import hashlib
import os
import re
import time
import weakref
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
from pydantic import SecretStr
from sqlalchemy import delete, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from flexvpn.models import (
    PaidMutationDispatch,
    PaidMutationResult,
    PaidProviderIntent,
    ProviderBinding,
    ProviderConnection,
    ProviderObservation,
    ProviderOperation,
    ProviderPoll,
    Subscription,
    SubscriptionTerm,
    XuiPendingIdentity,
)
from flexvpn.paid_provider_contract import RenewalIntent, _finite_reading, plan_reading
from flexvpn.providers import xui
from flexvpn.providers.base import (
    AccountReading,
    ProviderError,
    ProviderGroupDescriptor,
)
from flexvpn.providers.base import ProviderErrorCode as Code

SECRET_REF = "secret://xui/panel-1"
URL_ENV, USER_ENV, PASSWORD_ENV = "XUI_PANEL_URL", "XUI_USERNAME", "XUI_PASSWORD"
# Owner decision 2026-12-01: only aes-256-gcm inbounds are sellable (providers.xui._eligibility).
METHOD = "aes-256-gcm"
_EXTERNAL = re.compile(r"([1-9][0-9]{0,9}):([0-9a-f]{24})")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# Test hooks only (never set in production): a deterministic transport and DNS resolver.
TRANSPORT: httpx.AsyncBaseTransport | None = None
RESOLVER: xui.Resolver | None = None

_WRITER = False
_POOLS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, httpx.AsyncClient]]"
_POOLS = weakref.WeakKeyDictionary()


def is_xui_ref(secret_ref: str) -> bool:
    return secret_ref.startswith("secret://xui/")


def _normalized(url: str) -> str:
    return url.strip().rstrip("/")


def slot_origin() -> str | None:
    return _normalized(os.environ.get(URL_ENV, "")) or None


def slot_configured() -> bool:
    return bool(slot_origin() and os.environ.get(USER_ENV) and os.environ.get(PASSWORD_ENV))


def set_writer(allowed: bool) -> None:
    """Called only by the ops executor: on after it holds the executor advisory lock, off
    when it stops or loses that lock's connection."""
    global _WRITER
    _WRITER = allowed is True


@contextlib.contextmanager
def writer_scope() -> Iterator[None]:
    """For tests and the synchronous maintenance sweeps run in place of the ops service."""
    previous = _WRITER
    set_writer(True)
    try:
        yield
    finally:
        set_writer(previous)


WRITE_LOCK_NAMESPACE = 830014
WRITE_LOCK_WAIT = 60.0  # seconds; then the claim is retried later (nothing was sent)


@contextlib.asynccontextmanager
async def panel_write_lock(engine: Engine, endpoint: str) -> AsyncIterator[None]:
    """Serializes every X-UI client write of one panel ACROSS processes: a PostgreSQL
    session advisory lock keyed by the panel URL, held from the operation's first read to its
    read-back. An executor that lost its control lock, or a replaced process still finishing a
    request, keeps it until done (or until its database session ends), so a new executor never
    writes beside it. Reads (polls, links, checks) and PasarGuard never take it."""
    key = int.from_bytes(hashlib.sha256(_normalized(endpoint).encode()).digest()[:4], "big")
    key -= 2**31 if key >= 2**31 else 0
    connection = await asyncio.to_thread(
        lambda: engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    )
    query = text("SELECT pg_try_advisory_lock(:ns, :key)")
    params = {"ns": WRITE_LOCK_NAMESPACE, "key": key}
    try:
        deadline = time.monotonic() + WRITE_LOCK_WAIT
        while not await asyncio.to_thread(lambda: bool(connection.scalar(query, params))):
            if time.monotonic() >= deadline:
                from flexvpn.provisioning import OperationBusy

                raise OperationBusy("Another X-UI write on this panel is still running")
            await asyncio.sleep(0.05)
        try:
            yield
        finally:
            await asyncio.to_thread(
                connection.execute, text("SELECT pg_advisory_unlock(:ns, :key)"), params
            )
    finally:
        await asyncio.to_thread(connection.close)


def adapter(endpoint: str, secret_ref: str) -> xui.XuiAdapter:
    """The panel adapter for a connection; a writer only inside `writer_scope()`."""

    def resolve(reference: str) -> SecretStr:
        # Explicit binding: the slot's password is used only for the panel URL saved with it.
        if reference != SECRET_REF or _normalized(endpoint) != slot_origin():
            raise ProviderError(Code.AUTH_CONFIGURATION)
        password = os.environ.get(PASSWORD_ENV)
        if not password:
            raise ProviderError(Code.AUTH_CONFIGURATION)
        return SecretStr(password)

    client = None
    if TRANSPORT is None:
        with contextlib.suppress(RuntimeError):  # no running loop: a short-lived client
            pools = _POOLS.setdefault(asyncio.get_running_loop(), {})
            client = pools.get(endpoint)
            if client is None:
                from flexvpn.providers.pasarguard import pooled_client

                client = pools[endpoint] = pooled_client()
    return xui.XuiAdapter(
        endpoint,
        os.environ.get(USER_ENV, ""),
        secret_ref,
        resolve,
        transport=TRANSPORT,
        client=client,
        writer=_WRITER,
        resolver=RESOLVER,
    )


# -- destinations ---------------------------------------------------------------------------


def external_id(inbound: xui.XuiInbound) -> str:
    return f"{inbound.inbound_id}:{inbound.fingerprint}"


def destination_of(value: str) -> tuple[int, str]:
    match = _EXTERNAL.fullmatch(value)
    if match is None:
        raise ProviderError(Code.INVALID_REQUEST)
    return int(match.group(1)), match.group(2)


def label(inbound: xui.XuiInbound) -> str:
    name = inbound.remark.strip() or inbound.tag
    return f"{name} · Shadowsocks · {inbound.port}"[:200]


async def groups(panel: xui.XuiAdapter) -> list[ProviderGroupDescriptor]:
    """Every Shadowsocks inbound with an identity, as a provider group; only a sellable one
    (aes-256-gcm, enabled, no inbound-wide limit or reset) is enabled. One request."""
    return [
        ProviderGroupDescriptor(external_id(item), label(item), item.ineligible is None)
        for item in await panel.all_inbounds()
        if item.fingerprint is not None
    ]


async def verify_destination(endpoint: str, secret_ref: str, group_external_id: str) -> None:
    """Pre-sale check: the recorded inbound still exists with the same identity and sells."""
    inbound_id, fingerprint = destination_of(group_external_id)
    await adapter(endpoint, secret_ref).destination(inbound_id, fingerprint)


# -- readings -------------------------------------------------------------------------------


def _ms(value: datetime) -> int:
    """Exact milliseconds of a datetime (integer arithmetic, no float rounding)."""
    return (value - _EPOCH) // timedelta(milliseconds=1)


def reading(state: xui.XuiClientState) -> AccountReading:
    """FlexVPN's view of one client. X-UI has no separate quota-exhausted state (2.8.11 keeps
    the client enabled and stops it in Xray): an exhausted client in its validity is `active`
    with nothing remaining, exactly like FlexVPN's own model."""
    now_ms = _ms(state.observed_at)
    if not state.enabled:
        value = "disabled"
    elif state.expiry_ms < 0:
        value = "on_hold"
    elif 0 < state.expiry_ms <= now_ms:
        value = "expired"
    else:
        value = "active"
    return AccountReading(
        state.email,
        value,
        state.limit_bytes,
        state.used_bytes,
        state.lifetime_used_bytes,
        state.remaining_bytes,
        state.expires_at,
        state.on_hold_duration_seconds,
        state.last_traffic_at,
        state.observed_at,
    )


async def read_status(endpoint: str, secret_ref: str, binding: ProviderBinding) -> AccountReading:
    """Status poll: one light request (the usage row of this email on its inbound)."""
    inbound_id, _ = destination_of(binding.group_external_id)
    return reading(await adapter(endpoint, secret_ref).read_client(inbound_id, binding.username))


async def read_owned(endpoint: str, secret_ref: str, binding: ProviderBinding) -> AccountReading:
    """Before money, renewal, refund or service-change decisions: destination identity and the
    client's ownership marker are proven, then its state is read."""
    inbound_id, fingerprint = destination_of(binding.group_external_id)
    state = await adapter(endpoint, secret_ref).read_owned(
        inbound_id, fingerprint, binding.username, binding.ownership_marker
    )
    return reading(state)


async def verify_renewal_target(
    endpoint: str, secret_ref: str, binding: ProviderBinding, service_state: str
) -> None:
    """Before any money for a renewal (Issue #101): the client still exists with this service's
    ownership marker on the same inbound identity, the inbound still sells, and its state can be
    renewed by the shared policy (fresh, finite, disabled exactly when FlexVPN says so).
    Fulfillment checks again before the write."""
    inbound_id, fingerprint = destination_of(binding.group_external_id)
    state = await adapter(endpoint, secret_ref).read_owned(
        inbound_id, fingerprint, binding.username, binding.ownership_marker, eligible=True
    )
    current = reading(state)
    _finite_reading(current, datetime.now(UTC))
    if current.state not in ("active", "on_hold", "expired", "disabled") or (
        current.state == "disabled"
    ) != (service_state == "disabled"):
        raise ProviderError(Code.CONFLICT)


def plan_renewal(
    snapshot: AccountReading,
    *,
    purchased_bytes: int,
    duration_seconds: int,
    waiting_duration_seconds: int,
    now: datetime,
    waiting_usage_baseline: tuple[int, int] | None = None,
) -> RenewalIntent:
    """The shared renewal policy on an X-UI reading (no PasarGuard-only precondition)."""
    if not isinstance(snapshot, AccountReading):
        raise ProviderError(Code.CONFLICT)
    return plan_reading(
        snapshot,
        purchased_bytes=purchased_bytes,
        duration_seconds=duration_seconds,
        waiting_duration_seconds=waiting_duration_seconds,
        now=now,
        waiting_usage_baseline=waiting_usage_baseline,
    )


# -- links ----------------------------------------------------------------------------------


async def links(endpoint: str, secret_ref: str, binding: ProviderBinding) -> xui.XuiLinks:
    """The subscription link and the direct config, each proven on its own (read-only)."""
    inbound_id, fingerprint = destination_of(binding.group_external_id)
    return await adapter(endpoint, secret_ref).links(
        inbound_id, fingerprint, binding.username, binding.ownership_marker
    )


# -- identity -------------------------------------------------------------------------------


def _store_identity(session: Session, operation_id: UUID, email: str) -> None:
    if session.get(XuiPendingIdentity, operation_id) is not None:
        return
    identity = xui.new_client_identity(email, METHOD)
    session.add(
        XuiPendingIdentity(
            operation_id=operation_id,
            client_key=identity.password.get_secret_value(),
            sub_id=identity.sub_id,
        )
    )
    session.flush()


def _identity(session: Session, operation_id: UUID, email: str) -> xui.XuiClientIdentity:
    row = session.get(XuiPendingIdentity, operation_id)
    if row is None:
        # Never invent a new key for an operation that may already have been sent.
        raise ProviderError(Code.CONFLICT)
    return xui.XuiClientIdentity(email, SecretStr(row.client_key), row.sub_id)


def _forget_identity(engine: Engine, operation_id: UUID) -> None:
    with Session(engine) as session, session.begin():
        session.execute(
            delete(XuiPendingIdentity).where(XuiPendingIdentity.operation_id == operation_id)
        )


# -- operations -----------------------------------------------------------------------------


async def _allocate(
    engine: Engine,
    operation_id: UUID,
    panel: xui.XuiAdapter,
    connection_id: UUID,
    group_external_id: str,
) -> ProviderBinding:
    """A free 8-character email while nothing was sent; binding, client key, subscription id
    and the operation start committed together before the first (and only) create."""
    from flexvpn import provisioning, subscriptions

    inbound_id, fingerprint = destination_of(group_external_id)
    await panel.destination(inbound_id, fingerprint)
    for _ in range(provisioning.USERNAME_ATTEMPTS):
        candidate = provisioning.new_username()
        with Session(engine) as session:
            taken = session.scalar(
                select(ProviderBinding.subscription_id).where(
                    ProviderBinding.provider_connection_id == connection_id,
                    ProviderBinding.username == candidate,
                )
            )
        if taken is not None or not await panel.email_free(candidate):
            continue
        try:
            with Session(engine, expire_on_commit=False) as session, session.begin():
                sub, op = subscriptions._locked_operation(session, operation_id)
                if op.status != "pending" or session.get(ProviderBinding, sub.id) is not None:
                    raise provisioning.OperationBusy("Provider operation changed during allocation")
                binding = provisioning.bind_operation(session, op, username=candidate)
                _store_identity(session, op.id, candidate)
                subscriptions.start_operation(session, op.id)
                session.refresh(binding)
            return binding
        except IntegrityError:
            continue
    raise ProviderError(Code.CONFLICT)


def _planned_previous_ms(intent: RenewalIntent) -> int:
    """The panel's raw expiry the renewal was planned from (absolute, waiting or none)."""
    if intent.previous_expiry is not None:
        return _ms(intent.previous_expiry)
    if intent.previous_on_hold_duration is not None:
        return -intent.previous_on_hold_duration * 1000
    return 0


async def _renew(
    engine: Engine,
    operation_id: UUID,
    binding: ProviderBinding,
    panel: xui.XuiAdapter,
) -> xui.XuiClientState:
    from flexvpn import paid_mutations

    inbound_id, fingerprint = destination_of(binding.group_external_id)
    with Session(engine) as session:
        row = session.get(PaidProviderIntent, operation_id)
        operation = session.get(ProviderOperation, operation_id)
        if row is None or row.kind != "renew" or operation is None:
            raise ProviderError(Code.UNSUPPORTED)
        intent = paid_mutations.renewal_intent(session, operation_id)
        dispatched = session.get(PaidMutationDispatch, (operation_id, "renew")) is not None
        started = operation.started_at
        session.expunge(operation)
    if started is None:
        raise ProviderError(Code.CONFLICT)
    current = await panel.read_owned(
        inbound_id, fingerprint, binding.username, binding.ownership_marker
    )
    now = reading(current)
    if not dispatched:
        if intent.state == "active":
            # Validity restarts at dispatch, not at payment: final revision committed with the
            # dispatch marker before the write (same rows and guards as PasarGuard).
            intent = paid_mutations._active_dispatch(
                engine, operation, binding, now, owned=lambda: None, plan=plan_renewal
            )
        else:
            if (
                now.state != intent.previous_state
                or (intent.previous_state == "on_hold" and now.used_bytes != intent.previous_used)
                or now.expires_at != intent.previous_expiry
                or now.on_hold_duration_seconds != intent.previous_on_hold_duration
                or now.limit_bytes != intent.previous_limit
                or now.used_bytes < intent.previous_used
                or now.lifetime_used_bytes - now.used_bytes
                != intent.previous_lifetime - intent.previous_used
            ):
                raise ProviderError(Code.CONFLICT, reason="changed_since_plan")
            paid_mutations._dispatch(engine, operation, "renew")
    # Dispatched now or earlier: the frozen absolute values. After an uncertain reply the
    # adapter reads first and sends nothing when they are already applied; it resends only
    # when the client still holds exactly the planned-from values.
    state = await panel.renew_client(
        inbound_id,
        fingerprint,
        binding.username,
        binding.ownership_marker,
        limit_bytes=intent.limit_bytes,
        state=intent.state,
        expires_at=intent.expires_at,
        duration_seconds=None if intent.state == "active" else intent.duration_seconds,
        previous_limit_bytes=intent.previous_limit,
        previous_expiry_ms=_planned_previous_ms(intent),
        operation_started=started,
    )
    if state.used_bytes < intent.previous_used:
        raise ProviderError(Code.UNCERTAIN_MUTATION)
    return state


def _retain(
    session: Session,
    sub: Subscription,
    operation: ProviderOperation,
    result: AccountReading,
    observation: ProviderObservation,
) -> None:
    """The verified renewal result for the subscription (PaidMutationResult), as PasarGuard's
    `retain_result` does; first use during an On Hold renewal is kept as activation."""
    from flexvpn import paid_mutations

    row = session.get(PaidProviderIntent, operation.id)
    if row is None:
        return
    if row.kind != "renew":
        raise ProviderError(Code.CONFLICT)
    intent = paid_mutations.renewal_intent(session, operation.id)
    activation: datetime | None = None
    if result.limit_bytes != intent.limit_bytes or result.used_bytes < intent.previous_used:
        raise ProviderError(Code.UNCERTAIN_MUTATION)
    if intent.state == "active":
        assert intent.expires_at is not None
        if (
            result.state != "active"
            or result.expires_at is None
            or _ms(result.expires_at) != int(intent.expires_at.timestamp() * 1000)
        ):
            raise ProviderError(Code.UNCERTAIN_MUTATION)
        activation = sub.activation_at
    elif intent.state == "on_hold" and result.state == "active" and result.expires_at:
        # The panel started the new validity at the first traffic after this renewal.
        activation = result.expires_at - timedelta(seconds=intent.duration_seconds)
    elif result.state != intent.state:
        raise ProviderError(Code.UNCERTAIN_MUTATION)
    session.add(
        PaidMutationResult(
            operation_id=operation.id,
            observation_id=observation.id,
            term_id=row.term_id,
            state=result.state,
            activation_at=activation,
            expiry_at=result.expires_at,
        )
    )
    poll = session.get(ProviderPoll, sub.id)
    if poll is not None and result.state == "on_hold":
        poll.observed_activation_at = None
        poll.last_observed_at = result.observed_at
    session.flush()


async def execute_operation(engine: Engine, operation_id: UUID) -> None:
    """One X-UI provider operation under the caller's per-subscription advisory mutex."""
    from flexvpn import provisioning, subscriptions
    from flexvpn.gifts import recipient_available

    if not _WRITER:
        # Only the ops executor holding the executor lock writes; nothing changes here and the
        # claim is retried there (never a failure recorded by another process).
        raise ProviderError(Code.CAPABILITY_RESTRICTED, reason="not_ops_executor")
    if not provisioning._paid_selection_safe(engine, operation_id):
        return
    with Session(engine, expire_on_commit=False) as session, session.begin():
        sub, op = subscriptions._locked_operation(session, operation_id)
        if op.status in ("succeeded", "failed", "refunded"):
            return
        if op.status == "pending" and refund_unsettled(session, sub.id):
            # A refund's panel effect comes first; nothing sent, retried later.
            raise ValueError("Refund not yet applied to the panel")
        binding = session.get(ProviderBinding, sub.id)
        allocate = binding is None
        group_external_id = ""
        if allocate:
            if op.operation_type != "provision" or op.status != "pending":
                raise ValueError("Controlled provider binding required")
            connection, group_external_id = provisioning._bindable(session, sub)
        else:
            assert binding is not None
            bound = session.get(ProviderConnection, binding.provider_connection_id)
            if (
                bound is None
                or not bound.enabled
                or not provisioning.same_panel(session, bound, binding.endpoint)
            ):
                raise ValueError("Provider configuration changed")
            connection = bound
        if op.operation_type in ("provision", "enable") and not recipient_available(
            session, sub.user_id
        ):
            raise ValueError("Customer unavailable")
        term = session.get(SubscriptionTerm, op.term_id) if op.term_id else None
        previous, kind = op.status, op.operation_type
        endpoint, secret_ref, connection_id = (
            connection.endpoint,
            connection.secret_ref,
            connection.id,
        )
        expiry_at = sub.expiry_at
    panel = adapter(endpoint, secret_ref)
    if previous == "pending" and not allocate:
        assert binding is not None
        with Session(engine) as session, session.begin():
            _, current = subscriptions._locked_operation(session, operation_id)
            if current.status != "pending":
                raise provisioning.OperationBusy("Provider operation changed before it started")
            if kind == "rotate_link":
                _store_identity(session, operation_id, binding.username)
            subscriptions.start_operation(session, operation_id)
    if allocate:
        # Errors here leave the operation pending; nothing was sent to the panel yet.
        binding = await _allocate(engine, operation_id, panel, connection_id, group_external_id)
    assert binding is not None
    inbound_id, fingerprint = destination_of(binding.group_external_id)
    email, marker = binding.username, binding.ownership_marker
    mutation_possible = previous != "pending"
    try:
        # One writer per panel across processes (v2.8.11 loses concurrent client writes).
        async with panel_write_lock(engine, endpoint):
            if kind == "provision":
                assert term is not None
                with Session(engine) as session:
                    identity = _identity(session, operation_id, email)
                    started = session.scalar(
                        select(ProviderOperation.started_at).where(
                            ProviderOperation.id == operation_id
                        )
                    )
                if started is None or not provisioning._paid_selection_safe(engine, operation_id):
                    return
                mutation_possible = True
                try:
                    state = await panel.create_client(
                        inbound_id,
                        fingerprint,
                        identity,
                        limit_bytes=term.resulting_bytes,
                        # A create term always has one; 0 is refused before any request.
                        duration_seconds=term.duration_seconds or 0,
                        ownership_marker=marker,
                        operation_started=started,
                    )
                except ProviderError as error:
                    if error.code in provisioning.NOTHING_SENT and previous == "pending":
                        mutation_possible = False
                    raise
                if (
                    state.state != "on_hold"
                    or state.used_bytes != 0
                    or state.limit_bytes != term.resulting_bytes
                ):
                    raise ProviderError(Code.UNCERTAIN_MUTATION)
            elif kind == "renew":
                if not provisioning._paid_selection_safe(engine, operation_id):
                    return
                mutation_possible = True
                state = await _renew(engine, operation_id, binding, panel)
            elif kind == "rotate_link":
                with Session(engine) as session:
                    identity = _identity(session, operation_id, email)
                mutation_possible = True
                state = await panel.rotate_credentials(
                    inbound_id, fingerprint, email, marker, identity
                )
            elif kind in ("disable", "enable"):
                disabled = kind == "disable"
                before = await panel.read_owned(inbound_id, fingerprint, email, marker)
                if not disabled and before.remaining_bytes == 0:
                    raise ProviderError(Code.INVALID_REQUEST)
                if before.enabled == disabled:
                    mutation_possible = True
                state = await panel.set_enabled(
                    inbound_id, fingerprint, email, marker, enabled=not disabled
                )
                expected = (
                    "disabled"
                    if disabled
                    else "on_hold"
                    if expiry_at is None  # never activated (an added one may lack it)
                    else "expired"
                    if expiry_at and expiry_at <= state.observed_at
                    else "active"
                )
                if (
                    reading(state).state != expected
                    or state.expiry_ms != before.expiry_ms
                    or state.limit_bytes != before.limit_bytes
                ):
                    raise ProviderError(Code.UNCERTAIN_MUTATION)
            else:
                raise ProviderError(Code.UNSUPPORTED)
    except ProviderError as error:
        definitive = provisioning.settle_problem(
            engine,
            operation_id,
            error,
            mutation_possible=mutation_possible,
            previous=previous,
        )
        if definitive is None:
            return
        if definitive:
            _forget_identity(engine, operation_id)
        raise
    result = reading(state)

    def retain(
        session: Session, sub: Subscription, op: ProviderOperation, obs: ProviderObservation
    ) -> None:
        _retain(session, sub, op, result, obs)

    provisioning.settle_success(engine, operation_id, binding, result, retain)
    _forget_identity(engine, operation_id)


async def delete_client(engine: Engine, endpoint: str, secret_ref: str, binding: Any) -> str | None:
    """Permanent removal of one owned client; None on proven absence, else a stable reason."""
    if not _WRITER:
        return "not_ops_executor"
    inbound_id, fingerprint = destination_of(binding.group_external_id)
    try:
        async with panel_write_lock(engine, endpoint):
            await adapter(endpoint, secret_ref).delete_client(
                inbound_id, fingerprint, binding.username, binding.ownership_marker
            )
    except ProviderError as error:
        if error.code == Code.CONFLICT:
            return "ownership_conflict"
        if error.code == Code.UNCERTAIN_MUTATION:
            return "provider_account_present"
        return f"provider_{error.code}"
    return None


# -- compatibility check (read-only) --------------------------------------------------------


async def probe(
    panel: xui.XuiAdapter, sample: ProviderBinding | None, known_group: str | None
) -> dict[str, tuple[str, str | None]]:
    """The READ capabilities X-UI really has: `system` = login and the panel's subscription
    settings (enabled, a safe public HTTPS address), `groups` = the inbound list, `group` = one
    recorded inbound with the same identity, `account` = one client this service created,
    with its ownership marker. Stops at the first transient failure."""
    from flexvpn.provider_compatibility import TRANSIENT, failure

    results: dict[str, tuple[str, str | None]] = {}

    async def system() -> None:
        problem = await panel.subscription_check()
        if problem is not None:
            results["system"] = (
                "unavailable" if problem == "subscription_unreachable" else "incompatible",
                problem,
            )

    listed: list[str] = []

    async def groups_read() -> None:
        listed.extend(external_id(i) for i in await panel.all_inbounds() if i.fingerprint)

    async def group_read() -> None:
        target = known_group if known_group in listed else (listed[0] if listed else None)
        if target is None:
            results["group"] = ("not_tested", "no_sample")
            return
        inbound_id, fingerprint = destination_of(target)
        try:
            await panel._inbound(inbound_id, fingerprint)
        except ProviderError as error:
            if error.code in (Code.NOT_FOUND, Code.CONFLICT):
                results["group"] = ("not_tested", "missing_group")
                return
            raise

    async def account_read() -> None:
        if sample is None:
            results["account"] = ("not_tested", "no_sample")
            return
        inbound_id, fingerprint = destination_of(sample.group_external_id)
        try:
            await panel.read_owned(
                inbound_id, fingerprint, sample.username, sample.ownership_marker
            )
        except ProviderError as error:
            if error.code == Code.NOT_FOUND:
                results["account"] = ("not_tested", "sample_missing")
                return
            raise

    for name, call in (
        ("system", system),
        ("groups", groups_read),
        ("group", group_read),
        ("account", account_read),
    ):
        try:
            await call()
        except ProviderError as error:
            results[name] = failure(error)
            if results[name][1] in TRANSIENT:
                break
            continue
        results.setdefault(name, ("compatible", None))
    return results


# -- refunds (Issue #101) -------------------------------------------------------------------

REFUND_EVENT = "xui.refund_reconcile"
REFUND_LEASE = timedelta(minutes=2)
REFUND_REVIEW_AFTER = 10  # failed attempts before admins are told (retries continue)


PANEL_REFUND_ACTIONS = ("revoke", "rollback")


def refund_unsettled(session: Session, subscription_id: UUID) -> bool:
    """A decided refund of this service whose panel effect is not settled yet (its outbox event
    is not completed). The money side is `RefundCase.state`; this is only the panel side. While
    true, the service is not renewed or changed, so a late retry of the refund can never undo
    rights from a later renewal."""
    from flexvpn.models import OutboxEvent

    return (
        session.scalar(
            select(OutboxEvent.id)
            .where(
                OutboxEvent.event_type == REFUND_EVENT,
                OutboxEvent.aggregate_id == subscription_id,
                OutboxEvent.status != "completed",
                OutboxEvent.payload["action"].astext.in_(PANEL_REFUND_ACTIONS),
            )
            .limit(1)
        )
        is not None
    )


async def reconcile_refund(
    engine: Engine, subscription_id: UUID, refund_id: UUID, action: str = "revoke"
) -> bool:
    """Apply one refund event to the panel; True when nothing more is to be done for it.

    - `suspend` (refund waiting for review) and `resume` (refund rejected): no panel change;
      the service stays exactly as it is and FlexVPN's restriction governs the customer side.
    - `revoke`/`rollback` only for a refund that is really decided (COMPLETED or
      BANK_PAYOUT_PENDING); any other state makes the event stale: settled, nothing sent.

    - Purchase refunded (`REFUNDED`): the client is removed (owned client only, proven absence
      is success), so no refunded quota or validity stays usable; FlexVPN history stays.
    - Renewal refunded (`ROLLBACK`): exactly that renewal is undone with absolute values from
      its frozen intent: the previous quota (usage since then counts against the earlier
      rights, the counters are never reset) and the previous validity; an On Hold renewal kept
      the same waiting duration, so only the quota returns. Nothing is sent when the renewal
      never reached the panel or is already undone.
    """
    from flexvpn import paid_mutations, provisioning
    from flexvpn.models import RefundCase, ServiceOrder, SubscriptionRestriction

    if not _WRITER:
        return False
    key = int.from_bytes(subscription_id.bytes[:8], "big", signed=True)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as mutex:
        if not mutex.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}):
            return False  # a provider operation of this service is running: later
        try:
            with Session(engine, expire_on_commit=False) as session:
                case = session.get(RefundCase, refund_id)
                order = session.get(ServiceOrder, case.order_id) if case else None
                binding = session.get(ProviderBinding, subscription_id)
                restriction = session.get(SubscriptionRestriction, subscription_id)
                if case is None or order is None or case.subscription_id != subscription_id:
                    raise LookupError("Refund not found")
                if action not in PANEL_REFUND_ACTIONS:
                    return True  # suspend/resume: no panel effect
                if case.state not in ("COMPLETED", "BANK_PAYOUT_PENDING"):
                    return True  # stale: the refund was not (or not yet) decided this way
                if binding is None:
                    return True  # never created on the panel
                # Only work that may already have reached the panel goes first. Pending work
                # never starts while this refund is unsettled (`execute_operation`), so waiting
                # for it here would make both wait forever.
                if session.scalar(
                    select(ProviderOperation.id).where(
                        ProviderOperation.subscription_id == subscription_id,
                        ProviderOperation.status.in_(("running", "uncertain")),
                    )
                ):
                    return False
                connection = session.get(ProviderConnection, binding.provider_connection_id)
                if connection is None or not provisioning.same_panel(
                    session, connection, binding.endpoint
                ):
                    return False
                endpoint, secret_ref = connection.endpoint, connection.secret_ref
                session.expunge(binding)
                intent: RenewalIntent | None = None
                if order.kind == "renewal":
                    operation = session.scalar(
                        select(ProviderOperation).where(ProviderOperation.business_key == order.id)
                    )
                    if operation is None or operation.status in ("refunded", "failed"):
                        return True  # the renewal never changed the panel
                    later = session.scalar(
                        select(ProviderOperation.id).where(
                            ProviderOperation.subscription_id == subscription_id,
                            ProviderOperation.operation_type == "renew",
                            ProviderOperation.status == "succeeded",
                            ProviderOperation.started_at > case.decided_at,
                        )
                    )
                    if later is not None:
                        return True  # stale: never touch a later renewal's rights
                    intent = paid_mutations.renewal_intent(session, operation.id)
                elif restriction is None or restriction.reason != "REFUNDED":
                    return True  # stale: the purchase refund no longer applies
            if intent is None:
                if await delete_client(engine, endpoint, secret_ref, binding) is not None:
                    return False
                with Session(engine) as session, session.begin():
                    poll = session.get(ProviderPoll, subscription_id)
                    if poll is not None:
                        session.delete(poll)
                return True
            inbound_id, fingerprint = destination_of(binding.group_external_id)
            async with panel_write_lock(engine, endpoint):
                await adapter(endpoint, secret_ref).restore_client(
                    inbound_id,
                    fingerprint,
                    binding.username,
                    binding.ownership_marker,
                    limit_bytes=intent.previous_limit,
                    expiry_ms=None if intent.state == "on_hold" else _planned_previous_ms(intent),
                    renewed_limit_bytes=intent.limit_bytes,
                )
            with Session(engine) as session, session.begin():
                poll = session.get(ProviderPoll, subscription_id, with_for_update=True)
                if poll is not None:
                    poll.next_poll_at = datetime.now(UTC)  # observe the restored state now
            return True
        finally:
            mutex.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})


async def handle_refund_claim(engine: Engine, claim: Any, factory: Any) -> None:
    """Ops work class for `xui.refund_reconcile`; retried with backoff until the panel matches,
    with one admin notice after repeated failures (money was already decided by the refund)."""
    import logging

    from flexvpn.outbox import settle

    try:
        done = await reconcile_refund(
            engine,
            claim.aggregate_id,
            UUID(str(claim.payload["refund_id"])),
            str(claim.payload.get("action", "")),
        )
    except ProviderError:
        done = False
    except Exception:
        logging.getLogger(__name__).exception("X-UI refund %s failed", claim.aggregate_id)
        done = False
    if done:
        settle(engine, claim)
        return
    if claim.attempt_count == REFUND_REVIEW_AFTER:
        from flexvpn.outbox import enqueue

        with Session(engine) as session, session.begin():
            enqueue(
                session,
                event_type="provider.refund_manual_review",
                aggregate_type="subscription",
                aggregate_id=claim.aggregate_id,
                payload={"subscription_id": str(claim.aggregate_id)},
                deduplication_key=f"provider.refund_review.{claim.payload['refund_id']}",
            )
    delay = min(30 * 2 ** min(claim.attempt_count, 6), 1800)
    settle(
        engine,
        claim,
        failure="provider_pending",
        retry_at=datetime.now(UTC) + timedelta(seconds=delay),
    )
