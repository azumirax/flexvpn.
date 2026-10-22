# ruff: noqa: F811
"""Release gate, areas B+C: exact-amount ownership and SMS attribution at exact boundaries.

Only what no existing test or benchmark scenario pins: the 24-hour previous-holder horizon to
the second (with a longer historical window), the quote's view of that same horizon, the
creation/deadline minute comparisons, and the upper bound an SMS's arrival puts on its transfer.
"""

import secrets
import time
from datetime import timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_payment_ownership import ORDER, timing
from test_payments import attempt, configure, data, setup, submit  # noqa: F401
from test_sms_settlement import body, deliver, sms_setup  # noqa: F401

from flexvpn import payments, sms_gateway
from flexvpn.models import (
    AcceptedPayment,
    CustomerPaymentSession,
    PaymentAttempt,
    SmsEvent,
    SmsProcessing,
)
from flexvpn.payment_matching import _claimants, reevaluate_attempt
from flexvpn.payments import PRIOR_PAYER_SECONDS

DAY = timedelta(seconds=PRIOR_PAYER_SECONDS)
MINUTE = timedelta(minutes=1)


def db_now(engine):
    with Session(engine) as session:
        return session.scalar(select(func.clock_timestamp()))


def quote_at(engine, data, monkeypatch, when):
    """A real quote whose payment clock reads ``when``; releases still follow database time."""
    with monkeypatch.context() as patch:
        patch.setattr(payments, "_now", lambda session: when)
        with Session(engine) as session, session.begin():
            return attempt(session, data)[1]


def stored(session, view):
    return session.scalar(
        select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
    )


def open_payment_page(engine, data, view):
    """The customer only opened the payment page (saw card and amount): no receipt, no claim."""
    with Session(engine) as session, session.begin():
        row = stored(session, view)
        session.add(
            CustomerPaymentSession(
                user_id=data.actor.user_id,
                order_id=row.order_id,
                attempt_id=row.id,
                credential_digest=secrets.token_hex(32),
                init_data_digest=secrets.token_hex(32),
                created_at=row.created_at + timedelta(seconds=5),
                expires_at=row.created_at + timedelta(seconds=605),
            )
        )


def minute_after(moment):
    return moment.replace(second=0, microsecond=0) + MINUTE


def at(clock):
    hour, minute, *rest = clock.split(":")
    start = ORDER.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
    return start + timedelta(seconds=float(rest[0]) if rest else 0)


@pytest.mark.parametrize(
    ("offset", "engaged", "blocks"),
    [(-1, True, True), (0, True, False), (1, True, False), (-1, False, False)],
)
def test_previous_holder_horizon_is_exactly_24_hours_after_its_deadline(
    engine, setup, data, phase2_owner, monkeypatch, offset, engaged, blocks
):
    # The earlier holder had a 30-minute window, longer than today's 15 minutes: its horizon
    # follows its own deadline and the bounded candidate query must still reach it. The worker
    # never ran, so it is still "awaiting evidence"; it only opened the payment page.
    configure(engine, phase2_owner, window_seconds=1800, max_uplift_toman=1)
    deadline = db_now(engine) + timedelta(seconds=30)
    prior = quote_at(engine, data, monkeypatch, deadline - timedelta(seconds=1800))
    if engaged:
        open_payment_page(engine, data, prior)
    configure(engine, phase2_owner, window_seconds=900, max_uplift_toman=1)
    # A later credit of the same amount whose transfer interval starts at deadline + 24 h +
    # offset (seconds precision on purpose: bank minutes are whole, prior deadlines are not).
    start = prior.deadline + DAY + timedelta(seconds=offset)
    with Session(engine) as session:
        owners, earlier = _claimants(
            session, setup.destination, prior.expected_amount_rial, start, start + MINUTE
        )
    assert owners == []
    assert [row.public_token for row in earlier] == ([prior.public_token] if blocks else [])


def test_quote_ranks_an_amount_last_while_its_engaged_holder_may_still_pay(
    engine, setup, data, phase2_owner, monkeypatch
):
    # Spec §4.3 ranking: unused amounts, then recently used, then amounts an unpaid engaged
    # prior holder may still pay. The matcher's horizon ends 24 h after that holder's deadline.
    configure(engine, phase2_owner, window_seconds=900, max_uplift_toman=1)
    deadline = db_now(engine) + timedelta(seconds=2)
    prior = quote_at(engine, data, monkeypatch, deadline - timedelta(seconds=900))
    open_payment_page(engine, data, prior)
    time.sleep(max(0.0, (deadline - db_now(engine)).total_seconds()) + 0.1)
    configure(engine, phase2_owner, window_seconds=900, max_uplift_toman=2)
    # Next day: the holder's quote is 24 h 10 min old, its deadline 23 h 55 min old.
    quoted = prior.deadline + DAY - timedelta(minutes=5)
    first = minute_after(quoted)
    with Session(engine) as session:
        _, earlier = _claimants(
            session, setup.destination, prior.expected_amount_rial, first, first + MINUTE
        )
    # A credit of the old amount in the new window's first minutes would go to review ...
    assert [row.public_token for row in earlier] == [prior.public_token]
    fresh = quote_at(engine, data, monkeypatch, quoted)
    # ... so the never-used +2 toman must be quoted before the holder's +1 toman.
    assert fresh.uplift_rial == 20


def test_credit_that_reached_the_server_before_the_order_never_settles_it(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    configure(engine, phase2_owner, window_seconds=900, max_uplift_toman=1)
    created = db_now(engine) - timedelta(seconds=90)
    minute = minute_after(created)
    # The bank clock runs ahead of ours: the credit SMS reached the server 10 s before the order
    # existed, yet its bank minute starts after the order, well inside the 120 s skew allowance.
    # The transfer therefore preceded the order and cannot be this buyer's payment.
    # Only the recorded arrival time matters to the matcher, not which row was written first.
    arrived = created - timedelta(seconds=10)
    fresh = quote_at(engine, data, monkeypatch, created)
    with monkeypatch.context() as patch:
        patch.setattr(sms_gateway, "now", lambda session: arrived)
        event = deliver(engine, setup, sms_setup, body=body(fresh.expected_amount_rial, at=minute))
    submit(engine, setup, data, fresh)
    with Session(engine) as session, session.begin():
        reevaluate_attempt(session, stored(session, fresh).id)
    with Session(engine) as session:
        result = session.get(SmsProcessing, event)
        assert session.get(SmsEvent, event).received_at < fresh.created_at <= result.bank_at
        assert session.scalar(select(func.count()).select_from(AcceptedPayment)) == 0
        # Owner decision 2026-10-21 (#41): a credit provably older than the order is not its
        # candidate at all; it stays an independent unmatched deposit, linked to no review.
        assert result.outcome == "UNMATCHED" and result.candidate_ids == []


@pytest.mark.parametrize(
    ("created", "minute", "received", "expected"),
    [
        # Order exactly on a minute (deadline 10:15:00): its own first minute and the minute
        # ending at the deadline are inside [created_at, deadline); 15:00 and 15:01 are not.
        ("10:00:00", "10:00", "10:00:40", []),
        ("10:00:00", "10:14", "10:15:00", []),
        ("10:00:00", "10:15", "10:15:04", ["BANK_TIME_OUTSIDE_WINDOW"]),
        # Order 10:00:20 (deadline 10:15:20): 14:59, 15:00 and 15:01 later share bank minute
        # 10:15; only an SMS that reached the server strictly before the deadline proves it.
        ("10:00:20", "10:15", "10:15:19.999999", []),
        ("10:00:20", "10:15", "10:15:20", ["BANK_TIME_AT_DEADLINE"]),
    ],
)
def test_creation_and_deadline_minute_boundaries(created, minute, received, expected):
    assert timing(at(created), at(minute), at(received)) == expected
