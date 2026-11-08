"""Issue #83 (owner revision 2026-11-04): the PasarGuard version is metadata, never a gate.

Writes are sent normally on any version with every existing safeguard; only a real recorded
failure restricts that one capability on that one connection. Group synchronization is separate
from the API check, and a group removed from a panel stops only its own plans.

Synthetic transports only (see pasarguard_contract_fixtures.py for the upstream source tags);
no live panel, no write test against any real panel.
"""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from uuid import UUID, uuid4

import httpx
import pytest
from pasarguard_contract_fixtures import UPSTREAM, group, groups, resources, user
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_catalog import TERMS
from test_live_provisioning import Panel, details, prepared  # noqa: F401
from test_orders_wallet import data  # noqa: F401
from test_paid_checkout import configured, count, fund  # noqa: F401
from test_pasarguard import KEY, LINK, USER
from test_test_offers import claim, foundation  # noqa: F401

from flexvpn import (
    catalog,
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
    Product,
    ProductProviderMapping,
    ProductVersion,
    ProviderBinding,
    ProviderCapabilityResult,
    ProviderCompatibility,
    ProviderConnection,
    ProviderGroup,
    ProviderOperation,
    ProvisioningProfile,
    ServiceOrder,
    Subscription,
    SubscriptionTerm,
    WalletHold,
)
from flexvpn.outbox import Claim
from flexvpn.providers import compatibility
from flexvpn.providers.base import ProviderError
from flexvpn.providers.base import ProviderErrorCode as Code
from flexvpn.providers.compatibility import (
    READ_CAPABILITIES,
    SOURCE_REVIEWED,
    WRITE_CAPABILITIES,
    normalize_version,
    public_code,
    read_status,
    write_evidence,
)
from flexvpn.providers.pasarguard import PasarGuardAdapter, retry_after_seconds

ORIGIN = "https://panel.example.test"
VERSIONS = ["5.4.1", "5.5.0", "5.5.1", "5.6.0", "v5.6.0", "5.7.0", "dev"]


def adapter(handler, key=KEY, **kwargs):
    return PasarGuardAdapter(
        ORIGIN,
        "secret://provider/test",
        lambda ref: SecretStr(key),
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


def test_version_is_metadata_and_no_version_gate_remains():
    assert normalize_version("5.4.1") == normalize_version("v5.4.1") == "5.4.1"
    for raw in ("5.4.1-beta", "5.4", "05.4.1", "5.4.1 ", "dev", "", None):
        assert normalize_version(raw) is None
    assert set(UPSTREAM) <= set(SOURCE_REVIEWED)
    assert SOURCE_REVIEWED["5.6.0"] == UPSTREAM["5.6.0"]
    # The rejected design (a version allowlist deciding writes) is gone entirely.
    for retired in ("WRITE_TRUSTED", "check_write", "write_trusted", "WriteEvidence"):
        assert not hasattr(compatibility, retired), retired
    assert not hasattr(PasarGuardAdapter, "require_write")
    assert not hasattr(Code, "WRITE_UNVERIFIED")


def test_public_codes_are_specific_and_transient_is_never_incompatible():
    assert public_code(Code.PERMISSION_DENIED) == "missing_scope"
    assert public_code(Code.MALFORMED_RESPONSE) == "schema_incompatible"
    assert public_code(Code.RATE_LIMITED) == "rate_limited"
    assert public_code(Code.CAPABILITY_RESTRICTED) == "capability_restricted"
    for code in (Code.TIMEOUT, Code.NETWORK, Code.PROVIDER_UNAVAILABLE):
        assert public_code(code) == "panel_unreachable"
        assert read_status(public_code(code)) == "unavailable"
    assert read_status("rate_limited") == "unavailable"
    assert read_status("schema_incompatible") == "incompatible"
    assert read_status("missing_scope") == read_status("auth_configuration") == "permission_denied"


@pytest.mark.parametrize(
    "error,evidence",
    [
        (None, ("compatible", None)),
        (ProviderError(Code.INVALID_REQUEST, reason="panel"), ("incompatible", "request_rejected")),
        (ProviderError(Code.PERMISSION_DENIED), ("permission_denied", "missing_scope")),
        (
            ProviderError(Code.UNCERTAIN_MUTATION, reason="response_schema"),
            ("incompatible", "schema_incompatible"),
        ),
        # A local input check, a key/configuration problem, a missing account or group, a
        # conflict, a lost response or anything transient proves nothing about the API.
        (ProviderError(Code.INVALID_REQUEST), None),
        (ProviderError(Code.AUTH_CONFIGURATION), None),
        (ProviderError(Code.NOT_FOUND), None),
        (ProviderError(Code.CONFLICT), None),
        (ProviderError(Code.UNCERTAIN_MUTATION), None),
        (ProviderError(Code.TIMEOUT), None),
        (ProviderError(Code.NETWORK), None),
        (ProviderError(Code.PROVIDER_UNAVAILABLE), None),
        (ProviderError(Code.RATE_LIMITED), None),
    ],
)
def test_only_real_outcomes_are_write_evidence(error, evidence):
    assert write_evidence(error) == evidence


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
            return httpx.Response(200, json=user(version, USER))
        pytest.fail(path)

    client = adapter(handler)
    health = asyncio.run(client.health())
    assert health.version == version and client.observed_version == version
    page = asyncio.run(client.list_groups())
    assert [g.external_id for g in page.groups] == ["9", "10"] and page.total == 2
    assert asyncio.run(client.read_group("9")).enabled
    snapshot = asyncio.run(client.read_account("12"))
    assert snapshot.external_id == "12" and snapshot.credentials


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


def test_key_revision_is_a_short_keyed_digest_never_the_key():
    first = adapter(lambda r: httpx.Response(500)).key_revision
    again = adapter(lambda r: httpx.Response(500)).key_revision
    rotated = adapter(lambda r: httpx.Response(500), key=KEY + "-rotated").key_revision
    assert first == again and first != rotated
    assert first is not None and len(first) == 12 and int(first, 16) >= 0
    assert first not in KEY and KEY[:12] != first
    unconfigured = PasarGuardAdapter(
        ORIGIN, "secret://provider/test", lambda ref: SecretStr(""), transport=None
    )
    assert unconfigured.key_revision is None


# ------------------------------------------------------------------ adapter writes, any version

WRITES = {
    "create": lambda a: a.create_account(
        username="abcdefgh",
        group_id="9",
        traffic_bytes=10,
        duration_seconds=60,
        ownership_marker="flexvpn:00000000-0000-4000-8000-000000000000",
    ),
    "disable": lambda a: a.set_disabled("12", disabled=True),
    "modify": lambda a: a.renew_account(
        "12", limit_bytes=10, state="on_hold", expires_at=None, duration_seconds=60
    ),
    "next_plan": lambda a: a.stage_disabled_renewal_activation(
        "12", remaining_bytes=10, duration_seconds=60
    ),
    "activate_next": lambda a: a.activate_disabled_renewal("12"),
    "revoke_sub": lambda a: a.revoke_subscription("12"),
    "delete": lambda a: a.delete_account("12"),
}


def panel_of(version, sent, *, status=None, body=None):
    """A panel of that tag answering every write with its documented status and UserResponse."""

    def handler(request):
        sent.append((request.method, request.url.path))
        if status is not None:
            return httpx.Response(status, text="private upstream detail")
        if body is not None:
            return httpx.Response(201 if request.url.path == "/api/user" else 200, content=body)
        if request.method == "DELETE":
            return httpx.Response(204)
        if request.url.path == "/api/user":
            payload = json.loads(request.content)
            return httpx.Response(
                201, json=user(version, {**USER, "username": payload["username"]})
            )
        return httpx.Response(200, json=user(version, USER))

    return handler


@pytest.mark.parametrize("write", WRITES)
@pytest.mark.parametrize("version", VERSIONS)
def test_every_write_is_sent_once_on_any_version_without_a_version_read(write, version):
    sent = []
    client = adapter(panel_of(version, sent))
    asyncio.run(WRITES[write](client))
    assert len(sent) == 1 and sent[0][1] != "/api/system/resources"
    assert client.write_events == [(write, "compatible", None, "9" if write == "create" else None)]


@pytest.mark.parametrize(
    "status,code,evidence",
    [
        (400, Code.INVALID_REQUEST, ("incompatible", "request_rejected")),
        (422, Code.INVALID_REQUEST, ("incompatible", "request_rejected")),
        (403, Code.PERMISSION_DENIED, ("permission_denied", "missing_scope")),
        (401, Code.AUTH_CONFIGURATION, None),
        (404, Code.NOT_FOUND, None),
        (409, Code.CONFLICT, None),
        (429, Code.UNCERTAIN_MUTATION, None),
        (500, Code.UNCERTAIN_MUTATION, None),
    ],
)
def test_write_failures_are_never_retried_and_only_real_ones_are_evidence(status, code, evidence):
    sent = []
    client = adapter(panel_of("5.6.0", sent, status=status))
    with pytest.raises(ProviderError) as error:
        asyncio.run(WRITES["create"](client))
    assert error.value.code == code and len(sent) == 1
    assert "private" not in str(error.value)
    assert client.write_events == ([("create", *evidence, "9")] if evidence else [])


@pytest.mark.parametrize("write", ["create", "disable", "revoke_sub"])
def test_unparsable_write_response_is_uncertain_and_recorded(write):
    sent = []
    client = adapter(panel_of("5.6.0", sent, body=b'{"id": "not a user"}'))
    with pytest.raises(ProviderError) as error:
        asyncio.run(WRITES[write](client))
    assert error.value.code == Code.UNCERTAIN_MUTATION and len(sent) == 1
    group = "9" if write == "create" else None
    assert client.write_events == [(write, "incompatible", "schema_incompatible", group)]


def test_lost_write_response_is_uncertain_but_proves_nothing():
    def handler(request):
        raise httpx.ReadTimeout("lost after commit")

    client = adapter(handler)
    with pytest.raises(ProviderError, match="uncertain_mutation"):
        asyncio.run(WRITES["create"](client))
    assert client.write_events == []


def test_local_input_checks_send_nothing_and_prove_nothing():
    sent = []
    client = adapter(panel_of("5.6.0", sent))
    with pytest.raises(ProviderError, match="invalid_request"):
        asyncio.run(client.delete_account("01"))
    # v5.6.0 bounds next_plan.expire to 0..2**31-1, exactly the adapter's own bound.
    with pytest.raises(ProviderError, match="invalid_request"):
        asyncio.run(
            client.stage_disabled_renewal_activation(
                "12", remaining_bytes=1, duration_seconds=2**31
            )
        )
    assert sent == [] and client.write_events == []
    asyncio.run(
        client.stage_disabled_renewal_activation(
            "12", remaining_bytes=1, duration_seconds=2**31 - 1
        )
    )
    assert sent == [("PUT", "/api/user/by-id/12")]


# ------------------------------------------------------------------ database helpers


def connection_id(engine):
    with Session(engine) as s:
        return s.scalar(select(ProviderConnection.id).where(ProviderConnection.new_services))


def view(engine, cid):
    with Session(engine) as s:
        return provider_compatibility.view(s, s.get(ProviderConnection, cid))


def reads(result):
    return {item["capability"]: (item["status"], item["error_code"]) for item in result["reads"]}


def writes(result):
    return {item["capability"]: item["status"] for item in result["writes"]}


def refresh(engine, owner, cid, factory):
    with Session(engine) as s, s.begin():
        return asyncio.run(p.refresh_groups(s, owner, cid, factory))


def provision(engine, panel, op):
    asyncio.run(p.execute_operation(engine, op, panel.factory))
    assert details(engine, op)[0] == "succeeded"


def notices(engine, kind):
    with Session(engine) as s:
        return list(
            s.scalars(
                select(OutboxEvent).where(OutboxEvent.event_type == kind).order_by(OutboxEvent.id)
            )
        )


def restrict(engine, cid, capability="create", code="request_rejected", scope=None):
    """A recorded real failure; without a plan scope a create restriction is panel-wide."""
    with Session(engine) as s:
        connection = s.get(ProviderConnection, cid)
        endpoint, secret_ref = connection.endpoint, connection.secret_ref
    provider_compatibility.record_writes(
        engine,
        cid,
        endpoint,
        secret_ref,
        [(capability, "incompatible", code, "9")],
        create_scope=scope,
    )


def current_version(engine, product_id):
    with Session(engine) as s:
        return s.scalar(
            select(ProductVersion.id).where(
                ProductVersion.product_id == product_id, ProductVersion.is_current
            )
        )


def serving(panel, ids, *, read=None):
    """The fake panel listing exactly these groups (and serving /api/group/{id} for them)."""
    original = panel.handle

    def handle(request):
        path = request.url.path
        if path == "/api/groups":
            panel.requests.append(("GET", path))
            return httpx.Response(200, json=groups(*ids))
        if path.startswith("/api/group/"):
            panel.requests.append(("GET", path))
            gid = int(path.rsplit("/", 1)[1])
            if read is not None:
                return read(gid)
            return httpx.Response(200, json=group(gid)) if gid in ids else httpx.Response(404)
        return original(request)

    panel.handle = handle
    return original


# ------------------------------------------------------------------ group synchronization


def test_new_version_syncs_groups_and_is_recorded_as_metadata(engine, phase2_owner, prepared):  # noqa: F811
    panel, *_ = prepared
    cid = connection_id(engine)
    panel.version = "5.6.0"
    refresh(engine, phase2_owner.principal, cid, panel.factory)
    result = view(engine, cid)
    assert result["observed_version"] == "5.6.0" and result["previous_version"] == "5.4.1"
    assert result["version_changed_at"] is not None and result["source_reviewed"]
    # Only a version change: nothing is restricted, every write stays normal.
    assert set(writes(result).values()) == {"allowed"}
    assert result["sync"]["error_code"] is None and result["sync"]["count"] == 1
    assert result["sync"]["success_at"] == result["sync"]["attempt_at"]
    with Session(engine) as s:
        assert s.scalar(select(ProviderGroup.enabled)) is True
        assert s.scalar(select(ProviderGroup.removed_at)) is None


def test_api_check_never_changes_the_group_sync_or_stored_groups(engine, prepared):  # noqa: F811
    panel, *_ = prepared
    cid = connection_id(engine)
    before = view(engine, cid)["sync"]
    with Session(engine) as s:
        verified = s.scalar(select(ProviderGroup.verified_at))
    serving(panel, [9, 10, 11])  # the panel now lists more groups than the stored snapshot
    asyncio.run(provider_compatibility.run_check(engine, cid, panel.factory, trigger="auto"))
    result = view(engine, cid)
    assert reads(result)["groups"] == ("compatible", None)
    assert result["sync"] == before
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ProviderGroup)) == 1
        assert s.scalar(select(ProviderGroup.verified_at)) == verified


def test_empty_group_list_is_a_complete_sync_and_removes_the_group(engine, phase2_owner, prepared):  # noqa: F811
    panel, *_ = prepared
    cid = connection_id(engine)
    serving(panel, [])
    refresh(engine, phase2_owner.principal, cid, panel.factory)
    result = view(engine, cid)
    assert result["sync"]["count"] == 0 and result["sync"]["error_code"] is None
    assert [g["external_id"] for g in result["removed_groups"]] == ["9"]
    with Session(engine) as s:
        row = s.scalar(select(ProviderGroup))
        assert row.enabled is False and row.removed_at is not None
    assert len(notices(engine, "provider.group_removed")) == 1


def test_missing_system_scope_does_not_block_the_sync(engine, phase2_owner, prepared):  # noqa: F811
    panel, *_ = prepared
    cid = connection_id(engine)
    panel.status["/api/system/resources"] = 403
    refresh(engine, phase2_owner.principal, cid, panel.factory)
    assert view(engine, cid)["sync"]["error_code"] is None


@pytest.mark.parametrize(
    "failure,code",
    [
        (403, "missing_scope"),
        ("malformed", "schema_incompatible"),
        ("pages", "schema_incompatible"),
        ("offline", "panel_unreachable"),
    ],
)
def test_failed_sync_keeps_the_snapshot_and_records_its_own_error(
    engine,
    phase2_owner,
    prepared,  # noqa: F811
    failure,
    code,
):
    panel, *_ = prepared
    cid = connection_id(engine)
    with Session(engine) as s:
        before = s.scalar(select(ProviderGroup.verified_at))
    synced = view(engine, cid)["sync"]["success_at"]
    original = panel.handle

    def broken(request):
        if failure == "offline":
            raise httpx.ConnectError("offline")
        if request.url.path != "/api/groups":
            return original(request)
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
        row = s.scalar(select(ProviderGroup))
        assert (row.verified_at, row.enabled, row.removed_at) == (before, True, None)
    sync = view(engine, cid)["sync"]
    assert sync["error_code"] == code and sync["success_at"] == synced
    assert sync["attempt_at"] > synced
    assert notices(engine, "provider.group_removed") == []


def plan_on(session, owner, connection_id, group_id, name):
    """A sellable plan whose current version maps to this group (own profile)."""
    profile = ProvisioningProfile(
        label=f"Profile {name}", provider_connection_id=connection_id, provider_group_id=group_id
    )
    session.add(profile)
    session.flush()
    category = catalog.create_category(
        session, owner, catalog.CategoryInput(name=f"Category {name}", display_order=1)
    )
    product = catalog.create_product(session, owner, category.id, catalog.ProductInput(name=name))
    catalog.publish_version(
        session,
        owner,
        product.id,
        catalog.VersionInput(**TERMS, profile_id=profile.id, activate_product=True),
    )
    return category.id, product.id


def selectable(engine, category_id):
    with Session(engine) as s:
        return [product.name for product in catalog.list_selectable_products(s, category_id)]


class SecondPanel(Panel):
    """Another, independent synthetic panel: same numeric group IDs, its own requests."""


def two_panels(engine, owner, prepared):  # noqa: F811
    first, *_ = prepared
    cid = connection_id(engine)
    second = SecondPanel()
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
    serving(first, [9, 10])
    serving(second, [9, 10])
    refresh(engine, owner, cid, first.factory)
    refresh(engine, owner, other, second.factory)
    with Session(engine) as s, s.begin():
        ids = {
            (row.provider_connection_id, row.external_id): row.id
            for row in s.scalars(select(ProviderGroup))
        }
        plans = {
            key: plan_on(s, owner, key[0], ids[key], f"plan-{tag}-{key[1]}")
            for tag, key in (
                ("a", (cid, "9")),
                ("a", (cid, "10")),
                ("b", (other, "9")),
                ("b", (other, "10")),
            )
        }
    return first, second, cid, other, ids, plans


def test_removed_group_stops_only_its_own_plans_on_its_own_panel(engine, phase2_owner, prepared):  # noqa: F811
    owner = phase2_owner.principal
    first, second, cid, other, ids, plans = two_panels(engine, owner, prepared)
    for category, _ in plans.values():
        assert len(selectable(engine, category)) == 1
    # Group #9 disappears from the first panel only; the second panel also has a #9.
    serving(first, [10])
    refresh(engine, owner, cid, first.factory)
    assert selectable(engine, plans[(cid, "9")][0]) == []
    for key in ((cid, "10"), (other, "9"), (other, "10")):
        assert len(selectable(engine, plans[key][0])) == 1, key
    with Session(engine) as s:
        removed = s.get(ProviderGroup, ids[(cid, "9")])
        assert removed.removed_at is not None and removed.enabled is False
        assert s.get(ProviderGroup, ids[(other, "9")]).removed_at is None
        # Admin settings are untouched: the plan's mapping and profile stay enabled.
        mapping = s.scalar(
            select(ProductProviderMapping).where(
                ProductProviderMapping.provider_group_id == ids[(cid, "9")]
            )
        )
        assert mapping.enabled is True
    sent = notices(engine, "provider.group_removed")
    assert len(sent) == 1 and sent[0].aggregate_id == ids[(cid, "9")]
    assert sent[0].payload["plans"] == "plan-a-9" and sent[0].payload["plan_count"] == 1
    assert sent[0].payload["connection"] != "Second panel"
    # Repeated syncs of the same state notify nothing again, on either panel.
    for _ in range(3):
        refresh(engine, owner, cid, first.factory)
        refresh(engine, owner, other, second.factory)
    assert len(notices(engine, "provider.group_removed")) == 1
    removed_view = view(engine, cid)["removed_groups"]
    assert [(g["external_id"], g["plans"]) for g in removed_view] == [("9", ["plan-a-9"])]
    assert view(engine, other)["removed_groups"] == []
    # The API check of the first panel probes a group from its fresh list, never the removed one.
    first.requests.clear()
    asyncio.run(provider_compatibility.run_check(engine, cid, first.factory, trigger="auto"))
    assert ("GET", "/api/group/9") not in first.requests
    assert reads(view(engine, cid))["group"] == ("compatible", None)


def test_rejected_create_stops_only_that_plan_not_the_rest_of_its_group(
    engine,
    phase2_owner,
    prepared,  # noqa: F811
):
    owner = phase2_owner.principal
    first, _, cid, other, ids, plans = two_panels(engine, owner, prepared)
    # Two plans on the same group #9 of the first panel (plus #10 and the second panel's #9).
    with Session(engine) as s, s.begin():
        plans[(cid, "9", "c")] = plan_on(s, owner, cid, ids[(cid, "9")], "plan-c-9")
    rejected = current_version(engine, plans[(cid, "9")][1])
    sibling = current_version(engine, plans[(cid, "9", "c")][1])
    with Session(engine) as s:
        connection = s.get(ProviderConnection, cid)
        endpoint, secret_ref = connection.endpoint, connection.secret_ref
    # A real create for plan-a-9 was rejected by the panel (422): that request's own data.
    provider_compatibility.record_writes(
        engine,
        cid,
        endpoint,
        secret_ref,
        [("create", "incompatible", "request_rejected", "9")],
        create_scope=provider_compatibility.version_scope(rejected),
    )
    scope = provider_compatibility.version_scope
    with Session(engine) as s:
        assert s.get(ProviderCapabilityResult, (cid, "create", "")) is None
        assert provider_compatibility.restricted(s, cid, ["create"], scope=scope(rejected))
        # The other plan of the same group, and every other plan and panel, keep selling.
        assert provider_compatibility.restricted(s, cid, ["create"], scope=scope(sibling)) is None
        for key in ((cid, "10"), (other, "9"), (other, "10")):
            version = s.scalar(
                select(ProductVersion.id).where(
                    ProductVersion.product_id == plans[key][1], ProductVersion.is_current
                )
            )
            for panel_id in (cid, other):
                found = provider_compatibility.restricted(
                    s, panel_id, ["create"], scope=scope(version)
                )
                assert found is None, key
        assert (
            provider_compatibility.restricted(s, other, ["create"], scope=scope(rejected)) is None
        )
        assert provider_compatibility.restricted(s, cid, ["create"]) is None
        for capability in set(WRITE_CAPABILITIES) - {"create"}:
            assert provider_compatibility.restricted(s, cid, [capability]) is None
    for key in ((cid, "9"), (cid, "9", "c"), (cid, "10"), (other, "9")):
        assert len(selectable(engine, plans[key][0])) == 1, key
    create = next(item for item in view(engine, cid)["writes"] if item["capability"] == "create")
    assert create["status"] == "restricted"
    assert create["restricted_plans"] == create["blocked_plans"] == ["plan-a-9 (نسخهٔ 1)"]
    assert writes(view(engine, other))["create"] == "allowed"
    (notice,) = notices(engine, "provider.capability_restricted")
    assert notice.payload["plan"] == "plan-a-9 (نسخهٔ 1)"
    assert notice.payload["plans"] == "plan-a-9 (نسخهٔ 1)" and notice.payload["plan_count"] == 1
    # The same rejection again notifies nothing; a success of the sibling lifts nothing else.
    provider_compatibility.record_writes(
        engine,
        cid,
        endpoint,
        secret_ref,
        [("create", "incompatible", "request_rejected", "9")],
        create_scope=scope(rejected),
    )
    provider_compatibility.record_writes(
        engine,
        cid,
        endpoint,
        secret_ref,
        [("create", "compatible", None, "9")],
        create_scope=scope(sibling),
    )
    assert len(notices(engine, "provider.capability_restricted")) == 1
    with Session(engine) as s:
        assert provider_compatibility.restricted(s, cid, ["create"], scope=scope(rejected))
    # A later successful create of that plan lifts it.
    provider_compatibility.record_writes(
        engine,
        cid,
        endpoint,
        secret_ref,
        [("create", "compatible", None, "9")],
        create_scope=scope(rejected),
    )
    with Session(engine) as s:
        assert provider_compatibility.restricted(s, cid, ["create"], scope=scope(rejected)) is None
    assert writes(view(engine, cid))["create"] == "working"
    # Proven group-level failure (a complete sync without #9): only that group's two plans stop.
    serving(first, [10])
    refresh(engine, owner, cid, first.factory)
    assert selectable(engine, plans[(cid, "9")][0]) == []
    assert selectable(engine, plans[(cid, "9", "c")][0]) == []
    for key in ((cid, "10"), (other, "9"), (other, "10")):
        assert len(selectable(engine, plans[key][0])) == 1, key


def test_groups_removed_on_different_days_and_restored(engine, phase2_owner, prepared):  # noqa: F811
    owner = phase2_owner.principal
    first, _, cid, _, ids, plans = two_panels(engine, owner, prepared)
    serving(first, [10])
    refresh(engine, owner, cid, first.factory)
    serving(first, [])
    refresh(engine, owner, cid, first.factory)
    assert len(notices(engine, "provider.group_removed")) == 2
    assert selectable(engine, plans[(cid, "9")][0]) == selectable(engine, plans[(cid, "10")][0])
    assert selectable(engine, plans[(cid, "10")][0]) == []
    # Meanwhile the admin disables plan 10's mapping; then both groups come back.
    with Session(engine) as s, s.begin():
        mapping = s.scalar(
            select(ProductProviderMapping).where(
                ProductProviderMapping.provider_group_id == ids[(cid, "10")]
            )
        )
        provider_config.set_mapping_enabled(s, owner, mapping.id, False)
    serving(first, [9, 10])
    refresh(engine, owner, cid, first.factory)
    refresh(engine, owner, cid, first.factory)
    restored = notices(engine, "provider.group_restored")
    assert sorted(event.payload["external_id"] for event in restored) == ["10", "9"]
    assert selectable(engine, plans[(cid, "9")][0]) == ["plan-a-9"]
    assert selectable(engine, plans[(cid, "10")][0]) == []  # the admin's own disable stays
    with Session(engine) as s:
        assert s.get(ProviderGroup, ids[(cid, "9")]).removed_at is None
    # Removed again later: a new episode, a new notice (one per change event).
    serving(first, [10])
    refresh(engine, owner, cid, first.factory)
    assert len(notices(engine, "provider.group_removed")) == 3


def test_removed_group_keeps_services_bindings_and_history(engine, phase2_owner, prepared):  # noqa: F811
    panel, op, *_ = prepared
    provision(engine, panel, op)
    cid = connection_id(engine)
    with Session(engine) as s:
        sub_id = s.get(ProviderOperation, op).subscription_id
        before = s.get(Subscription, sub_id)
        state, group_id, account = (
            before.state,
            before.provider_group_id,
            before.provider_account_id,
        )
    serving(panel, [])
    refresh(engine, phase2_owner.principal, cid, panel.factory)
    with Session(engine) as s:
        sub = s.get(Subscription, sub_id)
        assert (sub.state, sub.provider_group_id, sub.provider_account_id) == (
            state,
            group_id,
            account,
        )
        assert s.get(ProviderBinding, sub_id) is not None
        assert s.get(ProviderGroup, group_id) is not None
    (event,) = notices(engine, "provider.group_removed")
    assert event.payload["services"] == 1


def test_missing_sample_group_is_not_an_incompatible_api(engine, prepared):  # noqa: F811
    panel, *_ = prepared
    cid = connection_id(engine)
    serving(panel, [9], read=lambda gid: httpx.Response(404))
    asyncio.run(provider_compatibility.run_check(engine, cid, panel.factory, trigger="auto"))
    result = reads(view(engine, cid))
    assert result["group"] == ("not_tested", "missing_group")
    assert result["groups"] == result["system"] == ("compatible", None)


# ------------------------------------------------------------------ writes on a new version


def test_provision_on_a_new_version_is_sent_once_and_recorded(engine, prepared):  # noqa: F811
    panel, op, *_ = prepared
    panel.version = "5.6.0"
    panel.requests.clear()
    provision(engine, panel, op)
    assert panel.posts == 1
    result = view(engine, connection_id(engine))
    assert writes(result)["create"] == "working" and result["observed_version"] == "5.6.0"
    # Only the reachability read the allocation always made; no per-write version read.
    assert panel.requests.count(("GET", "/api/system/resources")) == 1


def test_admin_disable_on_a_new_version_runs_normally(engine, phase2_owner, prepared):  # noqa: F811
    panel, op, *_ = prepared
    provision(engine, panel, op)
    with Session(engine) as s, s.begin():
        sub_id = s.get(ProviderOperation, op).subscription_id
        intent = subscriptions.request_disable(s, phase2_owner.principal, sub_id, uuid4()).id
    panel.version = "5.6.0"
    asyncio.run(p.execute_operation(engine, intent, panel.factory))
    with Session(engine) as s:
        assert s.get(ProviderOperation, intent).status == "succeeded"
    assert panel.writes == 1


def new_grant(engine, prepared):  # noqa: F811
    _, _, _, customer, _, offers = prepared
    grant = claim(engine, customer, offers[1])
    with Session(engine) as s, s.begin():
        return p.prepare_test_grant(s, grant)


@pytest.mark.parametrize(
    "status,recorded",
    [(422, ("incompatible", "request_rejected")), (403, ("permission_denied", "missing_scope"))],
)
def test_real_create_failure_restricts_only_create_on_that_panel_and_notifies_once(
    engine,
    prepared,  # noqa: F811
    status,
    recorded,
):
    panel, op, *_ = prepared
    cid = connection_id(engine)
    panel.reject = status
    with pytest.raises(ProviderError):
        asyncio.run(p.execute_operation(engine, op, panel.factory))
    # Definitive: nothing was created; the operation fails as before (never retried blindly).
    assert details(engine, op)[0] == "failed" and panel.posts == 1 and panel.users == {}
    # A request the panel rejected is scoped to its own terms (a test grant: exactly its
    # traffic and duration); a missing key scope is panel-wide.
    with Session(engine) as s:
        term = s.scalar(
            select(SubscriptionTerm)
            .join(ProviderOperation, ProviderOperation.term_id == SubscriptionTerm.id)
            .where(ProviderOperation.id == op)
        )
        own = provider_compatibility.term_scope(term)
    assert own == f"grant:{term.traffic_bytes}:{term.duration_seconds}"
    scope = own if recorded[1] == "request_rejected" else ""
    plan = provider_compatibility.version_scope(uuid4())
    with Session(engine) as s:
        item = s.get(ProviderCapabilityResult, (cid, "create", scope))
        assert (item.status, item.error_code) == recorded and item.restricted_at is not None
        assert provider_compatibility.restricted(s, cid, ["create"], scope=own) == "create"
        assert (provider_compatibility.restricted(s, cid, ["create"], scope=plan) is None) == (
            scope == own
        )
        for other in set(WRITE_CAPABILITIES) - {"create"}:
            assert provider_compatibility.restricted(s, cid, [other]) is None, other
    result = view(engine, cid)
    assert writes(result)["create"] == "restricted"
    create = next(item for item in result["writes"] if item["capability"] == "create")
    assert create["restricted_plans"] == (["سرویس تست با همین حجم و مدت"] if scope else [])
    if scope:
        assert create["blocked_plans"] == []  # a test grant's terms stop no plan
    assert {status for cap, status in writes(result).items() if cap != "create"} == {"allowed"}
    (notice,) = notices(engine, "provider.capability_restricted")
    assert notice.payload["capability"] == "create" and notice.payload["code"] == recorded[1]
    assert notice.payload["plan"] == ("سرویس تست با همین حجم و مدت" if scope else None)
    # A create with the same rejected terms is refused before anything is sent.
    with pytest.raises(ProviderError, match="capability_restricted"):
        p._write_preflight(engine, cid, ("create",), own)
    second = new_grant(engine, prepared)  # another test offer: other traffic and duration
    panel.reject = None
    if scope:
        # Other terms on the same group are sent normally right away, exactly once.
        provision(engine, panel, second)
        assert details(engine, second)[0] == "succeeded" and panel.posts == 2
        with Session(engine) as s:
            assert provider_compatibility.restricted(s, cid, ["create"], scope=own) == "create"
    else:
        # A missing key scope concerns the whole panel: a new provisioning waits (nothing sent,
        # no binding, no extra request).
        for _ in range(2):
            with pytest.raises(ProviderError, match="capability_restricted"):
                asyncio.run(p.execute_operation(engine, second, panel.factory))
        assert details(engine, second)[0] == "pending" and panel.posts == 1
    assert len(notices(engine, "provider.capability_restricted")) == 1
    # A new reported version lifts it (the evidence was for the old version).
    with Session(engine) as s:
        connection = s.get(ProviderConnection, cid)
        endpoint, secret_ref = connection.endpoint, connection.secret_ref
    panel.version = "5.6.1"
    provider_compatibility.note_version(engine, cid, endpoint, secret_ref, "5.6.1")
    with Session(engine) as s:
        assert provider_compatibility.restricted(s, cid, ["create"], scope=own) is None
    if not scope:
        provision(engine, panel, second)
    assert panel.posts == 2 and writes(view(engine, cid))["create"] == "working"


@pytest.mark.parametrize("failure", ["lost", 500, 401])
def test_transient_or_configuration_write_failures_never_restrict(engine, prepared, failure):  # noqa: F811
    panel, op, *_ = prepared
    cid = connection_id(engine)
    if failure == "lost":
        panel.lost = True
    else:
        panel.reject = failure
    with pytest.raises(ProviderError):
        asyncio.run(p.execute_operation(engine, op, panel.factory))
    with Session(engine) as s:
        assert provider_compatibility.restricted(s, cid, WRITE_CAPABILITIES) is None
    assert notices(engine, "provider.capability_restricted") == []
    if failure == "lost":
        # The create was applied: read-back reconciles it; it is never sent again.
        assert details(engine, op)[0] == "uncertain"
        provision(engine, panel, op)
        assert panel.posts == 1


def test_uncertain_create_is_read_back_first_and_never_duplicated(engine, prepared):  # noqa: F811
    panel, op, *_ = prepared
    panel.lost = True
    with pytest.raises(ProviderError, match="uncertain_mutation"):
        asyncio.run(p.execute_operation(engine, op, panel.factory))
    with Session(engine) as s:
        username = s.scalar(select(ProviderBinding.username))
    panel.users.clear()  # the panel lost it after all
    panel.version = "5.6.0"
    # Recovery reads first; only proven absence allows the same frozen identity again, which the
    # panel itself refuses to duplicate (409). Exactly one account exists afterwards.
    provision(engine, panel, op)
    assert panel.posts == 2 and list(panel.users) == [username]


def test_admin_clears_a_restriction_audited_and_the_next_attempt_is_sent(
    engine,
    phase2_owner,
    prepared,  # noqa: F811
):
    panel, op, *_ = prepared
    cid = connection_id(engine)
    restrict(engine, cid)
    with pytest.raises(ProviderError, match="capability_restricted"):
        asyncio.run(p.execute_operation(engine, op, panel.factory))
    assert panel.posts == 0
    with Session(engine) as s, s.begin():
        with pytest.raises(ValueError, match="capability_not_restricted"):
            provider_compatibility.clear_restriction(s, phase2_owner.principal, cid, "delete")
        provider_compatibility.clear_restriction(s, phase2_owner.principal, cid, "create")
    with Session(engine) as s:
        assert s.scalar(
            select(func.count())
            .select_from(AdminAuditLog)
            .where(AdminAuditLog.action == "provider.capability_restriction_cleared")
        )
    provision(engine, panel, op)
    assert panel.posts == 1


def test_restriction_never_crosses_connections_and_lapses_on_config_or_key_change(
    engine,
    phase2_owner,
    prepared,  # noqa: F811
):
    panel, *_ = prepared
    owner = phase2_owner.principal
    cid = connection_id(engine)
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
    restrict(engine, cid)
    with Session(engine) as s:
        assert provider_compatibility.restricted(s, cid, ["create"]) == "create"
        assert provider_compatibility.restricted(s, other, ["create"]) is None
    # A rotated key in the same slot drops results observed with the old key.
    asyncio.run(provider_compatibility.run_check(engine, cid, panel.factory, trigger="auto"))
    restrict(engine, cid)

    def rotated(endpoint, secret_ref):
        return PasarGuardAdapter(
            endpoint,
            secret_ref,
            lambda _: SecretStr(KEY + "-rotated"),
            transport=httpx.MockTransport(panel.handle),
            attempts=1,
        )

    with Session(engine) as s:
        connection = s.get(ProviderConnection, cid)
        endpoint, secret_ref = connection.endpoint, connection.secret_ref
    assert provider_compatibility.key_changed(engine, panel.factory) == []
    assert provider_compatibility.key_changed(engine, rotated) == [cid]
    assert provider_compatibility.due_connections(engine, 1, rotated) == [cid]
    asyncio.run(provider_compatibility.run_check(engine, cid, rotated, trigger="auto"))
    with Session(engine) as s:
        assert provider_compatibility.restricted(s, cid, ["create"]) is None
        row = s.get(ProviderCompatibility, cid)
        assert row.key_revision == rotated(endpoint, secret_ref).key_revision
        assert KEY not in json.dumps({c.name: str(getattr(row, c.name)) for c in row.__table__.c})
    assert provider_compatibility.key_changed(engine, rotated) == []
    # A different origin for the connection: nothing observed before applies.
    restrict(engine, cid)
    with Session(engine) as s, s.begin():
        s.get(ProviderCompatibility, cid).endpoint = "https://other-origin.example.test"
    with Session(engine) as s:
        assert provider_compatibility.restricted(s, cid, ["create"]) is None


# ------------------------------------------------------------------ money paths


def test_checkout_on_a_new_version_takes_payment_and_delivers_once(engine, data, configured):  # noqa: F811
    panel, oid = configured
    panel.version = "5.6.0"
    fund(engine, data, configured, wallet=True)
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        assert s.get(PaidFulfillment, oid).state == "delivered"
        assert count(s, OrderSettlement) == count(s, ProviderOperation) == 1
    assert panel.posts == 1


def test_checkout_refuses_only_a_restricted_plan_before_any_money(engine, data, configured):  # noqa: F811
    panel, oid = configured
    with Session(engine) as s:
        cid = s.scalar(select(ProviderConnection.id).where(ProviderConnection.enabled))
    restrict(engine, cid)
    with pytest.raises(paid_checkout.ProviderUnavailable):
        fund(engine, data, configured)
    with Session(engine) as s:
        assert count(s, PaymentAttempt) == count(s, WalletHold) == count(s, JournalEntry) == 0
        assert count(s, OrderSettlement) == 0
    assert panel.posts == 0
    assert notices(engine, "provider.presale_unavailable")


def sibling_plan(engine, owner, configured):  # noqa: F811
    """Another plan on the same group (same panel) as the configured order's plan."""
    with Session(engine) as s, s.begin():
        cid = s.scalar(select(ProviderConnection.id).where(ProviderConnection.enabled))
        group_id = s.scalar(
            select(ProviderGroup.id).where(ProviderGroup.provider_connection_id == cid)
        )
        _, product = plan_on(s, owner, cid, group_id, "sibling-plan")
    return cid, current_version(engine, product)


@pytest.mark.parametrize("restricted_plan", ["own", "sibling"])
def test_checkout_of_a_plan_depends_only_on_its_own_restriction(
    engine,
    phase2_owner,
    data,  # noqa: F811
    configured,  # noqa: F811
    restricted_plan,
):
    panel, oid = configured
    cid, sibling = sibling_plan(engine, phase2_owner.principal, configured)
    with Session(engine) as s:
        own = s.get(ServiceOrder, oid).product_version_id
    target = own if restricted_plan == "own" else sibling
    restrict(engine, cid, scope=provider_compatibility.version_scope(target))
    if restricted_plan == "own":
        # The rejected plan refuses before any money; nothing is sent to the panel.
        with pytest.raises(paid_checkout.ProviderUnavailable):
            fund(engine, data, configured, wallet=True)
        with Session(engine) as s:
            assert count(s, PaymentAttempt) == count(s, WalletHold) == 0
            assert count(s, OrderSettlement) == 0
        assert panel.posts == 0
        return
    # Another plan of the same group was rejected: this plan is paid and delivered once.
    fund(engine, data, configured, wallet=True)
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        assert s.get(PaidFulfillment, oid).state == "delivered"
        assert count(s, OrderSettlement) == count(s, ProviderOperation) == 1
        assert provider_compatibility.restricted(
            s, cid, ["create"], scope=provider_compatibility.version_scope(sibling)
        )
    assert panel.posts == 1


def test_real_paid_create_rejection_restricts_only_its_plan_version(
    engine,
    phase2_owner,
    data,  # noqa: F811
    configured,  # noqa: F811
):
    panel, oid = configured
    cid, sibling = sibling_plan(engine, phase2_owner.principal, configured)
    fund(engine, data, configured, wallet=True)
    with Session(engine) as s:
        settled = s.get(OrderSettlement, oid).journal_entry_id
        own = s.get(ServiceOrder, oid).product_version_id
    panel.reject = 422  # the panel rejects this plan's create request
    paid_fulfillment.maintenance(engine, panel.factory)
    paid_fulfillment.maintenance(engine, panel.factory)
    scope = provider_compatibility.version_scope
    with Session(engine) as s:
        item = s.get(ProviderCapabilityResult, (cid, "create", scope(own)))
        assert (item.status, item.error_code) == ("incompatible", "request_rejected")
        assert s.get(ProviderCapabilityResult, (cid, "create", "")) is None
        assert provider_compatibility.restricted(s, cid, ["create"], scope=scope(own))
        assert provider_compatibility.restricted(s, cid, ["create"], scope=scope(sibling)) is None
        # Never charged again, never sent again blindly; the paid order stays for review.
        assert s.get(PaidFulfillment, oid).state != "delivered"
        assert s.get(OrderSettlement, oid).journal_entry_id == settled
        assert count(s, OrderSettlement) == count(s, ProviderOperation) == 1
    assert panel.posts == 1 and panel.users == {}
    with Session(engine) as s:
        version = s.get(ProductVersion, own)
        label = f"{s.get(Product, version.product_id).name} (نسخهٔ {version.version_number})"
    (notice,) = notices(engine, "provider.capability_restricted")
    assert notice.payload["plan"] == notice.payload["plans"] == label
    assert notice.payload["plan_count"] == 1 and "sibling-plan" not in str(notice.payload)
    create = next(item for item in view(engine, cid)["writes"] if item["capability"] == "create")
    assert create["restricted_plans"] == create["blocked_plans"] == [label]


def test_paid_order_held_by_a_restriction_is_never_recharged_then_delivered_once(
    engine,
    phase2_owner,
    data,  # noqa: F811
    configured,  # noqa: F811
):
    panel, oid = configured
    fund(engine, data, configured, wallet=True)
    with Session(engine) as s:
        settled = s.get(OrderSettlement, oid).journal_entry_id
        cid = s.scalar(select(ProviderConnection.id).where(ProviderConnection.enabled))
    restrict(engine, cid)  # a real failure was recorded right after the payment
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        delivery = s.get(PaidFulfillment, oid)
        assert delivery.state != "delivered" and delivery.first_problem_at is not None
        assert s.get(ServiceOrder, oid).status == "paid"
    assert panel.posts == 0
    with Session(engine) as s, s.begin():
        provider_compatibility.clear_restriction(s, phase2_owner.principal, cid, "create")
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


# ------------------------------------------------------------------ checks, scheduling, ops, API


def test_full_check_is_read_only_audited_and_serialized(engine, phase2_owner, prepared):  # noqa: F811
    panel, op, *_ = prepared
    provision(engine, panel, op)
    cid = connection_id(engine)
    posts, puts = panel.posts, panel.writes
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
    assert (panel.posts, panel.writes) == (posts, puts)
    result = view(engine, cid)
    assert all(status == ("compatible", None) for status in reads(result).values())
    assert writes(result)["create"] == "working"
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
        assert s.get(ProviderCapabilityResult, (cid, "groups", "")) is None  # not attempted


def test_new_version_brings_the_check_forward_within_a_short_guard(engine, prepared):  # noqa: F811
    panel, *_ = prepared
    cid = connection_id(engine)
    asyncio.run(provider_compatibility.run_check(engine, cid, panel.factory, trigger="auto"))
    with Session(engine) as s:
        connection = s.get(ProviderConnection, cid)
        endpoint, secret_ref = connection.endpoint, connection.secret_ref
    for checked_ago, version in ((timedelta(minutes=45), "5.6.0"), (timedelta(minutes=1), "5.7.0")):
        with Session(engine) as s, s.begin():
            row = s.get(ProviderCompatibility, cid)
            row.checked_at = datetime.now(UTC) - checked_ago
            row.next_check_at = datetime.now(UTC) + timedelta(hours=6)
            checked = row.checked_at
        provider_compatibility.note_version(engine, cid, endpoint, secret_ref, version)
        with Session(engine) as s:
            due = s.get(ProviderCompatibility, cid).next_check_at
        expected = max(
            datetime.now(UTC) + provider_compatibility.VERSION_GUARD,
            checked + provider_compatibility.VERSION_RECHECK_MIN,
        )
        # Never hours later, never before the guard: one prompt, bounded check.
        assert abs((due - expected).total_seconds()) < 5, (checked_ago, due, expected)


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


def test_results_never_cross_connections_and_removal_cascades(engine, phase2_owner, prepared):  # noqa: F811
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
    assert set(writes(second).values()) == {"allowed"}
    assert second["sync"] == {
        "attempt_at": None,
        "success_at": None,
        "error_code": None,
        "count": None,
    }
    assert other in provider_compatibility.due_connections(engine, limit=5)
    with Session(engine) as s, s.begin():
        s.get(ProviderCompatibility, cid).endpoint = "https://other-origin.example.test"
    moved = view(engine, cid)
    assert moved["observed_version"] is None and moved["stale"]
    assert {item["status"] for item in moved["reads"]} == {"stale"}
    assert cid in provider_compatibility.due_connections(engine, limit=5)
    with Session(engine) as s, s.begin():
        connection = s.get(ProviderConnection, other)
        provider_compatibility.record(
            s, connection, {"system": ("compatible", None)}, version="5.6.0", at=datetime.now(UTC)
        )
    restrict(engine, other)
    with Session(engine) as s, s.begin():
        assert provider_cutover.connection_removal_plan(s, other).outcome == "delete"
        provider_cutover.remove_connection(
            s, owner, other, expected_outcome="delete", reason="Synthetic cleanup"
        )
    with Session(engine) as s:
        assert s.get(ProviderCompatibility, other) is None
        assert s.get(ProviderCapabilityResult, (other, "create", "")) is None


def test_unusable_configuration_is_recorded_not_raised_every_sweep(engine, prepared):  # noqa: F811
    cid = connection_id(engine)

    def refused(endpoint, secret_ref):
        raise ProviderError(Code.AUTH_CONFIGURATION)

    assert asyncio.run(provider_compatibility.run_check(engine, cid, refused, trigger="auto"))
    result = view(engine, cid)
    assert reads(result)["system"] == ("permission_denied", "auth_configuration")
    assert result["next_check_at"] >= result["checked_at"] + provider_compatibility.CHECK_TTL


def test_admin_notices_name_the_problem_without_secrets(engine):
    from flexvpn.notifications import ADMIN_EVENTS

    claims = {
        "provider.capability_restricted": {
            "connection": "Main",
            "capability": "create",
            "code": "request_rejected",
            "plan": "plan-a (نسخهٔ 1)",
            "plans": "plan-a (نسخهٔ 1)",
            "plan_count": 1,
        },
        "provider.group_removed": {
            "connection": "Main",
            "group": "Germany",
            "external_id": "9",
            "plans": "plan-a، plan-b",
            "plan_count": 10,
            "open_orders": 2,
            "services": 3,
        },
        "provider.group_restored": {
            "connection": "Main",
            "group": "Germany",
            "external_id": "9",
            "plans": "",
            "plan_count": 0,
        },
    }
    with Session(engine) as s:
        for kind, payload in claims.items():
            text = ADMIN_EVENTS[kind].text(
                s, Claim(uuid4(), uuid4(), kind, "provider_group", UUID(int=1), payload, 1)
            )
            assert text and "Main" in text and KEY not in text and "secret://" not in text
            if payload["plan_count"]:
                assert "plan-a" in text
    restricted_text = ADMIN_EVENTS["provider.capability_restricted"].text(
        None,
        Claim(uuid4(), uuid4(), "x", "y", UUID(int=1), claims["provider.capability_restricted"], 1),
    )
    assert "برای پلن «plan-a (نسخهٔ 1)» روی همین پنل" in restricted_text
    assert "گروه" not in restricted_text
    removed = ADMIN_EVENTS["provider.group_removed"].text(
        None, Claim(uuid4(), uuid4(), "x", "y", UUID(int=1), claims["provider.group_removed"], 1)
    )
    assert "Germany" in removed and "۲" not in removed and "2 سفارش" in removed
    unknown = {**claims["provider.capability_restricted"], "capability": "reset_usage"}
    assert (
        ADMIN_EVENTS["provider.capability_restricted"].text(
            None, Claim(uuid4(), uuid4(), "x", "y", UUID(int=1), unknown, 1)
        )
        is None
    )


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
        body = checked.json()
        assert {item["capability"] for item in body["reads"]} == set(READ_CAPABILITIES)
        assert {item["capability"] for item in body["writes"]} == set(WRITE_CAPABILITIES)
        again = client.post(
            f"/admin/providers/connections/{cid}/compatibility/check", headers=headers
        )
        assert again.status_code == 409 and again.json()["detail"] == "compatibility_check_too_soon"
        listed = client.get("/admin/providers/compatibility")
        assert listed.status_code == 200 and listed.json()[0]["observed_version"] == "5.4.1"
        for secret in (KEY, LINK, "secret://", "X-Api-Key"):
            assert secret not in listed.text and secret not in checked.text
        clear = f"/admin/providers/connections/{cid}/compatibility/create/clear"
        nothing = client.post(clear, headers=headers)
        assert (
            nothing.status_code == 409 and nothing.json()["detail"] == "capability_not_restricted"
        )
        restrict(engine, UUID(cid))
        cleared = client.post(clear, headers=headers)
        assert cleared.status_code == 200 and writes(cleared.json())["create"] == "allowed"
        panel.status["/api/groups"] = 403
        failed = client.post(f"/admin/providers/connections/{cid}/groups/refresh", headers=headers)
        assert failed.status_code == 503 and failed.json()["detail"] == "missing_scope"
        groups_view = client.get(f"/admin/providers/connections/{cid}/groups")
        assert groups_view.status_code == 200 and groups_view.json()[0]["enabled"] is True
        reader, _ = make_admin(engine, [(P.PROVIDERS_READ, "global")])
        as_admin(client, reader)
        assert client.get("/admin/providers/compatibility").status_code == 200
        for path in (f"/admin/providers/connections/{cid}/compatibility/check", clear):
            assert client.post(path, headers=headers).status_code == 403, path
        nobody, _ = make_admin(engine, [])
        as_admin(client, nobody)
        assert client.get("/admin/providers/compatibility").status_code == 403
