# ruff: noqa: F811
"""Phase 4-B Telegram handler contracts, navigation and late-payment wiring."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from bot_harness import detached_routers  # noqa: F401 - autouse: no router state leaks
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_payments import PDF, RECEIPT, expired, setup  # noqa: F401
from ui_helpers import plain

from flexvpn.access import PermissionCode
from flexvpn.bot_appearance import DEFAULT_EMOJIS, EffectiveEmoji
from flexvpn.models import LatePaymentClaim, PaymentReceipt
from flexvpn.service_lifecycle import DeletionPreview, ServiceBusy
from flexvpn.support import MessageView, StaleTicket, TicketSummary, TicketView
from flexvpn.telegram_bot.callbacks import pack_uuid
from flexvpn.telegram_bot.dashboard import DashboardStats
from flexvpn.telegram_bot.domain import BotDomain, CheckoutOfferView, DashboardView, ServiceView
from flexvpn.telegram_bot.middleware import NavigationStateMiddleware
from flexvpn.telegram_bot.operations import LateState
from flexvpn.telegram_bot.routers import admin_panel, build_router, commerce, services, support
from flexvpn.telegram_bot.routers.common import MAIN_MENU_EMOJI_KEYS, more_menu_rows

ACTOR = SimpleNamespace(user_id=uuid4())


def _buttons(markup):
    return [button for row in markup.inline_keyboard for button in row]


def _texts(markup):
    return [plain(button.text) for button in _buttons(markup)]


def service(kind="paid"):
    return ServiceView(
        uuid4(),
        "خانه",
        kind,
        "active",
        "پلن",
        1_000_000_000,
        2,
        datetime.now(UTC),
        False,
        None,
        None,
    )


def test_router_builds_with_phase4b_handlers():
    # Routers are module singletons; another test may already have attached them.
    root = support.router.parent_router or build_router()
    names = [router.name for router in root.sub_routers]
    assert names.index("support") < names.index("fallback")
    assert {"admin-panel", "support", "services"} <= set(names)


def test_admin_panel_entry_replaces_emoji_shortcut():
    emoji = {
        key: EffectiveEmoji(key, DEFAULT_EMOJIS[key][0], None, None, None, True)
        for key in MAIN_MENU_EMOJI_KEYS
    }
    # Stage 5.5 (#86): management entries live in «امکانات بیشتر».
    rows = more_menu_rows(DashboardView(DashboardStats(0, 0, 0), False, True, True), emoji)
    labels = [plain(button.text) for row in rows for button in row]
    assert "پنل مدیریت" in labels and "مدیریت ایموجی‌ها" not in labels


def test_admin_panel_denies_without_fresh_permission(monkeypatch):
    from flexvpn.access import Scope
    from flexvpn.telegram_bot.admin_quick import QuickAccess
    from flexvpn.telegram_bot.routers import admin_quick

    rendered = AsyncMock()
    monkeypatch.setattr(admin_quick, "edit_or_send", rendered)
    callback = SimpleNamespace(data="admin:menu", answer=AsyncMock())
    state = AsyncMock()
    domain = SimpleNamespace(
        quick_access=MagicMock(return_value=None),
        emojis=MagicMock(return_value={}),
        pending_review_count=MagicMock(return_value=None),
        config=SimpleNamespace(admin_url="https://admin.example.test"),
    )
    asyncio.run(admin_quick.quick_menu(callback, ACTOR, domain, state))
    callback.answer.assert_awaited_with("دسترسی ندارید.", show_alert=True)
    rendered.assert_not_awaited()
    domain.quick_access.return_value = QuickAccess(
        False, {PermissionCode.SUPPORT_TICKETS_READ: Scope.GLOBAL}
    )
    asyncio.run(admin_quick.quick_menu(callback, ACTOR, domain, state))
    markup = rendered.await_args.args[2]
    # Ticket access alone: no quick operations, only «More» (tickets live there) and Back.
    assert _texts(markup) == ["بیشتر …", "بازگشت"]


def test_service_detail_lifecycle_buttons_and_trial(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    for kind, renew in (("paid", True), ("trial", False)):
        item = service(kind)
        domain = SimpleNamespace(service_detail=MagicMock(return_value=(item, 0)))
        callback = SimpleNamespace(data=f"svc:{pack_uuid(item.id)}", answer=AsyncMock())
        asyncio.run(services.service_detail(callback, ACTOR, domain))
        labels = _texts(rendered.await_args.args[2])
        assert ("تمدید" in labels) is renew
        # Stage 5.5 (#86): primary actions on the detail, the rest in «تنظیمات سرویس».
        assert {"لینک اتصال و QR", "تنظیمات سرویس", "بازگشت", "خانه"} <= set(labels)
        domain.service = MagicMock(return_value=item)
        callback.data = f"svc-set:{pack_uuid(item.id)}"
        asyncio.run(services.service_settings(callback, ACTOR, domain))
        settings = _texts(rendered.await_args.args[2])
        assert ("کد تمدید هدیه" in settings) is renew
        assert ("تمدید خودکار" in settings) is renew
        assert {"تغییر نام", "تغییر لینک", "تاریخچه", "حذف سرویس"} <= set(settings)
        assert {"بازگشت", "خانه"} <= set(settings)


def test_link_screen_copy_button_and_no_activation_claim(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    monkeypatch.setattr(services, "ensure_current_membership", AsyncMock(return_value=True))
    sub_id = uuid4()
    from flexvpn.customer_controls import GuideConfiguration

    domain = SimpleNamespace(
        access_link=AsyncMock(return_value=SecretStr("https://x.test/s/t")),
        guides=MagicMock(return_value=GuideConfiguration()),
    )
    callback = SimpleNamespace(data=f"svc-link:{pack_uuid(sub_id)}", answer=AsyncMock())
    asyncio.run(services.service_link(callback, object(), ACTOR, domain))
    text, markup = rendered.await_args.args[1], rendered.await_args.args[2]
    assert "https://x.test/s/t" in text and "شروع نمی‌کند" in text
    copy = next(b for b in _buttons(markup) if plain(b.text) == "کپی لینک")
    assert copy.copy_text is not None and copy.copy_text.text == "https://x.test/s/t"
    assert {"بازگشت", "خانه"} <= set(_texts(markup))
    domain.access_link = AsyncMock(side_effect=LookupError)
    callback.answer = AsyncMock()
    asyncio.run(services.service_link(callback, object(), ACTOR, domain))
    callback.answer.assert_awaited_with("لینک این سرویس در دسترس نیست.", show_alert=True)


def test_delete_requires_explicit_confirmation_with_warnings(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    monkeypatch.setattr(services, "ensure_current_membership", AsyncMock(return_value=True))
    item = service()
    domain = SimpleNamespace(
        service=MagicMock(return_value=item),
        deletion_preview=MagicMock(return_value=DeletionPreview(gifted=True)),
        delete_service=MagicMock(),
    )
    callback = SimpleNamespace(data=f"svc-del:{pack_uuid(item.id)}", answer=AsyncMock())
    asyncio.run(services.service_delete_confirm(callback, object(), ACTOR, domain))
    text = rendered.await_args.args[1]
    assert "برگشت‌پذیر نیست" in text and "بازپرداخت" in text and "خریدار هدیه" in text
    domain.delete_service.assert_not_called()
    domain.delete_service.side_effect = ServiceBusy("busy")
    callback = SimpleNamespace(data=f"svc-del-ok:{pack_uuid(item.id)}", answer=AsyncMock())
    asyncio.run(services.service_delete(callback, object(), ACTOR, domain))
    callback.answer.assert_awaited_with(services.BUSY, show_alert=True)


def _ticket_view(status="open"):
    summary = TicketSummary(
        uuid4(), 1001, "technical", status, "admin", "normal", 3, datetime.now(UTC)
    )
    messages = [
        MessageView(uuid4(), "customer", "سلام <b>", False, datetime.now(UTC)),
        MessageView(uuid4(), "admin", None, True, datetime.now(UTC)),
    ]
    return TicketView(summary, messages, status == "closed")


def test_customer_ticket_screen_escapes_text_and_offers_attachment():
    view = _ticket_view()
    text = support.ticket_text(view)
    assert "&lt;b&gt;" in text and "پشتیبانی" in text and "#1001" in text
    labels = _texts(support.ticket_markup(view))
    assert {"ارسال پیام", "بستن تیکت", "پیوست 1", "بازگشت", "خانه"} <= set(labels)
    closed = _texts(support.ticket_markup(_ticket_view("closed")))
    assert "بازگشایی تیکت" in closed and "ارسال پیام" not in closed


def test_customer_ticket_creation_handler_and_limit(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(support, "edit_or_send", rendered)
    monkeypatch.setattr(support, "incoming_attachment", AsyncMock(return_value=None))
    state = AsyncMock()
    state.get_data.return_value = {"ticket_category": "payment"}
    message = SimpleNamespace(
        text="رسید را فرستادم",
        caption=None,
        chat=SimpleNamespace(id=5),
        message_id=9,
        answer=AsyncMock(),
    )
    domain = SimpleNamespace(create_ticket=MagicMock(return_value=_ticket_view()))
    asyncio.run(support.ticket_message(message, object(), ACTOR, domain, state))
    args = domain.create_ticket.call_args.args
    assert args[1] == "payment" and args[4] == "tg:5:9"
    state.clear.assert_awaited()
    domain.create_ticket.side_effect = PermissionError
    message.answer = AsyncMock()
    asyncio.run(support.ticket_message(message, object(), ACTOR, domain, state))
    assert "حداکثر 3 تیکت" in message.answer.await_args.args[0]


def test_admin_stale_ticket_action_alerts_and_refreshes(monkeypatch):
    shown = AsyncMock()
    monkeypatch.setattr(admin_panel, "show_admin_ticket", shown)
    ticket_id = uuid4()
    domain = SimpleNamespace(admin_ticket_action=MagicMock(side_effect=StaleTicket("x")))
    callback = SimpleNamespace(data=f"adm-tx:{pack_uuid(ticket_id)}:3:close", answer=AsyncMock())
    asyncio.run(admin_panel.ticket_action(callback, ACTOR, domain))
    callback.answer.assert_awaited_with(admin_panel.STALE, show_alert=True)
    shown.assert_awaited_once()
    callback = SimpleNamespace(data=f"adm-tx:{pack_uuid(ticket_id)}:3:delete", answer=AsyncMock())
    asyncio.run(admin_panel.ticket_action(callback, ACTOR, domain))
    callback.answer.assert_awaited_with("این عملیات قابل انجام نیست.", show_alert=True)


def test_broadcast_confirmation_requires_live_preview_and_keeps_flow_state():
    callback = SimpleNamespace(data="adm-bco:copy", answer=AsyncMock())
    state = AsyncMock()
    state.get_data.return_value = {}
    domain = SimpleNamespace(create_broadcast=MagicMock())
    asyncio.run(admin_panel.broadcast_confirm(callback, ACTOR, domain, state))
    domain.create_broadcast.assert_not_called()
    callback.answer.assert_awaited_with(
        "این پیش‌نمایش منقضی شده است؛ دوباره شروع کنید.", show_alert=True
    )

    storage = MemoryStorage()
    fsm = FSMContext(storage=storage, key=StorageKey(bot_id=1, chat_id=2, user_id=2))

    async def exercise():
        await fsm.set_state(admin_panel.AdminInput.broadcast)
        handler = AsyncMock(return_value="ok")
        middleware = NavigationStateMiddleware()
        await middleware(handler, SimpleNamespace(data="adm-bco:copy"), {"state": fsm})
        assert await fsm.get_state() is not None
        await middleware(handler, SimpleNamespace(data="nav:home"), {"state": fsm})
        assert await fsm.get_state() is None
        await storage.close()

    asyncio.run(exercise())


def test_protected_broadcast_source_is_refused():
    state = AsyncMock()
    state.get_data.return_value = {"broadcast_audience": "all"}
    bot = SimpleNamespace(copy_message=AsyncMock())
    message = SimpleNamespace(has_protected_content=True, answer=AsyncMock())
    domain = SimpleNamespace(audience_count=MagicMock(return_value=3))
    asyncio.run(admin_panel.broadcast_preview(message, bot, ACTOR, domain, state))
    bot.copy_message.assert_not_awaited()
    assert "محافظت‌شده" in message.answer.await_args.args[0]


def test_payment_status_offers_late_payment_only_when_available(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(commerce, "edit_or_send", rendered)
    order_id = uuid4()
    callback = SimpleNamespace(data=f"pay-status:{pack_uuid(order_id)}", answer=AsyncMock())
    from flexvpn.telegram_bot.wallet_domain import PaymentDetail

    domain = SimpleNamespace(
        order_detail=MagicMock(return_value=PaymentDetail("expired")),
        late_state=MagicMock(return_value=LateState(False, False)),
    )
    asyncio.run(commerce.payment_status(callback, ACTOR, domain))
    assert "واریز خارج از زمان" not in _texts(rendered.await_args.args[2])
    domain.late_state.return_value = LateState(True, False)
    asyncio.run(commerce.payment_status(callback, ACTOR, domain))
    assert _texts(rendered.await_args.args[2])[:2] == ["واریز خارج از زمان", "پرداخت جدید"]


def test_late_receipt_handler_rejects_untrusted_content(monkeypatch):
    monkeypatch.setattr(
        commerce, "incoming_attachment", AsyncMock(return_value=(b"GIF89a....", "receipt.jpg"))
    )
    state = AsyncMock()
    state.get_data.return_value = {"late_order": pack_uuid(uuid4())}
    message = SimpleNamespace(chat=SimpleNamespace(id=1), message_id=2, answer=AsyncMock())
    domain = SimpleNamespace(submit_late_receipt=MagicMock())
    asyncio.run(commerce.late_payment_receipt(message, object(), ACTOR, domain, state))
    domain.submit_late_receipt.assert_not_called()
    # New receipts are JPEG/PNG only (spec §4.5); the refusal says so.
    assert "PNG" in message.answer.await_args.args[0]
    assert "PDF" not in message.answer.await_args.args[0]


def test_late_payment_claim_and_manual_receipt(
    engine, setup, data, phase2_owner, bootstrap_config, monkeypatch
):
    domain = BotDomain(engine, bootstrap_config, files=setup.files)
    order, _ = expired(engine, data, phase2_owner)
    assert domain.late_state(data.actor, order.id) == LateState(True, False)
    # Another customer never sees or claims this order's late path.
    assert domain.late_state(data.recipient, order.id) == LateState(False, False)
    with pytest.raises(LookupError):
        domain.create_late_claim(data.recipient, order.id)
    domain.create_late_claim(data.actor, order.id)
    domain.create_late_claim(data.actor, order.id)
    assert domain.late_state(data.actor, order.id) == LateState(True, True)
    # A PDF late receipt is refused before anything is stored (spec §4.5).
    with pytest.raises(ValueError):
        domain.submit_late_receipt(data.actor, order.id, PDF, "application/pdf", "tg-late:1:1")
    domain.submit_late_receipt(data.actor, order.id, RECEIPT, "image/png", "tg-late:1:2")
    domain.submit_late_receipt(data.actor, order.id, RECEIPT, "image/png", "tg-late:1:2")
    with Session(engine) as session:
        assert len(list(session.scalars(select(LatePaymentClaim)))) == 1
        receipts = list(session.scalars(select(PaymentReceipt)))
        assert [r.submission_type for r in receipts] == ["late"]
    # The late window closes; the action disappears without touching the old reservation.
    from flexvpn.telegram_bot import operations

    monkeypatch.setattr(operations, "timedelta", lambda seconds: timedelta(0))
    with pytest.raises(LookupError):
        domain.create_late_claim(data.actor, order.id)


def _order_markup_callback(rendered, prefix):
    return next(
        b.callback_data for b in _buttons(rendered.await_args.args[2]) if prefix in b.callback_data
    )


def test_order_intents_use_per_render_nonce_and_reject_nonce_free_callbacks(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(commerce, "edit_or_send", rendered)
    monkeypatch.setattr(commerce, "ensure_current_membership", AsyncMock(return_value=True))
    plan = SimpleNamespace(name="پلن", traffic_bytes=10**10, duration_days=30, price_rial=100)
    product_id = uuid4()
    keys = []
    created = SimpleNamespace(id=uuid4(), service_amount_rial=100)
    domain = SimpleNamespace(
        # #51: every render stores a new checkout snapshot; its id is the per-render intent.
        purchase_offer=MagicMock(
            side_effect=lambda actor, product: (
                plan,
                CheckoutOfferView(uuid4(), None, 100, 0, 0, False),
            )
        ),
        create_order=MagicMock(side_effect=lambda actor, product, key: keys.append(key) or created),
        order_offer=MagicMock(
            return_value=CheckoutOfferView(uuid4(), created.id, 100, 1, 0, False)
        ),
        quick_access=MagicMock(return_value=None),  # an ordinary customer
    )
    query = SimpleNamespace(data=f"plan:{pack_uuid(product_id)}", answer=AsyncMock())

    async def exercise():
        await commerce.purchase_confirmation(query, ACTOR, domain)
        first = _order_markup_callback(rendered, "co:")
        assert "🎁 ساخت رایگان سرویس" not in _texts(rendered.await_args.args[2])
        await commerce.purchase_confirmation(query, ACTOR, domain)
        second = _order_markup_callback(rendered, "co:")
        assert first != second and len(first.encode()) <= 64
        # Keyboards rendered before the checkout sessions have no server-side session: they
        # expire without creating anything (owner decision 2026-11-02).
        for tapped in (
            f"order-new:{pack_uuid(product_id)}:abcdef",
            f"order-new:{pack_uuid(product_id)}",
        ):
            await commerce.create_purchase_order(SimpleNamespace(data=tapped, answer=AsyncMock()))
            assert "نشست شما به پایان رسیده است" in rendered.await_args.args[1]

    asyncio.run(exercise())
    assert keys == []
    domain.create_order.assert_not_called()


def test_start_discards_stale_input_state(monkeypatch):
    from flexvpn.telegram_bot.routers import start

    storage = MemoryStorage()
    state = FSMContext(storage=storage, key=StorageKey(bot_id=1, chat_id=2, user_id=2))
    monkeypatch.setattr(start, "ensure_current_membership", AsyncMock(return_value=True))
    monkeypatch.setattr(start, "show_dashboard", AsyncMock())
    domain = SimpleNamespace(onboarding=MagicMock(return_value=False))

    async def exercise():
        await state.set_state("GiftPurchase:recipient")
        await start.command_start(SimpleNamespace(text="/start"), object(), ACTOR, domain, state)
        assert await state.get_state() is None
        await storage.close()

    asyncio.run(exercise())


def _auto_view(sub_id, state, quote=None):
    return SimpleNamespace(
        service=SimpleNamespace(
            id=sub_id, label="خانه", auto_renew_enabled=True, auto_renew_state=state
        ),
        time_enabled=True,
        remaining_time_threshold_seconds=86400,
        traffic_enabled=False,
        remaining_traffic_threshold_bytes=0,
        renewal_quote=quote,
    )


def test_auto_renew_confirmation_shows_plan_and_price_only_when_waiting():
    sub_id = uuid4()
    quote = SimpleNamespace(name="پلن طلایی", price_rial=1_234_560)
    for state, expected in (("WAITING_TOPUP_CONFIRMATION", True), ("ACTIVE", False), (None, False)):
        view = _auto_view(sub_id, state, quote if expected else None)
        markup = services._auto_markup(view, sub_id)
        assert ("تأیید و تمدید" in _texts(markup)) is expected
        text = services._auto_text(view)
        assert ("پلن طلایی" in text and "123,456 تومان" in text) is expected
    waiting = services._auto_markup(_auto_view(sub_id, "WAITING_TOPUP_CONFIRMATION", quote), sub_id)
    accept = next(b for b in _buttons(waiting) if plain(b.text) == "تأیید و تمدید")
    assert accept.callback_data.endswith(":1:1234560") and len(accept.callback_data) <= 64
    # No current plan: no confirm button, a plain notice, and no internal state names.
    gone = _auto_view(sub_id, "WAITING_TOPUP_CONFIRMATION", None)
    assert "تأیید و تمدید" not in _texts(services._auto_markup(gone, sub_id))
    assert "در دسترس نیست" in services._auto_text(gone)


def test_auto_recovery_handler_guards_price_and_maps_failures(monkeypatch):
    from flexvpn.paid_checkout import ProviderUnavailable

    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    monkeypatch.setattr(services, "ensure_current_membership", AsyncMock(return_value=True))
    sub_id = uuid4()
    quote = SimpleNamespace(name="پلن", price_rial=500)
    domain = SimpleNamespace(
        confirm_auto_recovery=AsyncMock(),
        auto_renew=MagicMock(return_value=_auto_view(sub_id, "WAITING_TOPUP_CONFIRMATION", quote)),
    )

    def tap(suffix):
        callback = SimpleNamespace(data=f"auto-rc:{pack_uuid(sub_id)}:{suffix}", answer=AsyncMock())
        asyncio.run(services.auto_recovery(callback, object(), ACTOR, domain))
        return callback

    tap("1:500")
    domain.confirm_auto_recovery.assert_awaited_with(ACTOR, sub_id, True)
    assert rendered.await_count == 1
    domain.confirm_auto_recovery.reset_mock()
    # The catalog price moved after the screen was shown: re-show, never charge unseen.
    changed = tap("1:400")
    domain.confirm_auto_recovery.assert_not_awaited()
    assert "تغییر کرده" in changed.answer.await_args.args[0] and rendered.await_count == 2
    # The plan disappeared entirely.
    domain.auto_renew.return_value = _auto_view(sub_id, "WAITING_TOPUP_CONFIRMATION", None)
    tap("1:500")
    domain.confirm_auto_recovery.assert_not_awaited()
    domain.auto_renew.return_value = _auto_view(sub_id, "WAITING_TOPUP_CONFIRMATION", quote)
    domain.confirm_auto_recovery.side_effect = ProviderUnavailable()
    assert "کمی بعد" in tap("0").answer.await_args.args[0]
    domain.confirm_auto_recovery.side_effect = ValueError
    assert "معتبر نیست" in tap("1:500").answer.await_args.args[0]
    for bad in ("7", "1", "1:x", "0:500", "1:500:9"):
        domain.confirm_auto_recovery.reset_mock()
        tap(bad).answer.assert_awaited_once()
        domain.confirm_auto_recovery.assert_not_awaited()


def _listing(count, page, pages=None):
    items = [
        ServiceView(uuid4(), f"سرویس {i}", "paid", "active", "پلن", 1, 2, None, False, None, None)
        for i in range(count)
    ]
    return SimpleNamespace(items=items, page=page, pages=pages or 1)


def test_service_list_pager_buttons_by_page_position(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    domain = SimpleNamespace(services_page=MagicMock())

    def show(page, listing):
        domain.services_page.return_value = listing
        callback = SimpleNamespace(data=f"svcs:{page}", answer=AsyncMock())
        asyncio.run(services.services_page(callback, ACTOR, domain))
        return _texts(rendered.await_args.args[2]), _buttons(rendered.await_args.args[2])

    texts, _ = show(0, _listing(3, 0, 1))
    assert not any("صفحه" in t or "بعدی" in t or "قبلی" in t for t in texts)
    assert texts[-1] == "بازگشت" and "خانه" not in texts  # Depth 1: Back only.
    texts, _ = show(0, _listing(8, 0, 3))
    assert "صفحه 1 از 3" in texts and "› بعدی" in texts and "قبلی ‹" not in texts
    texts, buttons = show(1, _listing(8, 1, 3))
    assert {"قبلی ‹", "صفحه 2 از 3", "› بعدی"} <= set(texts)
    assert next(b for b in buttons if b.text == "› بعدی").callback_data == "svcs:2"
    assert next(b for b in buttons if b.text == "قبلی ‹").callback_data == "svcs:0"
    texts, _ = show(2, _listing(2, 2, 3))
    assert "صفحه 3 از 3" in texts and "› بعدی" not in texts and "قبلی ‹" in texts
    domain.services_page.assert_called_with(ACTOR, 2)
    for bad in ("svcs:x", "svcs:-1", "svcs:", "svcs:1234567"):
        callback = SimpleNamespace(data=bad, answer=AsyncMock())
        asyncio.run(services.services_page(callback, ACTOR, domain))
        callback.answer.assert_awaited_once()


def test_replaced_screen_is_retired_when_edit_is_impossible():
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.types import Message

    from flexvpn.telegram_bot import ui

    old = MagicMock(spec=Message)
    old.photo = None
    old.edit_text = AsyncMock(
        side_effect=TelegramBadRequest(method=MagicMock(), message="message can't be edited")
    )
    old.answer = AsyncMock(return_value="new")
    old.delete = AsyncMock()
    event = MagicMock(spec=ui.CallbackQuery)
    event.message = old
    event.answer = AsyncMock()

    async def flow():
        shown = await ui.edit_or_send(event, "متن", None)
        await ui.settle()  # the replaced screen is retired in the background
        return shown

    assert asyncio.run(flow()) == "new"
    old.answer.assert_awaited_once()
    old.delete.assert_awaited_once()


def test_gift_renewal_code_screens_show_code_once_with_revoke(monkeypatch):
    from flexvpn.renewal_codes import IssuedRenewalCode, RenewalCodeError

    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    monkeypatch.setattr(services, "ensure_current_membership", AsyncMock(return_value=True))
    sub_id = uuid4()
    issued = IssuedRenewalCode("ABCD-EFGH-IJKL-MNOP-QRST-UVWX", datetime.now(UTC))
    domain = SimpleNamespace(issue_renewal_code=MagicMock(return_value=issued))
    callback = SimpleNamespace(data=f"gcode:{pack_uuid(sub_id)}", answer=AsyncMock())
    asyncio.run(services.gift_code_issue(callback, ACTOR, MagicMock(), domain))
    text = rendered.await_args.args[1]
    assert issued.raw in text and "دسترسی به سرویس" in text and "یک‌بار" in text
    assert "لغو این کد" in _texts(rendered.await_args.args[2])
    domain.issue_renewal_code.side_effect = RenewalCodeError("unavailable")
    asyncio.run(services.gift_code_issue(callback, ACTOR, MagicMock(), domain))
    assert callback.answer.await_args.args[0].startswith("این سرویس")


def test_gift_code_for_a_legacy_service_offers_a_new_plan(monkeypatch):
    """Issue #78: after a cutover the old panel's service gets no renewal code; the owner sees
    the legacy message with «خرید سرویس», like the renewal button."""
    from flexvpn.orders import LegacyRenewalClosed

    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    monkeypatch.setattr(services, "ensure_current_membership", AsyncMock(return_value=True))
    sub_id = uuid4()
    domain = SimpleNamespace(issue_renewal_code=MagicMock(side_effect=LegacyRenewalClosed()))
    callback = SimpleNamespace(data=f"gcode:{pack_uuid(sub_id)}", answer=AsyncMock())
    asyncio.run(services.gift_code_issue(callback, ACTOR, MagicMock(), domain))
    text = rendered.await_args.args[1]
    assert "پلن فعلی دیگر قابل تمدید نیست" in text and "پلن‌های جدید" in text
    assert "خرید سرویس" in _texts(rendered.await_args.args[2])
    assert "لغو این کد" not in _texts(rendered.await_args.args[2])
    callback.answer.assert_not_awaited()
