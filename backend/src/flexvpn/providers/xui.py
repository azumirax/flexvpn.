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
- Writes: serialized per panel (one asyncio lock; the ops executor is already the single
  provider-writing process cluster-wide). v2.8.11 rewrites the inbound's whole client JSON on
  every client write and reads it outside its transaction, so concurrent writers lose updates.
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
import time
import weakref
from collections.abc import AsyncIterator, Callable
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
class XuiLinks:
    """Each link independently; an error code instead of a link that could not be proven."""

    subscription: SecretStr | None = field(repr=False)
    config: SecretStr | None = field(repr=False)
    subscription_error: str | None = None
    config_error: str | None = None


def new_client_identity(email: str, method: str) -> XuiClientIdentity:
    """Random client key in the inbound method's format (as the official UI generates it) and a
    16-character subscription id. `email` comes from `provisioning.new_username`."""
    if not _EMAIL.fullmatch(email) or method not in _KEY_BYTES:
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
    if not isinstance(settings.get("password"), str) or not settings["password"]:
        return "inbound_key_missing"
    try:
        stream = json.loads(inbound.streamSettings)
    except ValueError:
        return "stream_unreadable"
    if not isinstance(stream, dict) or stream.get("network") != "tcp":
        return "transport_not_supported"
    if stream.get("security", "none") != "none" or stream.get("externalProxy"):
        return "transport_not_supported"
    if inbound.total or inbound.expiryTime or inbound.trafficReset != "never":
        # Inbound-wide quota, expiry or periodic reset would cut or refill every client
        # outside FlexVPN's paid renewals.
        return "inbound_limit_or_reset"
    return None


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
    async def _client(self, timeout: httpx.Timeout) -> AsyncIterator[httpx.AsyncClient]:
        if self._shared is not None:
            yield self._shared
            return
        async with httpx.AsyncClient(
            transport=self._transport,
            verify=_verified_tls(),
            timeout=timeout,
            follow_redirects=False,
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
    ) -> tuple[int, list[str], bytes | None]:
        """(status, Set-Cookie headers, body or None when larger than `limit` or encoded)."""
        async with asyncio.timeout(30), self._client(timeout) as client:
            async with client.stream(
                method, url, data=data, headers=headers, timeout=timeout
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

    async def list_inbounds(self, *, offset: int = 0, limit: int = 20) -> XuiInboundPage:
        """Destination choices for the admin (GET /panel/api/inbounds/list). The panel has no
        pagination, so one request is paged locally; never called per customer."""
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ProviderError(Code.INVALID_REQUEST)
        raw = await self._call("GET", "/panel/api/inbounds/list", limit=MAX_INBOUND_BYTES)
        try:
            inbounds = [_Inbound.model_validate(item) for item in raw or []]
        except (ValidationError, TypeError):
            raise ProviderError(Code.MALFORMED_RESPONSE) from None
        if len({i.id for i in inbounds}) != len(inbounds):
            raise ProviderError(Code.MALFORMED_RESPONSE)
        inbounds.sort(key=lambda i: i.id)
        page = tuple(self._describe(i) for i in inbounds[offset : offset + limit])
        return XuiInboundPage(page, len(inbounds), offset)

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

    @staticmethod
    def _find(settings: dict[str, Any], email: str) -> dict[str, Any] | None:
        found = [c for c in settings["clients"] if isinstance(c, dict) and c.get("email") == email]
        if len(found) > 1:
            raise ProviderError(Code.CONFLICT)
        return found[0] if found else None

    async def read_client(self, inbound_id: int, email: str) -> XuiClientState:
        """Usage, quota, expiry and state of one client (GET getClientTraffics/{email}); never
        the whole inbound. NOT_FOUND when the panel has no such client."""
        if not _EMAIL.fullmatch(email):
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
        session = self._session(self._password())
        async with session.write_lock:
            yield

    def _owned(self, client: dict[str, Any] | None, marker: str) -> dict[str, Any]:
        if client is None:
            raise ProviderError(Code.NOT_FOUND)
        if client.get("comment") != marker:
            raise ProviderError(Code.CONFLICT)
        return client

    async def _post_client(self, path: str, inbound_id: int, client: dict[str, Any]) -> None:
        await self._call(
            "POST",
            path,
            data={"id": str(inbound_id), "settings": json.dumps({"clients": [client]})},
            write=True,
        )

    async def create_client(
        self,
        inbound_id: int,
        fingerprint: str,
        identity: XuiClientIdentity,
        *,
        limit_bytes: int,
        duration_seconds: int,
        ownership_marker: str,
    ) -> XuiClientState:
        """New On Hold client: `totalGB` = limit in BYTES, `expiryTime` = -duration in ms (the
        panel sets the real expiry when it first records traffic). Safe to call again with the
        same identity after any failure: an existing client with the same email, marker, key
        and subscription id is the earlier attempt and is verified, never created twice."""
        if (
            not _EMAIL.fullmatch(identity.email)
            or not _SUB_ID.fullmatch(identity.sub_id)
            or not _MARKER.fullmatch(ownership_marker)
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
            started = time.time()
            inbound, settings = await self._inbound(inbound_id, fingerprint)
            if _eligibility(inbound, settings) is not None:
                raise ProviderError(Code.CONFLICT, reason="inbound_not_eligible")
            key = identity.password.get_secret_value()
            if len(base64.b64decode(key, validate=True)) != _KEY_BYTES[settings["method"]]:
                raise ProviderError(Code.INVALID_REQUEST)
            # inbound_modal.html: legacy ciphers need the inbound method on every client (an
            # empty one stops Xray from starting: "unsupported cipher method"); 2022 needs "".
            method = settings["method"]
            wanted["method"] = "" if method.startswith("2022") else method
            existing = self._find(settings, identity.email)
            if existing is None:
                await self._post_client("/panel/api/inbounds/addClient", inbound_id, wanted)
                inbound, settings = await self._inbound(inbound_id, fingerprint)
                existing = self._find(settings, identity.email)
            return await self._verify(inbound_id, existing, wanted, ("on_hold",), started)

    async def _verify(
        self,
        inbound_id: int,
        client: dict[str, Any] | None,
        wanted: dict[str, Any],
        states: tuple[str, ...],
        started: float,
    ) -> XuiClientState:
        """Read-back: the client JSON holds exactly the wanted values and its usage row agrees.

        One allowed difference: a waiting (negative) expiry the panel turned into a real one
        because the first traffic arrived after `started` (its traffic job does that every 10s),
        provided the new expiry is exactly that waiting duration after a moment since `started`.
        """
        if client is None or any(
            client.get(k) != v for k, v in wanted.items() if k != "expiryTime"
        ):
            raise ProviderError(Code.UNCERTAIN_MUTATION)
        try:
            state = await self.read_client(inbound_id, wanted["email"])
        except ProviderError as error:
            if error.code in (Code.NOT_FOUND, Code.CONFLICT):
                raise ProviderError(Code.UNCERTAIN_MUTATION) from None
            raise
        expected = wanted["expiryTime"]
        actual = client.get("expiryTime")
        started_ms = int(started * 1000)
        exact = actual == expected and (state.expiry_ms == expected)
        activated = (
            expected < 0
            and type(actual) is int
            and actual > 0
            and actual == state.expiry_ms
            and started_ms - 1000 <= actual + expected <= int(time.time() * 1000) + 1000
        )
        if (
            not (exact or activated)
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
    ) -> XuiClientState:
        """POST updateClient/{email}: the panel REPLACES the whole client, so every field of
        the current JSON is sent back unchanged except `changes`. Counters are untouched."""
        if not _EMAIL.fullmatch(email) or not _MARKER.fullmatch(marker):
            raise ProviderError(Code.INVALID_REQUEST)
        async with self._serialized():
            started = time.time()
            _, settings = await self._inbound(inbound_id, fingerprint)
            current = self._owned(self._find(settings, email), marker)
            wanted = {**current, **changes}
            if any(current.get(k) != v for k, v in changes.items()):
                await self._post_client(
                    f"/panel/api/inbounds/updateClient/{email}", inbound_id, wanted
                )
                _, settings = await self._inbound(inbound_id, fingerprint)
            kept = {k: v for k, v in wanted.items() if k not in ("updated_at",)}
            return await self._verify(
                inbound_id, self._find(settings, email), kept, states, started
            )

    async def renew_client(
        self,
        inbound_id: int,
        fingerprint: str,
        email: str,
        marker: str,
        *,
        limit_bytes: int,
        state: Literal["active", "on_hold"],
        expires_at: datetime | None,
        duration_seconds: int | None,
    ) -> XuiClientState:
        """Absolute quota and validity decided by the domain (`paid_provider_contract`):
        active -> expiry = `expires_at`; on_hold -> expiry = -duration (starts at first use).
        Usage counters are never reset; a repeat with the same values sends nothing."""
        if (
            type(limit_bytes) is not int
            or not 0 < limit_bytes <= MAX_LIMIT
            or state not in ("active", "on_hold")
            or (state == "active") != (expires_at is not None)
            or (expires_at is not None and expires_at.tzinfo is None)
            or (state == "on_hold") != (duration_seconds is not None)
            or (
                duration_seconds is not None
                and (type(duration_seconds) is not int or not 0 < duration_seconds <= MAX_DURATION)
            )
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
            {"totalGB": limit_bytes, "expiryTime": expiry, "enable": True},
            ("active",) if state == "active" else ("on_hold",),
        )

    async def set_enabled(
        self, inbound_id: int, fingerprint: str, email: str, marker: str, *, enabled: bool
    ) -> XuiClientState:
        if type(enabled) is not bool:
            raise ProviderError(Code.INVALID_REQUEST)
        states = ("active", "on_hold", "limited", "expired") if enabled else ("disabled",)
        return await self._update(
            inbound_id, fingerprint, email, marker, {"enable": enabled}, states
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
        )

    async def delete_client(
        self, inbound_id: int, fingerprint: str, email: str, marker: str
    ) -> None:
        """POST /{id}/delClient/{email} (the Shadowsocks client id is the email). v2.8.11
        answers success even for an unknown id, so absence is proven by reading back."""
        if not _EMAIL.fullmatch(email) or not _MARKER.fullmatch(marker):
            raise ProviderError(Code.INVALID_REQUEST)
        async with self._serialized():
            _, settings = await self._inbound(inbound_id, fingerprint)
            client = self._find(settings, email)
            if client is not None:
                self._owned(client, marker)
                await self._call(
                    "POST", f"/panel/api/inbounds/{inbound_id}/delClient/{email}", write=True
                )
                _, settings = await self._inbound(inbound_id, fingerprint)
                if self._find(settings, email) is not None:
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

    async def links(self, inbound_id: int, fingerprint: str, email: str, marker: str) -> XuiLinks:
        """The subscription link (the panel's announced `subURI` + subId, as its UI builds it)
        and the direct `ss://` config the panel itself generates in that subscription. Fetching
        a subscription only reads the panel database: no traffic, no validity start."""
        if not _EMAIL.fullmatch(email) or not _MARKER.fullmatch(marker):
            raise ProviderError(Code.INVALID_REQUEST)
        inbound, settings = await self._inbound(inbound_id, fingerprint)
        client = self._owned(self._find(settings, email), marker)
        sub_id = client.get("subId")
        if not isinstance(sub_id, str) or not _SUB_ID.fullmatch(sub_id):
            raise ProviderError(Code.CONFLICT)
        defaults = await self._defaults()
        if not defaults.subEnable:
            return XuiLinks(None, None, "subscription_disabled", "subscription_disabled")
        try:
            parsed = urlsplit(defaults.subURI)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.query
                or parsed.fragment
                or any(c.isspace() or ord(c) < 32 or c == "\\" for c in defaults.subURI)
            ):
                raise ValueError
            _public_host(parsed.hostname)
        except ValueError:
            return XuiLinks(
                None, None, "subscription_address_invalid", "subscription_address_invalid"
            )
        url = defaults.subURI + sub_id  # web/html/modals/inbound_info_modal.html genSubLink
        expected = self._expected_userinfo(settings, client)
        config, error = await self._fetch_config(url, expected, inbound.port)
        return XuiLinks(SecretStr(url), config, None, error)

    @staticmethod
    def _expected_userinfo(settings: dict[str, Any], client: dict[str, Any]) -> str:
        method = settings["method"]
        if str(method).startswith("2022"):
            return f"{method}:{settings['password']}:{client['password']}"
        return f"{method}:{client['password']}"

    async def _fetch_config(
        self, url: str, expected: str, port: int
    ) -> tuple[SecretStr | None, str | None]:
        """GET the subscription WITHOUT the panel cookie; accept exactly one ss:// line whose
        method and keys are this client's and whose port is the inbound's."""
        try:
            status, _, body = await self._send(
                "GET",
                url,
                headers={"Accept": "text/plain", "Accept-Encoding": "identity"},
                limit=MAX_SUBSCRIPTION_BYTES,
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
            if decoded != expected or parsed.port != port or not parsed.hostname:
                raise ValueError
        except (ValueError, binascii.Error, UnicodeDecodeError):
            return None, "config_mismatch"
        return SecretStr(link), None
