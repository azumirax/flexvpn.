# ruff: noqa: F811
"""Phase 5-B1: scoped service management and the manual Admin creation pipeline."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from catalog_fixtures import publish_version
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_admin_core import CSRF, as_admin, key, make_admin
from test_live_provisioning import Panel, prepared  # noqa: F401
from test_test_offers import foundation  # noqa: F401

from flexvpn import inventory
from flexvpn import provisioning as p
from flexvpn.access import PermissionCode as P
from flexvpn.catalog import (
    CategoryInput,
    ProductInput,
    VersionInput,
    create_category,
    create_product,
)
from flexvpn.models import (
    AdminAuditLog,
    JournalEntry,
    ManualService,
    ProductInventory,
    ServiceOrder,
    Subscription,
    WalletHold,
)

pytestmark = pytest.mark.integration


def plan(engine, owner, *, stock: int | None) -> object:
    with Session(engine) as s, s.begin():
        category = create_category(s, owner.principal, CategoryInput(name="Regular"))
        product = create_product(s, owner.principal, category.id, ProductInput(name="Day based"))
        publish_version(
            s,
            owner.principal,
            product.id,
            VersionInput(
                duration_days=30,
                traffic_bytes=1_000_000,
                selling_price_rials=10_000,
                cost_per_gb_rials=100,
            ),
        )
        if stock is not None:
            inventory.configure(
                s,
                owner.principal,
                product.id,
                key="stock",
                data=inventory.InventoryInput(enabled=True, add_units=stock),
            )
        return product.id


def test_manual_creation_service_views_and_zero_wallet(
    engine, phase2_owner, phase2_browser: TestClient, prepared
) -> None:
    panel, _, _, user, profile, _ = prepared
    product = plan(engine, phase2_owner, stock=1)
    scoped, _ = make_admin(
        engine,
        [
            (P.SUBSCRIPTIONS_MANAGE, "global"),
            (P.SUBSCRIPTIONS_READ, "global"),
            (P.USERS_READ, "global"),
        ],
    )
    # A legacy OWN grant on customer services reaches no customer (no admin assignment).
    other, _ = make_admin(engine, [(P.SUBSCRIPTIONS_MANAGE, "own"), (P.SUBSCRIPTIONS_READ, "own")])
    body = {
        "user_id": str(user),
        "product_id": str(product),
        "profile_id": str(profile),
        "reason": "compensation",
    }
    client = as_admin(phase2_browser, scoped)
    options = client.get("/admin/manual-service/options").json()
    assert [
        (o["product_id"], o["profile_id"], o["stock_limited"], o["stock_available"])
        for o in options
    ] == [(str(product), str(profile), True, 1)]
    one = key()
    created = client.post("/admin/subscriptions/manual", json=body, headers=one)
    assert created.status_code == 201 and created.json()["state"] == "provisioning"
    sid = created.json()["id"]
    assert client.post("/admin/subscriptions/manual", json=body, headers=one).json()["id"] == sid
    sold_out = client.post("/admin/subscriptions/manual", json=body, headers=key())
    assert sold_out.status_code == 409
    with Session(engine) as s:
        stock = s.get(ProductInventory, product)
        assert (stock.available, stock.reserved, stock.consumed) == (0, 1, 0)
        for model in (JournalEntry, ServiceOrder, WalletHold):
            assert s.scalar(select(func.count()).select_from(model)) == 0
        assert s.scalar(select(func.count()).select_from(ManualService)) == 1
        assert (
            s.scalar(
                select(func.count())
                .select_from(AdminAuditLog)
                .where(
                    AdminAuditLog.action == "subscription.manual_created",
                    AdminAuditLog.actor_admin_id == scoped.principal.admin_id,
                )
            )
            == 1
        )
        owner_of = s.get(Subscription, sid).user_id
    assert str(owner_of) == str(user)  # ownership stays with the customer, not the Admin
    # Service views: the Admin sees it; a legacy OWN-only Admin does not.
    listing = client.get("/admin/services", params={"user_id": str(user), "kind": "paid"}).json()
    assert listing["total"] == 1
    item = listing["items"][0]
    assert (
        item["plan_name"],
        item["kind"],
        item["state"],
        item["traffic_bytes"],
        item["pending_operation"],
    ) == ("Day based", "paid", "provisioning", 1_000_000, "provision")
    detail = client.get(f"/admin/services/{sid}").json()
    assert detail["can_disable"] is False and detail["duration_days"] == 30
    # The same history the customer sees in the bot (owner decision 2026-12-02).
    assert [item["kind"] for item in detail["history"]] == ["created"]
    assert detail["history"][0]["label"] == "ثبت سرویس"
    assert "provider_account_id" not in detail and "subscription_url" not in str(detail)
    blind = as_admin(phase2_browser, other)
    assert blind.get(f"/admin/services/{sid}").status_code == 403
    assert blind.get("/admin/services").status_code == 403
    assert (
        blind.post(
            f"/admin/subscriptions/{sid}/disable-intent",
            json={"business_key": str(uuid4())},
            headers=CSRF,
        ).status_code
        == 403
    )
    # After the provider confirms, the service is On Hold and the one finite unit is consumed.
    with Session(engine) as s:
        op = s.scalar(
            select(p.ProviderOperation.id).where(p.ProviderOperation.subscription_id == sid)
        )
    asyncio.run(p.execute_operation(engine, op, panel.factory))
    client = as_admin(phase2_browser, scoped)
    detail = client.get(f"/admin/services/{sid}").json()
    assert detail["state"] == "on_hold" and detail["activation_at"] is None
    assert detail["can_disable"] is True and detail["pending_operation"] is None
    with Session(engine) as s:
        stock = s.get(ProductInventory, product)
        assert (stock.available, stock.reserved, stock.consumed) == (0, 0, 1)
    disable = client.post(
        f"/admin/subscriptions/{sid}/disable-intent",
        json={"business_key": str(uuid4())},
        headers=CSRF,
    )
    assert disable.status_code == 201
    assert client.get(f"/admin/services/{sid}").json()["pending_operation"] == "disable"


def test_unlimited_plan_and_concurrent_same_key_creation(
    engine, phase2_owner, phase2_browser: TestClient, prepared
) -> None:
    _, _, _, user, profile, _ = prepared
    product = plan(engine, phase2_owner, stock=None)
    owner = as_admin(phase2_browser, phase2_owner)
    body = {
        "user_id": str(user),
        "product_id": str(product),
        "profile_id": str(profile),
        "reason": "gift",
    }
    headers = key()

    def attempt(_):
        r = owner.post("/admin/subscriptions/manual", json=body, headers=headers)
        return r.status_code, r.json().get("id")

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, range(2)))
    assert {status for status, _ in results} <= {201, 409}
    assert any(status == 201 for status, _ in results)
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ManualService)) == 1
        stock = s.get(ProductInventory, product)
        assert stock is None or (stock.available, stock.reserved, stock.consumed) == (0, 0, 0)
    # A wrong Profile for the plan is rejected before anything is created.
    bad = {**body, "profile_id": str(uuid4())}
    assert owner.post("/admin/subscriptions/manual", json=bad, headers=key()).status_code == 409
