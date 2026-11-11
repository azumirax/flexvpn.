"""Deterministic v5.4.1 transport with real PostgreSQL transactions; never live HTTP."""

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from catalog_fixtures import publish_version
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_pasarguard import KEY, LINK
from test_test_offers import claim, foundation  # noqa: F401

from flexvpn import inventory, provider_config, subscriptions, test_offers
from flexvpn import provisioning as p
from flexvpn.catalog import (
    CategoryInput,
    ProductInput,
    VersionInput,
    create_category,
    create_product,
)
from flexvpn.models import (
    AdminAuditLog,
    JournalEntry,
    ManualService,
    ProductInventory,
    ProviderBinding,
    ProviderConnection,
    ProviderGroup,
    ProviderOperation,
    ProviderPoll,
    ProvisioningProfile,
    ServiceOrder,
    Subscription,
    SubscriptionTerm,
    WalletHold,
)
from flexvpn.models import (
    TestGrantOperation as GrantOperation,
)
from flexvpn.providers.base import ProviderError
from flexvpn.providers.pasarguard import PasarGuardAdapter


class Panel:
    def __init__(self):
        self.users = {}
        self.posts = 0
        self.writes = 0
        self.lock = threading.Lock()
        self.disabled = False
        self.lost = False
        self.reject = None
        self.offline = False
        self.group_id = 9
        # Issue #83: the reported version (metadata) and per-path HTTP status overrides.
        self.version = "5.4.1"
        self.status: dict[str, int] = {}
        self.requests: list[tuple[str, str]] = []

    def factory(self, endpoint, secret_ref):
        return PasarGuardAdapter(
            endpoint,
            secret_ref,
            lambda _: SecretStr(KEY),
            transport=httpx.MockTransport(self.handle),
            attempts=1,
        )

    def handle(self, request):
        with self.lock:
            path = request.url.path
            if self.offline:
                raise httpx.ConnectError("offline")
            self.requests.append((request.method, path))
            if path in self.status:
                return httpx.Response(self.status[path])
            if path == "/api/system/resources":
                return httpx.Response(200, json={"version": self.version, "uptime_seconds": 1})
            group = {"id": self.group_id, "name": "Test", "is_disabled": self.disabled}
            if path == "/api/groups":
                return httpx.Response(200, json={"groups": [group], "total": 1})
            if path == "/api/group/9":
                return httpx.Response(200, json=group)
            if request.method == "POST" and path == "/api/user":
                self.posts += 1
                if self.reject:
                    return httpx.Response(self.reject)
                data = json.loads(request.content)
                if data["username"] in self.users:
                    return httpx.Response(409)
                user = {
                    **data,
                    "id": len(self.users) + 1,
                    "created_at": datetime.now(UTC).isoformat(),
                    "used_traffic": 0,
                    "lifetime_used_traffic": 0,
                    "online_at": None,
                    "subscription_url": LINK,
                }
                self.users[data["username"]] = user
                if self.lost:
                    self.lost = False
                    raise httpx.ReadTimeout("response lost after commit")
                return httpx.Response(201, json=user)
            if path.startswith("/api/user/by-username/"):
                user = self.users.get(path.rsplit("/", 1)[1])
                return httpx.Response(200, json=user) if user else httpx.Response(404)
            if path.startswith("/api/user/by-id/"):
                user = next(
                    (u for u in self.users.values() if str(u["id"]) == path.split("/")[4]), None
                )
                if not user:
                    return httpx.Response(404)
                if request.method == "DELETE":
                    del self.users[user["username"]]
                    return httpx.Response(204)
                if request.method == "PUT":
                    self.writes += 1
                    if self.reject:
                        return httpx.Response(self.reject)
                    body = json.loads(request.content)
                    if "status" in body:
                        user.update(body)
                        user["expire"] = None
                        user["on_hold_timeout"] = None
                        return httpx.Response(200, json=user)
                    disabled = body["disabled"]
                    user["status"] = (
                        "disabled"
                        if disabled
                        else ("on_hold" if user["expire"] is None else "active")
                    )
                return httpx.Response(200, json=user)
            pytest.fail(f"Unexpected synthetic request {request.method} {path}")


@pytest.fixture
def prepared(engine, phase2_owner, foundation):  # noqa: F811
    panel = Panel()
    user, profile_id, offers = foundation
    with Session(engine) as s, s.begin():
        profile = s.get(ProvisioningProfile, profile_id)
        asyncio.run(
            p.refresh_groups(
                s, phase2_owner.principal, profile.provider_connection_id, panel.factory
            )
        )
        test_offers.publish_terms(
            s,
            phase2_owner.principal,
            offers[0],
            test_offers.TermsInput(
                display_name="Technical test",
                profile_id=profile_id,
                traffic_bytes=1000000,
                duration_seconds=3600,
            ),
        )
    grant = claim(engine, user, offers[0])
    with Session(engine) as s, s.begin():
        op = p.prepare_test_grant(s, grant)
    return panel, op, grant, user, profile_id, offers


def details(engine, op):
    with Session(engine) as s:
        operation = s.get(ProviderOperation, op)
        sub = s.get(Subscription, operation.subscription_id)
        return operation.status, sub.id, sub.state, sub.provider_account_id, sub.expiry_at


def test_hourly_grant_delivery_replay_and_retained_id(engine, prepared):
    panel, op, grant, *_ = prepared
    asyncio.run(p.execute_operation(engine, op, panel.factory))
    asyncio.run(p.execute_operation(engine, op, panel.factory))
    with Session(engine) as s, s.begin():
        assert p.prepare_test_grant(s, grant) == op
    assert panel.posts == 1
    status, sid, state, external, expiry = details(engine, op)
    assert (status, state, external, expiry) == ("succeeded", "on_hold", "1", None)
    with Session(engine) as s:
        term = s.scalar(select(SubscriptionTerm).where(SubscriptionTerm.subscription_id == sid))
        assert term.duration_seconds == 3600 and term.duration_days is None
        assert s.scalar(select(func.count()).select_from(GrantOperation)) == 1


def test_lost_create_response_reconciles_without_duplicate(engine, prepared):
    panel, op, *_ = prepared
    panel.lost = True
    with pytest.raises(ProviderError, match="uncertain_mutation"):
        asyncio.run(p.execute_operation(engine, op, panel.factory))
    assert details(engine, op)[0] == "uncertain"
    asyncio.run(p.execute_operation(engine, op, panel.factory))
    assert details(engine, op)[0] == "succeeded" and panel.posts == 1


def test_concurrent_workers_create_one_user(engine, prepared):
    panel, op, *_ = prepared
    with ThreadPoolExecutor(2) as workers:

        def execute(_):
            try:
                asyncio.run(p.execute_operation(engine, op, panel.factory))
            except ValueError as error:
                assert str(error) == "Provider operation already in progress"

        list(workers.map(execute, range(2)))
    assert len(panel.users) == 1 and details(engine, op)[0] == "succeeded"


@pytest.mark.parametrize("failure", ["inactive", "mismatch", "offline", "unknown_user"])
def test_safety_blocks_before_create(engine, prepared, failure):
    panel, op, *_ = prepared
    if failure == "inactive":
        panel.disabled = True
    if failure == "mismatch":
        panel.group_id = 8
    if failure == "offline":
        panel.offline = True
    if failure == "unknown_user":
        # A binding frozen before P5 (or after a lost reply) is never re-allocated: a foreign
        # account under that exact name blocks the create.
        legacy = "fx_" + "0" * 29
        with Session(engine) as s, s.begin():
            p.bind_operation(s, s.get(ProviderOperation, op), username=legacy)
        panel.users[legacy] = {
            "id": 19,
            "username": legacy,
            "group_ids": [9],
            "note": "unrelated",
            "status": "on_hold",
            "created_at": datetime.now(UTC).isoformat(),
            "used_traffic": 0,
            "lifetime_used_traffic": 0,
            "online_at": None,
            "subscription_url": LINK,
            "data_limit": 1000000,
            "data_limit_reset_strategy": "no_reset",
            "expire": None,
            "on_hold_timeout": None,
            "on_hold_expire_duration": 3600,
        }
    with pytest.raises(ProviderError):
        asyncio.run(p.execute_operation(engine, op, panel.factory))
    assert panel.posts == 0 and panel.writes == 0
    assert details(engine, op)[0] != "succeeded"


def test_first_observed_traffic_syncs_provider_expiry_once(engine, prepared):
    panel, op, *_ = prepared
    asyncio.run(p.execute_operation(engine, op, panel.factory))
    _, sid, *_ = details(engine, op)
    online = datetime.now(UTC)
    expiry = online + timedelta(seconds=3600)
    user = next(iter(panel.users.values()))
    user.update(
        status="active",
        used_traffic=10,
        lifetime_used_traffic=10,
        online_at=online.isoformat(),
        expire=expiry.isoformat(),
        on_hold_expire_duration=None,
    )
    with Session(engine) as s, s.begin():
        s.get(ProviderPoll, sid).next_poll_at = datetime.now(UTC)
    asyncio.run(p.poll_subscription(engine, sid, panel.factory))
    asyncio.run(p.poll_subscription(engine, sid, panel.factory))
    with Session(engine) as s:
        sub = s.get(Subscription, sid)
        assert sub.state == "active" and sub.activation_at == online and sub.expiry_at == expiry


def test_no_traffic_or_outage_never_activates(engine, prepared):
    panel, op, *_ = prepared
    asyncio.run(p.execute_operation(engine, op, panel.factory))
    _, sid, *_ = details(engine, op)
    with Session(engine) as s, s.begin():
        s.get(ProviderPoll, sid).next_poll_at = datetime.now(UTC)
    panel.offline = True
    with pytest.raises(ProviderError):
        asyncio.run(p.poll_subscription(engine, sid, panel.factory))
    assert details(engine, op)[2] == "on_hold"


def test_disable_enable_and_exhaustion_block(engine, phase2_owner, prepared):
    panel, op, *_ = prepared
    asyncio.run(p.execute_operation(engine, op, panel.factory))
    _, sid, *_ = details(engine, op)
    with Session(engine) as s, s.begin():
        disable = subscriptions.request_disable(s, phase2_owner.principal, sid, uuid4()).id
    asyncio.run(p.execute_operation(engine, disable, panel.factory))
    assert details(engine, disable)[2] == "disabled"
    with Session(engine) as s, s.begin():
        enable = subscriptions.request_enable(s, phase2_owner.principal, sid, uuid4()).id
    asyncio.run(p.execute_operation(engine, enable, panel.factory))
    assert details(engine, enable)[2] == "on_hold"
    with Session(engine) as s, s.begin():
        disable = subscriptions.request_disable(s, phase2_owner.principal, sid, uuid4()).id
    asyncio.run(p.execute_operation(engine, disable, panel.factory))
    next(iter(panel.users.values())).update(used_traffic=1000000, lifetime_used_traffic=1000000)
    with Session(engine) as s, s.begin():
        enable = subscriptions.request_enable(s, phase2_owner.principal, sid, uuid4()).id
    writes = panel.writes
    with pytest.raises(ProviderError):
        asyncio.run(p.execute_operation(engine, enable, panel.factory))
    assert details(engine, enable)[2] == "disabled" and panel.writes == writes


@pytest.mark.parametrize("outcome", ["success", "rejected", "lost"])
def test_manual_inventory_and_zero_wallet(engine, phase2_owner, prepared, outcome):
    panel, _, _, user, profile, *_ = prepared
    with Session(engine) as s, s.begin():
        category = create_category(s, phase2_owner.principal, CategoryInput(name="Regular"))
        product = create_product(
            s, phase2_owner.principal, category.id, ProductInput(name="Day based")
        )
        publish_version(
            s,
            phase2_owner.principal,
            product.id,
            VersionInput(
                duration_days=30,
                traffic_bytes=1000000,
                selling_price_rials=10000,
                cost_per_gb_rials=100,
            ),
        )
        product_id = product.id
        inventory.configure(
            s,
            phase2_owner.principal,
            product_id,
            key="stock",
            data=inventory.InventoryInput(enabled=True, add_units=1),
        )
        data = p.ManualServiceInput(
            user_id=user, product_id=product_id, profile_id=profile, reason="Controlled test"
        )
        sid = p.create_manual_service(s, phase2_owner.principal, key="manual", data=data)
        assert p.create_manual_service(s, phase2_owner.principal, key="manual", data=data) == sid
        op = s.scalar(select(ProviderOperation.id).where(ProviderOperation.subscription_id == sid))
    # Later mapping selection cannot rewrite the immutable manual-service target.
    with Session(engine) as s, s.begin():
        from flexvpn.models import ProductProviderMapping

        term = s.scalar(select(SubscriptionTerm).where(SubscriptionTerm.subscription_id == sid))
        mapping = s.get(ProductProviderMapping, term.mapping_id)
        assert mapping.profile_id == profile
        # The panel identity binds only in the executor, from the subscription's frozen target.
        assert s.get(ProviderBinding, sid) is None
        assert (
            s.get(Subscription, sid).provider_connection_id
            == s.get(ProvisioningProfile, profile).provider_connection_id
        )
        mapping.enabled = False
    if outcome == "rejected":
        panel.reject = 422
    if outcome == "lost":
        panel.lost = True
    if outcome == "success":
        asyncio.run(p.execute_operation(engine, op, panel.factory))
    else:
        with pytest.raises(ProviderError):
            asyncio.run(p.execute_operation(engine, op, panel.factory))
    with Session(engine) as s:
        stock = s.get(ProductInventory, product_id)
        assert (stock.available, stock.reserved, stock.consumed) == {
            "success": (0, 0, 1),
            "rejected": (1, 0, 0),
            "lost": (0, 1, 0),
        }[outcome]
        assert s.scalar(select(func.count()).select_from(JournalEntry)) == 0
        assert s.scalar(select(func.count()).select_from(ServiceOrder)) == 0
        assert s.scalar(select(func.count()).select_from(WalletHold)) == 0
        assert s.scalar(select(func.count()).select_from(ManualService)) == 1
        assert s.scalar(
            select(AdminAuditLog.id).where(AdminAuditLog.action == "subscription.manual_created")
        )
        # Issue #95: the customer is told only after the panel confirmed the service.
        assert _manual_ready(s) == (1 if outcome == "success" else 0)
    if outcome == "lost":
        asyncio.run(p.execute_operation(engine, op, panel.factory))
        with Session(engine) as s:
            assert s.get(ProductInventory, product_id).consumed == 1
            assert _manual_ready(s) == 1
        assert panel.posts == 1
    if outcome != "rejected":
        from flexvpn import notifications
        from flexvpn.models import OutboxEvent
        from flexvpn.outbox import Claim

        with Session(engine) as s:
            event = s.scalar(
                select(OutboxEvent).where(OutboxEvent.event_type == "customer.manual_ready")
            )
            claim = Claim(event.id, uuid4(), event.event_type, "subscription", sid, {}, 0)
            recipient, key, context = notifications.CUSTOMER_EVENTS[event.event_type](s, claim)
        assert (recipient, key) == (user, "service_ready")
        assert context.buttons[0][0][0] == "مشاهده سرویس"


def _manual_ready(session):
    from flexvpn.models import OutboxEvent

    return session.scalar(
        select(func.count())
        .select_from(OutboxEvent)
        .where(OutboxEvent.event_type == "customer.manual_ready")
    )


def test_provider_success_local_failure_is_reconciled(engine, prepared, monkeypatch):
    panel, op, *_ = prepared
    original = subscriptions.apply_verified_operation_success

    def fail(*args, **kwargs):
        raise RuntimeError("simulated local commit boundary")

    monkeypatch.setattr(subscriptions, "apply_verified_operation_success", fail)
    with pytest.raises(RuntimeError):
        asyncio.run(p.execute_operation(engine, op, panel.factory))
    assert details(engine, op)[0] == "running" and panel.posts == 1
    monkeypatch.setattr(subscriptions, "apply_verified_operation_success", original)
    asyncio.run(p.execute_operation(engine, op, panel.factory))
    assert panel.posts == 1 and details(engine, op)[0] == "succeeded"


def test_missing_activation_expiry_fails_closed(engine, prepared):
    panel, op, *_ = prepared
    asyncio.run(p.execute_operation(engine, op, panel.factory))
    _, sid, *_ = details(engine, op)
    first_traffic = datetime.now(UTC)
    user = next(iter(panel.users.values()))
    user.update(
        status="active",
        used_traffic=1,
        lifetime_used_traffic=1,
        online_at=first_traffic.isoformat(),
        on_hold_expire_duration=None,
    )
    with Session(engine) as s, s.begin():
        s.get(ProviderPoll, sid).next_poll_at = datetime.now(UTC)
    with pytest.raises(ProviderError, match="unsupported"):
        asyncio.run(p.poll_subscription(engine, sid, panel.factory))
    assert details(engine, op)[2] == "on_hold"
    with Session(engine) as s, s.begin():
        poll = s.get(ProviderPoll, sid)
        assert poll.observed_activation_at == first_traffic
        poll.next_poll_at = datetime.now(UTC)
    expiry = first_traffic + timedelta(seconds=3600)
    user.update(online_at=datetime.now(UTC).isoformat(), expire=expiry.isoformat())
    asyncio.run(p.poll_subscription(engine, sid, panel.factory))
    with Session(engine) as s:
        sub = s.get(Subscription, sid)
        assert sub.activation_at == first_traffic and sub.expiry_at == expiry


def test_no_second_activation_event_and_60_second_spacing(engine, prepared):
    from flexvpn.models import OutboxEvent

    panel, op, *_ = prepared
    asyncio.run(p.execute_operation(engine, op, panel.factory))
    _, sid, *_ = details(engine, op)
    now = datetime.now(UTC)
    next(iter(panel.users.values())).update(
        status="active",
        used_traffic=1,
        lifetime_used_traffic=1,
        online_at=now.isoformat(),
        expire=(now + timedelta(seconds=3600)).isoformat(),
        on_hold_expire_duration=None,
    )
    with Session(engine) as s, s.begin():
        s.get(ProviderPoll, sid).next_poll_at = now
    asyncio.run(p.poll_subscription(engine, sid, panel.factory))
    with Session(engine) as s:
        next_due = s.get(ProviderPoll, sid).next_poll_at
        assert next_due >= now + timedelta(seconds=60)
    asyncio.run(p.poll_subscription(engine, sid, panel.factory))
    with Session(engine) as s, s.begin():
        s.get(ProviderPoll, sid).next_poll_at = datetime.now(UTC)
    asyncio.run(p.poll_subscription(engine, sid, panel.factory))
    with Session(engine) as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "subscription.activated")
            )
            == 1
        )


def test_reset_grant_delivers_distinct_user_without_duplicate_grants(
    engine, phase2_owner, prepared
):
    panel, op, grant, user, profile, offers = prepared
    asyncio.run(p.execute_operation(engine, op, panel.factory))
    with Session(engine) as s, s.begin():
        test_offers.reset(
            s,
            phase2_owner.principal,
            user,
            offer_id=offers[0],
            reason="Approved reset",
            key="reset",
        )
    second = claim(engine, user, offers[0])
    with Session(engine) as s, s.begin():
        other = p.prepare_test_grant(s, second)
    asyncio.run(p.execute_operation(engine, other, panel.factory))
    assert len(panel.users) == 2 and other != op
    with Session(engine) as s, s.begin():
        assert p.prepare_test_grant(s, second) == other


def test_group_refresh_failure_preserves_cache_but_never_authorizes_write(
    engine, phase2_owner, prepared
):
    panel, op, *_ = prepared
    panel.offline = True
    with Session(engine) as s, s.begin():
        connection = s.scalar(select(ProviderConnection.id))
        with pytest.raises(ProviderError):
            asyncio.run(p.refresh_groups(s, phase2_owner.principal, connection, panel.factory))
    with Session(engine) as s:
        assert s.scalar(select(ProviderGroup.enabled)) is True
    with pytest.raises(ProviderError):
        asyncio.run(p.execute_operation(engine, op, panel.factory))
    assert panel.posts == 0


def test_state_rejection_never_records_success(engine, phase2_owner, prepared):
    panel, op, *_ = prepared
    asyncio.run(p.execute_operation(engine, op, panel.factory))
    _, sid, *_ = details(engine, op)
    with Session(engine) as s, s.begin():
        other = subscriptions.request_disable(s, phase2_owner.principal, sid, uuid4()).id
    panel.reject = 422
    with pytest.raises(ProviderError):
        asyncio.run(p.execute_operation(engine, other, panel.factory))
    assert details(engine, other)[0] == "failed" and details(engine, other)[2] == "on_hold"


def test_new_admin_routes_require_session_csrf_and_manage_permission(
    engine, phase2_owner, phase2_browser, prepared
):
    from test_subscriptions import CSRF, restricted_admin

    from flexvpn.admin_auth import ADMIN_COOKIE

    _, op, _, user, profile, *_ = prepared
    _, sid, *_ = details(engine, op)
    actions = [
        (
            "/admin/subscriptions/manual",
            {
                "user_id": str(user),
                "product_id": str(uuid4()),
                "profile_id": str(profile),
                "reason": "test",
            },
        ),
        (f"/admin/subscriptions/{sid}/enable-intent", {"business_key": str(uuid4())}),
    ]
    for path, payload in actions:
        phase2_browser.cookies.clear()
        assert (
            phase2_browser.post(
                path, json=payload, headers={**CSRF, "Idempotency-Key": "check"}
            ).status_code
            == 401
        )
        phase2_browser.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
        assert (
            phase2_browser.post(
                path, json=payload, headers={"Idempotency-Key": "check"}
            ).status_code
            == 403
        )
    with Session(engine) as s, s.begin():
        denied = restricted_admin(s, [])
    phase2_browser.cookies.set(ADMIN_COOKIE, denied.credential.get_secret_value())
    for path, payload in actions:
        assert (
            phase2_browser.post(
                path, json=payload, headers={**CSRF, "Idempotency-Key": "check"}
            ).status_code
            == 403
        )


@pytest.mark.parametrize(
    "problem",
    [
        "profile",
        "group",
        "inactive_group",
        "missing_group",
        "mapping",
        "missing_profile",
        "inactive_profile",
    ],
)
def test_manual_rejects_incompatible_product_selection(engine, phase2_owner, prepared, problem):
    from flexvpn.models import ProductProviderMapping

    _, _, _, user, profile_id, *_ = prepared
    with Session(engine) as s, s.begin():
        profile = s.get(ProvisioningProfile, profile_id)
        category = create_category(s, phase2_owner.principal, CategoryInput(name="Mapped"))
        product = create_product(
            s, phase2_owner.principal, category.id, ProductInput(name="Manual")
        )
        version = publish_version(
            s,
            phase2_owner.principal,
            product.id,
            VersionInput(
                duration_days=30,
                traffic_bytes=1000000,
                selling_price_rials=10000,
                cost_per_gb_rials=0,
            ),
        )
        mapping = s.scalar(
            select(ProductProviderMapping).where(
                ProductProviderMapping.product_version_id == version.id,
                ProductProviderMapping.enabled,
            )
        )
        if problem == "missing_profile":
            mapping.enabled = False
            s.flush()
            mapping = provider_config.create_mapping(
                s, phase2_owner.principal, version.id, profile.provider_group_id
            )
        product_id, mapping_id, group_id = product.id, mapping.id, profile.provider_group_id
        other = ProvisioningProfile(
            label="Other",
            provider_connection_id=profile.provider_connection_id,
            provider_group_id=group_id,
        )
        s.add(other)
        s.flush()
        supplied = other.id if problem == "profile" else profile_id
        if problem == "inactive_profile":
            profile.enabled = False
        elif problem == "mapping":
            mapping.enabled = False
        elif problem == "inactive_group":
            s.get(ProviderGroup, group_id).enabled = False
        elif problem == "missing_group":
            profile.provider_group_id = None
        elif problem == "group":
            group = ProviderGroup(
                provider_connection_id=profile.provider_connection_id,
                name="Different",
                external_id="different",
                verified_origin="https://vpn.example.test",
                verified_at=datetime.now(UTC),
            )
            s.add(group)
            s.flush()
            profile.provider_group_id = group.id
    with Session(engine) as s, pytest.raises(ValueError), s.begin():
        p.create_manual_service(
            s,
            phase2_owner.principal,
            key="reject-manual",
            data=p.ManualServiceInput(
                user_id=user, product_id=product_id, profile_id=supplied, reason="Synthetic"
            ),
        )
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ManualService)) == 0
        assert s.scalar(select(func.count()).select_from(WalletHold)) == 0
        assert s.get(ProductProviderMapping, mapping_id) is not None
