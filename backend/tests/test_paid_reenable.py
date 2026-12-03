# ruff: noqa: F811
"""Owned synthetic v5.4.1 lifecycle with real immutable PostgreSQL evidence."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from order_helpers import wallet_order
from paid_fixtures import availability, create_order
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_live_provisioning import Panel
from test_orders_wallet import credit, data  # noqa: F401
from test_subscriptions import CONNECTION

from flexvpn import (
    orders,
    paid_fulfillment,
    paid_mutations,
    provider_config,
    provisioning,
    subscriptions,
)
from flexvpn.models import (
    OutboxEvent,
    PaidMutationResult,
    PaidProviderIntent,
    ProductProviderMapping,
    ProviderConnection,
    ProviderGroup,
    ProviderOperation,
    ProviderPoll,
    ServiceOrder,
    Subscription,
    SubscriptionTerm,
)
from flexvpn.paid_provider_contract import ReenableIntent
from flexvpn.payment_settlement import settle_wallet_order
from flexvpn.providers.base import ProviderError


class RenewalPanel(Panel):
    def __init__(self):
        super().__init__()
        self.activations = 0
        self.lose_activation = False
        self.lose_stage = False

    def handle(self, request):
        path = request.url.path
        if path.startswith("/api/user/by-id/") and request.method in ("PUT", "POST"):
            user = next(iter(self.users.values()))
            self.writes += 1
            if path.endswith("/active_next"):
                self.activations += 1
                plan = user["next_plan"]
                assert plan and not plan["add_remaining_traffic"]
                user.update(
                    data_limit=plan["data_limit"],
                    used_traffic=0,
                    status="active",
                    expire=(datetime.now(UTC) + timedelta(seconds=plan["expire"])).isoformat(),
                    next_plan=None,
                )
                if self.lose_activation:
                    self.lose_activation = False
                    raise httpx.ReadTimeout("synthetic lost response")
            else:
                body = json.loads(request.content)
                if "disabled" in body:
                    user["status"] = (
                        "disabled"
                        if body["disabled"]
                        else "on_hold"
                        if user.get("on_hold_expire_duration") is not None
                        else "active"
                    )
                elif "next_plan" in body:
                    user["next_plan"] = body["next_plan"]
                    if self.lose_stage:
                        self.lose_stage = False
                        raise httpx.ReadTimeout("synthetic lost staging response")
                else:
                    user.update(body)
                    if user.get("expire") == 0 or user["status"] == "on_hold":
                        user["expire"] = None
                    if user.get("on_hold_timeout") == 0:
                        user["on_hold_timeout"] = None
                    user["next_plan"] = None
            return httpx.Response(200, json=user)
        result = super().handle(request)
        if path == "/api/user" and request.method == "POST":
            next(iter(self.users.values()))["next_plan"] = None
        return result


def run(engine, operation_id, panel):
    asyncio.run(provisioning.execute_operation(engine, operation_id, panel.factory))


def toggle(engine, owner, sid, panel, *, disabled):
    with Session(engine) as s, s.begin():
        fn = subscriptions.request_disable if disabled else subscriptions.request_enable
        operation = fn(s, owner.principal, sid, uuid4()).id
    run(engine, operation, panel)
    return operation


@pytest.mark.parametrize(
    "never_used,lost,recovery",
    [
        (True, None, None),
        (True, "activation", None),
        (True, "stage", None),
        (False, "activation", None),
        pytest.param(True, None, "running", id="fallback-recovered-running"),
        pytest.param(True, None, "uncertain", id="fallback-recovered-uncertain"),
    ],
)
def test_pending_renewal_activation_and_later_reenable_fallback(
    engine, phase2_owner, data, never_used, lost, recovery
):
    panel = RenewalPanel()
    with Session(engine) as s, s.begin():
        connection = s.scalar(
            select(ProviderConnection).where(ProviderConnection.enabled)
        ) or provider_config.create_connection(
            s, phase2_owner.principal, provider_config.ConnectionInput(**CONNECTION)
        )
        asyncio.run(
            provisioning.refresh_groups(s, phase2_owner.principal, connection.id, panel.factory)
        )
        group = s.scalar(select(ProviderGroup).where(ProviderGroup.external_id == "9"))
        mapping = s.scalar(
            select(ProductProviderMapping).where(
                ProductProviderMapping.product_version_id == data.version_id,
                ProductProviderMapping.enabled,
            )
        )
        assert mapping.provider_group_id == group.id
        order_id = wallet_order(s, data)
        sub = subscriptions.prepare_paid_subscription(
            s, user_id=data.actor.user_id, product_id=data.product_id, source_ref=order_id
        )
        sid = sub.id
        op = s.scalar(select(ProviderOperation).where(ProviderOperation.business_key == order_id))
        provisioning.bind_operation(s, op)
        provision_id = op.id
    run(engine, provision_id, panel)
    user = next(iter(panel.users.values()))
    if not never_used:
        now = datetime.now(UTC)
        user.update(
            status="active",
            used_traffic=300,
            lifetime_used_traffic=500,
            online_at=now.isoformat(),
            on_hold_expire_duration=None,
            expire=(now + timedelta(days=30)).isoformat(),
        )
        with Session(engine) as s, s.begin():
            s.get(ProviderPoll, sid).next_poll_at = now
        asyncio.run(provisioning.poll_subscription(engine, sid, panel.factory))
    toggle(engine, phase2_owner, sid, panel, disabled=True)
    with Session(engine) as s, s.begin():
        credit(s, data, cash=500001)
        order = create_order(
            s,
            data.actor,
            key=str(uuid4()),
            data=orders.OrderInput(
                product_id=data.product_id,
                beneficiary_user_id=data.actor.user_id,
                kind="renewal",
                target_subscription_id=sid,
            ),
        )
        orders.reserve_funding(
            s,
            data.actor,
            order.id,
            key=str(uuid4()),
            mode="combined",
            verification=availability(s, order.id),
        )
        settle_wallet_order(
            s, data.actor, order.id, key=str(uuid4()), verification=availability(s, order.id)
        )
        renewal_order_id = order.id
    snapshot = asyncio.run(
        panel.factory(CONNECTION["endpoint"], CONNECTION["secret_ref"]).read_account("1")
    )
    with Session(engine) as s, s.begin():
        renewal = paid_fulfillment._prepare_renewal(
            s, s.get(ServiceOrder, renewal_order_id), snapshot
        ).id
    run(engine, renewal, panel)
    run(engine, renewal, panel)
    assert user["status"] == "disabled" and user["expire"] is None
    expected_remaining = user["data_limit"] - user["used_traffic"]
    lifetime = user["lifetime_used_traffic"]
    used = user["used_traffic"]
    with Session(engine) as s, s.begin():
        sub = s.get(Subscription, sid)
        assert sub.expiry_at is None and sub.activation_at is None
        assert paid_mutations.pending_reenable(s, sub)
        enable = subscriptions.request_enable(s, phase2_owner.principal, sid, uuid4()).id
    panel.lose_activation = lost == "activation"
    panel.lose_stage = lost == "stage"
    if lost:
        with pytest.raises(ProviderError, match="uncertain_mutation"):
            run(engine, enable, panel)
        with Session(engine) as s:
            sub = s.get(Subscription, sid)
            assert sub.state == "disabled" and sub.expiry_at is None
    run(engine, enable, panel)
    run(engine, enable, panel)
    assert panel.activations == 1
    assert user["data_limit"] - user["used_traffic"] == expected_remaining
    assert user["used_traffic"] == 0 and user["lifetime_used_traffic"] == lifetime
    with Session(engine) as s:
        sub = s.get(Subscription, sid)
        expiry = sub.expiry_at
        term = s.get(SubscriptionTerm, sub.confirmed_term_id)
        assert sub.expiry_at - sub.activation_at == timedelta(seconds=term.duration_seconds)
        assert s.scalar(select(func.count()).select_from(SubscriptionTerm)) == 2
        assert s.scalar(select(func.count()).select_from(PaidMutationResult)) == 2
        intent = ReenableIntent.model_validate(s.get(PaidProviderIntent, enable).payload)
        assert (intent.previous_used, intent.previous_lifetime) == (used, lifetime)
    toggle(engine, phase2_owner, sid, panel, disabled=True)
    writes = panel.writes
    for attempt_index in range(2):
        with Session(engine) as s, s.begin():
            sub = s.get(Subscription, sid)
            assert paid_mutations.affected_later_reenable(s, sub) is never_used
            later = subscriptions.request_enable(s, phase2_owner.principal, sid, uuid4()).id
            if recovery is not None and attempt_index == 0:
                subscriptions.start_operation(s, later)
                if recovery == "uncertain":
                    subscriptions.record_operation_problem(
                        s,
                        later,
                        status=subscriptions.OperationStatus.UNCERTAIN,
                        evidence_ref="synthetic interrupted fallback",
                        error_code="uncertain_mutation",
                    )
        if never_used:
            with pytest.raises(ProviderError, match="reenable_manual_review"):
                run(engine, later, panel)
            run(engine, later, panel)
            assert panel.writes == writes
            assert user["status"] == "disabled"
            with Session(engine) as s:
                current = s.get(Subscription, sid)
                assert current.state == "disabled" and current.expiry_at == expiry
                assert s.get(ProviderOperation, later).status == "failed"
        else:
            run(engine, later, panel)
            assert user["status"] == "active"
            toggle(engine, phase2_owner, sid, panel, disabled=True)
        assert user["expire"] == expiry.isoformat()
        assert user["data_limit"] - user["used_traffic"] == expected_remaining
        assert panel.activations == 1
    with Session(engine) as s:
        alerts = s.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.event_type == "provider.reenable_manual_review")
        )
        assert alerts == (1 if never_used else 0)
        assert s.scalar(select(func.count()).select_from(SubscriptionTerm)) == 2
        assert s.scalar(select(func.count()).select_from(PaidMutationResult)) == 2
