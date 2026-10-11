# ruff: noqa: F811
"""Flex OS read-only adapters: Mission Control/Pulse overview and Spotlight search."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from test_admin_core import as_admin, assign, customer, make_admin
from test_admin_finance import pending_review
from test_live_provisioning import Panel, prepared  # noqa: F401
from test_payments import data, setup  # noqa: F401
from test_test_offers import foundation  # noqa: F401

from flexvpn.access import PermissionCode as P
from flexvpn.admin_auth import ADMIN_COOKIE
from flexvpn.catalog import CategoryInput, ProductInput, create_category, create_product
from flexvpn.models import (
    AdminAuditLog,
    OutboxEvent,
    ProviderOperation,
    Subscription,
    TelegramIdentity,
)
from flexvpn.operations_api import COUNT_CAP

pytestmark = pytest.mark.integration


@pytest.fixture
def browser(engine, phase2_owner, monkeypatch, tmp_path):
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(tmp_path))
    app = create_app(probe=lambda: {"database": True, "schema": True, "redis": False})
    with TestClient(app, base_url="https://api.example.test") as client:
        client.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
        yield client


def signals(response) -> dict[str, dict]:
    assert response.status_code == 200, response.text
    return {item["key"]: item for item in response.json()["signals"]}


def audit_rows(engine) -> int:
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(AdminAuditLog)) or 0


def test_overview_requires_session_and_includes_only_permitted_sections(engine, browser):
    browser.cookies.clear()
    assert browser.get("/admin/operations/overview").status_code == 401
    assert browser.get("/admin/search", params={"q": "abc"}).status_code == 401

    # Fail closed like every /admin route: no relevant permission, no data.
    nobody, _ = make_admin(engine, [(P.AUDIT_READ, "global")])
    assert as_admin(browser, nobody).get("/admin/operations/overview").status_code == 403
    assert as_admin(browser, nobody).get("/admin/search", params={"q": "abc"}).status_code == 403
    catalog, _ = make_admin(engine, [(P.CATALOG_READ, "global")])
    assert as_admin(browser, catalog).get("/admin/operations/overview").status_code == 403
    providers, _ = make_admin(engine, [(P.PROVIDERS_READ, "global")])
    body = as_admin(browser, providers).get("/admin/operations/overview").json()
    assert [item["key"] for item in body["signals"]] == ["provider_operations_uncertain"]
    assert body["sms_devices"] is None and body["providers"] is not None and body["outbox"] is None
    # Readiness is the same public probe as /health/ready: booleans only, nothing secret.
    assert body["readiness"] == {"database": True, "schema": True, "redis": False}

    reviewer, _ = make_admin(engine, [(P.PAYMENT_REVIEW_READ, "global")])
    assert set(signals(as_admin(browser, reviewer).get("/admin/operations/overview"))) == {
        "payment_reviews_pending"
    }
    finance, _ = make_admin(
        engine,
        [(P.ORDERS_READ, "global"), (P.REFUNDS_READ, "global"), (P.SMS_READ, "global")],
    )
    view = as_admin(browser, finance).get("/admin/operations/overview")
    assert set(signals(view)) == {
        "refunds_pending_review",
        "refunds_payout_pending",
        "fulfillment_manual_review",
        "fulfillment_delayed",
        "sms_unprocessed",
    }
    assert view.json()["sms_devices"]["total"] == 0 and view.json()["outbox"] is None
    # Reads never write audit rows or other state.
    before = audit_rows(engine)
    as_admin(browser, finance).get("/admin/operations/overview")
    assert audit_rows(engine) == before


def test_pending_review_signal_is_authoritative(engine, setup, data, browser, monkeypatch):
    _, _, review = pending_review(engine, setup, data, monkeypatch)
    reviewer, _ = make_admin(engine, [(P.PAYMENT_REVIEW_READ, "global")])
    pending = signals(as_admin(browser, reviewer).get("/admin/operations/overview"))
    item = pending["payment_reviews_pending"]
    assert item["count"] == 1 and item["capped"] is False and item["oldest_at"] is not None
    # Search finds the review by its id for a reviewer; no amount/evidence is exposed.
    hits = as_admin(browser, reviewer).get("/admin/search", params={"q": str(review)}).json()
    assert hits["interpreted_as"] == "uuid"
    assert hits["hits"] == [
        {
            "kind": "payment_review",
            "id": str(review),
            "title": None,
            "subtitle": None,
            "status": "pending",
            "parent_id": None,
        }
    ]
    blind, _ = make_admin(engine, [(P.ORDERS_READ, "global")])
    assert (
        as_admin(browser, blind).get("/admin/search", params={"q": str(review)}).json()["hits"]
        == []
    )


def test_owner_only_outbox_counts_are_capped(engine, browser, phase2_owner):
    with Session(engine) as session, session.begin():
        session.add_all(
            OutboxEvent(
                event_type="test.event",
                aggregate_type="test",
                aggregate_id=uuid4(),
                payload={},
            )
            for _ in range(COUNT_CAP + 5)
        )
        session.add(
            OutboxEvent(
                event_type="test.event",
                aggregate_type="test",
                aggregate_id=uuid4(),
                payload={},
                status="failed",
                error_code="boom",
            )
        )
    owner = as_admin(browser, phase2_owner).get("/admin/operations/overview").json()
    assert owner["outbox"]["pending"]["count"] == COUNT_CAP
    assert owner["outbox"]["pending"]["capped"] is True
    assert owner["outbox"]["failed"]["count"] == 1 and owner["outbox"]["failed"]["capped"] is False
    everything_but_owner, _ = make_admin(engine, [(code, "global") for code in P])
    assert (
        as_admin(browser, everything_but_owner).get("/admin/operations/overview").json()["outbox"]
        is None
    )


def test_service_and_provider_signals_respect_customer_scope(
    engine, browser, phase2_owner, prepared
):
    _, op, _, user, _, _ = prepared
    with Session(engine) as session, session.begin():
        operation = session.get(ProviderOperation, op)
        subscription_id = operation.subscription_id
        session.execute(
            update(Subscription).where(Subscription.id == subscription_id).values(state="error")
        )
        for values in (
            {"status": "running", "started_at": func.now()},
            {"status": "uncertain", "evidence_ref": "test:uncertain"},
        ):
            session.execute(
                update(ProviderOperation).where(ProviderOperation.id == op).values(**values)
            )
    scoped, _ = make_admin(engine, [(P.SUBSCRIPTIONS_READ, "own"), (P.USERS_READ, "own")])
    view = signals(as_admin(browser, scoped).get("/admin/operations/overview"))
    assert view["services_error"]["count"] == 0 and "provider_operations_uncertain" not in view
    with Session(engine) as session:
        telegram_id = session.scalar(
            select(TelegramIdentity.telegram_id).where(TelegramIdentity.user_id == user)
        )
    assign(engine, user, scoped.principal.admin_id)
    view = signals(as_admin(browser, scoped).get("/admin/operations/overview"))
    assert view["services_error"]["count"] == 1
    owner = signals(as_admin(browser, phase2_owner).get("/admin/operations/overview"))
    assert owner["services_error"]["count"] == 1
    assert owner["provider_operations_uncertain"]["count"] == 1
    hit = as_admin(browser, scoped).get("/admin/search", params={"q": str(telegram_id)}).json()
    assert [(h["kind"], h["id"], h["status"]) for h in hit["hits"]] == [
        ("customer", str(user), None),
        ("service", str(subscription_id), "error"),
    ]


def test_customer_search_is_exact_scoped_and_permission_gated(engine, browser, phase2_owner):
    mine = customer(engine, 7_000_001, "Flex_Buyer")
    other = customer(engine, 7_000_002, "other_buyer")
    scoped, _ = make_admin(engine, [(P.USERS_READ, "own")])
    assign(engine, mine, scoped.principal.admin_id)
    owner = as_admin(browser, phase2_owner)

    by_id = owner.get("/admin/search", params={"q": "۷۰۰۰۰۰۲"}).json()
    assert by_id["interpreted_as"] == "telegram_id"
    assert [(h["kind"], h["id"]) for h in by_id["hits"]] == [("customer", str(other))]
    by_name = owner.get("/admin/search", params={"q": "@flex_buyer"}).json()
    assert by_name["interpreted_as"] == "username"
    assert [h["id"] for h in by_name["hits"] if h["kind"] == "customer"] == [str(mine)]
    # Exact match only: a prefix never enumerates customers.
    assert [h for h in owner.get("/admin/search", params={"q": "flex_bu"}).json()["hits"]] == []

    limited = as_admin(browser, scoped)
    assert limited.get("/admin/search", params={"q": "7000002"}).json()["hits"] == []
    assert limited.get("/admin/search", params={"q": str(other)}).json()["hits"] == []
    assert [
        h["id"] for h in limited.get("/admin/search", params={"q": str(mine)}).json()["hits"]
    ] == [str(mine)]
    blind, _ = make_admin(engine, [(P.CATALOG_READ, "global")])
    assert (
        as_admin(browser, blind).get("/admin/search", params={"q": "7000001"}).json()["hits"] == []
    )


def test_catalog_text_search_is_bounded_and_escapes_wildcards(engine, browser, phase2_owner):
    with Session(engine) as session, session.begin():
        category = create_category(session, phase2_owner.principal, CategoryInput(name="ویژه"))
        category_id = category.id
        for index in range(8):
            create_product(
                session,
                phase2_owner.principal,
                category.id,
                ProductInput(name=f"پلن طلایی {index}"),
            )
    owner = as_admin(browser, phase2_owner)
    found = owner.get("/admin/search", params={"q": "  طلایی  "}).json()
    assert found["query"] == "طلایی" and found["interpreted_as"] == "text"
    products = [h for h in found["hits"] if h["kind"] == "product"]
    assert len(products) == 5 and all(h["parent_id"] == str(category_id) for h in products)
    assert [h["kind"] for h in owner.get("/admin/search", params={"q": "ویژه"}).json()["hits"]] == [
        "category"
    ]
    assert owner.get("/admin/search", params={"q": "%%"}).json()["hits"] == []
    assert owner.get("/admin/search", params={"q": "__"}).json()["hits"] == []
    reader, _ = make_admin(engine, [(P.PRICING_READ, "global")])
    assert as_admin(browser, reader).get("/admin/search", params={"q": "طلایی"}).status_code == 403
    users, _ = make_admin(engine, [(P.USERS_READ, "global")])
    assert as_admin(browser, users).get("/admin/search", params={"q": "طلایی"}).json()["hits"] == []


def test_search_input_validation(browser):
    assert browser.get("/admin/search", params={"q": ""}).status_code == 422
    assert browser.get("/admin/search", params={"q": "x" * 65}).status_code == 422
    assert browser.get("/admin/search").status_code == 422
    # Out-of-range numbers are not Telegram IDs and never reach an integer comparison.
    assert browser.get("/admin/search", params={"q": "9" * 19}).json()["interpreted_as"] == "text"


def test_orders_fulfillment_filter_uses_stored_delivery_state(
    engine, setup, data, browser, monkeypatch
):
    from flexvpn.models import PaidFulfillment

    order, _, _ = pending_review(engine, setup, data, monkeypatch)
    reader, _ = make_admin(engine, [(P.ORDERS_READ, "global")])
    orders = as_admin(browser, reader)

    def ids(value: str) -> list[str]:
        response = orders.get("/admin/orders", params={"fulfillment": value})
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()["items"]]

    assert ids("manual_review") == [] and ids("delayed") == []
    listed = orders.get("/admin/orders").json()["items"]
    assert listed[0]["fulfillment_state"] is None
    with Session(engine) as session, session.begin():
        session.add(
            PaidFulfillment(order_id=order.id, state="manual_review", first_problem_at=func.now())
        )
    assert ids("manual_review") == [str(order.id)] and ids("delayed") == ids("pending") == []
    assert orders.get("/admin/orders").json()["items"][0]["fulfillment_state"] == "manual_review"
    with Session(engine) as session, session.begin():
        session.execute(
            update(PaidFulfillment)
            .where(PaidFulfillment.order_id == order.id)
            .values(state="pending")
        )
    # "delayed" = pending with a recorded problem, the same rule as the overview signal.
    assert ids("delayed") == ids("pending") == [str(order.id)] and ids("manual_review") == []
    assert ids("delivered") == []
    assert orders.get("/admin/orders", params={"fulfillment": "lost"}).status_code == 422
    reviewer, _ = make_admin(engine, [(P.PAYMENT_REVIEW_READ, "global")])
    assert (
        as_admin(browser, reviewer)
        .get("/admin/orders", params={"fulfillment": "delayed"})
        .status_code
        == 403
    )
