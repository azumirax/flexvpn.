# ruff: noqa: F811
"""G5 (spec §6.3): exact reversal of one mistaken manual cash or promotional grant.

The original posted entry gets one balanced reversal; a promotional grant is closed in the same
transaction; spent, held or expired credit and a second reversal are refused with nothing written.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from paid_fixtures import availability
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_admin_console import CSRF
from test_admin_core import as_admin, make_admin
from test_orders_wallet import data, make_order  # noqa: F401

from flexvpn import customer_controls as controls
from flexvpn import orders
from flexvpn.access import PermissionCode as P
from flexvpn.access import PermissionDenied
from flexvpn.finance_admin_api import wallet_view
from flexvpn.models import (
    AdminAuditLog,
    CustomerControlEvent,
    JournalEntry,
    JournalLine,
    PromotionalAdjustment,
    PromotionalGrant,
)
from flexvpn.wallet import read_wallets

pytestmark = pytest.mark.integration


def grant(session, actor, user_id, action, amount, **values):
    return controls.adjust_wallet(
        session,
        actor,
        key=str(uuid4()),
        data=controls.WalletAdjustmentInput(
            user_id=user_id, action=action, amount_rial=amount, reason="Synthetic grant", **values
        ),
    )


def reverse(session, actor, event_id, key=None, reason="Granted to the wrong customer"):
    return controls.reverse_wallet_adjustment(
        session,
        actor,
        event_id,
        key=key or str(uuid4()),
        data=controls.AdjustmentReversalInput(reason=reason),
    )


def refused(session, actor, event_id, code, **values):
    with pytest.raises(controls.ReversalRefused) as error, session.begin_nested():
        reverse(session, actor, event_id, **values)
    assert error.value.code == code


def fund(session, data, order_id):
    return orders.reserve_funding(
        session,
        data.actor,
        order_id,
        key=str(uuid4()),
        mode="combined",
        verification=availability(session, order_id),
    )


def balances(session, data):
    return tuple(w.available_balance_rial for w in read_wallets(session, data.actor))


def reversal_count(session):
    return session.scalar(
        select(func.count())
        .select_from(JournalEntry)
        .where(JournalEntry.correction_kind == "reversal")
    )


def test_cash_grant_reversal_is_exact_balanced_audited_and_once(engine, data, phase2_owner):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        kept = grant(s, owner, data.actor.user_id, "cash_grant", 200000)
        mistaken = grant(s, owner, data.actor.user_id, "cash_grant", 500000)
        original = s.get(CustomerControlEvent, mistaken).details["journal_entry_id"]
        first = reverse(s, owner, mistaken, key="reverse-1")
        assert reverse(s, owner, mistaken, key="reverse-1") == first  # idempotent replay
        assert balances(s, data) == (200000, 0)
        refused(s, owner, mistaken, "already_reversed", key="reverse-2")
        event = s.get(CustomerControlEvent, first)
        assert event.action == "grant_reversal"
        assert event.details["reverses_event_id"] == str(mistaken)
        assert event.details["amount_rial"] == 500000
        reversal = s.get(JournalEntry, event.details["journal_entry_id"])
        assert reversal.status == "posted" and reversal.correction_kind == "reversal"
        assert str(reversal.corrects_entry_id) == original
        assert reversal.business_reference == f"adjustment.reversal.{mistaken}"
        lines = list(s.scalars(select(JournalLine).where(JournalLine.entry_id == reversal.id)))
        assert sorted((line.side, line.amount_rials) for line in lines) == [
            ("credit", 500000),
            ("debit", 500000),
        ]
        assert s.get(JournalEntry, original).status == "posted"  # history untouched
        assert s.scalar(select(AdminAuditLog.id).where(AdminAuditLog.target_id == first))
        view = wallet_view(s, owner, data.actor.user_id)
        links = {str(e["id"]): e["reversed_by_event_id"] for e in view["events"]}
        assert links[str(mistaken)] == first and links[str(kept)] is None
        assert "grant_reversal" in {e["action"] for e in view["events"]}


def test_cash_reversal_never_touches_holds_or_goes_negative(engine, data, phase2_owner):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        event = grant(s, owner, data.actor.user_id, "cash_grant", 600000)
        order = make_order(s, data)
        fund(s, data, order.id)  # holds 500001 of the 600000
        refused(s, owner, event, "insufficient_balance")
        assert reversal_count(s) == 0
        orders.close_order(s, data.actor, order.id, key="close")  # releases the hold
        reverse(s, owner, event)
        assert balances(s, data) == (0, 0)


def test_promotional_grant_reversal_closes_only_that_grant(engine, data, phase2_owner):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        mistaken = grant(s, owner, data.actor.user_id, "promotional_grant", 300000)
        kept = grant(s, owner, data.actor.user_id, "promotional_grant", 200000)
        event = s.get(CustomerControlEvent, reverse(s, owner, mistaken))
        assert balances(s, data) == (0, 200000)
        entry = s.get(CustomerControlEvent, mistaken).details["journal_entry_id"]
        closed = s.scalar(
            select(PromotionalGrant).where(PromotionalGrant.journal_entry_id == entry)
        )
        adjustment = s.scalar(
            select(PromotionalAdjustment).where(PromotionalAdjustment.grant_id == closed.id)
        )
        assert adjustment.amount_rial == 300000 and adjustment.reason == "admin_reversal"
        assert str(adjustment.journal_entry_id) == event.details["journal_entry_id"]
        other = s.get(CustomerControlEvent, kept).details["journal_entry_id"]
        untouched = s.scalar(
            select(PromotionalGrant).where(PromotionalGrant.journal_entry_id == other)
        )
        assert (
            s.scalar(
                select(func.count())
                .select_from(PromotionalAdjustment)
                .where(PromotionalAdjustment.grant_id == untouched.id)
            )
            == 0
        )
    # The deferred grant/wallet conservation triggers accepted the commit above.


def test_used_held_or_expired_promotional_credit_is_refused(
    engine, data, phase2_owner, monkeypatch
):
    owner = phase2_owner.principal
    expiry = datetime.now(UTC) + timedelta(minutes=5)
    with Session(engine) as s, s.begin():
        held = grant(s, owner, data.actor.user_id, "promotional_grant", 600000)
        expiring = grant(
            s, owner, data.actor.user_id, "promotional_grant", 100000, expires_at=expiry
        )
        order = make_order(s, data)
        fund(s, data, order.id)  # reserves 500001: the expiring grant first, then `held`
        refused(s, owner, held, "grant_used")
        assert reversal_count(s) == 0
        orders.close_order(s, data.actor, order.id, key="close")
    monkeypatch.setattr(controls, "now", lambda session: expiry + timedelta(seconds=1))
    with Session(engine) as s, s.begin():
        refused(s, owner, expiring, "grant_expired")
        reverse(s, owner, held)  # released again: the full grant is reversible
        assert reversal_count(s) == 1


def test_reversal_permissions_and_targets(engine, data, phase2_owner):
    owner = phase2_owner.principal
    promo_only, _ = make_admin(engine, [(P.PROMOTIONAL_GRANT, "global")])
    with Session(engine) as s, s.begin():
        cash = grant(s, owner, data.actor.user_id, "cash_grant", 100000)
        promo = grant(s, owner, data.actor.user_id, "promotional_grant", 100000)
        zero = controls.adjust_wallet(
            s,
            owner,
            key="zero",
            data=controls.WalletAdjustmentInput(
                user_id=data.actor.user_id, action="zero_cash", reason="Synthetic"
            ),
        )
    from test_admin_sessions import issue_test_admin

    limited = issue_test_admin(engine).principal
    with Session(engine) as s, s.begin():
        with pytest.raises(PermissionDenied), s.begin_nested():
            reverse(s, limited, cash)
        with pytest.raises(PermissionDenied), s.begin_nested():
            reverse(s, promo_only.principal, cash)  # a cash credit needs wallet_admin.adjust
        with pytest.raises(LookupError), s.begin_nested():
            reverse(s, owner, zero)
        with pytest.raises(LookupError), s.begin_nested():
            reverse(s, owner, uuid4())
        reverse(s, promo_only.principal, promo)
        assert reversal_count(s) == 1


def test_concurrent_reversals_and_spending_have_one_winner(engine, data, phase2_owner):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        twice = grant(s, owner, data.actor.user_id, "cash_grant", 300000)
    barrier = Barrier(2)

    def run(_):
        barrier.wait()
        try:
            with Session(engine) as s, s.begin():
                reverse(s, owner, twice)
            return "reversed"
        except controls.ReversalRefused as error:
            return error.code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(run, range(2))) == ["already_reversed", "reversed"]

    with Session(engine) as s, s.begin():
        spent = grant(s, owner, data.actor.user_id, "cash_grant", 600000)
        order = make_order(s, data)

    def race(spend):
        barrier.wait()
        with Session(engine) as s, s.begin():
            if spend:
                fund(s, data, order.id)
                return True
            try:
                reverse(s, owner, spent)
            except controls.ReversalRefused as error:
                assert error.code == "insufficient_balance"
                return False
            return True

    with ThreadPoolExecutor(2) as pool:
        funded, reversed_ = pool.map(race, [True, False])
    assert funded
    with Session(engine) as s:
        cash = read_wallets(s, data.actor)[0]
        # Either the reversal won (funding then found no cash to hold) or the hold won (the
        # reversal was refused): the free balance never pays for both, nothing goes negative.
        if reversed_:
            assert (cash.posted_balance_rial, cash.held_amount_rial) == (0, 0)
        else:
            assert (cash.posted_balance_rial, cash.held_amount_rial) == (600000, 500001)
        assert cash.available_balance_rial >= 0


def test_reversal_api_contract(engine, data, phase2_owner, phase2_browser):
    with Session(engine) as s, s.begin():
        event = grant(s, phase2_owner.principal, data.actor.user_id, "cash_grant", 100000)
    url = f"/admin/customer-controls/wallet-adjustments/{event}/reverse"
    body = {"reason": "Wrong customer"}
    owner = as_admin(phase2_browser, phase2_owner)
    assert owner.post(url, json=body, headers={"Idempotency-Key": "k-1"}).status_code == 403
    assert (
        owner.post(url, json={"reason": ""}, headers={**CSRF, "Idempotency-Key": "k-1"}).status_code
        == 422
    )
    done = owner.post(url, json=body, headers={**CSRF, "Idempotency-Key": "k-1"})
    assert done.status_code == 200
    again = owner.post(url, json=body, headers={**CSRF, "Idempotency-Key": "k-1"})
    assert again.json() == done.json()
    second = owner.post(url, json=body, headers={**CSRF, "Idempotency-Key": "k-2"})
    assert second.status_code == 409 and second.json()["detail"] == "already_reversed"
    reader, _ = make_admin(engine, [(P.WALLET_ADMIN_READ, "global")])
    client = as_admin(phase2_browser, reader)
    assert (
        client.post(url, json=body, headers={**CSRF, "Idempotency-Key": "k-3"}).status_code == 403
    )
