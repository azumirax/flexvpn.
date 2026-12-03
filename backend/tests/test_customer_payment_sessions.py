# ruff: noqa: F811
import hashlib
import hmac
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_payments import RECEIPT, attempt, setup  # noqa: F401

from flexvpn.api import create_app
from flexvpn.bootstrap import load_config, save_config, switch_bot
from flexvpn.customer_payment_sessions import (
    PaymentAuthenticationRequired,
    authenticate_payment_session,
    issue_payment_session,
    verify_telegram_init_data,
)
from flexvpn.models import CustomerPaymentSession, PaymentAttempt, PaymentReceipt
from flexvpn.storage import LocalPrivateStorage


def signed_init_data(
    bot_token,
    telegram_id: int,
    *,
    auth_date: datetime | None = None,
    query_id: str | None = None,
    include_query_id: bool = True,
) -> str:
    values = {
        "auth_date": str(int((auth_date or datetime.now(UTC)).timestamp())),
        "user": json.dumps(
            # Real WebAppUser shape: Telegram never sends `is_bot` in the user field.
            {
                "id": telegram_id,
                "first_name": "کاربر",
                "username": f"user_{telegram_id}",
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
    }
    if include_query_id:
        values["query_id"] = query_id or f"query-{uuid4()}"
    check = "\n".join(f"{key}={values[key]}" for key in sorted(values))
    secret = hmac.new(b"WebAppData", bot_token.get_secret_value().encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


def verified(bootstrap_config, telegram_id: int, *, query_id: str | None = None):
    return verify_telegram_init_data(
        signed_init_data(bootstrap_config.bot_token, telegram_id, query_id=query_id),
        bootstrap_config.bot_token,
        max_age_seconds=300,
    )


def tampered(credential: str) -> str:
    # Always change the final character; a fixed replacement can equal it by chance.
    return credential[:-1] + ("B" if credential.endswith("A") else "A")


@pytest.fixture
def payment_browser(
    engine,
    setup,
    bootstrap_config,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    config_path = tmp_path / "payment-bootstrap.json"
    save_config(bootstrap_config, config_path)
    storage = setup.files.storage
    assert isinstance(storage, LocalPrivateStorage)
    monkeypatch.setenv("FLEXVPN_CONFIG_FILE", str(config_path))
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(storage.root))
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        yield client


@pytest.fixture
def no_acknowledgement(engine, phase2_owner):
    """Phase 4 receipt-transport tests predate the Phase 6 reading acknowledgment."""
    from flexvpn.customer_controls import CheckoutConfiguration, save_configuration

    with Session(engine) as session, session.begin():
        save_configuration(
            session,
            phase2_owner.principal,
            key="no-ack",
            data=CheckoutConfiguration(acknowledgement_success_threshold=0),
        )


def exchange(payment_browser, bootstrap_config, token: str, *, telegram_id: int = 111):
    return payment_browser.post(
        "/customer/payment/session",
        json={
            "init_data": signed_init_data(bootstrap_config.bot_token, telegram_id),
            "checkout": token,
        },
    )


def test_owner_gets_short_lived_order_scoped_digest_only_session(
    engine, setup, data, bootstrap_config
):
    with Session(engine) as session, session.begin():
        order, payment = attempt(session, data)
        issued = issue_payment_session(
            session, verified(bootstrap_config, 111), payment.public_token
        )
        credential = issued.credential.get_secret_value()
        stored = session.get(CustomerPaymentSession, issued.principal.session_id)
        assert stored is not None
        assert stored.order_id == order.id and stored.attempt_id == issued.principal.attempt_id
        assert credential not in stored.credential_digest
        assert stored.credential_digest == hashlib.sha256(credential.encode()).hexdigest()
    with Session(engine) as session:
        principal = authenticate_payment_session(session, credential, expected_order_id=order.id)
        assert principal.actor == data.actor
        assert principal.checkout_token.get_secret_value() == payment.public_token
        with pytest.raises(PaymentAuthenticationRequired):
            authenticate_payment_session(session, payment.public_token)


def test_wrong_telegram_user_cannot_exchange_owned_order(engine, setup, data, bootstrap_config):
    with Session(engine) as session, session.begin():
        _, payment = attempt(session, data)
        with pytest.raises(PaymentAuthenticationRequired):
            issue_payment_session(session, verified(bootstrap_config, 222), payment.public_token)


def test_invalid_or_expired_init_data_is_rejected(bootstrap_config):
    valid = signed_init_data(bootstrap_config.bot_token, 111)
    with pytest.raises(PaymentAuthenticationRequired):
        verify_telegram_init_data(
            valid.replace("user_111", "user_112"),
            bootstrap_config.bot_token,
            max_age_seconds=300,
        )
    old = signed_init_data(
        bootstrap_config.bot_token,
        111,
        auth_date=datetime.now(UTC) - timedelta(minutes=6),
    )
    with pytest.raises(PaymentAuthenticationRequired):
        verify_telegram_init_data(old, bootstrap_config.bot_token, max_age_seconds=300)


def test_switched_bot_token_signs_mini_app_init_data(bootstrap_config, tmp_path: Path):
    # Issue #84: after `flexvpn bot switch-bot` the Mini App accepts only the new bot's initData.
    path = tmp_path / "bootstrap.json"
    save_config(bootstrap_config, path)
    switch_bot(path, SecretStr("987654:" + "new_bot_synthetic_token_" * 2))
    token = load_config(path).bot_token
    assert (
        verify_telegram_init_data(signed_init_data(token, 111), token, max_age_seconds=300).user.id
        == 111
    )
    with pytest.raises(PaymentAuthenticationRequired):
        verify_telegram_init_data(
            signed_init_data(bootstrap_config.bot_token, 111), token, max_age_seconds=300
        )


def client_init_data(bot_token, user: dict[str, object]) -> str:
    """Byte-shaped like Telegram client initData, including fields this verifier ignores."""
    values = {
        "auth_date": str(int(datetime.now(UTC).timestamp())),
        "chat_instance": "-1234567890123456789",
        "chat_type": "sender",
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "signature": "c3ludGhldGljLXNpZ25hdHVyZQ",
        "user": json.dumps(user, ensure_ascii=False, separators=(",", ":")).replace("/", "\\/"),
    }
    check = "\n".join(f"{key}={values[key]}" for key in sorted(values))
    secret = hmac.new(b"WebAppData", bot_token.get_secret_value().encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


def test_real_client_web_app_user_without_is_bot_is_verified(bootstrap_config):
    # Regression: the Bot API User model requires `is_bot`, which WebAppUser never carries, so
    # every genuine Mini App proof was rejected after its signature had already verified.
    user = {
        "id": 100000001,
        "first_name": "مدیر",
        "last_name": "اصلی",
        "username": "owner",
        "language_code": "fa",
        "is_premium": True,
        "allows_write_to_pm": True,
        "photo_url": "https://t.me/i/userpic/320/synthetic.svg",
    }
    principal = verify_telegram_init_data(
        client_init_data(bootstrap_config.bot_token, user),
        bootstrap_config.bot_token,
        max_age_seconds=300,
    )
    assert principal.user.id == 100000001 and not principal.user.is_bot


def test_bot_flagged_web_app_user_is_rejected(bootstrap_config):
    bot = {"id": 100000001, "is_bot": True, "first_name": "bot"}
    with pytest.raises(PaymentAuthenticationRequired):
        verify_telegram_init_data(
            client_init_data(bootstrap_config.bot_token, bot),
            bootstrap_config.bot_token,
            max_age_seconds=300,
        )


def test_init_data_without_optional_query_id_is_valid(bootstrap_config):
    principal = verify_telegram_init_data(
        signed_init_data(
            bootstrap_config.bot_token,
            111,
            include_query_id=False,
        ),
        bootstrap_config.bot_token,
        max_age_seconds=300,
    )
    assert principal.user.id == 111


def test_init_data_replay_and_order_mismatch_fail_closed(engine, setup, data, bootstrap_config):
    proof = verified(bootstrap_config, 111, query_id="one-use-proof")
    with Session(engine) as session, session.begin():
        first_order, first_payment = attempt(session, data)
        second_order, _ = attempt(session, data)
        issued = issue_payment_session(session, proof, first_payment.public_token)
        credential = issued.credential.get_secret_value()
    with Session(engine) as session, session.begin():
        with pytest.raises(PaymentAuthenticationRequired):
            issue_payment_session(session, proof, first_payment.public_token)
    with Session(engine) as session:
        with pytest.raises(PaymentAuthenticationRequired):
            authenticate_payment_session(session, credential, expected_order_id=second_order.id)
        assert (
            authenticate_payment_session(
                session, credential, expected_order_id=first_order.id
            ).order_id
            == first_order.id
        )


def test_expired_or_tampered_session_credential_fails_closed(engine, setup, data, bootstrap_config):
    with Session(engine) as session, session.begin():
        _, payment = attempt(session, data)
        issued = issue_payment_session(
            session, verified(bootstrap_config, 111), payment.public_token
        )
        credential = issued.credential.get_secret_value()
        stored = session.scalar(
            select(CustomerPaymentSession).where(
                CustomerPaymentSession.id == issued.principal.session_id
            )
        )
        assert stored is not None
        stored.created_at = datetime.now(UTC) - timedelta(minutes=2)
        stored.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    with Session(engine) as session:
        with pytest.raises(PaymentAuthenticationRequired):
            authenticate_payment_session(session, credential)
        with pytest.raises(PaymentAuthenticationRequired):
            authenticate_payment_session(session, tampered(credential))


def test_payment_api_owner_scope_and_public_token_is_not_authorization(
    engine, setup, data, bootstrap_config, payment_browser
):
    with Session(engine) as session, session.begin():
        first_order, first = attempt(session, data)
        _, second = attempt(session, data)
    response = exchange(payment_browser, bootstrap_config, first.public_token)
    assert response.status_code == 200
    credential = response.json()["credential"]
    checkout = payment_browser.get(
        f"/customer/payment/checkout?checkout={second.public_token}",
        headers={"Authorization": f"Bearer {credential}"},
    )
    assert checkout.status_code == 200
    assert checkout.headers["cache-control"] == "no-store"
    body = checkout.json()
    assert body["payable_amount_rial"] == first.expected_amount_rial
    assert "public_token" not in body and "order_id" not in body
    assert (
        payment_browser.get(
            "/customer/payment/checkout",
            headers={"Authorization": f"Bearer {first.public_token}"},
        ).status_code
        == 401
    )
    with Session(engine) as session:
        stored = session.scalar(
            select(CustomerPaymentSession).where(CustomerPaymentSession.order_id == first_order.id)
        )
        assert stored is not None and credential not in stored.credential_digest


def test_payment_api_checkout_and_receipt_require_scoped_session(payment_browser):
    assert payment_browser.get("/customer/payment/checkout").status_code == 401
    assert (
        payment_browser.post(
            "/customer/payment/receipt",
            content=RECEIPT,
            headers={
                "Content-Type": "image/png",
                "Idempotency-Key": "phase4-missing-session",
            },
        ).status_code
        == 401
    )


def test_payment_api_wrong_owner_cannot_exchange_or_read_order(
    engine, setup, data, bootstrap_config, payment_browser
):
    other = replace(data, actor=data.recipient, recipient=data.actor)
    with Session(engine) as session, session.begin():
        _, foreign_payment = attempt(session, other)
    wrong_owner = exchange(payment_browser, bootstrap_config, foreign_payment.public_token)
    assert wrong_owner.status_code == 401
    rightful = exchange(
        payment_browser,
        bootstrap_config,
        foreign_payment.public_token,
        telegram_id=222,
    )
    assert rightful.status_code == 200
    credential = rightful.json()["credential"]
    assert (
        payment_browser.get(
            "/customer/payment/checkout",
            headers={"Authorization": f"Bearer {tampered(credential)}"},
        ).status_code
        == 401
    )


def test_payment_api_expiry_replay_and_attempt_mismatch_fail_closed(
    engine, setup, data, bootstrap_config, payment_browser
):
    with Session(engine) as session, session.begin():
        order, payment = attempt(session, data)
    init_data = signed_init_data(bootstrap_config.bot_token, 111)
    payload = {"init_data": init_data, "checkout": payment.public_token}
    first = payment_browser.post("/customer/payment/session", json=payload)
    assert first.status_code == 200
    assert payment_browser.post("/customer/payment/session", json=payload).status_code == 401
    credential = first.json()["credential"]
    with Session(engine) as session:
        with pytest.raises(PaymentAuthenticationRequired):
            authenticate_payment_session(
                session,
                credential,
                expected_attempt_id=uuid4(),
            )
    with Session(engine) as session, session.begin():
        stored = session.scalar(
            select(CustomerPaymentSession).where(CustomerPaymentSession.order_id == order.id)
        )
        assert stored is not None
        stored.created_at = datetime.now(UTC) - timedelta(minutes=2)
        stored.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    assert (
        payment_browser.get(
            "/customer/payment/checkout",
            headers={"Authorization": f"Bearer {credential}"},
        ).status_code
        == 401
    )


def test_payment_api_invalid_signature_and_expired_init_data_fail_closed(
    engine, setup, data, bootstrap_config, payment_browser
):
    with Session(engine) as session, session.begin():
        _, payment = attempt(session, data)
    invalid = signed_init_data(bootstrap_config.bot_token, 111).replace("user_111", "user_112")
    expired = signed_init_data(
        bootstrap_config.bot_token,
        111,
        auth_date=datetime.now(UTC) - timedelta(minutes=6),
    )
    for init_data in (invalid, expired, "not-valid-init-data"):
        response = payment_browser.post(
            "/customer/payment/session",
            json={"init_data": init_data, "checkout": payment.public_token},
        )
        assert response.status_code == 401


def test_receipt_api_uses_only_session_attempt_and_never_foreign_query_target(
    engine, setup, data, bootstrap_config, payment_browser, no_acknowledgement
):
    other = replace(data, actor=data.recipient, recipient=data.actor)
    with Session(engine) as session, session.begin():
        _, owner_payment = attempt(session, data)
        _, foreign_payment = attempt(session, other)
    session_response = exchange(payment_browser, bootstrap_config, owner_payment.public_token)
    credential = session_response.json()["credential"]
    response = payment_browser.post(
        f"/customer/payment/receipt?checkout={foreign_payment.public_token}",
        content=RECEIPT,
        headers={
            "Authorization": f"Bearer {credential}",
            "Content-Type": "image/png",
            "Idempotency-Key": "phase4-owner-receipt",
        },
    )
    assert response.status_code == 200
    with Session(engine) as session:
        receipts = list(session.scalars(select(PaymentReceipt)))
        assert len(receipts) == 1
        owner_attempt = session.scalar(
            select(CustomerPaymentSession.attempt_id).where(
                CustomerPaymentSession.credential_digest
                == hashlib.sha256(credential.encode()).hexdigest()
            )
        )
        foreign_attempt_id = session.scalar(
            select(PaymentAttempt.id).where(
                PaymentAttempt.public_token == foreign_payment.public_token
            )
        )
        assert receipts[0].attempt_id == owner_attempt
        assert receipts[0].attempt_id != foreign_attempt_id


def test_receipt_api_lookup_or_access_loss_is_unauthorized_not_server_error(
    engine, setup, data, bootstrap_config, payment_browser, monkeypatch, no_acknowledgement
):
    from flexvpn import customer_payment_api

    with Session(engine) as session, session.begin():
        _, payment = attempt(session, data)
    credential = exchange(payment_browser, bootstrap_config, payment.public_token).json()[
        "credential"
    ]
    for failure in (LookupError("gone"), PermissionError("blocked")):

        def fail(*args, failure=failure, **kwargs):
            raise failure

        monkeypatch.setattr(customer_payment_api, "submit_receipt", fail)
        response = payment_browser.post(
            "/customer/payment/receipt",
            content=RECEIPT,
            headers={
                "Authorization": f"Bearer {credential}",
                "Content-Type": "image/png",
                "Idempotency-Key": f"phase4-{type(failure).__name__}",
            },
        )
        assert response.status_code == 401
        assert response.headers["cache-control"] == "no-store"


def test_session_ends_with_the_payment_deadline_and_reopening_never_extends_it(
    engine, setup, data, bootstrap_config, phase2_owner, db_clock
):
    """Owner decision 2026-12-02: no separate session length. Before the deadline a session ends
    at it; opened after it, at the end of the late-payment window; past both, none is issued."""
    from test_payments import configure

    configure(engine, phase2_owner, window_seconds=300, late_window_seconds=600)
    db_clock.freeze()
    with Session(engine) as session, session.begin():
        _, payment = attempt(session, data)
    deadline = payment.deadline

    def reopen(name):
        with Session(engine) as session, session.begin():
            proof = verified(bootstrap_config, 111, query_id=name)
            return issue_payment_session(session, proof, payment.public_token).principal

    assert reopen("first").expires_at == deadline
    db_clock.advance(200)
    assert reopen("again").expires_at == deadline  # reopening does not restart it
    db_clock.advance(101)
    late = reopen("late")
    assert late.expires_at == deadline + timedelta(seconds=600)  # late receipt or claim
    db_clock.advance(600)
    with pytest.raises(PaymentAuthenticationRequired):
        reopen("closed")
