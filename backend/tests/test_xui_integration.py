# ruff: noqa: F811
"""X-UI inside FlexVPN's real flows (Issue #101 stage B): real PostgreSQL transactions and a
synthetic 3x-ui v2.8.11 transport (`test_xui.Panel`). Never live HTTP; the real-panel lab results
are in docs/XUI_CONTRACT.md."""

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from paid_fixtures import create_order
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_catalog import TERMS
from test_live_provisioning import Panel as PasarGuardPanel
from test_orders_wallet import credit, data, make_order  # noqa: F401
from test_xui import PASSWORD, Panel, resolve

from flexvpn import (
    catalog,
    orders,
    paid_checkout,
    paid_fulfillment,
    provider_config,
    provisioning,
    service_lifecycle,
    subscriptions,
    test_offers,
    xui_service,
)
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.link_rotation import request_rotation
from flexvpn.models import (
    PaidMutationDispatch,
    Product,
    ProductProviderMapping,
    ProductVersion,
    ProviderBinding,
    ProviderConnection,
    ProviderGroup,
    ProviderOperation,
    ProviderPoll,
    ProvisioningProfile,
    ServiceOrder,
    ServiceRevocation,
    Subscription,
    TestOffer,
    XuiPendingIdentity,
)
from flexvpn.providers.base import ProviderError
from flexvpn.providers.base import ProviderErrorCode as Code

URL = "https://panel.example.test/base"
GIB = 1024**3


class XuiPanel(Panel):
    """The stage A synthetic panel for any number of clients, with the traffic job's effect."""

    def __init__(self) -> None:
        super().__init__()
        self.offline = False
        # A VLESS inbound beside the Shadowsocks one: listed, never a sellable destination.
        self.extra = {**self.inbound, "id": 4, "protocol": "vless", "tag": "inbound-443"}

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.offline:
            raise httpx.ConnectError("offline")
        if request.url.path.endswith("/panel/api/inbounds/list"):
            self.calls.append(request)
            extra = {**self.extra, "settings": json.dumps({"clients": []})}
            return self.ok([self.inbound_obj(), extra])
        return super().handler(request)

    def write(self, path: str, form: dict[str, str]) -> httpx.Response:
        prefix = "/panel/api/inbounds/3/delClient/"
        if path.startswith(prefix):
            email = path.removeprefix(prefix)
            self.clients = [c for c in self.clients if c["email"] != email]
            self.rows.pop(email, None)
            return self.ok()
        return super().write(path, form)

    def posts(self, kind: str) -> int:
        return sum(1 for r in self.calls if r.method == "POST" and kind in r.url.path)

    def traffic(self, email: str, amount: int) -> None:
        """What the 10-second job does: count bytes and start a waiting validity."""
        now = int(datetime.now(UTC).timestamp() * 1000)
        row = self.rows[email]
        row["down"] += amount
        row["allTime"] += amount
        row["lastOnline"] = now
        client = next(c for c in self.clients if c["email"] == email)
        if client["expiryTime"] < 0:
            client["expiryTime"] = row["expiryTime"] = now - client["expiryTime"]

    def client(self, email: str) -> dict[str, object]:
        return next(c for c in self.clients if c["email"] == email)


@pytest.fixture
def xui(engine, data, phase2_owner, monkeypatch):
    """One X-UI connection taking new services with its synchronized inbound, the catalog's
    product mapped to it, and one unpaid purchase order."""
    panel = XuiPanel()
    monkeypatch.setenv("XUI_PANEL_URL", URL)
    monkeypatch.setenv("XUI_USERNAME", "admin")
    monkeypatch.setenv("XUI_PASSWORD", PASSWORD)
    monkeypatch.setattr(xui_service, "TRANSPORT", httpx.MockTransport(panel.handler))
    monkeypatch.setattr(xui_service, "RESOLVER", resolve)
    with Session(engine) as s, s.begin():
        connection = provider_config.create_connection(
            s,
            phase2_owner.principal,
            provider_config.ConnectionInput(
                provider_type="xui",
                name="X-UI",
                endpoint=URL + "/",
                secret_ref=xui_service.SECRET_REF,
            ),
        )
        assert connection.new_services and connection.endpoint == URL
        groups = asyncio.run(provisioning.refresh_groups(s, phase2_owner.principal, connection.id))
        sellable = [g for g in groups if g.enabled]
        assert len(groups) == 1 and len(sellable) == 1  # the VLESS inbound is not a destination
        group = sellable[0]
        profile = ProvisioningProfile(
            label="Germany", provider_connection_id=connection.id, provider_group_id=group.id
        )
        s.add(profile)
        s.flush()
        for mapping in s.scalars(
            select(ProductProviderMapping).where(
                ProductProviderMapping.product_version_id == data.version_id,
                ProductProviderMapping.enabled,
            )
        ):
            mapping.enabled = False
        s.flush()
        provider_config.create_mapping(
            s, phase2_owner.principal, data.version_id, group.id, profile_id=profile.id
        )
        order = make_order(s, data)
        return panel, order.id, group.id, profile.id, connection.id


def buy(engine, data, order_id, key="fund"):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=500001)
    asyncio.run(
        paid_checkout.fund_order(
            engine, data.actor, order_id, key=key, mode=orders.FundingMode.CASH
        )
    )


def deliver(engine) -> None:
    with xui_service.writer_scope():
        paid_fulfillment.maintenance(engine)


def service(engine) -> Subscription:
    with Session(engine, expire_on_commit=False) as s:
        sub = s.scalar(select(Subscription).order_by(Subscription.created_at.desc()))
        assert sub is not None
        return sub


def poll(engine, sid) -> None:
    with Session(engine) as s, s.begin():
        s.get(ProviderPoll, sid).next_poll_at = datetime.now(UTC)
    asyncio.run(provisioning.poll_subscription(engine, sid))


def renew(engine, data, sid, key) -> tuple[object, ProviderOperation]:
    with Session(engine) as s, s.begin():
        order = create_order(
            s,
            data.actor,
            key=key,
            data=orders.OrderInput(
                product_id=data.product_id,
                beneficiary_user_id=data.actor.user_id,
                kind="renewal",
                target_subscription_id=sid,
            ),
        )
        oid = order.id
    buy(engine, data, oid, key=f"{key}-fund")
    deliver(engine)
    with Session(engine, expire_on_commit=False) as s:
        op = s.scalar(select(ProviderOperation).where(ProviderOperation.business_key == oid))
        return oid, op


def test_purchase_links_first_use_and_renewal_keep_usage(engine, data, xui):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    assert sub.state == "on_hold" and sub.provider_account_id
    email = sub.provider_account_id
    client = panel.client(email)
    with Session(engine) as s:
        binding = s.get(ProviderBinding, sub.id)
        version = s.get(ProductVersion, data.version_id)
        # Identity frozen before the write; the key row is gone once the create was verified.
        assert binding.username == email and client["comment"] == binding.ownership_marker
        assert s.scalar(select(func.count()).select_from(XuiPendingIdentity)) == 0
    assert client["totalGB"] == version.traffic_bytes
    assert client["expiryTime"] == -version.duration_days * 86400 * 1000
    assert client["method"] == "aes-256-gcm" and client["reset"] == 0
    assert panel.posts("addClient") == 1

    links = asyncio.run(service_lifecycle.access_link(engine, data.actor, sub.id))
    assert links.xui and links.subscription and links.config
    assert links.subscription.get_secret_value().endswith(client["subId"])
    assert links.config.get_secret_value().startswith("ss://")
    assert service(engine).state == "on_hold"  # reading links never starts the validity

    panel.traffic(email, 3 * GIB)
    poll(engine, sub.id)
    active = service(engine)
    assert active.state == "active" and active.expiry_at is not None

    _, op = renew(engine, data, sub.id, "renew-active")
    assert op.status == "succeeded"
    client = panel.client(email)
    remaining = version.traffic_bytes - 3 * GIB
    assert client["totalGB"] == 3 * GIB + remaining + version.traffic_bytes
    assert panel.rows[email]["down"] == 3 * GIB  # usage is never reset by a renewal
    renewed = service(engine)
    expected = datetime.now(UTC) + timedelta(days=version.duration_days)
    assert abs((renewed.expiry_at - expected).total_seconds()) < 30  # the new plan duration


def test_lost_renewal_reply_is_reconciled_without_a_second_increase(engine, data, xui):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    panel.traffic(sub.provider_account_id, GIB)
    poll(engine, sub.id)
    panel.fail_write = "lost"
    oid, op = renew(engine, data, sub.id, "renew-lost")
    assert op.status == "uncertain"
    with Session(engine) as s:
        assert s.get(PaidMutationDispatch, (op.id, "renew")) is not None
    limit = panel.client(sub.provider_account_id)["totalGB"]
    panel.fail_write = None
    updates = panel.posts("updateClient")
    with xui_service.writer_scope():
        asyncio.run(paid_fulfillment.execute_paid_order(engine, oid))
    with Session(engine) as s:
        assert s.get(ProviderOperation, op.id).status == "succeeded"
    assert panel.posts("updateClient") == updates  # read first: already applied, nothing sent
    assert panel.client(sub.provider_account_id)["totalGB"] == limit


@pytest.mark.parametrize("state", ["on_hold", "expired", "disabled", "exhausted"])
def test_renewal_follows_the_policy_for_each_state(engine, data, xui, phase2_owner, state):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    email = sub.provider_account_id
    with Session(engine) as s:
        version = s.get(ProductVersion, data.version_id)
    days = version.duration_days * 86400 * 1000
    if state in ("expired", "exhausted"):
        panel.traffic(email, version.traffic_bytes if state == "exhausted" else GIB)
        if state == "expired":  # a validity that ends one second after its first use
            soon = int(datetime.now(UTC).timestamp() * 1000) + 1000
            panel.client(email)["expiryTime"] = panel.rows[email]["expiryTime"] = soon
        poll(engine, sub.id)
    if state == "expired":
        time.sleep(1.1)
        with Session(engine) as s, s.begin():
            subscriptions.expire_subscription(s, sub.id, effective_at=datetime.now(UTC))
    if state == "disabled":
        with Session(engine) as s, s.begin():
            off = subscriptions.request_disable(s, phase2_owner.principal, sub.id, uuid4()).id
        with xui_service.writer_scope():
            asyncio.run(provisioning.execute_operation(engine, off))
        assert service(engine).state == "disabled"
    used = panel.rows[email]["down"]
    _, op = renew(engine, data, sub.id, f"renew-{state}")
    assert op.status == "succeeded"
    client = panel.client(email)
    remaining = max(version.traffic_bytes - used, 0)
    assert client["totalGB"] == used + remaining + version.traffic_bytes
    assert panel.rows[email]["down"] == used
    renewed = service(engine)
    if state == "exhausted":
        assert renewed.state == "active" and client["expiryTime"] > 0
    elif state == "disabled":
        # Stays disabled; the validity waits for the first use after an authorized re-enable.
        assert renewed.state == "disabled" and client["enable"] is False
        assert client["expiryTime"] == -days
        with Session(engine) as s, s.begin():
            on = subscriptions.request_enable(s, phase2_owner.principal, sub.id, uuid4()).id
        with xui_service.writer_scope():
            asyncio.run(provisioning.execute_operation(engine, on))
        assert service(engine).state == "on_hold" and panel.client(email)["enable"] is True
    else:
        assert renewed.state == "on_hold" and client["expiryTime"] == -days


def test_writes_only_in_the_ops_executor(engine, data, xui):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    with pytest.raises(ProviderError) as error:
        asyncio.run(paid_fulfillment.execute_paid_order(engine, order_id))
    assert error.value.code == Code.CAPABILITY_RESTRICTED
    with Session(engine) as s:
        op = s.scalar(select(ProviderOperation).where(ProviderOperation.business_key == order_id))
        assert op is None or op.status == "pending"
    assert panel.posts("addClient") == 0
    deliver(engine)
    assert service(engine).state == "on_hold" and panel.posts("addClient") == 1


def test_lost_create_reply_retries_with_the_same_identity(engine, data, xui):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    panel.fail_write = "lost"
    deliver(engine)
    with Session(engine) as s:
        op = s.scalar(select(ProviderOperation).where(ProviderOperation.business_key == order_id))
        assert op.status == "uncertain"
        pending = s.get(XuiPendingIdentity, op.id)
        assert pending is not None  # kept until the uncertain create is settled
        key, sub_id = pending.client_key, pending.sub_id
        unconfirmed = s.get(Subscription, op.subscription_id).id
    # No link, config or QR before the create is verified and recorded.
    with pytest.raises(LookupError):
        asyncio.run(service_lifecycle.access_link(engine, data.actor, unconfirmed))
    panel.fail_write = None
    with xui_service.writer_scope():
        asyncio.run(paid_fulfillment.execute_paid_order(engine, order_id))
    sub = service(engine)
    assert sub.state == "on_hold" and panel.posts("addClient") == 1
    client = panel.client(sub.provider_account_id)
    assert (client["password"], client["subId"]) == (key, sub_id)
    assert len([c for c in panel.clients if c["comment"]]) == 1


def test_one_link_failing_never_hides_the_other(engine, data, xui):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    panel.sub_body = "ss://a\nss://b\n"  # ambiguous config: never the first line blindly
    links = asyncio.run(service_lifecycle.access_link(engine, data.actor, sub.id))
    assert links.subscription is not None and links.config is None
    assert links.config_error == "config_ambiguous"
    panel.sub_body = None  # «دریافت دوباره»: only reads again, never creates or charges
    adds = panel.posts("addClient")
    links = asyncio.run(service_lifecycle.access_link(engine, data.actor, sub.id))
    assert links.config is not None and panel.posts("addClient") == adds
    stranger = VerifiedCustomerPrincipal(data.recipient.user_id)
    with pytest.raises((LookupError, PermissionError, ValueError)):
        asyncio.run(service_lifecycle.access_link(engine, stranger, sub.id))


def test_rotation_and_deletion_touch_only_this_client(engine, data, xui):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    email = sub.provider_account_id
    before = dict(panel.client(email))
    with Session(engine) as s, s.begin():
        rotation = request_rotation(s, data.actor, sub.id, key="rotate")
        op = s.get(ProviderOperation, rotation)
        op_id = op.id if op is not None else None
    with Session(engine) as s:
        op_id = op_id or s.scalar(
            select(ProviderOperation.id).where(
                ProviderOperation.subscription_id == sub.id,
                ProviderOperation.operation_type == "rotate_link",
            )
        )
    with xui_service.writer_scope():
        asyncio.run(provisioning.execute_operation(engine, op_id))
    after = panel.client(email)
    assert after["password"] != before["password"] and after["subId"] != before["subId"]
    assert (after["totalGB"], after["expiryTime"]) == (before["totalGB"], before["expiryTime"])
    seed = panel.client("seed0001")
    with Session(engine) as s, s.begin():
        service_lifecycle.request_deletion(s, data.actor, sub.id)
    with xui_service.writer_scope():
        assert asyncio.run(service_lifecycle.revoke_provider(engine, sub.id)) == "succeeded"
    assert all(c["email"] != email for c in panel.clients) and email not in panel.rows
    assert panel.client("seed0001") == seed  # another client is never touched
    with Session(engine) as s:
        assert s.get(ServiceRevocation, sub.id).status == "succeeded"


def test_product_test_uses_the_product_destination_and_is_independent(
    engine, data, xui, phase2_owner
):
    panel, _order, group_id, profile_id, _ = xui
    with Session(engine) as s, s.begin():
        offer = test_offers.create_offer(
            s,
            phase2_owner.principal,
            test_offers.CreateOfferInput(
                product_id=data.product_id,
                terms=test_offers.TermsInput(
                    display_name="تست آلمان", traffic_bytes=GIB, duration_seconds=3600
                ),
            ),
        )
        offer_id = offer.id
        with pytest.raises(ValueError):
            with s.begin_nested():
                test_offers.create_offer(
                    s,
                    phase2_owner.principal,
                    test_offers.CreateOfferInput(
                        product_id=data.product_id,
                        terms=test_offers.TermsInput(
                            display_name="دوباره", traffic_bytes=GIB, duration_seconds=3600
                        ),
                    ),
                )
    with Session(engine) as s, s.begin():
        grant = test_offers.claim(s, data.actor, offer_id, source_id=uuid4())
        assert grant.profile_id == profile_id and grant.provider_group_id == group_id
        grant_id = grant.id
    with Session(engine) as s, s.begin():
        op = provisioning.prepare_test_grant(s, grant_id)
    with xui_service.writer_scope():
        asyncio.run(provisioning.execute_operation(engine, op))
    trial = service(engine)
    assert trial.kind == "trial" and trial.state == "on_hold"
    assert panel.client(trial.provider_account_id)["totalGB"] == GIB
    with Session(engine) as s, s.begin():
        s.get(TestOffer, offer_id).enabled = False  # turning it off keeps delivered tests
    with Session(engine) as s:
        assert s.get(Subscription, trial.id).state == "on_hold"
        with pytest.raises(ValueError, match="Offer unavailable"):
            test_offers.claim(s, data.actor, offer_id, source_id=uuid4())


def test_pasarguard_and_xui_sell_independently(engine, data, xui, phase2_owner):
    """One PasarGuard and one X-UI connection take new services at the same time; switching or
    losing one never stops the other."""
    xui_panel, xui_order, *_ = xui
    pg = PasarGuardPanel()
    with Session(engine) as s, s.begin():
        connection = s.scalar(
            select(ProviderConnection).where(ProviderConnection.provider_type == "pasarguard")
        )
        assert connection.new_services  # the PasarGuard panel keeps selling beside X-UI
        assert (
            s.scalar(
                select(func.count())
                .select_from(ProviderConnection)
                .where(ProviderConnection.new_services)
            )
            == 2
        )
        asyncio.run(
            provisioning.refresh_groups(s, phase2_owner.principal, connection.id, pg.factory)
        )
        group = s.scalar(
            select(ProviderGroup).where(ProviderGroup.provider_connection_id == connection.id)
        )
        profile = s.scalar(
            select(ProvisioningProfile).where(ProvisioningProfile.provider_group_id == group.id)
        )
        product = catalog.create_product(
            s,
            phase2_owner.principal,
            s.get(Product, data.product_id).category_id,
            catalog.ProductInput(name="پلن پاسارگارد"),
        )
        catalog.publish_version(
            s,
            phase2_owner.principal,
            product.id,
            catalog.VersionInput(**TERMS, profile_id=profile.id, activate_product=True),
        )
        pg_order = create_order(
            s,
            data.actor,
            key="pg-order",
            data=orders.OrderInput(product_id=product.id, beneficiary_user_id=data.actor.user_id),
        ).id
    with Session(engine) as s, s.begin():
        credit(s, data, cash=2_000_000)
    for oid, key, factory in ((xui_order, "x", None), (pg_order, "p", pg.factory)):
        asyncio.run(
            paid_checkout.fund_order(
                engine,
                data.actor,
                oid,
                key=key,
                mode=orders.FundingMode.CASH,
                **({"factory": factory} if factory else {}),
            )
        )
    xui_panel.offline = True  # the X-UI panel is down: PasarGuard sales still complete
    with xui_service.writer_scope():
        paid_fulfillment.maintenance(engine, pg.factory)
    with Session(engine) as s:
        states = {
            o.id: s.scalar(
                select(ProviderOperation.status).where(ProviderOperation.business_key == o.id)
            )
            for o in s.scalars(select(ServiceOrder))
        }
    assert states[pg_order] == "succeeded" and states[xui_order] != "succeeded"
    assert len(pg.users) == 1 and xui_panel.posts("addClient") == 0


def test_destination_change_applies_to_new_sales_only(engine, data, xui, phase2_owner):
    panel, order_id, group_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    pg = PasarGuardPanel()
    with Session(engine) as s, s.begin():
        connection = s.scalar(
            select(ProviderConnection).where(ProviderConnection.provider_type == "pasarguard")
        )
        asyncio.run(
            provisioning.refresh_groups(s, phase2_owner.principal, connection.id, pg.factory)
        )
        target = s.scalar(
            select(ProviderGroup.id).where(ProviderGroup.provider_connection_id == connection.id)
        )
        version = catalog.change_destination(s, phase2_owner.principal, data.product_id, target)
        assert version.is_current and version.id != data.version_id
        version_id = version.id
    with Session(engine) as s:
        assert s.get(Subscription, sub.id).provider_group_id == group_id
        mapping = s.scalar(
            select(ProductProviderMapping).where(
                ProductProviderMapping.product_version_id == version_id
            )
        )
        assert mapping.provider_group_id == target


def test_telegram_admin_chooses_an_inbound_with_the_shared_backend_path(
    engine, data, xui, bootstrap_config
):
    """«مقصد فروش محصولات»: the same `catalog.change_destination` as Flex OS, with RBAC; the
    X-UI inbound list can be fetched again from Telegram."""
    from test_telegram_admin_quick import customer, owner_principal

    from flexvpn.telegram_bot.domain import BotDomain

    panel, _order, group_id, *_ = xui
    domain = BotDomain(engine, bootstrap_config)
    owner = owner_principal(engine, bootstrap_config)
    products, total = domain.destination_products(owner, 0)
    assert total >= 1 and any(item.id == data.product_id for item in products)
    product, choices, _ = domain.destination_choices(owner, data.product_id, 0)
    xui_choices = [item for item in choices if item.provider_type == "xui"]
    assert [item.id for item in xui_choices] == [group_id]
    assert product.destination == xui_choices[0].name
    pg = next(item for item in choices if item.provider_type == "pasarguard")
    assert domain.set_destination(owner, data.product_id, pg.id) == pg.name
    assert domain.destination_choices(owner, data.product_id, 0)[0].destination == pg.name
    assert domain.set_destination(owner, data.product_id, group_id) == xui_choices[0].name
    assert asyncio.run(domain.sync_xui_destinations(owner)) == 1
    from flexvpn.admin_sessions import AuthenticationRequired

    stranger = customer(engine, 777000111)
    with pytest.raises((AuthenticationRequired, PermissionError)):
        domain.destination_products(stranger, 0)


def test_compatibility_check_and_readiness_are_per_panel(engine, data, xui, phase2_owner):
    """The X-UI check makes only real reads (login and subscription settings, inbound list, one
    inbound); a disabled subscription service is shown to the admin and holds back X-UI writes
    only, never PasarGuard's."""
    from flexvpn import ops, provider_compatibility

    panel, _order, _group, _profile, connection_id = xui
    asyncio.run(
        provider_compatibility.run_check(
            engine, connection_id, provisioning.runtime_adapter, trigger="auto"
        )
    )
    with Session(engine) as s:
        view = provider_compatibility.view(s, s.get(ProviderConnection, connection_id))
    reads = {item["capability"]: item["status"] for item in view["reads"]}
    assert reads == {
        "system": "compatible",
        "groups": "compatible",
        "group": "compatible",
        "account": "not_tested",
    }
    assert view["last_error_code"] is None and "next_plan" not in str(view["writes"])
    assert "xui" in ops.ready_types(engine)
    writes = [r for r in panel.calls if r.method == "POST" and "/panel/api/" in r.url.path]
    assert writes == []  # a check never writes
    panel.defaults["subEnable"] = False
    with Session(engine) as s, s.begin():
        from flexvpn.models import ProviderCompatibility

        s.get(ProviderCompatibility, connection_id).next_check_at = datetime.now(UTC)
    xui_service._POOLS.clear()
    from flexvpn.providers import xui as adapter_module

    adapter_module._SESSIONS.clear()  # settings are cached per session for 5 minutes
    asyncio.run(
        provider_compatibility.run_check(
            engine, connection_id, provisioning.runtime_adapter, trigger="auto"
        )
    )
    with Session(engine) as s:
        view = provider_compatibility.view(s, s.get(ProviderConnection, connection_id))
    assert view["last_error_code"] == "subscription_disabled"
    assert "xui" not in ops.ready_types(engine)


def _refund(engine, owner, order_id) -> UUID:
    from flexvpn import refunds
    from flexvpn.models import RefundCase

    with Session(engine) as s, s.begin():
        refunds.publish_policy(
            s,
            owner.principal,
            key=str(uuid4()),
            data=refunds.PolicyInput(enabled=True, traffic_bytes=10 * GIB),
        )
    with Session(engine) as s, s.begin():
        rid = refunds.request_refund(s, owner.principal, order_id, key=str(uuid4()))
        if s.get(RefundCase, rid).state == "PENDING_REVIEW":
            refunds.review_refund(s, owner.principal, rid, key=str(uuid4()), approve=True)
        assert s.get(RefundCase, rid).state == "COMPLETED"
        return rid


def test_renewal_is_not_paid_for_when_its_client_cannot_be_renewed(engine, data, xui):
    """Before any money: the client must still exist with its ownership marker on a sellable
    inbound with the same identity."""
    from flexvpn.models import JournalEntry, WalletHold

    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    for problem in ("deleted", "inbound_off", "foreign"):
        with Session(engine) as s, s.begin():
            oid = create_order(
                s,
                data.actor,
                key=f"renew-{problem}",
                data=orders.OrderInput(
                    product_id=data.product_id,
                    beneficiary_user_id=data.actor.user_id,
                    kind="renewal",
                    target_subscription_id=sub.id,
                ),
            ).id
            credit(s, data, cash=500001)
        saved = [dict(c) for c in panel.clients], dict(panel.rows), dict(panel.inbound)
        if problem == "deleted":
            panel.clients = [c for c in panel.clients if c["email"] != sub.provider_account_id]
        elif problem == "inbound_off":
            panel.inbound["enable"] = False
        else:
            panel.client(sub.provider_account_id)["comment"] = "flexvpn:" + str(uuid4())
        with Session(engine) as s:
            before = (
                s.scalar(select(func.count()).select_from(WalletHold)),
                s.scalar(select(func.count()).select_from(JournalEntry)),
            )
        with pytest.raises(paid_checkout.ProviderUnavailable):
            asyncio.run(
                paid_checkout.fund_order(
                    engine, data.actor, oid, key=f"f-{problem}", mode=orders.FundingMode.CASH
                )
            )
        with Session(engine) as s:
            after = (
                s.scalar(select(func.count()).select_from(WalletHold)),
                s.scalar(select(func.count()).select_from(JournalEntry)),
            )
        assert after == before  # nothing reserved or posted
        panel.clients, panel.rows, panel.inbound = saved
    assert panel.posts("updateClient") == 0


def test_refunded_purchase_removes_the_client(engine, data, xui, phase2_owner):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    poll(engine, sub.id)
    email = sub.provider_account_id
    seed = dict(panel.client("seed0001"))
    rid = _refund(engine, phase2_owner, order_id)
    assert not asyncio.run(xui_service.reconcile_refund(engine, sub.id, rid))  # not ops: later
    with xui_service.writer_scope():
        assert asyncio.run(xui_service.reconcile_refund(engine, sub.id, rid))
        assert asyncio.run(xui_service.reconcile_refund(engine, sub.id, rid))  # idempotent
    assert all(c["email"] != email for c in panel.clients) and email not in panel.rows
    assert panel.client("seed0001") == seed
    with Session(engine) as s:
        assert s.get(ProviderPoll, sub.id) is None
        assert s.get(Subscription, sub.id) is not None  # FlexVPN history stays


def test_refunded_renewal_restores_the_earlier_rights_and_keeps_usage(
    engine, data, xui, phase2_owner
):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    email = sub.provider_account_id
    panel.traffic(email, GIB)
    poll(engine, sub.id)
    before = dict(panel.client(email))
    renewal_order, op = renew(engine, data, sub.id, "renew-refund")
    assert op.status == "succeeded" and panel.client(email)["totalGB"] > before["totalGB"]
    panel.traffic(email, GIB // 2)  # used after the renewal: counts against the earlier rights
    poll(engine, sub.id)
    rid = _refund(engine, phase2_owner, renewal_order)
    with xui_service.writer_scope():
        assert asyncio.run(xui_service.reconcile_refund(engine, sub.id, rid))
    after = panel.client(email)
    assert (after["totalGB"], after["expiryTime"]) == (before["totalGB"], before["expiryTime"])
    assert panel.rows[email]["down"] == GIB + GIB // 2  # usage never reset
    updates = panel.posts("updateClient")
    with xui_service.writer_scope():
        assert asyncio.run(xui_service.reconcile_refund(engine, sub.id, rid))
    assert panel.posts("updateClient") == updates  # already restored: nothing sent
    poll(engine, sub.id)
    with Session(engine) as s:
        current = s.get(Subscription, sub.id)
        assert current.state == "active" and current.last_error_code is None


def test_writes_to_one_panel_never_overlap_across_processes(engine, xui):
    """A second executor (e.g. one replacing a process that lost its lock) waits for the
    panel write lock; reads never take it."""
    import threading

    panel, *_ = xui
    held, release = threading.Event(), threading.Event()

    def other_process() -> None:
        async def hold() -> None:
            async with xui_service.panel_write_lock(engine, URL):
                held.set()
                await asyncio.to_thread(release.wait, 10)

        asyncio.run(hold())

    worker = threading.Thread(target=other_process)
    worker.start()
    assert held.wait(10)

    async def second() -> float:
        started = asyncio.get_running_loop().time()
        async with xui_service.panel_write_lock(engine, URL + "/"):
            return asyncio.get_running_loop().time() - started

    timer = threading.Timer(0.5, release.set)
    timer.start()
    waited = asyncio.run(second())
    worker.join()
    assert waited >= 0.4
    assert asyncio.run(xui_service.adapter(URL, xui_service.SECRET_REF).all_inbounds())


def _run_refund_events(engine) -> int:
    from flexvpn.outbox import claim_events

    claims = claim_events(
        engine,
        limit=20,
        lease=xui_service.REFUND_LEASE,
        event_types=(xui_service.REFUND_EVENT,),
    )
    with xui_service.writer_scope():
        for claim in claims:
            asyncio.run(xui_service.handle_refund_claim(engine, claim, None))
    return len(claims)


def test_refund_events_follow_the_refund_state_and_never_retry_without_end(
    engine, data, xui, phase2_owner
):
    """suspend/resume never touch the panel; a decided refund is applied once and its event
    settles; nothing is retried forever."""
    from flexvpn.models import OutboxEvent

    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    poll(engine, sub.id)
    rid = _refund(engine, phase2_owner, order_id)
    writes = panel.posts("/panel/api/")
    for action in ("suspend", "resume"):
        with xui_service.writer_scope():
            assert asyncio.run(xui_service.reconcile_refund(engine, sub.id, rid, action))
    assert panel.posts("/panel/api/") == writes  # no panel change for suspend/resume
    assert _run_refund_events(engine) == 1
    with Session(engine) as s:
        statuses = {
            e.status
            for e in s.scalars(
                select(OutboxEvent).where(OutboxEvent.event_type == xui_service.REFUND_EVENT)
            )
        }
        assert statuses == {"completed"} and not xui_service.refund_unsettled(s, sub.id)
    assert all(c["email"] != sub.provider_account_id for c in panel.clients)


def test_renewal_waits_for_the_refund_on_the_panel_and_a_late_retry_keeps_later_rights(
    engine, data, xui, phase2_owner
):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    email = sub.provider_account_id
    panel.traffic(email, GIB)
    poll(engine, sub.id)
    first, _ = renew(engine, data, sub.id, "renew-a")
    poll(engine, sub.id)
    rid = _refund(engine, phase2_owner, first)
    with Session(engine) as s:
        assert xui_service.refund_unsettled(s, sub.id)  # money decided, panel not yet
    with Session(engine) as s, s.begin():
        blocked = create_order(
            s,
            data.actor,
            key="renew-blocked",
            data=orders.OrderInput(
                product_id=data.product_id,
                beneficiary_user_id=data.actor.user_id,
                kind="renewal",
                target_subscription_id=sub.id,
            ),
        ).id
        credit(s, data, cash=500001)
    with pytest.raises(paid_checkout.ProviderUnavailable):
        asyncio.run(
            paid_checkout.fund_order(
                engine, data.actor, blocked, key="f-blocked", mode=orders.FundingMode.CASH
            )
        )
    assert _run_refund_events(engine) == 1
    restored = panel.client(email)["totalGB"]
    poll(engine, sub.id)
    asyncio.run(
        paid_checkout.fund_order(
            engine, data.actor, blocked, key="f-after", mode=orders.FundingMode.CASH
        )
    )
    deliver(engine)
    renewed = panel.client(email)["totalGB"]
    assert renewed > restored
    with xui_service.writer_scope():  # a late repeat of the old refund changes nothing
        assert asyncio.run(xui_service.reconcile_refund(engine, sub.id, rid, "rollback"))
    assert panel.client(email)["totalGB"] == renewed
