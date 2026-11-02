# ruff: noqa: F811
"""Stage 4A (#51): shorter checkout without hidden debits or duplicate orders.

The plan screen carries the payment buttons (full card-to-card first, cash right below, other
sources after); one tap creates the order and funds it exactly as shown, or refuses before any
hold when the price, plan version or any wallet part changed. Synthetic data only; provider
verification is replaced by database-time evidence (no network).
"""

import asyncio
from datetime import timedelta

import pytest
from bot_harness import Harness, detached_routers, fsm_storage  # noqa: F401
from paid_fixtures import no_provider_io  # noqa: F401
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data, make_order  # noqa: F401
from test_payments import setup  # noqa: F401

from flexvpn import orders
from flexvpn.models import (
    CheckoutOffer,
    IdempotencyRecord,
    OrderFunding,
    PaymentAttempt,
    ServiceOrder,
    WalletHold,
)
from flexvpn.telegram_bot.callbacks import pack_uuid
from flexvpn.telegram_bot.domain import BotDomain, OfferExpired
from flexvpn.wallet import read_wallets

pytestmark = pytest.mark.integration
PAYER, OTHER = 111, 222
PRICE = 500_001  # catalog_seed plan price (rial)


def domain(engine, bootstrap_config, setup) -> BotDomain:
    return BotDomain(engine, bootstrap_config, files=setup.files)


def rows(h: Harness) -> list[tuple[str, str]]:
    """(label, callback or web_app url) of the latest screen, in display order."""
    for call in reversed(h.session.calls):
        markup = call.params.get("reply_markup")
        if call.method in ("SendMessage", "EditMessageText", "SendPhoto") and markup:
            return [
                (item["text"], item.get("callback_data") or item.get("web_app", {}).get("url", ""))
                for row in markup.get("inline_keyboard", [])
                for item in row
            ]
    return []


def checkout(h: Harness) -> list[tuple[str, str]]:
    return [(label, data) for label, data in rows(h) if data.startswith("co:")]


def counts(engine) -> dict[str, int]:
    with Session(engine) as s:
        return {
            model.__tablename__: s.scalar(select(func.count()).select_from(model))
            for model in (ServiceOrder, OrderFunding, WalletHold, PaymentAttempt)
        }


def cash(engine, data) -> int:
    with Session(engine) as s:
        return {w.source.value: w for w in read_wallets(s, data.actor)}[
            "cash"
        ].available_balance_rial


async def to_plan(h: Harness, data) -> None:
    """«خرید سرویس» → plan. The fixture has exactly one category, so «خرید سرویس» lists its
    plans directly (no category screen, no «خرید برای خودم» screen)."""
    await h.press(PAYER, "menu:buy")
    shown = [d for _, d in rows(h)]
    assert "buy:self" not in shown and not [d for d in shown if d.startswith("cat:")]
    await h.press(PAYER, f"plan:{pack_uuid(data.product_id)}")


def test_no_balance_one_card_button_then_the_payment_page(
    engine, setup, data, bootstrap_config, fsm_storage, no_provider_io
):
    bot_domain = domain(engine, bootstrap_config, setup)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        await to_plan(h, data)
        buttons = checkout(h)
        # No usable balance: no source screen, only the card button with the amount.
        assert len(buttons) == 1 and buttons[0][1].endswith(":n")
        assert "کارت‌به‌کارت" in buttons[0][0] and "50,000" in buttons[0][0]
        assert counts(engine)["service_orders"] == 0  # browsing creates nothing
        await h.press(PAYER, buttons[0][1])
        assert "پرداخت کارت‌به‌کارت" in h.last_text()
        assert any(d.startswith("https://") for _, d in rows(h))  # web_app at once
        await h.press(PAYER, buttons[0][1])  # double tap: same order, same attempt

    asyncio.run(scenario())
    assert counts(engine) == {
        "service_orders": 1,
        "order_funding": 1,
        "wallet_holds": 0,
        "payment_attempts": 1,
    }


def test_sufficient_cash_card_first_cash_second_and_one_tap_completes(
    engine, setup, data, bootstrap_config, fsm_storage, no_provider_io
):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=PRICE + 99)
    bot_domain = domain(engine, bootstrap_config, setup)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        await to_plan(h, data)
        buttons = checkout(h)
        assert [d[-1] for _, d in buttons] == ["n", "c"]  # #51 order
        assert "پرداخت کامل کارت‌به‌کارت" in buttons[0][0]
        assert "موجودی نقدی" in buttons[1][0] and "50,000" in buttons[1][0]
        await h.press(PAYER, buttons[1][1])
        assert "پرداخت از کیف پول انجام شد" in h.last_text()
        for _ in range(2):  # double tap and redelivery
            await h.press(PAYER, buttons[1][1])
        # Another button of the same screen: the method is frozen, nothing runs silently.
        await h.press(PAYER, buttons[0][1])
        assert "روش پرداخت قبلاً انتخاب شده است" in h.last_text()
        assert any(d.startswith("pay-status:") for _, d in rows(h))

    asyncio.run(scenario())
    assert counts(engine)["service_orders"] == 1
    assert counts(engine)["payment_attempts"] == 0
    assert cash(engine, data) == 99  # one debit of exactly the price
    with Session(engine) as s:
        assert s.scalar(select(ServiceOrder.status)) == "paid"


def test_insufficient_cash_button_states_the_card_remainder(
    engine, setup, data, bootstrap_config, fsm_storage, no_provider_io
):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=200_000)
    bot_domain = domain(engine, bootstrap_config, setup)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        await to_plan(h, data)
        buttons = checkout(h)
        assert [d[-1] for _, d in buttons] == ["n", "c"]
        assert "کارت‌به‌کارت 30,000" in buttons[1][0].replace("‌", "‌")
        await h.press(PAYER, buttons[1][1])
        text = h.last_text()
        assert "از کیف پول" in text and "باقی‌مانده" in text
        assert any(d.startswith("https://") for _, d in rows(h))

    asyncio.run(scenario())
    with Session(engine) as s:
        funding = s.scalar(select(OrderFunding))
        assert (funding.cash_contribution_rial, funding.bank_base_remainder_rial) == (
            200_000,
            PRICE - 200_000,
        )


def test_balance_change_after_render_refuses_before_any_hold(
    engine, setup, data, bootstrap_config, fsm_storage, no_provider_io
):
    """Shown: cash 200,000 + card. Before the tap the wallet reached the full price: the tap
    would debit more than shown, so nothing is held and the current amounts are shown."""
    with Session(engine) as s, s.begin():
        credit(s, data, cash=200_000)
    bot_domain = domain(engine, bootstrap_config, setup)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        await to_plan(h, data)
        stale = checkout(h)[1][1]
        with Session(engine) as s, s.begin():
            credit(s, data, cash=PRICE)
        await h.press(PAYER, stale)
        assert h.answers()[-1].get("show_alert") is True
        assert "تغییر کرده" in h.last_text()
        fresh = checkout(h)
        assert [d[-1] for _, d in fresh] == ["n", "c"] and "50,000" in fresh[1][0]
        assert stale not in [d for _, d in fresh]
        await h.press(PAYER, fresh[1][1])
        assert "پرداخت از کیف پول انجام شد" in h.last_text()

    asyncio.run(scenario())
    # The refused tap created the order (unfunded); the fresh choice paid it once.
    assert counts(engine)["service_orders"] == 1
    assert counts(engine)["payment_attempts"] == 0
    assert cash(engine, data) == 200_000


def test_price_change_after_render_creates_no_order(
    engine, setup, data, bootstrap_config, fsm_storage, no_provider_io
):
    bot_domain = domain(engine, bootstrap_config, setup)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        await to_plan(h, data)
        stale = checkout(h)[0][1]
        # Simulates a price change between render and tap (the offer keeps the old price).
        with Session(engine) as s, s.begin():
            s.execute(update(CheckoutOffer).values(price_rial=PRICE - 10))
        await h.press(PAYER, stale)
        assert h.answers()[-1].get("show_alert") is True
        assert "تغییر کرده" in h.last_text() and checkout(h)

    asyncio.run(scenario())
    assert counts(engine)["service_orders"] == 0
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(IdempotencyRecord)) == 0


def test_expired_and_foreign_offers_are_refused(
    engine, setup, data, bootstrap_config, no_provider_io
):
    bot_domain = domain(engine, bootstrap_config, setup)
    _, offer = bot_domain.purchase_offer(data.actor, data.product_id)
    with pytest.raises(OfferExpired):
        asyncio.run(
            bot_domain.accept_offer(
                data.recipient, offer.offer_id, mode=orders.FundingMode.CASH, use_wallet=False
            )
        )
    with Session(engine) as s, s.begin():
        s.execute(
            update(CheckoutOffer).values(
                expires_at=CheckoutOffer.created_at + timedelta(microseconds=1)
            )
        )
    with pytest.raises(OfferExpired):
        asyncio.run(
            bot_domain.accept_offer(
                data.actor, offer.offer_id, mode=orders.FundingMode.CASH, use_wallet=False
            )
        )
    assert counts(engine)["service_orders"] == 0
    # Rendering again removes this customer's expired screens.
    bot_domain.purchase_offer(data.actor, data.product_id)
    with Session(engine) as s:
        assert s.get(CheckoutOffer, offer.offer_id) is None


def test_concurrent_taps_on_one_offer_make_one_order_and_one_debit(
    engine, setup, data, bootstrap_config, no_provider_io
):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=PRICE)
    bot_domain = domain(engine, bootstrap_config, setup)
    _, offer = bot_domain.purchase_offer(data.actor, data.product_id)

    async def tap():
        try:
            return await bot_domain.accept_offer(
                data.actor, offer.offer_id, mode=orders.FundingMode.CASH, use_wallet=True
            )
        except ValueError as error:  # the loser of a concurrent claim
            return error

    async def both():
        return await asyncio.gather(
            asyncio.to_thread(asyncio.run, tap()), asyncio.to_thread(asyncio.run, tap())
        )

    results = asyncio.run(both())
    paid = [r for r in results if not isinstance(r, Exception)]
    assert paid and all(handoff.paid for _, handoff in paid)
    assert counts(engine)["service_orders"] == 1
    assert cash(engine, data) == 0


def test_promotion_replaced_by_cash_keeps_the_total_but_is_refused(engine, setup, data):
    """Combined: shown 100 promotional + rest cash; now promotional is 0. The total is equal,
    but the cash debit would be larger than shown: every part is compared separately."""
    with Session(engine) as s, s.begin():
        credit(s, data, cash=PRICE)
        order = make_order(s, data)
    shown = orders.ExpectedFunding(PRICE, orders.FundingPlan(PRICE - 100, 100, 0))
    from paid_fixtures import availability

    with pytest.raises(orders.FundingChanged), Session(engine) as s, s.begin():
        orders.reserve_funding(
            s,
            data.actor,
            order.id,
            key="combined",
            mode=orders.FundingMode.COMBINED,
            verification=availability(s, order.id),
            expected=shown,
        )
    assert counts(engine)["wallet_holds"] == 0 and counts(engine)["order_funding"] == 0
    exact = orders.ExpectedFunding(PRICE, orders.FundingPlan(PRICE, 0, 0))
    with Session(engine) as s, s.begin():
        view = orders.reserve_funding(
            s,
            data.actor,
            order.id,
            key="combined",
            mode=orders.FundingMode.COMBINED,
            verification=availability(s, order.id),
            expected=exact,
        )
        assert view.funding.cash_contribution_rial == PRICE


def test_plan_funding_is_the_reservation_rule():
    plan = orders.plan_funding
    cash_mode = orders.FundingMode.CASH
    assert plan(
        10,
        cash_available_rial=4,
        promotional_available_rial=9,
        mode=cash_mode,
        use_wallet=True,
        gift=False,
    ) == orders.FundingPlan(4, 0, 6)
    assert plan(
        10,
        cash_available_rial=4,
        promotional_available_rial=3,
        mode=orders.FundingMode.COMBINED,
        use_wallet=True,
        gift=False,
    ) == orders.FundingPlan(4, 3, 3)
    # Gifts never use promotional credit; bank-only never uses a wallet.
    assert plan(
        10,
        cash_available_rial=4,
        promotional_available_rial=9,
        mode=orders.FundingMode.COMBINED,
        use_wallet=True,
        gift=True,
    ) == orders.FundingPlan(4, 0, 6)
    assert plan(
        10,
        cash_available_rial=40,
        promotional_available_rial=9,
        mode=cash_mode,
        use_wallet=False,
        gift=False,
    ) == orders.FundingPlan(0, 0, 10)


def test_gift_order_shows_no_promotional_source_and_card_comes_first(
    engine, setup, data, bootstrap_config, no_provider_io
):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=100)
        order = make_order(s, data, gift=True)
    bot_domain = domain(engine, bootstrap_config, setup)
    offer = bot_domain.order_offer(data.actor, order.id)
    assert offer is not None and offer.gift and offer.order_id == order.id
    from flexvpn.telegram_bot.routers.commerce import checkout_rows

    codes = [row[0].callback_data[-1] for row in checkout_rows(offer)]
    assert codes == ["n", "c"]
    with pytest.raises(ValueError):
        asyncio.run(
            bot_domain.accept_offer(
                data.actor, offer.offer_id, mode=orders.FundingMode.BONUS, use_wallet=True
            )
        )
    handoff = asyncio.run(
        bot_domain.accept_offer(
            data.actor, offer.offer_id, mode=orders.FundingMode.CASH, use_wallet=True
        )
    )[1]
    assert not handoff.paid and handoff.bank_rial == PRICE - 100
    # Funding is frozen now: no second source screen for this order.
    assert bot_domain.order_offer(data.actor, order.id) is None


def test_buttons_without_a_server_session_expire_safely(
    engine, setup, data, bootstrap_config, fsm_storage, no_provider_io
):
    with Session(engine) as s, s.begin():
        order = make_order(s, data)
    bot_domain = domain(engine, bootstrap_config, setup)
    stale = [
        f"order-new:{pack_uuid(data.product_id)}:abcdef",
        f"renew-buy:{pack_uuid(order.id)}:{pack_uuid(data.product_id)}:abcdef",
        f"pay:{pack_uuid(order.id)}:c",
    ]
    before = counts(engine)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        for data_ in stale:
            await h.press(PAYER, data_)
            assert "نشست شما به پایان رسیده است" in h.last_text()
            assert [d for _, d in rows(h)] == ["nav:home"]
        await h.press(PAYER, "buy:self")  # a navigation button from an old keyboard still works
        assert any(d.startswith("plan:") for _, d in rows(h))

    asyncio.run(scenario())
    assert counts(engine) == before  # nothing created, held or charged


def test_checkout_session_ends_after_ten_minutes(
    engine, setup, data, bootstrap_config, fsm_storage, no_provider_io, db_clock
):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=PRICE)
    bot_domain = domain(engine, bootstrap_config, setup)
    db_clock.freeze()

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        await to_plan(h, data)
        old = checkout(h)[1][1]
        db_clock.advance(10 * 60)  # exactly ten minutes later (server time)
        await h.press(PAYER, old)
        assert "نشست شما به پایان رسیده است" in h.last_text()
        assert [label for label, _ in rows(h)][-1].endswith("بازگشت به منوی اصلی")
        # A fresh screen starts a new session.
        await to_plan(h, data)
        db_clock.advance(9 * 60 + 59)
        await h.press(PAYER, checkout(h)[1][1])
        assert "پرداخت از کیف پول انجام شد" in h.last_text()

    asyncio.run(scenario())
    assert counts(engine)["service_orders"] == 1 and cash(engine, data) == 0


def test_expired_snapshots_are_pruned_by_payment_maintenance(engine, setup, data, bootstrap_config):
    from flexvpn.payment_matching import maintenance

    bot_domain = domain(engine, bootstrap_config, setup)
    _, old = bot_domain.purchase_offer(data.actor, data.product_id)
    _, live = bot_domain.purchase_offer(data.recipient, data.product_id)
    with Session(engine) as s, s.begin():
        order = make_order(s, data)
        s.execute(
            update(CheckoutOffer)
            .where(CheckoutOffer.id == old.offer_id)
            .values(expires_at=CheckoutOffer.created_at + timedelta(microseconds=1))
        )
    with Session(engine) as s, s.begin():
        maintenance(s)  # the customer never came back
    with Session(engine) as s:
        assert s.get(CheckoutOffer, old.offer_id) is None
        assert s.get(CheckoutOffer, live.offer_id) is not None
        assert s.get(ServiceOrder, order.id) is not None  # orders are never touched


def _other_group(session, phase2_owner, data):
    from datetime import UTC, datetime

    from flexvpn import provider_config
    from flexvpn.models import ProductProviderMapping, ProvisioningProfile

    old = session.scalar(
        select(ProductProviderMapping).where(
            ProductProviderMapping.product_version_id == data.version,
            ProductProviderMapping.enabled.is_(True),
        )
    )
    old.enabled = False
    session.flush()
    other = provider_config.create_group(
        session,
        phase2_owner.principal,
        data.connection,
        provider_config.GroupInput(external_id="another-group", name="Other"),
    )
    other.verified_at = datetime.now(UTC)
    other.verified_origin = "https://vpn.example.test"
    profile = ProvisioningProfile(
        label="Other target", provider_group_id=other.id, provider_connection_id=data.connection
    )
    session.add(profile)
    session.flush()
    provider_config.create_mapping(
        session, phase2_owner.principal, data.version, other.id, profile_id=profile.id
    )


@pytest.mark.parametrize("cross_group", [False, True])
def test_renewal_from_the_preview_and_cross_group_refused_before_money(
    engine, setup, phase2_owner, bootstrap_config, no_provider_io, cross_group
):
    from test_subscriptions import provision, seed

    from flexvpn.identity import VerifiedCustomerPrincipal
    from flexvpn.models import JournalEntry, TelegramIdentity
    from flexvpn.wallet import ensure_wallets

    with Session(engine) as s, s.begin():
        seeded = seed(s, phase2_owner)
        s.add(TelegramIdentity(user_id=seeded.user, telegram_id=PAYER))
        ensure_wallets(s, seeded.user)
        sub_id = provision(s, seeded).id
    actor = VerifiedCustomerPrincipal(seeded.user)
    bot_domain = BotDomain(engine, bootstrap_config)
    offer = bot_domain.renewal_offer(actor, sub_id, seeded.product)
    if cross_group:
        with Session(engine) as s, s.begin():
            _other_group(s, phase2_owner, seeded)
        with pytest.raises(orders.RenewalGroupUnavailable):
            bot_domain.renewal_offer(actor, sub_id, seeded.product)
        with pytest.raises(orders.RenewalGroupUnavailable):
            asyncio.run(
                bot_domain.accept_offer(
                    actor, offer.offer_id, mode=orders.FundingMode.CASH, use_wallet=False
                )
            )
        with Session(engine) as s:
            for model in (ServiceOrder, WalletHold, JournalEntry, PaymentAttempt):
                assert s.scalar(select(func.count()).select_from(model)) == 0
        return
    order, handoff = asyncio.run(
        bot_domain.accept_offer(
            actor, offer.offer_id, mode=orders.FundingMode.CASH, use_wallet=False
        )
    )
    assert not handoff.paid and handoff.url
    assert order.kind == "renewal" and order.target_subscription_id == sub_id
    assert counts(engine)["service_orders"] == 1 and counts(engine)["payment_attempts"] == 1


def test_changed_renewal_terms_show_the_renewal_screen_again(monkeypatch):
    """A renewal price or term change re-renders the preview with fresh buttons, no dead end."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    from uuid import uuid4

    from flexvpn.identity import VerifiedCustomerPrincipal
    from flexvpn.telegram_bot.domain import CheckoutChanged, CheckoutOfferView, PlanView
    from flexvpn.telegram_bot.routers import commerce, services

    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    monkeypatch.setattr(commerce, "ensure_current_membership", AsyncMock(return_value=True))
    sub_id, product_id = uuid4(), uuid4()
    plan = PlanView(product_id, "پلن", 10**9, 30, 600_000)
    preview = SimpleNamespace(
        service=SimpleNamespace(id=sub_id, label="سرویس", state="active"),
        plan=plan,
        remaining_bytes=None,
        resulting_bytes=None,
    )
    fresh = CheckoutOfferView(uuid4(), None, 600_000, 0, 0, False)
    domain = SimpleNamespace(
        accept_offer=AsyncMock(side_effect=CheckoutChanged(None, product_id, sub_id)),
        renewal_preview=MagicMock(return_value=preview),
        renewal_offer=MagicMock(return_value=fresh),
    )
    bot = SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username="bot")))
    callback = SimpleNamespace(data=f"co:{pack_uuid(uuid4())}:n", answer=AsyncMock())
    actor = VerifiedCustomerPrincipal(uuid4())
    asyncio.run(commerce.checkout_choice(callback, bot, actor, domain))
    text, markup = rendered.await_args.args[1], rendered.await_args.args[2]
    assert "پیش‌نمایش تمدید" in text and "60,000" in text and "تغییر کرده" in text
    assert f"co:{pack_uuid(fresh.offer_id)}:n" in [
        b.callback_data for row in markup.inline_keyboard for b in row
    ]


def test_single_renewal_duration_skips_the_duration_screen(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    from uuid import uuid4

    from flexvpn.identity import VerifiedCustomerPrincipal
    from flexvpn.telegram_bot.domain import PlanView
    from flexvpn.telegram_bot.routers import services

    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    monkeypatch.setattr(services, "ensure_current_membership", AsyncMock(return_value=True))
    sub_id = uuid4()
    plan = PlanView(uuid4(), "پلن", 10**9, 30, 1000)
    domain = SimpleNamespace(
        renewal_durations=MagicMock(return_value=[30]),
        renewal_plans=MagicMock(return_value=[plan]),
    )
    actor = VerifiedCustomerPrincipal(uuid4())

    def keys():
        markup = rendered.await_args.args[2]
        return [b.callback_data for row in markup.inline_keyboard for b in row]

    callback = SimpleNamespace(data=f"renew:{pack_uuid(sub_id)}", answer=AsyncMock())
    asyncio.run(services.renewal_durations(callback, object(), actor, domain))
    assert keys()[0] == f"renew-plan:{pack_uuid(sub_id)}:{pack_uuid(plan.id)}"
    assert f"svc:{pack_uuid(sub_id)}" in keys()  # back to the service, not to a loop
    domain.renewal_durations.return_value = [30, 90]
    asyncio.run(services.renewal_durations(callback, object(), actor, domain))
    assert keys()[:2] == [
        f"renew-days:{pack_uuid(sub_id)}:30",
        f"renew-days:{pack_uuid(sub_id)}:90",
    ]


def test_gift_buttons_have_a_ten_minute_server_side_session(monkeypatch):
    from aiogram.fsm.context import FSMContext
    from aiogram.fsm.storage.base import StorageKey
    from aiogram.fsm.storage.memory import MemoryStorage

    from flexvpn.telegram_bot.routers import commerce

    state = FSMContext(MemoryStorage(), StorageKey(bot_id=1, chat_id=2, user_id=2))
    clock = [1_000_000.0]
    monkeypatch.setattr(commerce.time, "time", lambda: clock[0])

    async def exercise():
        await commerce.open_session(state, "abcdef")
        assert await commerce.session_valid(state, "abcdef")
        assert not await commerce.session_valid(state, "zzzzzz")  # never rendered
        clock[0] += 599
        assert await commerce.session_valid(state, "abcdef")
        clock[0] += 1
        assert not await commerce.session_valid(state, "abcdef")
        await commerce.open_session(state, "ghijkl")  # a new screen, a new session
        assert await commerce.session_valid(state, "ghijkl")
        assert "abcdef" not in (await state.get_data())["checkout_sessions"]  # bounded

    asyncio.run(exercise())
