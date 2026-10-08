# ruff: noqa: F811
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_payments import attempt, setup  # noqa: F401

from flexvpn.customer_payment_sessions import (
    PaymentAuthenticationRequired,
    authenticate_payment_session,
    issue_payment_session,
    verify_telegram_init_data,
)
from flexvpn.models import CustomerPaymentSession


def signed_init_data(
    bot_token,
    telegram_id: int,
    *,
    auth_date: datetime | None = None,
    query_id: str | None = None,
) -> str:
    values = {
        "auth_date": str(int((auth_date or datetime.now(UTC)).timestamp())),
        "query_id": query_id or f"query-{uuid4()}",
        "user": json.dumps(
            {
                "id": telegram_id,
                "is_bot": False,
                "first_name": "کاربر",
                "username": f"user_{telegram_id}",
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
    }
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


def test_owner_gets_short_lived_order_scoped_digest_only_session(
    engine, setup, data, bootstrap_config
):
    with Session(engine) as session, session.begin():
        order, payment = attempt(session, data)
        issued = issue_payment_session(
            session, verified(bootstrap_config, 111), payment.public_token, lifetime_seconds=600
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
            issue_payment_session(
                session,
                verified(bootstrap_config, 222),
                payment.public_token,
                lifetime_seconds=600,
            )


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


def test_init_data_replay_and_order_mismatch_fail_closed(engine, setup, data, bootstrap_config):
    proof = verified(bootstrap_config, 111, query_id="one-use-proof")
    with Session(engine) as session, session.begin():
        first_order, first_payment = attempt(session, data)
        second_order, _ = attempt(session, data)
        issued = issue_payment_session(
            session, proof, first_payment.public_token, lifetime_seconds=600
        )
        credential = issued.credential.get_secret_value()
    with Session(engine) as session, session.begin():
        with pytest.raises(PaymentAuthenticationRequired):
            issue_payment_session(session, proof, first_payment.public_token, lifetime_seconds=600)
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
            session, verified(bootstrap_config, 111), payment.public_token, lifetime_seconds=60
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
            authenticate_payment_session(session, credential[:-1] + "A")
