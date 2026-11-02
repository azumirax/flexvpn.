# ruff: noqa: F811
"""Release gate, area D: evidence single use, stock during settlement and honest decisions.

Only gaps not asserted elsewhere (test_sms_settlement, test_payment_decisions, test_inventory,
test_phase6_audit and the 61-scenario benchmark) are covered here.
"""

import json
from datetime import timedelta

import pytest
from paid_fixtures import availability
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_inventory import configure as stock
from test_inventory import sale
from test_orders_wallet import credit
from test_payment_decisions import accept, decide, review_for
from test_payments import RECEIPT, configure, data, expired, setup, submit  # noqa: F401
from test_sms_settlement import (  # noqa: F401
    KEY,
    body,
    count,
    deliver,
    new_attempt,
    raw_event,
    sms_setup,
)

from flexvpn import inventory, payments
from flexvpn.models import (
    AcceptedPayment,
    AdminAuditLog,
    AmountReservation,
    InventoryEvent,
    InventoryReservation,
    JournalEntry,
    JournalLine,
    OrderSettlement,
    OutboxEvent,
    PaymentAllocation,
    PaymentAttempt,
    PaymentReceiptConsumption,
    PaymentReview,
    ProductInventory,
    ReviewSmsEvidence,
    ServiceOrder,
    SmsDestinationMapping,
    SmsEvidenceConsumption,
    SmsProcessing,
)
from flexvpn.payment_matching import process_event
from flexvpn.sms_config import save_device, set_mapping_state, store_signing_key

FINANCIAL = (
    AcceptedPayment,
    OrderSettlement,
    PaymentAllocation,
    JournalEntry,
    JournalLine,
    InventoryEvent,
    SmsEvidenceConsumption,
    PaymentReceiptConsumption,
)


def financial_rows(engine):
    with Session(engine) as session:
        return {model.__tablename__: count(session, model) for model in FINANCIAL}


def fulfillment_requests(session, order_id):
    return session.scalar(
        select(func.count())
        .select_from(OutboxEvent)
        .where(OutboxEvent.deduplication_key == f"order.fulfill.{order_id}")
    )


def run_worker(engine, setup, monkeypatch):
    from flexvpn import worker
    from flexvpn.settings import Settings

    monkeypatch.setattr(
        worker,
        "settings",
        Settings(
            database_url=SecretStr(engine.url.render_as_string(hide_password=False)),
            private_storage_root=setup.files.storage.root,
        ),
    )
    worker.payment_operations.run()


def reopened_order(engine, setup, data, phase2_owner, monkeypatch):
    """First attempt expired with a late claim under review; the bot then re-offers payment for
    the still-reserved order, which creates a second attempt for the same order."""
    order, old = expired(engine, data, phase2_owner)
    with Session(engine) as session, session.begin():
        payments.create_late_claim(session, data.actor, old.public_token, key="late")
    submit(engine, setup, data, old, kind="late", key="late-receipt")
    old_review = review_for(engine, old)
    configure(engine, phase2_owner, window_seconds=900)
    original = payments._now
    with monkeypatch.context() as patch:
        # The whole current bank minute lies inside the fresh window.
        patch.setattr(payments, "_now", lambda session: original(session) - timedelta(seconds=65))
        with Session(engine) as session, session.begin():
            fresh = payments.create_attempt(
                session,
                data.actor,
                order.id,
                key="pay-again",
                verification=availability(session, order.id),
            )
    assert fresh.expected_amount_rial != old.expected_amount_rial
    submit(engine, setup, data, fresh, key="fresh-receipt", content=RECEIPT + b"\nfresh transfer")
    return order, old, old_review, fresh


def test_auto_settlement_hitting_sold_out_stock_rolls_back_to_review(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    actor = phase2_owner.principal
    with Session(engine) as session, session.begin():
        stock(session, phase2_owner, data)
    order, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    with Session(engine) as session, session.begin():
        # The order's unit was released while its attempt is still live (as an admin decision
        # on an older attempt of the same order does) and another buyer took the last unit.
        inventory.release(session, order.id)
        credit(session, data, cash=500_001)
        sale(session, data)
    before = financial_rows(engine)
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial), process=False)
    # Through the real worker, twice: a deterministic SoldOut is a review, not a retry loop.
    run_worker(engine, setup, monkeypatch)
    run_worker(engine, setup, monkeypatch)
    with Session(engine) as session:
        result = session.get(SmsProcessing, event)
        assert result.outcome == "REVIEW" and "PLAN_SOLD_OUT" in result.reasons
        review = session.scalar(
            select(PaymentReview)
            .join(PaymentAttempt)
            .where(PaymentAttempt.public_token == view.public_token)
        )
        rid = review.id
        assert review.decision is None and "PLAN_SOLD_OUT" in review.reasons
        assert session.get(ReviewSmsEvidence, (rid, event)) is not None
        assert session.scalar(
            select(OutboxEvent.id).where(OutboxEvent.deduplication_key == f"review.required.{rid}")
        )
        assert session.get(ServiceOrder, order.id).status == "reserved"
        held = session.scalar(
            select(AmountReservation.status)
            .join(PaymentAttempt)
            .where(PaymentAttempt.public_token == view.public_token)
        )
        assert held == "held"
        row = session.get(ProductInventory, data.product_id)
        assert (row.available, row.reserved, row.consumed) == (0, 0, 1)
        assert fulfillment_requests(session, order.id) == 0
        assert {
            status
            for (status,) in session.execute(
                select(OutboxEvent.status).where(
                    OutboxEvent.event_type.in_(["sms.process", "payment.reevaluate"])
                )
            )
        } == {"completed"}
    # No payment, journal, allocation, stock movement or evidence consumption was half-applied.
    assert financial_rows(engine) == before
    with pytest.raises(inventory.SoldOut) as error:
        decide(engine, actor, rid, "sold-out", **accept(view, sms_event_id=event))
    assert error.value.code == "plan_sold_out"
    assert financial_rows(engine) == before
    with Session(engine) as session, session.begin():
        stock(session, phase2_owner, data)
    assert decide(engine, actor, rid, "restocked", **accept(view, sms_event_id=event)) == rid
    process_event(engine, setup.files, event)
    run_worker(engine, setup, monkeypatch)
    with Session(engine) as session:
        payment = session.scalar(select(AcceptedPayment).where(AcceptedPayment.review_id == rid))
        assert (payment.sms_event_id, payment.amount_rial) == (event, view.expected_amount_rial)
        assert session.get(SmsEvidenceConsumption, event).payment_id == payment.id
        settlement = session.get(OrderSettlement, order.id)
        lines = list(
            session.scalars(
                select(JournalLine).where(JournalLine.entry_id == settlement.journal_entry_id)
            )
        )
        debit = sum(line.amount_rials for line in lines if line.side == "debit")
        assert debit == sum(line.amount_rials for line in lines if line.side == "credit") > 0
        row = session.get(ProductInventory, data.product_id)
        assert (row.available, row.reserved, row.consumed) == (0, 0, 2)
        assert fulfillment_requests(session, order.id) == 1
        assert session.get(SmsProcessing, event).outcome == "SETTLED"
    after = financial_rows(engine)
    assert after["accepted_payments"] == before["accepted_payments"] + 1
    assert after["order_settlements"] == before["order_settlements"] + 1
    assert after["sms_evidence_consumptions"] == before["sms_evidence_consumptions"] + 1


@pytest.mark.parametrize("problem", ["disabled_mapping", "unmapped_device"])
def test_disabled_mapping_or_unmapped_device_never_settles(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch, problem
):
    actor = phase2_owner.principal
    order, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    device = sms_setup
    with Session(engine) as session, session.begin():
        mapping = session.scalar(select(SmsDestinationMapping.id))
        if problem == "disabled_mapping":
            set_mapping_state(session, actor, mapping, enabled=False, expected_enabled=True)
        else:
            # A second authorized, healthy phone forwarding the same account and SIM slot,
            # but mapped to no card.
            device = save_device(
                session,
                actor,
                external_id="synthetic-device-2",
                label="Second test phone",
                signing_key_file_id=store_signing_key(setup.files, SecretStr(KEY.decode())),
            )

    def signed(**kwargs):
        envelope = json.loads(raw_event(**kwargs))
        envelope["deviceId"] = "synthetic-device" if device == sms_setup else "synthetic-device-2"
        return json.dumps(envelope, ensure_ascii=False).encode()

    deliver(engine, setup, device, raw=signed(event="system:ping"))
    message = body(view.expected_amount_rial)
    event = deliver(engine, setup, device, raw=signed(body=message))
    with Session(engine) as session:
        result = session.get(SmsProcessing, event)
        assert result.category == "CREDIT" and result.amount_rial == view.expected_amount_rial
        # Healthy AUTO pipeline; the missing enabled mapping is the only reason it stops.
        assert result.reasons == ["DESTINATION_AMBIGUOUS", "NO_CANDIDATE"]
        assert result.destination_id is None and result.candidate_ids == []
        assert result.outcome == "UNMATCHED"
        assert count(session, AcceptedPayment) == count(session, SmsEvidenceConsumption) == 0
        assert session.get(ServiceOrder, order.id).status == "reserved"
    # Control: the same transfer through the enabled mapping on the mapped phone settles once.
    if problem == "disabled_mapping":
        with Session(engine) as session, session.begin():
            set_mapping_state(session, actor, mapping, enabled=True, expected_enabled=False)
    control = deliver(engine, setup, sms_setup, body=message)
    with Session(engine) as session:
        assert session.get(SmsProcessing, control).outcome == "SETTLED"
        assert count(session, AcceptedPayment) == count(session, OrderSettlement) == 1
        assert session.get(SmsEvidenceConsumption, control) is not None
        assert session.get(SmsEvidenceConsumption, event) is None


def test_deciding_an_old_attempt_keeps_stock_held_for_the_orders_live_attempt(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    actor = phase2_owner.principal
    with Session(engine) as session, session.begin():
        stock(session, phase2_owner, data)
    order, old, old_review, fresh = reopened_order(engine, setup, data, phase2_owner, monkeypatch)
    with Session(engine) as session:
        assert session.get(InventoryReservation, order.id).state == "reserved"
    decide(engine, actor, old_review, "reject-old", action="REJECT", note="No late transfer")
    with Session(engine) as session:
        row = session.get(ProductInventory, data.product_id)
        # The order is still reserved and its newer attempt can still be paid in its window.
        assert session.get(ServiceOrder, order.id).status == "reserved"
        assert session.get(InventoryReservation, order.id).state == "reserved"
        assert (row.available, row.reserved) == (0, 1)
    with pytest.raises(inventory.SoldOut), Session(engine) as session, session.begin():
        credit(session, data, cash=500_001)
        sale(session, data)
    event = deliver(engine, setup, sms_setup, body=body(fresh.expected_amount_rial))
    with Session(engine) as session:
        assert session.get(SmsProcessing, event).outcome == "SETTLED"
        assert session.get(ServiceOrder, order.id).status == "paid"


def test_accept_on_an_old_review_of_an_already_paid_order_is_not_reported_as_success(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    actor = phase2_owner.principal
    order, old, old_review, fresh = reopened_order(engine, setup, data, phase2_owner, monkeypatch)
    deliver(engine, setup, sms_setup, body=body(fresh.expected_amount_rial))
    with Session(engine) as session:
        assert session.get(ServiceOrder, order.id).status == "paid"
        assert session.get(PaymentReview, old_review).decision is None
    try:
        outcome = decide(engine, actor, old_review, "accept-old", **accept(old))
    except ValueError as error:
        outcome = error
    with Session(engine) as session:
        decided = session.get(PaymentReview, old_review).decision
        completed = session.scalar(
            select(OutboxEvent.id).where(
                OutboxEvent.deduplication_key == f"review.completed.{old_review}"
            )
        )
        audited = session.scalar(
            select(func.count())
            .select_from(AdminAuditLog)
            .where(AdminAuditLog.target_id == old_review)
        )
        assert count(session, AcceptedPayment) == 1
    # The order was already paid by the newer attempt, so ACCEPT changes nothing here: it must be
    # refused (409) instead of answering success, auditing a decision and announcing completion
    # while this late payment stays undecided.
    assert isinstance(outcome, ValueError), (
        f"ACCEPT answered success ({outcome}); review decision={decided!r}, "
        f"completion notice queued={completed is not None}, audit rows={audited}"
    )
    assert decided is None and completed is None and audited == 0
