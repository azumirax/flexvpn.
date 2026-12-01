"""PasarGuard panel adapter (v5.4.1 contract). See docs/PASARGUARD_CONTRACT.md.

Issue #83: the reported version is metadata, never a reason to refuse a read or a write; every
response is schema-validated. Each write's outcome is appended to `write_events` (capability,
evidence, the group of a create) so the caller can record real failures for that capability on
this connection only (`providers.compatibility.write_evidence`); nothing here reads the version
before a write.
"""

import asyncio
import contextlib
import hashlib
import hmac
import ipaddress
import random
import re
import ssl
import threading
import time
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Annotated, Literal, TypeVar
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from flexvpn.providers.base import (
    ProviderAccountSnapshot,
    ProviderConnectionObservation,
    ProviderError,
    ProviderGroupDescriptor,
    ProviderGroupPage,
    ProviderHealth,
    ProviderNextPlan,
    ProviderSubscriptionDescriptor,
    ProviderUsageObservation,
)
from flexvpn.providers.base import (
    ProviderErrorCode as Code,
)
from flexvpn.providers.compatibility import valid_version_text, write_evidence

Count = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
ID = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")


class _Health(_Model):
    version: str
    uptime_seconds: Count


class _Group(_Model):
    id: ID
    name: str
    is_disabled: bool


class _Groups(_Model):
    groups: list[_Group]
    total: Count


class _NextPlan(_Model):
    user_template_id: ID | None = None
    data_limit: Count | None = None
    expire: Count | None = None
    add_remaining_traffic: bool = False


class _Credential(_Model):
    id: str | None = None
    password: str | None = None
    auth: str | None = None


class _Proxies(_Model):
    vmess: _Credential | None = None
    vless: _Credential | None = None
    trojan: _Credential | None = None
    shadowsocks: _Credential | None = None
    hysteria: _Credential | None = None


def _credential_digests(proxies: "_Proxies | None") -> tuple[tuple[str, str], ...]:
    """Digests of the secrets revoke_sub regenerates; values are never retained."""
    if proxies is None:
        return ()
    result = []
    for name in ("vmess", "vless", "trojan", "shadowsocks", "hysteria"):
        item = getattr(proxies, name)
        value = item and (item.id or item.password or item.auth)
        if value:
            digest = hashlib.sha256(f"{name}:{value}".encode()).hexdigest()
            result.append((name, digest))
    return tuple(result)


class _User(_Model):
    id: ID
    username: str
    group_ids: list[ID]
    note: str | None = None
    status: Literal["active", "disabled", "limited", "expired", "on_hold"]
    used_traffic: Count
    lifetime_used_traffic: Count
    data_limit: Count | None
    data_limit_reset_strategy: Literal["no_reset", "day", "week", "month", "year"]
    expire: str | int | None
    created_at: str
    online_at: str | None
    on_hold_expire_duration: Count | None
    on_hold_timeout: str | int | None
    subscription_url: SecretStr
    next_plan: _NextPlan | None = None
    proxy_settings: _Proxies | None = Field(default=None, repr=False)


class _SubscriptionInfo(_Model):
    """`SubscriptionUserResponse` of the public `/{token}/info`; only the account id is used
    (its proxy settings and other fields are never read or kept)."""

    id: ID
    username: str


T = TypeVar("T", bound=_Model)


def _time(value: str | int | None) -> datetime | None:
    if value is None:
        return None
    if type(value) is int:
        return datetime.fromtimestamp(value, UTC)
    if not isinstance(value, str):
        raise ValueError("Invalid time")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Timezone required")
    return result.astimezone(UTC)


def _base(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
        or any(c.isspace() or ord(c) < 32 for c in value)
        or "\\" in value
        or "%" in value
        or not 0 < (parsed.port or 443) <= 65535
    ):
        raise ValueError("HTTPS panel origin required")
    hostname = parsed.hostname
    if hostname.lower() == "localhost" or hostname.lower().endswith(".localhost"):
        raise ValueError("Invalid panel host")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", hostname):
            raise ValueError("Invalid panel host") from None
    else:
        if (
            address.is_loopback
            or address.is_link_local
            or address.is_unspecified
            or address.is_multicast
        ):
            raise ValueError("Invalid panel host")
    return value.rstrip("/")


_tls_lock = threading.Lock()
_tls: ssl.SSLContext | None = None


def _verified_tls() -> ssl.SSLContext:
    """httpx's default verified TLS context, built once per process instead of per request.

    Loading the CA bundle cost ~65ms CPU per client. A context only holds trust settings;
    clients are per request unless the caller owns a loop-bound `pooled_client`.
    """
    global _tls
    with _tls_lock:
        if _tls is None:
            _tls = httpx.create_ssl_context()
        return _tls


READ_TIMEOUT = httpx.Timeout(10, connect=3, read=10, write=3, pool=3)
WRITE_TIMEOUT = httpx.Timeout(10, connect=3)
# A 429's Retry-After is honored inside one read only up to this; longer waits end the read
# (RATE_LIMITED with the hint) so the caller's own backoff schedules the next attempt.
RETRY_AFTER_CAP = 5.0
RETRY_AFTER_MAX_HINT = 3600.0


def retry_after_seconds(value: str | None, now: datetime | None = None) -> float | None:
    """Retry-After as delta-seconds or an HTTP-date (RFC 9110); None when absent or invalid."""
    if value is None:
        return None
    value = value.strip()
    if re.fullmatch(r"[0-9]{1,10}", value):
        return float(int(value))
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if when is None or when.tzinfo is None:
        return None
    return max((when - (now or datetime.now(UTC))).total_seconds(), 0.0)


def backoff_seconds(attempt: int) -> float:
    """Bounded exponential backoff with jitter between read attempts."""
    return float(min(0.25 * 2**attempt, 2.0) * (1 + random.random() * 0.5))  # noqa: S311


def pooled_client(
    *, max_connections: int = 8, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    """Keep-alive pool for one long-lived event loop (the ops service), one per panel origin.

    Cookies are never stored. Idle connections expire before uvicorn's 5s keep-alive so a
    write is not sent on a socket the panel already closed; such a failure would still be
    classified as an uncertain mutation and reconciled by read-back, never retried.
    """
    return httpx.AsyncClient(
        transport=transport,
        verify=_verified_tls(),
        follow_redirects=False,
        cookies=httpx.Cookies(CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))),
        limits=httpx.Limits(
            max_connections=max_connections,
            max_keepalive_connections=max_connections,
            keepalive_expiry=4.0,
        ),
        timeout=READ_TIMEOUT,
    )


class PasarGuardAdapter:
    """Admin-configured origin; secrets resolved only at the outbound boundary.

    No caller-controlled URLs, redirects, cookies, raw JSON or mutation retries.
    An optional transport supports deterministic tests without panel access; an optional
    shared client (see `pooled_client`) reuses connections instead of one per request.
    """

    def __init__(
        self,
        endpoint: str,
        secret_ref: str,
        resolve_secret: Callable[[str], SecretStr],
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        attempts: int = 3,
        max_response_bytes: int = 1_048_576,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        try:
            self._origin = _base(endpoint)
            if not re.fullmatch(r"secret://[A-Za-z0-9_/-]+", secret_ref):
                raise ValueError
            if type(attempts) is not int or not 1 <= attempts <= 3:
                raise ValueError
            if type(max_response_bytes) is not int or not 1024 <= max_response_bytes <= 1_048_576:
                raise ValueError
        except ValueError:
            raise ProviderError(Code.AUTH_CONFIGURATION) from None
        self._secret_ref, self._resolve = secret_ref, resolve_secret
        self._transport, self._attempts, self._max_bytes = transport, attempts, max_response_bytes
        self._shared = client
        # (raw reported version, monotonic time) of this adapter's latest health read.
        self._observed: tuple[str, float] | None = None
        # (capability, status, sanitized code, group of a create) of each write that proved
        # something. The executor bounds a rejected create to its own plan version
        # (`provider_compatibility.term_scope`), never to the group.
        self.write_events: list[tuple[str, str, str | None, str | None]] = []

    @property
    def observed_version(self) -> str | None:
        return self._observed[0] if self._observed else None

    @property
    def key_revision(self) -> str | None:
        """A short keyed digest identifying which key this slot holds now, so a rotated key in
        the same slot makes earlier results stale. Not reversible and never the key: 48 bits of
        HMAC-SHA256 keyed by the slot name. None when the slot is not configured."""
        try:
            raw = self._credential()
        except ProviderError:
            return None
        key = f"flexvpn-key-revision:{self._secret_ref}".encode()
        return hmac.new(key, raw.encode(), hashlib.sha256).hexdigest()[:12]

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

    def _credential(self) -> str:
        try:
            raw = self._resolve(self._secret_ref).get_secret_value()
            # Runtime network credentials may be opaque proxy placeholders.
            if not raw or len(raw) > 512 or any(c.isspace() or ord(c) < 32 for c in raw):
                raise ValueError
            return raw
        except Exception:
            raise ProviderError(Code.AUTH_CONFIGURATION) from None

    async def _read(self, path: str, model: type[T], params: dict[str, int] | None = None) -> T:
        try:
            async with asyncio.timeout(40):
                return await self._read_bounded(path, model, params)
        except TimeoutError:
            raise ProviderError(Code.TIMEOUT) from None

    async def _read_bounded(
        self, path: str, model: type[T], params: dict[str, int] | None = None
    ) -> T:
        raw = self._credential()
        failure = Code.NETWORK
        hint: float | None = None
        for attempt in range(self._attempts):
            delay: float | None = None
            try:
                async with self._client(READ_TIMEOUT) as client:
                    async with client.stream(
                        "GET",
                        self._origin + path,
                        params=params,
                        timeout=READ_TIMEOUT,
                        headers={
                            "X-Api-Key": raw,
                            "Accept": "application/json",
                            "Accept-Encoding": "identity",
                        },
                    ) as response:
                        status = response.status_code
                        # Rejected keys and missing scopes are never retried.
                        if status == 401:
                            raise ProviderError(Code.AUTH_CONFIGURATION)
                        if status == 403:
                            raise ProviderError(Code.PERMISSION_DENIED)
                        if status == 404:
                            raise ProviderError(Code.NOT_FOUND)
                        if status == 409:
                            raise ProviderError(Code.CONFLICT)
                        if status == 429:
                            failure = Code.RATE_LIMITED
                            hint = retry_after_seconds(response.headers.get("retry-after"))
                            if hint is not None:
                                hint = min(hint, RETRY_AFTER_MAX_HINT)
                                if hint > RETRY_AFTER_CAP:
                                    raise ProviderError(Code.RATE_LIMITED, retry_after=hint)
                                delay = hint
                        elif 500 <= status < 600:
                            failure = Code.PROVIDER_UNAVAILABLE
                        elif status != 200:
                            raise ProviderError(Code.INVALID_REQUEST)
                        else:
                            if response.headers.get("content-encoding", "identity") != "identity":
                                raise ProviderError(Code.MALFORMED_RESPONSE)
                            data = bytearray()
                            async for chunk in response.aiter_bytes(chunk_size=8192):
                                data.extend(chunk)
                                if len(data) > self._max_bytes:
                                    raise ProviderError(Code.MALFORMED_RESPONSE)
                            try:
                                return model.model_validate_json(data)
                            except (ValueError, ValidationError):
                                raise ProviderError(Code.MALFORMED_RESPONSE) from None
            except httpx.TimeoutException:
                failure = Code.TIMEOUT
            except httpx.RequestError:
                failure = Code.NETWORK
            if attempt + 1 < self._attempts:
                await asyncio.sleep(delay if delay is not None else backoff_seconds(attempt))
        raise ProviderError(failure, retry_after=hint) from None

    async def health(self) -> ProviderHealth:
        """API reachability and the reported version (metadata). A different version is never
        refused here; a missing/invalid field still fails closed as MALFORMED_RESPONSE."""
        result = await self._read("/api/system/resources", _Health)
        if not valid_version_text(result.version):
            raise ProviderError(Code.MALFORMED_RESPONSE)
        self._observed = (result.version, time.monotonic())
        return ProviderHealth(result.version, result.uptime_seconds)

    async def list_groups(self, *, offset: int = 0, limit: int = 100) -> ProviderGroupPage:
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ProviderError(Code.INVALID_REQUEST)
        result = await self._read("/api/groups", _Groups, {"offset": offset, "limit": limit})
        if (
            len(result.groups) > limit
            or len({g.id for g in result.groups}) != len(result.groups)
            or offset + len(result.groups) > result.total
        ):
            raise ProviderError(Code.MALFORMED_RESPONSE)
        return ProviderGroupPage(
            tuple(
                ProviderGroupDescriptor(str(g.id), g.name, not g.is_disabled) for g in result.groups
            ),
            result.total,
            offset,
        )

    async def read_account(self, external_id: str) -> ProviderAccountSnapshot:
        if (
            not isinstance(external_id, str)
            or not re.fullmatch(r"[1-9][0-9]{0,18}", external_id)
            or int(external_id) > 2**63 - 1
        ):
            raise ProviderError(Code.INVALID_REQUEST)
        user = await self._read(f"/api/user/by-id/{external_id}", _User)
        return self._snapshot(user, external_id)

    def _snapshot(self, user: _User, external_id: str) -> ProviderAccountSnapshot:
        try:
            if str(user.id) != external_id or user.lifetime_used_traffic < user.used_traffic:
                raise ValueError
            created = _time(user.created_at)
            assert created is not None
            observed = datetime.now(UTC)
            online = _time(user.online_at)
            if created > observed or (online and (online < created or online > observed)):
                raise ValueError
            subscription_url = user.subscription_url.get_secret_value()
            if any(c.isspace() or ord(c) < 32 or c == "\\" for c in subscription_url):
                raise ValueError
            # v5.4.1 returns a root-relative URL when its configured prefix is empty.
            if subscription_url.startswith("/") and not subscription_url.startswith("//"):
                subscription_url = self._origin + subscription_url
            link = urlsplit(subscription_url)
            if link.scheme != "https" or not link.hostname or link.username or link.password:
                raise ValueError
            limit = user.data_limit or None
            return ProviderAccountSnapshot(
                external_id,
                user.status,
                ProviderUsageObservation(
                    limit,
                    user.used_traffic,
                    user.lifetime_used_traffic,
                    max(limit - user.used_traffic, 0) if limit is not None else None,
                    user.data_limit_reset_strategy,
                ),
                ProviderConnectionObservation(online),
                ProviderSubscriptionDescriptor(SecretStr(subscription_url)),
                _time(user.expire),
                created,
                user.on_hold_expire_duration,
                _time(user.on_hold_timeout),
                observed,
                user.username,
                tuple(str(g) for g in user.group_ids),
                user.note,
                ProviderNextPlan(
                    user.next_plan.data_limit,
                    user.next_plan.expire,
                    user.next_plan.add_remaining_traffic,
                    user.next_plan.user_template_id,
                )
                if user.next_plan is not None
                else None,
                "next_plan" in user.model_fields_set,
                _credential_digests(user.proxy_settings),
            )
        except (ValueError, OverflowError, OSError):
            raise ProviderError(Code.MALFORMED_RESPONSE) from None

    async def read_group(self, external_id: str) -> ProviderGroupDescriptor:
        self._identity(external_id)
        group = await self._read(f"/api/group/{external_id}", _Group)
        if str(group.id) != external_id:
            raise ProviderError(Code.MALFORMED_RESPONSE)
        return ProviderGroupDescriptor(str(group.id), group.name, not group.is_disabled)

    @staticmethod
    def _identity(external_id: str) -> None:
        if not re.fullmatch(r"[1-9][0-9]{0,18}", external_id) or int(external_id) > 2**63 - 1:
            raise ProviderError(Code.INVALID_REQUEST)

    async def subscription_account(self, path: str, token: str) -> str:
        """Issue #110, only when a customer adds a service: the account id a subscription token
        belongs to, as the panel itself decides it on its public endpoint
        `GET {origin}{path}/{token}/info` (v5.4.1 `get_validated_sub`: signature, revocation and
        account age). The request goes only to this connection's verified HTTPS origin with the
        configured subscription path, without the API key, cookies or redirects; one attempt,
        bounded response. NOT_FOUND for an invalid, revoked or unknown token."""
        if not re.fullmatch(r"(/[A-Za-z0-9_~-][A-Za-z0-9._~-]*)*", path) or not re.fullmatch(
            r"[A-Za-z0-9_-][A-Za-z0-9_.-]{14,511}", token
        ):
            raise ProviderError(Code.INVALID_REQUEST)
        try:
            async with asyncio.timeout(15), self._client(READ_TIMEOUT) as client:
                async with client.stream(
                    "GET",
                    f"{self._origin}{path}/{token}/info",
                    timeout=READ_TIMEOUT,
                    headers={"Accept": "application/json", "Accept-Encoding": "identity"},
                ) as response:
                    status = response.status_code
                    if status == 404:
                        raise ProviderError(Code.NOT_FOUND)
                    if status == 429:
                        raise ProviderError(Code.RATE_LIMITED)
                    if 500 <= status < 600:
                        raise ProviderError(Code.PROVIDER_UNAVAILABLE)
                    if status != 200:
                        raise ProviderError(Code.INVALID_REQUEST)
                    if response.headers.get("content-encoding", "identity") != "identity":
                        raise ProviderError(Code.MALFORMED_RESPONSE)
                    data = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        data.extend(chunk)
                        if len(data) > self._max_bytes:
                            raise ProviderError(Code.MALFORMED_RESPONSE)
        except TimeoutError:
            raise ProviderError(Code.TIMEOUT) from None
        except httpx.TimeoutException:
            raise ProviderError(Code.TIMEOUT) from None
        except httpx.RequestError:
            raise ProviderError(Code.NETWORK) from None
        try:
            info = _SubscriptionInfo.model_validate_json(data)
        except (ValueError, ValidationError):
            raise ProviderError(Code.MALFORMED_RESPONSE) from None
        return str(info.id)

    async def find_account(self, username: str) -> ProviderAccountSnapshot | None:
        if not re.fullmatch(r"[a-z0-9_]{3,32}", username):
            raise ProviderError(Code.INVALID_REQUEST)
        try:
            user = await self._read(f"/api/user/by-username/{username}", _User)
        except ProviderError as error:
            if error.code == Code.NOT_FOUND:
                return None
            raise
        if user.username != username:
            raise ProviderError(Code.MALFORMED_RESPONSE)
        return self._snapshot(user, str(user.id))

    async def _write(
        self,
        method: str,
        path: str,
        payload: dict[str, object] | None,
        expected: int,
        *,
        capability: str,
        group: str | None = None,
    ) -> _User | None:
        try:
            result = await self._send(method, path, payload, expected)
        except ProviderError as error:
            self._evidence(capability, error, group)
            raise
        self._evidence(capability, None, group)
        return result

    def _evidence(
        self, capability: str, error: ProviderError | None, group: str | None = None
    ) -> None:
        """Keep the latest outcome per capability (and create group) that proves something."""
        evidence = write_evidence(error)
        if evidence is None:
            return
        self.write_events = [
            event for event in self.write_events if (event[0], event[3]) != (capability, group)
        ]
        self.write_events.append((capability, *evidence, group))

    async def _send(
        self, method: str, path: str, payload: dict[str, object] | None, expected: int
    ) -> _User | None:
        raw = self._credential()
        try:
            async with asyncio.timeout(20), self._client(WRITE_TIMEOUT) as client:
                async with client.stream(
                    method,
                    self._origin + path,
                    json=payload,
                    timeout=WRITE_TIMEOUT,
                    headers={
                        "X-Api-Key": raw,
                        "Accept": "application/json",
                        "Accept-Encoding": "identity",
                    },
                ) as response:
                    status = response.status_code
                    if status == 401:
                        raise ProviderError(Code.AUTH_CONFIGURATION)
                    if status == 403:
                        raise ProviderError(Code.PERMISSION_DENIED)
                    if status == 404:
                        raise ProviderError(Code.NOT_FOUND)
                    if status == 409:
                        raise ProviderError(Code.CONFLICT)
                    if status in (400, 422):
                        # The panel itself refused this request; nothing was applied.
                        raise ProviderError(Code.INVALID_REQUEST, reason="panel")
                    if status != expected:
                        raise ProviderError(Code.UNCERTAIN_MUTATION)
                    if expected == 204:
                        return None
                    if response.headers.get("content-encoding", "identity") != "identity":
                        raise ProviderError(Code.UNCERTAIN_MUTATION)
                    data = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        data.extend(chunk)
                        if len(data) > self._max_bytes:
                            raise ProviderError(Code.UNCERTAIN_MUTATION)
                    try:
                        return _User.model_validate_json(data)
                    except ValueError:
                        # The write may have been applied: uncertain, and reconciled by reading.
                        raise ProviderError(
                            Code.UNCERTAIN_MUTATION, reason="response_schema"
                        ) from None
        except (TimeoutError, httpx.RequestError, ValueError):
            raise ProviderError(Code.UNCERTAIN_MUTATION) from None

    async def create_account(
        self,
        *,
        username: str,
        group_id: str,
        traffic_bytes: int,
        duration_seconds: int,
        ownership_marker: str,
    ) -> ProviderAccountSnapshot:
        self._identity(group_id)
        if (
            not re.fullmatch(r"[a-z0-9_]{3,32}", username)
            or type(traffic_bytes) is not int
            or not 0 < traffic_bytes <= 2**63 - 1
            or type(duration_seconds) is not int
            or not 0 < duration_seconds <= 2**31 - 1
            or not re.fullmatch(r"flexvpn:[0-9a-f-]{36}", ownership_marker)
        ):
            raise ProviderError(Code.INVALID_REQUEST)
        user = await self._write(
            "POST",
            "/api/user",
            {
                "username": username,
                "status": "on_hold",
                "group_ids": [int(group_id)],
                "data_limit": traffic_bytes,
                "data_limit_reset_strategy": "no_reset",
                "on_hold_expire_duration": duration_seconds,
                "on_hold_timeout": None,
                "expire": None,
                "note": ownership_marker,
                "auto_delete_in_days": -1,
                "hwid_limit": 0,
            },
            201,
            capability="create",
            group=group_id,
        )
        assert user is not None
        try:
            return self._snapshot(user, str(user.id))
        except ProviderError:
            error = ProviderError(Code.UNCERTAIN_MUTATION, reason="response_schema")
            self._evidence("create", error, group_id)
            raise error from None

    async def set_disabled(self, external_id: str, *, disabled: bool) -> None:
        self._identity(external_id)
        if type(disabled) is not bool:
            raise ProviderError(Code.INVALID_REQUEST)
        await self._write(
            "PUT",
            f"/api/user/by-id/{external_id}/disabled",
            {"disabled": disabled},
            200,
            capability="disable",
        )

    async def renew_account(
        self,
        external_id: str,
        *,
        limit_bytes: int,
        state: Literal["active", "on_hold", "disabled"],
        expires_at: datetime | None,
        duration_seconds: int | None,
    ) -> None:
        self._identity(external_id)
        if (
            type(limit_bytes) is not int
            or not 0 < limit_bytes <= 2**63 - 1
            or state not in ("active", "on_hold", "disabled")
            or (state == "active") != (expires_at is not None)
            or (expires_at is not None and expires_at.tzinfo is None)
            or (state == "on_hold") != (duration_seconds is not None)
            or (
                duration_seconds is not None
                and (type(duration_seconds) is not int or not 0 < duration_seconds <= 2**31 - 1)
            )
        ):
            raise ProviderError(Code.INVALID_REQUEST)
        payload: dict[str, object] = {
            "data_limit": limit_bytes,
            "data_limit_reset_strategy": "no_reset",
            "status": state,
            "expire": expires_at.astimezone(UTC).isoformat() if expires_at else 0,
            "on_hold_timeout": 0,
        }
        if duration_seconds is not None:
            payload["on_hold_expire_duration"] = duration_seconds
        await self._write(
            "PUT", f"/api/user/by-id/{external_id}", payload, 200, capability="modify"
        )

    async def stage_disabled_renewal_activation(
        self, external_id: str, *, remaining_bytes: int, duration_seconds: int
    ) -> None:
        """Only the domain's authorized disabled + pending-renewal flow may use this."""
        self._identity(external_id)
        if (
            type(remaining_bytes) is not int
            or not 0 < remaining_bytes <= 2**63 - 1
            or type(duration_seconds) is not int
            or not 0 < duration_seconds <= 2**31 - 1
        ):
            raise ProviderError(Code.INVALID_REQUEST)
        await self._write(
            "PUT",
            f"/api/user/by-id/{external_id}",
            {
                "next_plan": {
                    "user_template_id": None,
                    "data_limit": remaining_bytes,
                    "expire": duration_seconds,
                    "add_remaining_traffic": False,
                }
            },
            200,
            capability="next_plan",
        )

    async def activate_disabled_renewal(self, external_id: str) -> None:
        """One attempt only; a lost response requires read-back, never automatic retry."""
        self._identity(external_id)
        await self._write(
            "POST",
            f"/api/user/by-id/{external_id}/active_next",
            None,
            200,
            capability="activate_next",
        )

    async def revoke_subscription(self, external_id: str) -> ProviderAccountSnapshot:
        """One attempt only. v5.4.1 sets sub_revoked_at and regenerates proxy credentials;
        a lost response is reconciled by credential read-back, never by a second call."""
        self._identity(external_id)
        user = await self._write(
            "POST",
            f"/api/user/by-id/{external_id}/revoke_sub",
            None,
            200,
            capability="revoke_sub",
        )
        assert user is not None
        try:
            return self._snapshot(user, external_id)
        except ProviderError as error:
            if error.code == Code.MALFORMED_RESPONSE:
                self._evidence(
                    "revoke_sub", ProviderError(Code.UNCERTAIN_MUTATION, reason="response_schema")
                )
            raise

    async def delete_account(self, external_id: str) -> None:
        self._identity(external_id)
        await self._write(
            "DELETE", f"/api/user/by-id/{external_id}", None, 204, capability="delete"
        )
