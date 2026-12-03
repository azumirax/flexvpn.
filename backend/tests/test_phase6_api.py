# ruff: noqa: F811
"""Phase 6 HTTP surfaces: payment Mini App extensions and wallet administration."""

import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_admin_core import as_admin, key, make_admin
from test_customer_payment_sessions import exchange, payment_browser  # noqa: F401
from test_payments import RECEIPT, attempt, data, setup  # noqa: F401
from test_phase6_wallet import TOPUP, configure_wallet, review_for, topup_attempt

from flexvpn.access import PermissionCode as P
from flexvpn.admin_auth import ADMIN_COOKIE
from flexvpn.customer_controls import CheckoutConfiguration, save_configuration
from flexvpn.models import LatePaymentClaim, PaymentReceipt, SupportTicket

pytestmark = pytest.mark.integration


def _auth(credential: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {credential}"}


def _receipt(browser, credential, path="/customer/payment/receipt", idem=None):
    return browser.post(
        path,
        content=RECEIPT,
        headers={
            **_auth(credential),
            "Content-Type": "image/png",
            "Idempotency-Key": idem or str(uuid4()),
        },
    )


def test_receipt_requires_server_timed_acknowledgement(
    engine, setup, data, phase2_owner, bootstrap_config, payment_browser, monkeypatch
):
    from flexvpn import checkout_experience

    # The pause is a fixed 5 seconds; shortened here so the test does not sleep that long.
    monkeypatch.setattr(checkout_experience, "ACKNOWLEDGEMENT_SECONDS", 1)
    with Session(engine) as session, session.begin():
        save_configuration(
            session,
            phase2_owner.principal,
            key="ack",
            data=CheckoutConfiguration(acknowledgement_success_threshold=2),
        )
        _, payment = attempt(session, data)
    credential = exchange(payment_browser, bootstrap_config, payment.public_token).json()[
        "credential"
    ]
    # Receipt before the checkout was ever shown/acknowledged is refused.
    assert _receipt(payment_browser, credential).status_code == 409
    view = payment_browser.get("/customer/payment/checkout", headers=_auth(credential)).json()
    assert view["purpose"] == "purchase" and view["title"].startswith("خرید")
    assert view["acknowledgement"] == {
        "required": True,
        "seconds": 1,
        "remaining_seconds": 1,
        "acknowledged": False,
    }
    assert view["bank_icon_available"] is False
    early = payment_browser.post("/customer/payment/acknowledge", headers=_auth(credential))
    assert early.status_code == 409
    assert _receipt(payment_browser, credential).status_code == 409
    time.sleep(1.1)
    done = payment_browser.post("/customer/payment/acknowledge", headers=_auth(credential))
    assert done.status_code == 200 and done.json()["acknowledged"] is True
    assert _receipt(payment_browser, credential).status_code == 200
    view = payment_browser.get("/customer/payment/checkout", headers=_auth(credential)).json()
    assert view["status"] == "evidence_submitted"
    assert (
        payment_browser.get("/customer/payment/bank-icon", headers=_auth(credential)).status_code
        == 404
    )


def test_late_claim_and_late_receipt_through_the_mini_app(
    engine, setup, data, phase2_owner, bootstrap_config, payment_browser
):
    from test_payments import configure

    configure(engine, phase2_owner, window_seconds=1)
    with Session(engine) as session, session.begin():
        _, payment = attempt(session, data)
    credential = exchange(payment_browser, bootstrap_config, payment.public_token).json()[
        "credential"
    ]
    time.sleep(1.1)
    # Spec §6.7: the page opened before the deadline ends with it; reopening it afterwards
    # gives a session for the late-payment window.
    stale = payment_browser.get("/customer/payment/checkout", headers=_auth(credential))
    assert stale.status_code == 401
    credential = exchange(payment_browser, bootstrap_config, payment.public_token).json()[
        "credential"
    ]
    view = payment_browser.get("/customer/payment/checkout", headers=_auth(credential)).json()
    assert view["status"] == "expired" and view["late_payment_applicable"]
    assert not view["late_claimed"] and not view["normal_receipt_allowed"]
    late_path = "/customer/payment/late-receipt"
    assert _receipt(payment_browser, credential, late_path).status_code == 409  # no claim yet
    claim = payment_browser.post("/customer/payment/late-claim", headers=_auth(credential))
    assert claim.status_code == 200
    assert payment_browser.post(
        "/customer/payment/late-claim", headers=_auth(credential)
    ).json() == {"late_claimed": True}
    assert _receipt(payment_browser, credential, late_path).status_code == 200
    with Session(engine) as session:
        assert session.scalar(select(LatePaymentClaim.id)) is not None
        receipt = session.scalar(select(PaymentReceipt))
        assert receipt.submission_type == "late"


def test_support_reference_links_a_payment_ticket(
    engine, setup, data, bootstrap_config, payment_browser
):
    from flexvpn.support import create_ticket

    with Session(engine) as session, session.begin():
        _, payment = attempt(session, data)
    credential = exchange(payment_browser, bootstrap_config, payment.public_token).json()[
        "credential"
    ]
    reference = payment_browser.post("/customer/payment/support", headers=_auth(credential))
    assert reference.status_code == 200
    token = reference.json()["reference"]
    assert len("pay_" + token) <= 64 and payment.public_token not in token
    from flexvpn.checkout_experience import resolve_support_handoff

    with Session(engine) as session, session.begin():
        attempt_id = resolve_support_handoff(session, data.actor, token)
        ticket = create_ticket(
            session,
            data.actor,
            category="payment",
            body="رسید را فرستادم",
            payment_attempt_id=attempt_id,
        )
        assert session.get(SupportTicket, ticket.id).payment_attempt_id == attempt_id
        with pytest.raises(ValueError):
            create_ticket(
                session,
                data.recipient,
                category="payment",
                body="not mine",
                payment_attempt_id=attempt_id,
            )


def test_topup_checkout_purpose_and_admin_review_queue(
    engine, setup, data, phase2_owner, bootstrap_config, payment_browser
):
    configure_wallet(engine, phase2_owner, **TOPUP)
    with Session(engine) as session, session.begin():
        save_configuration(
            session,
            phase2_owner.principal,
            key="no-ack",
            data=CheckoutConfiguration(acknowledgement_success_threshold=0),
        )
    topup, view = topup_attempt(engine, data.actor, 100_000 * 10)
    credential = exchange(payment_browser, bootstrap_config, view.public_token).json()["credential"]
    checkout = payment_browser.get("/customer/payment/checkout", headers=_auth(credential))
    assert checkout.json()["purpose"] == "topup"
    assert _receipt(payment_browser, credential).status_code == 200
    review = review_for(engine, view)
    payment_browser.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
    listed = payment_browser.get("/admin/payments/reviews").json()
    assert listed["items"][0]["purpose"] == "topup"
    assert listed["items"][0]["topup_id"] == str(topup.id)
    detail = payment_browser.get(f"/admin/payments/reviews/{review}").json()
    assert detail["order_id"] is None and detail["topup_id"] == str(topup.id)
    topups = payment_browser.get("/admin/wallet-topups").json()
    assert topups[0]["payment_state"] == "in_review"


@pytest.fixture
def admin_client(engine, setup, phase2_owner, monkeypatch):
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(setup.files.storage.root))
    with TestClient(create_app(), base_url="https://api.example.test") as browser:
        browser.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
        yield browser


def test_wallet_settings_permissions_validation_and_audit(engine, admin_client):
    body = {**TOPUP, "topup_presets_rial": [500_000], "bonus_enabled": False}
    saved = admin_client.post("/admin/customer-controls/wallet", headers=key(), json=body)
    assert saved.status_code == 200
    read = admin_client.get("/admin/customer-controls/configuration/wallet").json()
    assert read["topup_enabled"] and read["topup_presets_rial"] == [500_000]
    invalid = {"topup_enabled": True}
    assert (
        admin_client.post(
            "/admin/customer-controls/wallet", headers=key(), json=invalid
        ).status_code
        == 422
    )
    checkout = admin_client.post(
        "/admin/customer-controls/checkout",
        headers=key(),
        json={"acknowledgement_success_threshold": 3},
    )
    assert checkout.status_code == 200
    # Without the dedicated permission an admin can neither read nor change wallet rules.
    reader, _ = make_admin(engine, [(P.WALLET_ADMIN_READ, "global")])
    as_admin(admin_client, reader)
    assert admin_client.get("/admin/customer-controls/configuration/wallet").status_code == 403
    assert (
        admin_client.post("/admin/customer-controls/wallet", headers=key(), json=body).status_code
        == 403
    )
    assert admin_client.get("/admin/wallet-transfers").status_code == 200
    assert admin_client.get("/admin/customer-controls/configuration/checkout").status_code == 403


def test_transfer_reversal_endpoint_requires_adjust_permission(
    engine, setup, data, phase2_owner, admin_client
):
    from test_orders_wallet import credit
    from test_phase6_wallet import earlier_transfer

    configure_wallet(engine, phase2_owner, **TOPUP)
    with Session(engine) as session, session.begin():
        credit(session, data, cash=100_000 * 10)
        transfer_id = earlier_transfer(session, data.actor, data.recipient, 50_000 * 10)
    listed = admin_client.get("/admin/wallet-transfers").json()
    assert listed[0]["sender"]["telegram_id"] == 111 and listed[0]["reversed_at"] is None
    reader, _ = make_admin(engine, [(P.WALLET_ADMIN_READ, "global")])
    owner_cookie = admin_client.cookies.get(ADMIN_COOKIE)
    as_admin(admin_client, reader)
    denied = admin_client.post(
        f"/admin/wallet-transfers/{transfer_id}/reverse", headers=key(), json={"reason": "x"}
    )
    assert denied.status_code == 403
    admin_client.cookies.clear()
    admin_client.cookies.set(ADMIN_COOKIE, owner_cookie)
    done = admin_client.post(
        f"/admin/wallet-transfers/{transfer_id}/reverse",
        headers=key(),
        json={"reason": "گیرنده اشتباه"},
    )
    assert done.status_code == 200
    again = admin_client.post(
        f"/admin/wallet-transfers/{transfer_id}/reverse", headers=key(), json={"reason": "again"}
    )
    assert again.status_code == 409
