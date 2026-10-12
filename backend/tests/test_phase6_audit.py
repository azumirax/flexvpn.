# ruff: noqa: F811
"""Phase 6 final audit regressions: top-up expiry, races, duplicate evidence, ledger balance."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data  # noqa: F401
from test_payments import attempt, configure, setup, submit  # noqa: F401
from test_phase6_wallet import (
    BONUS,
    TOMAN,
    TOPUP,
    TRANSFER,
    balances,
    configure_wallet,
    review_for,
    topup_attempt,
)
from test_sms_settlement import body, deliver, raw_event, sms_setup  # noqa: F401

from flexvpn import checkout_experience, customer_wallet
from flexvpn.models import (
    AcceptedPayment,
    JournalEntry,
    JournalLine,
    PaymentAcknowledgement,
    PaymentAttempt,
    PromotionalGrant,
    WalletTopup,
    WalletTransfer,
)
from flexvpn.payment_matching import maintenance
from flexvpn.payment_review import DecisionInput, decide_review
from flexvpn.sms_config import now as db_now


def _status(engine, topup_id) -> str:
    with Session(engine) as session:
        return session.scalar(select(WalletTopup.status).where(WalletTopup.id == topup_id))


def _sweep(engine, monkeypatch, *, later: timedelta) -> int:
    with monkeypatch.context() as patch:
        patch.setattr(customer_wallet, "now", lambda session: db_now(session) + later)
        with Session(engine) as session, session.begin():
            return customer_wallet.expire_abandoned_topups(session)


def test_abandoned_topups_expire_only_when_nothing_can_still_pay(
    engine, setup, data, phase2_owner, monkeypatch
):
    configure_wallet(engine, phase2_owner, **TOPUP)
    configure(engine, phase2_owner, window_seconds=3, sms_grace_seconds=0, late_window_seconds=1)
    with Session(engine) as session, session.begin():
        unquoted = customer_wallet.create_topup(
            session, data.actor, key="unquoted", amount_rial=20_000 * TOMAN
        )
    abandoned, _ = topup_attempt(engine, data.actor, 30_000 * TOMAN)
    reviewed, view = topup_attempt(engine, data.actor, 40_000 * TOMAN)
    submit(engine, setup, data, view)
    review = review_for(engine, view)
    with Session(engine) as session, session.begin():
        # P6-7: three open requests block a fourth.
        with pytest.raises(PermissionError):
            customer_wallet.create_topup(session, data.actor, key="4th", amount_rial=50_000 * TOMAN)
    time.sleep(3.1)
    with Session(engine) as session, session.begin():
        maintenance(session)  # expires the attempts; requests are younger than an hour
    assert {_status(engine, t.id) for t in (unquoted, abandoned, reviewed)} == {"pending"}
    assert _sweep(engine, monkeypatch, later=timedelta(hours=2)) == 2
    assert _status(engine, unquoted.id) == "expired"
    assert _status(engine, abandoned.id) == "expired"
    # An undecided receipt review keeps its request open (no cancellation under review).
    assert _status(engine, reviewed.id) == "pending"
    with Session(engine) as session, session.begin():
        again = customer_wallet.create_topup(
            session, data.actor, key="again", amount_rial=50_000 * TOMAN
        )
        decide_review(
            session,
            phase2_owner.principal,
            review,
            DecisionInput(action="REJECT", note="مبلغ دریافت نشد"),
            key="reject",
        )
    # The decided request and the never-paid one (older than its lifetime by then) both lapse.
    assert _sweep(engine, monkeypatch, later=timedelta(hours=2)) == 2
    assert _status(engine, reviewed.id) == _status(engine, again.id) == "expired"
    with Session(engine) as session, session.begin():
        # An expired request is terminal: it cannot be paid or cancelled again.
        with pytest.raises(ValueError):
            customer_wallet.create_topup_attempt(session, data.actor, abandoned.id, key="late")
        with pytest.raises(ValueError):
            customer_wallet.cancel_topup(session, data.actor, abandoned.id, key="x")
        assert session.scalar(select(func.count()).select_from(AcceptedPayment)) == 0


def test_concurrent_topup_creation_respects_the_open_cap(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **TOPUP)
    barrier = Barrier(6)

    def create(key: str) -> str:
        barrier.wait()
        try:
            with Session(engine) as session, session.begin():
                customer_wallet.create_topup(
                    session, data.actor, key=key, amount_rial=20_000 * TOMAN
                )
            return "ok"
        except PermissionError:
            return "capped"

    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(create, [f"k{index}" for index in range(6)]))
    assert results.count("ok") == customer_wallet.MAX_PENDING_TOPUPS
    assert results.count("capped") == 6 - customer_wallet.MAX_PENDING_TOPUPS


def test_concurrent_checkout_loads_start_one_reading_timer(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **TOPUP)
    _, view = topup_attempt(engine, data.actor, 20_000 * TOMAN)
    with Session(engine) as session:
        attempt_id = session.scalar(
            select(PaymentAttempt.id).where(PaymentAttempt.public_token == view.public_token)
        )
    barrier = Barrier(4)

    def present(_: int):
        barrier.wait()
        with Session(engine) as session, session.begin():
            return checkout_experience.present_acknowledgement(session, data.actor, attempt_id)

    with ThreadPoolExecutor(4) as pool:
        views = list(pool.map(present, range(4)))
    assert all(item.required and not item.acknowledged for item in views)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PaymentAcknowledgement)) == 1


def test_duplicate_and_repeated_sms_never_credit_a_topup_twice(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    configure_wallet(engine, phase2_owner, **TOPUP, **BONUS)
    topup, view = topup_attempt(engine, data.actor, 150_000 * TOMAN, monkeypatch)
    submit(engine, setup, data, view)
    raw = raw_event(body=body(view.expected_amount_rial))
    deliver(engine, setup, sms_setup, raw=raw)
    deliver(engine, setup, sms_setup, raw=raw)  # webhook retry of the same message
    deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))  # a second SMS
    with Session(engine) as session:
        assert _status(engine, topup.id) == "credited"
        assert session.scalar(select(func.count()).select_from(AcceptedPayment)) == 1
        assert session.scalar(select(func.count()).select_from(PromotionalGrant)) == 1
        assert balances(session, data.actor) == {
            "cash": view.expected_amount_rial,
            "promotional": 150_000 * TOMAN * 500 // 10000,
        }


def test_topup_and_transfer_journals_balance_and_bonus_stays_promotional(
    engine, setup, data, phase2_owner
):
    configure_wallet(engine, phase2_owner, **TOPUP, **BONUS, **TRANSFER)
    _, view = topup_attempt(engine, data.actor, 100_000 * TOMAN)
    submit(engine, setup, data, view)
    review = review_for(engine, view)
    with Session(engine) as session, session.begin():
        decide_review(
            session,
            phase2_owner.principal,
            review,
            DecisionInput(action="ACCEPT", note="ok", actual_amount_rial=view.expected_amount_rial),
            key="accept",
        )
    with Session(engine) as session, session.begin():
        # Cash is the paid amount only; the bonus (P6-3) never covers a transfer.
        with pytest.raises(ValueError):
            customer_wallet.create_transfer(
                session,
                data.actor,
                key="too-much",
                recipient_telegram_id=222,
                amount_rial=view.expected_amount_rial + 10 * TOMAN,
            )
    with Session(engine) as session, session.begin():
        customer_wallet.create_transfer(
            session, data.actor, key="t", recipient_telegram_id=222, amount_rial=50_000 * TOMAN
        )
    with Session(engine) as session:
        grant = session.scalar(select(PromotionalGrant))
        current = db_now(session)
        assert grant.source == "topup_bonus" and grant.expires_at is not None
        assert timedelta(days=29) < grant.expires_at - current <= timedelta(days=30)
        unbalanced = session.execute(
            select(JournalLine.entry_id)
            .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
            .where(JournalEntry.status == "posted")
            .group_by(JournalLine.entry_id)
            .having(
                func.sum(case((JournalLine.side == "debit", JournalLine.amount_rials), else_=0))
                != func.sum(case((JournalLine.side == "credit", JournalLine.amount_rials), else_=0))
            )
        ).all()
        assert unbalanced == []
        assert balances(session, data.actor)["promotional"] == 100_000 * TOMAN * 500 // 10000
        assert balances(session, data.recipient)["promotional"] == 0


def test_reversal_racing_recipient_spending_never_overdraws(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **{**TRANSFER, "transfer_daily_count": 10})
    with Session(engine) as session, session.begin():
        credit(session, data, cash=100_000 * TOMAN)
        transfer = customer_wallet.create_transfer(
            session, data.actor, key="t", recipient_telegram_id=222, amount_rial=80_000 * TOMAN
        )
    barrier = Barrier(2)

    def reverse() -> bool:
        barrier.wait()
        try:
            with Session(engine) as session, session.begin():
                customer_wallet.reverse_transfer(
                    session, phase2_owner.principal, transfer.id, key="r", reason="mistake"
                )
            return True
        except ValueError:
            return False

    def spend() -> bool:
        barrier.wait()
        try:
            with Session(engine) as session, session.begin():
                customer_wallet.create_transfer(
                    session,
                    data.recipient,
                    key="spend",
                    recipient_telegram_id=111,
                    amount_rial=80_000 * TOMAN,
                )
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(2) as pool:
        reversed_, spent = pool.submit(reverse), pool.submit(spend)
        outcome = (reversed_.result(), spent.result())
    assert outcome in {(True, False), (False, True)}
    with Session(engine) as session:
        assert balances(session, data.recipient)["cash"] == 0
        assert balances(session, data.actor)["cash"] == 100_000 * TOMAN
        reversed_rows = session.scalar(
            select(func.count())
            .select_from(WalletTransfer)
            .where(WalletTransfer.reversed_at.is_not(None))
        )
        assert reversed_rows == (1 if outcome[0] else 0)
