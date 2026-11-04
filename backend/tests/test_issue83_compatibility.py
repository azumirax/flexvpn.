"""Issue #83: PasarGuard compatibility without a version lock; sensitive writes stay gated.

Synthetic transports only (see pasarguard_contract_fixtures.py for the upstream source tags);
no live panel, no write test against any real panel.
"""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest
from pasarguard_contract_fixtures import UPSTREAM, group, groups, resources
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_live_provisioning import Panel, details, prepared  # noqa: F401
from test_orders_wallet import data  # noqa: F401
from test_paid_checkout import configured, count, fund  # noqa: F401
from test_pasarguard import KEY, LINK, USER
from test_test_offers import foundation  # noqa: F401

from flexvpn import (
    ops,
    paid_checkout,
    paid_fulfillment,
    provider_compatibility,
    provider_config,
    provider_cutover,
    subscriptions,
)
from flexvpn import provisioning as p
from flexvpn.models import (
    AdminAuditLog,
    JournalEntry,
    OrderSettlement,
    OutboxEvent,
    PaidFulfillment,
    PaymentAttempt,
    ProviderBinding,
    ProviderCapabilityResult,
    ProviderCompatibility,
    ProviderConnection,
    ProviderGroup,
    ProviderOperation,
    ServiceOrder,
    WalletHold,
)
from flexvpn.providers import pasarguard
from flexvpn.providers.base import ProviderError
from flexvpn.providers.base import ProviderErrorCode as Code
from flexvpn.providers.compatibility import (
    READ_CAPABILITIES,
    WRITE_CAPABILITIES,
    check_write,
    normalize_version,
    public_code,
    read_status,
    write_trusted,
)
from flexvpn.providers.pasarguard import PasarGuardAdapter, retry_after_seconds

ORIGIN = "https://panel.example.test"


def adapter(handler, **kwargs):
    return PasarGuardAdapter(
        ORIGIN,
        "secret://provider/test",
        lambda ref: SecretStr(KEY),
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


@pytest.fixture
def no_sleep(monkeypatch):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    return slept


# ------------------------------------------------------------------ policy (pure)


def test_version_normalization_and_write_registry():
    assert normalize_version("5.4.1") == normalize_version("v5.4.1") == "5.4.1"
    for raw in ("5.4.1-beta", "5.4", "05.4.1", "5.4.1 ", "dev", "", None):
        assert normalize_version(raw) is None
    for capability in WRITE_CAPABILITIES:
        assert write_trusted("5.4.1", capability) and write_trusted("v5.4.1", capability)
        for other in ("5.5.0", "5.5.1", "5.6.0", "5.4.2", "5.4.1-rc1", "6.0.0", None):
            assert not write_trusted(other, capability), (other, capability)
    assert not write_trusted("5.4.1", "reset_usage")  # never an unlisted capability
    with pytest.raises(ProviderError) as error:
        check_write("5.6.0", "create")
    assert error.value.code == Code.WRITE_UNVERIFIED and error.value.observed_version == "5.6.0"
    with pytest.raises(ProviderError, match="write_unverified"):
        check_write("5.4.1")  # no capability named is never a pass


def test_public_codes_are_specific_and_transient_is_never_incompatible():
    assert public_code(Code.PERMISSION_DENIED) == "missing_scope"
    assert public_code(Code.MALFORMED_RESPONSE) == "schema_incompatible"
    assert public_code(Code.RATE_LIMITED) == "rate_limited"
    assert public_code(Code.WRITE_UNVERIFIED) == "unknown_write_capability"
    for code in (Code.TIMEOUT, Code.NETWORK, Code.PROVIDER_UNAVAILABLE):
        assert public_code(code) == "panel_unreachable"
        assert read_status(public_code(code)) == "unavailable"
    assert read_status("rate_limited") == "unavailable"
    assert read_status("schema_incompatible") == "incompatible"
    assert read_status("missing_scope") == read_status("auth_configuration") == "permission_denied"


# ------------------------------------------------------------------ adapter reads


@pytest.mark.parametrize("version", [*UPSTREAM, "v5.6.0", "5.7.0", "5.7.0-beta.1"])
def test_upstream_read_contract_is_accepted_whatever_the_version(version):
    def handler(request):
        path = request.url.path
        if path == "/api/system/resources":
            return httpx.Response(200, json=resources(version))
        if path == "/api/groups":
            return httpx.Response(200, json=groups(9, 10))
        if path == "/api/group/9":
            return httpx.Response(200, json=group(9))
        if path == "/api/user/by-id/12":
            return httpx.Response(200, json={**USER, "admin": None, "group_names": None})
        pytest.fail(path)

    client = adapter(handler)
    health = asyncio.run(client.health())
    assert health.version == version and client.observed_version == version
    page = asyncio.run(client.list_groups())
    assert [g.external_id for g in page.groups] == ["9", "10"] and page.total == 2
    assert asyncio.run(client.read_group("9")).enabled
    assert asyncio.run(client.read_account("12")).external_id == "12"


@pytest.mark.parametrize(
    "path,payload",
    [
        ("/api/system/resources", {"version": 541, "uptime_seconds": 1}),
        ("/api/system/resources", {"version": "5.6.0"}),
        ("/api/system/resources", {"version": "5.6.0 dev", "uptime_seconds": 1}),
        ("/api/system/resources", {"version": "x" * 65, "uptime_seconds": 1}),
        ("/api/system/resources", {"version": "5.6.0\n", "uptime_seconds": 1}),
        ("/api/system/resources", {"version": "5.6.0", "uptime_seconds": -1}),
        ("/api/groups", {"groups": [{"id": "9", "name": "g", "is_disabled": False}], "total": 1}),
        ("/api/groups", {"groups": [group(9), group(9)], "total": 2}),
        ("/api/groups", {"groups": [group(9)], "total": 0}),
        ("/api/groups", {"groups": [group(9)]}),
        ("/api/groups", {"items": [group(9)], "total": 1}),
        ("/api/groups", {"groups": [{"id": 9, "name": "g"}], "total": 1}),
    ],
)
def test_incompatible_read_schema_fails_closed(path, payload):
    client = adapter(lambda request: httpx.Response(200, json=payload))
    with pytest.raises(ProviderError) as error:
        asyncio.run(client.health() if path.endswith("resources") else client.list_groups())
    assert error.value.code == Code.MALFORMED_RESPONSE
    assert client.observed_version is None


def test_group_page_larger_than_requested_is_rejected():
    client = adapter(lambda request: httpx.Response(200, json=groups(1, 2, 3)))
    with pytest.raises(ProviderError, match="malformed_response"):
        asyncio.run(client.list_groups(limit=2))


def test_retry_after_parsing():
    now = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)
    assert retry_after_seconds("7", now) == 7.0
    assert retry_after_seconds(format_datetime(now + timedelta(seconds=90), usegmt=True), now) == 90
    assert retry_after_seconds(format_datetime(now - timedelta(seconds=9), usegmt=True), now) == 0
    for bad in (None, "", "-1", "1.5", "soon", "9" * 11):
        assert retry_after_seconds(bad, now) is None


def test_short_retry_after_is_honored_then_retried(no_sleep):
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(200, json=resources("5.6.0"))

    assert asyncio.run(adapter(handler).health()).version == "5.6.0"
    assert len(calls) == 2 and no_sleep == [2.0]


@pytest.mark.parametrize("header", ["120", "date"])
def test_long_retry_after_stops_without_hammering(no_sleep, header):
    calls = []
    value = (
        header
        if header != "date"
        else format_datetime(datetime.now(UTC) + timedelta(minutes=10), usegmt=True)
    )

    def handler(request):
        calls.append(request)
        return httpx.Response(429, headers={"Retry-After": value})

    with pytest.raises(ProviderError) as error:
        asyncio.run(adapter(handler).health())
    assert error.value.code == Code.RATE_LIMITED and len(calls) == 1 and no_sleep == []
    assert error.value.retry_after is not None and error.value.retry_after >= 100


def test_429_without_retry_after_uses_bounded_jittered_backoff(no_sleep):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429)

    with pytest.raises(ProviderError) as error:
        asyncio.run(adapter(handler).list_groups())
    assert error.value.code == Code.RATE_LIMITED and error.value.retry_after is None
    assert len(calls) == 3 and len(no_sleep) == 2
    assert 0.25 <= no_sleep[0] <= 0.375 and 0.5 <= no_sleep[1] <= 0.75


@pytest.mark.parametrize(
    "status,code,calls",
    [
        (401, Code.AUTH_CONFIGURATION, 1),
        (403, Code.PERMISSION_DENIED, 1),
        (404, Code.NOT_FOUND, 1),
        (502, Code.PROVIDER_UNAVAILABLE, 3),
    ],
)
def test_status_classification_never_retries_rejected_keys(no_sleep, status, code, calls):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(status, text=KEY)

    with pytest.raises(ProviderError) as error:
        asyncio.run(adapter(handler).list_groups())
    assert error.value.code == code and len(seen) == calls and KEY not in str(error.value)


@pytest.mark.parametrize(
    "exception,code",
    [
        (httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED]"), Code.NETWORK),
        (httpx.ConnectError("Name or service not known"), Code.NETWORK),
        (httpx.ReadTimeout("slow"), Code.TIMEOUT),
    ],
)
def test_tls_dns_and_timeout_are_unavailable_not_incompatible(no_sleep, exception, code):
    def handler(request):
        raise exception

    with pytest.raises(ProviderError) as error:
        asyncio.run(adapter(handler).health())
    assert error.value.code == code
    assert read_status(public_code(error.value.code)) == "unavailable"


# ------------------------------------------------------------------ adapter write gate

WRITES = {
    "create": lambda a: a.create_account(
        username="abcdefgh",
        group_id="9",
        traffic_bytes=10,
        duration_seconds=60,
        ownership_marker="flexvpn:00000000-0000-4000-8000-000000000000",
    ),
    "disable": lambda a: a.set_disabled("12", disabled=True),
    "modify_terms": lambda a: a.update_terms(
        "12", limit_bytes=10, expires_at=datetime(2030, 1, 1, tzinfo=UTC)
    ),
    "modify_hold": lambda a: a.set_on_hold_for_test("12", duration_seconds=60),
    "modify_renew": lambda a: a.renew_account(
        "12", limit_bytes=10, state="on_hold", expires_at=None, duration_seconds=60
    ),
    "next_plan": lambda a: a.stage_disabled_renewal_activation(
        "12", remaining_bytes=10, duration_seconds=60
    ),
    "activate_next": lambda a: a.activate_disabled_renewal("12"),
    "revoke_sub": lambda a: a.revoke_subscription("12"),
    "delete": lambda a: a.delete_account("12"),
}


def versioned(version, writes, *, system_status=200):
    def handler(request):
        if request.url.path == "/api/system/resources":
            if system_status != 200:
                return httpx.Response(system_status)
            return httpx.Response(200, json=resources(version))
        writes.append((request.method, request.url.path))
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(201 if request.url.path == "/api/user" else 200, json=USER)

    return handler


@pytest.mark.parametrize("write", WRITES)
@pytest.mark.parametrize("version", ["5.5.1", "5.6.0", "5.4.2", "5.4.1-rc1", "dev"])
def test_no_write_request_for_an_unverified_version(write, version):
    writes = []
    with pytest.raises(ProviderError) as error:
        asyncio.run(WRITES[write](adapter(versioned(version, writes))))
    assert error.value.code == Code.WRITE_UNVERIFIED and writes == []


@pytest.mark.parametrize("version", ["5.4.1", "v5.4.1"])
def test_verified_version_sends_exactly_one_write(version):
    writes = []
    asyncio.run(WRITES["create"](adapter(versioned(version, writes))))
    assert writes == [("POST", "/api/user")]


@pytest.mark.parametrize("status", [401, 403, 404, 503])
def test_unknown_version_without_system_read_never_writes(no_sleep, status):
    writes = []
    with pytest.raises(ProviderError) as error:
        asyncio.run(WRITES["revoke_sub"](adapter(versioned("5.4.1", writes, system_status=status))))
    assert error.value.code == Code.WRITE_UNVERIFIED and writes == []
    assert error.value.reason is not None


def test_version_is_reused_briefly_then_rechecked(monkeypatch):
    requests = []
    current = {"version": "5.4.1"}

    def handler(request):
        requests.append(request.url.path)
        if request.url.path == "/api/system/resources":
            return httpx.Response(200, json=resources(current["version"]))
        return httpx.Response(200, json=USER)

    client = adapter(handler)
    asyncio.run(client.set_disabled("12", disabled=True))
    asyncio.run(client.set_disabled("12", disabled=False))
    assert requests.count("/api/system/resources") == 1
    # The panel is upgraded mid-operation: once the observation is older than the TTL the
    # write precondition reads the version again and refuses.
    monkeypatch.setattr(pasarguard, "WRITE_VERSION_TTL", -1.0)
    current["version"] = "5.6.0"
    with pytest.raises(ProviderError, match="write_unverified"):
        asyncio.run(client.set_disabled("12", disabled=True))
    assert requests.count("/api/user/by-id/12/disabled") == 2


# ------------------------------------------------------------------ database: refresh and checks


def connection_id(engine):
    with Session(engine) as s:
        return s.scalar(select(ProviderConnection.id).where(ProviderConnection.new_services))


def view(engine, cid):
    with Session(engine) as s:
        return provider_compatibility.view(s, s.get(ProviderConnection, cid))


def reads(result):
    return {item["capability"]: (item["status"], item["error_code"]) for item in result["reads"]}


def refresh(engine, owner, cid, factory):
    with Session(engine) as s, s.begin():
        return asyncio.run(p.refresh_groups(s, owner, cid, factory))


def test_new_version_refreshes_groups_and_is_recorded_as_metadata(engine, phase2_owner, prepared):  # noqa: F811
    panel, *_ = prepared
    cid = connection_id(engine)
    panel.version = "5.6.0"
    refresh(engine, phase2_owner.principal, cid, panel.factory)
    result = view(engine, cid)
    assert result["observed_version"] == "5.6.0" and result["previous_version"] == "5.4.1"
    assert result["version_changed_at"] is not None and result["read_contract_reviewed"]
    assert reads(result)["system"] == reads(result)["groups"] == ("compatible", None)
    assert result["write_basis"] is None
    assert {w["status"] for w in result["writes"]} == {"not_tested"}
    assert {w["error_code"] for w in result["writes"]} == {"unknown_write_capability"}
    # Never sampled (no account, no check yet): shown as not tested, never as green.
    assert reads(result)["account"] == ("not_tested", None)
    with Session(engine) as s:
        assert s.scalar(select(ProviderGroup.enabled)) is True


def test_empty_group_list_still_records_a_successful_read(engine, phase2_owner, prepared):  # noqa: F811
    panel, *_ = prepared
    cid = connection_id(engine)
    original = panel.handle

    def empty(request):
        if request.url.path == "/api/groups":
            return httpx.Response(200, json={"groups": [], "total": 0})
        return original(request)

    panel.handle = empty
    refresh(engine, phase2_owner.principal, cid, panel.factory)
    result = view(engine, cid)
    groups_read = next(item for item in result["reads"] if item["capability"] == "groups")
    assert groups_read["status"] == "compatible" and groups_read["last_success_at"] is not None


def test_missing_system_scope_does_not_block_the_groups_read(engine, phase2_owner, prepared):  # noqa: F811
    panel, *_ = prepared
    cid = connection_id(engine)
    panel.status["/api/system/resources"] = 403
    refresh(engine, phase2_owner.principal, cid, panel.factory)
    result = reads(view(engine, cid))
    assert result["system"] == ("permission_denied", "missing_scope")
    assert result["groups"] == ("compatible", None)


@pytest.mark.parametrize(
    "failure,code,status",
    [
        (403, "missing_scope", "permission_denied"),
        ("malformed", "schema_incompatible", "incompatible"),
        ("pages", "schema_incompatible", "incompatible"),
    ],
)
def test_failed_refresh_keeps_the_snapshot_and_records_the_cause(
    engine,
    phase2_owner,
    prepared,  # noqa: F811
    failure,
    code,
    status,
):
    panel, *_ = prepared
    cid = connection_id(engine)
    with Session(engine) as s:
        before = s.scalar(select(ProviderGroup.verified_at))
    original = panel.handle
    calls = {"groups": 0}

    def broken(request):
        if request.url.path != "/api/groups":
            return original(request)
        calls["groups"] += 1
        if failure == 403:
            return httpx.Response(403)
        if failure == "malformed":
            return httpx.Response(200, json={"groups": [{"id": "x"}], "total": 1})
        # Page 1 says 3 groups, page 2 says 2: the list changed underneath; nothing commits.
        offset = int(request.url.params["offset"])
        return httpx.Response(200, json=groups(20 + offset, total=3 if offset == 0 else 2))

    panel.handle = broken
    with pytest.raises(ProviderError) as error:
        refresh(engine, phase2_owner.principal, cid, panel.factory)
    assert public_code(error.value.code) == code
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ProviderGroup)) == 1
        assert s.scalar(select(ProviderGroup.verified_at)) == before
        assert s.scalar(select(ProviderGroup.enabled)) is True
    result = view(engine, cid)
    groups_read = next(item for item in result["reads"] if item["capability"] == "groups")
    assert (groups_read["status"], groups_read["error_code"]) == (status, code)
    # The last success (the fixture's refresh) is kept apart from the failed attempt.
    assert groups_read["last_success_at"] is not None
    assert groups_read["last_success_at"] < groups_read["checked_at"]


def provision(engine, panel, op):
    asyncio.run(p.execute_operation(engine, op, panel.factory))
    assert details(engine, op)[0] == "succeeded"


def test_full_check_is_read_only_audited_and_serialized(engine, phase2_owner, prepared):  # noqa: F811
    panel, op, *_ = prepared
    provision(engine, panel, op)
    cid = connection_id(engine)
    posts, writes = panel.posts, panel.writes
    panel.requests.clear()
    stored = asyncio.run(
        provider_compatibility.run_check(
            engine,
            cid,
            panel.factory,
            trigger="manual",
            actor_admin_id=phase2_owner.principal.admin_id,
        )
    )
    assert stored
    assert {method for method, _ in panel.requests} == {"GET"}
    assert len(panel.requests) == 5
    assert (panel.posts, panel.writes) == (posts, writes)
    result = view(engine, cid)
    assert all(status == ("compatible", None) for status in reads(result).values())
    assert {w["status"] for w in result["writes"]} == {"compatible"}
    assert result["completed_at"] == result["checked_at"]
    assert result["next_check_at"] >= result["checked_at"] + provider_compatibility.CHECK_TTL
    with Session(engine) as s:
        assert s.scalar(
            select(func.count())
            .select_from(AdminAuditLog)
            .where(AdminAuditLog.action == "provider.compatibility_checked")
        )
    with pytest.raises(provider_compatibility.CheckTooSoon):
        asyncio.run(provider_compatibility.run_check(engine, cid, panel.factory, trigger="manual"))
    assert len(panel.requests) == 5
    text = json.dumps(result, default=str)
    assert KEY not in text and LINK not in text and "secret://" not in text
    with Session(engine) as s:
        username = s.scalar(select(ProviderBinding.username))
    assert username not in text


def test_rate_limited_check_stops_and_backs_off(engine, prepared, no_sleep):  # noqa: F811
    panel, *_ = prepared
    cid = connection_id(engine)
    original = panel.handle

    def limited(request):
        if request.url.path == "/api/system/resources":
            panel.requests.append(("GET", request.url.path))
            return httpx.Response(429, headers={"Retry-After": "900"})
        return original(request)

    panel.handle = limited
    panel.requests.clear()
    before = datetime.now(UTC)
    asyncio.run(provider_compatibility.run_check(engine, cid, panel.factory, trigger="auto"))
    assert panel.requests == [("GET", "/api/system/resources")]
    result = view(engine, cid)
    assert reads(result)["system"] == ("unavailable", "rate_limited")
    assert result["next_check_at"] >= before + timedelta(seconds=900)
    with Session(engine) as s:
        row = s.get(ProviderCompatibility, cid)
        assert row.failure_count == 1 and row.last_error_code == "rate_limited"
        # Not attempted: the groups result is the fixture refresh, older than this attempt.
        assert s.get(ProviderCapabilityResult, (cid, "groups")).checked_at < row.checked_at


def test_results_never_cross_connections_and_config_changes_invalidate(
    engine,
    phase2_owner,
    prepared,  # noqa: F811
):
    panel, *_ = prepared
    owner = phase2_owner.principal
    cid = connection_id(engine)
    asyncio.run(provider_compatibility.run_check(engine, cid, panel.factory, trigger="auto"))
    with Session(engine) as s, s.begin():
        other = provider_config.create_connection(
            s,
            owner,
            provider_config.ConnectionInput(
                name="Second panel",
                endpoint="https://second-panel.example.test",
                secret_ref="secret://pasarguard/panel-2",
            ),
        ).id
    second = view(engine, other)
    assert second["observed_version"] is None and second["checked_at"] is None
    assert {item["status"] for item in second["reads"]} == {"not_tested"}
    assert {item["status"] for item in second["writes"]} == {"not_tested"}
    assert other in provider_compatibility.due_connections(engine, limit=5)
    # The stored row was observed with another origin: none of it applies any more.
    with Session(engine) as s, s.begin():
        s.get(ProviderCompatibility, cid).endpoint = "https://other-origin.example.test"
    moved = view(engine, cid)
    assert moved["observed_version"] is None and moved["stale"]
    assert {item["status"] for item in moved["reads"]} == {"stale"}
    assert cid in provider_compatibility.due_connections(engine, limit=5)
    # A deletable connection takes its diagnostics with it (no FK blocker, no history).
    with Session(engine) as s, s.begin():
        connection = s.get(ProviderConnection, other)
        provider_compatibility.record(
            s, connection, {"system": ("compatible", None)}, version="5.6.0", at=datetime.now(UTC)
        )
    with Session(engine) as s, s.begin():
        assert provider_cutover.connection_removal_plan(s, other).outcome == "delete"
        provider_cutover.remove_connection(
            s, owner, other, expected_outcome="delete", reason="Synthetic cleanup"
        )
    with Session(engine) as s:
        assert s.get(ProviderCompatibility, other) is None


# ------------------------------------------------------------------ write entry points


def test_pending_provision_waits_without_any_write_then_resumes_once(engine, prepared):  # noqa: F811
    panel, op, *_ = prepared
    panel.version = "5.6.0"
    for _ in range(2):
        with pytest.raises(ProviderError, match="write_unverified"):
            asyncio.run(p.execute_operation(engine, op, panel.factory))
    assert details(engine, op)[0] == "pending" and panel.posts == 0
    assert not [r for r in panel.requests if r[0] != "GET"]
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ProviderBinding)) == 0
        assert s.get(ProviderCompatibility, connection_id(engine)).observed_version == "5.6.0"
    panel.version = "5.4.1"
    provision(engine, panel, op)
    assert panel.posts == 1


def test_recovery_reconciles_by_reading_but_never_resends_unverified(engine, prepared):  # noqa: F811
    panel, op, *_ = prepared
    panel.lost = True
    with pytest.raises(ProviderError, match="uncertain_mutation"):
        asyncio.run(p.execute_operation(engine, op, panel.factory))
    assert details(engine, op)[0] == "uncertain"
    # Upgraded meanwhile: the create already happened, read-back proves it, nothing is resent.
    panel.version = "5.6.0"
    provision(engine, panel, op)
    assert panel.posts == 1


def test_uncertain_create_without_account_stays_uncertain_and_unsent(engine, prepared):  # noqa: F811
    panel, op, *_ = prepared
    panel.lost = True
    with pytest.raises(ProviderError, match="uncertain_mutation"):
        asyncio.run(p.execute_operation(engine, op, panel.factory))
    panel.users.clear()  # the panel lost it: a resend would be needed
    panel.version = "5.6.0"
    with pytest.raises(ProviderError, match="write_unverified"):
        asyncio.run(p.execute_operation(engine, op, panel.factory))
    assert details(engine, op)[0] == "uncertain" and panel.posts == 1


def test_admin_mutation_waits_for_a_verified_contract(engine, phase2_owner, prepared):  # noqa: F811
    from uuid import uuid4

    panel, op, *_ = prepared
    provision(engine, panel, op)
    with Session(engine) as s, s.begin():
        sub_id = s.get(ProviderOperation, op).subscription_id
        intent = subscriptions.request_disable(s, phase2_owner.principal, sub_id, uuid4()).id
    panel.version = "5.6.0"
    panel.requests.clear()
    with pytest.raises(ProviderError, match="write_unverified"):
        asyncio.run(p.execute_operation(engine, intent, panel.factory))
    with Session(engine) as s:
        assert s.get(ProviderOperation, intent).status == "pending"
    assert not [r for r in panel.requests if r[0] != "GET"] and panel.writes == 0
    panel.version = "5.4.1"
    asyncio.run(p.execute_operation(engine, intent, panel.factory))
    with Session(engine) as s:
        assert s.get(ProviderOperation, intent).status == "succeeded"
    assert panel.writes == 1


def test_checkout_refuses_an_unverified_write_before_any_money(engine, data, configured):  # noqa: F811
    panel, _ = configured
    panel.version = "5.6.0"
    with pytest.raises(paid_checkout.ProviderUnavailable):
        fund(engine, data, configured)
    with Session(engine) as s:
        assert count(s, PaymentAttempt) == count(s, WalletHold) == count(s, JournalEntry) == 0
        assert count(s, OrderSettlement) == 0
    assert panel.posts == 0


def test_paid_order_after_an_upgrade_is_queued_once_and_never_recharged(engine, data, configured):  # noqa: F811
    panel, oid = configured
    fund(engine, data, configured, wallet=True)
    with Session(engine) as s:
        settled = s.get(OrderSettlement, oid).journal_entry_id
    panel.version = "5.6.0"
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        delivery = s.get(PaidFulfillment, oid)
        assert delivery.state != "delivered" and delivery.first_problem_at is not None
        assert s.get(ServiceOrder, oid).status == "paid"
    assert panel.posts == 0
    panel.version = "5.4.1"
    with Session(engine) as s, s.begin():
        event = s.scalar(
            select(OutboxEvent).where(OutboxEvent.event_type == "order.fulfillment_requested")
        )
        event.available_at = datetime.now(UTC) - timedelta(seconds=1)
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        assert s.get(PaidFulfillment, oid).state == "delivered"
        assert s.get(OrderSettlement, oid).journal_entry_id == settled
        assert count(s, OrderSettlement) == count(s, ProviderOperation) == 1
    assert panel.posts == 1


# ------------------------------------------------------------------ ops and API


def test_ops_runs_one_bounded_read_only_check(engine, prepared):  # noqa: F811
    panel, *_ = prepared
    cid = connection_id(engine)

    async def main():
        executor = ops.Executor(engine, panel.factory, mutations=False)
        await executor.dispatch()
        await executor.drain()
        await executor.dispatch()  # within COMPAT_SWEEP: no second check
        await executor.drain()

    panel.requests.clear()
    asyncio.run(main())
    assert panel.requests.count(("GET", "/api/system/resources")) == 1
    assert {method for method, _ in panel.requests} == {"GET"}
    with Session(engine) as s:
        row = s.get(ProviderCompatibility, cid)
        assert row.check_trigger == "auto" and row.next_check_at > datetime.now(UTC)
    assert cid not in provider_compatibility.due_connections(engine, limit=5)


def test_compatibility_api_permissions_and_sanitized_output(
    engine,
    phase2_owner,
    prepared,  # noqa: F811
    monkeypatch,
):
    from fastapi.testclient import TestClient
    from test_admin_core import as_admin, make_admin

    from flexvpn.access import PermissionCode as P
    from flexvpn.api import create_app

    panel, op, *_ = prepared
    provision(engine, panel, op)
    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    headers = {"Origin": "https://admin.example.test", "X-FlexVPN-CSRF": "1"}
    cid = str(connection_id(engine))
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        client.app.state.provider_factory = panel.factory
        as_admin(client, phase2_owner)
        checked = client.post(
            f"/admin/providers/connections/{cid}/compatibility/check", headers=headers
        )
        assert checked.status_code == 200, checked.text
        assert {item["capability"] for item in checked.json()["reads"]} == set(READ_CAPABILITIES)
        again = client.post(
            f"/admin/providers/connections/{cid}/compatibility/check", headers=headers
        )
        assert again.status_code == 409 and again.json()["detail"] == "compatibility_check_too_soon"
        listed = client.get("/admin/providers/compatibility")
        assert listed.status_code == 200 and listed.json()[0]["observed_version"] == "5.4.1"
        for secret in (KEY, LINK, "secret://", "X-Api-Key"):
            assert secret not in listed.text and secret not in checked.text
        panel.status["/api/groups"] = 403
        failed = client.post(f"/admin/providers/connections/{cid}/groups/refresh", headers=headers)
        assert failed.status_code == 503 and failed.json()["detail"] == "missing_scope"
        reader, _ = make_admin(engine, [(P.PROVIDERS_READ, "global")])
        as_admin(client, reader)
        assert client.get("/admin/providers/compatibility").status_code == 200
        assert (
            client.post(
                f"/admin/providers/connections/{cid}/compatibility/check", headers=headers
            ).status_code
            == 403
        )
        nobody, _ = make_admin(engine, [])
        as_admin(client, nobody)
        assert client.get("/admin/providers/compatibility").status_code == 403


def test_unusable_configuration_is_recorded_not_raised_every_sweep(engine, prepared):  # noqa: F811
    cid = connection_id(engine)

    def refused(endpoint, secret_ref):
        raise ProviderError(Code.AUTH_CONFIGURATION)

    assert asyncio.run(provider_compatibility.run_check(engine, cid, refused, trigger="auto"))
    result = view(engine, cid)
    assert reads(result)["system"] == ("permission_denied", "auth_configuration")
    assert result["next_check_at"] >= result["checked_at"] + provider_compatibility.CHECK_TTL
