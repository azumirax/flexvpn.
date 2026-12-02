# ruff: noqa: F811
"""Pre-sale review fixes, through the real paths: the poll of a (synthetic) panel, the ops
evaluation after it, the service-end round, refunds and the removal executor. Time passing is
the only thing moved by hand (a service's validity and its grace period)."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session
from test_live_provisioning import details, prepared  # noqa: F401
from test_orders_wallet import data  # noqa: F401
from test_test_offers import foundation  # noqa: F401
from test_xui_integration import (  # noqa: F401
    GIB,
    _refund,
    _run_refund_events,
    buy,
    deliver,
    renew,
    service,
    xui,
)

from flexvpn import (
    auto_renew,
    provisioning,
    service_end,
    service_lifecycle,
    subscription_alerts,
    xui_service,
)
from flexvpn.link_rotation import request_rotation
from flexvpn.models import (
    JournalEntry,
    OutboxEvent,
    ProviderOperation,
    ProviderPoll,
    ServiceEndCycle,
    ServiceOrder,
    ServiceRevocation,
    Subscription,
    SubscriptionRestriction,
)

pytestmark = pytest.mark.integration


def _events(engine, kind):
    with Session(engine) as s:
        return list(s.scalars(select(OutboxEvent).where(OutboxEvent.event_type == kind)))


def _ops_poll(engine, sid, factory=provisioning.runtime_adapter):
    """What `flexvpn.ops` does for a due poll: read, then evaluate while it is fresh."""
    with Session(engine) as s, s.begin():
        s.get(ProviderPoll, sid).next_poll_at = datetime.now(UTC)
    if asyncio.run(provisioning.poll_subscription(engine, sid, factory)):
        asyncio.run(subscription_alerts.evaluate_fresh(engine, sid, factory))


def _time_passes(engine, sid, *, expiry):
    """The confirmed validity now ends at `expiry` (time moved, nothing else)."""
    with Session(engine) as s, s.begin():
        s.execute(text("ALTER TABLE subscriptions DISABLE TRIGGER USER"))
        s.execute(
            update(Subscription)
            .where(Subscription.id == sid)
            .values(expiry_at=expiry, activation_at=expiry - timedelta(days=30))
        )
        s.execute(text("ALTER TABLE subscriptions ENABLE TRIGGER USER"))


def _grace_passes(engine, sid, days):
    with Session(engine) as s, s.begin():
        s.execute(
            update(ServiceEndCycle)
            .where(ServiceEndCycle.subscription_id == sid)
            .values(
                ended_at=ServiceEndCycle.ended_at - timedelta(days=days),
                grace_from=ServiceEndCycle.grace_from - timedelta(days=days),
            )
        )


def _cycle(engine, sid):
    with Session(engine) as s:
        sub = s.get(Subscription, sid)
        return s.get(ServiceEndCycle, (sid, sub.confirmed_term_id))


# --------------------------------------------------------- 1. a natural end is not divergence


def _pg_active(engine, prepared):  # noqa: F811
    panel, op, *_ = prepared
    asyncio.run(provisioning.execute_operation(engine, op, panel.factory))
    _, sid, *_ = details(engine, op)
    online = datetime.now(UTC)
    user = next(iter(panel.users.values()))
    user.update(
        status="active",
        used_traffic=10,
        lifetime_used_traffic=10,
        online_at=online.isoformat(),
        expire=(online + timedelta(seconds=3600)).isoformat(),
        on_hold_expire_duration=None,
    )
    _ops_poll(engine, sid, panel.factory)
    with Session(engine) as s:
        assert s.get(Subscription, sid).state == "active"
    return panel, sid, user


def test_used_up_traffic_is_a_normal_end_reminded_then_removed_after_retention(
    engine,
    prepared,  # noqa: F811
):
    panel, sid, user = _pg_active(engine, prepared)
    user.update(status="limited", used_traffic=1000000, lifetime_used_traffic=1000000)
    _ops_poll(engine, sid, panel.factory)
    with Session(engine) as s:
        sub = s.get(Subscription, sid)
        assert (sub.state, sub.sync_status, sub.last_error_code) == ("active", "fresh", None)
    service_end.run(engine)
    row = _cycle(engine, sid)
    assert row is not None and row.cause == "traffic"
    assert len(_events(engine, "subscription.traffic_exhausted")) == 1
    _grace_passes(engine, sid, 6)  # not yet the retention period: kept
    _ops_poll(engine, sid, panel.factory)
    assert service_end.run(engine).removals == 0
    _grace_passes(engine, sid, 1.1)
    assert service_end.run(engine).removals == 1
    with Session(engine) as s:
        assert s.get(ServiceRevocation, sid).automatic


def _service_end_settings(engine, owner, **values):
    from uuid import uuid4

    from flexvpn import renewal_settings

    with Session(engine) as s, s.begin():
        renewal_settings.configure(
            s,
            owner.principal,
            key=str(uuid4()),
            data=renewal_settings.ServiceEndConfiguration(**values),
        )


def test_elapsed_validity_expires_the_service_and_removal_waits_for_retention(
    engine,
    prepared,  # noqa: F811
    phase2_owner,
):
    panel, sid, user = _pg_active(engine, prepared)
    past = datetime.now(UTC) - timedelta(minutes=1)
    _time_passes(engine, sid, expiry=past)
    user.update(status="expired", expire=past.isoformat())
    _ops_poll(engine, sid, panel.factory)
    with Session(engine) as s:
        sub = s.get(Subscription, sid)
        assert (sub.state, sub.sync_status, sub.last_error_code) == ("expired", "fresh", None)
    with Session(engine) as s:
        poll = s.get(ProviderPoll, sid)
        assert poll.next_poll_at > datetime.now(UTC) + timedelta(minutes=20)  # ended cadence
    service_end.run(engine)
    assert _cycle(engine, sid).cause == "expiry"
    _grace_passes(engine, sid, 9)
    _ops_poll(engine, sid, panel.factory)
    _service_end_settings(engine, phase2_owner, auto_delete_enabled=False)
    assert service_end.run(engine).removals == 0  # switched off by the admin: never removed
    _service_end_settings(engine, phase2_owner, retention_days=10)
    assert service_end.run(engine).removals == 0  # the admin's 10 days have not passed
    _grace_passes(engine, sid, 1.1)
    assert service_end.run(engine).removals == 1


def test_a_real_divergence_is_still_reported(engine, prepared):  # noqa: F811
    panel, sid, user = _pg_active(engine, prepared)
    user.update(status="disabled")  # disabled on the panel by hand: not a natural end
    _ops_poll(engine, sid, panel.factory)
    with Session(engine) as s:
        sub = s.get(Subscription, sid)
        assert (sub.state, sub.last_error_code) == ("active", "provider_divergence")


# ------------------------------------------------- 2. warnings independent of auto-renewal


def test_xui_usage_and_validity_warnings_are_sent_without_auto_renewal(engine, data, xui):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    email = sub.provider_account_id
    limit = panel.client(email)["totalGB"]
    panel.traffic(email, int(limit * 0.95))
    _ops_poll(engine, sub.id)
    assert [e.payload["threshold"] for e in _events(engine, "subscription.usage_warning")] == [90]
    soon = datetime.now(UTC) + timedelta(hours=5)
    _time_passes(engine, sub.id, expiry=soon)
    ms = int(soon.timestamp() * 1000)
    panel.client(email)["expiryTime"] = panel.rows[email]["expiryTime"] = ms
    _ops_poll(engine, sub.id)
    assert [e.payload["threshold"] for e in _events(engine, "subscription.time_warning")] == [21600]
    with Session(engine) as s:
        current = s.get(Subscription, sub.id)
        assert not auto_renew._eligible(s, current)  # X-UI auto-renewal stays off (#113)
    panel.traffic(email, limit)  # used up: the end notice, through the same live path
    _ops_poll(engine, sub.id)
    assert len(_events(engine, "subscription.traffic_exhausted")) == 1


# ------------------------------------------------------ 3. refunds and pending service work


def _pending_rotation(engine, data, sid):
    with Session(engine) as s, s.begin():
        request_rotation(s, data.actor, sid, key=f"rotate-{sid}")
    with Session(engine) as s:
        op = s.scalar(
            select(ProviderOperation).where(
                ProviderOperation.subscription_id == sid,
                ProviderOperation.operation_type == "rotate_link",
            )
        )
        assert op.status == "pending"
        return op.id


def test_refunded_purchase_ends_pending_work_and_removes_the_client(
    engine, data, xui, phase2_owner
):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    _ops_poll(engine, sub.id)
    op_id = _pending_rotation(engine, data, sub.id)  # e.g. queued while the panel was down
    _refund(engine, phase2_owner, order_id)
    with Session(engine) as s:
        op = s.get(ProviderOperation, op_id)
        assert (op.status, op.error_code) == ("failed", "service_refunded")
    writes = panel.posts("/panel/api/")
    assert _run_provider_events(engine) == 1  # the ended work's own event, through ops
    assert panel.posts("/panel/api/") == writes  # nothing sent for it
    with Session(engine) as s:
        event = s.scalar(
            select(OutboxEvent).where(OutboxEvent.deduplication_key == f"provider:{op_id}")
        )
        assert event.status == "completed"  # settled once: never claimed or run again
    assert _run_provider_events(engine) == 0
    assert _run_refund_events(engine) == 1
    assert all(c["email"] != sub.provider_account_id for c in panel.clients)
    with Session(engine) as s:
        assert not xui_service.refund_unsettled(s, sub.id)


def _run_provider_events(engine) -> int:
    from flexvpn.outbox import claim_events

    claims = claim_events(
        engine,
        limit=20,
        lease=provisioning.PROVIDER_LEASE,
        event_types=provisioning.PROVIDER_EVENTS,
    )
    with xui_service.writer_scope():
        for claim in claims:
            asyncio.run(provisioning.handle_claim(engine, claim, provisioning.runtime_adapter))
    return len(claims)


def test_a_fenced_service_is_not_read_from_the_panel_every_minute(engine, data, xui):
    """A deleted (or refunded, or suspended) service is fenced: a read could never be
    recorded, so it is not requested every minute."""
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    _ops_poll(engine, sub.id)
    with Session(engine) as s, s.begin():
        service_lifecycle.request_deletion(s, data.actor, sub.id)  # removal not run yet
    reads = len(panel.calls)
    _ops_poll(engine, sub.id)
    assert len(panel.calls) == reads  # no panel request
    with Session(engine) as s:
        poll = s.get(ProviderPoll, sub.id)
        assert poll.next_poll_at > datetime.now(UTC) + timedelta(minutes=20)


def test_refunded_renewal_keeps_earlier_rights_and_pending_work_runs_after(
    engine, data, xui, phase2_owner
):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    email = sub.provider_account_id
    panel.traffic(email, GIB)
    _ops_poll(engine, sub.id)
    before = dict(panel.client(email))
    renewal_order, _ = renew(engine, data, sub.id, "renew-then-refund")
    _ops_poll(engine, sub.id)
    op_id = _pending_rotation(engine, data, sub.id)
    _refund(engine, phase2_owner, renewal_order)
    with Session(engine) as s:
        assert s.get(ProviderOperation, op_id).status == "pending"  # service still usable
    with xui_service.writer_scope(), pytest.raises(ValueError, match="Refund not yet applied"):
        asyncio.run(provisioning.execute_operation(engine, op_id))
    assert _run_refund_events(engine) == 1  # no longer waits for the pending work
    restored = dict(panel.client(email))
    assert (restored["totalGB"], restored["expiryTime"]) == (
        before["totalGB"],
        before["expiryTime"],
    )
    with xui_service.writer_scope():
        asyncio.run(provisioning.execute_operation(engine, op_id))
    after = panel.client(email)
    assert after["password"] != restored["password"]
    assert (after["totalGB"], after["expiryTime"]) == (before["totalGB"], before["expiryTime"])


# ------------------------------------------ 4. renewed on the panel before the removal ran


def _ended_xui(engine, data, xui):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    email = sub.provider_account_id
    panel.traffic(email, GIB)
    _ops_poll(engine, sub.id)
    past = datetime.now(UTC) - timedelta(minutes=1)
    _time_passes(engine, sub.id, expiry=past)
    ms = int(past.timestamp() * 1000)
    panel.client(email)["expiryTime"] = panel.rows[email]["expiryTime"] = ms
    _ops_poll(engine, sub.id)
    assert service(engine).state == "expired"
    service_end.run(engine)
    _grace_passes(engine, sub.id, 7.1)
    _ops_poll(engine, sub.id)
    return panel, sub, email


def _renew_on_panel(panel, email):
    future = int((datetime.now(UTC) + timedelta(days=30)).timestamp() * 1000)
    panel.client(email)["expiryTime"] = panel.rows[email]["expiryTime"] = future


def _money(engine):
    with Session(engine) as s:
        return (
            s.scalar(select(func.count()).select_from(JournalEntry)),
            s.scalar(select(func.count()).select_from(ServiceOrder)),
        )


def test_removal_is_withdrawn_when_the_panel_renewed_the_service_after_the_decision(
    engine, data, xui
):
    panel, sub, email = _ended_xui(engine, data, xui)
    assert service_end.run(engine).removals == 1
    _renew_on_panel(panel, email)
    money = _money(engine)
    with xui_service.writer_scope():
        assert asyncio.run(service_lifecycle.revoke_provider(engine, sub.id)) == "withdrawn"
    assert any(c["email"] == email for c in panel.clients)  # never deleted
    assert _money(engine) == money  # nothing financial
    with Session(engine) as s, s.begin():
        assert s.get(ServiceRevocation, sub.id) is None
        assert s.get(SubscriptionRestriction, sub.id) is None
        assert _cycle(engine, sub.id).cancel_reason == "available_on_panel"
        service_lifecycle._owned_live(s, data.actor, sub.id)  # the customer's service again
    # a later deletion by the customer still works (no left-over deduplication)
    with Session(engine) as s, s.begin():
        service_lifecycle.request_deletion(s, data.actor, sub.id)
    with xui_service.writer_scope():
        assert asyncio.run(service_lifecycle.revoke_provider(engine, sub.id)) == "succeeded"


def test_a_service_renewed_on_the_panel_ends_again_with_its_own_reminders_and_removal(
    engine, data, xui
):
    panel, sub, email = _ended_xui(engine, data, xui)
    assert service_end.run(engine).removals == 1
    _renew_on_panel(panel, email)
    with xui_service.writer_scope():
        assert asyncio.run(service_lifecycle.revoke_provider(engine, sub.id)) == "withdrawn"
    first = {e.deduplication_key for e in _events(engine, "subscription.expired")}
    service_end.run(engine)  # still in use on the panel: nothing new
    assert _cycle(engine, sub.id).cancelled_at is not None
    # the panel validity ends again
    past = int((datetime.now(UTC) - timedelta(minutes=1)).timestamp() * 1000)
    panel.client(email)["expiryTime"] = panel.rows[email]["expiryTime"] = past
    _ops_poll(engine, sub.id)
    service_end.run(engine)
    row = _cycle(engine, sub.id)
    assert (row.generation, row.cancelled_at, row.removal_requested_at) == (1, None, None)
    again = [e for e in _events(engine, "subscription.expired") if e.deduplication_key not in first]
    assert len(again) == 1 and again[0].payload["generation"] == 1  # a new end message
    with Session(engine) as s:
        sub_row = s.get(Subscription, sub.id)
        # a message of the first end is no longer valid for this cycle
        assert (
            service_end.reminder_still_valid(s, sub_row, {**again[0].payload, "generation": 0})
            is None
        )
        assert service_end.reminder_still_valid(s, sub_row, again[0].payload) is not None
    assert service_end.run(engine).removals == 0  # its own retention starts now
    _grace_passes(engine, sub.id, 7.1)
    _ops_poll(engine, sub.id)
    assert service_end.run(engine).removals == 1
    with xui_service.writer_scope():
        assert asyncio.run(service_lifecycle.revoke_provider(engine, sub.id)) == "succeeded"
    assert all(c["email"] != email for c in panel.clients)


def test_removal_is_cancelled_when_a_fresh_read_shows_the_panel_renewed_it(engine, data, xui):
    panel, sub, email = _ended_xui(engine, data, xui)
    _renew_on_panel(panel, email)
    _ops_poll(engine, sub.id)
    result = service_end.run(engine)
    assert result.removals == 0 and result.cancelled == 1
    assert _cycle(engine, sub.id).cancel_reason == "available_on_panel"
    with Session(engine) as s:
        # FlexVPN's own record differs from the panel: still reported to the admins
        assert s.get(Subscription, sub.id).last_error_code == "provider_divergence"


def test_an_unclear_read_before_an_automatic_removal_is_reported_not_deleted(engine, data, xui):
    panel, sub, email = _ended_xui(engine, data, xui)
    assert service_end.run(engine).removals == 1
    panel.client(email)["comment"] = "someone-else"  # no longer provably this service's client
    with xui_service.writer_scope():
        assert asyncio.run(service_lifecycle.revoke_provider(engine, sub.id)) == "manual_review"
    assert any(c["email"] == email for c in panel.clients)
    assert len(_events(engine, "service.revocation_manual_review")) == 1


# -------------------------------------------------------- 5. one blocked end blocks nothing


def _services(engine, owner, count):
    from test_subscriptions import activate, seed

    from flexvpn.models import ProviderBinding

    result = []
    with Session(engine) as s, s.begin():
        base = seed(s, owner)
        for _ in range(count):
            sub = activate(s, base)
            op = s.scalar(
                select(ProviderOperation).where(ProviderOperation.subscription_id == sub.id)
            )
            s.add(
                ProviderBinding(
                    subscription_id=sub.id,
                    operation_id=op.id,
                    provider_connection_id=base.connection,
                    endpoint="https://panel.example.test",
                    group_external_id="fixture-group",
                    username=f"r{sub.id.hex[:7]}",
                    ownership_marker=f"flexvpn:{op.id}",
                )
            )
            s.flush()
            s.expunge(sub)
            result.append((sub, base))
    return result


def _used_up(engine, sub, base, at):
    from test_subscriptions import observe

    with Session(engine) as s, s.begin():
        observe(s, base, sub, remaining=0, when=at, ref=f"fixture:{sub.id}")


def test_a_blocked_removal_never_holds_the_others(engine, phase2_owner, monkeypatch):
    from test_service_end import _read

    monkeypatch.setattr(service_end, "REMOVALS_PER_RUN", 1)
    (blocked, base), (ok, _) = _services(engine, phase2_owner, 2)
    for sub in (blocked, ok):
        _used_up(engine, sub, base, datetime.now(UTC))
    service_end.run(engine)  # the backfill records both ends
    _grace_passes(engine, blocked.id, 8)  # the earliest
    _grace_passes(engine, ok.id, 7.1)
    for sub in (blocked, ok):
        _read(engine, sub, "limited")
    with Session(engine) as s, s.begin():  # e.g. its panel cannot be read right now
        s.execute(text("ALTER TABLE subscriptions DISABLE TRIGGER USER"))
        s.execute(
            update(Subscription).where(Subscription.id == blocked.id).values(sync_status="error")
        )
        s.execute(text("ALTER TABLE subscriptions ENABLE TRIGGER USER"))
    result = service_end.run(engine)
    assert (result.removals, result.held) == (1, 1)
    with Session(engine) as s:
        assert s.get(ServiceRevocation, ok.id) is not None
        assert s.get(ServiceRevocation, blocked.id) is None


def test_rounds_are_bounded_and_every_open_cycle_gets_its_turn(engine, phase2_owner):
    services = _services(engine, phase2_owner, 3)
    for sub, base in services:
        _used_up(engine, sub, base, datetime.now(UTC))
    service_end.run(engine)
    with Session(engine) as s:
        first = dict(
            s.execute(select(ServiceEndCycle.subscription_id, ServiceEndCycle.checked_at)).all()
        )
    assert len(first) == 3
    turns = []
    for _ in range(3):
        service_end.run(engine, limit=1)  # one open cycle per round
        with Session(engine) as s:
            now_checked = dict(
                s.execute(select(ServiceEndCycle.subscription_id, ServiceEndCycle.checked_at)).all()
            )
        moved = [sid for sid, at in now_checked.items() if at != first[sid]]
        turns.append(set(moved))
        first = now_checked
        assert len(moved) == 1
    # least recently checked first: each of the three had its turn once
    assert set().union(*turns) == {sub.id for sub, _ in services}


def test_used_up_services_are_found_beyond_the_first_batch(engine, phase2_owner):
    services = _services(engine, phase2_owner, 3)
    later = max(services, key=lambda item: item[0].id)  # last by id, beyond a batch of 1
    from test_subscriptions import observe

    for sub, base in services:
        with Session(engine) as s, s.begin():
            observe(s, base, sub, remaining=5 * 2**30, ref=f"fixture:a{sub.id}")
    _used_up(engine, later[0], later[1], datetime.now(UTC))
    assert service_end.run(engine, limit=1).backfilled == 1
    assert _cycle(engine, later[0].id).cause == "traffic"


# --------------------------------------- 6. one fault never stops the others' notices


def test_one_failing_service_never_stops_the_alert_round(engine, data, xui, monkeypatch):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    email = sub.provider_account_id
    panel.traffic(email, int(panel.client(email)["totalGB"] * 0.85))
    with Session(engine) as s, s.begin():
        s.get(ProviderPoll, sub.id).next_poll_at = datetime.now(UTC)
    asyncio.run(provisioning.poll_subscription(engine, sub.id))  # no evaluation yet
    real = subscription_alerts.evaluate_alerts
    calls = []

    def flaky(session, subscription_id):
        calls.append(subscription_id)
        if len(calls) == 1:
            raise RuntimeError("one faulty service")
        return real(session, subscription_id)

    monkeypatch.setattr(subscription_alerts, "evaluate_alerts", flaky)
    from flexvpn.models import SubscriptionEvaluation

    def broken(engine):
        raise RuntimeError("service end round broken")

    monkeypatch.setattr(service_end, "run", broken)
    subscription_alerts.maintenance(engine)  # both faults stay inside the round
    with Session(engine) as s:
        assert s.get(SubscriptionEvaluation, sub.id) is not None  # moved back in the queue
    with Session(engine) as s, s.begin():
        s.get(ProviderPoll, sub.id).next_poll_at = datetime.now(UTC)
    asyncio.run(provisioning.poll_subscription(engine, sub.id))
    subscription_alerts.maintenance(engine)
    assert len(_events(engine, "subscription.usage_warning")) == 1


# ------------------------------------------ 6. a deletion survives a long panel outage


def test_a_deletion_waits_out_an_outage_and_completes(engine, data, xui):
    panel, order_id, *_ = xui
    buy(engine, data, order_id)
    deliver(engine)
    sub = service(engine)
    with Session(engine) as s, s.begin():
        service_lifecycle.request_deletion(s, data.actor, sub.id)
    panel.offline = True
    with xui_service.writer_scope():
        for _ in range(service_lifecycle.MAX_REVOCATION_ATTEMPTS + 3):
            assert asyncio.run(service_lifecycle.revoke_provider(engine, sub.id)) == "pending"
    assert len(_events(engine, "service.revocation_manual_review")) == 1  # told once
    panel.offline = False
    with xui_service.writer_scope():
        assert asyncio.run(service_lifecycle.revoke_provider(engine, sub.id)) == "succeeded"
    assert all(c["email"] != sub.provider_account_id for c in panel.clients)


# ------------------------------------------------- migration 0049 -> 0050 with real history


SERVICE_TABLES = (
    "subscriptions",
    "subscription_terms",
    "subscription_events",
    "subscription_restrictions",
    "provider_bindings",
    "provider_operations",
    "provider_operation_events",
    "provider_observations",
    "usage_snapshots",
    "provider_polls",
    "service_revocations",
    "refund_cases",
    "renewal_rollbacks",
    "wallet_accounts",
    "service_end_cycles",
)


def test_migration_0049_to_0050_keeps_customers_services_and_money_unchanged(
    engine, data, xui, phase2_owner
):
    from alembic import command
    from sqlalchemy.exc import DBAPIError
    from test_release_gate_upgrade_migration import CONFIG, FINANCIAL, snapshot, version

    # Real history: purchase, use, a renewal and its refund, an ended service with reminders,
    # an automatic removal requested, and a customer's own deletion.
    panel, sub, email = _ended_xui(engine, data, xui)
    assert service_end.run(engine).removals == 1
    with Session(engine) as s, s.begin():
        order = create_xui_order(s, data)
    buy(engine, data, order, key="fund-second")
    deliver(engine)
    second = service(engine)
    panel.traffic(second.provider_account_id, GIB)
    _ops_poll(engine, second.id)
    renewal, _ = renew(engine, data, second.id, "renew-for-migration")
    _ops_poll(engine, second.id)
    _refund(engine, phase2_owner, renewal)
    tables = FINANCIAL + SERVICE_TABLES
    new_columns = ("generation", "checked_at")
    head = snapshot(engine, tables, strip=new_columns)
    with Session(engine) as s:
        cycles = s.scalar(select(func.count()).select_from(ServiceEndCycle))
        assert cycles >= 1

    command.downgrade(CONFIG, "0049_imported_services")
    assert version(engine) == "0049_imported_services"
    assert snapshot(engine, tables, strip=new_columns) == head
    command.upgrade(CONFIG, "head")
    command.check(CONFIG)
    assert version(engine) == "0050_service_end_safety"
    assert snapshot(engine, tables, strip=new_columns) == head  # nothing changed or lost
    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT DISTINCT generation, checked_at FROM service_end_cycles")
        ).all() == [(0, None)]

    # The retained-history guards still hold after the upgrade: a customer's own deletion
    # and an automatic removal's restriction (while its tombstone exists) are permanent.
    with Session(engine) as s, s.begin():
        service_lifecycle.request_deletion(s, data.actor, second.id)
    with pytest.raises(DBAPIError, match="retained"), engine.begin() as connection:
        connection.execute(
            text("DELETE FROM service_revocations WHERE subscription_id = :s"), {"s": second.id}
        )
    with pytest.raises(DBAPIError, match="Permanent termination"), engine.begin() as connection:
        connection.execute(
            text("DELETE FROM subscription_restrictions WHERE subscription_id = :s"),
            {"s": sub.id},
        )


def create_xui_order(session, data):
    from test_orders_wallet import make_order

    return make_order(session, data).id
