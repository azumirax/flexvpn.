# ruff: noqa: F811
"""Phase 5-B2A: Admin commerce/finance adapters over the existing payment and finance domains."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_admin_core import as_admin, customer, key, make_admin
from test_payments import attempt, data, setup, submit  # noqa: F401
from test_sms_settlement import KEY, body, deliver, new_attempt, sms_setup  # noqa: F401

from flexvpn.access import PermissionCode as P
from flexvpn.admin_auth import ADMIN_COOKIE
from flexvpn.models import (
    AcceptedPayment,
    Admin,
    AdminSession,
    BankDestination,
    IdempotencyRecord,
    JournalEntry,
    OrderSettlement,
    PaymentAttempt,
    PaymentReview,
    ServiceOrder,
    SmsDevice,
    WalletHold,
)
from flexvpn.payment_matching import reevaluate_attempt

pytestmark = pytest.mark.integration


@pytest.fixture
def client(engine, setup, phase2_owner, monkeypatch):
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(setup.files.storage.root))
    with TestClient(create_app(), base_url="https://api.example.test") as browser:
        browser.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
        yield browser


def pending_review(engine, setup, data, monkeypatch):
    order, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view, key=str(uuid4()))
    with Session(engine) as session, session.begin():
        attempt_id = session.scalar(
            select(PaymentAttempt.id).where(PaymentAttempt.public_token == view.public_token)
        )
        reevaluate_attempt(session, attempt_id)
        review = session.scalar(
            select(PaymentReview.id).where(PaymentReview.attempt_id == attempt_id)
        )
    return order, view, review


def count(engine, model):
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(model))


def test_order_and_review_views_follow_authoritative_settlement(
    engine, setup, data, client, monkeypatch
):
    order, view, review = pending_review(engine, setup, data, monkeypatch)
    listed = client.get("/admin/orders", params={"status": "reserved"}).json()
    assert listed["total"] == 1 and listed["items"][0]["id"] == str(order.id)
    assert listed["items"][0]["purchaser"]["telegram_id"] == 111
    assert listed["items"][0]["latest_attempt_status"] == "evidence_submitted"
    detail = client.get(f"/admin/orders/{order.id}").json()
    attempt_view = detail["attempts"][0]
    assert attempt_view["expected_amount_rial"] == view.expected_amount_rial
    assert (
        attempt_view["base_remainder_rial"] + attempt_view["uplift_rial"]
        == view.expected_amount_rial
    )
    assert attempt_view["review_id"] == str(review) and attempt_view["receipt_count"] == 1
    assert detail["settlement"] is None and detail["funding"]["bank_base_rial"] > 0
    pending = client.get("/admin/payments/reviews").json()
    assert [item["id"] for item in pending["items"]] == [str(review)]
    assert pending["items"][0]["receipt_count"] == 1

    # A: accept for the order, through the existing review decision endpoint.
    decision = {
        "action": "ACCEPT",
        "note": "Verified",
        "actual_amount_rial": view.expected_amount_rial,
    }
    headers = key()
    assert (
        client.post(
            f"/admin/payments/reviews/{review}/decision", headers=headers, json=decision
        ).status_code
        == 200
    )
    # An identical retry and a competing stale decision never produce a second effect.
    assert (
        client.post(
            f"/admin/payments/reviews/{review}/decision", headers=headers, json=decision
        ).status_code
        == 200
    )
    reject = {"action": "REJECT", "note": "Stale view"}
    stale = client.post(f"/admin/payments/reviews/{review}/decision", headers=key(), json=reject)
    # The stale view is told the review was already decided, never a misleading success.
    assert stale.status_code == 409 and stale.json()["detail"] == "already_decided"
    assert count(engine, AcceptedPayment) == 1 and count(engine, OrderSettlement) == 1
    detail = client.get(f"/admin/orders/{order.id}").json()
    assert detail["status"] == "paid" and detail["attempts"][0]["review_decision"] == "ACCEPT"
    assert detail["settlement"]["payment"]["provenance"] == "MANUAL"
    assert client.get("/admin/payments/reviews").json()["total"] == 0
    decided = client.get("/admin/payments/reviews", params={"state": "decided"}).json()
    assert decided["items"][0]["decision"] == "ACCEPT"
    payments = client.get("/admin/finance/payments").json()
    assert payments["items"][0]["order_id"] == str(order.id)

    # The settlement journal entry is posted and balanced.
    entry = client.get(f"/admin/finance/journal/{detail['settlement']['journal_entry_id']}").json()
    sides = {"debit": 0, "credit": 0}
    for line in entry["lines"]:
        sides[line["side"]] += line["amount_rial"]
    assert entry["status"] == "posted" and sides["debit"] == sides["credit"] > 0
    assert client.get("/admin/finance/journal").json()["total"] >= 1


def test_cash_credit_is_separate_from_settlement_and_reject_has_no_effect(
    engine, setup, data, client, monkeypatch
):
    order, view, review = pending_review(engine, setup, data, monkeypatch)
    entries = count(engine, JournalEntry)
    # Tomans are required for cash credit; a rial amount is refused for this action.
    bad = {"action": "CASH_CREDIT", "note": "x", "actual_amount_rial": 1000}
    assert (
        client.post(
            f"/admin/payments/reviews/{review}/decision", headers=key(), json=bad
        ).status_code
        == 409
    )
    credit = {"action": "CASH_CREDIT", "note": "Different amount", "actual_amount_toman": 12345}
    assert (
        client.post(
            f"/admin/payments/reviews/{review}/decision", headers=key(), json=credit
        ).status_code
        == 200
    )
    assert count(engine, OrderSettlement) == 0
    with Session(engine) as session:
        assert session.get(ServiceOrder, order.id).status != "paid"
    wallet = client.get(f"/admin/wallets/{data.actor.user_id}").json()
    assert wallet["cash"]["posted_rial"] == 123450
    assert count(engine, JournalEntry) == entries + 1

    _, _, second = pending_review(engine, setup, data, monkeypatch)
    entries = count(engine, JournalEntry)
    reject = {"action": "REJECT", "note": "Unrelated receipt"}
    assert (
        client.post(
            f"/admin/payments/reviews/{second}/decision", headers=key(), json=reject
        ).status_code
        == 200
    )
    assert count(engine, JournalEntry) == entries and count(engine, AcceptedPayment) == 1


def test_competing_admins_settle_once(engine, setup, data, client, phase2_owner, monkeypatch):
    _, view, review = pending_review(engine, setup, data, monkeypatch)
    other, _ = make_admin(engine, [(P.PAYMENT_REVIEW_READ, "global"), (P.PAYMENT_ACCEPT, "global")])
    barrier = Barrier(2)
    credentials = [phase2_owner.credential.get_secret_value(), other.credential.get_secret_value()]
    decision = {
        "action": "ACCEPT",
        "note": "Bank ok",
        "actual_amount_rial": view.expected_amount_rial,
    }

    def run(index):
        browser = TestClient(client.app, base_url="https://api.example.test")
        browser.cookies.set(ADMIN_COOKIE, credentials[index])
        barrier.wait(timeout=5)
        return browser.post(
            f"/admin/payments/reviews/{review}/decision", headers=key(), json=decision
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        # The losing admin is told the review was already decided (409), never a fake success.
        assert sorted(pool.map(run, range(2))) == [200, 409]
    assert count(engine, AcceptedPayment) == 1 and count(engine, OrderSettlement) == 1


def test_finance_views_require_exact_global_permissions(engine, setup, data, client, monkeypatch):
    order, _, review = pending_review(engine, setup, data, monkeypatch)
    reader, _ = make_admin(engine, [(P.PAYMENT_REVIEW_READ, "global")])
    scoped, _ = make_admin(
        engine, [(P.USERS_READ, "own"), (P.PAYMENT_REVIEW_READ, "own"), (P.ORDERS_READ, "own")]
    )
    as_admin(client, reader)
    # Owner decision P1: order views need `orders.read`, never implied by payment review.
    assert client.get(f"/admin/orders/{order.id}").status_code == 403
    assert client.get("/admin/payments/reviews").status_code == 200
    accept = {"action": "ACCEPT", "note": "x", "actual_amount_rial": 1}
    assert (
        client.post(
            f"/admin/payments/reviews/{review}/decision", headers=key(), json=accept
        ).status_code
        == 403
    )
    for path in (
        "/admin/payments/banks",
        "/admin/payments/policy",
        "/admin/payments/sms",
        "/admin/payments/parsers",
        "/admin/wallets",
        f"/admin/wallets/{data.actor.user_id}",
        "/admin/finance/journal",
        "/admin/discount-codes",
        "/admin/referrals/commissions",
    ):
        assert client.get(path).status_code == 403, path
    # OWN scope never authorizes global finance reads.
    as_admin(client, scoped)
    assert client.get("/admin/orders").status_code == 403
    assert client.get("/admin/payments/reviews").status_code == 403
    # Mutations require CSRF headers in addition to the session.
    as_admin(client, reader)
    assert client.post("/admin/payments/policy", json={}).status_code == 403
    # Live revocation: a deactivated admin's session stops working immediately.
    with Session(engine) as session, session.begin():
        admin = session.get(Admin, reader.principal.admin_id)
        admin.is_active = False
    assert client.get("/admin/payments/reviews").status_code in {401, 403}
    with Session(engine) as session:
        assert session.get(AdminSession, reader.principal.session_id) is not None


def test_bank_destination_and_policy_adapters_persist_without_exposing_numbers(
    engine, setup, data, client
):
    headers = key()
    bank = {"key": "custom-bank", "name": "بانک آزمایشی", "is_active": True}
    first = client.post("/admin/payments/banks", headers=headers, json=bank).json()["id"]
    assert client.post("/admin/payments/banks", headers=headers, json=bank).json()["id"] == first
    assert (
        client.post(
            f"/admin/payments/banks/{first}", headers=key(), json={**bank, "name": "Renamed"}
        ).status_code
        == 200
    )
    secret = "0000000000044321"  # synthetic, Luhn-valid
    destination = {
        "bank_id": first,
        "kind": "card",
        "recipient_name": "Synthetic Recipient",
        "number": secret,
        "priority": 3,
    }
    headers = key()
    made = client.post("/admin/payments/destinations", headers=headers, json=destination).json()
    again = client.post("/admin/payments/destinations", headers=headers, json=destination).json()
    assert made == again
    listed = client.get("/admin/payments/banks").json()
    assert secret not in str(listed)
    row = next(b for b in listed if b["id"] == first)
    assert row["name"] == "Renamed"
    assert row["destinations"][0]["number_masked"] == "•••• 4321"
    with Session(engine) as session:
        assert secret not in str(session.scalars(select(IdempotencyRecord.fingerprint)).all())
    state = {
        "is_active": False,
        "payment_eligible": False,
        "priority": 1,
        # The state the admin's screen showed (#43): a concurrent edit would be refused.
        "expected_is_active": True,
        "expected_payment_eligible": True,
        "expected_priority": 3,
    }
    assert (
        client.post(
            f"/admin/payments/destinations/{made['id']}/state", headers=key(), json=state
        ).status_code
        == 204
    )
    with Session(engine) as session:
        target = session.get(BankDestination, made["id"])
        assert (target.is_active, target.payment_eligible, target.priority) == (False, False, 1)

    policy = {
        "window_seconds": 600,
        "sms_grace_seconds": 300,
        "late_window_seconds": 1800,
        "initial_uplift_toman": 3,
        "step_toman": 3,
        "max_uplift_toman": 9,
        "receipt_max_bytes": 4_000_000,
        "receipt_content_types": ["image/jpeg", "image/png"],
    }
    bad = {**policy, "max_uplift_toman": 1}
    assert client.post("/admin/payments/policy", headers=key(), json=bad).status_code == 422
    # New policy versions may not accept PDF receipts any more (spec §4.5).
    pdf = {**policy, "receipt_content_types": ["image/jpeg", "application/pdf"]}
    assert client.post("/admin/payments/policy", headers=key(), json=pdf).status_code == 422
    published = client.post("/admin/payments/policy", headers=key(), json=policy).json()["id"]
    current = client.get("/admin/payments/policy").json()
    assert current["id"] == published and current["max_uplift_toman"] == 9
    # Future attempts use the newly published policy (effective behavior, not just storage).
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
        stored = session.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
        )
        assert str(stored.policy_version_id) == published
        assert stored.uplift_rial in {30, 60, 90}


def test_sms_configuration_adapters_and_evidence_isolation(
    engine, setup, data, client, sms_setup, monkeypatch
):
    policy = client.get("/admin/payments/sms-policy").json()
    assert policy["verification_mode"] == "SMS_ASSISTED"
    changed = {k: v for k, v in policy.items() if k != "id"} | {"verification_mode": "MANUAL"}
    published = client.post("/admin/payments/sms-policy", headers=key(), json=changed).json()
    reloaded = client.get("/admin/payments/sms-policy").json()
    assert reloaded["id"] == published["id"] and reloaded["verification_mode"] == "MANUAL"
    # Effective mode reflects the persisted MANUAL policy.
    devices = client.get("/admin/payments/devices").json()
    assert all(d["effective_mode"] != "AUTO" for row in devices for d in row["destinations"])

    bank = client.post(
        "/admin/payments/banks", headers=key(), json={"key": "tejarat-x", "name": "Bank"}
    ).json()["id"]
    auto = {"parser_key": "tejarat", "mode": "AUTO"}
    assert (
        client.post(f"/admin/payments/banks/{bank}/parser", headers=key(), json=auto).status_code
        == 409
    )
    shadow = {"parser_key": "tejarat", "mode": "SHADOW"}
    assert (
        client.post(f"/admin/payments/banks/{bank}/parser", headers=key(), json=shadow).status_code
        == 204
    )
    assert (
        client.post(
            f"/admin/payments/banks/{uuid4()}/parser", headers=key(), json=shadow
        ).status_code
        == 404
    )
    parsed = {row["id"]: row for row in client.get("/admin/payments/parsers").json()}
    assert parsed[bank]["parser"]["mode"] == "SHADOW"
    assert "number" not in str(parsed) and "recipient" not in str(parsed)
    sender = {"sender": "+989000000123", "bank_id": bank, "is_test": True}
    assert client.post("/admin/payments/senders", headers=key(), json=sender).status_code == 200
    flipped = {**sender, "is_test": False}
    assert client.post("/admin/payments/senders", headers=key(), json=flipped).status_code == 409

    device = {"external_id": "phone-2", "label": "Second", "signing_key": "k" * 40}
    created = client.post("/admin/payments/devices", headers=key(), json=device).json()["id"]
    assert "k" * 40 not in str(client.get("/admin/payments/devices").json())
    update = {"label": "Second phone", "enabled": False}
    assert (
        client.post(f"/admin/payments/devices/{created}", headers=key(), json=update).status_code
        == 200
    )
    with Session(engine) as session:
        row = session.get(SmsDevice, created)
        assert row.label == "Second phone" and row.health == "DISABLED"
    short = {"label": "x", "enabled": True, "signing_key": "short"}
    assert (
        client.post(f"/admin/payments/devices/{created}", headers=key(), json=short).status_code
        == 409
    )

    with Session(engine) as session:
        destination = session.scalar(select(BankDestination.id))
    mapping = {
        "destination_id": str(destination),
        "device_id": created,
        "sim_number": 2,
        "account": "000011112222",
    }
    assert client.post("/admin/payments/mappings", headers=key(), json=mapping).status_code == 200
    assert "000011112222" not in str(client.get("/admin/payments/devices").json())

    # Test evidence is listed separately and never settles anything.
    deliver(engine, setup, sms_setup, body=body(10000), sender="+989000000000")
    tests = client.get("/admin/payments/sms", params={"kind": "test"}).json()
    assert tests["total"] == 1 and tests["items"][0]["is_test"]
    production = client.get("/admin/payments/sms", params={"kind": "production"}).json()
    assert all(not item["is_test"] for item in production["items"])
    assert count(engine, AcceptedPayment) == 0


def test_wallet_views_reflect_grants_and_zeroing_preserves_holds(
    engine, setup, data, client, monkeypatch
):
    user = str(data.actor.user_id)
    grant = {"user_id": user, "action": "cash_grant", "amount_rial": 500_000, "reason": "Comp"}
    assert (
        client.post(
            "/admin/customer-controls/wallet-adjustments", headers=key(), json=grant
        ).status_code
        == 200
    )
    with Session(engine) as session, session.begin():
        attempt(session, data)  # funding mode "cash" reserves an active hold
    detail = client.get(f"/admin/wallets/{user}").json()
    held = detail["cash"]["held_rial"]
    assert held > 0 and detail["cash"]["posted_rial"] == 500_000
    assert detail["events"][0]["action"] == "cash_grant"
    zero = {"user_id": user, "action": "zero_cash", "reason": "Test zero"}
    assert (
        client.post(
            "/admin/customer-controls/wallet-adjustments", headers=key(), json=zero
        ).status_code
        == 200
    )
    after = client.get(f"/admin/wallets/{user}").json()
    assert after["cash"]["available_rial"] == 0 and after["cash"]["held_rial"] == held
    with Session(engine) as session:
        assert session.scalar(
            select(func.count()).select_from(WalletHold).where(WalletHold.status == "active")
        )
    listed = client.get("/admin/wallets", params={"search": ""}).json()
    assert any(row["customer"]["telegram_id"] == 111 for row in listed)
    assert client.get(f"/admin/wallets/{uuid4()}").status_code == 404
    found = client.get("/admin/wallets/resolve", params={"telegram_id": 111}).json()
    assert found["user_id"] == user
    assert client.get("/admin/wallets/resolve", params={"telegram_id": 5}).status_code == 404


def test_discount_referral_and_refund_settings_persist(engine, data, client):
    discount = {"code": "SPRING", "kind": "percentage", "value": 1000}
    assert (
        client.post("/admin/customer-controls/discounts", headers=key(), json=discount).status_code
        == 200
    )
    assert (
        client.post(
            "/admin/customer-controls/discounts", headers=key(), json={**discount, "enabled": False}
        ).status_code
        == 200
    )
    codes = client.get("/admin/discount-codes").json()
    assert len(codes) == 1 and codes[0]["revision"] == 2 and codes[0]["enabled"] is False
    assert codes[0]["settings"]["value"] == 1000 and codes[0]["redemptions"] == 0

    assert client.get("/admin/customer-controls/referral-rate").json()["rate_bps"] == 0
    assert (
        client.post(
            "/admin/customer-controls/referral-rate", headers=key(), json={"rate_bps": 750}
        ).status_code
        == 200
    )
    assert client.get("/admin/customer-controls/referral-rate").json()["rate_bps"] == 750
    assert client.get("/admin/referrals/policies").json()[0]["rate_bps"] == 750
    assert client.get("/admin/referrals/commissions").json()["total"] == 0

    policy = {
        "enabled": False,
        "time_seconds": 86400,
        "traffic_bytes": 200_000_000,
        "policy_text": "",
    }
    assert (
        client.post(
            "/admin/refunds/policy", headers=key(), json={**policy, "time_seconds": 3600}
        ).status_code
        == 200
    )
    assert client.get("/admin/refunds/policy").json()["time_seconds"] == 3600


def test_order_list_filters_and_unknown_order(engine, data, client):
    customer(engine, 999_000_111)
    assert client.get(f"/admin/orders/{uuid4()}").status_code == 404
    assert client.get("/admin/orders", params={"status": "bogus"}).status_code == 422
    assert client.get("/admin/orders", params={"page_size": 500}).status_code == 422
    assert client.get("/admin/payments/sms", params={"outcome": "drop table"}).status_code == 422
    assert KEY  # signing material stays a synthetic fixture
