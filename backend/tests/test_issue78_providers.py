# ruff: noqa: F811
"""Issue #78 R9 (spec §6.4): several PasarGuard connections, one taking new services.

Operation A moves the SAME panel to a new address after proof; orders, renewals and links keep
working. Operation B switches new services to a NEW panel: plans are copied (not users), old
services keep their VPN and link but are never renewed, and paid orders of the old panel that
were not delivered wait for one explicit admin delivery on the new panel. All panels are
synthetic (httpx MockTransport); no real PasarGuard is contacted.
"""

import asyncio
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_e3b_fulfillment import e3b_panel  # noqa: F401
from test_live_provisioning import Panel
from test_orders_wallet import credit, data  # noqa: F401

from flexvpn import (
    auto_renew,
    catalog,
    orders,
    paid_checkout,
    paid_fulfillment,
    provider_config,
    provider_cutover,
    provisioning,
    renewal_codes,
    service_lifecycle,
)
from flexvpn.admin_directory import ManagementError, Stale
from flexvpn.models import (
    AdminAuditLog,
    AutoRenewAttempt,
    AutoRenewPreference,
    Base,
    CutoverFulfillmentHold,
    OrderSettlement,
    OutboxEvent,
    PaidFulfillment,
    Product,
    ProductProviderMapping,
    ProductVersion,
    ProviderBinding,
    ProviderConnection,
    ProviderConnectionEndpoint,
    ProviderCutover,
    ProviderGroup,
    ProviderPoll,
    ProvisioningProfile,
    ServiceOrder,
    Subscription,
    SubscriptionTerm,
)
from flexvpn.providers.base import ProviderError, ProviderErrorCode
from flexvpn.telegram_bot.domain import _sells_new_services

pytestmark = pytest.mark.integration

MOVED = "https://moved.example.test"
NEW_PANEL = "https://new-panel.example.test"
SLOT_2 = "secret://pasarguard/panel-2"


def refused(code, call, *args, **kwargs):
    with pytest.raises(ManagementError) as error:
        call(*args, **kwargs)
    assert error.value.code == code


def audited(session, action, target):
    return session.scalar(
        select(AdminAuditLog.id).where(
            AdminAuditLog.action == action, AdminAuditLog.target_id == target
        )
    )


def buy(engine, data, panel, key):
    """A paid purchase (wallet cash), frozen on the current connection, not yet delivered."""
    with Session(engine) as s, s.begin():
        order = orders.create_order(
            s,
            data.actor,
            key=key,
            data=orders.OrderInput(
                product_id=data.product_id, beneficiary_user_id=data.actor.user_id
            ),
        )
        credit(s, data, cash=1_000_002)
    asyncio.run(
        paid_checkout.fund_order(
            engine,
            data.actor,
            order.id,
            key=f"{key}-fund",
            mode=orders.FundingMode.CASH,
            factory=panel.factory,
        )
    )
    return order.id


def service_of(session, order_id):
    return session.scalar(
        select(Subscription)
        .join(SubscriptionTerm, SubscriptionTerm.subscription_id == Subscription.id)
        .where(SubscriptionTerm.source_ref == order_id)
    )


def first_connection(session):
    return session.scalar(select(ProviderConnection).where(ProviderConnection.new_services))


def slot(monkeypatch, reference, origin, prefix="FLEXVPN_TEST_SLOT"):
    """Bind a synthetic server secret slot (the installer's job on a real server)."""
    monkeypatch.setitem(provisioning.SECRET_SLOTS, reference, (f"{prefix}_ORIGIN", f"{prefix}_KEY"))
    monkeypatch.setenv(f"{prefix}_ORIGIN", origin)
    monkeypatch.setenv(f"{prefix}_KEY", "k" * 40)


def test_secret_slots_bind_each_reference_to_its_own_origin_and_never_expose_keys(monkeypatch):
    monkeypatch.setenv("PASARGUARD_PANEL_2_ORIGIN", NEW_PANEL)
    monkeypatch.setenv("PASARGUARD_PANEL_2_API_KEY", "panel-two-key-000000000000000000000")
    monkeypatch.delenv("PASARGUARD_PANEL_3_ORIGIN", raising=False)
    adapter = provisioning.runtime_adapter(NEW_PANEL, SLOT_2)
    assert adapter._resolve(SLOT_2).get_secret_value() == "panel-two-key-000000000000000000000"
    for endpoint, reference in (
        ("https://other.example.test", SLOT_2),
        (NEW_PANEL, "secret://pasarguard/panel-3"),
        (NEW_PANEL, "secret://synthetic/unknown"),
    ):
        with pytest.raises(ProviderError) as error:
            provisioning.runtime_adapter(endpoint, reference)._resolve(reference)
        assert error.value.code is ProviderErrorCode.AUTH_CONFIGURATION
    slots = provisioning.secret_slots()
    assert [item["slot"] for item in slots] == [1, 2, 3]
    assert slots[1] == {"slot": 2, "configured": True, "origin": NEW_PANEL}
    assert "panel-two-key" not in str(slots) and "secret://" not in str(slots)
    assert [provisioning.slot_number(ref) for ref in provisioning.SECRET_SLOTS] == [1, 2, 3]
    assert provisioning.slot_number("secret://synthetic/unknown") is None
    # The admin UI posts the slot's reference from its own copy of this list
    # (apps/admin/lib/providers.ts SECRET_SLOT_REFS); both must name the same slots in order.
    mirror = (Path(__file__).parents[2] / "apps/admin/lib/providers.ts").read_text()
    listed = re.search(r"SECRET_SLOT_REFS = \[([^\]]*)\]", mirror)
    assert listed and re.findall(r'"([^"]+)"', listed.group(1)) == list(provisioning.SECRET_SLOTS)


def test_operation_a_moves_the_same_panel_and_keeps_orders_renewals_and_links(
    engine, data, e3b_panel, phase2_owner, monkeypatch
):
    panel, owner = e3b_panel, phase2_owner.principal
    first = buy(engine, data, panel, "a-first")
    paid_fulfillment.maintenance(engine, panel.factory)
    pending = buy(engine, data, panel, "a-pending")  # paid on the old address, not delivered
    with Session(engine) as s, s.begin():
        connection = first_connection(s)
        connection_id, old, reference = connection.id, connection.endpoint, connection.secret_ref
        sub_id = service_of(s, first).id
        # The unguarded edit is closed once the connection is in use.
        refused(
            "endpoint_change_requires_verification",
            provider_config.update_connection,
            s,
            owner,
            connection_id,
            provider_config.ConnectionInput(
                name=connection.name, endpoint=MOVED, secret_ref=reference
            ),
        )
    slot(monkeypatch, reference, "https://elsewhere.example.test")

    def move(endpoint=MOVED, expected=old):
        with Session(engine) as s, s.begin():
            return asyncio.run(
                provider_cutover.change_endpoint(
                    s,
                    owner,
                    connection_id,
                    endpoint=endpoint,
                    expected_endpoint=expected,
                    reason="Panel moved to a new domain",
                    factory=panel.factory,
                )
            ).endpoint

    # The server slot must already carry the new address.
    with pytest.raises(ManagementError, match="slot_origin_mismatch"):
        move()
    slot(monkeypatch, reference, MOVED)
    with pytest.raises(Stale):
        move(expected="https://stale.example.test")
    # Another panel at the new address (its groups differ) is not the same panel.
    panel.group_id = 7
    with pytest.raises(ManagementError, match="panel_identity_unproven"):
        move()
    with Session(engine) as s:
        assert s.get(ProviderConnection, connection_id).endpoint == old
    panel.group_id = 9
    assert move() == MOVED
    with Session(engine) as s:
        assert (
            s.scalar(
                select(ProviderConnectionEndpoint.endpoint).where(
                    ProviderConnectionEndpoint.connection_id == connection_id
                )
            )
            == old
        )
        assert set(
            s.scalars(
                select(ProviderGroup.verified_origin).where(
                    ProviderGroup.provider_connection_id == connection_id,
                    ProviderGroup.verified_at.is_not(None),
                )
            )
        ) == {MOVED}
        # Bindings and frozen selections keep the address they were made with.
        assert s.get(ProviderBinding, sub_id).endpoint == old
        assert s.get(ProviderConnection, connection_id).new_services
        assert audited(s, "provider.endpoint_changed", connection_id)
        assert service_lifecycle.link_target(s, data.actor, sub_id).endpoint == MOVED
        # A renewal of the same panel stays open.
        orders.require_renewal_group(s, version_id=data.version_id, subscription_id=sub_id)
    # The order paid before the move is delivered normally, never held.
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        assert s.get(PaidFulfillment, pending).state == "delivered"
        assert s.get(CutoverFulfillmentHold, pending) is None


def test_operation_b_copies_plans_switches_holds_and_closes_legacy_renewal(
    engine, data, e3b_panel, phase2_owner, monkeypatch
):
    panel, owner = e3b_panel, phase2_owner.principal
    delivered = buy(engine, data, panel, "b-first")
    paid_fulfillment.maintenance(engine, panel.factory)
    held = buy(engine, data, panel, "b-held")  # paid before the switch, not delivered
    new_panel = Panel()
    slot(monkeypatch, SLOT_2, NEW_PANEL, prefix="PASARGUARD_PANEL_2")
    monkeypatch.setenv("PASARGUARD_PANEL_2_API_KEY", "k" * 40)
    with Session(engine) as s, s.begin():
        old = first_connection(s)
        old_id = old.id
        service = service_of(s, delivered)
        service_id = service.id
        new = provider_config.create_connection(
            s,
            owner,
            provider_config.ConnectionInput(
                name="New panel", endpoint=NEW_PANEL, secret_ref=SLOT_2
            ),
        )
        new_id = new.id
        assert new.enabled and not new.new_services
        asyncio.run(provisioning.refresh_groups(s, owner, new_id, new_panel.factory))
        group = s.scalar(
            select(ProviderGroup).where(ProviderGroup.provider_connection_id == new_id)
        )
        profile = ProvisioningProfile(
            label="New panel profile", provider_connection_id=new_id, provider_group_id=group.id
        )
        s.add(profile)
        s.flush()
        profile_id = profile.id
        preview = provider_cutover.cutover_preview(s, owner, new_id)
        assert preview["blocker"] == "no_sellable_plan"
        assert preview["counts"]["services"] == 1
        assert preview["counts"]["undelivered_orders"] == 1
        refused(
            "no_sellable_plan",
            provider_cutover.set_primary,
            s,
            owner,
            new_id,
            expected_primary_id=old_id,
            reason="Switch",
        )
        # Copy the bot plan (a new, separate, disabled product; no PasarGuard user).
        candidates = provider_cutover.copy_candidates(s, owner, new_id)
        assert [item["product_id"] for item in candidates] == [data.product_id]
        copy_id = provider_cutover.copy_plan(
            s, owner, product_id=data.product_id, profile_id=profile_id
        )
        copy = s.get(Product, copy_id)
        assert copy.state == "disabled" and copy.id != data.product_id
        version = s.scalar(
            select(ProductVersion).where(
                ProductVersion.product_id == copy_id, ProductVersion.is_current
            )
        )
        copy_version_id = version.id
        source = catalog.resolve_current_version(s, data.product_id)
        assert (version.traffic_bytes, version.duration_days, version.selling_price_rials) == (
            source.traffic_bytes,
            source.duration_days,
            source.selling_price_rials,
        )
        assert (
            s.scalar(
                select(ProductProviderMapping.provider_group_id).where(
                    ProductProviderMapping.product_version_id == version.id
                )
            )
            == group.id
        )
        refused(
            "already_copied",
            provider_cutover.copy_plan,
            s,
            owner,
            product_id=data.product_id,
            profile_id=profile_id,
        )
        assert new_panel.posts == 0
        catalog.set_product_state(s, owner, copy_id, catalog.Availability.AVAILABLE)
        with pytest.raises(Stale):
            provider_cutover.set_primary(
                s, owner, new_id, expected_primary_id=uuid4(), reason="Switch"
            )
        cutover_id = provider_cutover.set_primary(
            s, owner, new_id, expected_primary_id=old_id, reason="New panel"
        )
    with Session(engine) as s:
        cutover = s.get(ProviderCutover, cutover_id)
        assert (cutover.from_connection_id, cutover.to_connection_id) == (old_id, new_id)
        old, new = s.get(ProviderConnection, old_id), s.get(ProviderConnection, new_id)
        assert old.enabled and not old.new_services and new.new_services
        assert audited(s, "provider.primary_changed", new_id)
        # New purchases see only the new panel's plans; the old service is untouched.
        assert not _sells_new_services(s, data.version_id)
        assert _sells_new_services(s, copy_version_id)
        service = s.get(Subscription, service_id)
        assert service.provider_connection_id == old_id and service.state == "on_hold"
        assert service_lifecycle.link_target(s, data.actor, service_id).endpoint == old.endpoint
        with pytest.raises(orders.LegacyRenewalClosed, match="دیگر قابل تمدید نیست"):
            orders.require_renewal_group(s, version_id=data.version_id, subscription_id=service_id)
    # A new checkout of the old plan is refused before any money moves.
    with (
        Session(engine) as s,
        s.begin(),
        pytest.raises(paid_checkout.ProviderUnavailable),
    ):
        orders.create_order(
            s,
            data.actor,
            key="b-after",
            data=orders.OrderInput(
                product_id=data.product_id, beneficiary_user_id=data.actor.user_id
            ),
        )

    # The paid order of the old panel is never provisioned automatically.
    posts = panel.posts
    paid_fulfillment.maintenance(engine, panel.factory)
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        hold = s.get(CutoverFulfillmentHold, held)
        assert (hold.state, hold.cutover_id, hold.connection_id) == ("held", cutover_id, old_id)
        assert s.get(PaidFulfillment, held).state == "manual_review"
        assert panel.posts == posts and new_panel.posts == 0
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "provider.fulfillment_cutover_review")
            )
            == 1
        )
        # Payment stays as it was: one settlement per paid order, nothing reversed.
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 2
    with Session(engine) as s, s.begin():
        assert [item["order_id"] for item in provider_cutover.list_holds(s, owner)] == [held]
        subscription_id = provider_cutover.deliver_hold(
            s,
            owner,
            held,
            product_id=copy_id,
            profile_id=profile_id,
            customer_confirmed=False,
            reason="Deliver on the new panel",
            key="hold-delivery-1",
        )
        refused(
            "hold_decided",
            provider_cutover.deliver_hold,
            s,
            owner,
            held,
            product_id=copy_id,
            profile_id=profile_id,
            customer_confirmed=False,
            reason="Again",
            key="hold-delivery-2",
        )
    with Session(engine) as s:
        hold = s.get(CutoverFulfillmentHold, held)
        assert hold.state == "delivered" and hold.subscription_id == subscription_id
        assert s.get(PaidFulfillment, held).state == "delivered"
        assert s.get(Subscription, subscription_id).provider_connection_id == new_id
        assert s.get(ServiceOrder, held).product_id == data.product_id  # never rewritten
        assert audited(s, "fulfillment.approved", held)

    # Auto-renew of the legacy service stops before any charge, with one notice.
    with Session(engine) as s, s.begin():
        user = next(iter(panel.users.values()))
        observed = datetime.now(UTC)
        user.update(
            status="active",
            used_traffic=9_500_000_002,
            lifetime_used_traffic=9_500_000_002,
            online_at=observed.isoformat(),
            on_hold_expire_duration=None,
            expire=(observed + timedelta(days=30)).isoformat(),
        )
        s.get(ProviderPoll, service_id).next_poll_at = observed - timedelta(seconds=1)
    asyncio.run(provisioning.poll_subscription(engine, service_id, panel.factory))
    with Session(engine) as s, s.begin():
        auto_renew.set_preference(s, data.actor, service_id, enabled=True, key="legacy-auto")
    asyncio.run(auto_renew.process(engine, service_id, panel.factory))
    with Session(engine) as s:
        pref = s.get(AutoRenewPreference, service_id)
        assert (pref.operational_state, pref.reason) == ("PLAN_UNAVAILABLE", "legacy_connection")
    # The cycle is closed: a later sweep never retries or charges.
    asyncio.run(auto_renew.process(engine, service_id, panel.factory))
    with Session(engine) as s:
        attempt = s.scalar(
            select(AutoRenewAttempt).where(AutoRenewAttempt.subscription_id == service_id)
        )
        assert attempt.order_id is None
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 2
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "auto_renew.legacy_renewal_closed")
            )
            == 1
        )

    # Removing the legacy connection archives it (its services are never touched).
    with Session(engine) as s, s.begin():
        plan = provider_cutover.connection_removal_plan(s, old_id)
        assert plan.outcome == "archive" and plan.counts["manageable_services"] == 1
        assert "management_unavailable" in plan.effects
        assert provider_cutover.connection_removal_plan(s, new_id).blocker == "connection_primary"
        provider_cutover.remove_connection(
            s, owner, old_id, expected_outcome="archive", reason="Old panel retired"
        )
        old = s.get(ProviderConnection, old_id)
        assert old.archived_at is not None and not old.enabled
        assert s.get(Subscription, service_id).state == "active"
        provider_cutover.restore_connection(s, owner, old_id, reason="Needed for links")
        old = s.get(ProviderConnection, old_id)
        assert old.enabled and not old.new_services


def test_an_unused_connection_is_deleted_and_slots_stay_unique(
    engine, data, phase2_owner, monkeypatch
):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        spare = provider_config.create_connection(
            s,
            owner,
            provider_config.ConnectionInput(name="Spare", endpoint=NEW_PANEL, secret_ref=SLOT_2),
        )
        refused(
            "secret_slot_in_use",
            provider_config.create_connection,
            s,
            owner,
            provider_config.ConnectionInput(name="Twin", endpoint=NEW_PANEL, secret_ref=SLOT_2),
        )
        plan = provider_cutover.connection_removal_plan(s, spare.id)
        assert plan.outcome == "delete" and plan.blocker is None
        # An unused connection may still fix its address (a typo).
        provider_config.update_connection(
            s,
            owner,
            spare.id,
            provider_config.ConnectionInput(
                name="Spare", endpoint="https://typo-fixed.example.test", secret_ref=SLOT_2
            ),
        )
        assert (
            provider_cutover.remove_connection(
                s, owner, spare.id, expected_outcome="delete", reason="Added by mistake"
            )
            == "deleted"
        )
        assert s.get(ProviderConnection, spare.id) is None
        assert audited(s, "provider.deleted", spare.id)


def test_turning_the_primary_off_keeps_its_designation(engine, data, phase2_owner):
    """Design §4.2: Off makes no calls and keeps `new_services`; on again, it sells again. Its
    holder cannot be removed even while Off (§4.6), so no other connection takes new services
    without a recorded cutover."""
    owner = phase2_owner.principal

    def details(connection, enabled):
        return provider_config.ConnectionInput(
            name=connection.name,
            endpoint=connection.endpoint,
            secret_ref=connection.secret_ref,
            enabled=enabled,
        )

    with Session(engine) as s, s.begin():
        # The checkout gate's schema probe sees 0041 at head (it skips only an older schema).
        assert paid_checkout._connections_schema(s)
        primary = first_connection(s)
        assert _sells_new_services(s, data.version_id)
        provider_config.update_connection(s, owner, primary.id, details(primary, False))
        assert primary.new_services and not primary.enabled
        assert provider_cutover.connection_view(s, primary)["state"] == "off"
        assert not _sells_new_services(s, data.version_id)
        refused("connection_not_primary", provider_config.require_new_services, s, primary.id)
        blocker = provider_cutover.connection_removal_plan(s, primary.id).blocker
        assert blocker == "connection_primary"
        # Another connection does not silently take over while the designation is held.
        spare = provider_config.create_connection(
            s,
            owner,
            provider_config.ConnectionInput(name="Spare", endpoint=NEW_PANEL, secret_ref=SLOT_2),
        )
        assert not spare.new_services
        provider_config.update_connection(s, owner, spare.id, details(spare, True))
        assert not spare.new_services
        provider_config.update_connection(s, owner, primary.id, details(primary, True))
        assert primary.enabled and primary.new_services and not spare.new_services
        assert provider_cutover.connection_view(s, primary)["state"] == "primary"
        assert _sells_new_services(s, data.version_id)
        provider_config.require_new_services(s, primary.id)
        blocker = provider_cutover.connection_removal_plan(s, primary.id).blocker
        assert blocker == "connection_primary"


EXPECTED_REFERENCES = {
    "provider_connections": {
        ("provider_groups", "provider_connection_id"),
        ("subscriptions", "provider_connection_id"),
        ("provisioning_profiles", "provider_connection_id"),
        ("test_grants", "provider_connection_id"),
        ("provider_bindings", "provider_connection_id"),
        ("order_provider_selections", "provider_connection_id"),
        ("provider_connection_endpoints", "connection_id"),
        ("provider_cutovers", "from_connection_id"),
        ("provider_cutovers", "to_connection_id"),
        ("cutover_fulfillment_holds", "connection_id"),
        # Issue #83 diagnostics: no history, deleted with the connection (ON DELETE CASCADE).
        ("provider_compatibility", "connection_id"),
        ("provider_capability_results", "connection_id"),
    },
    "provider_groups": {
        ("product_provider_mappings", "provider_group_id"),
        ("subscriptions", "provider_group_id,provider_connection_id"),
        ("provisioning_profiles", "provider_group_id,provider_connection_id"),
        ("test_grants", "provider_group_id,provider_connection_id"),
        ("order_provider_selections", "provider_group_id"),
    },
}


def test_every_foreign_key_to_a_connection_is_in_its_removal_check():
    for target, expected in EXPECTED_REFERENCES.items():
        found = {
            (table.name, ",".join(column.name for column in fk.columns))
            for table in Base.metadata.tables.values()
            for fk in table.foreign_key_constraints
            if fk.referred_table.name == target
        }
        assert found == expected, target


def test_provider_api_contract(engine, data, phase2_owner, monkeypatch):
    from fastapi.testclient import TestClient
    from test_admin_core import as_admin, make_admin

    from flexvpn.access import PermissionCode as P
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    monkeypatch.setenv("PASARGUARD_PANEL_2_ORIGIN", NEW_PANEL)
    monkeypatch.setenv("PASARGUARD_PANEL_2_API_KEY", "secret-key-never-shown-0000000000000")
    headers = {"Origin": "https://admin.example.test", "X-FlexVPN-CSRF": "1"}
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        as_admin(client, phase2_owner)
        listed = client.get("/admin/providers/connections").json()
        assert listed[0]["state"] == "primary" and listed[0]["new_services"] is True
        assert "secret_ref" not in listed[0] and "secret://" not in str(listed)
        slots = client.get("/admin/providers/secret-slots")
        assert slots.status_code == 200 and "secret-key-never-shown" not in slots.text
        assert "secret://" not in slots.text and slots.json()[1]["slot"] == 2
        created = client.post(
            "/admin/providers/connections",
            json={"name": "New", "endpoint": NEW_PANEL, "secret_ref": SLOT_2},
            headers=headers,
        )
        assert created.status_code == 201 and created.json()["new_services"] is False
        assert "secret://" not in created.text
        assert (
            client.get("/admin/providers/secret-slots").json()[1]["connection_id"]
            == (created.json()["id"])
        )
        new_id = created.json()["id"]
        preview = client.get(f"/admin/providers/connections/{new_id}/cutover").json()
        assert preview["blocker"] == "no_sellable_plan"
        switch = client.post(
            f"/admin/providers/connections/{new_id}/primary",
            json={"expected_primary_id": listed[0]["id"], "reason": "Switch"},
            headers={**headers, "Idempotency-Key": "switch-1"},
        )
        assert switch.status_code == 409 and switch.json()["detail"] == "no_sellable_plan"
        plan = client.get(f"/admin/providers/connections/{new_id}/removal").json()
        assert plan["outcome"] == "delete"
        removed = client.post(
            f"/admin/providers/connections/{new_id}/remove",
            json={"expected_outcome": "delete", "reason": "Mistake"},
            headers={**headers, "Idempotency-Key": "remove-1"},
        )
        assert removed.status_code == 200 and removed.json()["outcome"] == "deleted"
        assert client.get("/admin/providers/cutover-holds").json() == []
        reader, _ = make_admin(engine, [(P.PROVIDERS_READ, "global")])
        as_admin(client, reader)
        assert (
            client.get(f"/admin/providers/connections/{listed[0]['id']}/removal").status_code == 403
        )
        assert client.get("/admin/providers/cutover-holds").status_code == 403
        assert client.get("/admin/providers/secret-slots").status_code == 200
    assert SecretStr


def test_every_new_provider_endpoint_refuses_an_admin_without_providers_manage(
    engine, data, phase2_owner, monkeypatch
):
    """RBAC is enforced on the server for each Issue #78 endpoint (hiding a control is not
    authorization): a provider reader is refused and changes nothing."""
    from fastapi.testclient import TestClient
    from test_admin_core import as_admin, make_admin

    from flexvpn.access import PermissionCode as P
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    reader, _ = make_admin(engine, [(P.PROVIDERS_READ, "global")])

    def snapshot():
        with Session(engine) as s:
            rows = s.execute(
                select(
                    ProviderConnection.id,
                    ProviderConnection.endpoint,
                    ProviderConnection.enabled,
                    ProviderConnection.new_services,
                    ProviderConnection.archived_at,
                    ProviderConnection.updated_at,
                ).order_by(ProviderConnection.id)
            ).all()
            counts = [
                s.scalar(select(func.count()).select_from(model))
                for model in (
                    ProviderCutover,
                    ProviderConnectionEndpoint,
                    CutoverFulfillmentHold,
                    Product,
                    AdminAuditLog,
                )
            ]
            return rows, counts

    with Session(engine) as s:
        connection = first_connection(s)
        connection_id, endpoint = connection.id, connection.endpoint
    other = str(uuid4())
    base = f"/admin/providers/connections/{connection_id}"
    calls = [
        ("GET", f"{base}/cutover", None),
        ("POST", f"{base}/primary", {"expected_primary_id": str(connection_id), "reason": "r"}),
        (
            "POST",
            f"{base}/endpoint",
            {"endpoint": MOVED, "expected_endpoint": endpoint, "reason": "r"},
        ),
        ("GET", f"{base}/removal", None),
        ("POST", f"{base}/remove", {"expected_outcome": "archive", "reason": "r"}),
        ("POST", f"{base}/restore", {"reason": "r"}),
        ("GET", f"{base}/plan-copies", None),
        (
            "POST",
            "/admin/providers/plan-copies",
            {"items": [{"product_id": other, "profile_id": other}]},
        ),
        ("GET", "/admin/providers/cutover-holds", None),
        (
            "POST",
            f"/admin/providers/cutover-holds/{other}/deliver",
            {"product_id": other, "profile_id": other, "customer_confirmed": False, "reason": "r"},
        ),
        ("POST", f"/admin/providers/cutover-holds/{other}/release", {"reason": "r"}),
    ]
    before = snapshot()
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        as_admin(client, reader)
        for index, (method, path, body) in enumerate(calls):
            headers = {
                "Origin": "https://admin.example.test",
                "X-FlexVPN-CSRF": "1",
                "Idempotency-Key": f"reader-{index}",
            }
            response = client.request(method, path, json=body, headers=headers)
            assert response.status_code == 403, (method, path, response.text)
    assert snapshot() == before


def test_an_order_paid_after_the_switch_is_held_and_the_old_panel_may_go_down(
    engine, data, e3b_panel, phase2_owner, monkeypatch
):
    """Issue #78 R9: an order of the old panel whose payment was still pending at the switch
    settles normally but is never provisioned automatically; the admin may release it to the
    refund path. Afterwards the old panel's API may go down: its services keep their link,
    and new purchases are delivered on the new panel."""
    panel, owner = e3b_panel, phase2_owner.principal
    legacy = buy(engine, data, panel, "c-first")
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s, s.begin():
        # A gift renewal code issued for the service before the switch.
        code = renewal_codes.issue_code(s, data.actor, service_of(s, legacy).id).raw
    with Session(engine) as s, s.begin():
        # Created (and frozen on the old panel) before the switch; payment still pending.
        pending = orders.create_order(
            s,
            data.actor,
            key="c-pending",
            data=orders.OrderInput(
                product_id=data.product_id, beneficiary_user_id=data.actor.user_id
            ),
        ).id
    new_panel = Panel()
    slot(monkeypatch, SLOT_2, NEW_PANEL, prefix="PASARGUARD_PANEL_2")
    monkeypatch.setenv("PASARGUARD_PANEL_2_API_KEY", "k" * 40)
    with Session(engine) as s, s.begin():
        old_id = first_connection(s).id
        legacy_service = service_of(s, legacy).id
        new_id = provider_config.create_connection(
            s,
            owner,
            provider_config.ConnectionInput(
                name="New panel", endpoint=NEW_PANEL, secret_ref=SLOT_2
            ),
        ).id
        asyncio.run(provisioning.refresh_groups(s, owner, new_id, new_panel.factory))
        group = s.scalar(
            select(ProviderGroup).where(ProviderGroup.provider_connection_id == new_id)
        )
        profile = ProvisioningProfile(
            label="New panel profile", provider_connection_id=new_id, provider_group_id=group.id
        )
        s.add(profile)
        s.flush()
        copy_id = provider_cutover.copy_plan(
            s, owner, product_id=data.product_id, profile_id=profile.id
        )
        catalog.set_product_state(s, owner, copy_id, catalog.Availability.AVAILABLE)
        provider_cutover.set_primary(
            s, owner, new_id, expected_primary_id=old_id, reason="New panel"
        )

    # A gift renewal of the legacy service is closed too: no new code, and the earlier code no
    # longer resolves (the payer gets the same message instead of plans of the old panel).
    with Session(engine) as s, s.begin():
        with pytest.raises(orders.LegacyRenewalClosed, match="دیگر قابل تمدید نیست"):
            renewal_codes.issue_code(s, data.actor, legacy_service)
        with pytest.raises(orders.LegacyRenewalClosed, match="دیگر قابل تمدید نیست"):
            renewal_codes.resolve_code(s, data.recipient, code)

    # The pending payment completes by its own rules after the switch ...
    with Session(engine) as s, s.begin():
        credit(s, data, cash=1_000_002)
    asyncio.run(
        paid_checkout.fund_order(
            engine,
            data.actor,
            pending,
            key="c-pending-fund",
            mode=orders.FundingMode.CASH,
            factory=panel.factory,
        )
    )
    # ... but the order is never provisioned automatically, on either panel.
    posts = panel.posts
    paid_fulfillment.maintenance(engine, panel.factory)
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        hold = s.get(CutoverFulfillmentHold, pending)
        assert (hold.state, hold.connection_id) == ("held", old_id)
        assert s.get(PaidFulfillment, pending).state == "manual_review"
        assert service_of(s, pending) is None
        assert panel.posts == posts and new_panel.posts == 0
        assert (
            s.scalar(
                select(func.count())
                .select_from(OrderSettlement)
                .where(OrderSettlement.order_id == pending)
            )
            == 1
        )
    # Not deliverable: released to the existing refund/correction path, decided once.
    with Session(engine) as s, s.begin():
        provider_cutover.release_hold(s, owner, pending, reason="Refund instead")
        refused("hold_decided", provider_cutover.release_hold, s, owner, pending, reason="Again")
    with Session(engine) as s:
        assert s.get(CutoverFulfillmentHold, pending).state == "released"
        assert s.get(PaidFulfillment, pending).state == "manual_review"  # no auto refund
        assert audited(s, "fulfillment.released", pending)
    paid_fulfillment.maintenance(engine, panel.factory)
    assert panel.posts == posts

    # The old panel's API goes down: its service keeps its link (read from the bot's records).
    panel.offline = True
    with Session(engine) as s:
        old_endpoint = s.get(ProviderConnection, old_id).endpoint
        assert service_lifecycle.link_target(s, data.actor, legacy_service).endpoint == old_endpoint
    # New purchases are delivered on the new panel, untouched by the outage.
    with Session(engine) as s, s.begin():
        fresh = orders.create_order(
            s,
            data.actor,
            key="c-new",
            data=orders.OrderInput(product_id=copy_id, beneficiary_user_id=data.actor.user_id),
        ).id
        credit(s, data, cash=1_000_002)
    asyncio.run(
        paid_checkout.fund_order(
            engine,
            data.actor,
            fresh,
            key="c-new-fund",
            mode=orders.FundingMode.CASH,
            factory=new_panel.factory,
        )
    )
    paid_fulfillment.maintenance(engine, new_panel.factory)
    with Session(engine) as s:
        assert s.get(PaidFulfillment, fresh).state == "delivered"
        assert service_of(s, fresh).provider_connection_id == new_id
        assert s.get(CutoverFulfillmentHold, fresh) is None
        assert new_panel.posts > 0 and panel.posts == posts
