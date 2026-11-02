# ruff: noqa: F811
"""Owner rules 2026-10-20: 1,500-toman ceiling, fresh-first quotes, exact 15-minute ownership."""

import random
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_payments import attempt, configure, data, setup  # noqa: F401

from flexvpn import payments
from flexvpn.models import AmountReservation, OutboxEvent, PaymentAttempt, PaymentPolicyVersion
from flexvpn.payment_config import PaymentPolicyInput
from flexvpn.payment_matching import transfer_timing


def uplifts(engine, data, count):
    with Session(engine) as session, session.begin():
        return [attempt(session, data)[1].uplift_rial for _ in range(count)]


def test_quotes_are_distinct_capped_and_not_sequential(
    engine, setup, data, phase2_owner, monkeypatch
):
    configure(engine, phase2_owner)
    monkeypatch.setattr(payments, "QUOTE_RANDOM", random.Random(20261020))
    values = uplifts(engine, data, 6)
    assert len(set(values)) == 6
    assert all(10 <= value <= 15_000 and value % 10 == 0 for value in values)
    assert values != list(range(10, 70, 10))


def test_default_policy_is_one_toman_steps_up_to_the_ceiling():
    policy = PaymentPolicyInput()
    assert (policy.initial_uplift_toman, policy.step_toman, policy.max_uplift_toman) == (
        1,
        1,
        1_500,
    )


def test_database_rejects_uplift_above_ceiling(engine, setup):
    with Session(engine) as session, session.begin():
        current = session.scalar(
            select(PaymentPolicyVersion).where(PaymentPolicyVersion.is_current)
        )
        current.is_current = False
        session.flush()
        with pytest.raises(DBAPIError, match="ceiling"), session.begin_nested():
            session.add(
                PaymentPolicyVersion(
                    window_seconds=900,
                    sms_grace_seconds=900,
                    late_window_seconds=3600,
                    initial_uplift_rial=10,
                    step_rial=10,
                    max_uplift_rial=15_010,
                    receipt_max_bytes=current.receipt_max_bytes,
                    receipt_content_types=list(current.receipt_content_types),
                )
            )
            session.flush()


def test_fresh_amount_preferred_and_engaged_prior_holder_ranked_last(
    engine, setup, data, phase2_owner, db_clock
):
    configure(engine, phase2_owner, window_seconds=1, max_uplift_toman=3)
    db_clock.freeze()
    with Session(engine) as session, session.begin():
        engaged, abandoned = attempt(session, data)[1], attempt(session, data)[1]
    assert (engaged.uplift_rial, abandoned.uplift_rial) == (10, 20)
    db_clock.advance(1)  # exactly at both deadlines
    with Session(engine) as session, session.begin():
        payments.create_late_claim(session, data.actor, engaged.public_token, key="late")
    configure(engine, phase2_owner, max_uplift_toman=3)
    # +30 was never used; +20 was used by a buyer who never engaged; +10's holder may still pay.
    assert uplifts(engine, data, 3) == [30, 20, 10]


def test_amount_reusable_exactly_at_deadline_without_worker(
    engine, setup, data, phase2_owner, db_clock
):
    configure(engine, phase2_owner, window_seconds=1, max_uplift_toman=1)
    db_clock.freeze()
    with Session(engine) as session, session.begin():
        _, first = attempt(session, data)
    db_clock.advance(0.999)  # one millisecond before the deadline the amount is still held
    with Session(engine) as session, session.begin(), pytest.raises(payments.PaymentUnavailable):
        attempt(session, data)
    db_clock.advance(0.001)  # exactly at the deadline
    with Session(engine) as session, session.begin():
        _, second = attempt(session, data)
    assert second.expected_amount_rial == first.expected_amount_rial
    with Session(engine) as session:
        old = session.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == first.public_token)
        )
        reservation = session.scalar(
            select(AmountReservation).where(AmountReservation.attempt_id == old.id)
        )
        # The expiry worker never ran: the quote released the amount at its exact deadline.
        assert old.status == "awaiting_evidence"
        assert reservation.status == "released" and reservation.released_at == old.deadline


ORDER = datetime(2026, 10, 20, 10, 0, 30, tzinfo=UTC)


def timing(created, bank_minute, received, window=900):
    attempt = SimpleNamespace(created_at=created, deadline=created + timedelta(seconds=window))
    return transfer_timing(
        SimpleNamespace(bank_at=bank_minute), SimpleNamespace(received_at=received), attempt
    )


@pytest.mark.parametrize(
    ("created", "minute", "received", "expected"),
    [
        # Owner example: unrelated 10:00:10 transfer, order 10:00:30, SMS 10:00:41.
        (ORDER, "10:00", "10:00:41", ["BANK_TIME_AT_CREATION"]),
        # Owner example: order 10:00:20, transfer 10:01:10.
        (ORDER - timedelta(seconds=10), "10:01", "10:01:15", []),
        (ORDER, "10:14", "10:15:00", []),
        (ORDER, "10:15", "10:15:20", []),
        (ORDER, "10:15", "10:15:31", ["BANK_TIME_AT_DEADLINE"]),
        (ORDER, "10:16", "10:16:05", ["BANK_TIME_OUTSIDE_WINDOW"]),
        (ORDER, "09:59", "10:00:41", ["BANK_TIME_OUTSIDE_WINDOW"]),
        (ORDER, "10:09", "10:05:00", ["BANK_TIME_INCONSISTENT"]),
        (ORDER, None, "10:05:00", ["BANK_TIME_MISSING"]),
    ],
)
def test_bank_minute_is_an_interval(created, minute, received, expected):
    def at(clock):
        parts = [int(part) for part in clock.split(":")] + [0]
        return ORDER.replace(hour=parts[0], minute=parts[1], second=parts[2])

    assert timing(created, at(minute) if minute else None, at(received)) == expected


def test_exhausted_amounts_alert_admins_once_per_hour(engine, setup, data, phase2_owner):
    configure(engine, phase2_owner, max_uplift_toman=1)
    with Session(engine) as session, session.begin():
        attempt(session, data)
    for _ in range(2):
        # The customer's transaction rolls back; the alert is written independently.
        with pytest.raises(payments.PaymentUnavailable), Session(engine) as session:
            with session.begin():
                attempt(session, data)
    with Session(engine) as session:
        alerts = session.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.event_type == "payment.amounts_exhausted")
        )
        assert alerts == 1
