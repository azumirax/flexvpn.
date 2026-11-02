# ruff: noqa: F811
"""Phase 6: wallet top-up (+bonus), transfers, acknowledgment and payment-support handoff."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data  # noqa: F401
from test_payments import RECEIPT, attempt, setup, submit  # noqa: F401
from test_sms_settlement import body, deliver, sms_setup  # noqa: F401

from flexvpn import checkout_experience, customer_wallet, payments
from flexvpn.customer_controls import (
    BonusTier,
    CheckoutConfiguration,
    WalletConfiguration,
    save_configuration,
    set_block,
)
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.models import (
    AcceptedPayment,
    OutboxEvent,
    PaymentAttempt,
    PaymentReview,
    PromotionalGrant,
    WalletTopup,
    WalletTransfer,
)
from flexvpn.payment_matching import reevaluate_attempt
from flexvpn.payment_review import DecisionInput, decide_review, read_review
from flexvpn.wallet import read_wallets

TOMAN = 10


def configure_wallet(engine, owner, **values):
    with Session(engine) as session, session.begin():
        save_configuration(
            session, owner.principal, key=str(uuid4()), data=WalletConfiguration(**values)
        )


TOPUP = dict(topup_enabled=True, topup_min_rial=10_000 * TOMAN, topup_max_rial=5_000_000 * TOMAN)
BONUS = dict(
    bonus_enabled=True,
    bonus_tiers=[
        BonusTier(min_amount_rial=100_000 * TOMAN, rate_bps=500),
        BonusTier(min_amount_rial=1_000_000 * TOMAN, rate_bps=1000, max_bonus_rial=80_000 * TOMAN),
    ],
    bonus_expiry_days=30,
)
TRANSFER = dict(
    transfer_enabled=True,
    transfer_min_rial=1_000 * TOMAN,
    transfer_max_rial=200_000 * TOMAN,
    transfer_daily_count=2,
)


def balances(session, actor):
    return {w.source.value: w.available_balance_rial for w in read_wallets(session, actor)}


def topup_attempt(engine, actor, amount, monkeypatch=None):
    with Session(engine) as session, session.begin():
        topup = customer_wallet.create_topup(session, actor, key=str(uuid4()), amount_rial=amount)
    original = payments._now
    with monkeypatch.context() if monkeypatch else _null() as patch:
        if patch is not None:
            # SMS bank time has minute precision; start the window a minute earlier.
            patch.setattr(payments, "_now", lambda s: original(s) - timedelta(seconds=65))
        with Session(engine) as session, session.begin():
            key = customer_wallet.topup_attempt_key(session, actor, topup.id)
            attempt_id = customer_wallet.create_topup_attempt(session, actor, topup.id, key=key)
            row = session.get(PaymentAttempt, attempt_id)
            return topup, payments.AttemptView.model_validate(row)


class _null:
    def __enter__(self):
        return None

    def __exit__(self, *args):
        return False


def review_for(engine, view):
    with Session(engine) as session, session.begin():
        attempt_id = session.scalar(
            select(PaymentAttempt.id).where(PaymentAttempt.public_token == view.public_token)
        )
        reevaluate_attempt(session, attempt_id)
        return session.scalar(
            select(PaymentReview.id).where(PaymentReview.attempt_id == attempt_id)
        )


def test_wallet_configuration_defaults_off_and_requires_explicit_values():
    config = WalletConfiguration()
    assert not (config.topup_enabled or config.bonus_enabled or config.transfer_enabled)
    with pytest.raises(ValueError):
        WalletConfiguration(topup_enabled=True)
    with pytest.raises(ValueError):
        WalletConfiguration(**TOPUP, bonus_enabled=True)
    with pytest.raises(ValueError):
        WalletConfiguration(transfer_enabled=True, transfer_min_rial=10, transfer_max_rial=20)
    with pytest.raises(ValueError):
        WalletConfiguration(**{**TOPUP, "topup_min_rial": 10_005})  # not a whole toman
    with pytest.raises(ValueError):
        WalletConfiguration(**TOPUP, topup_presets_rial=[1_000 * TOMAN])  # below minimum
    tiered = WalletConfiguration(**TOPUP, **BONUS)
    # Highest reached tier only (no stacking), rounded down to a rial, then capped.
    assert tiered.bonus_for(99_999 * TOMAN) == (0, 0)
    assert tiered.bonus_for(100_001 * TOMAN + 3) == (500, (1_000_013 * 500) // 10000)
    assert tiered.bonus_for(1_000_000 * TOMAN) == (1000, 800_000)
    assert tiered.bonus_for(5_000_000 * TOMAN) == (1000, 800_000)
    assert WalletConfiguration(**TOPUP).bonus_for(5_000_000 * TOMAN) == (0, 0)
    assert CheckoutConfiguration() == CheckoutConfiguration(
        acknowledgement_seconds=5, acknowledgement_success_threshold=2
    )


def test_topup_disabled_by_default_and_bounds(engine, setup, data, phase2_owner):
    with Session(engine) as session, session.begin():
        with pytest.raises(customer_wallet.WalletFeatureUnavailable):
            customer_wallet.create_topup(session, data.actor, key="a", amount_rial=100_000)
    configure_wallet(engine, phase2_owner, **TOPUP)
    for amount in (9_999 * TOMAN, 5_000_001 * TOMAN, 100_005):
        with Session(engine) as session, session.begin():
            with pytest.raises(customer_wallet.TransferLimit):
                customer_wallet.create_topup(
                    session, data.actor, key=str(uuid4()), amount_rial=amount
                )


def test_topup_manual_accept_credits_cash_and_frozen_bonus_once(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **TOPUP, **BONUS)
    topup, view = topup_attempt(engine, data.actor, 200_000 * TOMAN)
    assert topup.bonus_rate_bps == 500 and topup.bonus_rial == 100_000
    # A later settings change never rewrites the frozen quote.
    configure_wallet(engine, phase2_owner, **TOPUP)
    assert view.base_remainder_rial == 200_000 * TOMAN
    with Session(engine) as session:
        checkout = payments.read_checkout(session, data.actor, view.public_token, setup.files)
        assert checkout.purpose == "topup" and checkout.title == "شارژ کیف پول"
        assert checkout.status == "awaiting_evidence" and checkout.normal_receipt_allowed
        assert balances(session, data.actor) == {"cash": 0, "promotional": 0}
    submit(engine, setup, data, view)
    with Session(engine) as session:
        # A receipt alone never credits anything.
        assert balances(session, data.actor) == {"cash": 0, "promotional": 0}
    review = review_for(engine, view)
    decision = DecisionInput(
        action="ACCEPT", note="Bank verified", actual_amount_rial=view.expected_amount_rial
    )
    with Session(engine) as session, session.begin():
        assert read_review(session, phase2_owner.principal, review).topup_id == topup.id
        decide_review(session, phase2_owner.principal, review, decision, key="accept")
    with Session(engine) as session, session.begin():
        # A replay returns the stored outcome; a stale action is refused with no effect.
        decide_review(session, phase2_owner.principal, review, decision, key="accept")
        with pytest.raises(ValueError, match="already_decided"):
            decide_review(
                session,
                phase2_owner.principal,
                review,
                DecisionInput(action="REJECT", note="stale"),
                key="stale",
            )
        assert balances(session, data.actor) == {
            "cash": view.expected_amount_rial,
            "promotional": 100_000,
        }
        row = session.get(WalletTopup, topup.id)
        assert row.status == "credited" and row.payment_id and row.bonus_grant_id
        grant = session.get(PromotionalGrant, row.bonus_grant_id)
        assert grant.source == "topup_bonus" and grant.amount_rial == 100_000
        assert grant.expires_at is not None
        payment = session.get(AcceptedPayment, row.payment_id)
        assert payment.purpose == "TOPUP" and payment.amount_rial == view.expected_amount_rial
        checkout = payments.read_checkout(session, data.actor, view.public_token, setup.files)
        assert checkout.status == "accepted" and not checkout.normal_receipt_allowed
        events = set(session.scalars(select(OutboxEvent.event_type)))
        assert "customer.topup_credited" in events
        assert customer_wallet.successful_payments(session, data.actor.user_id) == 1
        items, _ = customer_wallet.history(session, data.actor)
        assert {item.label for item in items} == {"شارژ کیف پول", "پاداش شارژ"}


def test_topup_cash_credit_closes_without_bonus_and_second_accept_fails(
    engine, setup, data, phase2_owner
):
    configure_wallet(engine, phase2_owner, **TOPUP, **BONUS)
    topup, view = topup_attempt(engine, data.actor, 200_000 * TOMAN)
    submit(engine, setup, data, view)
    review = review_for(engine, view)
    with Session(engine) as session, session.begin():
        with pytest.raises(ValueError):
            decide_review(
                session,
                phase2_owner.principal,
                review,
                DecisionInput(action="ACCEPT", note="wrong amount", actual_amount_rial=1),
                key="bad",
            )
    with Session(engine) as session, session.begin():
        decide_review(
            session,
            phase2_owner.principal,
            review,
            DecisionInput(
                action="CASH_CREDIT", note="Bank shows less", actual_amount_toman=150_000
            ),
            key="cash",
        )
    with Session(engine) as session:
        row = session.get(WalletTopup, topup.id)
        assert row.status == "cash_credited" and row.bonus_grant_id is None
        assert balances(session, data.actor) == {"cash": 1_500_000, "promotional": 0}
        assert session.scalar(select(func.count()).select_from(PromotionalGrant)) == 0
        checkout = payments.read_checkout(session, data.actor, view.public_token, setup.files)
        assert checkout.status == "cash_credited"


def test_topup_reject_keeps_request_and_shows_reason(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **TOPUP)
    topup, view = topup_attempt(engine, data.actor, 50_000 * TOMAN)
    submit(engine, setup, data, view)
    review = review_for(engine, view)
    with Session(engine) as session, session.begin():
        decide_review(
            session,
            phase2_owner.principal,
            review,
            DecisionInput(action="REJECT", note="رسید متعلق به واریز دیگری است"),
            key="reject",
        )
    with Session(engine) as session:
        assert session.get(WalletTopup, topup.id).status == "pending"
        checkout = payments.read_checkout(session, data.actor, view.public_token, setup.files)
        assert checkout.status == "rejected"
        assert checkout.rejection_reason == "رسید متعلق به واریز دیگری است"
        assert balances(session, data.actor)["cash"] == 0
        assert session.scalar(
            select(OutboxEvent.id).where(OutboxEvent.event_type == "payment.review_completed")
        )


def test_topup_cancel_and_open_request_cap(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **TOPUP)
    topup, view = topup_attempt(engine, data.actor, 50_000 * TOMAN)
    with Session(engine) as session, session.begin():
        cancelled = customer_wallet.cancel_topup(session, data.actor, topup.id, key="c")
        assert cancelled.status == "cancelled"
        assert session.scalar(select(PaymentAttempt.status)) == "cancelled"
    with Session(engine) as session, session.begin():
        with pytest.raises(ValueError):
            customer_wallet.create_topup_attempt(session, data.actor, topup.id, key="again")
    # A receipt under review keeps the request open.
    second, view = topup_attempt(engine, data.actor, 60_000 * TOMAN)
    submit(engine, setup, data, view, key="r2")
    with Session(engine) as session, session.begin():
        with pytest.raises(ValueError):
            customer_wallet.cancel_topup(session, data.actor, second.id, key="c2")
    for amount in (70_000, 80_000):
        with Session(engine) as session, session.begin():
            customer_wallet.create_topup(
                session, data.actor, key=str(uuid4()), amount_rial=amount * TOMAN
            )
    with Session(engine) as session, session.begin():
        with pytest.raises(PermissionError):
            customer_wallet.create_topup(
                session, data.actor, key=str(uuid4()), amount_rial=90_000 * TOMAN
            )


def test_concurrent_topups_never_share_an_exact_amount(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **TOPUP)
    _, first = topup_attempt(engine, data.actor, 50_000 * TOMAN)
    _, second = topup_attempt(engine, data.recipient, 50_000 * TOMAN)
    assert first.base_remainder_rial == second.base_remainder_rial
    assert first.expected_amount_rial != second.expected_amount_rial


def test_topup_sms_auto_settlement(engine, setup, data, sms_setup, phase2_owner, monkeypatch):
    configure_wallet(engine, phase2_owner, **TOPUP, **BONUS)
    topup, view = topup_attempt(engine, data.actor, 150_000 * TOMAN, monkeypatch)
    submit(engine, setup, data, view)
    deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    with Session(engine) as session:
        row = session.get(WalletTopup, topup.id)
        assert row.status == "credited"
        payment = session.get(AcceptedPayment, row.payment_id)
        assert payment.provenance == "AUTO" and payment.purpose == "TOPUP"
        assert balances(session, data.actor) == {
            "cash": view.expected_amount_rial,
            "promotional": 150_000 * TOMAN * 500 // 10000,
        }


def test_database_refuses_topup_credit_without_payment(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **TOPUP)
    topup, _ = topup_attempt(engine, data.actor, 50_000 * TOMAN)
    with pytest.raises((DBAPIError, IntegrityError)):
        with Session(engine) as session, session.begin():
            session.execute(
                update(WalletTopup)
                .where(WalletTopup.id == topup.id)
                .values(status="credited", closed_at=func.now())
            )
    with pytest.raises(DBAPIError):
        with Session(engine) as session, session.begin():
            session.execute(
                update(WalletTopup).where(WalletTopup.id == topup.id).values(amount_rial=10)
            )


def test_concurrent_reviewers_credit_topup_once(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **TOPUP, **BONUS)
    _, view = topup_attempt(engine, data.actor, 200_000 * TOMAN)
    submit(engine, setup, data, view)
    review = review_for(engine, view)
    barrier = Barrier(2)

    def accept(key: str) -> str:
        barrier.wait()
        try:
            with Session(engine) as session, session.begin():
                decide_review(
                    session,
                    phase2_owner.principal,
                    review,
                    DecisionInput(
                        action="ACCEPT", note="ok", actual_amount_rial=view.expected_amount_rial
                    ),
                    key=key,
                )
            return "ok"
        except Exception as error:  # noqa: BLE001
            return type(error).__name__

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(accept, ["a", "b"]))
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(AcceptedPayment)) == 1
        assert session.scalar(select(func.count()).select_from(PromotionalGrant)) == 1
        assert balances(session, data.actor)["cash"] == view.expected_amount_rial


# ---------------------------------------------------------------- transfers


def test_transfer_cash_only_with_limits_and_audit(engine, setup, data, phase2_owner):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=300_000 * TOMAN, promotional=500_000 * TOMAN)
        with pytest.raises(customer_wallet.WalletFeatureUnavailable):
            customer_wallet.resolve_transfer_recipient(session, data.actor, 222)
    configure_wallet(engine, phase2_owner, **TRANSFER)
    with Session(engine) as session, session.begin():
        with pytest.raises(LookupError):
            customer_wallet.resolve_transfer_recipient(session, data.actor, 111)  # self
        with pytest.raises(LookupError):
            customer_wallet.resolve_transfer_recipient(session, data.actor, 999_999)
        recipient = customer_wallet.resolve_transfer_recipient(session, data.actor, 222)
        assert recipient.user_id == data.recipient.user_id
    for amount, error in ((500 * TOMAN, customer_wallet.TransferLimit),):
        with Session(engine) as session, session.begin():
            with pytest.raises(error):
                customer_wallet.create_transfer(
                    session,
                    data.actor,
                    key=str(uuid4()),
                    recipient_telegram_id=222,
                    amount_rial=amount,
                )
    with Session(engine) as session, session.begin():
        view = customer_wallet.create_transfer(
            session, data.actor, key="t1", recipient_telegram_id=222, amount_rial=200_000 * TOMAN
        )
        assert view.recipient_telegram_id == 222
    with Session(engine) as session, session.begin():
        # Same key replays, never debits twice.
        customer_wallet.create_transfer(
            session, data.actor, key="t1", recipient_telegram_id=222, amount_rial=200_000 * TOMAN
        )
        assert balances(session, data.actor) == {
            "cash": 100_000 * TOMAN,
            "promotional": 500_000 * TOMAN,
        }
        assert balances(session, data.recipient)["cash"] == 200_000 * TOMAN
        # Promotional credit is never transferable: only 100,000 toman cash remains.
        with pytest.raises(ValueError):
            customer_wallet.create_transfer(
                session,
                data.actor,
                key="t2",
                recipient_telegram_id=222,
                amount_rial=150_000 * TOMAN,
            )
    with Session(engine) as session, session.begin():
        customer_wallet.create_transfer(
            session, data.actor, key="t3", recipient_telegram_id=222, amount_rial=10_000 * TOMAN
        )
    with Session(engine) as session, session.begin():
        with pytest.raises(customer_wallet.TransferLimit):  # daily count of 2 reached
            customer_wallet.create_transfer(
                session,
                data.actor,
                key="t4",
                recipient_telegram_id=222,
                amount_rial=10_000 * TOMAN,
            )
        assert session.scalar(select(func.count()).select_from(WalletTransfer)) == 2
        items, _ = customer_wallet.history(session, data.recipient)
        assert items[0].label == "دریافت از کاربر دیگر" and items[0].signed_rial > 0
        assert "customer.transfer_received" in set(session.scalars(select(OutboxEvent.event_type)))


def test_transfer_to_blocked_recipient_is_refused(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **TRANSFER)
    with Session(engine) as session, session.begin():
        credit(session, data, cash=100_000 * TOMAN)
        set_block(
            session,
            phase2_owner.principal,
            key="b",
            user_id=data.recipient.user_id,
            blocked=True,
            reason="test",
        )
    with Session(engine) as session, session.begin():
        with pytest.raises(LookupError):
            customer_wallet.create_transfer(
                session,
                data.actor,
                key="t",
                recipient_telegram_id=222,
                amount_rial=10_000 * TOMAN,
            )


def test_concurrent_transfers_never_overspend(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **{**TRANSFER, "transfer_daily_count": 10})
    with Session(engine) as session, session.begin():
        credit(session, data, cash=150_000 * TOMAN)
    barrier = Barrier(3)

    def send(key: str) -> bool:
        barrier.wait()
        try:
            with Session(engine) as session, session.begin():
                customer_wallet.create_transfer(
                    session,
                    data.actor,
                    key=key,
                    recipient_telegram_id=222,
                    amount_rial=100_000 * TOMAN,
                )
            return True
        except Exception:  # noqa: BLE001
            return False

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(send, ["x", "y", "z"]))
    assert results.count(True) == 1
    with Session(engine) as session:
        assert balances(session, data.actor)["cash"] == 50_000 * TOMAN


def test_admin_reversal_only_when_recipient_still_holds_cash(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **TRANSFER)
    with Session(engine) as session, session.begin():
        credit(session, data, cash=100_000 * TOMAN)
        transfer = customer_wallet.create_transfer(
            session, data.actor, key="t", recipient_telegram_id=222, amount_rial=50_000 * TOMAN
        )
    with Session(engine) as session, session.begin():
        customer_wallet.reverse_transfer(
            session, phase2_owner.principal, transfer.id, key="r", reason="wrong recipient"
        )
    with Session(engine) as session, session.begin():
        assert balances(session, data.actor)["cash"] == 100_000 * TOMAN
        assert balances(session, data.recipient)["cash"] == 0
        with pytest.raises(ValueError):
            customer_wallet.reverse_transfer(
                session, phase2_owner.principal, transfer.id, key="r2", reason="again"
            )
    # Spent cash is never clawed back into a negative balance.
    with Session(engine) as session, session.begin():
        second = customer_wallet.create_transfer(
            session, data.actor, key="t2", recipient_telegram_id=222, amount_rial=50_000 * TOMAN
        )
    configure_wallet(engine, phase2_owner, **TRANSFER)
    with Session(engine) as session, session.begin():
        customer_wallet.create_transfer(
            session,
            data.recipient,
            key="back",
            recipient_telegram_id=111,
            amount_rial=40_000 * TOMAN,
        )
    with Session(engine) as session, session.begin():
        with pytest.raises(ValueError):
            customer_wallet.reverse_transfer(
                session, phase2_owner.principal, second.id, key="r3", reason="too late"
            )


# ---------------------------------------------------------------- acknowledgment and support


def _attempt_id(engine, view) -> UUID:
    with Session(engine) as session:
        return session.scalar(
            select(PaymentAttempt.id).where(PaymentAttempt.public_token == view.public_token)
        )


def test_acknowledgement_reading_time_threshold_and_settings(
    engine, setup, data, phase2_owner, db_clock
):
    with Session(engine) as session, session.begin():
        save_configuration(
            session,
            phase2_owner.principal,
            key="ack",
            data=CheckoutConfiguration(
                acknowledgement_seconds=1, acknowledgement_success_threshold=2
            ),
        )
        _, view = attempt(session, data)
    attempt_id = _attempt_id(engine, view)
    with Session(engine) as session:
        with pytest.raises(checkout_experience.AcknowledgementRequired):
            checkout_experience.require_acknowledged(session, data.actor.user_id, attempt_id)
    with Session(engine) as session, session.begin():
        state = checkout_experience.present_acknowledgement(session, data.actor, attempt_id)
        assert state.required and state.seconds == 1 and not state.acknowledged
    with Session(engine) as session, session.begin():
        with pytest.raises(checkout_experience.AcknowledgementRequired):
            checkout_experience.acknowledge(session, data.actor, attempt_id)
    with Session(engine) as session, session.begin():
        # Repeat visits keep the original start time instead of restarting the timer.
        checkout_experience.present_acknowledgement(session, data.actor, attempt_id)
    db_clock.advance(1.1)
    with Session(engine) as session, session.begin():
        assert checkout_experience.acknowledge(session, data.actor, attempt_id).acknowledged
        checkout_experience.require_acknowledged(session, data.actor.user_id, attempt_id)
        # Another customer cannot touch this attempt.
        with pytest.raises(LookupError):
            checkout_experience.present_acknowledgement(session, data.recipient, attempt_id)


def test_acknowledgement_disabled_or_threshold_reached(engine, setup, data, phase2_owner):
    with Session(engine) as session, session.begin():
        save_configuration(
            session,
            phase2_owner.principal,
            key="off",
            data=CheckoutConfiguration(acknowledgement_seconds=0),
        )
        _, view = attempt(session, data)
    attempt_id = _attempt_id(engine, view)
    with Session(engine) as session, session.begin():
        assert not checkout_experience.present_acknowledgement(
            session, data.actor, attempt_id
        ).required
        checkout_experience.require_acknowledged(session, data.actor.user_id, attempt_id)
        # Only verified bank payments count toward the threshold.
        assert customer_wallet.successful_payments(session, data.actor.user_id) == 0


def test_support_handoff_is_owner_bound_and_opaque(engine, setup, data):
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
    attempt_id = _attempt_id(engine, view)
    with Session(engine) as session, session.begin():
        token = checkout_experience.create_support_handoff(session, data.actor, attempt_id)
        assert str(attempt_id) not in token and len(token) == 24
    with Session(engine) as session:
        assert checkout_experience.resolve_support_handoff(session, data.actor, token) == attempt_id
        for actor, value in (
            (data.recipient, token),
            # A changed last character (never a no-op when the token already ends in "x").
            (data.actor, token[:-1] + ("y" if token.endswith("x") else "x")),
            (data.actor, "not-a-token-at-all-0000"),
        ):
            with pytest.raises(LookupError):
                checkout_experience.resolve_support_handoff(session, actor, value)


def test_account_summary_counts_history_and_current_state(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **TRANSFER)
    with Session(engine) as session, session.begin():
        credit(session, data, cash=100_000 * TOMAN)
        customer_wallet.create_transfer(
            session, data.actor, key="t", recipient_telegram_id=222, amount_rial=10_000 * TOMAN
        )
    with Session(engine) as session:
        summary = customer_wallet.account_summary(session, data.actor)
        assert summary.telegram_id == 111 and summary.total_purchase_rial == 0
        assert summary.transactions == 2  # synthetic credit + transfer
        assert summary.active_services == summary.subscriptions_created == 0
        assert (
            customer_wallet.account_summary(
                session, VerifiedCustomerPrincipal(data.recipient.user_id)
            ).transactions
            == 1
        )
