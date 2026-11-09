# ruff: noqa: F811
"""Phase 6 Telegram contracts: wallet, top-up, transfer, funding choice, guides, handoff."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from pydantic import SecretStr
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_payments import setup  # noqa: F401
from test_phase6_wallet import TOPUP, TRANSFER, configure_wallet
from ui_helpers import plain

from flexvpn.customer_controls import (
    GuideApp,
    GuideConfiguration,
    PlatformGuide,
    SupportConfiguration,
)
from flexvpn.customer_wallet import TransferRecipient
from flexvpn.telegram_bot.callbacks import pack_uuid
from flexvpn.telegram_bot.dashboard import (
    DashboardStats,
    render_png,
)
from flexvpn.telegram_bot.domain import BotDomain, CheckoutOfferView
from flexvpn.telegram_bot.middleware import NavigationStateMiddleware
from flexvpn.telegram_bot.routers import commerce, services, start, wallet
from flexvpn.telegram_bot.wallet_domain import WalletOverview

ACTOR = SimpleNamespace(user_id=uuid4())


def _buttons(markup):
    return [button for row in markup.inline_keyboard for button in row]


def _texts(markup):
    return [plain(button.text) for button in _buttons(markup)]


def _state() -> FSMContext:
    return FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=1, chat_id=2, user_id=2))


def overview(**values):
    base = dict(
        cash_rial=1_000_000,
        promotional_rial=50_000,
        held_rial=0,
        topup_enabled=True,
        topup_min_rial=100_000,
        topup_max_rial=50_000_000,
        topup_presets_rial=(500_000, 1_000_000),
        bonus_enabled=True,
        transfer_enabled=True,
        telegram_id=111,
        support=SupportConfiguration(),
    )
    base.update(values)
    return WalletOverview(**base)


def test_parse_toman_accepts_persian_digits_and_separators():
    assert wallet.parse_toman("۵۰۰٬۰۰۰") == 500_000
    assert wallet.parse_toman("500,000 تومان") == 500_000
    assert wallet.parse_toman("١٢٣") == 123
    for bad in ("", "abc", "12.5", "-5", None, "1" * 16):
        assert wallet.parse_toman(bad) is None


def test_wallet_screen_shows_only_enabled_features(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(wallet, "edit_or_send", rendered)
    domain = SimpleNamespace(wallet_overview=MagicMock(return_value=overview()))
    callback = SimpleNamespace(data="menu:wallet", answer=AsyncMock())
    asyncio.run(wallet.wallet_screen(callback, ACTOR, domain, _state()))
    text, labels = rendered.await_args.args[1], _texts(rendered.await_args.args[2])
    assert "100,000 تومان" in text and "5,000 تومان" in text
    assert {"شارژ کیف پول", "انتقال موجودی", "تراکنش‌ها", "بازگشت"} <= set(labels)
    domain.wallet_overview.return_value = overview(topup_enabled=False, transfer_enabled=False)
    asyncio.run(wallet.wallet_screen(callback, ACTOR, domain, _state()))
    labels = _texts(rendered.await_args.args[2])
    assert "شارژ کیف پول" not in labels and "انتقال موجودی" not in labels


def test_topup_confirmation_shows_frozen_bonus_and_nonce(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(wallet, "edit_or_send", rendered)
    domain = SimpleNamespace(topup_quote=MagicMock(return_value=(500, 25_000)))
    callback = SimpleNamespace(data="tu-amt:500000", answer=AsyncMock())
    asyncio.run(wallet.topup_preset(callback, ACTOR, domain))
    text, markup = rendered.await_args.args[1], rendered.await_args.args[2]
    assert "50,000 تومان" in text and "2,500 تومان" in text
    confirm = _buttons(markup)[0]
    assert confirm.callback_data.startswith("tu-ok:500000:") and len(confirm.callback_data) <= 64
    # A typed amount is converted from tomans to rials exactly.
    message = SimpleNamespace(text="۵۰٬۰۰۰", answer=AsyncMock())
    asyncio.run(wallet.topup_amount(message, ACTOR, domain))
    domain.topup_quote.assert_called_with(ACTOR, 500_000)


def test_topup_create_opens_payment_only_mini_app(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(wallet, "edit_or_send", rendered)
    monkeypatch.setattr(wallet, "ensure_current_membership", AsyncMock(return_value=True))
    topup = SimpleNamespace(id=uuid4(), amount_rial=500_000, bonus_rial=0)
    domain = SimpleNamespace(
        create_topup=MagicMock(return_value=topup),
        topup_payment=MagicMock(return_value="https://pay.example.test/?checkout=t&bot=FlexVP_Bot"),
        topup=MagicMock(return_value=topup),
    )
    bot = SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username="FlexVP_Bot")))
    callback = SimpleNamespace(data="tu-ok:500000:abcDEF", answer=AsyncMock())
    state = _state()
    asyncio.run(wallet.topup_create(callback, bot, ACTOR, domain, state))
    domain.create_topup.assert_called_once_with(ACTOR, 500_000, key="telegram-topup:abcDEF")
    payment = _buttons(rendered.await_args.args[2])[0]
    assert payment.web_app is not None and "checkout=t" in payment.web_app.url
    callback.data = "tu-ok:500000:bad nonce"
    asyncio.run(wallet.topup_create(callback, bot, ACTOR, domain, state))
    assert domain.create_topup.call_count == 1


def test_transfer_flow_confirms_recipient_and_amount(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(wallet, "edit_or_send", rendered)
    monkeypatch.setattr(wallet, "ensure_current_membership", AsyncMock(return_value=True))
    recipient = TransferRecipient(uuid4(), 222, "friend")
    domain = SimpleNamespace(
        transfer_allowance=MagicMock(
            return_value={
                "min_rial": 10_000,
                "max_rial": 2_000_000,
                "remaining_count": 2,
                "remaining_rial": -1,
            }
        ),
        wallet_overview=MagicMock(return_value=overview()),
        transfer_recipient=MagicMock(return_value=recipient),
        create_transfer=MagicMock(
            return_value=SimpleNamespace(amount_rial=100_000, recipient_telegram_id=222)
        ),
    )
    state = _state()
    callback = SimpleNamespace(data="wallet:transfer", answer=AsyncMock())

    async def exercise():
        await wallet.transfer_start(callback, object(), ACTOR, domain, state)
        assert await state.get_state() == wallet.WalletInput.transfer_recipient.state
        message = SimpleNamespace(text="222", answer=AsyncMock())
        await wallet.transfer_recipient(message, ACTOR, domain, state)
        assert "@friend" in rendered.await_args.args[1]
        message = SimpleNamespace(text="10000", answer=AsyncMock())
        await wallet.transfer_amount(message, ACTOR, domain, state)
        markup = rendered.await_args.args[2]
        confirm = _buttons(markup)[0]
        assert "100,000" not in rendered.await_args.args[1]  # 10,000 toman shown
        assert "10,000 تومان" in rendered.await_args.args[1]
        # The middleware keeps the flow alive for its own confirm button only.
        middleware = NavigationStateMiddleware()
        handled = AsyncMock()
        await middleware(handled, SimpleNamespace(data=confirm.callback_data), {"state": state})
        assert await state.get_state() == wallet.WalletInput.transfer_amount.state
        callback.data = confirm.callback_data
        await wallet.transfer_confirm(callback, object(), ACTOR, domain, state)
        domain.create_transfer.assert_called_once()
        assert domain.create_transfer.call_args.args[1:] == (222, 100_000)
        assert await state.get_state() is None

    asyncio.run(exercise())


def test_funding_choice_offers_only_usable_sources(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(commerce, "edit_or_send", rendered)
    order_id = uuid4()
    offer = CheckoutOfferView(uuid4(), order_id, 500_000, 100_000, 50_000, False)
    domain = SimpleNamespace(order_offer=MagicMock(return_value=offer))
    callback = SimpleNamespace(data=f"payf:{pack_uuid(order_id)}", answer=AsyncMock())
    asyncio.run(commerce.funding_choice(callback, object(), ACTOR, domain))
    labels = _texts(rendered.await_args.args[2])
    # #51: full card-to-card first, cash right below (stating the card remainder), then the
    # other sources; every label states what its tap pays.
    assert labels[:4] == [
        "پرداخت کامل کارت‌به‌کارت — 50,000 تومان",
        "موجودی نقدی + کارت‌به‌کارت 40,000 تومان",
        "اعتبار هدیه + کارت‌به‌کارت 45,000 تومان",
        "ترکیبی هدیه و نقدی + کارت‌به‌کارت 35,000 تومان",
    ]
    # Gifts never offer promotional credit (spec §12).
    domain.order_offer.return_value = CheckoutOfferView(
        uuid4(), order_id, 500_000, 100_000, 50_000, True
    )
    asyncio.run(commerce.funding_choice(callback, object(), ACTOR, domain))
    labels = _texts(rendered.await_args.args[2])
    assert not [label for label in labels if "اعتبار هدیه" in label or "ترکیبی" in label]
    assert labels[:2] == [
        "پرداخت کامل کارت‌به‌کارت — 50,000 تومان",
        "موجودی نقدی + کارت‌به‌کارت 40,000 تومان",
    ]
    for payload in ("pay:bad", f"pay:{pack_uuid(order_id)}:z"):
        callback = SimpleNamespace(data=payload, answer=AsyncMock())
        asyncio.run(commerce.payment(callback, object(), ACTOR, domain))
        callback.answer.assert_awaited_with("این گزینه دیگر معتبر نیست.", show_alert=True)
    for payload in ("co:bad:n", f"co:{pack_uuid(offer.offer_id)}:z", "co:x"):
        callback = SimpleNamespace(data=payload, answer=AsyncMock())
        asyncio.run(commerce.checkout_choice(callback, object(), ACTOR, domain))
        callback.answer.assert_awaited_with("این گزینه دیگر معتبر نیست.", show_alert=True)


def test_service_guide_offers_copy_and_downloads_never_custom_schemes(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    monkeypatch.setattr(services, "ensure_current_membership", AsyncMock(return_value=True))
    guides = GuideConfiguration(
        platforms=[
            PlatformGuide(
                platform="android",
                recommended=GuideApp(
                    name="v2rayNG",
                    download_url="https://example.test/v2rayng",
                    instructions="از منوی + گزینه Import را بزنید.",
                    import_template="v2rayng://install-config?url={url}",
                ),
                alternatives=[
                    GuideApp(name="HAPP", download_url="https://example.test/happ", instructions="")
                ],
            )
        ]
    )
    domain = SimpleNamespace(
        access_link=AsyncMock(return_value=SecretStr("https://x.test/sub/t")),
        guides=MagicMock(return_value=guides),
    )
    sub_id = uuid4()
    callback = SimpleNamespace(data=f"svc-gd:{pack_uuid(sub_id)}:android", answer=AsyncMock())
    asyncio.run(services.service_guide(callback, object(), ACTOR, domain))
    buttons = _buttons(rendered.await_args.args[2])
    assert buttons[0].copy_text.text == "https://x.test/sub/t"
    assert all(b.url is None or b.url.startswith("https://") for b in buttons), (
        "only http(s) download links"
    )
    assert {"دانلود v2rayNG", "دانلود HAPP"} <= {plain(b.text) for b in buttons}
    callback.data = f"svc-gd:{pack_uuid(sub_id)}:linux"
    callback.answer = AsyncMock()
    asyncio.run(services.service_guide(callback, object(), ACTOR, domain))
    callback.answer.assert_awaited()


def test_builtin_guides_name_approved_apps_without_links_and_respect_admin_choice(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    monkeypatch.setattr(services, "ensure_current_membership", AsyncMock(return_value=True))
    app = GuideApp(name="X", download_url="https://example.test/x", instructions="")
    admin = GuideConfiguration(
        platforms=[PlatformGuide(platform="windows", recommended=app, enabled=False)]
    )
    assert services.guide_platforms(GuideConfiguration()) == ["android", "ios", "windows", "macos"]
    assert services.guide_platforms(admin) == ["android", "ios", "macos"]
    domain = SimpleNamespace(
        access_link=AsyncMock(return_value=SecretStr("https://x.test/sub/t")),
        guides=MagicMock(return_value=admin),
    )
    sub_id = uuid4()
    expected = {
        "android": ("v2rayNG", "HAPP"),
        "ios": ("Streisand", "HAPP"),
        "macos": ("Streisand", "HAPP"),
    }
    for platform, apps in expected.items():
        callback = SimpleNamespace(
            data=f"svc-gd:{pack_uuid(sub_id)}:{platform}", answer=AsyncMock()
        )
        asyncio.run(services.service_guide(callback, object(), ACTOR, domain))
        text = rendered.await_args.args[1]
        assert all(name in text for name in apps)
        buttons = _buttons(rendered.await_args.args[2])
        assert buttons[0].copy_text.text == "https://x.test/sub/t"
        assert all(b.url is None for b in buttons), "no invented download or scheme links"
    assert "NetMod" in services.builtin_guide_text("windows")
    callback = SimpleNamespace(data=f"svc-gd:{pack_uuid(sub_id)}:windows", answer=AsyncMock())
    asyncio.run(services.service_guide(callback, object(), ACTOR, domain))
    callback.answer.assert_awaited_with("این راهنما دیگر در دسترس نیست.", show_alert=True)


def test_stale_transfer_confirm_never_executes_a_newer_amount(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(wallet, "edit_or_send", rendered)
    monkeypatch.setattr(wallet, "ensure_current_membership", AsyncMock(return_value=True))
    domain = SimpleNamespace(
        transfer_allowance=MagicMock(
            return_value={"min_rial": 10_000, "max_rial": 20_000_000, "remaining_count": 2}
        ),
        transfer_recipient=MagicMock(return_value=TransferRecipient(uuid4(), 222, None)),
        create_transfer=MagicMock(
            return_value=SimpleNamespace(amount_rial=100_000, recipient_telegram_id=222)
        ),
    )
    state = _state()

    async def exercise():
        await state.set_state(wallet.WalletInput.transfer_amount)
        await state.update_data(transfer_to=222)
        first = SimpleNamespace(text="10000", answer=AsyncMock())
        await wallet.transfer_amount(first, ACTOR, domain, state)
        old = _buttons(rendered.await_args.args[2])[0].callback_data
        second = SimpleNamespace(text="1000000", answer=AsyncMock())
        await wallet.transfer_amount(second, ACTOR, domain, state)
        latest = _buttons(rendered.await_args.args[2])[0].callback_data
        # The confirm shown for 10,000 toman must not send the newer 1,000,000 entry.
        callback = SimpleNamespace(data=old, answer=AsyncMock())
        await wallet.transfer_confirm(callback, object(), ACTOR, domain, state)
        domain.create_transfer.assert_not_called()
        callback.answer.assert_awaited_with(
            "این تأیید قدیمی است؛ از آخرین پیام تأیید استفاده کنید.", show_alert=True
        )
        callback = SimpleNamespace(data=latest, answer=AsyncMock())
        await wallet.transfer_confirm(callback, object(), ACTOR, domain, state)
        assert domain.create_transfer.call_args.args[1:] == (222, 10_000_000)

    asyncio.run(exercise())


def test_main_menu_offers_direct_wallet_charge_only_when_enabled():
    from flexvpn.bot_appearance import EffectiveEmoji
    from flexvpn.telegram_bot.domain import DashboardView
    from flexvpn.telegram_bot.routers.common import (
        MAIN_MENU_EMOJI_KEYS,
        main_menu_rows,
        more_menu_rows,
    )

    emoji = {key: EffectiveEmoji(key, "•", None, None, None, True) for key in MAIN_MENU_EMOJI_KEYS}
    stats = DashboardStats(0, 0, 0)
    # Stage 5.5 (#86): quick top-up moved to «امکانات بیشتر»; the wallet screen keeps its own.
    off = more_menu_rows(DashboardView(stats, False, False), emoji)
    on = more_menu_rows(DashboardView(stats, False, False, topup_enabled=True), emoji)
    data_of = lambda rows: [b.callback_data for row in rows for b in row]  # noqa: E731
    assert "wallet:topup" not in data_of(off)
    assert data_of(on).count("wallet:topup") == 1
    home = main_menu_rows(DashboardView(stats, False, False, topup_enabled=True), emoji)
    assert {"menu:wallet", "menu:buy", "menu:services", "menu:support"} <= set(data_of(home))


def test_guides_menu_offers_builtin_apps_when_admin_configured_none(monkeypatch):
    from flexvpn.telegram_bot.routers import customer

    shown, rendered = AsyncMock(), AsyncMock()
    monkeypatch.setattr(customer, "screen", shown)
    monkeypatch.setattr(customer, "edit_or_send", rendered)
    domain = SimpleNamespace(
        guides=MagicMock(return_value=GuideConfiguration()),
        texts=MagicMock(return_value={"guides_intro": "راهنما"}),
        banner=MagicMock(return_value=None),
    )
    callback = SimpleNamespace(data="menu:guides", answer=AsyncMock())
    asyncio.run(customer.guides_screen(callback, ACTOR, domain))
    assert [b.callback_data for b in _buttons(shown.await_args.args[2])][:4] == [
        "guide:android",
        "guide:ios",
        "guide:windows",
        "guide:macos",
    ]
    callback = SimpleNamespace(data="guide:windows", answer=AsyncMock())
    asyncio.run(customer.guide_detail(callback, ACTOR, domain))
    text, markup = rendered.await_args.args[1], rendered.await_args.args[2]
    assert "NetMod" in text and "سرویس‌های من" in text
    assert all(b.url is None for b in _buttons(markup)), "no invented download links"


def test_exhausted_and_lapsed_states_are_explained(monkeypatch):
    exhausted = SimpleNamespace(state="active", remaining_bytes=0)
    assert services.display_state(exhausted) == "exhausted"
    assert services.display_state(SimpleNamespace(state="active", remaining_bytes=5)) == "active"
    assert services.display_state(SimpleNamespace(state="on_hold", remaining_bytes=0)) == "on_hold"
    assert services.STATE_LABELS["exhausted"] and services.STATE_HINTS["exhausted"]
    rendered = AsyncMock()
    monkeypatch.setattr(wallet, "edit_or_send", rendered)
    topup_id = uuid4()
    domain = SimpleNamespace(
        topup=MagicMock(
            return_value=SimpleNamespace(amount_rial=500_000, bonus_rial=0, status="expired")
        ),
        topup_detail=MagicMock(return_value=SimpleNamespace(state="lapsed", reason=None)),
    )
    callback = SimpleNamespace(data=f"tu-st:{pack_uuid(topup_id)}", answer=AsyncMock())
    asyncio.run(wallet.topup_status(callback, ACTOR, domain))
    text, markup = rendered.await_args.args[1], rendered.await_args.args[2]
    assert "مهلت این درخواست تمام شده" in text
    labels = _texts(markup)
    assert "پرداخت" not in labels and "پشتیبانی پرداخت" in labels


def test_payment_support_start_opens_linked_payment_ticket():
    attempt_id = uuid4()
    domain = SimpleNamespace(payment_support=MagicMock(return_value=(attempt_id, "شارژ کیف پول")))
    message = SimpleNamespace(text="/start pay_" + "a" * 24, answer=AsyncMock())
    state = _state()

    async def exercise():
        await start.command_start(message, object(), ACTOR, domain, state)
        data = await state.get_data()
        assert data["ticket_category"] == "payment"
        assert data["payment_attempt"] == pack_uuid(attempt_id)
        assert "شارژ کیف پول" in message.answer.await_args.args[0]
        # An invalid reference still opens payment support, without any linked context.
        domain.payment_support.side_effect = LookupError
        await start.command_start(message, object(), ACTOR, domain, state)
        assert (await state.get_data())["payment_attempt"] is None

    asyncio.run(exercise())


def test_dashboard_is_a_deterministic_png_and_the_service_card_is_gone():
    png = render_png(DashboardStats(12_500_005, 3, 12))
    assert png.startswith(b"\x89PNG") and png == render_png(DashboardStats(12_500_005, 3, 12))
    # P5-U08: only Home keeps a graphic; no per-service image renderer remains.
    from flexvpn.telegram_bot import dashboard

    assert not hasattr(dashboard, "render_service_card")


def test_bot_domain_topup_payment_url_and_detail(
    engine, setup, data, phase2_owner, bootstrap_config
):
    configure_wallet(engine, phase2_owner, **TOPUP, **TRANSFER)
    domain = BotDomain(engine, bootstrap_config, files=setup.files)
    topup = domain.create_topup(data.actor, 500_000, key="bot-topup")
    url = domain.topup_payment(data.actor, topup.id, "FlexVP_Bot")
    query = parse_qs(urlsplit(url).query)
    assert url.startswith(bootstrap_config.payment_url) and query["bot"] == ["FlexVP_Bot"]
    assert len(query["checkout"][0]) == 43
    # A repeated tap replays the same live attempt.
    assert domain.topup_payment(data.actor, topup.id, "FlexVP_Bot") == url
    assert domain.topup_detail(data.actor, topup.id).state == "awaiting"
    assert domain.wallet_overview(data.actor).transfer_enabled
    summary = domain.account_summary(data.actor)
    assert summary.telegram_id == 111 and summary.joined_at <= datetime.now(UTC)
    with Session(engine) as session:
        assert session is not None
