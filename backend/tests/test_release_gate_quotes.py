# ruff: noqa: F811
"""Release gate, area A (amount quoting): FLEXVPN_SPEC.md §4.3, owner rules 2026-10-20.

Only behaviour not asserted by test_payment_ownership, test_payments or the payment benchmark:
real thread concurrency under the pipeline lock, equal totals from different base prices, the
production random draw, a pre-ceiling policy row carried through migration 0028, the attempt
ceiling trigger and the HTTP policy boundary.
"""

import random
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from paid_fixtures import availability
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_admin_core import key
from test_admin_finance import client  # noqa: F401
from test_orders_wallet import credit, make_order
from test_payment_ownership import uplifts
from test_payments import attempt, configure, data, setup  # noqa: F401

from flexvpn import orders, payments
from flexvpn.models import (
    AmountReservation,
    OutboxEvent,
    PaymentAttempt,
    PaymentPolicyVersion,
    ServiceOrder,
)

ALEMBIC = Config(str(Path(__file__).parents[1] / "alembic.ini"))


class HighestChoice:
    """Adversarial draw: the most expensive candidate, to reach an amount held by another price."""

    def choice(self, values: list[int]) -> int:
        return max(values)


def count(session, model, *where):
    return session.scalar(select(func.count()).select_from(model).where(*where))


def held(engine):
    with Session(engine) as session:
        return session.execute(
            select(AmountReservation.destination_id, AmountReservation.exact_amount_rial).where(
                AmountReservation.status == "held"
            )
        ).all()


def db_hour(engine):
    with engine.connect() as connection:
        return connection.scalar(text("SELECT to_char(clock_timestamp(), 'YYYYMMDDHH24')"))


def funded_orders(engine, data, number):
    with Session(engine) as session, session.begin():
        ids = []
        for _ in range(number):
            order = make_order(session, data)
            orders.reserve_funding(
                session,
                data.actor,
                order.id,
                key=str(uuid4()),
                mode="cash",
                verification=availability(session, order.id),
            )
            ids.append(order.id)
        return ids


def quote_concurrently(engine, data, order_ids):
    """One thread and one Session per buyer, released together; only a refusal is caught."""
    barrier = Barrier(len(order_ids))

    def run(order_id):
        try:
            with Session(engine) as session, session.begin():
                # Synchronize entry; never wait for a peer while holding the pipeline lock.
                barrier.wait(timeout=30)
                return payments.create_attempt(
                    session,
                    data.actor,
                    order_id,
                    key=str(uuid4()),
                    verification=availability(session, order_id),
                )
        except payments.PaymentUnavailable as refusal:
            return refusal

    with ThreadPoolExecutor(max_workers=len(order_ids)) as pool:
        return list(pool.map(run, order_ids))


def quote_one(engine, data, *, wallet_rial=0):
    with Session(engine) as session, session.begin():
        if wallet_rial:
            credit(session, data, cash=wallet_rial)
        return attempt(session, data)[1]


@pytest.mark.parametrize("buyers", [1, 4, 10])
def test_simultaneous_buyers_get_distinct_random_amounts_within_ceiling(
    engine, setup, data, phase2_owner, monkeypatch, buyers
):
    configure(engine, phase2_owner)  # owner defaults: +1 / +1 / +1,500 toman
    monkeypatch.setattr(payments, "QUOTE_RANDOM", random.SystemRandom())
    views = quote_concurrently(engine, data, funded_orders(engine, data, buyers))
    assert all(isinstance(view, payments.AttemptView) for view in views)
    rows = held(engine)
    assert len(rows) == len(set(rows)) == buyers
    assert {amount for _, amount in rows} == {view.expected_amount_rial for view in views}
    values = sorted(view.uplift_rial for view in views)
    assert all(10 <= value <= 15_000 and value % 10 == 0 for value in values)
    # Each serialized draw takes one of the cheapest QUOTE_SPREAD still-fresh offsets.
    assert values[-1] <= (payments.QUOTE_SPREAD + buyers - 1) * 10
    if buyers == 10:
        assert values != list(range(10, 110, 10))  # not the lowest-first sequence


def test_simultaneous_buyers_beyond_capacity_are_refused_safely(engine, setup, data):
    # `setup` keeps an existing installation's +5/+5/+15 toman policy: three exact amounts.
    order_ids = funded_orders(engine, data, 10)
    hours = {db_hour(engine)}
    results = quote_concurrently(engine, data, order_ids)
    hours.add(db_hour(engine))
    quoted = [r for r in results if isinstance(r, payments.AttemptView)]
    refused = [r for r in results if isinstance(r, payments.PaymentUnavailable)]
    assert (len(quoted), len(refused)) == (3, 7)
    assert sorted(view.uplift_rial for view in quoted) == [50, 100, 150]
    assert all("temporarily unavailable" in str(refusal) for refusal in refused)
    with Session(engine) as session:
        assert count(session, AmountReservation, AmountReservation.status == "held") == 3
        assert count(session, PaymentAttempt) == 3
        # A refused quote rolls back completely: every order is still payable later.
        statuses = session.scalars(
            select(ServiceOrder.status).where(ServiceOrder.id.in_(order_ids))
        )
        assert set(statuses) == {"reserved"}
        alerts = count(session, OutboxEvent, OutboxEvent.event_type == "payment.amounts_exhausted")
        assert 1 <= alerts <= len(hours)


def test_different_base_prices_never_hold_the_same_total(
    engine, setup, data, phase2_owner, monkeypatch
):
    # Offsets +1/+2 toman. Plan base 500,001 rial, or 499,991 after a 10-rial wallet share:
    # base+1 toman of one price equals base+2 toman of the other.
    configure(engine, phase2_owner, window_seconds=1, max_uplift_toman=2)
    expired = quote_one(engine, data, wallet_rial=10)
    assert expired.expected_amount_rial == 500_001
    time.sleep(1.05)
    configure(engine, phase2_owner, max_uplift_toman=2)
    first = quote_one(engine, data)
    assert (first.base_remainder_rial, first.expected_amount_rial) == (500_001, 500_011)
    monkeypatch.setattr(payments, "QUOTE_RANDOM", HighestChoice())
    # +2 toman would reach 500,011, held by the other price; the expired 500,001 is reusable.
    second = quote_one(engine, data, wallet_rial=10)
    assert (second.base_remainder_rial, second.expected_amount_rial) == (499_991, 500_001)
    third = quote_one(engine, data)
    assert third.expected_amount_rial == 500_021
    with pytest.raises(payments.PaymentUnavailable):
        quote_one(engine, data, wallet_rial=10)
    assert sorted(amount for _, amount in held(engine)) == [500_001, 500_011, 500_021]


def test_production_draw_is_fresh_first_and_recent_use_is_not_a_lock(
    engine, setup, data, phase2_owner, monkeypatch, db_clock
):
    monkeypatch.setattr(payments, "QUOTE_RANDOM", random.SystemRandom())
    every = set(range(10, 210, 10))  # +1 … +20 toman
    configure(engine, phase2_owner, window_seconds=1, max_uplift_toman=20)
    db_clock.freeze()
    first = set(uplifts(engine, data, 10))
    assert len(first) == 10 and first < every
    db_clock.advance(1.05)
    configure(engine, phase2_owner, max_uplift_toman=20)
    # Whatever the random draw, never-used amounts go first, then the expired ones.
    assert set(uplifts(engine, data, 10)) == every - first
    assert set(uplifts(engine, data, 10)) == first
    with pytest.raises(payments.PaymentUnavailable):
        uplifts(engine, data, 1)
    assert len(set(held(engine))) == 20


def test_pre_ceiling_policy_survives_migration_and_quotes_stay_capped(engine, setup, data):
    def policies():
        with engine.connect() as connection:
            return connection.execute(
                text("SELECT id, to_jsonb(p)::text FROM payment_policy_versions p ORDER BY id")
            ).all()

    try:
        command.downgrade(ALEMBIC, "0027_p5_part3")
        with Session(engine) as session, session.begin():
            current = session.scalar(
                select(PaymentPolicyVersion).where(PaymentPolicyVersion.is_current)
            )
            current.is_current = False
            session.flush()
            # Allowed before 0028: start +1,499 toman, maximum +2,000 toman.
            session.add(
                PaymentPolicyVersion(
                    window_seconds=900,
                    sms_grace_seconds=900,
                    late_window_seconds=3600,
                    initial_uplift_rial=14_990,
                    step_rial=10,
                    max_uplift_rial=20_000,
                    receipt_max_bytes=current.receipt_max_bytes,
                    receipt_content_types=list(current.receipt_content_types),
                )
            )
        before = policies()
        command.upgrade(ALEMBIC, "head")
        assert policies() == before
    finally:
        command.upgrade(ALEMBIC, "head")
    with Session(engine) as session, session.begin():
        assert (
            session.scalar(
                select(PaymentPolicyVersion.max_uplift_rial).where(PaymentPolicyVersion.is_current)
            )
            == 20_000
        )
        views = [attempt(session, data)[1] for _ in range(2)]
        assert [view.uplift_rial for view in views] == [14_990, 15_000]
        with pytest.raises(payments.PaymentUnavailable), session.begin_nested():
            attempt(session, data)
        assert session.scalar(select(func.max(PaymentAttempt.uplift_rial))) == 15_000


def test_database_rejects_attempt_uplift_above_ceiling(engine, setup, data):
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
        row = session.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
        )
        values = {c.name: getattr(row, c.name) for c in PaymentAttempt.__table__.columns}
        order = make_order(session, data)
        orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key=str(uuid4()),
            mode="cash",
            verification=availability(session, order.id),
        )
        values.update(
            id=uuid4(),
            order_id=order.id,
            public_token=payments.secrets.token_urlsafe(32),
            uplift_rial=15_010,
            expected_amount_rial=row.base_remainder_rial + 15_010,
        )
    with pytest.raises(DBAPIError, match="ceiling"), engine.begin() as connection:
        connection.execute(PaymentAttempt.__table__.insert().values(**values))
    with Session(engine) as session:
        assert count(session, PaymentAttempt) == 1


def test_admin_api_publishes_owner_defaults_and_rejects_above_ceiling(engine, client):
    def current():
        with Session(engine) as session:
            return session.scalar(
                select(PaymentPolicyVersion).where(PaymentPolicyVersion.is_current)
            )

    before = current().id
    for over in (
        {"max_uplift_toman": 1501},
        {"initial_uplift_toman": 1501, "max_uplift_toman": 1501},
        {"step_toman": 1501},
    ):
        response = client.post("/admin/payments/policy", headers=key(), json=over)
        assert response.status_code == 422, over
    assert current().id == before  # rejected, never clamped and published
    published = client.post("/admin/payments/policy", headers=key(), json={}).json()["id"]
    row = current()
    assert str(row.id) == published
    assert (row.initial_uplift_rial, row.step_rial, row.max_uplift_rial) == (10, 10, 15_000)
    assert row.window_seconds == 900
