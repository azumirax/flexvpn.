"""Synthetic fixtures from the exact v5.4.1 source contract, no panel access."""

import asyncio
from datetime import UTC, datetime

import httpx
import pytest
from pydantic import SecretStr

from flexvpn.providers.base import ProviderError
from flexvpn.providers.base import ProviderErrorCode as Code
from flexvpn.providers.pasarguard import PasarGuardAdapter

KEY = "pg_key_00000000-0000-4000-8000-000000000000"
LINK = "https://sub.example.test/sub/synthetic-access"
USER = dict(
    id=12,
    username="synthetic",
    group_ids=[7],
    status="on_hold",
    used_traffic=300,
    lifetime_used_traffic=500,
    data_limit=1000,
    data_limit_reset_strategy="no_reset",
    expire=None,
    created_at="2026-01-01T00:00:00Z",
    online_at=None,
    on_hold_expire_duration=86400,
    on_hold_timeout=None,
    subscription_url=LINK,
)


def adapter(handler, **kwargs):
    return PasarGuardAdapter(
        "https://panel.example.test",
        "secret://provider/test",
        lambda ref: SecretStr(KEY),
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def read(payload):
    return asyncio.run(
        adapter(lambda request: httpx.Response(200, json=payload)).read_account("12")
    )


def test_verified_account_read_and_secret_projection():
    requests = []

    def handler(request):
        requests.append(request)
        assert request.headers["X-Api-Key"] == KEY
        assert request.url.path == "/api/user/by-id/12"
        assert request.method == "GET"
        assert request.extensions["timeout"]["connect"] == 3
        return httpx.Response(200, json={**USER, "proxy_settings": {"secret": KEY}})

    snapshot = asyncio.run(adapter(handler).read_account("12"))
    assert snapshot.external_id == "12"
    assert snapshot.usage.remaining_bytes == 700
    assert snapshot.usage.used_bytes == 300
    assert snapshot.usage.lifetime_used_bytes == 500
    assert snapshot.connection.first_connected_at is None
    assert snapshot.connection.latest_traffic_at is None
    assert snapshot.subscription.url.get_secret_value() == LINK
    assert LINK not in repr(snapshot) and KEY not in repr(snapshot)
    assert len(requests) == 1


@pytest.mark.parametrize(
    "limit,used,expected", [(None, 300, None), (0, 300, None), (100, 300, 0), (1000, 300, 700)]
)
def test_traffic_normalization(limit, used, expected):
    assert (
        read({**USER, "data_limit": limit, "used_traffic": used}).usage.remaining_bytes == expected
    )


def test_time_and_actual_activity_are_not_first_session():
    snap = read(
        {**USER, "expire": "2026-02-01T03:30:00+03:30", "online_at": "2026-01-02T00:00:00Z"}
    )
    assert snap.expires_at == datetime(2026, 2, 1, tzinfo=UTC)
    assert snap.connection.latest_traffic_at == datetime(2026, 1, 2, tzinfo=UTC)
    assert snap.connection.first_connected_at is None
    assert read({**USER, "expire": 1769904000}).expires_at == snap.expires_at
    # Active can result from on-hold timeout; never manufacture use.
    assert read({**USER, "status": "active"}).connection.latest_traffic_at is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", 13),
        ("id", "12"),
        ("status", "future_state"),
        ("used_traffic", True),
        ("used_traffic", 1.2),
        ("used_traffic", -1),
        ("data_limit", "1000"),
        ("lifetime_used_traffic", 0),
        ("expire", "2026-01-01"),
        ("expire", False),
        ("online_at", "2030-01-01T00:00:00Z"),
        ("created_at", "bad"),
        ("subscription_url", "http://sub.test/token"),
        ("subscription_url", "//untrusted.test/token"),
        ("subscription_url", "/\\untrusted.test/token"),
        ("subscription_url", "/\n/token"),
        ("subscription_url", "token"),
        ("subscription_url", ""),
    ],
)
def test_invalid_provider_fields_fail_closed(field, value):
    with pytest.raises(ProviderError) as error:
        read({**USER, field: value})
    assert error.value.code == Code.MALFORMED_RESPONSE
    assert KEY not in str(error.value) and LINK not in str(error.value)


def test_root_relative_subscription_uses_verified_panel_origin():
    snapshot = read({**USER, "subscription_url": "/sub/synthetic-token"})
    assert snapshot.subscription.url.get_secret_value() == (
        "https://panel.example.test/sub/synthetic-token"
    )
    assert "synthetic-token" not in repr(snapshot)


def test_missing_field_and_malformed_json():
    payload = {k: v for k, v in USER.items() if k != "used_traffic"}
    with pytest.raises(ProviderError, match="malformed_response"):
        read(payload)
    with pytest.raises(ProviderError, match="malformed_response"):
        asyncio.run(adapter(lambda r: httpx.Response(200, content=KEY)).read_account("12"))


@pytest.mark.parametrize(
    "status,code,count",
    [
        (401, Code.AUTH_CONFIGURATION, 1),
        # Issue #83: a missing API-key scope is distinct from a rejected key; neither retries.
        (403, Code.PERMISSION_DENIED, 1),
        (404, Code.NOT_FOUND, 1),
        (409, Code.CONFLICT, 1),
        (422, Code.INVALID_REQUEST, 1),
        (302, Code.INVALID_REQUEST, 1),
        (429, Code.RATE_LIMITED, 3),
        (503, Code.PROVIDER_UNAVAILABLE, 3),
    ],
)
def test_errors_redaction_and_bounded_retries(status, code, count, monkeypatch):
    calls = []

    async def no_sleep(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", no_sleep)

    def handler(request):
        calls.append(request)
        return httpx.Response(
            status, text=KEY, headers={"Location": "https://elsewhere.test/" + KEY}
        )

    with pytest.raises(ProviderError) as error:
        asyncio.run(adapter(handler).read_account("12"))
    assert error.value.code == code
    assert len(calls) == count
    assert str(error.value) == code.value


@pytest.mark.parametrize(
    "exception,code", [(httpx.ReadTimeout, Code.TIMEOUT), (httpx.ConnectError, Code.NETWORK)]
)
def test_transport_failures(exception, code, monkeypatch):
    calls = []

    async def no_sleep(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", no_sleep)

    def handler(request):
        calls.append(request)
        raise exception(KEY, request=request)

    with pytest.raises(ProviderError) as error:
        asyncio.run(adapter(handler).health())
    assert error.value.code == code and len(calls) == 3
    assert KEY not in str(error.value)


def test_retry_recovers(monkeypatch):
    calls = []

    async def no_sleep(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", no_sleep)

    def handler(request):
        calls.append(request)
        return httpx.Response(503) if len(calls) == 1 else httpx.Response(200, json=USER)

    assert asyncio.run(adapter(handler).read_account("12")).external_id == "12"
    assert len(calls) == 2


def test_bounded_response():
    with pytest.raises(ProviderError, match="malformed_response"):
        asyncio.run(
            adapter(
                lambda r: httpx.Response(200, content=b"x" * 2048), max_response_bytes=1024
            ).health()
        )


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://panel.test",
        "https://key@panel.test",
        "https://panel.test/api",
        "https://panel.test?token=secret",
        "https://panel.test/#fragment",
        "https://panel.test\\@other.test",
        "https://panel.test:invalid",
    ],
)
def test_safe_origin(endpoint):
    with pytest.raises(ProviderError, match="auth_configuration"):
        PasarGuardAdapter(endpoint, "secret://test", lambda ref: SecretStr(KEY))


@pytest.mark.parametrize("identity", ["name", "12/../other", "012", "0", "-1", "1?x=1"])
def test_no_untrusted_path(identity):
    def forbidden(request):
        pytest.fail("No request allowed")

    with pytest.raises(ProviderError, match="invalid_request"):
        asyncio.run(adapter(forbidden).read_account(identity))


def test_health_groups_and_mutations():
    def handler(request):
        if request.url.path == "/api/system/resources":
            return httpx.Response(200, json={"version": "5.4.1", "uptime_seconds": 42})
        assert request.url.path == "/api/groups"
        assert dict(request.url.params) == {"offset": "3", "limit": "2"}
        return httpx.Response(
            200, json={"groups": [{"id": 7, "name": "synthetic", "is_disabled": True}], "total": 4}
        )

    client = adapter(handler)
    assert asyncio.run(client.health()).uptime_seconds == 42
    page = asyncio.run(client.list_groups(offset=3, limit=2))
    assert page.total == 4 and page.offset == 3 and page.groups[0].enabled is False
    for operation in ("create", "renew", "disable", "delete", "rotate", "reset"):
        with pytest.raises(ProviderError, match="unsupported"):
            asyncio.run(client.mutate(operation))


def test_resolver_error_is_sanitized():
    def resolve(ref):
        raise RuntimeError(KEY)

    client = PasarGuardAdapter("https://panel.example.test", "secret://test", resolve)
    with pytest.raises(ProviderError, match="auth_configuration") as exc:
        asyncio.run(client.health())
    assert KEY not in str(exc.value)


@pytest.mark.parametrize(
    "endpoint",
    ["https://localhost", "https://127.0.0.1", "https://169.254.169.254", "https://[::1]"],
)
def test_local_metadata_and_loopback_hosts_rejected(endpoint):
    with pytest.raises(ProviderError, match="auth_configuration"):
        PasarGuardAdapter(endpoint, "secret://test", lambda ref: SecretStr(KEY))


def test_other_version_is_metadata_and_malformed_groups_rejected():
    # Issue #83: a different reported version never refuses the read itself.
    health = asyncio.run(
        adapter(
            lambda r: httpx.Response(200, json={"version": "5.5.0", "uptime_seconds": 1})
        ).health()
    )
    assert health.version == "5.5.0"
    with pytest.raises(ProviderError, match="malformed_response"):
        asyncio.run(
            adapter(
                lambda r: httpx.Response(
                    200,
                    json={"groups": [{"id": 1, "name": "x", "is_disabled": "false"}], "total": 1},
                )
            ).list_groups()
        )
