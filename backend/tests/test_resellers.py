# ruff: noqa: F811
"""Owner decisions R1-R3 (reseller prices) and P1 (independent orders.read)."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from catalog_fixtures import publish_version as publish_mapped_version
from fastapi.testclient import TestClient
from gift_helpers import renewal_confirmation
from paid_fixtures import availability, create_order
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_admin_core import as_admin, key, make_admin
from test_auto_renew_alerts import attempt as auto_attempt
from test_auto_renew_alerts import auto_renew, enable, trigger
from test_orders_wallet import credit, data, make_order  # noqa: F401
from test_payments import setup  # noqa: F401
from test_promotions_controls import apply, discount
from test_refunds import deliver, wallet_order

from flexvpn import catalog, gifts, orders, reseller_pricing
from flexvpn.access import PermissionCode as P
from flexvpn.access import PermissionDenied
from flexvpn.admin_auth import ADMIN_COOKIE
from flexvpn.admin_directory import ManagementError
from flexvpn.models import (
    Admin,
    AdminAuditLog,
    JournalLine,
    OrderFunding,
    OrderResellerQuote,
    OrderSettlement,
    Reseller,
    ResellerPrice,
    RolePermission,
    ServiceOrder,
    WalletHold,
)
from flexvpn.payment_settlement import settle_wallet_order

pytestmark = pytest.mark.integration

LIST = 500_001
SPECIAL = 400_000


def owner_id(owner):
    return owner.principal.admin_id


def make_reseller(s, owner, user_id, *, active=True):
    row = s.get(Reseller, user_id, populate_existing=True)
    return reseller_pricing.set_reseller(
        s, owner_id(owner), user_id, active=active, expected_revision=row.revision if row else 0
    )


def price(s, owner, product_id, amount):
    version = catalog.resolve_current_version(s, product_id)
    current = reseller_pricing.current_price(s, version.id)
    return reseller_pricing.set_price(
        s,
        owner_id(owner),
        product_id,
        version_id=version.id,
        expected_revision=current.revision if current else 0,
        price_rial=amount,
    )


def order_for(s, buyer, product_id, **extra):
    return create_order(
        s,
        buyer,
        key=str(uuid4()),
        data=orders.OrderInput(product_id=product_id, beneficiary_user_id=buyer.user_id, **extra),
    )


@pytest.fixture
def reseller(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        make_reseller(s, phase2_owner, data.actor.user_id)
        price(s, phase2_owner, data.product_id, SPECIAL)


# ------------------------------------------------------------------ identity and quotes


def test_purchaser_eligibility_beneficiary_never_and_revocation(
    engine, data, phase2_owner, reseller
):
    with Session(engine) as s, s.begin():
        own = make_order(s, data)
        assert (own.service_amount_rial, own.price_policy) == (SPECIAL, "reseller_price")
        assert s.get(OrderResellerQuote, own.id).reseller_price_id is not None
        # Reseller gift purchase: purchaser is the reseller, beneficiary ordinary.
        gift = make_order(s, data, gift=True)
        assert gift.service_amount_rial == SPECIAL
        # Ordinary purchaser, reseller beneficiary: ordinary price.
        ordinary = make_order(s, data.__class__(**{**data.__dict__, "actor": data.recipient}))
        assert (ordinary.service_amount_rial, ordinary.price_policy) == (LIST, "catalog_version")
        to_reseller = gifts.create_gift_order(
            s,
            data.recipient,
            key=str(uuid4()),
            product_id=data.product_id,
            confirmation=gifts.ConfirmedGift(gifts.resolve_recipient(s, data.recipient, "111")),
        )
        assert s.get(ServiceOrder, to_reseller.order_id).service_amount_rial == LIST
        make_reseller(s, phase2_owner, data.actor.user_id, active=False)
        after = make_order(s, data)
        assert (after.service_amount_rial, after.price_policy) == (LIST, "catalog_version")
        # Revocation never rewrites the earlier quote or deletes eligibility history.
        assert s.get(ServiceOrder, own.id).selling_price_rial == SPECIAL
        assert s.get(Reseller, data.actor.user_id).revision == 2
        assert {a.action for a in s.scalars(select(AdminAuditLog))} >= {
            "reseller.changed",
            "reseller_price.set",
        }
        # Eligibility is not an Admin grant.
        assert s.scalar(select(func.count()).select_from(Reseller)) == 1
        make_reseller(s, phase2_owner, data.actor.user_id)
        assert make_order(s, data).service_amount_rial == SPECIAL


def test_database_rejects_reseller_quote_for_ordinary_purchaser(engine, data, reseller):
    with Session(engine) as s, s.begin():
        price_id = s.scalar(select(ResellerPrice.id).where(ResellerPrice.is_current))
        version = catalog.resolve_current_version(s, data.product_id)
        s.add(
            ServiceOrder(
                purchaser_user_id=data.recipient.user_id,
                beneficiary_user_id=data.recipient.user_id,
                kind="purchase",
                product_id=data.product_id,
                product_version_id=version.id,
                traffic_bytes=version.traffic_bytes,
                duration_days=version.duration_days,
                selling_price_rial=SPECIAL,
                cost_per_gb_rial=version.cost_per_gb_rials,
                service_amount_rial=SPECIAL,
                price_policy="reseller_price",
            )
        )
        with pytest.raises(DBAPIError, match="Quote must match"):
            s.flush()
    # Even for a real reseller, the cited revision must be current and match the order price.
    with Session(engine) as s, s.begin():
        order = make_order(s, data)
        assert s.get(OrderResellerQuote, order.id).reseller_price_id == price_id
        with pytest.raises(DBAPIError, match="immutable"):
            s.execute(delete(OrderResellerQuote).where(OrderResellerQuote.order_id == order.id))
    # A reseller-priced order without its quoted revision, or citing a wrong price, never commits.
    for cited in (None, SPECIAL - 1):
        with pytest.raises(DBAPIError, match="reseller"), Session(engine) as s, s.begin():
            version = catalog.resolve_current_version(s, data.product_id)
            row = ServiceOrder(
                purchaser_user_id=data.actor.user_id,
                beneficiary_user_id=data.actor.user_id,
                kind="purchase",
                product_id=data.product_id,
                product_version_id=version.id,
                traffic_bytes=version.traffic_bytes,
                duration_days=version.duration_days,
                selling_price_rial=cited or SPECIAL,
                cost_per_gb_rial=version.cost_per_gb_rials,
                service_amount_rial=cited or SPECIAL,
                price_policy="reseller_price",
            )
            s.add(row)
            s.flush()
            if cited:
                s.add(OrderResellerQuote(order_id=row.id, reseller_price_id=price_id))
                s.flush()


def test_independent_plans_missing_price_and_new_version_never_inherits(
    engine, data, phase2_owner, reseller
):
    with Session(engine) as s, s.begin():
        old_version = catalog.resolve_current_version(s, data.product_id).id
        product = s.get(catalog.Product, data.product_id)
        second = catalog.create_product(
            s, phase2_owner.principal, product.category_id, catalog.ProductInput(name="سه‌ماهه")
        )
        publish_mapped_version(
            s,
            phase2_owner.principal,
            second.id,
            catalog.VersionInput(
                duration_days=90,
                traffic_bytes=30_000_000_000,
                selling_price_rials=1_200_000,
                cost_per_gb_rials=15_000,
            ),
        )
        assert order_for(s, data.actor, second.id).service_amount_rial == 1_200_000
        price(s, phase2_owner, second.id, 900_000)
        assert order_for(s, data.actor, second.id).service_amount_rial == 900_000
        assert make_order(s, data).service_amount_rial == SPECIAL
        new = publish_mapped_version(
            s,
            phase2_owner.principal,
            data.product_id,
            catalog.VersionInput(
                duration_days=30,
                traffic_bytes=10_000_000_001,
                selling_price_rials=600_000,
                cost_per_gb_rials=15_000,
            ),
        )
        fresh = make_order(s, data)
        assert (fresh.product_version_id, fresh.service_amount_rial) == (new.id, 600_000)
        assert fresh.price_policy == "catalog_version"
        with pytest.raises(ManagementError, match="stale"):
            reseller_pricing.set_price(
                s,
                owner_id(phase2_owner),
                data.product_id,
                version_id=old_version,
                expected_revision=1,
                price_rial=100,
            )
        price(s, phase2_owner, data.product_id, 550_000)
        assert make_order(s, data).service_amount_rial == 550_000
        price(s, phase2_owner, data.product_id, None)
        cleared = make_order(s, data)
        assert (cleared.service_amount_rial, cleared.price_policy) == (600_000, "catalog_version")
        history = s.scalars(
            select(ResellerPrice.revision).where(ResellerPrice.product_version_id == new.id)
        )
        assert sorted(history) == [1, 2]


@pytest.mark.parametrize("amount", [0, -1, LIST + 1, 2**63, "100", 1.5, True])
def test_invalid_money_and_list_cap(engine, data, phase2_owner, amount):
    with Session(engine) as s, s.begin():
        with pytest.raises(ManagementError):
            price(s, phase2_owner, data.product_id, amount)


def test_stale_revision_duplicate_and_database_guards(engine, data, phase2_owner, reseller):
    with Session(engine) as s, s.begin():
        version = catalog.resolve_current_version(s, data.product_id)
        with pytest.raises(ManagementError, match="stale"):
            reseller_pricing.set_price(
                s,
                owner_id(phase2_owner),
                data.product_id,
                version_id=version.id,
                expected_revision=0,
                price_rial=300_000,
            )
        with pytest.raises(ManagementError, match="unavailable"):
            price(s, phase2_owner, data.product_id, SPECIAL)
        with pytest.raises(ManagementError, match="stale"):
            reseller_pricing.set_reseller(
                s, owner_id(phase2_owner), data.actor.user_id, active=False, expected_revision=0
            )
    for statement in (
        update(ResellerPrice).values(price_rial=1),
        delete(ResellerPrice),
        delete(Reseller),
        update(Reseller).values(active=False),
    ):
        with Session(engine) as s, s.begin(), pytest.raises(DBAPIError):
            s.execute(statement)


def test_price_change_never_reprices_existing_orders(engine, data, phase2_owner, reseller):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=2 * SPECIAL)
        paid = make_order(s, data)
        orders.reserve_funding(
            s,
            data.actor,
            paid.id,
            key=str(uuid4()),
            mode="cash",
            verification=availability(s, paid.id),
        )
        settle_wallet_order(
            s, data.actor, paid.id, key=str(uuid4()), verification=availability(s, paid.id)
        )
        reserved = make_order(s, data)
        orders.reserve_funding(
            s,
            data.actor,
            reserved.id,
            key=str(uuid4()),
            mode="cash",
            verification=availability(s, reserved.id),
        )
        retry_key = str(uuid4())
        pending = create_order(
            s,
            data.actor,
            key=retry_key,
            data=orders.OrderInput(
                product_id=data.product_id, beneficiary_user_id=data.actor.user_id
            ),
        )
        price(s, phase2_owner, data.product_id, 300_000)
        for order_id in (paid.id, reserved.id, pending.id):
            assert s.get(ServiceOrder, order_id, populate_existing=True).service_amount_rial == (
                SPECIAL
            )
        assert s.get(OrderFunding, reserved.id).cash_contribution_rial == SPECIAL
        assert (
            s.scalar(
                select(func.sum(WalletHold.amount_rial)).where(WalletHold.order_id == reserved.id)
            )
            == SPECIAL
        )
        entry = s.get(OrderSettlement, paid.id).journal_entry_id
        credits = s.scalars(
            select(JournalLine.amount_rials).where(
                JournalLine.entry_id == entry, JournalLine.side == "credit"
            )
        )
        assert sum(credits) == SPECIAL
        # Same idempotency key replays the same immutable quote, never a new price.
        replay = create_order(
            s,
            data.actor,
            key=retry_key,
            data=orders.OrderInput(
                product_id=data.product_id, beneficiary_user_id=data.actor.user_id
            ),
        )
        assert (replay.id, replay.service_amount_rial) == (pending.id, SPECIAL)
        assert make_order(s, data).service_amount_rial == 300_000


def test_concurrent_price_update_and_quote_are_consistent(engine, data, phase2_owner, reseller):
    barrier = Barrier(2)

    def quote_order():
        with Session(engine) as s, s.begin():
            barrier.wait()
            return make_order(s, data).id

    def change_price():
        with Session(engine) as s, s.begin():
            barrier.wait()
            price(s, phase2_owner, data.product_id, 350_000)

    with ThreadPoolExecutor(2) as pool:
        order_future = pool.submit(quote_order)
        price_future = pool.submit(change_price)
        order_id = order_future.result()
        price_future.result()
    with Session(engine) as s:
        order = s.get(ServiceOrder, order_id)
        cited = s.get(ResellerPrice, s.get(OrderResellerQuote, order_id).reseller_price_id)
        assert order.selling_price_rial == cited.price_rial in (SPECIAL, 350_000)


# ------------------------------------------------------------------ discount stacking


def test_discount_codes_never_stack_with_reseller_prices(engine, data, phase2_owner, reseller):
    with Session(engine) as s, s.begin():
        discount(s, phase2_owner)
        order = make_order(s, data)
        with pytest.raises(reseller_pricing.ResellerDiscountUnavailable):
            apply(s, data, order.id)
        assert s.get(ServiceOrder, order.id).discount_amount_rial == 0
        make_reseller(s, phase2_owner, data.actor.user_id, active=False)
        ordinary = make_order(s, data)
        apply(s, data, ordinary.id)
        assert s.get(ServiceOrder, ordinary.id).discount_amount_rial == LIST // 10
        # A revoked reseller's earlier reseller-priced order still refuses a code.
        with pytest.raises(reseller_pricing.ResellerDiscountUnavailable):
            apply(s, data, order.id)
    with Session(engine) as s, s.begin(), pytest.raises(DBAPIError):
        s.execute(
            update(ServiceOrder)
            .where(ServiceOrder.id == order.id)
            .values(discount_amount_rial=1, service_amount_rial=SPECIAL - 1)
        )


# ------------------------------------------------------------------ renewal, gifts, auto-renew


def test_renewal_and_gift_renewal_use_purchaser_price(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        own_sub = deliver(s, phase2_owner, data, wallet_order(s, data))
        make_reseller(s, phase2_owner, data.actor.user_id)
        price(s, phase2_owner, data.product_id, SPECIAL)
        renewal = order_for(
            s,
            data.actor,
            data.product_id,
            kind="renewal",
            target_subscription_id=own_sub.id,
        )
        assert (renewal.service_amount_rial, renewal.kind) == (SPECIAL, "renewal")
        # Gift renewal by the ordinary customer for the reseller's service: ordinary price.
        gift = gifts.create_gift_order(
            s,
            data.recipient,
            key=str(uuid4()),
            product_id=data.product_id,
            confirmation=renewal_confirmation(s, data.recipient, own_sub),
        )
        order = s.get(ServiceOrder, gift.order_id)
        assert (order.kind, order.service_amount_rial) == ("renewal", LIST)


def test_reseller_gift_renewal_for_other_customer(engine, data, phase2_owner):
    from test_gifts import delivered

    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        make_reseller(s, phase2_owner, data.actor.user_id)
        price(s, phase2_owner, data.product_id, SPECIAL)
        gift = gifts.create_gift_order(
            s,
            data.actor,
            key=str(uuid4()),
            product_id=data.product_id,
            confirmation=renewal_confirmation(s, data.actor, sub),
        )
        order = s.get(ServiceOrder, gift.order_id)
        assert (order.kind, order.beneficiary_user_id) == ("renewal", data.recipient.user_id)
        assert order.service_amount_rial == SPECIAL


def test_auto_renewal_creates_reseller_priced_order(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        sub = deliver(s, phase2_owner, data, wallet_order(s, data))
        make_reseller(s, phase2_owner, data.actor.user_id)
        price(s, phase2_owner, data.product_id, SPECIAL)
        enable(s, data, sub.id)
        trigger(s, sub.id)
        # Balance covers the reseller price but not the list price.
        credit(s, data, cash=SPECIAL)
        assert auto_renew.evaluate(s, sub.id).operational_state == "AWAITING_FULFILLMENT"
        order = s.get(ServiceOrder, auto_attempt(s, sub.id).order_id)
        assert (order.service_amount_rial, order.price_policy) == (SPECIAL, "reseller_price")
        assert s.get(OrderFunding, order.id).cash_contribution_rial == SPECIAL


# ------------------------------------------------------------------ Admin API and RBAC


@pytest.fixture
def browser(engine, phase2_owner, monkeypatch):
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        client.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
        yield client


def test_admin_reseller_workflow_and_preview(engine, data, phase2_owner, browser):
    found = browser.get("/admin/resellers/resolve", params={"telegram_id": 111}).json()
    assert (found["reseller_active"], found["revision"]) == (False, 0)
    user = found["user_id"]
    assert browser.get("/admin/resellers/resolve", params={"telegram_id": 999}).status_code == 404
    granted = browser.post(
        f"/admin/resellers/{user}", json={"active": True, "expected_revision": 0}, headers=key()
    )
    assert granted.status_code == 200 and granted.json()["reseller_active"] is True
    stale = browser.post(
        f"/admin/resellers/{user}", json={"active": False, "expected_revision": 0}, headers=key()
    )
    assert (stale.status_code, stale.json()["detail"]) == (409, "stale")
    plans = browser.get("/admin/reseller-prices").json()
    plan = plans["items"][0]
    assert (plan["list_price_rial"], plan["reseller"]) == (LIST, None)
    body = {"product_version_id": plan["version_id"], "expected_revision": 0, "price_rial": SPECIAL}
    headers = key()
    first = browser.post(f"/admin/reseller-prices/{plan['product_id']}", json=body, headers=headers)
    again = browser.post(f"/admin/reseller-prices/{plan['product_id']}", json=body, headers=headers)
    assert first.status_code == again.status_code == 200
    assert first.json()["id"] == again.json()["id"]
    above = browser.post(
        f"/admin/reseller-prices/{plan['product_id']}",
        json={**body, "expected_revision": 1, "price_rial": LIST + 1},
        headers=key(),
    )
    assert (above.status_code, above.json()["detail"]) == (409, "reseller_price_above_list")
    for bad in ({**body, "price_rial": "1"}, {**body, "price_rial": 0}, {**body, "extra": 1}):
        assert (
            browser.post(
                f"/admin/reseller-prices/{plan['product_id']}", json=bad, headers=key()
            ).status_code
            == 422
        )
    history = browser.get(f"/admin/reseller-prices/{plan['product_id']}").json()
    assert [h["price_rial"] for h in history] == [SPECIAL]
    with Session(engine) as s:
        before = s.scalar(select(func.count()).select_from(ServiceOrder))
    preview = browser.get(
        "/admin/resellers/preview", params={"user_id": user, "product_id": plan["product_id"]}
    ).json()
    assert (preview["price_rial"], preview["list_price_rial"], preview["policy"]) == (
        SPECIAL,
        LIST,
        "reseller_price",
    )
    ordinary = browser.get(
        "/admin/resellers/preview",
        params={"user_id": str(data.recipient.user_id), "product_id": plan["product_id"]},
    ).json()
    assert (ordinary["price_rial"], ordinary["policy"]) == (LIST, "catalog_version")
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ServiceOrder)) == before
        # A reseller never gains Admin authority.
        assert s.scalar(select(Admin.id).where(Admin.user_id == data.actor.user_id)) is None
    listed = browser.get("/admin/resellers", params={"status": "active"}).json()
    assert [r["telegram_id"] for r in listed["items"]] == [111]
    no_csrf = browser.post(
        f"/admin/resellers/{user}",
        json={"active": False, "expected_revision": 1},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert no_csrf.status_code in (401, 403)


def test_reseller_permissions_are_enforced_server_side(engine, data, phase2_owner, browser):
    viewer, _ = make_admin(engine, [(P.RESELLERS_READ, "global")])
    pricer, _ = make_admin(engine, [(P.PRICING_MANAGE, "global"), (P.CATALOG_MANAGE, "global")])
    user = str(data.actor.user_id)
    as_admin(browser, viewer)
    assert browser.get("/admin/resellers").status_code == 200
    assert (
        browser.post(
            f"/admin/resellers/{user}", json={"active": True, "expected_revision": 0}, headers=key()
        ).status_code
        == 403
    )
    as_admin(browser, pricer)
    assert browser.get("/admin/reseller-prices").status_code == 403
    assert (
        browser.post(
            f"/admin/resellers/{user}", json={"active": True, "expected_revision": 0}, headers=key()
        ).status_code
        == 403
    )
    with Session(engine) as s, s.begin(), pytest.raises(PermissionDenied):
        reseller_pricing.set_reseller(
            s, viewer.principal.admin_id, data.actor.user_id, active=True, expected_revision=0
        )
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Reseller)) == 0


def test_orders_read_is_independent_of_payment_review(engine, data, phase2_owner, browser):
    with Session(engine) as s, s.begin():
        order = make_order(s, data)
    reader, reader_role = make_admin(engine, [(P.ORDERS_READ, "global")])
    reviewer, _ = make_admin(engine, [(P.PAYMENT_REVIEW_READ, "global")])
    as_admin(browser, reader)
    assert browser.get("/admin/orders").json()["total"] == 1
    detail = browser.get(f"/admin/orders/{order.id}").json()
    assert detail["price_policy"] == "catalog_version"
    for path in (
        "/admin/payments/reviews",
        f"/admin/payments/reviews/{uuid4()}",
        "/admin/payments/sms",
        f"/admin/payments/sms/{uuid4()}/raw",
        f"/admin/payments/reviews/{uuid4()}/receipts/{uuid4()}",
        "/admin/finance/payments",
        "/admin/wallets",
        "/admin/payments/banks",
    ):
        assert browser.get(path).status_code in (403, 404), path
        assert browser.get(path).status_code != 200, path
    decision = browser.post(
        f"/admin/payments/reviews/{uuid4()}/decision",
        json={"action": "REJECT", "note": "x"},
        headers=key(),
    )
    assert decision.status_code in (403, 404, 422)
    adjust = browser.post(
        "/admin/customer-controls/wallet-adjustments",
        json={
            "user_id": str(data.actor.user_id),
            "action": "grant",
            "amount_rial": 10,
            "reason": "x",
        },
        headers=key(),
    )
    assert adjust.status_code in (403, 422)
    as_admin(browser, reviewer)
    assert browser.get("/admin/orders").status_code == 403
    assert browser.get(f"/admin/orders/{order.id}").status_code == 403
    assert browser.get("/admin/payments/reviews").status_code == 200
    # Revocation takes effect on the next request.
    with Session(engine) as s, s.begin():
        s.execute(delete(RolePermission).where(RolePermission.role_id == reader_role))
    as_admin(browser, reader)
    assert browser.get("/admin/orders").status_code == 403
    browser.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
    assert browser.get("/admin/orders").status_code == 200
