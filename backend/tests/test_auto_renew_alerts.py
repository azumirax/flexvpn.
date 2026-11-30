# ruff: noqa: F811
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from catalog_fixtures import publish_version as publish_mapped_version
from paid_fixtures import availability
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data, make_order  # noqa: F401
from test_promotions_controls import grant
from test_refunds import deliver, observe, renewal, wallet_order

from flexvpn import auto_renew as auto_renew_domain
from flexvpn import (
    catalog,
    inventory,
    refunds,
    renewal_settings,
    subscription_alerts,
)
from flexvpn.customer_controls import set_block
from flexvpn.models import (
    AutoRenewAttempt,
    AutoRenewPreference,
    OrderFunding,
    OrderSettlement,
    OutboxEvent,
    PaymentAttempt,
    ServiceOrder,
    Subscription,
    SubscriptionTerm,
)


class AutoRenewHarness:
    """Complete the new provider-readiness handoff with synthetic local evidence."""

    def __init__(self, domain):
        object.__setattr__(self, "domain", domain)

    def __getattr__(self, name):
        return getattr(self.domain, name)

    def __setattr__(self, name, value):
        setattr(self.domain, name, value)

    def evaluate(self, session, subscription_id, **kwargs):
        result = self.domain.evaluate(session, subscription_id, **kwargs)
        current = attempt(session, subscription_id)
        order = (
            session.get(ServiceOrder, current.order_id) if current and current.order_id else None
        )
        if (
            "verification" not in kwargs
            and current is not None
            and current.state == "eligible"
            and order is not None
            and order.status == "pending"
        ):
            result = self.domain.evaluate(
                session,
                subscription_id,
                **kwargs,
                verification=availability(session, order.id),
            )
        return result

    def confirm_recovery(self, session, actor, subscription_id, **kwargs):
        result = self.domain.confirm_recovery(session, actor, subscription_id, **kwargs)
        if kwargs["accept"] and result.state == "confirmation" and result.order_id is not None:
            result = self.domain.confirm_recovery(
                session,
                actor,
                subscription_id,
                **kwargs,
                verification=availability(session, result.order_id),
            )
        return result


auto_renew = AutoRenewHarness(auto_renew_domain)


@pytest.fixture
def active(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        oid = wallet_order(s, data)
        sub = deliver(s, phase2_owner, data, oid)
        return sub.id


def enable(s, data, sub_id):
    return auto_renew.set_preference(s, data.actor, sub_id, enabled=True, key=str(uuid4()))


def trigger(s, sub_id, remaining=500_000_000):
    return observe(s, s.get(Subscription, sub_id), remaining=remaining)


def configure(s, owner, **values):
    return renewal_settings.configure(
        s, owner.principal, key=str(uuid4()), data=renewal_settings.AutoRenewConfiguration(**values)
    )


def notices(s, kind):
    return list(s.scalars(select(OutboxEvent).where(OutboxEvent.event_type == kind)))


def attempt(s, sub_id):
    return s.scalar(select(AutoRenewAttempt).where(AutoRenewAttempt.subscription_id == sub_id))


def confirm(s, data, sub_id, accept=True, **overrides):
    a = attempt(s, sub_id)
    return auto_renew.confirm_recovery(
        s,
        data.actor,
        sub_id,
        **{
            "cycle_id": a.cycle_id,
            "request_id": a.id,
            "accept": accept,
            "key": str(uuid4()),
            **overrides,
        },
    )


def race(engine, actions):
    barrier = Barrier(len(actions))

    def run(action):
        barrier.wait(timeout=10)
        try:
            with Session(engine) as s, s.begin():
                action(s)
            return True
        except (ValueError, PermissionError):
            return False

    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        return list(pool.map(run, actions))


def test_default_off_enable_disable_and_owner_boundary(engine, data, active):
    with Session(engine) as s, s.begin():
        assert auto_renew.evaluate(s, active) is None
        assert not AutoRenewPreference.__table__.c.desired_enabled.server_default.arg.text == "true"
        with pytest.raises(LookupError):
            auto_renew.set_preference(s, data.recipient, active, enabled=True, key="wrong")
        assert enable(s, data, active).desired_enabled
        assert not auto_renew.set_preference(
            s, data.actor, active, enabled=False, key="off"
        ).desired_enabled


@pytest.mark.parametrize("time_on,traffic_on", [(True, False), (False, True), (True, True)])
def test_triggers_single_settlement_and_intent(
    engine, data, active, phase2_owner, time_on, traffic_on
):
    with Session(engine) as s, s.begin():
        enable(s, data, active)
        configure(
            s,
            phase2_owner,
            time_enabled=time_on,
            traffic_enabled=traffic_on,
            remaining_time_threshold_seconds=31 * 86400,
        )
        trigger(s, active)
        credit(s, data, cash=1_000_002)
        for _ in range(3):
            assert auto_renew.evaluate(s, active).operational_state == "AWAITING_FULFILLMENT"
        a = attempt(s, active)
        assert s.get(ServiceOrder, a.order_id).service_amount_rial == 500001
        assert len(notices(s, "auto_renew.financially_accepted")) == 1
        assert (
            sum(e.aggregate_id == a.order_id for e in notices(s, "order.fulfillment_requested"))
            == 1
        )
        assert s.scalar(select(func.count()).select_from(PaymentAttempt)) == 0
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 2


@pytest.mark.parametrize("time_on", [False, True])
def test_stale_traffic_independent_authoritative_time(engine, data, active, phase2_owner, time_on):
    with Session(engine) as s, s.begin():
        enable(s, data, active)
        configure(
            s, phase2_owner, time_enabled=time_on, remaining_time_threshold_seconds=31 * 86400
        )
        observe(s, s.get(Subscription, active), remaining=0, fresh=False)
        credit(s, data, cash=500001)
        value = auto_renew.evaluate(s, active)
        assert value.operational_state == ("AWAITING_FULFILLMENT" if time_on else "ACTIVE")


def test_default_one_day_time_trigger(engine, data, active, monkeypatch):
    with Session(engine) as s, s.begin():
        enable(s, data, active)
        sub = s.get(Subscription, active)
        credit(s, data, cash=500001)
        monkeypatch.setattr(auto_renew, "now", lambda s: sub.expiry_at - timedelta(hours=23))
        assert auto_renew.evaluate(s, active).operational_state == "AWAITING_FULFILLMENT"


def test_promo_first_cash_second_no_manual_discount(engine, data, active, phase2_owner):
    with Session(engine) as s, s.begin():
        enable(s, data, active)
        trigger(s, active)
        grant(s, phase2_owner, data.actor.user_id, 200001)
        credit(s, data, cash=400000)
        auto_renew.evaluate(s, active)
        a = attempt(s, active)
        funding = s.get(OrderFunding, a.order_id)
        assert (
            funding.promotional_contribution_rial,
            funding.cash_contribution_rial,
            funding.bank_base_remainder_rial,
        ) == (200001, 300000, 0)
        assert s.get(ServiceOrder, a.order_id).discount_snapshot_id is None
        assert notices(s, "auto_renew.financially_accepted")[0].payload["amount_rial"] == 500001


@pytest.mark.parametrize("accept", [True, False])
def test_balance_recovery_confirmation_once_preference_preserved(engine, data, active, accept):
    with Session(engine) as s, s.begin():
        pref = enable(s, data, active)
        trigger(s, active)
        credit(s, data, cash=100000)
        for _ in range(3):
            assert auto_renew.evaluate(s, active).operational_state == "WAITING_BALANCE"
        assert pref.desired_enabled
        assert s.scalar(select(func.count()).select_from(ServiceOrder)) == 1
        credit(s, data, cash=400001)
        for _ in range(3):
            assert auto_renew.evaluate(s, active).operational_state == "WAITING_TOPUP_CONFIRMATION"
        assert len(notices(s, "auto_renew.insufficient_balance")) == 1
        assert len(notices(s, "auto_renew.topup_confirmation_required")) == 1
        assert confirm(s, data, active, accept).state == ("accepted" if accept else "declined")
        confirm(s, data, active, accept)
        for _ in range(3):
            auto_renew.evaluate(s, active)
        assert pref.desired_enabled
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == (2 if accept else 1)


def waiting(s, data, active):
    enable(s, data, active)
    trigger(s, active)
    auto_renew.evaluate(s, active)
    credit(s, data, cash=1_000_002)
    auto_renew.evaluate(s, active)


@pytest.mark.parametrize("reason", ["owner", "cycle", "request", "block", "delete", "manual"])
def test_recovery_stale_or_unauthorized_fails_closed(engine, data, active, phase2_owner, reason):
    with Session(engine) as s, s.begin():
        waiting(s, data, active)
        a = attempt(s, active)
        args = dict(actor=data.actor, cycle_id=a.cycle_id, request_id=a.id)
        if reason == "owner":
            args["actor"] = data.recipient
        elif reason in {"cycle", "request"}:
            args[f"{reason}_id"] = uuid4()
        elif reason == "block":
            set_block(
                s,
                phase2_owner.principal,
                key="block",
                user_id=data.actor.user_id,
                blocked=True,
                reason="fixture",
            )
        elif reason == "delete":
            refunds.voluntarily_delete(s, data.actor, active)
        else:
            renewal(s, data, s.get(Subscription, active))
        with pytest.raises((ValueError, PermissionError, LookupError)):
            auto_renew.confirm_recovery(s, subscription_id=active, accept=True, key="stale", **args)


def test_current_price_version_used(engine, data, active, phase2_owner):
    with Session(engine) as s, s.begin():
        enable(s, data, active)
        trigger(s, active)
        v = publish_mapped_version(
            s,
            phase2_owner.principal,
            data.product_id,
            catalog.VersionInput(
                traffic_bytes=20_000_000_000,
                duration_days=40,
                selling_price_rials=700001,
                cost_per_gb_rials=10000,
            ),
        )
        credit(s, data, cash=700001)
        auto_renew.evaluate(s, active)
        order = s.get(ServiceOrder, attempt(s, active).order_id)
        assert (order.product_version_id, order.service_amount_rial, order.duration_days) == (
            v.id,
            700001,
            40,
        )


@pytest.mark.parametrize("pause", ["engine_enabled", "user_bot_enabled"])
def test_global_pause_preserves_preference(engine, data, active, phase2_owner, pause):
    with Session(engine) as s, s.begin():
        enable(s, data, active)
        trigger(s, active)
        credit(s, data, cash=500001)
        configure(s, phase2_owner, **{pause: False})
        pref = auto_renew.evaluate(s, active)
        assert pref.desired_enabled and pref.operational_state == "ADMIN_PAUSED"
        assert attempt(s, active) is None
        configure(s, phase2_owner)
        assert auto_renew.evaluate(s, active).operational_state == "AWAITING_FULFILLMENT"


@pytest.mark.parametrize("counted", [False, True])
def test_sold_out_policy_restock(engine, data, active, phase2_owner, counted):
    with Session(engine) as s, s.begin():
        enable(s, data, active)
        trigger(s, active)
        credit(s, data, cash=500001)
        inventory.configure(
            s,
            phase2_owner.principal,
            data.product_id,
            key="empty",
            data=inventory.InventoryInput(enabled=True, count_renewals=counted),
        )
        value = auto_renew.evaluate(s, active)
        assert value.operational_state == ("SOLD_OUT" if counted else "AWAITING_FULFILLMENT")
        if counted:
            assert len(notices(s, "auto_renew.sold_out")) == 1
            inventory.configure(
                s,
                phase2_owner.principal,
                data.product_id,
                key="restock",
                data=inventory.InventoryInput(enabled=True, count_renewals=True, add_units=1),
            )
            assert auto_renew.evaluate(s, active).operational_state == "AWAITING_FULFILLMENT"


def test_restock_cannot_charge_from_an_expired_traffic_trigger(engine, data, active, phase2_owner):
    with Session(engine) as s, s.begin():
        enable(s, data, active)
        configure(s, phase2_owner, time_enabled=False)
        trigger(s, active)
        credit(s, data, cash=500001)
        inventory.configure(
            s,
            phase2_owner.principal,
            data.product_id,
            key="empty",
            data=inventory.InventoryInput(enabled=True, count_renewals=True),
        )
        assert auto_renew.evaluate(s, active).operational_state == "SOLD_OUT"
        observe(s, s.get(Subscription, active), remaining=0, fresh=False)
        inventory.configure(
            s,
            phase2_owner.principal,
            data.product_id,
            key="restock",
            data=inventory.InventoryInput(enabled=True, count_renewals=True, add_units=1),
        )
        assert auto_renew.evaluate(s, active).operational_state == "ACTIVE"
        assert attempt(s, active).order_id is None
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 1
        trigger(s, active)
        assert auto_renew.evaluate(s, active).operational_state == "AWAITING_FULFILLMENT"


@pytest.mark.parametrize("remaining", [999_999_999, 1_000_000_000, 1_000_000_001])
def test_default_decimal_gb_trigger_strict_boundary(engine, data, active, phase2_owner, remaining):
    with Session(engine) as s, s.begin():
        enable(s, data, active)
        configure(s, phase2_owner, time_enabled=False)
        trigger(s, active, remaining=remaining)
        credit(s, data, cash=500001)
        assert auto_renew.evaluate(s, active).operational_state == (
            "AWAITING_FULFILLMENT" if remaining < 1_000_000_000 else "ACTIVE"
        )


@pytest.mark.parametrize("opponent", ["worker", "manual", "block", "delete", "refund"])
def test_auto_renew_races(engine, data, active, phase2_owner, opponent):
    with Session(engine) as s, s.begin():
        enable(s, data, active)
        trigger(s, active)
        credit(s, data, cash=1_000_002)
        oid = s.get(SubscriptionTerm, s.get(Subscription, active).confirmed_term_id).source_ref

    def other(s):
        if opponent == "worker":
            auto_renew.evaluate(s, active)
        elif opponent == "manual":
            sub = s.get(Subscription, active)
            renewal(s, data, sub)
        elif opponent == "block":
            set_block(
                s,
                phase2_owner.principal,
                key="block",
                user_id=data.actor.user_id,
                blocked=True,
                reason="fixture",
            )
        elif opponent == "delete":
            refunds.voluntarily_delete(s, data.actor, active)
        else:
            refunds.request_refund(
                s, phase2_owner.principal, oid, key="refund", category="SERVICE_NOT_DELIVERED"
            )

    race(engine, [lambda s: auto_renew.evaluate(s, active), other])
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) <= 2
        assert len(notices(s, "auto_renew.financially_accepted")) <= 1


def test_concurrent_topup_and_confirmation(engine, data, active):
    with Session(engine) as s, s.begin():
        enable(s, data, active)
        trigger(s, active)
        auto_renew.evaluate(s, active)
    race(engine, [lambda s: credit(s, data, cash=500001), lambda s: auto_renew.evaluate(s, active)])
    with Session(engine) as s, s.begin():
        auto_renew.evaluate(s, active)
        assert attempt(s, active).state == "confirmation"
    race(engine, [lambda s: confirm(s, data, active)] * 2)
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 2


@pytest.mark.parametrize(
    "used,expected", [(79, []), (80, [80]), (89, [80]), (90, [90]), (92, [90])]
)
def test_usage_highest_only_and_once(engine, data, active, used, expected):
    with Session(engine) as s, s.begin():
        sub = s.get(Subscription, active)
        term = s.get(SubscriptionTerm, sub.confirmed_term_id)
        observe(s, sub, remaining=term.resulting_bytes * (100 - used) // 100)
        subscription_alerts.evaluate_alerts(s, active)
        subscription_alerts.evaluate_alerts(s, active)
        assert [
            e.payload["threshold"] for e in notices(s, "subscription.usage_warning")
        ] == expected
        assert s.get(AutoRenewPreference, active) is None


def test_usage_progression_settings_changes_and_invalid_observations(
    engine, data, active, phase2_owner
):
    with Session(engine) as s, s.begin():
        sub = s.get(Subscription, active)
        term = s.get(SubscriptionTerm, sub.confirmed_term_id)
        for percent in (79, 92):
            observe(s, sub, remaining=term.resulting_bytes * (100 - percent) // 100)
            subscription_alerts.evaluate_alerts(s, active)
        assert len(notices(s, "subscription.usage_warning")) == 1
        renewal_settings.configure(
            s,
            phase2_owner.principal,
            key="thresholds",
            data=renewal_settings.AlertConfiguration(
                usage=[renewal_settings.UsageThreshold(percentage=85)]
            ),
        )
        assert subscription_alerts.evaluate_alerts(s, active) == 0
        observe(s, sub, remaining=term.resulting_bytes + 1)
        assert subscription_alerts.evaluate_alerts(s, active) == 0


@pytest.mark.parametrize("hours,expected", [(25, []), (23, [86400]), (5, [21600])])
def test_time_warning_default_off_and_urgency(engine, active, monkeypatch, hours, expected):
    with Session(engine) as s, s.begin():
        sub = s.get(Subscription, active)
        monkeypatch.setattr(
            subscription_alerts, "now", lambda s: sub.expiry_at - timedelta(hours=hours)
        )
        subscription_alerts.evaluate_alerts(s, active)
        subscription_alerts.evaluate_alerts(s, active)
        assert [e.payload["threshold"] for e in notices(s, "subscription.time_warning")] == expected


@pytest.mark.parametrize(
    "settings",
    [
        {"usage": [{"percentage": 0}]},
        {"usage": [{"percentage": 100}]},
        {"usage": [{"percentage": 80}, {"percentage": 80}]},
        {"time": [{"seconds": 0}]},
        {"time": [{"seconds": 1}, {"seconds": 1}]},
        {"usage": [{"percentage": p} for p in range(1, 12)]},
    ],
)
def test_typed_threshold_validation(settings):
    with pytest.raises(ValidationError):
        renewal_settings.AlertConfiguration.model_validate(settings)


def test_worker_registration_and_bounded_selection(engine, active):
    from flexvpn.worker import app

    assert {v["task"] for v in app.conf.beat_schedule.values()} == {
        "flexvpn.payment_operations",
        "flexvpn.customer_operations",
        "flexvpn.subscription_operations",
        "flexvpn.backup_operations",
        "flexvpn.data_retention",  # Issue #102
    }
    assert subscription_alerts.maintenance(engine, limit=1) == 1
    with pytest.raises(ValueError):
        subscription_alerts.maintenance(engine, limit=501)


@pytest.mark.parametrize("kind", ["product", "category", "version"])
def test_unavailable_plan_requires_manual_selection(engine, data, active, phase2_owner, kind):
    from flexvpn.models import Product

    with Session(engine) as s, s.begin():
        enable(s, data, active)
        trigger(s, active)
        credit(s, data, cash=500001)
        if kind == "product":
            catalog.set_product_state(
                s, phase2_owner.principal, data.product_id, catalog.Availability.DISABLED
            )
        elif kind == "category":
            product = s.get(Product, data.product_id)
            catalog.set_category_state(
                s, phase2_owner.principal, product.category_id, catalog.Availability.DISABLED
            )
        else:
            publish_mapped_version(
                s,
                phase2_owner.principal,
                data.product_id,
                catalog.VersionInput(
                    traffic_bytes=10**10,
                    duration_days=30,
                    selling_price_rials=500001,
                    cost_per_gb_rials=0,
                    availability=catalog.Availability.DISABLED,
                ),
            )
        for _ in range(2):
            assert auto_renew.evaluate(s, active).operational_state == "PLAN_UNAVAILABLE"
        assert len(notices(s, "auto_renew.plan_unavailable")) == 1
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 1


@pytest.mark.parametrize("kind", ["usage", "time"])
@pytest.mark.parametrize(
    "thresholds,expected", [([], []), ([80], [80]), ([90], [90]), ([65, 85], [85])]
)
def test_warning_custom_and_independent_flags(
    engine, active, phase2_owner, monkeypatch, kind, thresholds, expected
):
    with Session(engine) as s, s.begin():
        sub = s.get(Subscription, active)
        term = s.get(SubscriptionTerm, sub.confirmed_term_id)
        observe(s, sub, remaining=term.resulting_bytes * 7 // 100)
        settings = renewal_settings.AlertConfiguration(
            usage=[renewal_settings.UsageThreshold(percentage=t) for t in thresholds]
            + [renewal_settings.UsageThreshold(percentage=99, enabled=False)],
            time=[renewal_settings.TimeThreshold(seconds=t * 3600) for t in thresholds]
            + [renewal_settings.TimeThreshold(seconds=1, enabled=False)],
        )
        renewal_settings.configure(s, phase2_owner.principal, key="custom", data=settings)
        if kind == "time":
            monkeypatch.setattr(
                subscription_alerts, "now", lambda s: sub.expiry_at - timedelta(hours=1)
            )
        subscription_alerts.evaluate_alerts(s, active)
        found = [e.payload["threshold"] for e in notices(s, f"subscription.{kind}_warning")]
        assert found == (
            expected if kind == "usage" else [min(thresholds) * 3600] if thresholds else []
        )


def test_cycle_reset_carryover_and_future_auto_renew(
    engine, data, active, phase2_owner, monkeypatch
):
    with Session(engine) as s, s.begin():
        sub = s.get(Subscription, active)
        original = sub.confirmed_term_id
        observe(s, sub, remaining=2_000_000_000)
        subscription_alerts.evaluate_alerts(s, active)
        with monkeypatch.context() as clock:
            clock.setattr(subscription_alerts, "now", lambda s: sub.expiry_at - timedelta(hours=5))
            assert subscription_alerts.evaluate_alerts(s, active) == 1
        enable(s, data, active)
        credit(s, data, cash=1_000_002)
        renewal(s, data, sub)
        assert sub.confirmed_term_id != original
        term = s.get(SubscriptionTerm, sub.confirmed_term_id)
        assert term.resulting_bytes == 12_000_000_001
        # 75% of the carried result is below 80%, even though it exceeds 80% of new traffic.
        observe(s, sub, remaining=3_000_000_001)
        assert subscription_alerts.evaluate_alerts(s, active) == 0
        observe(s, sub, remaining=2_000_000_000)
        assert subscription_alerts.evaluate_alerts(s, active) == 1
        assert len(notices(s, "subscription.usage_warning")) == 2
        monkeypatch.setattr(
            subscription_alerts, "now", lambda s: sub.expiry_at - timedelta(hours=5)
        )
        assert subscription_alerts.evaluate_alerts(s, active) == 1
        assert len(notices(s, "subscription.time_warning")) == 2
        monkeypatch.undo()
        trigger(s, active)
        assert auto_renew.evaluate(s, active).operational_state == "AWAITING_FULFILLMENT"


def test_time_midcycle_changes_do_not_repeat_lower_urgency(
    engine, active, phase2_owner, monkeypatch
):
    with Session(engine) as s, s.begin():
        sub = s.get(Subscription, active)
        monkeypatch.setattr(
            subscription_alerts, "now", lambda s: sub.expiry_at - timedelta(hours=5)
        )
        assert subscription_alerts.evaluate_alerts(s, active) == 1
        renewal_settings.configure(
            s,
            phase2_owner.principal,
            key="changed",
            data=renewal_settings.AlertConfiguration(
                time=[renewal_settings.TimeThreshold(seconds=8 * 3600)]
            ),
        )
        assert subscription_alerts.evaluate_alerts(s, active) == 0
        assert len(notices(s, "subscription.time_warning")) == 1


def test_price_increase_after_prompt_requires_sufficient_current_funds(
    engine, data, active, phase2_owner
):
    with Session(engine) as s, s.begin():
        waiting(s, data, active)
        publish_mapped_version(
            s,
            phase2_owner.principal,
            data.product_id,
            catalog.VersionInput(
                traffic_bytes=10**10,
                duration_days=30,
                selling_price_rials=2_000_004,
                cost_per_gb_rials=0,
            ),
        )
        with pytest.raises(ValueError, match="conditions changed"):
            confirm(s, data, active)
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 1
        credit(s, data, cash=1_000_002)
        assert confirm(s, data, active).state == "accepted"
        assert len(notices(s, "auto_renew.topup_confirmation_required")) == 1


def test_recovery_after_block_then_unblock_is_still_stale(engine, data, active, phase2_owner):
    with Session(engine) as s, s.begin():
        waiting(s, data, active)
        for blocked in (True, False):
            set_block(
                s,
                phase2_owner.principal,
                key=str(uuid4()),
                user_id=data.actor.user_id,
                blocked=blocked,
                reason="fixture",
            )
        with pytest.raises(ValueError, match="stale"):
            confirm(s, data, active)


def test_gift_beneficiary_funds_their_automatic_renewal(engine, data, phase2_owner):
    from dataclasses import replace

    from test_gifts import delivered

    from flexvpn.customer_controls import WalletAdjustmentInput, adjust_wallet

    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        recipient_data = replace(data, actor=data.recipient)
        enable(s, recipient_data, sub.id)
        trigger(s, sub.id)
        adjust_wallet(
            s,
            phase2_owner.principal,
            key="recipient-cash",
            data=WalletAdjustmentInput(
                user_id=data.recipient.user_id,
                action="cash_grant",
                amount_rial=500001,
                reason="fixture",
            ),
        )
        auto_renew.evaluate(s, sub.id)
        order = s.get(ServiceOrder, attempt(s, sub.id).order_id)
        assert order.purchaser_user_id == order.beneficiary_user_id == data.recipient.user_id


def test_telegram_recovery_quote_reads_current_authoritative_version(
    engine, data, active, phase2_owner, bootstrap_config
):
    from flexvpn.telegram_bot.domain import BotDomain

    domain = BotDomain(engine, bootstrap_config)
    with Session(engine) as s, s.begin():
        enable(s, data, active)
        trigger(s, active)
        credit(s, data, cash=100000)
        auto_renew.evaluate(s, active)
    # Not waiting for confirmation yet: nothing to quote.
    assert domain.auto_renew(data.actor, active).renewal_quote is None
    with Session(engine) as s, s.begin():
        credit(s, data, cash=400001)
        assert auto_renew.evaluate(s, active).operational_state == "WAITING_TOPUP_CONFIRMATION"
    quote = domain.auto_renew(data.actor, active).renewal_quote
    assert quote is not None and quote.price_rial == 500001
    with Session(engine) as s, s.begin():
        version = publish_mapped_version(
            s,
            phase2_owner.principal,
            data.product_id,
            catalog.VersionInput(
                traffic_bytes=20_000_000_000,
                duration_days=40,
                selling_price_rials=700001,
                cost_per_gb_rials=10000,
            ),
        )
        version_id = version.id
    changed = domain.auto_renew(data.actor, active).renewal_quote
    assert changed is not None and (changed.id, changed.price_rial) == (quote.id, 700001)
    assert changed.duration_days == 40
    with Session(engine) as s, s.begin():
        catalog.set_product_state(
            s, phase2_owner.principal, data.product_id, catalog.Availability.DISABLED
        )
        assert version_id
    # No current selectable version: no quote, and the backend keeps its PLAN_UNAVAILABLE rule.
    assert domain.auto_renew(data.actor, active).renewal_quote is None
    with Session(engine) as s, s.begin():
        assert auto_renew.evaluate(s, active).operational_state == "PLAN_UNAVAILABLE"
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 1
    assert domain.auto_renew(data.actor, active).renewal_quote is None
