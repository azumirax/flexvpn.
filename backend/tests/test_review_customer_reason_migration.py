# ruff: noqa: F811
"""Migration 0031 (Stage 1B): additive over existing review history, no backfill, and the
downgrade refuses to drop a customer reason that differs from its note."""

import pytest
from alembic import command
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_payment_decisions import accept, review_for
from test_payments import data, setup, submit  # noqa: F401
from test_release_gate_upgrade_migration import CONFIG, FINANCIAL, snapshot, version
from test_review_customer_reason import EXPLAINED, INTERNAL, customer_views
from test_sms_settlement import new_attempt

from flexvpn.models import PaymentReview
from flexvpn.payment_review import DecisionInput, decide_review

PREVIOUS = "0030_payment_sms_reliability"
HEAD = "0037_chat_retention_settings"


def reviewed(engine, setup, data, owner, monkeypatch, key, decision):
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view, key=f"receipt-{key}")
    rid = review_for(engine, view)
    fields = accept(view) if decision == "ACCEPT" else {"action": "REJECT", **decision}
    with Session(engine) as s, s.begin():
        decide_review(s, owner, rid, DecisionInput(**fields), key=key)
    return rid, view


def column_exists(engine):
    with engine.connect() as connection:
        return connection.scalar(
            text(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'payment_reviews' AND column_name = 'customer_reason'"
            )
        )


def test_history_crosses_0031_and_downgrade_guards_customer_reasons(
    engine, setup, data, phase2_owner, monkeypatch
):
    owner = phase2_owner.principal
    # History as existing flows write it: an acceptance and a rejection whose note was typed as
    # the customer reason (customer_reason equal to note loses nothing on downgrade).
    reviewed(engine, setup, data, owner, monkeypatch, "accepted", "ACCEPT")
    legacy, legacy_view = reviewed(
        engine, setup, data, owner, monkeypatch, "legacy", {"note": EXPLAINED}
    )
    head = snapshot(engine, FINANCIAL, strip=("customer_reason",))
    command.downgrade(CONFIG, PREVIOUS)
    assert version(engine) == PREVIOUS and column_exists(engine) == 0
    assert snapshot(engine, FINANCIAL, strip=("customer_reason",)) == head

    command.upgrade(CONFIG, "head")
    command.check(CONFIG)
    assert version(engine) == HEAD and column_exists(engine) == 1
    # Schema only: nothing is backfilled or rewritten.
    assert snapshot(engine, FINANCIAL, strip=("customer_reason",)) == head
    with Session(engine) as s:
        assert s.scalars(select(PaymentReview.customer_reason)).all() == [None, None]
        assert s.get(PaymentReview, legacy).customer_visible_reason() == EXPLAINED
    # Historical rejections still look exactly as before in every customer view.
    page, notice, detail = customer_views(engine, setup, data, legacy, legacy_view)
    assert page == detail == EXPLAINED and f"دلیل: {EXPLAINED}" in notice

    # A customer reason that differs from the internal note blocks the downgrade.
    reviewed(
        engine,
        setup,
        data,
        owner,
        monkeypatch,
        "explained",
        {"note": INTERNAL, "customer_reason": EXPLAINED},
    )
    kept = snapshot(engine, FINANCIAL, strip=())
    with pytest.raises(DBAPIError, match="forward recovery"):
        command.downgrade(CONFIG, PREVIOUS)
    assert version(engine) == HEAD
    assert snapshot(engine, FINANCIAL, strip=()) == kept
