# ruff: noqa: F811
"""Stage 2 (#49): permanent order, top-up and payment-attempt history.

Viewing history never creates an order, attempt, reservation, receipt or idempotency record;
only the current live attempt reopens the payment page; under-review and expired payments
never offer to pay an old amount; every read is scoped to the verified purchaser. Synthetic
data only.
"""

import asyncio
from uuid import uuid4

import pytest
from bot_harness import Harness, detached_routers, fsm_storage  # noqa: F401
from paid_fixtures import availability
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_orders_wallet import data, make_order  # noqa: F401
from test_payment_decisions import review_for
from test_payments import attempt, configure, expired, setup, submit  # noqa: F401
from test_phase6_wallet import TOPUP, configure_wallet
from test_review_customer_reason import INTERNAL, rejected

from flexvpn import customer_history, customer_wallet, paid_checkout, payments
from flexvpn.customer_history import order_kind, target_state
from flexvpn.models import (
    AmountReservation,
    CustomerPaymentSession,
    IdempotencyRecord,
    LatePaymentClaim,
    PaymentAttempt,
    PaymentReceipt,
    ServiceOrder,
    SupportTicket,
    WalletHold,
    WalletTopup,
)
from flexvpn.telegram_bot.callbacks import pack_uuid
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.routers import commerce
from flexvpn.telegram_bot.ui import money_toman

pytestmark = pytest.mark.integration
PAYER, OTHER = 111, 222  # Telegram IDs of the `data` fixture's actor and recipient
REASON = "مبلغ رسید با مبلغ سفارش یکسان نیست."
WRITES = (
    ServiceOrder,
    PaymentAttempt,
    AmountReservation,
    WalletHold,
    PaymentReceipt,
    LatePaymentClaim,
    IdempotencyRecord,
    WalletTopup,
    SupportTicket,
)


def counts(engine) -> dict[str, int]:
    with Session(engine) as s:
        return {
            model.__tablename__: s.scalar(select(func.count()).select_from(model))
            for model in WRITES
        }


def aid(engine, view):
    with Session(engine) as s:
        return s.scalar(
            select(PaymentAttempt.id).where(PaymentAttempt.public_token == view.public_token)
        )


def domain(engine, bootstrap_config, setup) -> BotDomain:
    return BotDomain(engine, bootstrap_config, files=setup.files)


def detail_callback(order_id) -> str:
    return f"oh-o:{pack_uuid(order_id)}:a0"


def markup(h: Harness) -> list[dict]:
    for call in reversed(h.session.calls):
        value = call.params.get("reply_markup")
        if call.method in ("SendMessage", "EditMessageText", "SendPhoto") and value:
            return [item for row in value.get("inline_keyboard", []) for item in row]
    return []


def web_apps(h: Harness) -> list[str]:
    return [item["web_app"]["url"] for item in markup(h) if item.get("web_app")]


def test_order_classification_uses_kind_parties_and_gift_records():
    me, friend = uuid4(), uuid4()
    assert order_kind("purchase", me, me, False) == "purchase"
    assert order_kind("renewal", me, me, False) == "renewal"
    assert order_kind("purchase", me, friend, False) == "gift_purchase"
    assert order_kind("purchase", me, me, True) == "gift_purchase"
    assert order_kind("renewal", me, friend, False) == "gift_renewal"
    assert order_kind("renewal", me, friend, True) == "gift_renewal"


def test_delivery_review_and_late_review_have_their_own_state():
    assert target_state("paid", "order", None, "manual_review") == "manual_review"
    assert target_state("paid", "order", None, "delivered") == "delivered"
    assert target_state("paid", "order", None, "pending") == "paid"
    assert target_state("cancelled", "order", None) == "closed"
    assert target_state("expired", "topup", None) == "lapsed"
    for state in ("manual_review", "late_review"):
        assert state in commerce.PAYMENT_STATES


def test_49_receipt_under_review_is_recoverable_after_start_and_restart(
    engine, setup, data, bootstrap_config, fsm_storage
):
    """The #49 report: a receipt was sent, the chat moved on; the order must be findable."""
    bot_domain = domain(engine, bootstrap_config, setup)
    with Session(engine) as s, s.begin():
        order, view = attempt(s, data)
    submit(engine, setup, data, view)
    before = counts(engine)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        await h.text(PAYER, "/start")
        await h.restart()  # a new bot process: no screen or state from before survives
        await h.press(PAYER, "menu:history")
        assert "سفارش‌ها و پرداخت‌های من" in h.last_text()
        assert detail_callback(order.id) in h.buttons()
        await h.press(PAYER, detail_callback(order.id))
        text = h.last_text()
        assert "رسید در حال بررسی" in text and "پرداخت دوباره لازم نیست" in text
        assert "رسید (عادی): ارسال شد" in text
        # Under review: no payment page and no button that could start another payment.
        assert web_apps(h) == []
        assert not [b for b in h.buttons() if b.startswith(("pay:", "payf:", "pay-late:"))]
        assert f"oh-s:{pack_uuid(aid(engine, view))}" in h.buttons()
        await h.press(PAYER, detail_callback(order.id))  # «بررسی دوباره وضعیت»
        assert "رسید در حال بررسی" in h.last_text()

    asyncio.run(scenario())
    assert counts(engine) == before


def test_live_attempt_reopens_the_same_page_and_viewing_writes_nothing(
    engine, setup, data, bootstrap_config, fsm_storage
):
    bot_domain = domain(engine, bootstrap_config, setup)
    with Session(engine) as s, s.begin():
        order, view = attempt(s, data)
    detail = bot_domain.order_history(data.actor, order.id)
    assert (detail.state, detail.open_token, detail.open_attempt_id) == (
        "awaiting",
        view.public_token,
        aid(engine, view),
    )
    before = counts(engine)
    sessions_before = _payment_sessions(engine)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        for _ in range(2):
            await h.press(PAYER, detail_callback(order.id))
            urls = web_apps(h)
            assert len(urls) == 1 and f"checkout={view.public_token}" in urls[0]
            text = h.last_text()
            assert "مبلغ دقیق، شماره کارت و مهلت را در صفحه پرداخت ببینید" in text
            assert money_toman(view.expected_amount_rial) not in text
            assert not [b for b in h.buttons() if b.startswith(("pay:", "payf:"))]

    asyncio.run(scenario())
    assert counts(engine) == before
    assert _payment_sessions(engine) == sessions_before


def _payment_sessions(engine) -> int:
    with Session(engine) as s:
        return s.scalar(select(func.count()).select_from(CustomerPaymentSession))


def test_expired_amount_is_never_shown_as_payable(
    engine, setup, data, phase2_owner, bootstrap_config, fsm_storage
):
    bot_domain = domain(engine, bootstrap_config, setup)
    order, view = expired(engine, data, phase2_owner)
    detail = bot_domain.order_history(data.actor, order.id)
    assert detail.state == "expired" and detail.open_token is None
    before = counts(engine)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        await h.press(PAYER, detail_callback(order.id))
        text = h.last_text()
        assert "مبلغ قبلی را واریز نکنید" in text and "این مبلغ دیگر قابل واریز نیست" in text
        assert web_apps(h) == []
        buttons = h.buttons()
        # Only the explicit late claim (window open) and an explicit fresh payment.
        assert f"pay-late:{pack_uuid(order.id)}" in buttons
        assert f"pay:{pack_uuid(order.id)}" in buttons

    asyncio.run(scenario())
    assert counts(engine) == before


def test_every_previous_attempt_is_listed_and_only_the_current_one_reopens(
    engine, setup, data, phase2_owner, bootstrap_config, fsm_storage
):
    bot_domain = domain(engine, bootstrap_config, setup)
    order, first = expired(engine, data, phase2_owner)
    configure(engine, phase2_owner, window_seconds=900)
    with Session(engine) as s, s.begin():
        second = payments.create_attempt(
            s, data.actor, order.id, key=str(uuid4()), verification=availability(s, order.id)
        )
    detail = bot_domain.order_history(data.actor, order.id)
    assert [(a.id, a.number, a.state) for a in detail.attempts] == [
        (aid(engine, second), 2, "awaiting"),
        (aid(engine, first), 1, "expired"),
    ]
    assert [a.amount_rial for a in detail.attempts] == [
        second.expected_amount_rial,
        first.expected_amount_rial,
    ]
    assert (
        detail.open_attempt_id == aid(engine, second) and detail.open_token == second.public_token
    )
    before = counts(engine)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        await h.press(PAYER, detail_callback(order.id))
        history = f"oh-p:o{pack_uuid(order.id)}:a0:0"
        assert history in h.buttons()
        assert [f"checkout={second.public_token}" in url for url in web_apps(h)] == [True]
        await h.press(PAYER, history)
        text = h.last_text()
        assert "پرداخت 2" in text and "پرداخت 1" in text
        assert text.count("این مبلغ دیگر قابل واریز نیست") == 1
        assert web_apps(h) == []  # the attempts list never offers a payment page

    asyncio.run(scenario())
    assert counts(engine) == before


def test_rejection_shows_the_customer_reason_never_the_internal_note(
    engine, setup, data, phase2_owner, bootstrap_config, fsm_storage, monkeypatch
):
    bot_domain = domain(engine, bootstrap_config, setup)
    _, view = rejected(
        engine,
        setup,
        data,
        phase2_owner.principal,
        monkeypatch,
        note=INTERNAL,
        customer_reason=REASON,
    )
    with Session(engine) as s:
        order_id = s.get(PaymentAttempt, aid(engine, view)).order_id
    detail = bot_domain.order_history(data.actor, order_id)
    assert detail.state == "rejected" and detail.latest.reason == REASON
    assert bot_domain.order_detail(data.actor, order_id).reason == REASON

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        await h.press(PAYER, detail_callback(order_id))
        await h.press(PAYER, f"oh-p:o{pack_uuid(order_id)}:a0:0")
        await h.press(PAYER, "menu:history")
        shown = " ".join(h.session.texts())
        assert REASON in shown and "internal-only-note-5519" not in shown

    asyncio.run(scenario())


def test_foreign_and_malformed_ids_reveal_nothing(
    engine, setup, data, bootstrap_config, fsm_storage
):
    bot_domain = domain(engine, bootstrap_config, setup)
    with Session(engine) as s, s.begin():
        order, view = attempt(s, data)
    submit(engine, setup, data, view)
    with pytest.raises(LookupError):
        bot_domain.order_history(data.recipient, order.id)
    with pytest.raises(LookupError):
        bot_domain.history_support(data.recipient, aid(engine, view))
    assert bot_domain.history_page(data.recipient, "a", 0) == ([], False)
    before = counts(engine)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        foreign = [
            detail_callback(order.id),
            f"oh-t:{pack_uuid(order.id)}:a0",
            f"oh-p:o{pack_uuid(order.id)}:a0:0",
            f"oh-s:{pack_uuid(aid(engine, view))}",
            f"oh-o:{pack_uuid(uuid4())}:a0",
            "oh-o:x:a0",
            f"oh-o:{pack_uuid(order.id)}:z9",
            "oh:a:1000",
            "oh:q:0",
            "oh:a:-1",
        ]
        for value in foreign:
            start = len(h.session.calls)
            await h.press(OTHER, value)
            calls = h.session.calls[start:]
            answers = [c for c in calls if c.method == "AnswerCallbackQuery"]
            assert len(answers) == 1 and answers[0].params.get("show_alert") is True, value
            assert [c.method for c in calls] == ["AnswerCallbackQuery"], value
        # The foreign support link left no payment-ticket state behind.
        from aiogram.fsm.storage.base import StorageKey

        key = StorageKey(bot_id=h.bot.id, chat_id=OTHER, user_id=OTHER)
        assert await h.storage.get_state(key) is None
        await h.press(OTHER, "menu:history")
        assert "هنوز سفارش یا درخواست شارژی ثبت نکرده‌اید" in h.last_text()

    asyncio.run(scenario())
    assert counts(engine) == before


def test_own_attempt_support_links_the_ticket_to_that_attempt(
    engine, setup, data, bootstrap_config, fsm_storage
):
    bot_domain = domain(engine, bootstrap_config, setup)
    with Session(engine) as s, s.begin():
        order, view = attempt(s, data)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        await h.press(PAYER, f"oh-s:{pack_uuid(aid(engine, view))}")
        assert "پشتیبانی پرداخت" in h.last_text()
        await h.text(PAYER, "پول را واریز کردم ولی رسید ارسال نشد")

    asyncio.run(scenario())
    with Session(engine) as s:
        ticket = s.scalar(select(SupportTicket))
        assert ticket is not None and ticket.payment_attempt_id == aid(engine, view)


def test_gift_order_belongs_to_the_purchaser_without_recipient_details(
    engine, setup, data, bootstrap_config, fsm_storage
):
    bot_domain = domain(engine, bootstrap_config, setup)
    # Separate transactions: one transaction gives both orders the same created_at, and the
    # newest-first tiebreak by random id would then make the expected order a coin flip.
    with Session(engine) as s, s.begin():
        gift = make_order(s, data, gift=True)
    with Session(engine) as s, s.begin():
        own = make_order(s, data)
    items, more = bot_domain.history_page(data.actor, "a", 0)
    assert [(i.id, i.kind) for i in items] == [(own.id, "purchase"), (gift.id, "gift_purchase")]
    assert not more
    # The recipient's own history stays private to their own purchases.
    assert bot_domain.history_page(data.recipient, "a", 0) == ([], False)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        await h.press(PAYER, detail_callback(gift.id))
        text = h.last_text()
        assert "خرید هدیه" in text
        assert "222" not in text and "u222" not in text

    asyncio.run(scenario())


def test_pagination_is_complete_unique_newest_first_and_bounded(
    engine, setup, data, phase2_owner, bootstrap_config
):
    bot_domain = domain(engine, bootstrap_config, setup)
    configure_wallet(engine, phase2_owner, **TOPUP)
    expected = []
    for index in range(10):
        with Session(engine) as s, s.begin():
            if index % 3 == 0:
                expected.append(make_order(s, data).id)
            else:
                topup = customer_wallet.create_topup(
                    s, data.actor, key=str(uuid4()), amount_rial=(100_000 + index) * 10
                )
                # Closed requests stay in history (and keep the open-request limit free).
                customer_wallet.cancel_topup(s, data.actor, topup.id, key=str(uuid4()))
                expected.append(topup.id)
    expected.reverse()
    first, more = bot_domain.history_page(data.actor, "a", 0)
    second, last = bot_domain.history_page(data.actor, "a", 1)
    assert more and not last and len(first) == 8 and len(second) == 2
    assert [i.id for i in first + second] == expected
    stamps = [(i.created_at, i.id) for i in first + second]
    assert stamps == sorted(stamps, reverse=True)
    topups, _ = bot_domain.history_page(data.actor, "t", 0)
    assert len(topups) == 6 and {i.source for i in topups} == {"topup"}  # no five-item cap
    orders, _ = bot_domain.history_page(data.actor, "o", 0)
    assert len(orders) == 4 and {i.source for i in orders} == {"order"}
    assert bot_domain.history_page(data.actor, "a", 5) == ([], False)
    for page, kind in ((customer_history.MAX_PAGE + 1, "a"), (-1, "a"), (0, "x")):
        with pytest.raises(ValueError):
            bot_domain.history_page(data.actor, kind, page)


def test_top_up_history_detail_and_old_wallet_entry(
    engine, setup, data, phase2_owner, bootstrap_config, fsm_storage
):
    bot_domain = domain(engine, bootstrap_config, setup)
    configure_wallet(engine, phase2_owner, **TOPUP)
    topups = []
    for index in range(6):
        with Session(engine) as s, s.begin():
            topup = customer_wallet.create_topup(
                s, data.actor, key=str(uuid4()), amount_rial=1_000_000
            )
            if index:  # older requests closed; history still lists every one of them
                customer_wallet.cancel_topup(s, data.actor, topup.id, key=str(uuid4()))
            topups.append(topup)
    before = counts(engine)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        await h.press(PAYER, "wallet:topups")  # the old wallet button: all six, paginated list
        listed = [b for b in h.buttons() if b.startswith("oh-t:")]
        assert len(listed) == 6
        await h.press(PAYER, listed[-1])
        assert "شارژ کیف پول" in h.last_text()
        assert f"tu-pay:{pack_uuid(topups[0].id)}" in h.buttons()
        await h.press(PAYER, f"tu-st:{pack_uuid(topups[0].id)}")  # old status button
        assert "هنوز پرداختی ثبت نشده است" in h.last_text()

    asyncio.run(scenario())
    assert counts(engine) == before


def test_stale_payment_tap_on_an_order_under_review_replays_the_same_attempt(
    engine, setup, data, phase2_owner, bootstrap_config, db_clock
):
    """A receipt sent in time keeps its attempt after the deadline; an old «پرداخت» button
    replays it through the bot's per-generation key instead of quoting a new amount."""
    bot_domain = domain(engine, bootstrap_config, setup)
    configure(engine, phase2_owner, window_seconds=1)
    db_clock.freeze()
    with Session(engine) as s, s.begin():
        order = make_order(s, data)
    key = bot_domain._attempt_key(data.actor, order.id)
    with Session(engine) as s, s.begin():
        from flexvpn import orders

        orders.reserve_funding(
            s,
            data.actor,
            order.id,
            key=str(uuid4()),
            mode="cash",
            verification=availability(s, order.id),
        )
        view = payments.create_attempt(
            s, data.actor, order.id, key=key, verification=availability(s, order.id)
        )
    submit(engine, setup, data, view)
    db_clock.advance(1.05)  # past the deadline, receipt still under review
    assert bot_domain.order_history(data.actor, order.id).state == "in_review"
    assert bot_domain._attempt_key(data.actor, order.id) == key
    before = counts(engine)
    replayed = asyncio.run(
        paid_checkout.create_bank_attempt(
            engine, data.actor, order.id, key=bot_domain._attempt_key(data.actor, order.id)
        )
    )
    assert replayed.public_token == view.public_token
    assert counts(engine) == before
    assert review_for(engine, view) is not None
