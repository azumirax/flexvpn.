# ruff: noqa: F811
"""Owner decisions 2026-12-02: cancelling an unpaid payment, abandoned orders closing on their
own, a discount share reserved until payment, and commission on real top-up money."""

from uuid import uuid4

import pytest
from paid_fixtures import availability
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data, make_order  # noqa: F401
from test_payments import configure, setup, submit  # noqa: F401
from test_phase6_wallet import TOPUP, configure_wallet, review_for, topup_attempt
from test_promotions_controls import apply, discount, fund, settle
from test_sms_settlement import sms_setup  # noqa: F401

from flexvpn import orders, payments, promotions, referrals
from flexvpn.models import (
    DiscountCode,
    DiscountRedemption,
    PaymentAttempt,
    ReferralCommission,
    ServiceOrder,
    WalletAccount,
    WalletHold,
)
from flexvpn.payment_review import DecisionInput, decide_review
from flexvpn.wallet import read_wallets

pytestmark = pytest.mark.integration
WALLET = 100_000  # part of a 500,001 rial order paid from the wallet; the rest by card


def _mixed_order(engine, data, phase2_owner, **limits):
    with Session(engine) as s, s.begin():
        discount(s, phase2_owner, **limits)
        credit(s, data, cash=WALLET)
        order = make_order(s, data)
        apply(s, data, order.id)
        fund(s, data, order.id)
        view = payments.create_attempt(
            s, data.actor, order.id, key=str(uuid4()), verification=availability(s, order.id)
        )
    return order.id, view


def test_cancel_releases_wallet_stock_discount_and_payment_page(engine, setup, data, phase2_owner):
    order_id, view = _mixed_order(engine, data, phase2_owner, max_total_uses=1)
    with Session(engine) as s:
        assert read_wallets(s, data.actor)[0].available_balance_rial == 0  # held, not debited
    with Session(engine) as s, s.begin():
        other = make_order(s, data)
        with pytest.raises(ValueError, match="exhausted"):  # the only share is taken
            apply(s, data, other.id)
    with Session(engine) as s, s.begin():
        orders.close_order(s, data.actor, order_id, key="cancel")
        orders.close_order(s, data.actor, order_id, key="cancel")  # a double tap replays
    with Session(engine) as s:
        assert s.get(ServiceOrder, order_id).status == "cancelled"
        assert {h.status for h in s.scalars(select(WalletHold))} == {"released"}
        assert read_wallets(s, data.actor)[0].available_balance_rial == WALLET
        attempt = s.scalar(select(PaymentAttempt).where(PaymentAttempt.order_id == order_id))
        assert attempt.status == "cancelled"
        checkout = payments.read_checkout(s, data.actor, view.public_token, setup.files)
        assert not checkout.normal_receipt_allowed  # the old payment page is closed
    with Session(engine) as s, s.begin():
        apply(s, data, other.id)  # the released share is usable again


def test_cancel_is_refused_while_a_receipt_waits_for_review(engine, setup, data, phase2_owner):
    order_id, view = _mixed_order(engine, data, phase2_owner)
    submit(engine, setup, data, view)
    with Session(engine) as s, s.begin(), pytest.raises(orders.ReceiptUnderReview):
        orders.close_order(s, data.actor, order_id, key="cancel")
    with Session(engine) as s:
        assert s.get(ServiceOrder, order_id).status == "reserved"
        assert {h.status for h in s.scalars(select(WalletHold))} == {"active"}


def test_abandoned_order_closes_after_its_late_window(engine, setup, data, phase2_owner, db_clock):
    configure(engine, phase2_owner, window_seconds=60, late_window_seconds=600)
    db_clock.freeze()
    order_id, _ = _mixed_order(engine, data, phase2_owner, max_total_uses=1)
    db_clock.advance(61)
    with Session(engine) as s, s.begin():
        from flexvpn.payment_matching import maintenance

        maintenance(s)  # the window expired, but a late payment is still possible
    with Session(engine) as s:
        assert s.get(ServiceOrder, order_id).status == "reserved"
    db_clock.advance(3600)
    with Session(engine) as s, s.begin():
        assert orders.expire_abandoned_orders(s) == 1
        assert orders.expire_abandoned_orders(s) == 0
    with Session(engine) as s, s.begin():
        assert s.get(ServiceOrder, order_id).status == "invalidated"
        assert {h.status for h in s.scalars(select(WalletHold))} == {"released"}
        assert read_wallets(s, data.actor)[0].available_balance_rial == WALLET
        apply(s, data, make_order(s, data).id)  # the discount share returned


def test_reserved_discount_holds_even_if_the_code_ends_before_payment(
    engine, setup, data, phase2_owner
):
    with Session(engine) as s, s.begin():
        discount(s, phase2_owner, max_total_uses=1, max_uses_per_user=1)
        credit(s, data, cash=1_000_000)
        order = make_order(s, data)
        apply(s, data, order.id)
        fund(s, data, order.id)
        s.execute(DiscountCode.__table__.update().values(enabled=False))  # disabled meanwhile
    with Session(engine) as s, s.begin():
        settle(s, data, order.id)
    with Session(engine) as s:
        assert s.get(ServiceOrder, order.id).status == "paid"
        assert s.get(ServiceOrder, order.id).discount_amount_rial == 50_000
        assert s.scalar(select(DiscountRedemption.order_id)) == order.id


def test_wallet_money_from_a_bank_topup_earns_commission(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **TOPUP)
    with Session(engine) as s, s.begin():
        referrals.assign_referrer(s, data.actor, referrals.invitation(s, data.recipient))
        referrals.publish_rate(
            s, phase2_owner.principal, key="rate", data=referrals.ReferralRateInput(rate_bps=1000)
        )
    _, view = topup_attempt(engine, data.actor, 400_000)
    submit(engine, setup, data, view)
    with Session(engine) as s, s.begin():
        decide_review(
            s,
            phase2_owner.principal,
            review_for(engine, view),
            DecisionInput(action="ACCEPT", note="ok", actual_amount_rial=view.expected_amount_rial),
            key="accept",
        )
        credit(s, data, cash=200_000)  # unverified cash beside it never counts
        order = make_order(s, data)
        fund(s, data, order.id)
        settle(s, data, order.id)
        commission = s.get(ReferralCommission, order.id)
        assert commission.base_rial == view.expected_amount_rial  # the real top-up money only
        assert commission.amount_rial == view.expected_amount_rial // 10
        cash = s.scalar(
            select(WalletAccount).where(
                WalletAccount.user_id == order.purchaser_user_id, WalletAccount.source == "cash"
            )
        )
        assert promotions.eligible_cash(s, cash) == 0  # the top-up money is spent


@pytest.mark.parametrize("manual", [True, False])
def test_receipt_review_text_follows_the_approval_mode(
    engine, setup, data, sms_setup, phase2_owner, db_clock, manual
):
    """Automatic approval off: the receipt goes to admins at once and never says an SMS is
    missing. On: it goes at the deadline with «پیامک واریز با این مبلغ شناسایی نشد»."""
    from flexvpn.models import OutboxEvent, PaymentReview
    from flexvpn.payment_matching import maintenance, reevaluate_attempt
    from flexvpn.sms_config import SmsPolicyInput, publish_sms_policy

    configure(engine, phase2_owner, window_seconds=60, sms_grace_seconds=0)
    if manual:
        with Session(engine) as s, s.begin():
            publish_sms_policy(
                s, phase2_owner.principal, SmsPolicyInput(verification_mode="MANUAL")
            )
    db_clock.freeze()
    _, view = _mixed_order(engine, data, phase2_owner)
    submit(engine, setup, data, view)
    with Session(engine) as s, s.begin():
        reevaluate_attempt(s, s.scalar(select(PaymentAttempt.id)))
    with Session(engine) as s:
        notices = select(OutboxEvent).where(OutboxEvent.event_type == "payment.review_required")
        assert (s.scalar(notices) is not None) == manual  # automatic waits for the SMS
    db_clock.advance(61)
    with Session(engine) as s, s.begin():
        maintenance(s)
    with Session(engine) as s:
        assert s.scalar(notices) is not None
        reasons = s.scalar(select(PaymentReview.reasons))
        assert "ATTEMPT_EXPIRED" in reasons and ("NO_SMS" in reasons) != manual


def test_a_card_sets_its_bank_sms_format_and_never_silently_changes_it(
    engine, setup, phase2_owner
):
    """Owner decision 2026-12-02: a card names its bank's SMS structure. A bank without one gets
    it in SHADOW; the same one is accepted; another one is refused with a clear error; an
    ambiguous template is never saved."""
    from pydantic import ValidationError

    from flexvpn.admin_directory import ManagementError
    from flexvpn.bank_parsers import StructuredProfile
    from flexvpn.models import BankParser
    from flexvpn.sms_config import set_bank_sms_format

    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        assert s.get(BankParser, setup.bank) is None
        set_bank_sms_format(s, owner, setup.bank, parser_key="mellat")
        set_bank_sms_format(s, owner, setup.bank, parser_key="mellat")  # the same: no change
        parser = s.get(BankParser, setup.bank)
        assert (parser.parser_key, parser.mode) == ("mellat", "SHADOW")
        with pytest.raises(ManagementError, match="sms_format_conflict"):
            set_bank_sms_format(s, owner, setup.bank, parser_key="tejarat")
        assert s.get(BankParser, setup.bank).parser_key == "mellat"
    with pytest.raises(ValidationError):  # no deposit word: ambiguous, never saved
        StructuredProfile(template="{account} {amount} {date} {time}", unit="RIAL")
