# ruff: noqa: F811
"""Synthetic provider transport, real financial transactions, and explicit handoffs."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from test_live_provisioning import Panel
from test_orders_wallet import credit, data, make_order  # noqa: F401
from test_payments import setup, submit  # noqa: F401
from test_sms_settlement import body, deliver, raw_event, sms_setup  # noqa: F401

from flexvpn import (
    orders,
    paid_fulfillment,
    payment_matching,
    payment_review,
    payment_settlement,
    payments,
    provider_config,
    provisioning,
)
from flexvpn import paid_checkout as checkout
from flexvpn.models import (
    AcceptedPayment,
    JournalEntry,
    OrderFunding,
    OrderProviderSelection,
    OrderSettlement,
    OutboxEvent,
    PaidFulfillment,
    PaymentAttempt,
    PaymentReview,
    ProductProviderMapping,
    ProviderConnection,
    ProviderGroup,
    ProviderOperation,
    ProvisioningProfile,
    ServiceOrder,
    Subscription,
    WalletHold,
)


@pytest.fixture
def configured(engine, data, phase2_owner):
    panel = Panel()
    with Session(engine) as s, s.begin():
        connection = s.scalar(
            select(ProviderConnection).where(ProviderConnection.enabled)
        ) or provider_config.create_connection(
            s,
            phase2_owner.principal,
            provider_config.ConnectionInput(
                name="Synthetic paid panel",
                endpoint="https://vpn.example.test",
                secret_ref="secret://synthetic/paid",
            ),
        )
        asyncio.run(
            provisioning.refresh_groups(s, phase2_owner.principal, connection.id, panel.factory)
        )
        group = s.scalar(
            select(ProviderGroup).where(ProviderGroup.provider_connection_id == connection.id)
        )
        profile = ProvisioningProfile(
            label="Synthetic paid profile",
            provider_connection_id=connection.id,
            provider_group_id=group.id,
        )
        s.add(profile)
        s.flush()
        old_mapping = s.scalar(
            select(ProductProviderMapping).where(
                ProductProviderMapping.product_version_id == data.version_id,
                ProductProviderMapping.enabled,
            )
        )
        if old_mapping is not None:
            old_mapping.enabled = False
            s.flush()
        provider_config.create_mapping(
            s, phase2_owner.principal, data.version_id, group.id, profile_id=profile.id
        )
        order = make_order(s, data)
    return panel, order.id


def fund(engine, data, configured, *, wallet=False):
    panel, oid = configured
    if wallet:
        with Session(engine) as s, s.begin():
            credit(s, data, cash=500001)
    return asyncio.run(
        checkout.fund_order(
            engine, data.actor, oid, key="fund", mode=orders.FundingMode.CASH, factory=panel.factory
        )
    )


def bank_attempt(engine, data, configured):
    panel, oid = configured
    fund(engine, data, configured)
    return asyncio.run(
        checkout.create_bank_attempt(engine, data.actor, oid, key="attempt", factory=panel.factory)
    )


def count(s, model):
    return s.scalar(select(func.count()).select_from(model))


@pytest.mark.parametrize("boundary", ["funding", "attempt"])
@pytest.mark.parametrize("failure", ["offline", "disabled_group", "wrong_group"])
def test_live_rejection_has_no_new_financial_effects(
    engine, setup, data, configured, boundary, failure
):
    panel, oid = configured
    if boundary == "attempt":
        fund(engine, data, configured)
    panel.offline = failure == "offline"
    panel.disabled = failure == "disabled_group"
    if failure == "wrong_group":
        panel.group_id = 77
    with pytest.raises(checkout.ProviderUnavailable):
        if boundary == "funding":
            fund(engine, data, configured)
        else:
            asyncio.run(
                checkout.create_bank_attempt(
                    engine, data.actor, oid, key="attempt", factory=panel.factory
                )
            )
    with Session(engine) as s:
        assert count(s, PaymentAttempt) == count(s, WalletHold) == count(s, JournalEntry) == 0
        assert count(s, OrderFunding) == (boundary == "attempt")
        assert count(s, OrderSettlement) == 0


@pytest.mark.parametrize("evidence_kind", ["missing", "stale", "different_selection"])
def test_financial_domain_rejects_invalid_handoff(engine, data, configured, evidence_kind):
    panel, oid = configured
    evidence = asyncio.run(checkout.verify(engine, data.actor, oid, panel.factory))
    if evidence_kind == "missing":
        evidence = None
    elif evidence_kind == "stale":
        evidence = replace(evidence, verified_at=evidence.verified_at - timedelta(seconds=121))
    else:
        evidence = replace(
            evidence, selection=replace(evidence.selection, endpoint="https://other.example.test")
        )
    with pytest.raises(checkout.ProviderUnavailable), Session(engine) as s, s.begin():
        orders.reserve_funding(s, data.actor, oid, key="fund", mode="cash", verification=evidence)
    with Session(engine) as s:
        assert count(s, WalletHold) == count(s, OrderFunding) == 0
        assert count(s, OrderProviderSelection) == 1


def test_stale_handoff_rechecks_without_financial_locks(engine, data, configured, monkeypatch):
    panel, oid = configured
    original = checkout.verify
    calls = []

    async def delayed(*args):
        with engine.begin() as c:
            c.execute(text("SET LOCAL lock_timeout='100ms'"))
            assert c.scalar(text("SELECT pg_try_advisory_xact_lock(830009)"))
            c.execute(text("SELECT id FROM service_orders WHERE id=:id FOR UPDATE"), {"id": oid})
        evidence = await original(*args)
        calls.append(evidence)
        return (
            replace(evidence, verified_at=evidence.verified_at - timedelta(seconds=121))
            if len(calls) == 1
            else evidence
        )

    monkeypatch.setattr(checkout, "verify", delayed)
    assert fund(engine, data, configured, wallet=True).status == "paid"
    assert len(calls) == 2
    panel.offline = True
    assert fund(engine, data, configured).status == "paid"
    assert len(calls) == 2
    with Session(engine) as s:
        assert count(s, OrderSettlement) == count(s, WalletHold) == 1


@pytest.mark.parametrize("elapsed,offline", [(60, True), (180, True), (180, False)])
def test_bank_settlement_recognizes_received_money_independent_of_provider(
    engine, setup, data, configured, phase2_owner, monkeypatch, elapsed, offline
):
    panel, oid = configured
    view = bank_attempt(engine, data, configured)
    submit(engine, setup, data, view)
    settled_at = view.created_at + timedelta(seconds=elapsed)
    for module in (payment_matching, payment_review, payment_settlement):
        monkeypatch.setattr(module, "now", lambda session: settled_at)
    panel.offline = offline
    with Session(engine) as s, s.begin():
        attempt_id = s.scalar(select(PaymentAttempt.id))
        payment_matching.reevaluate_attempt(s, attempt_id)
        review_id = s.scalar(select(PaymentReview.id))
        decision = payment_review.DecisionInput(
            action="ACCEPT",
            note="Synthetic independently confirmed transfer",
            actual_amount_rial=view.expected_amount_rial,
        )
        for key in ("accept", "accept"):
            payment_review.decide_review(s, phase2_owner.principal, review_id, decision, key=key)
        with pytest.raises(ValueError, match="already_decided"):
            payment_review.decide_review(
                s, phase2_owner.principal, review_id, decision, key="duplicate-admin"
            )
        assert s.get(PaymentReview, review_id).decided_at == settled_at
        assert s.get(ServiceOrder, oid).status == "paid"
        assert count(s, AcceptedPayment) == count(s, OrderSettlement) == count(s, JournalEntry) == 1
        assert count(s, PaymentAttempt) == 1
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "order.fulfillment_requested")
            )
            == 1
        )
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        assert s.get(ServiceOrder, oid).status == "paid"
        assert s.get(PaidFulfillment, oid).state == ("pending" if offline else "delivered")
        assert panel.posts == (0 if offline else 1)


@pytest.mark.parametrize("recover", [True, False])
def test_paid_pending_recovery_or_manual_review_preserves_money(
    engine, data, configured, monkeypatch, recover
):
    panel, oid = configured
    fund(engine, data, configured, wallet=True)
    panel.offline = True
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        started = s.get(PaidFulfillment, oid).first_problem_at
        settlement = s.get(OrderSettlement, oid).journal_entry_id
    current = started

    class Clock:
        @classmethod
        def now(cls, tz=None):
            return current

    monkeypatch.setattr(paid_fulfillment, "datetime", Clock)

    def tick(seconds):
        nonlocal current
        current = started + timedelta(seconds=seconds)
        with Session(engine) as s, s.begin():
            event = s.scalar(
                select(OutboxEvent).where(OutboxEvent.event_type == "order.fulfillment_requested")
            )
            if event.status in ("pending", "failed"):
                event.available_at = datetime.now(UTC) - timedelta(seconds=1)
        paid_fulfillment.maintenance(engine, panel.factory)

    tick(119)
    tick(120)
    tick(180)
    panel.offline = not recover
    tick(240 if recover else 3600)
    tick(4000)
    with Session(engine) as s:
        assert s.get(ServiceOrder, oid).status == "paid"
        assert s.get(OrderSettlement, oid).journal_entry_id == settlement
        assert count(s, OrderSettlement) == 1
        assert s.get(PaidFulfillment, oid).state == ("delivered" if recover else "manual_review")
        assert panel.posts == int(recover)
        for kind, expected in (
            ("delayed", 1),
            ("resolved", int(recover)),
            ("manual_review", int(not recover)),
        ):
            assert (
                s.scalar(
                    select(func.count())
                    .select_from(OutboxEvent)
                    .where(OutboxEvent.event_type == f"provider.fulfillment_{kind}")
                )
                == expected
            )
        assert count(s, Subscription) == count(s, ProviderOperation) == 1


def test_duplicate_sms_then_manual_review_never_duplicates_paid_delivery(
    engine, setup, data, configured, sms_setup, phase2_owner, monkeypatch
):
    panel, oid = configured
    original = payments._now
    with monkeypatch.context() as patch:
        patch.setattr(payments, "_now", lambda session: original(session) - timedelta(seconds=65))
        view = bank_attempt(engine, data, configured)
    submit(engine, setup, data, view)
    panel.offline = True
    raw = raw_event(body=body(view.expected_amount_rial))
    event_id = deliver(engine, setup, sms_setup, raw=raw)
    assert deliver(engine, setup, sms_setup, raw=raw) == event_id
    with Session(engine) as s, s.begin():
        review = s.scalar(select(PaymentReview))
        assert review.decision == "AUTO_ACCEPT"
        with pytest.raises(ValueError, match="already_decided"):
            payment_review.decide_review(
                s,
                phase2_owner.principal,
                review.id,
                payment_review.DecisionInput(
                    action="ACCEPT",
                    note="Duplicate synthetic manual acceptance",
                    actual_amount_rial=view.expected_amount_rial,
                ),
                key="manual-after-sms",
            )
        assert s.get(ServiceOrder, oid).status == "paid"
        assert count(s, AcceptedPayment) == count(s, OrderSettlement) == count(s, JournalEntry) == 1
    paid_fulfillment.maintenance(engine, panel.factory)
    panel.offline = False
    with Session(engine) as s, s.begin():
        event = s.scalar(
            select(OutboxEvent).where(OutboxEvent.event_type == "order.fulfillment_requested")
        )
        event.available_at = datetime.now(UTC) - timedelta(seconds=1)
    paid_fulfillment.maintenance(engine, panel.factory)
    paid_fulfillment.maintenance(engine, panel.factory)
    assert panel.posts == len(panel.users) == 1


def test_definitive_create_failure_enters_manual_review_without_waiting(engine, data, configured):
    panel, oid = configured
    fund(engine, data, configured, wallet=True)
    panel.reject = 422
    paid_fulfillment.maintenance(engine, panel.factory)
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        assert s.get(ServiceOrder, oid).status == "paid"
        assert s.get(PaidFulfillment, oid).state == "manual_review"
        assert count(s, OrderSettlement) == 1
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "provider.fulfillment_manual_review")
            )
            == 1
        )
    assert panel.posts == 1 and not panel.users


def test_replacement_purchase_verifies_before_finance_and_replays_offline(
    engine, setup, data, configured, monkeypatch
):
    panel, _ = configured
    old = bank_attempt(engine, data, configured)
    original_clock = payments._now
    monkeypatch.setattr(
        payments, "_now", lambda session: original_clock(session) + timedelta(hours=1)
    )
    panel.offline = True
    with pytest.raises(checkout.ProviderUnavailable):
        asyncio.run(
            checkout.new_bank_purchase(
                engine, data.actor, old.public_token, key="replacement", factory=panel.factory
            )
        )
    with Session(engine) as s:
        assert count(s, PaymentAttempt) == count(s, OrderFunding) == 1
        assert count(s, WalletHold) == count(s, OrderSettlement) == count(s, JournalEntry) == 0
    panel.offline = False
    fresh = asyncio.run(
        checkout.new_bank_purchase(
            engine, data.actor, old.public_token, key="replacement", factory=panel.factory
        )
    )
    assert fresh.public_token != old.public_token
    assert fresh.expected_amount_rial != old.expected_amount_rial
    panel.offline = True
    assert (
        asyncio.run(
            checkout.new_bank_purchase(
                engine, data.actor, old.public_token, key="replacement", factory=panel.factory
            )
        )
        == fresh
    )
    with Session(engine) as s:
        assert count(s, PaymentAttempt) == count(s, OrderFunding) == 2
        assert count(s, WalletHold) == count(s, OrderSettlement) == count(s, JournalEntry) == 0


def test_ops_executor_delivers_a_paid_order_once_without_wallet_side_effects(
    engine, data, configured
):
    """P5: the accepted order is fulfilled by the ops executor on commit; money is unchanged."""
    import time

    from flexvpn import ops

    panel, oid = configured
    fund(engine, data, configured, wallet=True)
    with Session(engine) as s:
        journal = count(s, JournalEntry)

    async def main():
        stopping = asyncio.Event()
        task = asyncio.create_task(
            ops.run(engine, panel.factory, mutations=True, stopping=stopping, sweep_seconds=0.2)
        )
        started = time.perf_counter()
        while True:
            with Session(engine) as s:
                row = s.get(PaidFulfillment, oid)
                if row is not None and row.state == "delivered":
                    break
            assert time.perf_counter() - started < 5
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.3)  # a duplicate claim would have been dispatched by now
        stopping.set()
        await task

    asyncio.run(main())
    with Session(engine) as s:
        assert panel.posts == 1 and count(s, JournalEntry) == journal
        assert s.get(ServiceOrder, oid).status == "paid"
