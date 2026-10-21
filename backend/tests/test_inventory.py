# ruff: noqa: F811
from uuid import uuid4

import pytest
from catalog_fixtures import publish_version as publish_mapped_version
from paid_fixtures import availability, create_order
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_auto_renew_alerts import active, enable, race, trigger  # noqa: F401
from test_gifts import confirm
from test_orders_wallet import credit, data, make_order  # noqa: F401
from test_payments import setup, submit  # noqa: F401

from flexvpn import auto_renew, catalog, inventory, orders, payments, refunds
from flexvpn.models import (
    InventoryEvent,
    InventoryReservation,
    OrderSettlement,
    ProductInventory,
    ServiceOrder,
)
from flexvpn.payment_settlement import settle_wallet_order


def configure(s, owner, data, *, enabled=True, units=1, count_renewals=False):
    return inventory.configure(
        s,
        owner.principal,
        data.product_id,
        key=str(uuid4()),
        data=inventory.InventoryInput(
            enabled=enabled, add_units=units, count_renewals=count_renewals
        ),
    )


def sale(s, data, *, kind="purchase", sub=None, settle=True):
    if kind == "gift":
        oid = confirm(s, data).order_id
    elif kind == "renewal":
        oid = create_order(
            s,
            data.actor,
            key=str(uuid4()),
            data=orders.OrderInput(
                product_id=data.product_id,
                beneficiary_user_id=data.actor.user_id,
                kind="renewal",
                target_subscription_id=sub,
            ),
        ).id
    else:
        oid = make_order(s, data).id
    orders.reserve_funding(
        s, data.actor, oid, key=str(uuid4()), mode="cash", verification=availability(s, oid)
    )
    if settle:
        settle_wallet_order(s, data.actor, oid, key=str(uuid4()), verification=availability(s, oid))
    return oid


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("kind", ["purchase", "gift", "renewal"])
@pytest.mark.parametrize("counted", [False, True])
def test_counting_and_idempotent_consumption(
    engine, data, active, phase2_owner, enabled, kind, counted
):
    with Session(engine) as s, s.begin():
        configure(s, phase2_owner, data, enabled=enabled, count_renewals=counted)
        credit(s, data, cash=500001)
        oid = sale(s, data, kind=kind, sub=active)
        settle_wallet_order(s, data.actor, oid, key="again", verification=availability(s, oid))
        row = s.get(ProductInventory, data.product_id)
        units = int(enabled and (kind != "renewal" or counted))
        assert (row.available, row.reserved, row.consumed) == (1 - units, 0, units)
        assert s.get(InventoryReservation, oid).state == "consumed"


def test_drafts_dont_reserve_cancel_releases_and_disable_preserves_history(
    engine, data, phase2_owner
):
    with Session(engine) as s, s.begin():
        configure(s, phase2_owner, data)
        credit(s, data, cash=500001)
        draft = make_order(s, data)
        assert s.get(ProductInventory, data.product_id).available == 1
        assert s.get(InventoryReservation, draft.id) is None
        orders.reserve_funding(
            s, data.actor, draft.id, key="fund", mode="cash", verification=availability(s, draft.id)
        )
        configure(s, phase2_owner, data, enabled=False, units=0)
        row = s.get(ProductInventory, data.product_id)
        assert (row.enabled, row.available, row.reserved) == (False, 0, 1)
        orders.close_order(s, data.actor, draft.id, key="cancel")
        assert (row.available, row.reserved) == (1, 0)
        assert s.scalar(select(func.count()).select_from(InventoryEvent)) == 4


def test_zero_stock_no_money_loss_restock_and_version_independence(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        configure(s, phase2_owner, data, units=0)
        credit(s, data, cash=500001)
        draft = make_order(s, data)
        with pytest.raises(inventory.SoldOut):
            orders.reserve_funding(
                s,
                data.actor,
                draft.id,
                key="fund",
                mode="cash",
                verification=availability(s, draft.id),
            )
        assert s.get(ServiceOrder, draft.id).status == "pending"
        configure(s, phase2_owner, data, units=3)
        publish_mapped_version(
            s,
            phase2_owner.principal,
            data.product_id,
            catalog.VersionInput(
                traffic_bytes=20_000_000_000,
                duration_days=31,
                selling_price_rials=700001,
                cost_per_gb_rials=0,
            ),
        )
        assert s.get(ProductInventory, data.product_id).available == 3
        orders.reserve_funding(
            s, data.actor, draft.id, key="fund", mode="cash", verification=availability(s, draft.id)
        )
        settle_wallet_order(
            s, data.actor, draft.id, key="settle", verification=availability(s, draft.id)
        )
        refunds.request_refund(
            s, phase2_owner.principal, draft.id, key="refund", category="SERVICE_NOT_DELIVERED"
        )
        assert s.get(ProductInventory, data.product_id).available == 2
        assert s.get(ProductInventory, data.product_id).consumed == 1


@pytest.mark.parametrize("opponent", ["purchase", "gift", "renewal", "auto", "bank"])
def test_final_unit_races(engine, data, active, phase2_owner, opponent):
    with Session(engine) as s, s.begin():
        configure(s, phase2_owner, data, count_renewals=True)
        credit(s, data, cash=2_000_004)
        enable(s, data, active)
        trigger(s, active)

    def other(s):
        if opponent == "auto":
            auto_renew.evaluate(s, active)
        elif opponent == "bank":
            oid = make_order(s, data).id
            orders.reserve_funding(
                s,
                data.actor,
                oid,
                key="bank",
                mode="cash",
                use_wallet=False,
                verification=availability(s, oid),
            )
        else:
            sale(s, data, kind=opponent, sub=active)

    race(engine, [lambda s: sale(s, data), other])
    with Session(engine) as s:
        row = s.get(ProductInventory, data.product_id)
        assert row.available == 0 and row.reserved + row.consumed == 1
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) <= 2


@pytest.mark.parametrize("action", ["restock", "disable"])
def test_stock_management_race(engine, data, phase2_owner, action):
    with Session(engine) as s, s.begin():
        configure(s, phase2_owner, data)
        credit(s, data, cash=500001)
    race(
        engine,
        [
            lambda s: sale(s, data),
            lambda s: configure(
                s, phase2_owner, data, enabled=action == "restock", units=int(action == "restock")
            ),
        ],
    )
    with Session(engine) as s:
        row = s.get(ProductInventory, data.product_id)
        assert row.available + row.reserved + row.consumed == (2 if action == "restock" else 1)


def test_history_and_counter_guards(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        configure(s, phase2_owner, data)
    with pytest.raises(DBAPIError):
        with engine.begin() as conn:
            conn.execute(text("UPDATE inventory_events SET added=999"))
    with pytest.raises(DBAPIError):
        with engine.begin() as conn:
            conn.execute(text("UPDATE product_inventory SET available=999"))


@pytest.mark.parametrize("counted", [False, True])
def test_gift_renewal_counting(engine, data, phase2_owner, counted):
    from gift_helpers import renewal_confirmation
    from test_gifts import delivered

    from flexvpn import gifts

    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        configure(s, phase2_owner, data, count_renewals=counted)
        credit(s, data, cash=500001)
        gift = gifts.create_gift_order(
            s,
            data.actor,
            key="gift-renew",
            product_id=data.product_id,
            confirmation=renewal_confirmation(s, data.actor, sub),
        )
        orders.reserve_funding(
            s,
            data.actor,
            gift.order_id,
            key="fund",
            mode="cash",
            verification=availability(s, gift.order_id),
        )
        settle_wallet_order(
            s, data.actor, gift.order_id, key="settle", verification=availability(s, gift.order_id)
        )
        row = s.get(ProductInventory, data.product_id)
        assert (
            (row.available, row.consumed) == (0, 1)
            if counted
            else (row.available, row.consumed) == (1, 0)
        )


@pytest.mark.parametrize("resolution", ["ACCEPT", "REJECT", "CASH_CREDIT"])
def test_payment_resolution_consumes_or_releases_stock(
    engine, data, setup, phase2_owner, resolution
):
    from flexvpn.models import PaymentAttempt, PaymentReview
    from flexvpn.payment_matching import reevaluate_attempt
    from flexvpn.payment_review import DecisionInput, decide_review

    with Session(engine) as s, s.begin():
        configure(s, phase2_owner, data)
        oid = sale(s, data, settle=False)
        payment = payments.create_attempt(
            s, data.actor, oid, key="bank", verification=availability(s, oid)
        )
    submit(engine, setup, data, payment)
    with Session(engine) as s, s.begin():
        aid = s.scalar(select(PaymentAttempt.id).where(PaymentAttempt.order_id == oid))
        reevaluate_attempt(s, aid)
        review = s.scalar(select(PaymentReview).where(PaymentReview.attempt_id == aid))
        fields = (
            {"actual_amount_rial": payment.expected_amount_rial}
            if resolution == "ACCEPT"
            else {"actual_amount_toman": 50000}
            if resolution == "CASH_CREDIT"
            else {}
        )
        decide_review(
            s,
            phase2_owner.principal,
            review.id,
            key="resolve",
            data=DecisionInput(action=resolution, note="synthetic bank verification", **fields),
        )
        row = s.get(ProductInventory, data.product_id)
        assert row.reserved == 0
        assert (row.available, row.consumed) == ((0, 1) if resolution == "ACCEPT" else (1, 0))


def test_expiry_releases_and_late_acceptance_cannot_oversell(engine, data, setup, phase2_owner):
    from test_payments import expired

    from flexvpn.models import PaymentAttempt, PaymentReview
    from flexvpn.payment_matching import reevaluate_attempt
    from flexvpn.payment_review import DecisionInput, decide_review

    with Session(engine) as s, s.begin():
        configure(s, phase2_owner, data)
    order, payment = expired(engine, data, phase2_owner)
    with Session(engine) as s, s.begin():
        assert s.get(ProductInventory, data.product_id).available == 1
        payments.create_late_claim(s, data.actor, payment.public_token, key="late")
        credit(s, data, cash=500001)
        sale(s, data)
    submit(engine, setup, data, payment, kind="late")
    with Session(engine) as s, s.begin():
        aid = s.scalar(select(PaymentAttempt.id).where(PaymentAttempt.order_id == order.id))
        reevaluate_attempt(s, aid)
        review = s.scalar(select(PaymentReview).where(PaymentReview.attempt_id == aid))
        with pytest.raises(inventory.SoldOut):
            decide_review(
                s,
                phase2_owner.principal,
                review.id,
                key="accept",
                data=DecisionInput(
                    action="ACCEPT",
                    note="verified late bank transfer",
                    actual_amount_rial=payment.expected_amount_rial,
                ),
            )
        assert review.decision is None
        assert s.get(ServiceOrder, order.id).status == "reserved"
        configure(s, phase2_owner, data)
        decide_review(
            s,
            phase2_owner.principal,
            review.id,
            key="accept",
            data=DecisionInput(
                action="ACCEPT",
                note="verified late bank transfer",
                actual_amount_rial=payment.expected_amount_rial,
            ),
        )
        assert s.get(ProductInventory, data.product_id).consumed == 2


def test_audited_stock_correction_only_removes_free_units(engine, data, phase2_owner):
    from pydantic import ValidationError

    from flexvpn.admin_directory import ManagementError

    def correct(s, **units):
        return inventory.configure(
            s,
            phase2_owner.principal,
            data.product_id,
            key=str(uuid4()),
            data=inventory.InventoryInput(enabled=True, **units),
        )

    with Session(engine) as s, s.begin():
        configure(s, phase2_owner, data, units=5)
        credit(s, data, cash=500001)
        sale(s, data, settle=False)  # holds one unit
        with pytest.raises(ManagementError, match="remove_exceeds_available"), s.begin_nested():
            correct(s, remove_units=5)
        correct(s, remove_units=4)
        row = s.get(ProductInventory, data.product_id)
        assert (row.available, row.reserved, row.consumed) == (0, 1, 0)
        latest = s.scalar(
            select(InventoryEvent).order_by(InventoryEvent.created_at.desc()).limit(1)
        )
        assert latest.kind == "configured" and latest.added == -4
    # The deferred stock-history trigger accepted the commit: totals still agree.
    with pytest.raises(ValidationError):
        inventory.InventoryInput(enabled=True, add_units=1, remove_units=1)
