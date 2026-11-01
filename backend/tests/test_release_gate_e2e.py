# ruff: noqa: F811
"""Release gate: one bank purchase through every real entry point, plus its failure paths.

Bot checkout -> payment-only Mini App (session, checkout, receipt) -> signed SMS webhook ->
payment worker (AUTO) -> settlement -> paid fulfillment via the synthetic PasarGuard panel ->
Telegram delivery -> Admin review/order views. Only the provider transport and Telegram sender
are fakes; synthetic data only.
"""

import asyncio
import hashlib
import hmac
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session
from test_customer_payment_sessions import (  # noqa: F401
    exchange,
    no_acknowledgement,
    payment_browser,
)
from test_orders_wallet import data  # noqa: F401
from test_paid_checkout import configured  # noqa: F401
from test_payments import RECEIPT, configure, setup, submit  # noqa: F401
from test_phase4b_notifications import FakeSender
from test_sms_settlement import KEY, body, deliver, raw_event, sms_setup  # noqa: F401

from flexvpn import inventory, orders, paid_fulfillment, payment_matching, payments, worker
from flexvpn import paid_checkout as checkout
from flexvpn.models import (
    AcceptedPayment,
    AmountReservation,
    JournalEntry,
    JournalLine,
    NotificationDelivery,
    OrderSettlement,
    OutboxEvent,
    PaidFulfillment,
    PaymentAllocation,
    PaymentAttempt,
    PaymentReceiptConsumption,
    PaymentReview,
    ProductInventory,
    ProviderBinding,
    ProviderOperation,
    ServiceOrder,
    SmsDevice,
    SmsEvent,
    SmsEvidenceConsumption,
    Subscription,
    WalletHold,
)
from flexvpn.payment_review import DecisionInput, decide_review
from flexvpn.settings import Settings
from flexvpn.telegram_delivery import process_batch

CUSTOMER_CHAT = 111  # data.actor's synthetic Telegram id
UNBALANCED = text(
    "SELECT count(*) FROM (SELECT l.entry_id FROM journal_lines l JOIN journal_entries e "
    "ON e.id = l.entry_id WHERE e.status = 'posted' GROUP BY l.entry_id HAVING "
    "sum(CASE l.side WHEN 'debit' THEN l.amount_rials ELSE -l.amount_rials END) <> 0) x"
)


def count(s, model, *where):
    return s.scalar(select(func.count()).select_from(model).where(*where))


def events(s, kind):
    return count(s, OutboxEvent, OutboxEvent.event_type == kind)


def use_worker(monkeypatch, engine, setup):
    monkeypatch.setattr(
        worker,
        "settings",
        Settings(
            database_url=SecretStr(engine.url.render_as_string(hide_password=False)),
            private_storage_root=setup.files.storage.root,
        ),
    )


def stock(engine, owner, data, units=1):
    with Session(engine) as s, s.begin():
        inventory.configure(
            s,
            owner.principal,
            data.product_id,
            key=str(uuid4()),
            data=inventory.InventoryInput(enabled=True, add_units=units),
        )


def bot_checkout(engine, data, panel, oid, *, back=65):
    """The bot purchase path: verified cash funding, then a bank attempt created `back` s ago
    (so the bank-minute of an SMS sent now lies inside the attempt window)."""
    asyncio.run(
        checkout.fund_order(
            engine, data.actor, oid, key="fund", mode=orders.FundingMode.CASH, factory=panel.factory
        )
    )
    original = payments._now
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(payments, "_now", lambda session: original(session) - timedelta(seconds=back))
        return asyncio.run(
            checkout.create_bank_attempt(
                engine, data.actor, oid, key="attempt", factory=panel.factory
            )
        )


def webhook(client, device, raw):
    stamp = str(int(datetime.now(UTC).timestamp()))
    signature = hmac.new(KEY, raw + stamp.encode(), hashlib.sha256).hexdigest()
    return client.post(
        f"/webhooks/sms/{device}",
        content=raw,
        headers={"X-Timestamp": stamp, "X-Signature": signature},
    )


def make_due(engine, kind):
    """Skip a scheduled retry delay; the retry itself runs through the real consumer."""
    with Session(engine) as s, s.begin():
        s.execute(
            update(OutboxEvent)
            .where(OutboxEvent.event_type == kind, OutboxEvent.status.in_(["pending", "failed"]))
            .values(available_at=datetime.now(UTC) - timedelta(seconds=1))
        )


def customer_messages(engine, sender):
    for _ in range(3):
        asyncio.run(process_batch(engine, sender))
    return [item for chat, item in sender.sent if chat == CUSTOMER_CHAT]


def money_snapshot(engine, panel):
    with Session(engine) as s:
        return {
            "payments": count(s, AcceptedPayment),
            "settlements": count(s, OrderSettlement),
            "allocations": count(s, PaymentAllocation),
            "journal": count(s, JournalEntry),
            "lines": count(s, JournalLine),
            "subscriptions": count(s, Subscription),
            "operations": count(s, ProviderOperation),
            "bindings": count(s, ProviderBinding),
            "panel_creates": panel.posts,
            "panel_users": len(panel.users),
            "outbox": count(s, OutboxEvent, OutboxEvent.event_type != "sms.process"),
        }


def test_bank_purchase_end_to_end_settles_delivers_and_notifies_exactly_once(
    engine,
    setup,
    data,
    sms_setup,
    configured,
    phase2_owner,
    bootstrap_config,
    no_acknowledgement,
    payment_browser,
    phase2_browser,
    monkeypatch,
):
    panel, oid = configured
    stock(engine, phase2_owner, data)
    # Short window (deadline ~15 s after creation) so the release at the deadline is observed.
    configure(engine, phase2_owner, window_seconds=80)
    use_worker(monkeypatch, engine, setup)

    view = bot_checkout(engine, data, panel, oid)
    with Session(engine) as s:
        assert s.get(ServiceOrder, oid).status == "reserved"
        row = s.get(ProductInventory, data.product_id)
        assert (row.available, row.reserved, row.consumed) == (0, 1, 0)
        assert s.scalar(select(AmountReservation.status)) == "held"

    # Payment-only Mini App: Telegram proof -> attempt-scoped session -> checkout -> receipt.
    issued = exchange(payment_browser, bootstrap_config, view.public_token)
    assert issued.status_code == 200
    bearer = {"Authorization": f"Bearer {issued.json()['credential']}"}
    shown = payment_browser.get("/customer/payment/checkout", headers=bearer).json()
    assert shown["payable_amount_rial"] == view.expected_amount_rial
    assert shown["normal_receipt_allowed"] and shown["status"] == "awaiting_evidence"
    receipt = payment_browser.post(
        "/customer/payment/receipt",
        content=RECEIPT,
        headers={**bearer, "Content-Type": "image/png", "Idempotency-Key": "e2e-receipt"},
    )
    assert receipt.status_code == 200

    # The bank credit arrives as a signed gateway webhook; an identical resend is deduplicated.
    raw = raw_event(body=body(view.expected_amount_rial))
    first = webhook(payment_browser, sms_setup, raw)
    assert first.status_code == 202
    assert webhook(payment_browser, sms_setup, raw).json() == first.json()
    worker.payment_operations.run()
    worker.payment_operations.run()

    with Session(engine) as s:
        attempt = s.scalar(select(PaymentAttempt))
        deadline = attempt.deadline
        assert s.scalar(select(func.clock_timestamp())) < deadline, "timing precondition"
        assert s.get(ServiceOrder, oid).status == "paid" and attempt.status == "accepted"
        payment = s.scalar(select(AcceptedPayment))
        assert count(s, AcceptedPayment) == count(s, OrderSettlement) == 1
        assert count(s, PaymentAllocation) == count(s, PaymentReceiptConsumption) == 1
        assert (payment.provenance, payment.amount_rial) == ("AUTO", view.expected_amount_rial)
        event_id = s.scalar(select(SmsEvent.id).where(SmsEvent.event_type == "sms:received"))
        assert str(event_id) == first.json()["event_id"]
        assert count(s, SmsEvent, SmsEvent.event_type == "sms:received") == 1
        assert s.get(SmsEvidenceConsumption, event_id).payment_id == payment.id
        assert s.scalar(select(PaymentReview.decision)) == "AUTO_ACCEPT"
        # Paid early, the exact amount stays exclusive until its own deadline.
        assert s.scalar(select(AmountReservation.status)) == "held"
        row = s.get(ProductInventory, data.product_id)
        assert (row.available, row.reserved, row.consumed) == (0, 0, 1)
        assert {h.status for h in s.scalars(select(WalletHold))} <= {"consumed"}
        # Balanced, posted ledger: bank asset debit = price + uplift credits.
        assert s.execute(UNBALANCED).scalar() == 0
        entry = s.get(OrderSettlement, oid).journal_entry_id
        lines = list(s.scalars(select(JournalLine).where(JournalLine.entry_id == entry)))
        debit = sum(line.amount_rials for line in lines if line.side == "debit")
        credit = sum(line.amount_rials for line in lines if line.side == "credit")
        assert debit == credit == view.expected_amount_rial
        assert events(s, "order.fulfillment_requested") == events(s, "customer.order_paid") == 1
        assert events(s, "payment.review_required") == 0
        journal = count(s, JournalEntry)
    assert payment_browser.get("/customer/payment/checkout", headers=bearer).json()["status"] == (
        "accepted"
    )

    # Fulfillment through the PasarGuard adapter boundary (synthetic panel), run twice.
    paid_fulfillment.maintenance(engine, panel.factory)
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        assert s.get(PaidFulfillment, oid).state == "delivered"
        sub = s.scalar(select(Subscription))
        assert count(s, Subscription) == count(s, ProviderOperation) == 1
        assert (sub.kind, sub.user_id, sub.state) == ("paid", data.actor.user_id, "on_hold")
        assert s.scalar(select(ProviderOperation.status)) == "succeeded"
        assert events(s, "customer.service_ready") == 1
        assert events(s, "customer.fulfillment_delayed") == 0
        assert count(s, JournalEntry) == journal
        assert s.scalar(
            select(OutboxEvent.status).where(
                OutboxEvent.event_type == "order.fulfillment_requested"
            )
        ) == ("completed")
    assert panel.posts == len(panel.users) == 1

    # The customer's Telegram chat receives payment confirmation and service-ready once each.
    sender = FakeSender()
    assert len(customer_messages(engine, sender)) == 2
    with Session(engine) as s:
        for kind in ("customer.order_paid", "customer.service_ready"):
            rows = list(
                s.scalars(
                    select(NotificationDelivery.status)
                    .join(OutboxEvent, OutboxEvent.id == NotificationDelivery.event_id)
                    .where(OutboxEvent.event_type == kind)
                )
            )
            assert rows == ["sent"], kind

    # Admin views read the authoritative settlement.
    assert phase2_browser.get("/admin/payments/reviews").json()["total"] == 0
    decided = phase2_browser.get("/admin/payments/reviews", params={"state": "decided"}).json()
    assert decided["total"] == 1
    item = decided["items"][0]
    assert (item["decision"], item["order_id"], item["receipt_count"], item["sms_count"]) == (
        "AUTO_ACCEPT",
        str(oid),
        1,
        1,
    )
    detail = phase2_browser.get(f"/admin/payments/reviews/{item['id']}").json()
    assert detail["decision"] == "AUTO_ACCEPT" and detail["attempt_status"] == "accepted"
    order_view = phase2_browser.get(f"/admin/orders/{oid}").json()
    assert order_view["status"] == "paid"
    assert order_view["settlement"]["payment"]["provenance"] == "AUTO"

    # Exactly at its deadline the amount is released by the worker, never earlier or later.
    before = money_snapshot(engine, panel)
    time.sleep(max(0.0, (deadline - datetime.now(UTC)).total_seconds()) + 0.5)
    worker.payment_operations.run()
    with Session(engine) as s:
        reservation = s.scalar(select(AmountReservation))
        assert (reservation.status, reservation.released_at) == ("released", deadline)
        row = s.get(ProductInventory, data.product_id)
        assert (row.available, row.reserved, row.consumed) == (0, 0, 1)
        assert s.get(ServiceOrder, oid).status == "paid"

    # Late duplicates of every job and delivery change nothing.
    assert webhook(payment_browser, sms_setup, raw).json() == first.json()
    worker.payment_operations.run()
    make_due(engine, "order.fulfillment_requested")
    paid_fulfillment.maintenance(engine, panel.factory)
    asyncio.run(paid_fulfillment.execute_paid_order(engine, oid, panel.factory))
    assert len(customer_messages(engine, sender)) == 2
    assert money_snapshot(engine, panel) == before
    with Session(engine) as s:
        assert s.execute(UNBALANCED).scalar() == 0


def test_transient_worker_and_provider_failures_retry_without_duplicates(
    engine, setup, data, sms_setup, configured, phase2_owner, monkeypatch
):
    panel, oid = configured
    use_worker(monkeypatch, engine, setup)
    view = bot_checkout(engine, data, panel, oid)
    submit(engine, setup, data, view)
    event_id = deliver(
        engine, setup, sms_setup, body=body(view.expected_amount_rial), process=False
    )

    # A transient failure inside the payment worker is retried later, never lost or doubled.
    calls = []
    original = payment_matching.process_event

    def flaky(engine_, files, identity):
        if identity == event_id and not calls:
            calls.append(identity)
            raise RuntimeError("synthetic transient database failure")
        return original(engine_, files, identity)

    monkeypatch.setattr(payment_matching, "process_event", flaky)
    worker.payment_operations.run()
    worker.payment_operations.run()  # the retry delay is respected
    with Session(engine) as s:
        job = s.scalar(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "sms.process", OutboxEvent.aggregate_id == event_id
            )
        )
        assert (job.status, job.error_code, job.attempt_count) == (
            "failed",
            "payment.processing_failed",
            1,
        )
        assert count(s, AcceptedPayment) == count(s, OrderSettlement) == 0
        assert s.get(ServiceOrder, oid).status == "reserved"
        assert s.scalar(select(AmountReservation.status)) == "held"
    make_due(engine, "sms.process")
    worker.payment_operations.run()
    worker.payment_operations.run()
    with Session(engine) as s:
        assert s.get(ServiceOrder, oid).status == "paid"
        assert count(s, AcceptedPayment) == count(s, OrderSettlement) == 1
        assert s.scalar(select(AcceptedPayment.provenance)) == "AUTO"
        assert events(s, "order.fulfillment_requested") == 1
        journal = count(s, JournalEntry)

    # The provider creates the account but its reply is lost: the paid job is retried safely.
    panel.lost = True
    paid_fulfillment.maintenance(engine, panel.factory)
    paid_fulfillment.maintenance(engine, panel.factory)  # not yet due: no second create
    with Session(engine) as s:
        row = s.get(PaidFulfillment, oid)
        assert row.state == "pending" and row.first_problem_at is not None
        assert s.scalar(select(ProviderOperation.status)) == "uncertain"
        assert events(s, "customer.fulfillment_delayed") == 1
        assert events(s, "customer.service_ready") == 0
    assert panel.posts == len(panel.users) == 1
    make_due(engine, "order.fulfillment_requested")
    paid_fulfillment.maintenance(engine, panel.factory)
    make_due(engine, "order.fulfillment_requested")
    paid_fulfillment.maintenance(engine, panel.factory)
    asyncio.run(paid_fulfillment.execute_paid_order(engine, oid, panel.factory))
    with Session(engine) as s:
        assert s.get(PaidFulfillment, oid).state == "delivered"
        assert count(s, Subscription) == count(s, ProviderOperation) == count(s, ProviderBinding)
        assert count(s, Subscription) == 1
        assert s.scalar(select(ProviderOperation.status)) == "succeeded"
        assert s.scalar(select(ProviderBinding.username)) in panel.users
        assert events(s, "customer.service_ready") == events(s, "customer.fulfillment_delayed") == 1
        assert events(s, "provider.fulfillment_resolved") == 1
        assert count(s, AcceptedPayment) == count(s, OrderSettlement) == 1
        assert count(s, JournalEntry) == journal
        assert s.execute(UNBALANCED).scalar() == 0
    assert panel.posts == len(panel.users) == 1


def test_offline_sms_device_without_sms_settles_nothing_until_manual_decision(
    engine, setup, data, sms_setup, configured, phase2_owner, monkeypatch
):
    panel, oid = configured
    stock(engine, phase2_owner, data)
    configure(engine, phase2_owner, window_seconds=8, sms_grace_seconds=0)
    use_worker(monkeypatch, engine, setup)
    view = bot_checkout(engine, data, panel, oid, back=0)
    submit(engine, setup, data, view)
    with Session(engine) as s, s.begin():
        device = s.get(SmsDevice, sms_setup)
        device.last_heartbeat_at = device.last_authenticated_at = datetime.now(UTC) - timedelta(
            hours=1
        )
    worker.payment_operations.run()
    with Session(engine) as s:
        assert s.scalar(select(func.clock_timestamp())) < view.deadline, "timing precondition"
        # Owner decision 2026-10-21 (#40): an offline phone is reported, never turned into a
        # premature review; the receipt waits for its SMS until the window ends.
        assert s.get(SmsDevice, sms_setup).health == "OFFLINE"
        assert "DEVICE_OFFLINE" not in s.scalar(select(PaymentReview.reasons))
        assert events(s, "payment.review_required") == 0
        assert s.get(ServiceOrder, oid).status == "reserved"

    # No SMS ever arrives: the window and its grace end; the order is manual, never settled.
    time.sleep(max(0.0, (view.deadline - datetime.now(UTC)).total_seconds()) + 0.5)
    worker.payment_operations.run()
    worker.payment_operations.run()
    with Session(engine) as s:
        review = s.scalar(select(PaymentReview))
        attempt = s.scalar(select(PaymentAttempt))
        assert review.decision is None and attempt.status == "expired"
        assert {"ATTEMPT_EXPIRED", "NO_SMS"} <= set(review.reasons)
        assert "DEVICE_OFFLINE" not in review.reasons
        assert s.get(ServiceOrder, oid).status == "reserved"
        assert count(s, AcceptedPayment) == count(s, OrderSettlement) == 0
        assert count(s, JournalEntry) == 0
        assert events(s, "order.fulfillment_requested") == events(s, "customer.order_paid") == 0
        assert events(s, "payment.review_required") == 1
        reservation = s.scalar(select(AmountReservation))
        assert (reservation.status, reservation.released_at) == ("released", view.deadline)
        row = s.get(ProductInventory, data.product_id)
        assert (row.available, row.reserved, row.consumed) == (1, 0, 0)
    paid_fulfillment.maintenance(engine, panel.factory)
    assert panel.posts == 0

    # An admin who verified the deposit independently completes the purchase once.
    decision = DecisionInput(
        action="ACCEPT",
        note="Synthetic deposit verified on the bank statement",
        actual_amount_rial=view.expected_amount_rial,
    )
    with Session(engine) as s, s.begin():
        decide_review(s, phase2_owner.principal, review.id, decision, key="offline-accept")
    paid_fulfillment.maintenance(engine, panel.factory)
    paid_fulfillment.maintenance(engine, panel.factory)
    worker.payment_operations.run()
    with Session(engine) as s:
        assert s.get(ServiceOrder, oid).status == "paid"
        assert s.scalar(select(AcceptedPayment.provenance)) == "MANUAL"
        assert count(s, AcceptedPayment) == count(s, OrderSettlement) == 1
        assert s.get(PaidFulfillment, oid).state == "delivered"
        assert count(s, Subscription) == 1
        assert events(s, "customer.service_ready") == events(s, "payment.review_notice_closed") == 1
        row = s.get(ProductInventory, data.product_id)
        assert (row.available, row.reserved, row.consumed) == (0, 0, 1)
        assert s.execute(UNBALANCED).scalar() == 0
    assert panel.posts == 1
