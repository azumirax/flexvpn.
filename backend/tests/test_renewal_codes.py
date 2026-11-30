# ruff: noqa: F811
"""Gift-renewal orders created with a code before the feature was removed.

Codes are no longer issued or accepted; an order that already named one still pays and renews
once, and the code is bound only by the first successful settlement (Issue #95).
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest
from gift_helpers import earlier_renewal_gift
from paid_fixtures import availability
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from test_gifts import delivered
from test_orders_wallet import credit, data  # noqa: F401
from test_payments import setup  # noqa: F401

from flexvpn import gifts, orders, renewal_codes
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.models import OutboxEvent, RenewalCode, ServiceOrder
from flexvpn.payment_settlement import settle_wallet_order
from flexvpn.sms_config import now
from flexvpn.wallet import ensure_wallets


def earlier_code(s, sub):
    at = now(s)
    code = RenewalCode(
        subscription_id=sub.id,
        beneficiary_user_id=sub.user_id,
        code_digest=uuid4().hex * 2,
        created_at=at,
        expires_at=at + timedelta(hours=48),
    )
    s.add(code)
    s.flush()
    return code.id


def earlier_order(s, purchaser, sub, code_id, product_id):
    return earlier_renewal_gift(s, purchaser, sub, product_id=product_id, code_id=code_id).order_id


def fund_and_settle(s, actor, order_id, key):
    orders.reserve_funding(
        s, actor, order_id, key=f"fund-{key}", mode="cash", verification=availability(s, order_id)
    )
    return settle_wallet_order(
        s, actor, order_id, key=f"settle-{key}", verification=availability(s, order_id)
    )


def test_new_gifts_never_name_a_service():
    with pytest.raises(PermissionError):
        gifts.validate_confirmation(None, uuid4(), uuid4(), uuid4(), None)  # type: ignore[arg-type]


def test_only_the_first_settlement_binds_and_a_rival_cannot_pay(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        code_id = earlier_code(s, sub)
        order_id = earlier_order(s, data.actor, sub, code_id, data.product_id)
        other = VerifiedCustomerPrincipal(link_telegram_identity(s, telegram_id=555).user_id)
        rival = earlier_order(s, other, sub, code_id, data.product_id)
        assert s.scalar(select(RenewalCode.bound_order_id)) is None  # creating does not bind
        credit(s, data, cash=500001)
        fund_and_settle(s, data.actor, order_id, "first")
        code = s.get(RenewalCode, code_id, populate_existing=True)
        assert code.bound_order_id == order_id and code.purchaser_user_id == data.actor.user_id
        # The rival order can no longer be funded or paid: one code, one paid renewal.
        with pytest.raises(renewal_codes.RenewalCodeConsumed), s.begin_nested():
            orders.reserve_funding(
                s,
                other,
                rival,
                key="fund-rival",
                mode="cash",
                verification=availability(s, rival),
            )
        # A repeated settlement replays and never binds twice.
        fund_and_settle(s, data.actor, order_id, "first")
        assert s.get(RenewalCode, code_id, populate_existing=True).bound_order_id == order_id
        events = list(
            s.scalars(
                select(OutboxEvent).where(
                    OutboxEvent.event_type == "gift.settled",
                    OutboxEvent.payload["order_id"].astext == str(order_id),
                )
            )
        )
        assert {e.aggregate_id for e in events} == {data.actor.user_id, data.recipient.user_id}
        # Settlement does not transfer ownership.
        assert s.get(type(sub), sub.id).user_id == data.recipient.user_id


def test_unpaid_order_still_settles_after_the_code_window(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        code_id = earlier_code(s, sub)
        order_id = earlier_order(s, data.actor, sub, code_id, data.product_id)
        created = s.get(ServiceOrder, order_id).created_at
        s.execute(
            update(RenewalCode).values(
                created_at=created - timedelta(days=2),
                expires_at=created + timedelta(microseconds=1),
            )
        )
        credit(s, data, cash=500001)
        fund_and_settle(s, data.actor, order_id, "late")
        assert s.scalar(select(RenewalCode.bound_order_id)) == order_id


def test_revoked_code_refuses_settlement(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        code_id = earlier_code(s, sub)
        order_id = earlier_order(s, data.actor, sub, code_id, data.product_id)
        credit(s, data, cash=500001)
        orders.reserve_funding(
            s,
            data.actor,
            order_id,
            key="fund-old",
            mode="cash",
            verification=availability(s, order_id),
        )
        s.execute(update(RenewalCode).values(revoked_at=now(s)))
        with pytest.raises(renewal_codes.RenewalCodeConsumed), s.begin_nested():
            settle_wallet_order(
                s, data.actor, order_id, key="settle-old", verification=availability(s, order_id)
            )
        assert s.scalar(select(ServiceOrder.status).where(ServiceOrder.id == order_id)) == (
            "reserved"
        )


def test_order_bound_before_issue_95_still_settles(engine, data, phase2_owner):
    """Orders created by an earlier release already hold their code; settlement replays."""
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        code_id = earlier_code(s, sub)
        order_id = earlier_order(s, data.actor, sub, code_id, data.product_id)
        s.execute(
            update(RenewalCode).values(
                bound_order_id=order_id, purchaser_user_id=data.actor.user_id, bound_at=now(s)
            )
        )
        credit(s, data, cash=500001)
        fund_and_settle(s, data.actor, order_id, "legacy")
        assert s.scalar(select(RenewalCode.bound_order_id)) == order_id


def test_concurrent_settlement_binds_once(engine, data, phase2_owner):
    """Two purchasers hold open orders for one code; concurrent payment settles exactly one."""
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        code_id = earlier_code(s, sub)
        second = VerifiedCustomerPrincipal(link_telegram_identity(s, telegram_id=555).user_id)
        credit(s, data, cash=500001)
        wallets = {w.source: w.account_id for w in ensure_wallets(s, second.user_id)}
        credit(
            s,
            SimpleNamespace(cash=wallets["cash"], promotional=None, asset=data.asset),
            cash=500001,
        )
        orders_by_actor = {}
        for actor in (data.actor, second):
            order_id = earlier_order(s, actor, sub, code_id, data.product_id)
            orders.reserve_funding(
                s,
                actor,
                order_id,
                key=str(uuid4()),
                mode="cash",
                verification=availability(s, order_id),
            )
            orders_by_actor[actor] = order_id
    barrier = Barrier(2)

    def attempt(actor):
        try:
            with Session(engine) as t, t.begin():
                order_id = orders_by_actor[actor]
                verification = availability(t, order_id)
                barrier.wait(timeout=10)
                settle_wallet_order(t, actor, order_id, key=str(uuid4()), verification=verification)
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, [data.actor, second]))
    assert sorted(results) == [False, True]
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(RenewalCode)) == 1
        bound = s.scalar(select(RenewalCode.bound_order_id))
        assert bound in orders_by_actor.values()
        paid = s.scalars(
            select(ServiceOrder.id).where(
                ServiceOrder.id.in_(orders_by_actor.values()), ServiceOrder.status == "paid"
            )
        ).all()
        assert paid == [bound]
