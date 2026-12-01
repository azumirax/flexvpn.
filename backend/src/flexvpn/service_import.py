"""Add a service bought outside the bot from its link or config (Issue #110, spec §2.2).

A customer sends a subscription link or an X-UI Shadowsocks config. The panel and the real
account are found with the panel's own API (read-only), and that same account is registered as
the customer's service: no client is created, nothing on the panel changes, and nothing
financial happens (no order, payment, ledger, wallet, inventory, commission or refund right).
From then on it is an ordinary service: the existing poll, service page, links, QR, renewal and
removal paths serve it through its binding (`ProviderBinding`, `imported:<creation time>`).

- Links: a connection's `subscription_bases` (Flex OS) recognize its links. Host (case
  insensitive), port and whole path segments must match; HTTP and HTTPS are equivalent, a missing
  port is the scheme's default port, any other port must be equal. The part after the base is the
  token (one path segment). The user's URL is never requested: X-UI links are matched by the
  panel's own client list, PasarGuard tokens by the panel's own validation on the connection's
  verified HTTPS origin.
- `ss://` (SIP002 as 3x-ui v2.8.11 generates it): matched on the X-UI connection by method and
  client key; the server address and the name after `#` are never trusted or contacted.
- Exactly one matching account, a supported state (finite quota and validity, not disabled) and a
  synchronized destination are required; an account already registered stays with its owner.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import ipaddress
import re
import time
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, undefer

from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    ProviderBinding,
    ProviderConnection,
    ProviderGroup,
    ProviderPoll,
    ServiceRevocation,
    Subscription,
    SubscriptionEvent,
    SubscriptionRestriction,
    SubscriptionTerm,
)
from flexvpn.providers.base import (
    AccountReading,
    ProviderError,
    VerifiedUsageObservation,
    account_reading,
)
from flexvpn.providers.base import ProviderErrorCode as Code

if TYPE_CHECKING:
    from flexvpn.provisioning import AdapterFactory

MAX_INPUT = 2048
MAX_BASES = 10
ATTEMPTS, WINDOW = 5, 600.0  # lookups per customer and window (seconds), per process
SS_METHOD = "aes-256-gcm"  # owner decision 2026-12-01 (Issue #101): the only sold cipher
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?")
_SEGMENT = re.compile(r"[A-Za-z0-9._~-]+")
_XUI_TOKEN = re.compile(r"[A-Za-z0-9_-]{1,64}")
_PG_TOKEN = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{14,511}")
_B64 = re.compile(r"[A-Za-z0-9+/_-]+={0,2}")
_DEFAULT_PORT = {"http": 80, "https": 443}
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class ImportRefused(ValueError):
    """Why nothing was added; `code` selects the customer's message (never panel text)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Added:
    subscription_id: UUID
    existing: bool  # the same customer had already added (or bought) this account


# ---------------------------------------------------------------------------- addresses


@dataclass(frozen=True)
class _Url:
    scheme: str
    host: str
    port: int | None  # None: the scheme's default port
    segments: tuple[str, ...]


def _url(value: str) -> _Url:
    value = value.strip()
    if (
        not value
        or len(value) > MAX_INPUT
        or any(c.isspace() or ord(c) < 32 or ord(c) > 126 or c in "\\%?#" for c in value)
    ):
        raise ValueError("Invalid address")
    parsed = urlsplit(value)
    if (
        parsed.scheme not in _DEFAULT_PORT
        or not parsed.netloc
        or "@" in parsed.netloc
        or parsed.username is not None
        or not parsed.hostname
    ):
        raise ValueError("Invalid address")
    host = parsed.hostname
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not _HOST.fullmatch(host):
            raise ValueError("Invalid host") from None
    port = parsed.port  # ValueError when malformed or out of range
    if port == 0:
        raise ValueError("Invalid port")
    if port == _DEFAULT_PORT[parsed.scheme]:
        port = None
    path = parsed.path
    if path and not path.startswith("/"):
        raise ValueError("Invalid path")
    parts = path.split("/")[1:]
    if parts and parts[-1] == "":
        parts = parts[:-1]  # one trailing slash
    if any(not _SEGMENT.fullmatch(p) or p in (".", "..") for p in parts):
        raise ValueError("Invalid path")
    return _Url(parsed.scheme, host, port, tuple(parts))


def normalize_base(value: str) -> str:
    """The stored form of a subscription base address (Flex OS input). ValueError otherwise."""
    url = _url(value)
    host = f"[{url.host}]" if ":" in url.host else url.host
    port = f":{url.port}" if url.port is not None else ""
    path = "".join(f"/{p}" for p in url.segments)
    return f"{url.scheme}://{host}{port}{path}/"


def _overlap(a: _Url, b: _Url) -> bool:
    shorter = min(len(a.segments), len(b.segments))
    return (a.host, a.port) == (b.host, b.port) and a.segments[:shorter] == b.segments[:shorter]


def check_bases(bases: list[str], others: list[str]) -> list[str]:
    """Normalized, de-duplicated bases; ValueError when any two of them, or one and another
    connection's base, could recognize the same link (equal or one path inside the other)."""
    result = list(dict.fromkeys(normalize_base(item) for item in bases))
    if len(result) > MAX_BASES:
        raise ValueError("Too many subscription addresses")
    mine = [_url(item) for item in result]
    theirs = [_url(item) for item in others]
    for index, url in enumerate(mine):
        if any(_overlap(url, other) for other in mine[index + 1 :] + theirs):
            raise ValueError("Overlapping subscription addresses")
    return result


def match_link(
    value: str, connections: list[ProviderConnection]
) -> tuple[ProviderConnection, str, str]:
    """(connection, base path, token) of the single registered base this link belongs to."""
    try:
        url = _url(value)
    except ValueError:
        raise ImportRefused("invalid_input") from None
    found: list[tuple[ProviderConnection, str, str]] = []
    for connection in connections:
        for base in connection.subscription_bases or []:
            try:
                known = _url(base)
            except ValueError:
                continue
            size = len(known.segments)
            if (
                (known.host, known.port) == (url.host, url.port)
                and len(url.segments) == size + 1
                and url.segments[:size] == known.segments
            ):
                path = "".join(f"/{p}" for p in known.segments)
                found.append((connection, path, url.segments[-1]))
    if not found:
        raise ImportRefused("unknown_address")
    if len({item[0].id for item in found}) != 1:
        raise ImportRefused("ambiguous")
    return found[0]


# ---------------------------------------------------------------------------- ss:// configs


@dataclass(frozen=True)
class SsConfig:
    method: str
    key: str
    port: int


def parse_ss(value: str) -> SsConfig:
    """SIP002 `ss://BASE64(method:key)@host:port[/][?params][#name]` (standard or URL-safe
    base64, padding optional, the user part percent-decoded once). The host may be an IP or a
    name and is never used; `#name` is display only. A plugin or a transport other than TCP is
    not a supported config."""
    value = value.strip()
    rest = value[5:].split("#", 1)[0]  # the display name is never used
    if (
        len(value) > MAX_INPUT
        or not value[:5].lower() == "ss://"
        or any(c.isspace() or ord(c) < 32 for c in rest)
    ):
        raise ImportRefused("invalid_input")
    rest, _, query = rest.partition("?")
    rest = rest.removesuffix("/")
    userinfo, at, hostport = rest.rpartition("@")
    if not at:
        raise ImportRefused("unsupported_config")  # the old whole-base64 form is not generated
    raw = unquote(userinfo)
    if not _B64.fullmatch(raw):
        raise ImportRefused("invalid_input")
    try:
        decoded = base64.b64decode(
            raw.replace("-", "+").replace("_", "/").rstrip("=") + "=" * (-len(raw.rstrip("=")) % 4),
            validate=True,
        ).decode()
        target = urlsplit(f"//{hostport}")
        port = target.port
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise ImportRefused("invalid_input") from None
    method, colon, key = decoded.partition(":")
    if not colon or not key or not target.hostname or port is None or not 0 < port <= 65535:
        raise ImportRefused("invalid_input")
    params = dict(item.partition("=")[::2] for item in query.split("&") if item)
    if (
        method != SS_METHOD
        or ":" in key
        or "plugin" in params
        or params.get("type", "tcp") != "tcp"
    ):
        raise ImportRefused("unsupported_config")
    if len(key) > 128:
        raise ImportRefused("invalid_input")
    return SsConfig(method, key, port)


# ---------------------------------------------------------------------------- panel lookup


@dataclass(frozen=True)
class _Found:
    connection_id: UUID
    endpoint: str
    group_external_id: str
    username: str
    marker: str
    reading: AccountReading


_attempts: dict[UUID, deque[float]] = {}
_locks: dict[tuple[int, UUID], asyncio.Lock] = {}


def _throttle(user_id: UUID) -> None:
    """At most ATTEMPTS lookups per customer and WINDOW in this process (every bot process has
    its own window): enough for typing mistakes, never a way to load the panels."""
    now = time.monotonic()
    recent = _attempts.setdefault(user_id, deque())
    while recent and now - recent[0] > WINDOW:
        recent.popleft()
    if len(recent) >= ATTEMPTS:
        raise ImportRefused("busy")
    recent.append(now)
    if len(_attempts) > 10_000:
        for key in [k for k, v in _attempts.items() if not v or now - v[-1] > WINDOW]:
            _attempts.pop(key, None)


def _lock(connection_id: UUID) -> asyncio.Lock:
    """One lookup per panel at a time in this process (an X-UI list can be large)."""
    key = (id(asyncio.get_running_loop()), connection_id)
    return _locks.setdefault(key, asyncio.Lock())


def _refused(error: ProviderError) -> ImportRefused:
    if error.code == Code.NOT_FOUND:
        return ImportRefused("not_found")
    if error.code == Code.CONFLICT:
        return ImportRefused("ambiguous" if error.reason == "ambiguous" else "unsupported_service")
    if error.code == Code.INVALID_REQUEST:
        return ImportRefused("invalid_input")
    return ImportRefused("panel_unavailable")


async def _xui(
    connection: ProviderConnection, *, sub_id: str | None = None, config: SsConfig | None = None
) -> _Found:
    from flexvpn import xui_service

    panel = xui_service.adapter(connection.endpoint, connection.secret_ref)  # read-only
    if config is not None:
        match = await panel.find_client(method=config.method, key=config.key, port=config.port)
    else:
        match = await panel.find_client(sub_id=sub_id)
    if match.inbound.ineligible is not None or match.inbound.fingerprint is None:
        raise ImportRefused("unsupported_service")  # not an approved Shadowsocks inbound
    state = await panel.read_client(match.inbound.inbound_id, match.email)
    return _Found(
        connection.id,
        connection.endpoint,
        xui_service.external_id(match.inbound),
        match.email,
        f"imported:{match.created_at_ms}",
        xui_service.reading(state),
    )


async def _pasarguard(
    connection: ProviderConnection, path: str, token: str, factory: AdapterFactory
) -> _Found:
    from flexvpn.provisioning import created_marker

    adapter = factory(connection.endpoint, connection.secret_ref)
    account = await adapter.subscription_account(path, token)
    snapshot = await adapter.read_account(account)
    if (
        len(snapshot.group_ids) != 1
        or snapshot.usage.reset_strategy != "no_reset"
        or snapshot.next_plan is not None
        or (snapshot.state == "on_hold" and snapshot.on_hold_timeout is not None)
        or not re.fullmatch(r"[A-Za-z0-9_.@-]{1,32}", snapshot.username)
    ):
        raise ImportRefused("unsupported_service")
    return _Found(
        connection.id,
        connection.endpoint,
        snapshot.group_ids[0],
        snapshot.username,
        created_marker(snapshot.created_at),
        account_reading(snapshot),
    )


def _connections(session: Session) -> list[ProviderConnection]:
    rows = session.scalars(
        select(ProviderConnection)
        .options(undefer(ProviderConnection.subscription_bases))
        .where(ProviderConnection.enabled.is_(True), ProviderConnection.archived_at.is_(None))
        .order_by(ProviderConnection.created_at, ProviderConnection.id)
    )
    return list(rows)


async def _find(
    user_id: UUID, value: str, connections: list[ProviderConnection], factory: AdapterFactory
) -> _Found:
    if value[:5].lower() == "ss://":
        config = parse_ss(value)
        panels = [c for c in connections if c.provider_type == "xui"]
        if len(panels) != 1:
            raise ImportRefused("unknown_address" if not panels else "ambiguous")
        connection, path, token = panels[0], "", ""
    elif value[:7].lower() == "http://" or value[:8].lower() == "https://":
        config = None
        connection, path, token = match_link(value, connections)
        pattern = _XUI_TOKEN if connection.provider_type == "xui" else _PG_TOKEN
        if not pattern.fullmatch(token):
            raise ImportRefused("not_found")
    else:
        raise ImportRefused("invalid_input")
    _throttle(user_id)
    try:
        async with _lock(connection.id):
            if connection.provider_type == "xui":
                return await _xui(connection, sub_id=token or None, config=config)
            return await _pasarguard(connection, path, token, factory)
    except ProviderError as error:
        raise _refused(error) from None


# ---------------------------------------------------------------------------- the record


@dataclass(frozen=True)
class _Entitlement:
    state: str
    expiry_at: datetime | None
    waiting_seconds: int | None
    limit_bytes: int


def _entitlement(reading: AccountReading) -> _Entitlement:
    """The service's real state in FlexVPN's model, or `unsupported_service`: a disabled
    account (an admin's decision), an unlimited quota or validity and inconsistent counters are
    never shown with invented numbers."""
    limit = reading.limit_bytes
    if (
        reading.state == "disabled"
        or limit is None
        or not 0 < limit <= 2**63 - 1
        or reading.used_bytes < 0
        or reading.state not in ("active", "limited", "on_hold", "expired")
    ):
        raise ImportRefused("unsupported_service")
    if reading.state == "on_hold":
        waiting = reading.on_hold_duration_seconds
        if (
            waiting is None
            or not 0 < waiting <= 2**31 - 1
            or reading.expires_at is not None
            or reading.used_bytes != 0
        ):
            raise ImportRefused("unsupported_service")
        return _Entitlement("on_hold", None, waiting, limit)
    if reading.expires_at is None:
        raise ImportRefused("unsupported_service")
    ended = reading.expires_at <= reading.observed_at
    if reading.state == "expired" and not ended:
        raise ImportRefused("unsupported_service")
    return _Entitlement("expired" if ended else "active", reading.expires_at, None, limit)


def _visible(session: Session, sub: Subscription) -> bool:
    """Still one of the customer's services (not deleted, refunded or removed)."""
    restriction = session.get(SubscriptionRestriction, sub.id)
    if restriction is not None and restriction.reason not in ("ROLLBACK", "REFUND_PENDING"):
        return False
    return session.get(ServiceRevocation, sub.id) is None


def _existing(session: Session, user_id: UUID, found: _Found) -> UUID | None:
    """The customer's own service for this account, or `taken` when it belongs to another
    customer (never named) or to an earlier, removed service."""
    sub = session.scalar(
        select(Subscription).where(
            Subscription.provider_connection_id == found.connection_id,
            Subscription.provider_account_id == found.reading.external_id,
        )
    )
    binding = session.scalar(
        select(ProviderBinding).where(
            ProviderBinding.provider_connection_id == found.connection_id,
            ProviderBinding.username == found.username,
        )
    )
    if sub is None and binding is None:
        return None
    if (
        sub is not None
        and sub.user_id == user_id
        and (binding is None or binding.subscription_id == sub.id)
        and _visible(session, sub)
    ):
        return sub.id
    raise ImportRefused("taken")


def _record(engine: Engine, actor: VerifiedCustomerPrincipal, found: _Found) -> Added:
    """One transaction: subscription in its real state, its observed `imported` term, binding,
    observation, usage, history and poll. Never an order, payment, ledger, wallet, inventory,
    commission, refund or provider operation."""
    from flexvpn import provisioning, subscriptions

    reading = found.reading
    rights = _entitlement(reading)
    with Session(engine) as session, session.begin():
        user_id = require_customer(session, actor)
        # One addition per connection at a time (FOR NO KEY UPDATE: never blocks other writers
        # that only reference the connection).
        connection = session.get(
            ProviderConnection, found.connection_id, with_for_update={"key_share": True}
        )
        if (
            connection is None
            or not connection.enabled
            or connection.archived_at is not None
            or connection.endpoint != found.endpoint
        ):
            raise ImportRefused("panel_unavailable")
        existing = _existing(session, user_id, found)
        if existing is not None:
            return Added(existing, True)
        group = session.scalar(
            select(ProviderGroup)
            .options(undefer(ProviderGroup.removed_at))
            .where(
                ProviderGroup.provider_connection_id == found.connection_id,
                ProviderGroup.external_id == found.group_external_id,
            )
        )
        if group is None or group.removed_at is not None:
            raise ImportRefused("unsupported_service")  # destination not synchronized
        at = datetime.now(UTC)
        session.execute(text("SET CONSTRAINTS fk_subscription_confirmed_term DEFERRED"))
        sub_id, term_id = uuid4(), uuid4()
        sub = Subscription(
            id=sub_id,
            user_id=user_id,
            kind="paid",
            state=rights.state,
            provider_connection_id=found.connection_id,
            provider_group_id=group.id,
            provider_account_id=reading.external_id,
            confirmed_term_id=term_id,
            activation_at=None,
            expiry_at=rights.expiry_at,
            sync_status="fresh",
            last_synced_at=reading.observed_at,
            imported_at=at,
        )
        session.add(sub)
        session.flush()
        session.add(
            SubscriptionTerm(
                id=term_id,
                subscription_id=sub_id,
                grant_kind="imported",
                source_ref=sub_id,
                traffic_bytes=rights.limit_bytes,
                duration_seconds=rights.waiting_seconds,
                validity_start="first_connection",
                carried_bytes=0,
                resulting_bytes=rights.limit_bytes,
                effective_at=reading.observed_at,
            )
        )
        session.flush()
        binding = ProviderBinding(
            subscription_id=sub_id,
            operation_id=None,
            provider_connection_id=found.connection_id,
            endpoint=found.endpoint,
            group_external_id=found.group_external_id,
            username=found.username,
            ownership_marker=found.marker,
        )
        session.add(binding)
        session.flush()
        observation = provisioning._observation(session, sub, reading)
        if reading.remaining_bytes is not None:
            subscriptions.append_verified_usage(
                session,
                VerifiedUsageObservation(
                    sub_id,
                    found.connection_id,
                    reading.external_id,
                    reading.remaining_bytes,
                    reading.observed_at,
                    reading.observed_at + timedelta(seconds=120),
                    str(observation.id),
                    reading.used_bytes,
                ),
            )
        session.add(
            SubscriptionEvent(
                subscription_id=sub_id,
                state=rights.state,
                effective_at=at,
                evidence_ref=f"import:{observation.id}",
            )
        )
        session.refresh(binding)
        session.add(
            ProviderPoll(
                subscription_id=sub_id,
                next_poll_at=at
                + provisioning.poll_interval(rights.state, sub_id, binding.created_at, at),
                last_observed_at=reading.observed_at,
            )
        )
        session.flush()
        return Added(sub_id, False)


async def add_service(
    engine: Engine,
    actor: VerifiedCustomerPrincipal,
    value: str,
    factory: AdapterFactory | None = None,
) -> Added:
    """Find the account the customer's link or config belongs to and register it for them."""
    from flexvpn.provisioning import runtime_adapter

    value = (value or "").strip()
    if not value or len(value) > MAX_INPUT:
        raise ImportRefused("invalid_input")

    def load() -> tuple[UUID, list[ProviderConnection]]:
        with Session(engine, expire_on_commit=False) as session:
            user_id = require_customer(session, actor)
            return user_id, _connections(session)

    user_id, connections = await asyncio.to_thread(load)
    found = await _find(user_id, value, connections, factory or runtime_adapter)
    try:
        return await asyncio.to_thread(_record, engine, actor, found)
    except IntegrityError:
        # A concurrent addition of the same account committed first: answer from it.
        def again() -> Added:
            with Session(engine) as session:
                existing = _existing(session, user_id, found)
            if existing is None:
                raise ImportRefused("busy")
            return Added(existing, True)

        return await asyncio.to_thread(again)
