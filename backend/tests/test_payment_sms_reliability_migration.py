# ruff: noqa: F811
"""Migration 0030 (#40-#44): additive over 0029 history, and every SMS keeps exactly one
financial effect across all consumption paths (AUTO, review ACCEPT, review CASH_CREDIT,
unmatched-credit reconciliation)."""

import pytest
from alembic import command
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_deposit_attribution import code, deliver_unmatched, reconcile
from test_payment_decisions import accept, decide, review_for, stored_attempt
from test_payments import RECEIPT, data, setup, submit  # noqa: F401
from test_release_gate_upgrade_migration import CONFIG, FINANCIAL, snapshot, version
from test_sms_settlement import body, count, deliver, new_attempt, sms_setup  # noqa: F401

from flexvpn.models import (
    AcceptedPayment,
    SmsCreditReconciliation,
    SmsEvidenceConsumption,
    SmsProcessing,
)

PREVIOUS = "0029_broadcast_stop"
HEAD = "0037_chat_retention_settings"
NEW = ("sms_credit_reconciliations", "sms_credit_notes", "sms_connectivity_incidents")


def nullable(engine, table, column):
    with engine.connect() as connection:
        return connection.scalar(
            text(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_name = :t AND column_name = :c"
            ),
            {"t": table, "c": column},
        )


def test_0029_history_crosses_0030_unchanged_and_downgrade_guards_new_history(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    _, paid = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, paid)
    deliver(engine, setup, sms_setup, body=body(paid.expected_amount_rial))
    head = snapshot(engine)
    command.downgrade(CONFIG, PREVIOUS)
    assert snapshot(engine) == head
    assert nullable(engine, "sms_evidence_consumptions", "payment_id") == "NO"
    command.upgrade(CONFIG, "head")
    command.check(CONFIG)
    assert version(engine) == HEAD and snapshot(engine) == head
    with Session(engine) as session:
        (claim,) = session.scalars(select(SmsEvidenceConsumption)).all()
        assert claim.payment_id is not None and claim.reconciliation_id is None
    # An empty reconciliation history still downgrades cleanly (forward and back again).
    command.downgrade(CONFIG, PREVIOUS)
    command.upgrade(CONFIG, "head")

    event = deliver_unmatched(engine, setup, sms_setup)
    reconcile(engine, phase2_owner.principal, event, data.actor.user_id)
    kept = snapshot(engine, FINANCIAL + NEW, strip=())
    with pytest.raises(DBAPIError, match="forward recovery"):
        command.downgrade(CONFIG, PREVIOUS)
    assert version(engine) == HEAD
    assert snapshot(engine, FINANCIAL + NEW, strip=()) == kept


def test_every_consumption_path_spends_an_sms_exactly_once(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    owner, user = phase2_owner.principal, data.actor.user_id

    def reconciled(event, amount):
        return code(lambda: reconcile(engine, owner, event, user, amount_rial=amount))

    # 1. AUTO settlement.
    _, auto = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, auto)
    auto_event = deliver(engine, setup, sms_setup, body=body(auto.expected_amount_rial))
    assert reconciled(auto_event, auto.expected_amount_rial) == "evidence_consumed"

    # 2. Review ACCEPT with its exact-amount SMS (creation-minute credit: never AUTO).
    _, accepted = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, accepted, key="accepted", content=RECEIPT + b"\naccepted")
    created = stored_attempt(engine, accepted).created_at
    accept_event = deliver(
        engine, setup, sms_setup, body=body(accepted.expected_amount_rial, at=created)
    )
    review = review_for(engine, accepted)
    decide(engine, owner, review, "accept", **accept(accepted, sms_event_id=accept_event))
    assert reconciled(accept_event, accepted.expected_amount_rial) == "evidence_consumed"

    # 3. Review CASH_CREDIT with its exact-amount SMS.
    _, credited = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, credited, key="credited", content=RECEIPT + b"\ncredited")
    created = stored_attempt(engine, credited).created_at
    cash_event = deliver(
        engine, setup, sms_setup, body=body(credited.expected_amount_rial, at=created)
    )
    review = review_for(engine, credited)
    decide(
        engine,
        owner,
        review,
        "cash",
        action="CASH_CREDIT",
        note="Customer asked for wallet credit",
        actual_amount_toman=credited.expected_amount_rial // 10,
        # CASH_CREDIT is entered in toman; the quoted rial remainder needs a documented reason.
        override_reason="Statement shows the deposit; rial remainder rounded",
        sms_event_id=cash_event,
    )
    assert reconciled(cash_event, credited.expected_amount_rial) == "evidence_consumed"

    # 4. Reconciliation first: later invoices of the same amount can never spend it.
    unmatched = deliver_unmatched(engine, setup, sms_setup)
    reconcile(engine, owner, unmatched, user)
    assert reconciled(unmatched, 40_100) == "evidence_consumed"

    with Session(engine) as session:
        claims = session.scalars(select(SmsEvidenceConsumption)).all()
        assert sorted(str(c.event_id) for c in claims) == sorted(
            str(e) for e in (auto_event, accept_event, cash_event, unmatched)
        )
        assert all((c.payment_id is None) != (c.reconciliation_id is None) for c in claims)
        assert count(session, AcceptedPayment) == 3
        assert count(session, SmsCreditReconciliation) == 1
        outcomes = {
            row.event_id: row.outcome
            for row in session.scalars(select(SmsProcessing)).all()
            if row.event_id in (auto_event, unmatched)
        }
        assert outcomes == {auto_event: "SETTLED", unmatched: "RECONCILED"}
