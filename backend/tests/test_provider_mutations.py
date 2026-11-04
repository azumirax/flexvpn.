import asyncio
import json
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from test_pasarguard import USER, adapter

from flexvpn.providers.base import ProviderError

SYSTEM = "/api/system/resources"


def writer(handler, **kwargs):
    """A v5.4.1 panel: every write first re-reads the version (Issue #83 write gate)."""

    def serve(request):
        if request.method == "GET" and request.url.path == SYSTEM:
            return httpx.Response(200, json={"version": "5.4.1", "uptime_seconds": 42})
        return handler(request)

    return adapter(serve, **kwargs)


@pytest.mark.parametrize(
    "status,code",
    [
        (400, "invalid_request"),
        (401, "auth_configuration"),
        (403, "permission_denied"),
        (404, "not_found"),
        (409, "conflict"),
        (422, "invalid_request"),
        (429, "uncertain_mutation"),
        (500, "uncertain_mutation"),
        (302, "uncertain_mutation"),
    ],
)
def test_writes_never_retry_or_disclose_provider_errors(status, code):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(status, text="private upstream error")

    with pytest.raises(ProviderError, match=code) as error:
        asyncio.run(writer(handler).set_disabled("12", disabled=True))
    assert len(requests) == 1
    assert "private" not in str(error.value)


@pytest.mark.parametrize("failure", ["timeout", "network", "malformed", "oversized"])
def test_ambiguous_write_requires_reconciliation(failure):
    requests = []

    def handler(request):
        requests.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("secret")
        if failure == "network":
            raise httpx.ReadError("secret")
        return httpx.Response(200, content=b"x" * (2048 if failure == "oversized" else 1))

    with pytest.raises(ProviderError, match="uncertain_mutation"):
        asyncio.run(writer(handler, max_response_bytes=1024).set_disabled("12", disabled=True))
    assert len(requests) == 1


def test_exact_create_request_seconds_no_reset_and_ownership():
    marker = f"flexvpn:{uuid4()}"

    def handler(request):
        assert request.method == "POST" and request.url.path == "/api/user"
        body = json.loads(request.content)
        assert body["group_ids"] == [7] and body["status"] == "on_hold"
        assert body["on_hold_expire_duration"] == 3600
        assert body["on_hold_timeout"] is None and body["expire"] is None
        assert body["note"] == marker and body["data_limit_reset_strategy"] == "no_reset"
        return httpx.Response(201, json={**USER, "username": body["username"], "note": marker})

    snapshot = asyncio.run(
        writer(handler).create_account(
            username="fx_test",
            group_id="7",
            traffic_bytes=1000,
            duration_seconds=3600,
            ownership_marker=marker,
        )
    )
    assert snapshot.external_id == "12" and snapshot.ownership_marker == marker
    assert marker not in repr(snapshot)


def test_group_detail_identity_and_disabled():
    result = asyncio.run(
        adapter(
            lambda r: httpx.Response(200, json={"id": 7, "name": "Test", "is_disabled": True})
        ).read_group("7")
    )
    assert not result.enabled
    with pytest.raises(ProviderError, match="malformed_response"):
        asyncio.run(
            adapter(
                lambda r: httpx.Response(200, json={"id": 8, "name": "Test", "is_disabled": False})
            ).read_group("7")
        )


def test_lookup_missing_and_conflicting_username():
    assert asyncio.run(adapter(lambda r: httpx.Response(404)).find_account("fx_test")) is None
    with pytest.raises(ProviderError, match="malformed_response"):
        asyncio.run(adapter(lambda r: httpx.Response(200, json=USER)).find_account("fx_test"))


@pytest.mark.parametrize("identity", ["0", "01", "7/other", "-1", "hello"])
def test_mutations_reject_invalid_ids_without_network(identity):
    def forbidden(r):
        pytest.fail("No external request allowed")

    with pytest.raises(ProviderError, match="invalid_request"):
        asyncio.run(adapter(forbidden).delete_account(identity))


def test_exact_by_id_transitions_terms_and_cleanup():
    requests = []

    def handler(request):
        requests.append(
            (
                request.method,
                request.url.path,
                json.loads(request.content) if request.content else None,
            )
        )
        return httpx.Response(204) if request.method == "DELETE" else httpx.Response(200, json=USER)

    client = writer(handler)
    asyncio.run(client.set_disabled("12", disabled=False))
    asyncio.run(client.set_on_hold_for_test("12", duration_seconds=3600))
    when = datetime(2027, 1, 1, tzinfo=UTC)
    asyncio.run(client.update_terms("12", limit_bytes=1000, expires_at=when))
    asyncio.run(client.delete_account("12"))
    assert requests[0] == ("PUT", "/api/user/by-id/12/disabled", {"disabled": False})
    assert requests[1][2]["on_hold_timeout"] == 0
    assert requests[2][2]["expire"] == when.isoformat()
    assert requests[3][:2] == ("DELETE", "/api/user/by-id/12")
