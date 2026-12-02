"""3x-ui panel adapter, Shadowsocks only (Issue #101 stage A). Contract: docs/XUI_CONTRACT.md.

Target: official tag v2.8.11 (commit 52fdf5d4296b4534e25d6221d82ec7d819a9b952). Every request is
the one the panel's own web UI sends (form posts with `X-Requested-With`, session cookie from
`POST {base}/login`). Never the panel database, never panel settings, never traffic resets,
never whole-inbound edits, never an Xray restart.

- Session: one cookie per (event loop, panel, account, secret), kept only in this process's
  memory and sent only to the configured panel origin and base path; reused until the panel
  rejects it (404 on `/panel/api/*`, 401 on `/panel/setting/*`), then one controlled re-login.
  A rejected password blocks further logins of that credential for LOGIN_BLOCK seconds, because
  v2.8.11 writes the submitted password of a failed login into its own log.
- Writes: only an adapter built with `writer=True` writes (stage B builds it only inside the ops
  executor, the one process holding the executor advisory lock), serialized per panel by one
  asyncio lock. Every write re-checks the destination (id + fingerprint, still sellable) and the
  client's ownership marker; renewal never changes `enable`. v2.8.11 rewrites the inbound's
  whole client JSON on every client write and reads it outside its transaction, so concurrent
  writers lose updates.
  A write whose outcome is unknown (timeout, connection loss, 5xx, `success=false`, non-JSON)
  is never resent blindly: it raises UNCERTAIN_MUTATION and the caller reconciles by reading.
  The only resend is after the panel's auth middleware rejected the session (HTTP 404 with an
  empty body, before any handler ran).
- Identity: the client email (8 random characters from `provisioning.new_username`) is the
  panel-wide unique client id for Shadowsocks; the comment carries the ownership marker; an
  inbound is identified by id plus a fingerprint of its tag, method and server key, so a deleted
  and recreated inbound with the same id is not taken for the old one.
"""

import asyncio
import base64
import binascii
import contextlib
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import socket
import time
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import unquote, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from flexvpn.providers.base import ProviderError
from flexvpn.providers.base import ProviderErrorCode as Code
from flexvpn.providers.pasarguard import _verified_tls, backoff_seconds

SOURCE_TAG = "v2.8.11"
SOURCE_COMMIT = "52fdf5d4296b4534e25d6221d82ec7d819a9b952"

COOKIE = "3x-ui"
LOGIN_BLOCK = 300.0  # seconds a rejected credential is not tried again
SETTINGS_TTL = 300.0  # seconds the public subscription settings are reused
SESSION_MARGIN = 60.0  # re-login this long before the cookie's own Max-Age ends
READ_TIMEOUT = httpx.Timeout(10, connect=3, read=10, write=3, pool=3)
WRITE_TIMEOUT = httpx.Timeout(15, connect=3)
MAX_INBOUND_BYTES = 16 * 1_048_576  # one inbound holds every client's JSON
MAX_BYTES = 1_048_576
MAX_SUBSCRIPTION_BYTES = 65_536
# The panel decodes client JSON into float64 maps and re-encodes it on every write, so byte
# quotas and millisecond times must stay exactly representable (2**53).
MAX_LIMIT = 2**53
MAX_DURATION = 100 * 365 * 86400

# Xray multi-user Shadowsocks methods the official UI offers; 2022-blake3-chacha20-poly1305 is
# single-user in Xray (`isSSMultiUser` in web/assets/js/model/inbound.js) and cannot hold
# independent clients.
_KEY_BYTES = {
    "2022-blake3-aes-128-gcm": 16,
    "2022-blake3-aes-256-gcm": 32,
    "aes-256-gcm": 32,
    "chacha20-poly1305": 32,
    "chacha20-ietf-poly1305": 32,
    "xchacha20-ietf-poly1305": 32,
}
_EMAIL = re.compile(r"[a-z0-9]{8}")
_SUB_ID = re.compile(r"[a-z0-9]{16}")
_MARKER = re.compile(r"flexvpn:[0-9a-f-]{36}")
# Issue #110: a client a customer added from the panel keeps its own email and subscription id;
# only path-safe values are read or managed (never a new client with them). Its identity is the
# panel's own `created_at` (ms), kept in the binding as `imported:<ms>`; no comment is written.
ANY_EMAIL = re.compile(r"[A-Za-z0-9_@-][A-Za-z0-9._@-]{0,31}")
ANY_SUB_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_IMPORTED = re.compile(r"imported:([1-9][0-9]{0,15})")
_FINGERPRINT = re.compile(r"[0-9a-f]{24}")
_URL_PATH = re.compile(r"(/[A-Za-z0-9._~-]+)*/?")
CLOCK_SKEW_MS = 1000
_SUB_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
Count = int


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")


class _Envelope(_Model):
    success: bool
    obj: Any = None


class _Traffic(_Model):
    inboundId: int = Field(gt=0)  # noqa: N815 - panel field name
    email: str
    subId: str  # noqa: N815
    enable: bool
    up: int = Field(ge=0)
    down: int = Field(ge=0)
    allTime: int = Field(ge=0)  # noqa: N815
    expiryTime: int  # noqa: N815
    total: int = Field(ge=0)
    reset: int = Field(ge=0)
    lastOnline: int = Field(ge=0)  # noqa: N815


class _Inbound(_Model):
    id: int = Field(gt=0)
    remark: str
    enable: bool
    port: int = Field(gt=0, le=65535)
    protocol: str
    settings: str
    streamSettings: str  # noqa: N815
    tag: str
    total: int = Field(ge=0)
    expiryTime: int  # noqa: N815
    trafficReset: str  # noqa: N815


class _Defaults(_Model):
    subEnable: bool  # noqa: N815
    subURI: str  # noqa: N815


@dataclass(frozen=True)
class XuiInbound:
    inbound_id: int
    tag: str
    remark: str
    protocol: str
    port: int
    enabled: bool
    method: str | None
    client_count: int
    fingerprint: str | None
    # None when a new independent Shadowsocks client may be sold here; otherwise a stable code.
    ineligible: str | None


@dataclass(frozen=True)
class XuiInboundPage:
    inbounds: tuple[XuiInbound, ...]
    total: int
    offset: int


@dataclass(frozen=True)
class XuiClientIdentity:
    """Persist all three BEFORE the first create request; a retry reuses them unchanged."""

    email: str
    password: SecretStr = field(repr=False)
    sub_id: str = field(repr=False)


@dataclass(frozen=True)
class XuiClientState:
    """One client as the panel enforces it (client_traffics row plus the client's JSON flag).

    `state`: active, on_hold (negative expiry: validity starts at the first recorded traffic),
    limited, expired or disabled. In v2.8.11 `getClientTraffics` replaces the row's enable flag
    with the JSON flag, so limited/expired are derived from counters and times, not that flag.
    """

    inbound_id: int
    email: str
    state: Literal["active", "on_hold", "limited", "expired", "disabled"]
    enabled: bool
    limit_bytes: int | None
    used_bytes: int
    lifetime_used_bytes: int
    remaining_bytes: int | None
    expires_at: datetime | None
    on_hold_duration_seconds: int | None
    last_traffic_at: datetime | None
    observed_at: datetime
    expiry_ms: int  # the panel's raw value: >0 absolute, <0 waiting duration, 0 unlimited


@dataclass(frozen=True)
class XuiMatch:
    """The single client an import lookup found (Issue #110): its inbound as described for
    destinations, its email and the panel's own creation time of the client (ms)."""

    inbound: XuiInbound
    email: str
    created_at_ms: int


@dataclass(frozen=True)
class XuiLinks:
    """Each link independently; an error code instead of a link that could not be proven."""

    subscription: SecretStr | None = field(repr=False)
    config: SecretStr | None = field(repr=False)
    subscription_error: str | None = None
    config_error: str | None = None


def new_client_identity(email: str, method: str) -> XuiClientIdentity:
    """Random client key in the inbound method's format (as the official UI generates it) and a
    16-character subscription id. `email` comes from `provisioning.new_username` (or is the
    existing client's own email for a link change)."""
    if not ANY_EMAIL.fullmatch(email) or method not in _KEY_BYTES:
        raise ProviderError(Code.INVALID_REQUEST)
    key = base64.b64encode(secrets.token_bytes(_KEY_BYTES[method])).decode()
    sub_id = "".join(secrets.choice(_SUB_ALPHABET) for _ in range(16))
    return XuiClientIdentity(email, SecretStr(key), sub_id)


def _base(value: str) -> str:
    """Absolute HTTPS panel URL with an optional base path (`webBasePath`)."""
    parsed = urlsplit(value)
    path = parsed.path.rstrip("/")
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not re.fullmatch(r"(/[A-Za-z0-9._~-]+)*", path)
        or any(c.isspace() or ord(c) < 32 for c in value)
        or "\\" in value
        or "%" in value
        or not 0 < (parsed.port or 443) <= 65535
    ):
        raise ValueError("HTTPS panel URL required")
    _public_host(parsed.hostname)
    return f"https://{parsed.netloc}{path}"


def _public_host(hostname: str) -> None:
    host = hostname.lower()
    if host == "localhost" or host.endswith(".localhost"):
        raise ValueError("Invalid host")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host):
            raise ValueError("Invalid host") from None
    else:
        if (
            address.is_loopback
            or address.is_link_local
            or address.is_unspecified
            or address.is_multicast
        ):
            raise ValueError("Invalid host")


def _subscription_url(sub_uri: str, sub_id: str) -> str:
    """`subURI + subId` (as inbound_info_modal.html builds it) when the address the panel
    announces is a safe destination: HTTPS, a public host name or public IP, no credentials,
    query, fragment, encoded or unusual path characters. ValueError otherwise."""
    parsed = urlsplit(sub_uri)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not _URL_PATH.fullmatch(parsed.path)
        or ".." in parsed.path
        or any(c.isspace() or ord(c) < 32 or c in "\\%@" for c in sub_uri)
        or not 0 < (parsed.port or 443) <= 65535
    ):
        raise ValueError("Invalid subscription address")
    _public_host(parsed.hostname)
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        address = None  # a host name
    if address is not None and not address.is_global:
        raise ValueError("Private subscription address")
    return sub_uri + sub_id


def _allowed_address(value: str) -> bool:
    """A public unicast address (no private, loopback, link-local, shared, reserved, multicast or
    IPv4-mapped/6to4 private target)."""
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address):
        mapped = address.ipv4_mapped or address.sixtofour
        if mapped is not None and not mapped.is_global:
            return False
    return bool(address.is_global and not address.is_multicast)


Resolver = Callable[[str, int], Awaitable[list[str]]]


async def _system_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _applied_expiry(actual: object, expected: int, started_ms: int, now_ms: int) -> bool:
    """The client holds the wanted expiry, or a waiting (negative) one the panel's traffic job
    turned into `first traffic + duration` after the operation started."""
    if actual == expected:
        return True
    return (
        expected < 0
        and type(actual) is int
        and actual > 0
        and started_ms - CLOCK_SKEW_MS <= actual + expected <= now_ms + CLOCK_SKEW_MS
    )


def inbound_fingerprint(tag: str, method: str, server_key: str) -> str:
    """Stable identity of one inbound: HMAC keyed by its random server key, so the key itself
    never leaves the adapter and a recreated inbound (new key) never matches."""
    message = f"xui-inbound:{tag}:{method}".encode()
    return hmac.new(server_key.encode(), message, hashlib.sha256).hexdigest()[:24]


def _settings(inbound: _Inbound) -> dict[str, Any]:
    try:
        data = json.loads(inbound.settings)
    except ValueError:
        raise ProviderError(Code.MALFORMED_RESPONSE) from None
    if not isinstance(data, dict) or not isinstance(data.get("clients", []), list):
        raise ProviderError(Code.MALFORMED_RESPONSE)
    return data


def _eligibility(inbound: _Inbound, settings: dict[str, Any]) -> str | None:
    """Why no new independent client may be sold on this inbound (None: allowed)."""
    if inbound.protocol != "shadowsocks":
        return "protocol_not_supported"
    if not inbound.enable:
        return "inbound_disabled"
    method = settings.get("method")
    if method not in _KEY_BYTES:
        return "shared_key_or_unsupported_method"
    if method.startswith("2022"):
        # v2.8.11 (and v2.9.4) with their bundled Xray cannot add a 2022 user live ("Unknown
        # account type: xray.proxy.shadowsocks_2022.ServerConfig"), so every client write
        # restarts the whole Xray and drops every connection on the panel (lab evidence).
        return "ss2022_restarts_xray"
    if method != "aes-256-gcm":
        return "method_not_approved"  # owner decision 2026-12-01: aes-256-gcm only (lab-tested)
    if not isinstance(settings.get("password"), str) or not settings["password"]:
        return "inbound_key_missing"
    try:
        stream = json.loads(inbound.streamSettings)
    except ValueError:
        return "stream_unreadable"
    if not isinstance(stream, dict) or stream.get("network") != "tcp":
        return "transport_not_supported"
    if stream.get("security", "none") != "none":
        # External Proxy is allowed: v2.8.11 removes it before writing the Xray config
        # (`xray.go`) and uses it only for the address and port in generated links.
        return "transport_not_supported"
    if inbound.total or inbound.expiryTime or inbound.trafficReset != "never":
        # Inbound-wide quota, expiry or periodic reset would cut or refill every client
        # outside FlexVPN's paid renewals.
        return "inbound_limit_or_reset"
    return None


def _link_ports(inbound: _Inbound) -> frozenset[int]:
    """Ports the panel writes into this inbound's ss:// links (`genShadowsocksLink`): each
    External Proxy entry's port when the inbound has entries, otherwise the inbound's own."""
    try:
        proxies = json.loads(inbound.streamSettings).get("externalProxy")
    except (ValueError, AttributeError):
        proxies = None
    if not isinstance(proxies, list) or not proxies:
        return frozenset({inbound.port})
    return frozenset(
        p["port"]
        for p in proxies
        if isinstance(p, dict) and type(p.get("port")) is int and 0 < p["port"] <= 65535
    )


def _clients(settings: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in settings["clients"] if isinstance(c, dict)]


def _find(settings: dict[str, Any], email: str) -> dict[str, Any] | None:
    found = [c for c in _clients(settings) if c.get("email") == email]
    if len(found) > 1:
        raise ProviderError(Code.CONFLICT)
    return found[0] if found else None


def _owned(settings: dict[str, Any], email: str, marker: str) -> dict[str, Any]:
    """The client with this email, carrying this ownership marker, and the only client that
    carries it: an admin-edited, copied or foreign client is never written for a customer.
    An added client (`imported:<ms>`) must still be the one created at that exact time, so a
    deleted and recreated client with the same email is never taken for it."""
    client = _find(settings, email)
    if client is None:
        raise ProviderError(Code.NOT_FOUND)
    imported = _IMPORTED.fullmatch(marker)
    if imported is not None:
        created = client.get("created_at")
        if type(created) is not int or created != int(imported.group(1)):
            raise ProviderError(Code.CONFLICT)
        return client
    if (
        client.get("comment") != marker
        or sum(c.get("comment") == marker for c in _clients(settings)) != 1
    ):
        raise ProviderError(Code.CONFLICT)
    return client


def _binding(fingerprint: str, email: str, marker: str) -> None:
    """Every operation on a sold or added service names its whole recorded binding."""
    imported = isinstance(marker, str) and _IMPORTED.fullmatch(marker) is not None
    if not (
        isinstance(fingerprint, str)
        and _FINGERPRINT.fullmatch(fingerprint)
        and isinstance(email, str)
        and (ANY_EMAIL if imported else _EMAIL).fullmatch(email)
        and isinstance(marker, str)
        and (imported or _MARKER.fullmatch(marker))
    ):
        raise ProviderError(Code.INVALID_REQUEST)


def _started(value: datetime) -> int:
    """The persisted start of an operation (ms); not naive, not in the future."""
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ProviderError(Code.INVALID_REQUEST)
    started = int(value.timestamp() * 1000)
    if started > int(time.time() * 1000) + CLOCK_SKEW_MS:
        raise ProviderError(Code.INVALID_REQUEST)
    return started


def _ms(value: int) -> datetime | None:
    if value <= 0:
        return None
    return datetime.fromtimestamp(value / 1000, UTC)


def _state(traffic: _Traffic, observed: datetime) -> XuiClientState:
    used = traffic.up + traffic.down
    limit = traffic.total or None
    now_ms = int(observed.timestamp() * 1000)
    state: Literal["active", "on_hold", "limited", "expired", "disabled"]
    if not traffic.enable:
        state = "disabled"
    elif limit is not None and used >= limit:
        state = "limited"
    elif traffic.expiryTime < 0:
        state = "on_hold"
    elif 0 < traffic.expiryTime <= now_ms:
        state = "expired"
    else:
        state = "active"
    on_hold = -traffic.expiryTime // 1000 if traffic.expiryTime < 0 else None
    return XuiClientState(
        traffic.inboundId,
        traffic.email,
        state,
        traffic.enable,
        limit,
        used,
        max(traffic.allTime, used),
        max(limit - used, 0) if limit is not None else None,
        _ms(traffic.expiryTime),
        on_hold,
        _ms(traffic.lastOnline),
        observed,
        traffic.expiryTime,
    )


@dataclass
class _Session:
    # The credential this session was opened with (process memory only, like the environment
    # it comes from); a different one discards the cookie and any login block.
    credential: str = field(default="", repr=False)
    cookie: str | None = None
    valid_until: float = 0.0
    blocked_until: float = 0.0
    login_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    write_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    defaults: tuple[_Defaults, float] | None = None


# Per event loop (asyncio locks are loop-bound), per panel URL, account and secret slot.
_SESSIONS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[tuple[str, ...], _Session]]"
_SESSIONS = weakref.WeakKeyDictionary()


def _max_age(set_cookie: str) -> float | None:
    match = re.search(r"(?i);\s*max-age=([0-9]{1,9})", set_cookie)
    return float(match.group(1)) if match else None


class XuiAdapter:
    """Admin-configured panel URL; the password is resolved only at the login request.

    No caller-controlled URLs, redirects or raw JSON. An optional transport supports
    deterministic tests; an optional shared client (`pasarguard.pooled_client`, cookies off)
    reuses connections.
    """

    def __init__(
        self,
        endpoint: str,
        username: str,
        secret_ref: str,
        resolve_secret: Callable[[str], SecretStr],
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
        attempts: int = 3,
        writer: bool = False,
        resolver: Resolver | None = None,
    ) -> None:
        try:
            self._base = _base(endpoint)
            if not re.fullmatch(r"[\x21-\x7e]{1,64}", username):
                raise ValueError
            if not re.fullmatch(r"secret://[A-Za-z0-9_/-]+", secret_ref):
                raise ValueError
            if type(attempts) is not int or not 1 <= attempts <= 3:
                raise ValueError
        except ValueError:
            raise ProviderError(Code.AUTH_CONFIGURATION) from None
        self._username, self._secret_ref, self._resolve = username, secret_ref, resolve_secret
        self._transport, self._shared, self._attempts = transport, client, attempts
        # Only the ops executor (the one process holding the executor advisory lock) may
        # construct a writer; every other adapter is read-only (stage B wiring).
        self._writer = writer is True
        # The subscription host is resolved here and connected to by that checked address only
        # (a later DNS answer cannot redirect the request to a private target).
        self._resolver = resolver or _system_resolver
        # Requests sent to the panel origin in this adapter's lifetime, for diagnostics.
        self.requests = 0
        self.logins = 0

    # -- session -----------------------------------------------------------------------------

    def _password(self) -> str:
        try:
            raw = self._resolve(self._secret_ref).get_secret_value()
            if not raw or len(raw) > 256 or any(ord(c) < 32 for c in raw):
                raise ValueError
            return raw
        except Exception:
            raise ProviderError(Code.AUTH_CONFIGURATION) from None

    def _session(self, password: str) -> _Session:
        loop = asyncio.get_running_loop()
        sessions = _SESSIONS.setdefault(loop, {})
        session = sessions.setdefault((self._base, self._username, self._secret_ref), _Session())
        if not hmac.compare_digest(session.credential, password):
            session.credential, session.cookie, session.defaults = password, None, None
            session.valid_until = session.blocked_until = 0.0
        return session

    @contextlib.asynccontextmanager
    async def _client(
        self, timeout: httpx.Timeout, isolated: bool = False
    ) -> AsyncIterator[httpx.AsyncClient]:
        if self._shared is not None and not isolated:
            yield self._shared
            return
        async with httpx.AsyncClient(
            transport=self._transport,
            verify=_verified_tls(),
            timeout=timeout,
            follow_redirects=False,
            trust_env=not isolated,
        ) as client:
            yield client

    async def _send(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        data: dict[str, str] | None = None,
        timeout: httpx.Timeout = READ_TIMEOUT,
        limit: int = MAX_BYTES,
        isolated: bool = False,
        sni: str | None = None,
    ) -> tuple[int, list[str], bytes | None]:
        """(status, Set-Cookie headers, body or None when larger than `limit` or encoded).
        `isolated`: a new client with an empty cookie jar, never the shared panel client.
        `sni`: the certificate host name when `url` names an already checked address."""
        extensions = {"sni_hostname": sni} if sni else None
        async with asyncio.timeout(30), self._client(timeout, isolated) as client:
            async with client.stream(
                method, url, data=data, headers=headers, timeout=timeout, extensions=extensions
            ) as response:
                cookies = response.headers.get_list("set-cookie")
                if response.headers.get("content-encoding", "identity") != "identity":
                    return response.status_code, cookies, None
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    body.extend(chunk)
                    if len(body) > limit:
                        return response.status_code, cookies, None
                return response.status_code, cookies, bytes(body)

    async def _login(self, session: _Session, password: str, stale: str | None) -> str:
        async with session.login_lock:
            now = time.monotonic()
            if session.cookie is not None and session.cookie != stale and now < session.valid_until:
                return session.cookie  # another task already logged in
            if now < session.blocked_until:
                raise ProviderError(Code.AUTH_CONFIGURATION)
            session.cookie, session.defaults = None, None
            self.logins += 1
            try:
                self.requests += 1
                status, cookies, body = await self._send(
                    "POST",
                    self._base + "/login",
                    data={"username": self._username, "password": password},
                    headers=self._headers(None),
                )
            except (TimeoutError, httpx.TimeoutException):
                raise ProviderError(Code.TIMEOUT) from None
            except httpx.RequestError:
                raise ProviderError(Code.NETWORK) from None
            if status == 404:
                raise ProviderError(Code.NOT_FOUND)  # wrong base path
            if status != 200:
                raise ProviderError(Code.PROVIDER_UNAVAILABLE)
            envelope = self._envelope(body)
            if not envelope.success:
                session.blocked_until = time.monotonic() + LOGIN_BLOCK
                raise ProviderError(Code.AUTH_CONFIGURATION)
            for header in cookies:
                name, _, rest = header.partition("=")
                if name.strip() == COOKIE:
                    value = rest.split(";", 1)[0].strip()
                    if not re.fullmatch(r"[A-Za-z0-9_=-]{16,4096}", value):
                        break
                    age = _max_age(header)
                    lifetime = max((age or 0) - SESSION_MARGIN, 0) if age else 3600.0
                    session.cookie = value
                    session.valid_until = time.monotonic() + lifetime
                    return value
            raise ProviderError(Code.MALFORMED_RESPONSE)

    @staticmethod
    def _headers(cookie: str | None) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "X-Requested-With": "XMLHttpRequest",
        }
        if cookie is not None:
            headers["Cookie"] = f"{COOKIE}={cookie}"
        return headers

    @staticmethod
    def _envelope(body: bytes | None) -> _Envelope:
        if body is None:
            raise ProviderError(Code.MALFORMED_RESPONSE)
        try:
            return _Envelope.model_validate_json(body)
        except (ValueError, ValidationError):
            raise ProviderError(Code.MALFORMED_RESPONSE) from None

    async def _call(
        self,
        method: Literal["GET", "POST"],
        path: str,
        *,
        data: dict[str, str] | None = None,
        write: bool = False,
        limit: int = MAX_BYTES,
    ) -> Any:
        """One panel request with the shared session. Returns the envelope's `obj`.

        Reads: bounded retries on transient failures; `success=false` is NOT_FOUND (the
        panel's answer for a missing inbound or client). Writes: never retried after anything
        but a definite session rejection; every unknown outcome is UNCERTAIN_MUTATION.
        """
        password = self._password()
        session = self._session(password)
        cookie = session.cookie
        if cookie is None or time.monotonic() >= session.valid_until:
            cookie = await self._login(session, password, cookie)
        relogged = False
        failure = Code.NETWORK
        attempt = 0
        while True:
            timeout = WRITE_TIMEOUT if write else READ_TIMEOUT
            try:
                self.requests += 1
                status, _, body = await self._send(
                    method,
                    self._base + path,
                    data=data,
                    headers=self._headers(cookie),
                    timeout=timeout,
                    limit=limit,
                )
            except (TimeoutError, httpx.TimeoutException):
                if write:
                    raise ProviderError(Code.UNCERTAIN_MUTATION) from None
                failure = Code.TIMEOUT
            except httpx.RequestError:
                if write:
                    raise ProviderError(Code.UNCERTAIN_MUTATION) from None
                failure = Code.NETWORK
            else:
                # The auth middleware answers before any handler: nothing was applied.
                rejected = status == 401 or (
                    status == 404
                    and path.startswith("/panel/api/")
                    and body is not None
                    and not body.strip()
                )
                if rejected:
                    if relogged:
                        raise ProviderError(
                            Code.NOT_FOUND if status == 404 else Code.AUTH_CONFIGURATION
                        )
                    relogged = True
                    session.cookie = None
                    cookie = await self._login(session, password, cookie)
                    continue
                if status == 200:
                    try:
                        envelope = self._envelope(body)
                    except ProviderError:
                        if write:
                            raise ProviderError(
                                Code.UNCERTAIN_MUTATION, reason="response_schema"
                            ) from None
                        raise
                    if not envelope.success:
                        # v2.8.11 can commit part of a failed client write (client_traffics row
                        # created, inbound JSON not saved): reconcile, never assume nothing ran.
                        raise ProviderError(
                            Code.UNCERTAIN_MUTATION if write else Code.NOT_FOUND, reason="panel"
                        )
                    return envelope.obj
                if write:
                    raise ProviderError(Code.UNCERTAIN_MUTATION)
                if 500 <= status < 600:
                    failure = Code.PROVIDER_UNAVAILABLE
                else:
                    raise ProviderError(Code.INVALID_REQUEST)
            attempt += 1
            if attempt >= self._attempts:
                raise ProviderError(failure)
            await asyncio.sleep(backoff_seconds(attempt - 1))

    # -- reads -------------------------------------------------------------------------------

    @staticmethod
    def _describe(inbound: _Inbound) -> XuiInbound:
        try:
            settings = _settings(inbound)
        except ProviderError:
            settings = {"clients": []}
            reason: str | None = "settings_unreadable"
        else:
            reason = _eligibility(inbound, settings)
        method = settings.get("method") if isinstance(settings.get("method"), str) else None
        key = settings.get("password")
        fingerprint = (
            inbound_fingerprint(inbound.tag, method, key)
            if inbound.protocol == "shadowsocks" and method and isinstance(key, str)
            else None
        )
        return XuiInbound(
            inbound.id,
            inbound.tag,
            inbound.remark,
            inbound.protocol,
            inbound.port,
            inbound.enable,
            method,
            len(settings.get("clients") or []),
            fingerprint,
            reason,
        )

    async def all_inbounds(self) -> tuple[XuiInbound, ...]:
        """Every inbound described (GET /panel/api/inbounds/list, one request): the admin's
        destination choices and their synchronization; never called per customer."""
        raw = await self._call("GET", "/panel/api/inbounds/list", limit=MAX_INBOUND_BYTES)
        try:
            inbounds = [_Inbound.model_validate(item) for item in raw or []]
        except (ValidationError, TypeError):
            raise ProviderError(Code.MALFORMED_RESPONSE) from None
        if len({i.id for i in inbounds}) != len(inbounds):
            raise ProviderError(Code.MALFORMED_RESPONSE)
        inbounds.sort(key=lambda i: i.id)
        return tuple(self._describe(i) for i in inbounds)

    async def find_client(
        self,
        *,
        sub_id: str | None = None,
        method: str | None = None,
        key: str | None = None,
        port: int | None = None,
    ) -> XuiMatch:
        """Issue #110, only when a customer adds a service: the ONE Shadowsocks client whose
        subscription id (`sub_id`) or method and key (`method`, `key`; `port` only narrows
        several equal keys) matches, from one inbound-list request. NOT_FOUND when none,
        CONFLICT `ambiguous` when several (also a subscription id shared by clients of any other
        inbound, whose link would hold several configs), CONFLICT `unsupported` for a client
        without a path-safe email or the panel's creation time. Read-only."""
        if (sub_id is None) == (key is None) or (
            sub_id is not None and not ANY_SUB_ID.fullmatch(sub_id)
        ):
            raise ProviderError(Code.INVALID_REQUEST)
        raw = await self._call("GET", "/panel/api/inbounds/list", limit=MAX_INBOUND_BYTES)
        try:
            inbounds = [_Inbound.model_validate(item) for item in raw or []]
        except (ValidationError, TypeError):
            raise ProviderError(Code.MALFORMED_RESPONSE) from None
        found: list[tuple[_Inbound, dict[str, Any]]] = []
        for inbound in inbounds:
            if sub_id is None and inbound.protocol != "shadowsocks":
                continue
            try:
                settings = _settings(inbound)
            except ProviderError:
                if inbound.protocol == "shadowsocks" or sub_id is not None:
                    raise
                continue
            for client in _clients(settings):
                if sub_id is not None:
                    hit = client.get("subId") == sub_id
                else:
                    hit = (
                        inbound.protocol == "shadowsocks"
                        and settings.get("method") == method
                        and isinstance(key, str)
                        and isinstance(client.get("password"), str)
                        and hmac.compare_digest(client["password"].encode(), key.encode())
                    )
                if hit:
                    found.append((inbound, client))
        if len(found) > 1 and port is not None:
            found = [item for item in found if item[0].port == port] or found
        if not found:
            raise ProviderError(Code.NOT_FOUND)
        if len(found) > 1:
            raise ProviderError(Code.CONFLICT, reason="ambiguous")
        inbound, client = found[0]
        email, created = client.get("email"), client.get("created_at")
        if (
            inbound.protocol != "shadowsocks"
            or not isinstance(email, str)
            or not ANY_EMAIL.fullmatch(email)
            or type(created) is not int
            or not 0 < created < 10**16
        ):
            raise ProviderError(Code.CONFLICT, reason="unsupported")
        return XuiMatch(self._describe(inbound), email, created)

    async def list_inbounds(self, *, offset: int = 0, limit: int = 20) -> XuiInboundPage:
        """One page of `all_inbounds` (the panel has no pagination; paged locally)."""
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ProviderError(Code.INVALID_REQUEST)
        inbounds = await self.all_inbounds()
        return XuiInboundPage(inbounds[offset : offset + limit], len(inbounds), offset)

    async def destination(self, inbound_id: int, fingerprint: str) -> XuiInbound:
        """The recorded destination as it is now: same id and fingerprint (CONFLICT otherwise)
        and still sellable (CONFLICT `inbound_not_eligible` otherwise)."""
        if not isinstance(fingerprint, str) or not _FINGERPRINT.fullmatch(fingerprint):
            raise ProviderError(Code.INVALID_REQUEST)
        inbound, _ = await self._checked_inbound(inbound_id, fingerprint, eligible=True)
        return self._describe(inbound)

    async def read_owned(
        self, inbound_id: int, fingerprint: str, email: str, marker: str, *, eligible: bool = False
    ) -> XuiClientState:
        """State of a sold client after proving the destination (id + fingerprint) and that the
        client carries this service's ownership marker and no other client does. Used before
        financial, renewal, refund and service-change decisions; status polls use read_client.
        `eligible`: the inbound must also still sell (CONFLICT `inbound_not_eligible`)."""
        _binding(fingerprint, email, marker)
        _, settings = await self._checked_inbound(inbound_id, fingerprint, eligible=eligible)
        _owned(settings, email, marker)
        return await self.read_client(inbound_id, email)

    async def email_free(self, email: str) -> bool:
        """True when the panel has no usage row for this email (getClientTraffics answers
        success=false); any row, on any inbound, means the name is taken."""
        if not _EMAIL.fullmatch(email):
            raise ProviderError(Code.INVALID_REQUEST)
        try:
            raw = await self._call("GET", f"/panel/api/inbounds/getClientTraffics/{email}")
        except ProviderError as error:
            if error.code == Code.NOT_FOUND:
                return True
            raise
        return raw is None

    async def _inbound(self, inbound_id: int, fingerprint: str) -> tuple[_Inbound, dict[str, Any]]:
        """GET /panel/api/inbounds/get/{id}, checked against the recorded destination."""
        if type(inbound_id) is not int or not 0 < inbound_id <= 2**31 - 1:
            raise ProviderError(Code.INVALID_REQUEST)
        raw = await self._call(
            "GET", f"/panel/api/inbounds/get/{inbound_id}", limit=MAX_INBOUND_BYTES
        )
        try:
            inbound = _Inbound.model_validate(raw)
        except ValidationError:
            raise ProviderError(Code.MALFORMED_RESPONSE) from None
        settings = _settings(inbound)
        if inbound.id != inbound_id or self._describe(inbound).fingerprint != fingerprint:
            raise ProviderError(Code.CONFLICT)  # another inbound now holds this id
        return inbound, settings

    async def read_client(self, inbound_id: int, email: str) -> XuiClientState:
        """Usage, quota, expiry and state of one client (GET getClientTraffics/{email}); never
        the whole inbound. NOT_FOUND when the panel has no such client."""
        if not ANY_EMAIL.fullmatch(email):
            raise ProviderError(Code.INVALID_REQUEST)
        raw = await self._call("GET", f"/panel/api/inbounds/getClientTraffics/{email}")
        if raw is None:
            raise ProviderError(Code.NOT_FOUND)
        try:
            traffic = _Traffic.model_validate(raw)
        except ValidationError:
            raise ProviderError(Code.MALFORMED_RESPONSE) from None
        if traffic.email != email or traffic.inboundId != inbound_id:
            raise ProviderError(Code.CONFLICT)
        return _state(traffic, datetime.now(UTC))

    # -- writes ------------------------------------------------------------------------------

    @contextlib.asynccontextmanager
    async def _serialized(self) -> AsyncIterator[None]:
        if not self._writer:
            raise ProviderError(Code.CAPABILITY_RESTRICTED, reason="not_ops_executor")
        session = self._session(self._password())
        async with session.write_lock:
            yield

    async def _post_client(self, path: str, inbound_id: int, client: dict[str, Any]) -> None:
        await self._call(
            "POST",
            path,
            data={"id": str(inbound_id), "settings": json.dumps({"clients": [client]})},
            write=True,
        )

    async def _checked_inbound(
        self, inbound_id: int, fingerprint: str, *, eligible: bool
    ) -> tuple[_Inbound, dict[str, Any]]:
        """The recorded destination (id + fingerprint) and, for writes that add or keep the
        user in Xray, still sellable (enabled, legacy cipher, no inbound limit or reset)."""
        inbound, settings = await self._inbound(inbound_id, fingerprint)
        if eligible and _eligibility(inbound, settings) is not None:
            raise ProviderError(Code.CONFLICT, reason="inbound_not_eligible")
        return inbound, settings

    async def create_client(
        self,
        inbound_id: int,
        fingerprint: str,
        identity: XuiClientIdentity,
        *,
        limit_bytes: int,
        duration_seconds: int,
        ownership_marker: str,
        operation_started: datetime,
    ) -> XuiClientState:
        """New On Hold client: `totalGB` = limit in BYTES, `expiryTime` = -duration in ms (the
        panel sets the real expiry when it first records traffic). Safe to call again with the
        same identity and `operation_started` (persisted before the first attempt) after any
        failure: the earlier attempt's client is verified, never created twice, and a first use
        since then is accepted instead of being reset."""
        _binding(fingerprint, identity.email, ownership_marker)
        started = _started(operation_started)
        if (
            not _SUB_ID.fullmatch(identity.sub_id)
            or type(limit_bytes) is not int
            or not 0 < limit_bytes <= MAX_LIMIT
            or type(duration_seconds) is not int
            or not 0 < duration_seconds <= MAX_DURATION
        ):
            raise ProviderError(Code.INVALID_REQUEST)
        wanted = {
            "method": "",  # set below from the inbound (official UI rule)
            "password": identity.password.get_secret_value(),
            "email": identity.email,
            "limitIp": 0,
            "totalGB": limit_bytes,
            "expiryTime": -duration_seconds * 1000,
            "enable": True,
            "tgId": 0,
            "subId": identity.sub_id,
            "comment": ownership_marker,
            "reset": 0,
        }
        async with self._serialized():
            inbound, settings = await self._checked_inbound(inbound_id, fingerprint, eligible=True)
            key = identity.password.get_secret_value()
            if len(base64.b64decode(key, validate=True)) != _KEY_BYTES[settings["method"]]:
                raise ProviderError(Code.INVALID_REQUEST)
            # inbound_modal.html: legacy ciphers need the inbound method on every client (an
            # empty one stops Xray from starting: "unsupported cipher method"); 2022 needs "".
            method = settings["method"]
            wanted["method"] = "" if method.startswith("2022") else method
            if _find(settings, identity.email) is None:
                if any(c.get("comment") == ownership_marker for c in _clients(settings)):
                    raise ProviderError(Code.CONFLICT)  # marker already on another client
                await self._post_client("/panel/api/inbounds/addClient", inbound_id, wanted)
                inbound, settings = await self._inbound(inbound_id, fingerprint)
            client = _owned(settings, identity.email, ownership_marker)
            return await self._verify(inbound_id, client, wanted, ("on_hold",), started)

    async def _verify(
        self,
        inbound_id: int,
        client: dict[str, Any],
        wanted: dict[str, Any],
        states: tuple[str, ...],
        started_ms: int,
    ) -> XuiClientState:
        """Read-back: the client JSON holds exactly the wanted values (a waiting expiry may have
        been activated by first traffic since `started_ms`) and its usage row agrees."""
        now_ms = int(time.time() * 1000)
        actual = client.get("expiryTime")
        if any(client.get(k) != v for k, v in wanted.items() if k != "expiryTime") or not (
            _applied_expiry(actual, wanted["expiryTime"], started_ms, now_ms)
        ):
            raise ProviderError(Code.UNCERTAIN_MUTATION)
        try:
            state = await self.read_client(inbound_id, wanted["email"])
        except ProviderError as error:
            if error.code in (Code.NOT_FOUND, Code.CONFLICT):
                raise ProviderError(Code.UNCERTAIN_MUTATION) from None
            raise
        activated = actual != wanted["expiryTime"]
        if (
            state.expiry_ms != actual
            or state.state not in (*states, *(("active", "limited") if activated else ()))
            or state.limit_bytes != (wanted["totalGB"] or None)
        ):
            raise ProviderError(Code.UNCERTAIN_MUTATION)
        return state

    async def _update(
        self,
        inbound_id: int,
        fingerprint: str,
        email: str,
        marker: str,
        changes: dict[str, Any],
        states: tuple[str, ...],
        *,
        started_ms: int,
        eligible: bool = True,
        enabled: bool | None = None,
        previous: dict[str, Any] | None = None,
    ) -> XuiClientState:
        """POST updateClient/{email}: the panel REPLACES the whole client, so every field of
        the current JSON is sent back unchanged except `changes`. Counters are untouched.

        Nothing is sent when the client already holds `changes` (a retry after a lost reply,
        also when first traffic activated it meanwhile). Otherwise `enabled` and `previous`
        (the values the domain planned from) must still match: a client changed since the plan
        is a CONFLICT to re-plan, never overwritten."""
        _binding(fingerprint, email, marker)
        async with self._serialized():
            _, settings = await self._checked_inbound(inbound_id, fingerprint, eligible=eligible)
            current = _owned(settings, email, marker)
            wanted = {**current, **changes}
            now_ms = int(time.time() * 1000)
            applied = all(
                _applied_expiry(current.get(k), v, started_ms, now_ms)
                if k == "expiryTime"
                else current.get(k) == v
                for k, v in changes.items()
            )
            if not applied:
                if enabled is not None and current.get("enable") is not enabled:
                    raise ProviderError(Code.CONFLICT, reason="enable_state_changed")
                if previous and any(current.get(k) != v for k, v in previous.items()):
                    raise ProviderError(Code.CONFLICT, reason="changed_since_plan")
                await self._post_client(
                    f"/panel/api/inbounds/updateClient/{email}", inbound_id, wanted
                )
                _, settings = await self._inbound(inbound_id, fingerprint)
            kept = {k: v for k, v in wanted.items() if k != "updated_at"}
            return await self._verify(
                inbound_id, _owned(settings, email, marker), kept, states, started_ms
            )

    async def renew_client(
        self,
        inbound_id: int,
        fingerprint: str,
        email: str,
        marker: str,
        *,
        limit_bytes: int,
        state: Literal["active", "on_hold", "disabled"],
        expires_at: datetime | None,
        duration_seconds: int | None,
        previous_limit_bytes: int,
        previous_expiry_ms: int,
        operation_started: datetime,
    ) -> XuiClientState:
        """Absolute quota and validity decided by the domain (`paid_provider_contract`) from a
        snapshot with `previous_limit_bytes`/`previous_expiry_ms`: active -> expiry =
        `expires_at`; on_hold -> expiry = -duration (starts at first use); disabled -> the same
        waiting expiry but the client STAYS disabled (validity starts at first use after an
        authorized re-enable). Renewal never changes `enable` and never resets usage."""
        started = _started(operation_started)
        if (
            type(limit_bytes) is not int
            or not 0 < limit_bytes <= MAX_LIMIT
            or state not in ("active", "on_hold", "disabled")
            or (state == "active") != (expires_at is not None)
            or (expires_at is not None and expires_at.tzinfo is None)
            or (state != "active") != (duration_seconds is not None)
            or (
                duration_seconds is not None
                and (type(duration_seconds) is not int or not 0 < duration_seconds <= MAX_DURATION)
            )
            or type(previous_limit_bytes) is not int
            or type(previous_expiry_ms) is not int
        ):
            raise ProviderError(Code.INVALID_REQUEST)
        expiry = (
            int(expires_at.timestamp() * 1000)
            if expires_at is not None
            else -(duration_seconds or 0) * 1000
        )
        return await self._update(
            inbound_id,
            fingerprint,
            email,
            marker,
            {"totalGB": limit_bytes, "expiryTime": expiry},
            (state,),
            started_ms=started,
            enabled=state != "disabled",
            previous={"totalGB": previous_limit_bytes, "expiryTime": previous_expiry_ms},
        )

    async def restore_client(
        self,
        inbound_id: int,
        fingerprint: str,
        email: str,
        marker: str,
        *,
        limit_bytes: int,
        expiry_ms: int | None,
        renewed_limit_bytes: int,
    ) -> XuiClientState:
        """Undo one refunded renewal: the quota (and, when given, the expiry) it replaced, as
        absolute values through the same updateClient. Sent only while the client still holds
        that renewal's quota (`renewed_limit_bytes`); nothing is sent when it already holds the
        restored values. Usage counters and `enable` are never touched."""
        if (
            type(limit_bytes) is not int
            or not 0 < limit_bytes <= MAX_LIMIT
            or type(renewed_limit_bytes) is not int
            or (
                expiry_ms is not None and (type(expiry_ms) is not int or abs(expiry_ms) > MAX_LIMIT)
            )
        ):
            raise ProviderError(Code.INVALID_REQUEST)
        changes: dict[str, Any] = {"totalGB": limit_bytes}
        if expiry_ms is not None:
            changes["expiryTime"] = expiry_ms
        return await self._update(
            inbound_id,
            fingerprint,
            email,
            marker,
            changes,
            ("active", "on_hold", "limited", "expired", "disabled"),
            started_ms=int(time.time() * 1000),
            eligible=False,
            previous={"totalGB": renewed_limit_bytes},
        )

    async def set_enabled(
        self, inbound_id: int, fingerprint: str, email: str, marker: str, *, enabled: bool
    ) -> XuiClientState:
        """Enable needs a still-sellable inbound; disable works on any recorded destination."""
        if type(enabled) is not bool:
            raise ProviderError(Code.INVALID_REQUEST)
        states = ("active", "on_hold", "limited", "expired") if enabled else ("disabled",)
        return await self._update(
            inbound_id,
            fingerprint,
            email,
            marker,
            {"enable": enabled},
            states,
            started_ms=int(time.time() * 1000),
            eligible=enabled,
        )

    async def rotate_credentials(
        self, inbound_id: int, fingerprint: str, email: str, marker: str, new: XuiClientIdentity
    ) -> XuiClientState:
        """New client key and subscription id; same email, quota, usage and validity."""
        if new.email != email or not _SUB_ID.fullmatch(new.sub_id):
            raise ProviderError(Code.INVALID_REQUEST)
        return await self._update(
            inbound_id,
            fingerprint,
            email,
            marker,
            {"password": new.password.get_secret_value(), "subId": new.sub_id},
            ("active", "on_hold", "limited", "expired", "disabled"),
            started_ms=int(time.time() * 1000),
        )

    async def delete_client(
        self, inbound_id: int, fingerprint: str, email: str, marker: str
    ) -> None:
        """POST /{id}/delClient/{email} (the Shadowsocks client id is the email). v2.8.11
        answers success even for an unknown id, so absence is proven by reading back. Allowed
        on a no longer sellable inbound (cleanup), never on another inbound or client."""
        _binding(fingerprint, email, marker)
        async with self._serialized():
            _, settings = await self._inbound(inbound_id, fingerprint)
            if _find(settings, email) is not None:
                _owned(settings, email, marker)
                await self._call(
                    "POST", f"/panel/api/inbounds/{inbound_id}/delClient/{email}", write=True
                )
                _, settings = await self._inbound(inbound_id, fingerprint)
                if _find(settings, email) is not None:
                    raise ProviderError(Code.UNCERTAIN_MUTATION)
            try:
                await self.read_client(inbound_id, email)
            except ProviderError as error:
                if error.code != Code.NOT_FOUND:
                    raise
            else:
                raise ProviderError(Code.UNCERTAIN_MUTATION)  # usage row survived

    # -- links -------------------------------------------------------------------------------

    async def _defaults(self) -> _Defaults:
        """POST /panel/setting/defaultSettings, as the official inbounds page does. Public,
        non-secret values cached briefly per session; panel settings are never changed."""
        session = self._session(self._password())
        if session.defaults and time.monotonic() < session.defaults[1]:
            return session.defaults[0]
        raw = await self._call("POST", "/panel/setting/defaultSettings")
        try:
            defaults = _Defaults.model_validate(raw)
        except ValidationError:
            raise ProviderError(Code.MALFORMED_RESPONSE) from None
        session.defaults = (defaults, time.monotonic() + SETTINGS_TTL)
        return defaults

    async def subscription_check(self) -> str | None:
        """Why customers could not get subscription links from this panel now (None: fine):
        subscription service off, an unsafe announced address, or a host that does not resolve
        only to public addresses. Panel settings are never changed."""
        defaults = await self._defaults()
        if not defaults.subEnable:
            return "subscription_disabled"
        try:
            url = _subscription_url(defaults.subURI, "a" * 16)
        except ValueError:
            return "subscription_address_invalid"
        address, problem = await self._checked_address(url)
        return None if address is not None else problem

    async def links(self, inbound_id: int, fingerprint: str, email: str, marker: str) -> XuiLinks:
        """The subscription link (the panel's announced `subURI` + subId, as its UI builds it)
        and the direct `ss://` config the panel itself generates in that subscription. Fetching
        a subscription only reads the panel database: no traffic, no validity start. The admin
        cookie is never sent there (separate client, empty cookie jar)."""
        _binding(fingerprint, email, marker)
        inbound, settings = await self._inbound(inbound_id, fingerprint)
        client = _owned(settings, email, marker)
        sub_id = client.get("subId")
        if not isinstance(sub_id, str) or not ANY_SUB_ID.fullmatch(sub_id):
            raise ProviderError(Code.CONFLICT)
        defaults = await self._defaults()
        if not defaults.subEnable:
            return XuiLinks(None, None, "subscription_disabled", "subscription_disabled")
        try:
            url = _subscription_url(defaults.subURI, sub_id)
        except ValueError:
            return XuiLinks(
                None, None, "subscription_address_invalid", "subscription_address_invalid"
            )
        address, problem = await self._checked_address(url)
        if address is None:
            return XuiLinks(None, None, problem, problem)
        expected = self._expected_userinfo(settings, client)
        config, error = await self._fetch_config(url, address, expected, _link_ports(inbound))
        return XuiLinks(SecretStr(url), config, None, error)

    async def _checked_address(self, url: str) -> tuple[str | None, str]:
        """The address the subscription host resolves to now, when EVERY answer is a public
        unicast address; otherwise None and why. The fetch then connects only to it."""
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        try:
            ipaddress.ip_address(host)
        except ValueError:
            try:
                async with asyncio.timeout(5):
                    found = await self._resolver(host, parsed.port or 443)
            except (OSError, TimeoutError, UnicodeError):
                return None, "subscription_unreachable"
        else:
            found = [host]
        if not found:
            return None, "subscription_unreachable"
        if not all(_allowed_address(item) for item in found):
            return None, "subscription_address_invalid"
        return found[0].split("%", 1)[0], ""

    @staticmethod
    def _expected_userinfo(settings: dict[str, Any], client: dict[str, Any]) -> str:
        method = settings["method"]
        if str(method).startswith("2022"):
            return f"{method}:{settings['password']}:{client['password']}"
        return f"{method}:{client['password']}"

    async def _fetch_config(
        self, url: str, address: str, expected: str, ports: frozenset[int]
    ) -> tuple[SecretStr | None, str | None]:
        """GET the subscription WITHOUT the panel cookie, connected to the checked `address`
        (TLS still verified for the announced host name); accept exactly one ss:// line whose
        method and keys are this client's and whose port is one the panel uses for this inbound
        (its own, or its External Proxy ports)."""
        parsed = urlsplit(url)
        host = f"[{address}]" if ":" in address else address
        pinned = parsed._replace(netloc=f"{host}:{parsed.port or 443}").geturl()
        try:
            status, _, body = await self._send(
                "GET",
                pinned,
                headers={
                    "Accept": "text/plain",
                    "Accept-Encoding": "identity",
                    "Host": parsed.netloc,
                },
                limit=MAX_SUBSCRIPTION_BYTES,
                isolated=True,
                sni=parsed.hostname,
            )
        except (TimeoutError, httpx.HTTPError):
            return None, "subscription_unreachable"
        if status != 200 or body is None:
            return None, "subscription_unavailable"
        text = body.decode("utf-8", "replace").strip()
        if text and not text.startswith(("ss://", "vmess://", "vless://", "trojan://")):
            try:  # subEncrypt: the whole list base64-encoded
                text = base64.b64decode(text, validate=True).decode().strip()
            except (binascii.Error, UnicodeDecodeError):
                return None, "config_unrecognized"
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if len(lines) != 1 or not lines[0].startswith("ss://"):
            return None, "config_ambiguous"
        link = lines[0]
        try:
            parsed = urlsplit(link)
            userinfo, _, _ = parsed.netloc.rpartition("@")
            raw = unquote(userinfo)
            decoded = base64.b64decode(raw + "=" * (-len(raw) % 4), validate=True).decode()
            if decoded != expected or parsed.port not in ports or not parsed.hostname:
                raise ValueError
        except (ValueError, binascii.Error, UnicodeDecodeError):
            return None, "config_mismatch"
        return SecretStr(link), None
