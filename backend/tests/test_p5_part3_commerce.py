# ruff: noqa: F811
"""8A/8C: from an empty catalog to the first sale through the real catalog/order/payment code.

C01 regression: a new product starts disabled and publishing a sellable version alone never
put it on sale; the shop then showed nothing. Activation is now an explicit Admin action
(state control, or the publish dialog's opt-in), and the Admin sees why a plan is missing.
"""

from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from catalog_fixtures import profile as catalog_profile
from paid_fixtures import availability
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session
from test_admin_core import CSRF, as_admin, make_admin
from test_orders_wallet import credit, data, make_order  # noqa: F401

from flexvpn import catalog, orders, subscriptions
from flexvpn.access import PermissionCode as P
from flexvpn.catalog import Availability
from flexvpn.models import (
    Product,
    ProductCategory,
    ProductProviderMapping,
    ProviderConnection,
    ProviderGroup,
    ProvisioningProfile,
    ServiceOrder,
    Subscription,
    SubscriptionTerm,
)
from flexvpn.payment_settlement import settle_wallet_order
from flexvpn.traffic_units import GIB

pytestmark = pytest.mark.integration
PRICE = 1_500_000  # rial


def _domain(engine, bootstrap_config):
    from flexvpn.telegram_bot.domain import BotDomain

    return BotDomain(engine, bootstrap_config)


def _fresh_plan(engine, owner, *, activate=False):
    with Session(engine) as s, s.begin():
        category = catalog.create_category(
            s, owner.principal, catalog.CategoryInput(name="پلن یک ماهه")
        )
        product = catalog.create_product(
            s, owner.principal, category.id, catalog.ProductInput(name="یک ماهه")
        )
        assert product.state == Availability.DISABLED  # C01: products start disabled
        version = catalog.publish_version(
            s,
            owner.principal,
            product.id,
            catalog.VersionInput(
                traffic_bytes=30 * GIB,
                duration_days=30,
                selling_price_rials=PRICE,
                cost_per_gb_rials=10_000,
                profile_id=catalog_profile(s).id,
                activate_product=activate,
            ),
        )
        return category.id, product.id, version.id


def _readiness(engine, owner, product_id):
    with Session(engine) as s:
        rows = catalog.product_readiness(s, owner.principal)
    return next(row for row in rows if row["product_id"] == product_id)


def test_first_sale_from_an_empty_catalog(engine, data, phase2_owner, bootstrap_config):
    domain = _domain(engine, bootstrap_config)
    category_id, product_id, version_id = _fresh_plan(engine, phase2_owner)
    # The owner's screenshot: category "available", product "disabled", shop empty.
    assert category_id not in {c.id for c in domain.categories(data.actor)}
    row = _readiness(engine, phase2_owner, product_id)
    assert (row["sellable"], row["reasons"]) == (False, ["product_disabled"])
    with Session(engine) as s, s.begin():
        catalog.set_product_state(
            s,
            phase2_owner.principal,
            product_id,
            Availability.AVAILABLE,
            expected=Availability.DISABLED,
        )
    # Visible immediately, without a bot restart, with exact binary bytes.
    assert category_id in {c.id for c in domain.categories(data.actor)}
    plans = domain.plans(data.actor, category_id)
    assert [(p.id, p.traffic_bytes, p.price_rial) for p in plans] == [
        (product_id, 32_212_254_720, PRICE)
    ]
    assert _readiness(engine, phase2_owner, product_id)["sellable"] is True
    buyer = replace(data, product_id=product_id, version_id=version_id)
    with Session(engine) as s, s.begin():
        credit(s, buyer, cash=PRICE)
        order = make_order(s, buyer)
        orders.reserve_funding(
            s,
            buyer.actor,
            order.id,
            key=str(uuid4()),
            mode="cash",
            verification=availability(s, order.id),
        )
        settle_wallet_order(
            s, buyer.actor, order.id, key=str(uuid4()), verification=availability(s, order.id)
        )
        sub = subscriptions.prepare_paid_subscription(
            s, user_id=buyer.actor.user_id, product_id=product_id, source_ref=order.id
        )
        # A replayed fulfillment request is refused (fail closed), never a second service.
        with pytest.raises(ValueError, match="already used"), s.begin_nested():
            subscriptions.prepare_paid_subscription(
                s, user_id=buyer.actor.user_id, product_id=product_id, source_ref=order.id
            )
        row = s.get(ServiceOrder, order.id, populate_existing=True)
        term_bytes = s.scalar(
            select(SubscriptionTerm.traffic_bytes).where(SubscriptionTerm.source_ref == order.id)
        )
        services = s.scalar(
            select(func.count())
            .select_from(SubscriptionTerm)
            .where(SubscriptionTerm.source_ref == order.id)
        )
        assert row.status == "paid" and row.traffic_unit_bytes == GIB
        assert sub.id and services == 1
    assert term_bytes == 32_212_254_720


def test_publishing_never_silently_reenables_a_deliberately_disabled_plan(
    engine, phase2_owner, bootstrap_config, data
):
    _, product_id, _ = _fresh_plan(engine, phase2_owner, activate=True)
    with Session(engine) as s:
        assert s.get(Product, product_id).state == Availability.AVAILABLE  # explicit opt-in
    with Session(engine) as s, s.begin():
        catalog.set_product_state(s, phase2_owner.principal, product_id, Availability.DISABLED)
        catalog.publish_version(
            s,
            phase2_owner.principal,
            product_id,
            catalog.VersionInput(
                traffic_bytes=60 * GIB,
                duration_days=30,
                selling_price_rials=PRICE * 2,
                cost_per_gb_rials=10_000,
                profile_id=catalog_profile(s).id,
            ),
        )
    with Session(engine) as s:
        assert s.get(Product, product_id).state == Availability.DISABLED
    # An opt-in on a disabled (not sellable) publication is refused, not half-applied.
    with Session(engine) as s, s.begin(), pytest.raises(ValueError):
        catalog.publish_version(
            s,
            phase2_owner.principal,
            product_id,
            catalog.VersionInput(
                traffic_bytes=GIB,
                duration_days=1,
                selling_price_rials=1,
                cost_per_gb_rials=0,
                availability=Availability.DISABLED,
                activate_product=True,
            ),
        )


BREAKS = {
    "category_disabled": lambda s, ids: s.execute(
        update(ProductCategory)
        .where(ProductCategory.id == ids["category"])
        .values(state="disabled")
    ),
    "no_mapping": lambda s, ids: s.execute(
        update(ProductProviderMapping)
        .where(ProductProviderMapping.product_version_id == ids["version"])
        .values(enabled=False)
    ),
    "profile_disabled": lambda s, ids: s.execute(update(ProvisioningProfile).values(enabled=False)),
    "group_disabled": lambda s, ids: s.execute(update(ProviderGroup).values(enabled=False)),
    "group_unverified": lambda s, ids: s.execute(update(ProviderGroup).values(verified_at=None)),
    "group_origin_mismatch": lambda s, ids: s.execute(
        update(ProviderGroup).values(verified_origin="https://old-panel.example.test")
    ),
    "connection_disabled": lambda s, ids: s.execute(
        update(ProviderConnection).values(enabled=False)
    ),
}


@pytest.mark.parametrize("reason", list(BREAKS))
def test_each_missing_prerequisite_is_explained_and_hides_the_plan(
    engine, phase2_owner, bootstrap_config, data, reason
):
    category_id, product_id, version_id = _fresh_plan(engine, phase2_owner, activate=True)
    domain = _domain(engine, bootstrap_config)
    assert category_id in {c.id for c in domain.categories(data.actor)}
    with Session(engine) as s, s.begin():
        # Direct writes stand in for the corresponding Admin actions; triggers that protect
        # history are untouched by these mutable configuration columns.
        BREAKS[reason](s, {"category": category_id, "version": version_id})
    row = _readiness(engine, phase2_owner, product_id)
    assert row["sellable"] is False and reason in row["reasons"]
    assert category_id not in {c.id for c in domain.categories(data.actor)}
    with Session(engine) as s:
        assert catalog.resolve_current_version(s, product_id) is None  # checkout refuses too


def test_readiness_never_disagrees_with_the_shop_and_reports_stock_at_checkout(
    engine, phase2_owner, data
):
    _, product_id, _ = _fresh_plan(engine, phase2_owner, activate=True)
    with Session(engine) as s, s.begin():
        s.execute(
            text(
                "INSERT INTO product_inventory (product_id, enabled, available) "
                "VALUES (:id, true, 0)"
            ),
            {"id": product_id},
        )
    with Session(engine) as s:
        rows = catalog.product_readiness(s, phase2_owner.principal)
        for row in rows:
            assert row["sellable"] == (row["reasons"] == [])
            assert row["sellable"] == (
                catalog.resolve_current_version(s, row["product_id"]) is not None
            )
    row = next(item for item in rows if item["product_id"] == product_id)
    # Sold out is a checkout-stage note, never misreported as the reason for an empty shop.
    assert row["sellable"] is True and "sold_out_at_checkout" in row["notes"]


def test_product_state_api_rbac_stale_submit_and_permanent_archive(
    engine, phase2_owner, phase2_browser
):
    _, product_id, _ = _fresh_plan(engine, phase2_owner)
    path = f"/admin/catalog/products/{product_id}/state"
    stale = phase2_browser.post(
        path, headers=CSRF, json={"state": "available", "expected_state": "available"}
    )
    assert stale.status_code == 409
    done = phase2_browser.post(
        path, headers=CSRF, json={"state": "available", "expected_state": "disabled"}
    )
    assert done.status_code == 200 and done.json()["state"] == "available"
    # The same click submitted twice: the second sees a changed state and does nothing.
    assert (
        phase2_browser.post(
            path, headers=CSRF, json={"state": "available", "expected_state": "disabled"}
        ).status_code
        == 409
    )
    reader, _ = make_admin(engine, [(P.CATALOG_READ, "global")])
    as_admin(phase2_browser, reader)
    assert phase2_browser.get("/admin/catalog/readiness").status_code == 200
    assert phase2_browser.post(path, headers=CSRF, json={"state": "disabled"}).status_code == 403
    as_admin(phase2_browser, phase2_owner)
    assert phase2_browser.post(path, headers=CSRF, json={"state": "archived"}).status_code == 200
    revived = phase2_browser.post(path, headers=CSRF, json={"state": "available"})
    assert revived.status_code == 409  # archival is permanent
    with Session(engine) as s:
        assert s.get(Product, product_id).state == Availability.ARCHIVED


def test_manual_free_options_follow_the_same_activation(engine, phase2_owner, phase2_browser):
    _, product_id, _ = _fresh_plan(engine, phase2_owner)
    options = phase2_browser.get("/admin/manual-service/options").json()
    assert product_id not in {option["product_id"] for option in options}
    with Session(engine) as s, s.begin():
        catalog.set_product_state(s, phase2_owner.principal, product_id, Availability.AVAILABLE)
    options = phase2_browser.get("/admin/manual-service/options").json()
    assert str(product_id) in {str(option["product_id"]) for option in options}
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Subscription)) == 0  # read-only
    assert datetime.now(UTC)
