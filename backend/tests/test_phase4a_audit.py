# ruff: noqa: F811
"""Phase 4-A release-candidate audit regressions."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from bot_harness import detached_routers  # noqa: F401 - autouse: no router state leaks
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_payments import attempt, configure, expired, setup, submit  # noqa: F401
from test_refunds import CARD, bank_order, deliver, observe, policy, wallet_order

from flexvpn import referrals, refunds
from flexvpn.bot_appearance import EffectiveEmoji
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.ledger import LineInput, create_entry, post_entry
from flexvpn.models import ReferralRelationship, ServicePresentation, SubscriptionRestriction
from flexvpn.service_labels import ensure_label, propose_label
from flexvpn.telegram_bot import domain as domain_module
from flexvpn.telegram_bot.callbacks import pack_uuid
from flexvpn.telegram_bot.dashboard import DashboardStats
from flexvpn.telegram_bot.domain import (
    BotDomain,
    CheckoutOfferView,
    DashboardView,
    PlanView,
    RenewalPreview,
)
from flexvpn.telegram_bot.middleware import NavigationStateMiddleware
from flexvpn.telegram_bot.routers import build_router, commerce, fallback, services, start
from flexvpn.telegram_bot.routers.common import MAIN_MENU_EMOJI_KEYS, main_menu_rows
from flexvpn.wallet import lock_wallets


def _keys(markup):
    return [button.callback_data for row in markup.inline_keyboard for button in row]


def test_expired_payment_window_gets_fresh_attempt_key(
    engine, setup, data, phase2_owner, bootstrap_config, db_clock
):
    domain = BotDomain(engine, bootstrap_config)
    order, view = expired(engine, data, phase2_owner)
    base = f"telegram-attempt:{order.id}"
    assert domain._attempt_key(data.actor, order.id) == f"{base}:1"
    # Another customer's view of the same order never counts its attempts.
    assert domain._attempt_key(data.recipient, order.id) == base

    configure(engine, phase2_owner, window_seconds=1)

    db_clock.freeze()
    with Session(engine) as session, session.begin():
        live_order, _ = attempt(session, data)
    assert domain._attempt_key(data.actor, live_order.id) == f"telegram-attempt:{live_order.id}"
    db_clock.advance(1.05)
    # A lapsed window is replaceable even before the backend closes it.
    assert domain._attempt_key(data.actor, live_order.id).endswith(":1")


def test_attempt_with_submitted_receipt_is_not_replaced(
    engine, setup, data, bootstrap_config, monkeypatch
):
    # Submit while the normal 15-minute window is open; a one-second window can
    # expire during CI database operations before the receipt is recorded.
    with Session(engine) as session, session.begin():
        order, view = attempt(session, data)
    submit(engine, setup, data, view)

    # The attempt must keep its idempotency key *after* the deadline, without
    # sleeping or relying on the runner's speed. Only the bot's read clock is
    # controlled; payment submission still uses the real database clock.
    monkeypatch.setattr(domain_module, "now", lambda _session: view.deadline + timedelta(seconds=1))
    domain = BotDomain(engine, bootstrap_config)
    assert domain._attempt_key(data.actor, order.id) == f"telegram-attempt:{order.id}"


def test_referral_invitation_survives_channel_gate(engine, data, bootstrap_config):
    domain = BotDomain(engine, bootstrap_config)
    with Session(engine) as session, session.begin():
        token = referrals.invitation(session, data.recipient)
        newcomer = VerifiedCustomerPrincipal(
            link_telegram_identity(session, telegram_id=333).user_id
        )
        other = referrals.invitation(session, data.actor)
    domain.attribute_referral(newcomer, token)
    # The first-entry welcome is not consumed by attribution behind the gate.
    assert domain.onboarding(newcomer, None) is True
    domain.attribute_referral(newcomer, other)
    with Session(engine) as session:
        relationship = session.get(ReferralRelationship, newcomer.user_id)
        assert relationship is not None
        assert relationship.referrer_id == data.recipient.user_id


def test_start_records_referral_before_membership_gate(monkeypatch):
    actor = VerifiedCustomerPrincipal(uuid4())
    domain = SimpleNamespace(attribute_referral=MagicMock(), onboarding=MagicMock())
    monkeypatch.setattr(start, "ensure_current_membership", AsyncMock(return_value=False))
    asyncio.run(
        start.command_start(SimpleNamespace(text="/start ref_abc"), object(), actor, domain)
    )
    domain.attribute_referral.assert_called_once_with(actor, "abc")
    domain.onboarding.assert_not_called()

    domain.attribute_referral.side_effect = ValueError
    dashboard = AsyncMock()
    monkeypatch.setattr(start, "ensure_current_membership", AsyncMock(return_value=True))
    monkeypatch.setattr(start, "show_dashboard", dashboard)
    asyncio.run(
        start.command_start(SimpleNamespace(text="/start ref_bad"), object(), actor, domain)
    )
    domain.onboarding.assert_called_once_with(actor, None)
    dashboard.assert_awaited_once()


def test_referral_earnings_exclude_refund_recovery(
    engine, setup, data, phase2_owner, bootstrap_config
):
    with Session(engine) as s, s.begin():
        referrals.assign_referrer(s, data.actor, referrals.invitation(s, data.recipient))
        referrals.publish_rate(
            s, phase2_owner.principal, key="rate", data=referrals.ReferralRateInput(rate_bps=1000)
        )
    oid = bank_order(engine, setup, data, phase2_owner)
    domain = BotDomain(engine, bootstrap_config)
    assert domain.referral(data.recipient).earned_rial == 50000
    with Session(engine) as s, s.begin():
        cash = next(w for w in lock_wallets(s, data.recipient.user_id) if w.source == "cash")
        entry = create_entry(
            s,
            description="Synthetic partial spend",
            lines=[
                LineInput(account_id=cash.account_id, side="debit", amount_rials=10000),
                LineInput(account_id=data.asset, side="credit", amount_rials=10000),
            ],
        )
        post_entry(s, entry.id)
        rid = refunds.request_refund(
            s,
            phase2_owner.principal,
            oid,
            key="request",
            card=CARD,
            category="SERVICE_NOT_DELIVERED",
        )
        refunds.review_refund(s, phase2_owner.principal, rid, key="approve", approve=True)
    # 40,000 was clawed back; the 10,000 already spent stays with the referrer.
    assert domain.referral(data.recipient).earned_rial == 10000


def test_refund_termination_releases_service_label(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        oid = wallet_order(s, data)
        sub = deliver(s, phase2_owner, data, oid)
        subscription_id = sub.id
        observe(s, sub, used=0)
        label = ensure_label(s, data.actor, sub.id)
        refunds.request_refund(s, data.actor, oid, key="refund")
        assert s.get(SubscriptionRestriction, sub.id).reason == "REFUNDED"
        released = s.get(ServicePresentation, sub.id, populate_existing=True)
        assert released is not None and released.released_at is not None
        normalized = label.normalized_label
    with Session(engine) as s:
        assert (
            s.scalar(
                select(ServicePresentation.subscription_id).where(
                    ServicePresentation.user_id == data.actor.user_id,
                    ServicePresentation.normalized_label == normalized,
                    ServicePresentation.released_at.is_(None),
                )
            )
            is None
        )
    with Session(engine) as s, s.begin():
        try:
            propose_label(s, data.actor, subscription_id, "تازه")
        except LookupError:
            pass
        else:
            raise AssertionError("A refunded service must not accept a new label")


def test_service_list_is_always_compact_first(monkeypatch):
    actor = VerifiedCustomerPrincipal(uuid4())
    only = SimpleNamespace(
        id=uuid4(), label="سرویس آبی", state="active", remaining_bytes=10 * 1024**3
    )
    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    domain = SimpleNamespace(
        services_page=MagicMock(return_value=SimpleNamespace(items=[only], page=0, pages=1)),
        service=MagicMock(),
    )
    callback = SimpleNamespace(data="menu:services", answer=AsyncMock())
    asyncio.run(services.services_list(callback, actor, domain))
    domain.service.assert_not_called()
    assert _keys(rendered.await_args.args[2]) == [f"svc:{pack_uuid(only.id)}", "nav:home"]


def test_plan_lists_return_to_their_category_lists(monkeypatch):
    actor = VerifiedCustomerPrincipal(uuid4())
    category_id, product_id = uuid4(), uuid4()
    plan = PlanView(product_id, "پلن", 10**9, 30, 100000)
    rendered = AsyncMock()
    monkeypatch.setattr(commerce, "edit_or_send", rendered)
    domain = SimpleNamespace(
        plans=MagicMock(return_value=[plan]),
        product_category=MagicMock(return_value=category_id),
        categories=MagicMock(return_value=[object(), object()]),  # several: normal back path
    )
    callback = SimpleNamespace(data=f"cat:{pack_uuid(category_id)}", answer=AsyncMock())
    asyncio.run(commerce.purchase_plans(callback, actor, domain))
    # #51: «خرید سرویس» itself lists the categories.
    assert _keys(rendered.await_args.args[2])[-2:] == ["menu:buy", "nav:home"]

    callback.data = f"plans:{pack_uuid(product_id)}"
    asyncio.run(commerce.purchase_plans_from_product(callback, actor, domain))
    assert _keys(rendered.await_args.args[2])[-2:] == ["menu:buy", "nav:home"]

    callback.data = f"gift-cat:{pack_uuid(category_id)}"
    state = AsyncMock()
    asyncio.run(commerce.gift_plans(callback, actor, domain, state))
    assert _keys(rendered.await_args.args[2])[-2:] == ["gift:categories", "nav:home"]


def test_renewal_preview_reflects_service_state(monkeypatch):
    actor = VerifiedCustomerPrincipal(uuid4())
    plan = PlanView(uuid4(), "پلن", 10**9, 30, 100000)
    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    texts = {}
    for state, remaining in (
        ("active", 5 * 10**8),
        ("on_hold", None),
        ("expired", None),
        ("disabled", None),
    ):
        service = SimpleNamespace(id=uuid4(), label="سرویس", state=state)
        preview = RenewalPreview(
            service,
            plan,
            remaining,
            remaining + plan.traffic_bytes if remaining is not None else None,
            0,
            0,
        )
        offer = CheckoutOfferView(uuid4(), None, plan.price_rial, 0, 0, False)
        domain = SimpleNamespace(
            renewal_preview=MagicMock(return_value=preview),
            renewal_offer=MagicMock(return_value=offer),
        )
        callback = SimpleNamespace(
            data=f"renew-plan:{pack_uuid(service.id)}:{pack_uuid(plan.id)}", answer=AsyncMock()
        )
        asyncio.run(services.renewal_confirmation(callback, actor, domain))
        texts[state] = rendered.await_args.args[1]
    assert "30 روز</b> از زمان تمدید" in texts["active"]
    assert "زمان سرویس تغییری نمی‌کند" in texts["on_hold"]
    assert "30 روز" not in texts["on_hold"]
    assert "اولین اتصال بعدی" in texts["expired"]
    assert "غیرفعال می‌ماند" in texts["disabled"]


def test_order_screen_shows_backend_renewal_warning(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(commerce, "edit_or_send", rendered)
    callback = SimpleNamespace(answer=AsyncMock())
    order_id = uuid4()
    offer = CheckoutOfferView(uuid4(), order_id, 1000, 500, 0, False)
    domain = SimpleNamespace(order_offer=MagicMock(return_value=offer))
    actor = VerifiedCustomerPrincipal(uuid4())
    asyncio.run(commerce._show_order(callback, object(), actor, domain, order_id, "هشدار <تمدید>"))
    assert "هشدار &lt;تمدید&gt;" in rendered.await_args.args[1]


def test_payment_handoff_reports_wallet_and_bank_parts(monkeypatch, bootstrap_config):
    order_id = uuid4()
    actor = VerifiedCustomerPrincipal(uuid4())
    funding = SimpleNamespace(
        cash_contribution_rial=1000, promotional_contribution_rial=500, bank_base_remainder_rial=900
    )
    fund = AsyncMock(return_value=SimpleNamespace(status="reserved", funding=funding))
    bank = AsyncMock(return_value=SimpleNamespace(public_token="t"))
    monkeypatch.setattr(BotDomain, "_attempt_key", lambda self, a, o: "generation-key")
    monkeypatch.setattr(domain_module.paid_checkout, "fund_order", fund)
    monkeypatch.setattr(domain_module.paid_checkout, "create_bank_attempt", bank)
    monkeypatch.setattr(
        domain_module.orders, "read_order", lambda s, a, o: SimpleNamespace(status="pending")
    )
    handoff = asyncio.run(BotDomain(object(), bootstrap_config).payment_handoff(actor, order_id))
    assert (handoff.wallet_rial, handoff.bank_rial) == (1500, 900)
    assert bank.await_args.kwargs["key"] == "generation-key"


def test_premium_button_icon_replaces_unicode_fallback():
    view = DashboardView(DashboardStats(0, 0, 0), False, False)
    emoji = {
        key: EffectiveEmoji(key, "🛒", "1" if key == "buy" else None, None, None, True)
        for key in MAIN_MENU_EMOJI_KEYS
    }
    emoji["buy"] = EffectiveEmoji("buy", "🛒", "123", "123", "123", True)
    rows = main_menu_rows(view, emoji)
    assert rows[0][0].text == "خرید سرویس"
    assert rows[0][0].icon_custom_emoji_id == "123"
    assert rows[1][0].text.startswith("🛒 ")


def test_stale_text_flow_is_left_on_unrelated_buttons():
    storage = MemoryStorage()
    state = FSMContext(storage=storage, key=StorageKey(bot_id=1, chat_id=2, user_id=2))
    middleware = NavigationStateMiddleware()
    handled = AsyncMock(return_value="done")

    async def exercise():
        await state.set_state(services.RenameService.waiting_label)
        await middleware(handled, SimpleNamespace(data="label-ok:x"), {"state": state})
        assert await state.get_state() == services.RenameService.waiting_label.state
        await middleware(handled, SimpleNamespace(data="renew:x"), {"state": state})
        assert await state.get_state() is None

        await state.set_state(commerce.GiftPurchase.selecting)
        await middleware(handled, SimpleNamespace(data="gift-plan:x"), {"state": state})
        assert await state.get_state() == commerce.GiftPurchase.selecting.state
        await middleware(handled, SimpleNamespace(data="menu:wallet"), {"state": state})
        assert await state.get_state() is None
        await storage.close()

    asyncio.run(exercise())


def test_stale_buttons_free_text_and_errors_get_safe_answers():
    callback = SimpleNamespace(answer=AsyncMock())
    asyncio.run(fallback.stale_callback(callback))
    assert callback.answer.await_args.kwargs == {"show_alert": True}

    message = SimpleNamespace(answer=AsyncMock())
    asyncio.run(fallback.unexpected_message(message))
    assert _keys(message.answer.await_args.kwargs["reply_markup"]) == ["nav:home"]

    failed = SimpleNamespace(answer=AsyncMock(), id="1")
    event = SimpleNamespace(
        update=SimpleNamespace(update_id=1, callback_query=failed), exception=RuntimeError()
    )
    assert asyncio.run(fallback.unexpected_error(event)) is True
    failed.answer.assert_awaited_once()

    router = build_router()
    assert router.sub_routers[-1] is fallback.router
    assert router.errors.handlers
