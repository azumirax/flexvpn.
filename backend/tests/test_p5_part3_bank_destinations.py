# ruff: noqa: F811
"""A2: a bank destination's number must match its kind; a phone number is never a card.

New destinations are bank cards only; stored account/IBAN destinations stay readable and keep
serving their existing attempts, but are never quoted for a new payment."""

import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from test_admin_core import key
from test_orders_wallet import data  # noqa: F401
from test_payments import attempt, setup, submit  # noqa: F401

from flexvpn import payment_config
from flexvpn.models import BankDestination

# Synthetic numbers only: a Luhn-valid placeholder card and the ISO registry IBAN example.
CARD = "0000000000044321"
IBAN = "IR820540102680020817909002"


@pytest.mark.parametrize(
    ("kind", "raw", "expected"),
    [
        ("card", "0000-0000-0004-4321", CARD),
        ("card", "۰۰۰۰ ۰۰۰۰ ۰۰۰۴ ۴۳۲۱", CARD),
        ("card", "٠٠٠٠٠٠٠٠٠٠٠٤٤٣٢١", CARD),
        ("iban", IBAN.lower(), IBAN),
        ("iban", IBAN[2:], IBAN),
        ("iban", "IR82 0540 1026 8002 0817 9090 02", IBAN),
        ("account", "207.8000.12345678.1", "2078000123456781"),
        ("account", "0123456", "0123456"),
        ("account", "12345678901234567890", "12345678901234567890"),
    ],
)
def test_valid_numbers_are_normalized(kind, raw, expected):
    assert payment_config.normalize_destination_number(kind, raw) == expected


@pytest.mark.parametrize(
    ("kind", "raw", "code"),
    [
        ("card", "09121234567", "card_format"),  # a mobile number typed as a card
        ("card", "989121234567", "card_format"),
        ("card", "0000000000044322", "card_checksum"),
        ("card", "00000000000443210", "card_format"),
        ("card", IBAN, "card_format"),
        ("iban", "IR820540102680020817909003", "iban_checksum"),
        ("iban", "DE89370400440532013000", "iban_format"),
        ("iban", CARD, "iban_format"),
        ("account", "09121234567", "account_phone"),
        ("account", "989121234567", "account_phone"),
        ("account", "12345", "account_format"),
        ("account", IBAN, "account_format"),
        ("account", "12a45678", "account_format"),
        ("wallet", CARD, "Invalid destination kind"),
    ],
)
def test_cross_kind_and_phone_numbers_are_rejected(kind, raw, code):
    with pytest.raises(ValueError, match=code):
        payment_config.normalize_destination_number(kind, raw)


def test_legacy_format_check_is_read_only_and_kind_aware():
    assert payment_config.destination_format_valid("card", CARD)
    assert not payment_config.destination_format_valid("card", "09121234567")
    assert payment_config.destination_format_valid("account", "09121234567") is False
    assert not payment_config.destination_format_valid("iban", "IR000000000000000000000000")


@pytest.fixture
def client(engine, phase2_owner, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from flexvpn.admin_auth import ADMIN_COOKIE
    from flexvpn.api import create_app

    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(root))
    with TestClient(create_app(), base_url="https://api.example.test") as browser:
        browser.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
        yield browser


@pytest.mark.integration
def test_api_rejects_phone_as_card_and_flags_legacy_destinations(engine, client):
    bank = {"key": "a2-bank", "name": "بانک آزمایشی", "is_active": True}
    bank_id = client.post("/admin/payments/banks", headers=key(), json=bank).json()["id"]
    destination = {
        "bank_id": bank_id,
        "kind": "card",
        "recipient_name": "Synthetic Recipient",
        "number": "09121234567",
        "priority": 0,
    }
    refused = client.post("/admin/payments/destinations", headers=key(), json=destination)
    assert refused.status_code == 409 and refused.json()["detail"] == "card_format"
    with Session(engine) as s:
        assert s.scalar(select(BankDestination.id)) is None  # nothing staged or saved
    made = client.post(
        "/admin/payments/destinations",
        headers=key(),
        json={**destination, "number": "۰۰۰۰ ۰۰۰۰ ۰۰۰۴ ۴۳۲۱"},
    )
    assert made.status_code == 200, made.text
    # Card only (owner decision): IBAN/account kinds are refused before anything is stored.
    for kind, number in (("iban", IBAN), ("account", "2078000123456781")):
        refused = client.post(
            "/admin/payments/destinations",
            headers=key(),
            json={**destination, "kind": kind, "number": number},
        )
        assert refused.status_code == 422, refused.text
    with Session(engine) as s:
        assert len(list(s.scalars(select(BankDestination.id)))) == 1
    # A destination stored by an older release with a phone number as "card" stays as it is
    # (no rewrite, no disable) and is only flagged for the operator.
    from flexvpn.storage import FileService, LocalPrivateStorage

    state = client.app.state
    storage = FileService(
        state.database_engine, LocalPrivateStorage(state.settings.private_storage_root)
    )
    file_id = payment_config.store_transfer_details(
        storage,
        payment_config.TransferDetails(recipient_name="Legacy", number=SecretStr("09121234567")),
    )
    with Session(engine) as s, s.begin():
        s.add(
            BankDestination(
                bank_id=bank_id,
                kind="card",
                details_file_id=file_id,
                transfer_fingerprint="0" * 64,
                priority=9,
            )
        )
    listed = client.get("/admin/payments/banks").json()
    rows = next(b for b in listed if b["id"] == bank_id)["destinations"]
    flags = {row["number_masked"]: row["format_valid"] for row in rows}
    assert flags == {"•••• 4321": True, "•••• 4567": False}
    assert "09121234567" not in str(listed)


def _legacy_attempt(session, data, destination_id, template):
    """A pending attempt an older release issued on a legacy account destination."""
    import secrets

    from paid_fixtures import availability
    from test_orders_wallet import make_order

    from flexvpn import orders, payments
    from flexvpn.models import AmountReservation, PaymentAttempt

    order = make_order(session, data)
    orders.reserve_funding(
        session,
        data.actor,
        order.id,
        key="legacy-fund",
        mode="cash",
        verification=availability(session, order.id),
    )
    now = payments._now(session)
    row = PaymentAttempt(
        order_id=order.id,
        destination_id=destination_id,
        policy_version_id=template.policy_version_id,
        bank_name=template.bank_name,
        destination_kind="account",
        base_remainder_rial=session.scalar(
            text("SELECT bank_base_remainder_rial FROM order_funding WHERE order_id=:id"),
            {"id": order.id},
        ),
        uplift_rial=template.uplift_rial,
        expected_amount_rial=template.expected_amount_rial,
        public_token=secrets.token_urlsafe(32),
        created_at=now,
        deadline=now + (template.deadline - template.created_at),
    )
    session.add(row)
    session.flush()
    session.add(
        AmountReservation(
            attempt_id=row.id,
            destination_id=destination_id,
            exact_amount_rial=row.expected_amount_rial,
        )
    )
    session.flush()
    return payments.AttemptView.model_validate(row)


@pytest.mark.integration
def test_new_checkout_and_topup_quote_cards_only_and_legacy_attempts_still_settle(
    engine, setup, data, phase2_owner
):
    from test_phase6_wallet import TOPUP, configure_wallet, topup_attempt

    from flexvpn import payments
    from flexvpn.models import PaymentAttempt
    from flexvpn.payment_config import set_destination_state

    configure_wallet(engine, phase2_owner, **TOPUP)
    legacy_file = payment_config.store_transfer_details(
        setup.files,
        payment_config.TransferDetails(recipient_name="Legacy", number=SecretStr("2078000123")),
    )
    with Session(engine) as s, s.begin():
        set_destination_state(
            s,
            phase2_owner.principal,
            setup.destination,
            is_active=True,
            payment_eligible=True,
            priority=5,
        )
        # Stored by an older release, active and FIRST by priority: still never quoted.
        legacy = BankDestination(
            bank_id=setup.bank,
            kind="account",
            details_file_id=legacy_file,
            transfer_fingerprint="1" * 64,
            priority=0,
        )
        s.add(legacy)
        s.flush()
        legacy_id = legacy.id
        _, new = attempt(s, data)
        template = s.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == new.public_token)
        )
        old = _legacy_attempt(s, data, legacy_id, template)
    _, topup = topup_attempt(engine, data.actor, 200_000 * 10)
    with Session(engine) as s:
        quoted = s.execute(
            select(PaymentAttempt.destination_id, PaymentAttempt.destination_kind).where(
                PaymentAttempt.public_token.in_([new.public_token, topup.public_token])
            )
        ).all()
        assert set(quoted) == {(setup.destination, "card")} and len(quoted) == 2
        # The legacy attempt is untouched: its checkout still shows its own destination.
        checkout = payments.read_checkout(s, data.actor, old.public_token, setup.files)
        assert checkout.destination_kind == "account" and checkout.normal_receipt_allowed
    receipt = submit(engine, setup, data, old)
    assert receipt  # a receipt for the pending legacy attempt is still accepted for review
    with Session(engine) as s, s.begin():
        set_destination_state(
            s,
            phase2_owner.principal,
            setup.destination,
            is_active=False,
            payment_eligible=False,
        )
        with pytest.raises(payments.PaymentUnavailable, match="card destination"):
            attempt(s, data)
