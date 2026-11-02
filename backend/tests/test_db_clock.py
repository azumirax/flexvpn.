# ruff: noqa: F811
"""The db_clock fixture: payment windows follow virtual database time, not runner speed."""

import time

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_payments import attempt, configure, data, setup  # noqa: F401

from flexvpn import payments
from flexvpn.models import AmountReservation, PaymentAttempt


def test_frozen_clock_is_shared_by_queries_and_never_moves_by_itself(engine, db_clock):
    with Session(engine) as session:
        # Real time passes through until the test freezes the clock.
        before = session.scalar(select(func.clock_timestamp()))
        assert session.scalar(select(func.clock_timestamp())) > before
    first = db_clock.freeze()
    with Session(engine) as session:
        time.sleep(0.2)
        assert session.scalar(select(func.clock_timestamp())) == first
        assert session.scalar(select(func.now())) == first
    db_clock.advance(2.5)
    with Session(engine) as session:
        assert (session.scalar(select(func.clock_timestamp())) - first).total_seconds() == 2.5
    with pytest.raises(ValueError, match="forward"):
        db_clock.set(first)


def test_slow_runner_cannot_push_a_one_second_window_past_its_deadline(
    engine, setup, data, phase2_owner, db_clock
):
    configure(engine, phase2_owner, window_seconds=1, max_uplift_toman=1)
    db_clock.freeze()
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
    time.sleep(1.2)  # real time passes the window; database time does not
    with Session(engine) as session, session.begin():
        payments.release_expired_amounts(session)
        assert session.scalar(select(AmountReservation.status)) == "held"
        with pytest.raises(payments.PaymentUnavailable):
            attempt(session, data)
    db_clock.advance(1)
    with Session(engine) as session, session.begin():
        _, second = attempt(session, data)
        assert second.expected_amount_rial == view.expected_amount_rial
        old = session.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
        )
        assert old.deadline == db_clock.value


def test_clock_shadow_is_removed_after_the_test(engine):
    with Session(engine) as session:
        assert session.scalar(select(func.to_regnamespace("flexvpn_test_clock"))) is None
        assert "flexvpn_test_clock" not in session.scalar(
            select(func.current_setting("search_path"))
        )
