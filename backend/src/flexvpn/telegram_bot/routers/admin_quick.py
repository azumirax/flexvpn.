"""Telegram Admin quick operations: menu, customer quick view, services, payments, wallets,
free services, problems and status.

Security model (on top of private-chat-only identity middleware):
- Buttons are rendered from current permissions, but every handler calls a facade method that
  re-resolves the admin and rechecks the exact permission and customer scope in its own
  transaction, so a revoked or forwarded button fails closed.
- Other mutations pass one explicit confirmation screen. That screen stores a server-side
  intent snapshot (FSM, per chat+user) with a fresh nonce and a UUID; the confirm button carries
  only the nonce. The executed values are exactly the displayed ones, a stale screen's nonce is
  rejected, and a double tap replays the same idempotency key (or business key) in the domain.
- A manual free service and a manual cash credit run as soon as their data is complete (spec
  §6.6, no confirmation or reason step); the step's server-side nonce is their idempotency key.
"""

import asyncio
import re
from collections.abc import Callable
from html import escape
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from aiogram import Bot, Dispatcher, F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
)

from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.admin_sessions import AuthenticationRequired
from flexvpn.bot_appearance import EffectiveEmoji
from flexvpn.idempotency import IdempotencyConflict, OperationInProgress
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.inventory import SoldOut
from flexvpn.payment_reasons import DECISION_ERRORS, QUICK_DECISION_ERRORS, REVIEW_REASON_LABELS
from flexvpn.payment_review import QUICK_REASON_MAX, DecisionInput, QuickAction
from flexvpn.providers.base import ProviderError
from flexvpn.telegram_bot.admin_quick import (
    LOW_STOCK_UNITS,
    AdminService,
    Identity,
    Lookup,
    OrderLine,
    QuickAccess,
    ReviewCard,
    StockLine,
)
from flexvpn.telegram_bot.callbacks import callback as cb
from flexvpn.telegram_bot.callbacks import new_nonce, unpack_uuid, valid_nonce
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.formatting import bytes_text, expiry_text, jalali, toman
from flexvpn.telegram_bot.navigation import Navigation
from flexvpn.telegram_bot.presentation import admin_heading, appearance
from flexvpn.telegram_bot.ui import (
    add_navigation,
    answer,
    button,
    discard_input,
    keyboard,
    keyboard_press,
    reply,
    safe,
    send_file,
)
from flexvpn.telegram_bot.ui import edit_or_send as _show

router = Router(name="admin-quick")


async def edit_or_send(
    event: Message | CallbackQuery, text: str, reply_markup: InlineKeyboardMarkup | None
) -> object:
    """Every quick-operation screen opens with the same Admin-mappable heading icon."""
    return await _show(event, admin_heading(text), reply_markup)


DENIED = "دسترسی ندارید."
MISSING = "این مورد پیدا نشد یا در محدودهٔ دسترسی شما نیست."
EXPIRED = "این صفحه منقضی شده است؛ دوباره از پنل مدیریت شروع کنید."
INVALID = "درخواست نامعتبر است."
HOME = "admin:menu"
DENIED_ERRORS = (PermissionDenied, PermissionError, AuthenticationRequired)

SERVICE_STATE = {
    "provisioning": "در حال ساخت",
    "on_hold": "در انتظار اولین اتصال",
    "active": "فعال",
    "expired": "منقضی",
    "disabled": "غیرفعال",
    "error": "خطا",
}
ORIGIN = {
    "manual": "سرویس رایگان (ساخت مدیر)",
    "trial": "تست رایگان",
    "paid": "خرید",
    "imported": "سرویس قبلی (افزوده‌شده توسط مشتری)",
}
OPERATION = {
    "provision": "ساخت",
    "renew": "تمدید",
    "disable": "غیرفعال‌سازی",
    "enable": "فعال‌سازی",
    "rotate_link": "تغییر لینک",
}
OPERATION_STATUS = {
    "pending": "در صف",
    "running": "در حال اجرا",
    "uncertain": "نتیجه نامعلوم (در پنل وب بررسی شود)",
    "failed": "ناموفق",
    "succeeded": "موفق",
    "refunded": "بازپرداخت‌شده",
}
PROVIDER_ERROR = {
    "auth_configuration": "پیکربندی دسترسی سرویس‌دهنده",
    "timeout": "پایان مهلت پاسخ",
    "network": "خطای شبکه",
    "provider_unavailable": "سرویس‌دهنده در دسترس نیست",
    "not_found": "حساب در سرویس‌دهنده پیدا نشد",
    "invalid_request": "درخواست نامعتبر",
    "conflict": "تعارض با حساب موجود",
    "malformed_response": "پاسخ نامعتبر",
    "retryable_read": "خطای موقت خواندن",
    "unsupported": "پشتیبانی‌نشده",
    "uncertain_mutation": "نتیجهٔ تغییر نامشخص",
    "reenable_manual_review": "فعال‌سازی نیازمند بررسی دستی",
    "renewal_manual_review": "تمدید نیازمند بررسی دستی",
    "rotation_not_applied": "تغییر لینک اعمال نشد",
    # Issue #83
    "permission_denied": "کلید API مجوز این کار را ندارد",
    "rate_limited": "محدودیت تعداد درخواست پنل",
    "capability_restricted": "پس از خطای واقعی پنل موقتاً متوقف است (چیزی ارسال نشد)",
}
RESTRICTION = {
    "REFUND_PENDING": "در انتظار بازپرداخت",
    "REFUNDED": "بازپرداخت‌شده",
    "VOLUNTARY_DELETE": "حذف‌شده توسط مشتری",
    "ENDED_REMOVED": "حذف خودکار پس از پایان سرویس",
}
ORDER_STATUS = {
    "topup_pending": "شارژ در انتظار پرداخت",
    "topup_credited": "شارژ تأییدشده",
    "topup_cash_credited": "واریز به کیف پول",
    "topup_cancelled": "شارژ لغوشده",
    "pending": "در انتظار تأمین",
    "reserved": "در انتظار پرداخت",
    "paid": "پرداخت‌شده",
    "cancelled": "لغوشده",
    "invalidated": "نامعتبرشده",
}
ORDER_KIND = {"purchase": "خرید", "renewal": "تمدید", "topup": "شارژ کیف پول"}
FULFILLMENT = {
    "pending": "در انتظار تحویل",
    "delivered": "تحویل‌شده",
    "manual_review": "نیازمند بررسی",
}
ATTEMPT_STATUS = {
    "awaiting_evidence": "در انتظار واریز",
    "evidence_submitted": "رسید ارسال شد",
    "expired": "منقضی",
    "cancelled": "لغوشده",
    "accepted": "تأییدشده",
}
DECISION_LABEL = {
    "ACCEPT": "تأیید و تسویهٔ سفارش",
    "AUTO_ACCEPT": "تأیید خودکار",
    "CASH_CREDIT": "شارژ کیف پول مشتری",
    "REJECT": "رد پرداخت",
}
REVIEW_REASONS = REVIEW_REASON_LABELS
SMS_CATEGORY = {
    "CREDIT": "واریز",
    "DEBIT": "برداشت",
    "PURCHASE": "خرید",
    "OTP": "رمز پویا",
    "UNKNOWN": "نامشخص",
}
SIGNALS = {
    "payment_reviews_pending": "پرداخت‌های در انتظار بررسی",
    "fulfillment_manual_review": "تحویل نیازمند بررسی دستی",
    "fulfillment_delayed": "تحویل با تأخیر",
    "services_error": "سرویس‌های دارای خطا",
    "provider_operations_uncertain": "عملیات نامشخص سرویس‌دهنده",
    "refunds_pending_review": "بازپرداخت در انتظار بررسی",
    "refunds_payout_pending": "بازپرداخت در انتظار واریز",
    "sms_unprocessed": "پیامک‌های پردازش‌نشده",
}
# Drill-down destinations for problem signals that the quick panel can open.
SIGNAL_TARGETS = {
    "payment_reviews_pending": "qp:0",
    "fulfillment_manual_review": "qa:po:manual_review",
    "fulfillment_delayed": "qa:po:delayed",
    "services_error": "qa:pse",
    "provider_operations_uncertain": "qa:pop",
}
READINESS = {"database": "پایگاه داده", "schema": "نسخهٔ پایگاه داده", "redis": "Redis"}
DEVICE_HEALTH = {"ONLINE": "آنلاین", "STALE": "تأخیر", "OFFLINE": "آفلاین", "DISABLED": "غیرفعال"}
REASONS: dict[str, tuple[str, ...]] = {
    "block": ("تخلف از قوانین", "درخواست مشتری"),
    "unblock": ("رفع محدودیت پس از بررسی", "درخواست مشتری"),
    "trial": ("مشکل در تست قبلی", "درخواست پشتیبانی"),
}
CONFLICTS = {
    "BANK_REFERENCE_CONFLICT": "این شمارهٔ پیگیری قبلاً روی همین حساب ثبت شده است.",
    "Evidence already consumed": "این پیامک بانکی قبلاً برای پرداخت دیگری استفاده شده است.",
    "Only linked production evidence may fund review": "فقط پیامک واقعی همین بررسی مجاز است.",
    "Select linked bank evidence for its single-use claim": "پیامک بانکی مرتبط را انتخاب کنید.",
    "Select the linked bank evidence for its single-use claim": "پیامک بانکی مرتبط را انتخاب کنید.",
    "Parsed amount mismatch requires explicit override reason": "اختلاف مبلغ؛ دلیل لازم است.",
    "Unresolved provider operation; reconcile before new work": "عملیات قبلی سرویس نهایی نشده است.",
    "Only disabled services can be re-enabled": "فقط سرویس غیرفعال قابل فعال‌سازی است.",
    "Invalid subscription state transition": "در وضعیت فعلی سرویس این تغییر ممکن نیست.",
    "Customer unavailable": "این مشتری فعال نیست یا مسدود است.",
    "Only reserved unpaid orders may settle": "این سفارش دیگر قابل تسویه نیست؛ از «جزئیات» یا "
    "پنل وب (واریز به کیف پول نقدی) اقدام کنید.",
    "Only a pending top-up may be credited": "این شارژ کیف پول دیگر باز نیست؛ از «جزئیات» یا "
    "پنل وب اقدام کنید.",
    "No enabled provider mapping": "این پلن به سرویس‌دهنده متصل نیست.",
    "No selectable product version": "این پلن در حال حاضر قابل ارائه نیست.",
}


class AdminQuick(StatesGroup):
    lookup = State()
    text = State()
    choose = State()
    confirm = State()
    # «رد واریزی با دلیل»: waiting for the reason text of one review (Stage 3A).
    quick_reason = State()


class _Stop(Exception):
    """A handler already informed the admin; stop without a second reply."""


def _is_message(event: object) -> bool:
    # Callback queries carry `data`; typed admin input is a Message.
    return isinstance(event, Message) or not hasattr(event, "data")


async def _notify(event: Message | CallbackQuery, text: str) -> None:
    if _is_message(event):
        # Under a typed answer: a way back is always one tap away (P5-U10).
        await event.answer(text, reply_markup=_nav([], HOME, 1))
    else:
        await answer(cast(CallbackQuery, event), text, show_alert=True)


def _error_text(error: Exception) -> str:
    if isinstance(error, DENIED_ERRORS):
        return DENIED
    if isinstance(error, SoldOut):
        return "موجودی این پلن تمام شده است."
    code = getattr(error, "code", None)
    if isinstance(code, str) and code in DECISION_ERRORS:
        return DECISION_ERRORS[code]
    if isinstance(code, str) and code in QUICK_DECISION_ERRORS:
        return QUICK_DECISION_ERRORS[code]
    if isinstance(error, IdempotencyConflict):
        return EXPIRED
    if isinstance(error, OperationInProgress):
        return "این درخواست در حال انجام است؛ چند لحظه بعد وضعیت را ببینید."
    if isinstance(error, LookupError):
        return MISSING
    return CONFLICTS.get(str(error), "این عملیات در وضعیت فعلی ممکن نیست.")


async def _load[T](
    event: Message | CallbackQuery, fn: Callable[..., T], *args: Any, **kw: Any
) -> T:
    try:
        return await asyncio.to_thread(fn, *args, **kw)
    except (*DENIED_ERRORS, LookupError, ValueError) as error:
        await _notify(event, _error_text(error))
        raise _Stop from None


def _parts(callback: CallbackQuery, prefix: str, count: int) -> list[str]:
    parts = (callback.data or "").split(":")
    if len(parts) != count + 1 or parts[0] != prefix:
        raise ValueError("Malformed callback")
    return parts[1:]


def _notice_origin(callback: CallbackQuery, prefix: str, count: int) -> tuple[list[str], bool]:
    """Parts of a callback that may end in ``:n`` (tapped on a retained admin notice)."""
    data = callback.data or ""
    notice = data.endswith(":n")
    parts = data.removesuffix(":n").split(":") if notice else data.split(":")
    if len(parts) != count + 1 or parts[0] != prefix:
        raise ValueError("Malformed callback")
    return parts[1:], notice


async def _from_notice(callback: CallbackQuery) -> Message | CallbackQuery:
    """A notice stays in chat untouched: its follow-up screen is a new message below it."""
    if isinstance(callback.message, Message):
        await answer(callback)
        return callback.message
    return callback


def _uuid(callback: CallbackQuery, prefix: str) -> UUID:
    return unpack_uuid(_parts(callback, prefix, 1)[0])


def _who(identity: Identity) -> str:
    name = f"@{safe(identity.username)}" if identity.username else "بدون نام کاربری"
    flag = " · ⛔️ مسدود" if identity.blocked else ""
    return f"👤 <code>{identity.telegram_id}</code> · {name}{flag}"


def _nav(rows: list[list[InlineKeyboardButton]], back: str, depth: int = 2) -> InlineKeyboardMarkup:
    return keyboard(add_navigation(rows, Navigation(depth, back, HOME)))


def _count(value: int, capped: bool = False) -> str:
    return f"{value}+" if capped else str(value)


def _digits(text: str) -> str:
    table = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    return re.sub(r"[\s,،٬_]|تومان", "", text.translate(table))


def _icon(
    emoji: dict[str, EffectiveEmoji], key: str | None, fallback: str, label: str
) -> dict[str, Any]:
    value = emoji.get(key) if key else None
    # Honour the Premium backoff after Telegram rejected a custom emoji.
    if value and value.button_custom_emoji_id and not appearance.blocked():
        return {"text": label, "custom_emoji_id": value.button_custom_emoji_id}
    return {"text": f"{value.fallback if value else fallback} {label}"}


# ------------------------------------------------------------------ menu

# The admin main menu is a Telegram reply keyboard in the admin's private chat: each label opens
# the screen its target callback opens, through the normal dispatcher path (identity, RBAC and
# every recheck as for an inline button). Complete management stays in the web Admin.
KEYBOARD: tuple[tuple[str, str], ...] = (
    ("جست‌وجوی مشتری", "qa:find:card"),
    ("بررسی پرداخت‌ها", "qp:0"),
    ("شارژ کیف پول مشتری", "qa:find:wallet"),
    ("مدیریت سرویس مشتری", "qa:find:services"),
    ("ساخت سرویس رایگان", "qa:create"),
    ("فعال‌سازی مجدد تست رایگان", "qa:find:trials"),
    ("ایموجی‌های ربات", "emoji:menu"),
    ("وضعیت سامانه و مشکلات", "qa:status"),
    ("خلاصهٔ فروش", "qa:sales"),
    ("مقصد فروش محصولات", "qd:0"),
)
# Labels of keyboards already sent with earlier wording keep working until replaced.
LEGACY_LABELS = {
    "شارژ کیف پول": "qa:find:wallet",
    "مدیریت سرویس": "qa:find:services",
    "ساخت سرویس دستی": "qa:create",
    "ریست تست": "qa:find:trials",
    "بازنشانی امکان دریافت تست رایگان": "qa:find:trials",
    "مدیریت ایموجی": "emoji:menu",
    "وضعیت و مشکلات": "qa:status",
    "گزارش فروش": "qa:sales",
}
TARGETS = {**LEGACY_LABELS, **dict(KEYBOARD)}
FULL_WIDTH = 18  # characters; a longer reply-keyboard label gets its own row
WEB_ADMIN = "پنل مدیریت وب"
LEAVE = "بازگشت به منوی مشتری"


def _allowed(access: QuickAccess, target: str) -> bool:
    """Which buttons to show; each destination still re-authorizes on open."""
    p = PermissionCode
    has = access.has
    if target == "qa:create":
        return has(p.SUBSCRIPTIONS_MANUAL_FREE)
    if target == "qa:find:card":
        return has(p.USERS_READ)
    if target == "qa:find:services":
        return has(p.SUBSCRIPTIONS_READ)
    if target == "qp:0":
        return access.is_global(p.PAYMENT_REVIEW_READ)
    if target == "qa:find:wallet":
        return access.is_global(p.WALLET_ADMIN_READ)
    if target == "qa:status":
        return access.is_owner or any(
            has(code)
            for code in (
                p.PAYMENT_REVIEW_READ,
                p.REFUNDS_READ,
                p.ORDERS_READ,
                p.SUBSCRIPTIONS_READ,
                p.PROVIDERS_READ,
                p.SMS_READ,
            )
        )
    if target == "qa:find:trials":
        return access.is_global(p.TRIALS_READ)
    if target == "qa:sales":
        return access.is_global(p.BUSINESS_DASHBOARD_READ)
    if target == "emoji:menu":
        return access.is_global(p.BOT_APPEARANCE_MANAGE)
    if target == "qd:0":
        return access.is_global(p.PRICING_MANAGE) and access.is_global(p.PROVIDERS_MANAGE)
    return False


def admin_keyboard(access: QuickAccess) -> ReplyKeyboardMarkup:
    labels = [KeyboardButton(text=label) for label, target in KEYBOARD if _allowed(access, target)]
    # Two short labels share a row; a long one gets the full width so its text stays readable.
    rows: list[list[KeyboardButton]] = []
    for label in labels:
        if (
            len(label.text) <= FULL_WIDTH
            and rows
            and len(rows[-1]) == 1
            and (len(rows[-1][0].text) <= FULL_WIDTH)
        ):
            rows[-1].append(label)
        else:
            rows.append([label])
    # A plain label: Telegram gives a Mini App opened from a reply-keyboard button no initData,
    # so the press answers with an inline web_app button (full initData, server-verified login).
    rows.append([KeyboardButton(text=WEB_ADMIN)])
    rows.append([KeyboardButton(text=LEAVE)])
    return ReplyKeyboardMarkup(
        keyboard=rows, resize_keyboard=True, is_persistent=True, input_field_placeholder="مدیریت"
    )


async def _access(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> QuickAccess:
    access = await asyncio.to_thread(bot_domain.quick_access, customer)
    if access is None:
        await answer(callback, DENIED, show_alert=True)
        raise _Stop
    return access


@router.callback_query(F.data == "admin:menu")
async def quick_menu(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    """Open the admin menu: the reply keyboard appears below the chat."""
    try:
        access = await _access(callback, customer, bot_domain)
    except _Stop:
        return
    await state.clear()
    await answer(callback)
    if not isinstance(callback.message, Message):
        return
    pending = await asyncio.to_thread(bot_domain.pending_review_count, customer)
    text = "<b>پنل مدیریت</b>\nکار موردنظر را از دکمه‌های پایین صفحه انتخاب کنید."
    if pending:
        text += f"\nپرداخت در انتظار بررسی: {_count(min(pending, 99), pending > 99)}"
    await callback.message.answer(
        admin_heading(text),
        reply_markup=admin_keyboard(access),
    )


# Registered ahead of every other router: a waiting prompt never takes a menu press as its answer.
keys = Router(name="admin-keyboard")


@keys.message(F.chat.type == "private", F.text.in_({*TARGETS, WEB_ADMIN, LEAVE}))
async def keyboard_menu(
    message: Message,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    dispatcher: Dispatcher,
    event_update: Update,
    state: FSMContext,
) -> None:
    access = await asyncio.to_thread(bot_domain.quick_access, customer)
    if access is None:
        raise SkipHandler  # ordinary text from a customer
    if message.text == LEAVE:
        await state.clear()
        # A short routine notice carries the keyboard removal and leaves with the next screen.
        await reply(message, "منوی مدیریت بسته شد.", ReplyKeyboardRemove())
        discard_input(message)
        from flexvpn.telegram_bot.routers.common import show_dashboard

        await show_dashboard(message, bot_domain, customer)
        return
    if message.text == WEB_ADMIN:
        opener = button("باز کردن پنل مدیریت وب", web_app_url=f"{bot_domain.config.admin_url}/")
        await reply(message, "پنل مدیریت وب:", keyboard([[opener]]))
        discard_input(message)
        return
    press = keyboard_press(message, TARGETS[message.text or ""])
    # The press carries the context the polling and queue workers feed (handlers need bot_domain).
    await dispatcher.feed_update(
        bot, Update(update_id=event_update.update_id, callback_query=press), bot_domain=bot_domain
    )


# ------------------------------------------------------------------ customer lookup

LOOKUP_TITLE: dict[str, str] = {
    "card": "جست‌وجوی مشتری",
    "services": "مدیریت سرویس‌های مشتری",
    "wallet": "کیف پول مشتری",
    "trials": "تست رایگان مشتری",
    "free": "گیرندهٔ سرویس رایگان",
}


@router.callback_query(F.data.startswith("qa:find:"))
async def lookup_start(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    purpose = (callback.data or "").split(":", 2)[2]
    if purpose not in LOOKUP_TITLE:
        await answer(callback, INVALID, show_alert=True)
        return
    try:
        await _access(callback, customer, bot_domain)
    except _Stop:
        return
    current = (await state.get_data()).get("qd")
    # Only a free-service draft (e.g. a plan chosen on the purchase screen) carries over.
    draft = current if purpose == "free" and isinstance(current, dict) else None
    if draft is not None and draft.get("kind") != "free":
        draft = None
    await state.clear()
    await state.set_state(AdminQuick.lookup)
    await state.update_data(ql=purpose, qd=draft)
    await edit_or_send(
        callback,
        f"<b>{LOOKUP_TITLE[purpose]}</b>\n"
        "شناسهٔ عددی تلگرام مشتری را بفرستید، یا یک پیام از خود مشتری را به اینجا فوروارد کنید.\n"
        "نام کاربری برای شناسایی پذیرفته نمی‌شود.\n"
        "<i>برای انصراف «بازگشت» را بزنید یا /cancel بفرستید.</i>",
        _nav([], HOME, 1),
    )


HIDDEN_FORWARD = "فرستندهٔ این پیام شناسهٔ خود را پنهان کرده است؛ شناسهٔ عددی تلگرام مشتری را بفرستید."
BAD_ID = "فقط شناسهٔ عددی تلگرام (مثلاً 123456789) یا پیام فورواردشده از مشتری پذیرفته می‌شود."


def _telegram_id(message: Message) -> int | None:
    origin = getattr(message, "forward_origin", None)
    sender = getattr(origin, "sender_user", None) if origin is not None else None
    if sender is not None and not sender.is_bot:
        return int(sender.id)
    if origin is not None:
        return None  # hidden or channel origin: no verified numeric ID
    text = _digits(message.text or "")
    return int(text) if text.isdigit() and 0 < len(text) < 19 else None


@router.message(AdminQuick.lookup)
async def lookup(
    message: Message,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    purpose = str(data.get("ql", ""))
    telegram_id = _telegram_id(message)
    if purpose not in LOOKUP_TITLE:
        await state.clear()
        await _notify(message, EXPIRED)
        return
    if telegram_id is None:
        # The step stays open for another try; Back, Home and /cancel leave it (P5-U10).
        hidden = getattr(message, "forward_origin", None) is not None
        await _notify(message, HIDDEN_FORWARD if hidden else BAD_ID)
        return
    try:
        identity = await _load(
            message, bot_domain.find_customer, customer, telegram_id, cast(Lookup, purpose)
        )
    except _Stop:
        return
    if getattr(message, "forward_origin", None) is None:
        discard_input(message)  # a typed ID only; a forwarded customer message is kept
    if purpose == "free":
        draft = data.get("qd") if isinstance(data.get("qd"), dict) else {}
        draft = {**cast(dict[str, Any], draft), "kind": "free", "user": str(identity.user_id)}
        draft["who"] = _who(identity)  # shown on the next screen; no separate confirm step
        draft.setdefault("id", new_nonce())
        await _free_next(message, customer, bot_domain, state, draft)
        return
    await state.clear()
    if purpose == "card":
        await show_customer(message, customer, bot_domain, identity.user_id)
    elif purpose == "services":
        await show_services(message, customer, bot_domain, identity.user_id)
    elif purpose == "wallet":
        await show_wallet(message, customer, bot_domain, identity.user_id)
    else:
        await show_trials(message, customer, bot_domain, identity.user_id)


# ------------------------------------------------------------------ customer quick view


async def _customer_back(
    bot_domain: BotDomain, customer: VerifiedCustomerPrincipal, user_id: UUID, fallback: str
) -> str:
    """Back to the customer card when the admin can open it, else to the lookup prompt."""
    access = await asyncio.to_thread(bot_domain.quick_access, customer)
    if access is not None and access.has(PermissionCode.USERS_READ):
        return cb("qc", user_id)
    return fallback


async def show_customer(
    event: Message | CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    user_id: UUID,
) -> None:
    card = await _load(event, bot_domain.customer_card, customer, user_id)
    lines = [
        "<b>نمای سریع مشتری</b>",
        _who(card.identity),
        f"عضویت: {jalali(card.created_at)} · سرویس‌ها: {card.service_count}",
    ]
    if card.is_admin:
        lines.append("🔐 این حساب متعلق به یک ادمین است.")
    if card.is_self:
        lines.append("این حساب خود شماست.")
    if card.assignee:
        lines.append(f"ادمین مسئول: @{safe(card.assignee)}")
    if card.wallet is not None:
        lines.append(f"💰 نقدی {toman(card.wallet[0])} · هدیه {toman(card.wallet[1])} تومان")
    if card.open_orders:
        lines.append(f"🧾 سفارش باز: {card.open_orders}")
    if card.pending_reviews:
        lines.append(f"⏳ پرداخت در انتظار بررسی: {card.pending_reviews}")
    uid = card.identity.user_id
    actions = card.actions
    pairs: list[InlineKeyboardButton] = []
    if "services" in actions:
        pairs.append(button("🛡️ سرویس‌ها", callback_data=cb("qcs", uid), style="primary"))
    if "orders" in actions:
        pairs.append(button("🧾 سفارش‌ها", callback_data=cb("qco", uid), style="primary"))
    if "wallet" in actions:
        pairs.append(button("💰 کیف پول", callback_data=cb("qcw", uid), style="primary"))
    if "payments" in actions:
        pairs.append(button("💳 پرداخت‌ها", callback_data=cb("qcp", uid), style="primary"))
    if "trials" in actions:
        pairs.append(button("🧪 تست رایگان", callback_data=cb("qct", uid), style="primary"))
    rows = [pairs[index : index + 2] for index in range(0, len(pairs), 2)]
    if "free" in actions:
        rows.append([button("🎁 ساخت سرویس رایگان", callback_data=cb("qfc", uid), style="primary")])
    if "block" in actions:
        blocked = card.identity.blocked
        rows.append(
            [
                button(
                    "🔓 آزادسازی حساب" if blocked else "⛔️ مسدودسازی حساب",
                    callback_data=cb("qcb", uid, "u" if blocked else "b"),
                    style=None if blocked else "danger",
                )
            ]
        )
    rows.append([button("🔄 بروزرسانی", callback_data=cb("qc", uid))])
    await edit_or_send(event, "\n".join(lines), _nav(rows, "qa:find:card"))


@router.callback_query(F.data.startswith("qc:"))
async def customer_card(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        await show_customer(callback, customer, bot_domain, _uuid(callback, "qc"))
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
    except _Stop:
        return


# ------------------------------------------------------------------ services


def _service_line(item: AdminService) -> str:
    state = SERVICE_STATE.get(item.state, item.state)
    flag = " ⏳" if item.pending else (" ⚠️" if item.state == "error" else "")
    return f"{safe(item.label)} — {state}{flag}"


async def show_services(
    event: Message | CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    user_id: UUID,
) -> None:
    identity, items = await _load(event, bot_domain.customer_services, customer, user_id)
    rows = [[button(_service_line(item), callback_data=cb("qsv", item.id))] for item in items]
    text = f"<b>سرویس‌های مشتری</b>\n{_who(identity)}"
    if not items:
        text += "\nسرویسی ثبت نشده است."
    await edit_or_send(
        event,
        text,
        _nav(rows, await _customer_back(bot_domain, customer, user_id, "qa:find:services")),
    )


@router.callback_query(F.data.startswith("qcs:"))
async def customer_services(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        await show_services(callback, customer, bot_domain, _uuid(callback, "qcs"))
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
    except _Stop:
        return


def service_text(identity: Identity, item: AdminService) -> str:
    lines = [
        f"<b>{safe(item.label)}</b> — {ORIGIN.get(item.origin, item.origin)}",
        _who(identity),
        f"وضعیت: <b>{SERVICE_STATE.get(item.state, item.state)}</b>",
        f"پلن: {safe(item.plan_name or '—')}",
    ]
    if item.purchased_bytes is not None:
        remaining = (
            bytes_text(item.remaining_bytes)
            if item.remaining_bytes is not None
            else "اطلاعات مصرف تازه در دسترس نیست"
        )
        lines.append(f"حجم: {remaining} از {bytes_text(item.purchased_bytes)}")
    lines.append(f"انقضا: {expiry_text(item.expiry_at)}")
    if item.usage_observed_at:
        lines.append(f"آخرین مشاهدهٔ مصرف: {jalali(item.usage_observed_at)}")
    if item.sync_status != "fresh":
        sync = {"unknown": "هنوز همگام نشده", "stale": "قدیمی", "error": "خطا در همگام‌سازی"}
        lines.append(f"همگام‌سازی: {sync.get(item.sync_status, item.sync_status)}")
    if item.restriction:
        lines.append(f"محدودیت: {RESTRICTION.get(item.restriction, item.restriction)}")
    for op in item.pending:
        lines.append(
            f"⏳ {OPERATION.get(op.operation_type, op.operation_type)}: "
            f"{OPERATION_STATUS.get(op.status, op.status)} ({jalali(op.at)})"
        )
    failure = item.last_failure
    if failure:
        reason = PROVIDER_ERROR.get(failure.error_code or "", failure.error_code or "نامشخص")
        lines.append(
            f"❌ آخرین خطا: {OPERATION.get(failure.operation_type, failure.operation_type)} — "
            f"{safe(reason)} ({jalali(failure.at)})"
        )
    elif item.state == "error" and item.last_error_code:
        code = item.last_error_code
        lines.append(f"❌ خطا: {safe(PROVIDER_ERROR.get(code, code))}")
    return "\n".join(lines)


async def show_service(
    event: Message | CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    subscription_id: UUID,
) -> None:
    identity, item = await _load(event, bot_domain.admin_service, customer, subscription_id)
    rows = []
    if item.can_disable:
        rows.append(
            [button("⏸ غیرفعال‌سازی", callback_data=cb("qst", item.id, "d"), style="danger")]
        )
    if item.can_enable:
        rows.append([button("▶️ فعال‌سازی", callback_data=cb("qst", item.id, "e"), style="success")])
    rows.append([button("🔄 بروزرسانی وضعیت", callback_data=cb("qsv", item.id))])
    await edit_or_send(event, service_text(identity, item), _nav(rows, cb("qcs", item.user_id), 3))


@router.callback_query(F.data.startswith("qsv:"))
async def service_detail(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        await show_service(callback, customer, bot_domain, _uuid(callback, "qsv"))
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
    except _Stop:
        return


@router.callback_query(F.data.startswith("qst:"))
async def service_toggle_confirm(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        packed, action = _parts(callback, "qst", 2)
        if action not in ("e", "d"):
            raise ValueError("Unknown action")
        subscription_id = unpack_uuid(packed)
        identity, item = await _load(callback, bot_domain.admin_service, customer, subscription_id)
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
        return
    except _Stop:
        return
    enable = action == "e"
    if not (item.can_enable if enable else item.can_disable):
        await answer(callback, "در وضعیت فعلی این تغییر ممکن نیست.", show_alert=True)
        return
    verb = "فعال‌سازی" if enable else "غیرفعال‌سازی"
    note = (
        "فعال‌سازی با همان قواعد سرویس‌دهنده انجام می‌شود؛ اگر حجم تمام شده باشد یا بررسی دستی "
        "لازم باشد، سرویس فعال نمی‌شود."
        if enable
        else "دسترسی مشتری تا فعال‌سازی دوباره قطع می‌شود؛ حجم و اعتبار باقی‌مانده حفظ می‌شود."
    )
    await _confirm(
        callback,
        state,
        {
            "kind": "toggle",
            "sub": str(subscription_id),
            "enable": enable,
            "user": str(item.user_id),
        },
        f"<b>تأیید {verb} سرویس</b>\n{_who(identity)}\nسرویس: {safe(item.label)}\n\n{note}",
        f"تأیید {verb}",
        cb("qsv", subscription_id),
    )


# ------------------------------------------------------------------ orders


def _order_label(item: OrderLine) -> str:
    gift = "🎁 " if item.gift else ""
    status = ORDER_STATUS.get(item.status, item.status)
    if item.fulfillment and item.fulfillment != "delivered":
        status += f" · {FULFILLMENT.get(item.fulfillment, item.fulfillment)}"
    return f"{gift}{safe(item.product_name)} — {status} — {toman(item.amount_rial)}"


@router.callback_query(F.data.startswith("qco:"))
async def customer_orders(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        user_id = _uuid(callback, "qco")
        identity, items = await _load(callback, bot_domain.customer_orders, customer, user_id)
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
        return
    except _Stop:
        return
    rows = [[button(_order_label(item), callback_data=cb("qod", item.id))] for item in items]
    text = f"<b>سفارش‌های اخیر</b> (مبالغ به تومان)\n{_who(identity)}"
    if not items:
        text += "\nسفارشی ثبت نشده است."
    await edit_or_send(callback, text, _nav(rows, cb("qc", user_id)))


@router.callback_query(F.data.startswith("qod:"))
async def order_detail(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        card = await _load(callback, bot_domain.order_card, customer, _uuid(callback, "qod"))
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
        return
    except _Stop:
        return
    line = card.line
    lines = [
        f"<b>سفارش {ORDER_KIND.get(line.kind, line.kind)}</b> — {safe(line.product_name)}",
        f"خریدار: {_who(card.purchaser)}",
    ]
    if line.gift:
        lines.append(f"گیرنده: {_who(card.beneficiary)}")
    lines += [
        f"وضعیت: <b>{ORDER_STATUS.get(line.status, line.status)}</b> · {jalali(line.created_at)}",
        f"مبلغ: {toman(line.amount_rial)} تومان · {bytes_text(card.traffic_bytes)} · "
        f"{card.duration_days} روز",
    ]
    if card.attempt_status:
        lines.append(
            f"پرداخت بانکی: {ATTEMPT_STATUS.get(card.attempt_status, card.attempt_status)}"
        )
    if card.review_decision:
        lines.append(f"بررسی: {DECISION_LABEL.get(card.review_decision, card.review_decision)}")
    if line.fulfillment:
        delivery = FULFILLMENT.get(line.fulfillment, line.fulfillment)
        if line.problem_at:
            delivery += f" — اولین خطا {jalali(line.problem_at)}"
        lines.append(f"تحویل: {delivery}")
    rows = []
    if card.review_id:
        rows.append(
            [button("💳 بررسی پرداخت", callback_data=cb("qpr", card.review_id), style="primary")]
        )
    if card.subscription_id:
        rows.append(
            [
                button(
                    "🛡️ سرویس مرتبط", callback_data=cb("qsv", card.subscription_id), style="primary"
                )
            ]
        )
    await edit_or_send(callback, "\n".join(lines), _nav(rows, cb("qco", card.purchaser.user_id), 3))


# ------------------------------------------------------------------ wallet


async def show_wallet(
    event: Message | CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    user_id: UUID,
) -> None:
    card = await _load(event, bot_domain.wallet_card, customer, user_id)
    action = {
        "cash_grant": "شارژ کیف پول مشتری",
        "promotional_grant": "دادن اعتبار هدیه",
        "zero_cash": "صفر کردن موجودی نقدی",
        "zero_promotional": "صفر کردن اعتبار هدیه",
        "zero_all": "صفر کردن کل کیف پول",
        "grant_reversal": "برگشت شارژ یا هدیهٔ اشتباه",
    }
    lines = [
        "<b>کیف پول مشتری</b>",
        _who(card.identity),
        f"💵 نقدی قابل استفاده: <b>{toman(card.cash_available)}</b> تومان"
        + (f" (رزرو {toman(card.cash_held)})" if card.cash_held else ""),
        f"🎁 اعتبار هدیه: <b>{toman(card.promotional_available)}</b> تومان"
        + (f" (رزرو {toman(card.promotional_held)})" if card.promotional_held else ""),
    ]
    if card.holds:
        lines.append(f"رزروهای فعال برای سفارش: {card.holds}")
    if card.events:
        lines.append("\n<b>تغییرات دستی اخیر</b>")
        for kind, amount, reason, at in card.events:
            value = f" {toman(amount)} تومان" if amount is not None else ""
            lines.append(f"• {action.get(kind, kind)}{value} — {safe(reason[:60])} ({jalali(at)})")
    rows = []
    if card.can_grant and not card.identity.blocked:
        rows.append(
            [button("➕ شارژ کیف پول مشتری", callback_data=cb("qwg", user_id), style="primary")]
        )
    rows.append([button("🔄 بروزرسانی", callback_data=cb("qcw", user_id))])
    back = await _customer_back(bot_domain, customer, user_id, "qa:find:wallet")
    await edit_or_send(event, "\n".join(lines), _nav(rows, back))


@router.callback_query(F.data.startswith("qcw:"))
async def wallet(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        await show_wallet(callback, customer, bot_domain, _uuid(callback, "qcw"))
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
    except _Stop:
        return


@router.callback_query(F.data.startswith("qwg:"))
async def cash_grant_start(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        user_id = _uuid(callback, "qwg")
        card = await _load(callback, bot_domain.wallet_card, customer, user_id)
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
        return
    except _Stop:
        return
    if not card.can_grant:
        await answer(callback, DENIED, show_alert=True)
        return
    await _ask_text(
        callback,
        state,
        {"kind": "cash", "user": str(user_id)},
        "amount",
        f"<b>شارژ کیف پول مشتری</b>\n{_who(card.identity)}\n\n"
        "مبلغ را به <b>تومان</b> و بدون اعشار بفرستید (مثلاً 50000).\n"
        "این شارژ دستی است و هیچ پرداخت یا سفارشی را تأیید نمی‌کند.",
        cb("qcw", user_id),
    )


# ------------------------------------------------------------------ block / unblock


@router.callback_query(F.data.startswith("qcb:"))
async def block_start(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        packed, action = _parts(callback, "qcb", 2)
        if action not in ("b", "u"):
            raise ValueError("Unknown action")
        user_id = unpack_uuid(packed)
        card = await _load(callback, bot_domain.customer_card, customer, user_id)
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
        return
    except _Stop:
        return
    blocked = action == "b"
    if "block" not in card.actions or card.identity.blocked == blocked:
        await answer(callback, "این تغییر در حال حاضر ممکن نیست.", show_alert=True)
        return
    await _ask_reason(
        callback,
        state,
        {"kind": "block", "user": str(user_id), "blocked": blocked},
        "block" if blocked else "unblock",
        f"<b>{'مسدودسازی' if blocked else 'آزادسازی'} حساب</b>\n{_who(card.identity)}",
        cb("qc", user_id),
    )


# ------------------------------------------------------------------ test offers


async def show_trials(
    event: Message | CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    user_id: UUID,
) -> None:
    """Concise trial status of one customer (P5-U11); full history stays in the Admin Web."""
    card = await _load(event, bot_domain.trial_card, customer, user_id)
    lines = ["<b>تست رایگان مشتری</b>", _who(card.identity)]
    claimable = [line for line in card.offers if line.claimable]
    claimed = [line for line in card.offers if line.claimed_at]
    lines.append(
        "قابل دریافت: " + "، ".join(safe(line.name) for line in claimable)
        if claimable
        else "در حال حاضر تستی برای دریافت ندارد."
    )
    if card.latest is not None:
        service = SERVICE_STATE.get(card.latest.service_state or "", "در حال آماده‌سازی")
        lines.append(
            f"آخرین تست: {safe(card.latest.name)} · {jalali(card.latest.claimed_at)} · {service}"
        )
    else:
        lines.append("تاکنون تستی دریافت نکرده است.")
    lines.append(f"فعال‌سازی‌های مجدد قبلی: {card.resets}")
    rows = []
    if card.can_reset:
        for line in claimed:
            rows.append(
                [
                    button(
                        f"♻️ فعال‌سازی مجدد تست {line.name}",
                        callback_data=cb("qtr", user_id, line.offer_id),
                        style="primary",
                    )
                ]
            )
        if len(claimed) > 1:
            rows.append(
                [
                    button(
                        "♻️ فعال‌سازی مجدد همهٔ تست‌های رایگان",
                        callback_data=cb("qtr", user_id, "all"),
                        style="primary",
                    )
                ]
            )
    rows.append([button("🔎 مشتری دیگر", callback_data="qa:find:trials")])
    lines.append("<i>تاریخچهٔ کامل در پنل وب.</i>")
    back = await _customer_back(bot_domain, customer, user_id, "qa:find:trials")
    await edit_or_send(event, "\n".join(lines), _nav(rows, back))


@router.callback_query(F.data.startswith("qct:"))
async def trials(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        await show_trials(callback, customer, bot_domain, _uuid(callback, "qct"))
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
    except _Stop:
        return


@router.callback_query(F.data.startswith("qtr:"))
async def trial_reset_start(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        packed, target = _parts(callback, "qtr", 2)
        user_id = unpack_uuid(packed)
        offer_id = None if target == "all" else unpack_uuid(target)
        card = await _load(callback, bot_domain.trial_card, customer, user_id)
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
        return
    except _Stop:
        return
    names = {line.offer_id: line.name for line in card.offers}
    if not card.can_reset or (offer_id is not None and offer_id not in names):
        await answer(callback, DENIED if not card.can_reset else MISSING, show_alert=True)
        return
    label = "همهٔ تست‌ها" if offer_id is None else names[offer_id]
    await _ask_reason(
        callback,
        state,
        {
            "kind": "trial",
            "user": str(user_id),
            "offer": str(offer_id) if offer_id else None,
            "label": label,
        },
        "trial",
        f"<b>فعال‌سازی مجدد تست رایگان — {safe(label)}</b>\n{_who(card.identity)}\n"
        "پس از فعال‌سازی مجدد، مشتری می‌تواند دوباره همین تست رایگان را دریافت کند.",
        cb("qct", user_id),
    )


# ------------------------------------------------------------------ plan stock


def _stock_label(item: StockLine) -> str:
    if not item.tracked:
        return f"• {safe(item.name)}: بدون محدودیت موجودی"
    if item.available == 0:
        flag = "⛔️ تمام شده"
    elif item.available <= LOW_STOCK_UNITS:
        flag = "⚠️ رو به اتمام"
    else:
        flag = "✅"
    return (
        f"• {safe(item.name)}: {item.available} عدد {flag}"
        f" (رزرو {item.reserved} · فروخته {item.consumed})"
    )


# ------------------------------------------------------------------ problems and status


@router.callback_query(F.data.startswith("qa:po:"))
async def problem_orders(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    kind = (callback.data or "").split(":", 2)[2]
    if kind not in ("manual_review", "delayed"):
        await answer(callback, INVALID, show_alert=True)
        return
    try:
        items = await _load(
            callback,
            bot_domain.problem_orders,
            customer,
            cast(Literal["manual_review", "delayed"], kind),
        )
    except _Stop:
        return
    rows = [[button(_order_label(item), callback_data=cb("qod", item.id))] for item in items]
    title = SIGNALS[
        "fulfillment_manual_review" if kind == "manual_review" else "fulfillment_delayed"
    ]
    text = f"<b>{title}</b> (قدیمی‌ترین اول)"
    if not items:
        text += "\nموردی وجود ندارد."
    await edit_or_send(callback, text, _nav(rows, "qa:status"))


@router.callback_query(F.data == "qa:pse")
async def problem_services(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        items = await _load(callback, bot_domain.error_services, customer)
    except _Stop:
        return
    rows = [[button(_service_line(item), callback_data=cb("qsv", item.id))] for item in items]
    text = f"<b>{SIGNALS['services_error']}</b>" + ("" if items else "\nموردی وجود ندارد.")
    await edit_or_send(callback, text, _nav(rows, "qa:status"))


@router.callback_query(F.data == "qa:pop")
async def problem_operations(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        items = await _load(callback, bot_domain.uncertain_operations, customer)
    except _Stop:
        return
    lines = [f"<b>{SIGNALS['provider_operations_uncertain']}</b>"]
    rows = []
    for op, subscription_id in items:
        label = f"{OPERATION.get(op.operation_type, op.operation_type)} — {jalali(op.at)}"
        lines.append(f"• {label}")
        if subscription_id:
            rows.append([button(label, callback_data=cb("qsv", subscription_id))])
    if not items:
        lines.append("موردی وجود ندارد.")
    else:
        lines.append("\nعملیاتی که نتیجه‌اش نامعلوم است در پنل مدیریت وب بررسی و تعیین تکلیف می‌شود.")
    await edit_or_send(callback, "\n".join(lines), _nav(rows, "qa:status"))


@router.callback_query(F.data.in_({"qa:status", "qa:problems"}))
async def system_status(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    """«وضعیت و مشکلات»: the problem queues first (with drill-down), then system health."""
    try:
        overview, readiness = await _load(callback, bot_domain.system_status, customer)
    except _Stop:
        return
    lines = ["<b>وضعیت و مشکلات</b>", f"زمان داده: {jalali(overview.observed_at)}"]
    rows = []
    for signal in overview.signals:
        title = SIGNALS.get(signal.key, signal.key)
        count = _count(signal.count, signal.capped)
        oldest = f" — قدیمی‌ترین {jalali(signal.oldest_at)}" if signal.oldest_at else ""
        lines.append(f"{'🔴' if signal.count else '🟢'} {title}: {count}{oldest}")
        target = SIGNAL_TARGETS.get(signal.key)
        if signal.count and target:
            rows.append([button(f"{title} ({count})", callback_data=target)])
    if overview.signals and not rows:
        lines.append("موردی برای رسیدگی نیست.")
    lines.append("")
    if readiness is None:
        lines.append("آمادگی سرور: نامشخص")
    else:
        lines.append(
            "آمادگی سرور: "
            + " · ".join(
                f"{'✅' if ok else '❌'} {READINESS.get(key, key)}" for key, ok in readiness.items()
            )
        )
    if overview.sms_devices:
        devices = overview.sms_devices
        health = " · ".join(
            f"{DEVICE_HEALTH.get(key, key)} {count}"
            for key, count in devices.health.items()
            if count
        )
        heartbeat = jalali(devices.last_heartbeat_at) if devices.last_heartbeat_at else "هرگز"
        lines.append(
            f"📱 گوشی‌های پیامک: {devices.total} ({health or '—'}) · آخرین اتصال: {heartbeat}"
        )
    if overview.providers:
        providers = overview.providers
        verified = (
            jalali(providers.latest_group_verified_at)
            if providers.latest_group_verified_at
            else "هرگز"
        )
        lines.append(
            f"🛰 پنل‌های فعال: {providers.enabled_connections} · آخرین بررسی گروه‌ها: {verified}"
        )
    if overview.outbox:
        outbox = overview.outbox
        lines.append(
            f"📤 صف ارسال: در انتظار {_count(outbox.pending.count, outbox.pending.capped)} · "
            f"ناموفق {_count(outbox.failed.count, outbox.failed.capped)}"
        )
    rows.append([button("🔄 بروزرسانی", callback_data="qa:status")])
    await edit_or_send(callback, "\n".join(lines), _nav(rows, HOME, 1))


@router.callback_query(F.data == "qa:sales")
async def sales_summary(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    """A quick look at the existing sales report; full reports stay in the web Admin."""
    try:
        report = await _load(callback, bot_domain.sales_summary, customer)
    except _Stop:
        return
    lines = ["<b>گزارش فروش</b>"]
    for title, period in (
        ("امروز", report.today),
        ("دیروز", report.yesterday),
        (f"ماه جاری ({safe(report.month.label)})", report.month),
    ):
        sales = period.sales
        lines.append(
            f"• {title}: {sales.count} فروش · {toman(sales.net_service_rial)} تومان"
            f" (خرید {sales.purchases} · تمدید {sales.renewals})"
        )
    lines.append(f"مشتری با سرویس فعال: {report.customers.with_active_service}")
    rows = [[button("🔄 بروزرسانی", callback_data="qa:sales")]]
    await edit_or_send(callback, "\n".join(lines), _nav(rows, HOME, 1))


# ------------------------------------------------------------------ payment reviews


@router.callback_query(F.data.startswith("adm-rc:"))
async def receipt_file(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        review_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        payload = await asyncio.to_thread(bot_domain.review_receipt, customer, review_id)
    except DENIED_ERRORS:
        await answer(callback, DENIED, show_alert=True)
        return
    except (ValueError, LookupError, OSError):
        await answer(callback, "رسید در دسترس نیست.", show_alert=True)
        return
    # Private financial evidence: protected from forwarding and saving in Telegram.
    await send_file(
        callback,
        payload.content,
        payload.content_type,
        payload.filename,
        "رسید پرداخت — مشاهدهٔ رسید پرداخت را تأیید نمی‌کند؛ تصمیم را جداگانه ثبت کنید.",
        protect=True,
    )


@router.callback_query(F.data.startswith("qp:"))
async def review_queue(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    page_text = (callback.data or "").split(":", 1)[1]
    if not page_text.isdigit():
        await answer(callback, INVALID, show_alert=True)
        return
    page = int(page_text)
    try:
        items, more, total = await _load(callback, bot_domain.review_queue, customer, page)
    except _Stop:
        return
    rows = [
        [
            button(
                f"{toman(item.amount_rial)} تومان — {item.customer.telegram_id} — "
                f"{jalali(item.created_at)}",
                callback_data=cb("qpr", item.id),
                style="primary",
            )
        ]
        for item in items
    ]
    pager = []
    if page:
        pager.append(button("قبلی", callback_data=f"qp:{page - 1}"))
    if more:
        pager.append(button("بعدی", callback_data=f"qp:{page + 1}"))
    rows.append(pager)
    text = f"<b>پرداخت‌های در انتظار بررسی</b> ({total})\nقدیمی‌ترین اول؛ مبالغ به تومان."
    if not items:
        text = "<b>پرداخت‌های در انتظار بررسی</b>\n✅ موردی در صف نیست."
    rows.append([button("🔄 بروزرسانی", callback_data=f"qp:{page}")])
    await edit_or_send(callback, text, _nav(rows, HOME, 1))


@router.callback_query(F.data.startswith("qcp:"))
async def customer_reviews(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        user_id = _uuid(callback, "qcp")
        items, _, _ = await _load(callback, bot_domain.review_queue, customer, 0, user_id)
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
        return
    except _Stop:
        return
    rows = [
        [
            button(
                f"{'⏳' if item.decision is None else '✔️'} {toman(item.amount_rial)} تومان — "
                f"{DECISION_LABEL.get(item.decision or '', 'در انتظار بررسی')}",
                callback_data=cb("qpr", item.id),
            )
        ]
        for item in items
    ]
    text = "<b>وضعیت پرداخت‌های مشتری</b>" + ("" if items else "\nبررسی پرداختی ثبت نشده است.")
    await edit_or_send(callback, text, _nav(rows, cb("qc", user_id)))


def review_text(card: ReviewCard) -> str:
    lines = [
        f"<b>بررسی پرداخت</b> — {ORDER_KIND.get(card.order_kind, card.order_kind)} "
        f"«{safe(card.product_name)}»",
        _who(card.customer),
        f"مبلغ مورد انتظار: <b>{toman(card.expected_amount_rial)} تومان</b>"
        f" · {safe(card.bank_name)}",
        f"ثبت: {jalali(card.created_at)} · مهلت: {jalali(card.deadline)}",
        f"وضعیت سفارش: {ORDER_STATUS.get(card.order_status, card.order_status)}",
    ]
    if card.reasons:
        lines.append(
            "دلیل بررسی: " + "، ".join(REVIEW_REASONS.get(item, item) for item in card.reasons)
        )
    if card.late_claim_at:
        lines.append(f"اعلام واریز بعد از پایان مهلت: {jalali(card.late_claim_at)}")
    lines.append(f"رسیدها: {card.receipts}")
    if card.sms:
        lines.append("پیامک‌های بانکی هم‌مبلغ:")
        for index, sms in enumerate(card.sms, start=1):
            amount = (
                f"{toman(sms.amount_rial)} تومان" if sms.amount_rial is not None else "بدون مبلغ"
            )
            when = jalali(sms.at) if sms.at else "—"
            test = " (آزمایشی)" if sms.is_test else ""
            category = SMS_CATEGORY.get(sms.category or "", "نامشخص")
            lines.append(f"  {index}. {category} · {amount} · {when}{test}")
    else:
        lines.append("پیامک بانکی هم‌مبلغی ثبت نشده است.")
    if card.other_credits:
        lines.append(
            f"واریزهای دیگر همین کارت با مبلغ متفاوت: {card.other_credits} "
            "(شاهد این سفارش نیستند؛ در پنل «واریزهای بدون سفارش»)"
        )
    if card.decision:
        amount = f" · {toman(card.actual_amount_rial)} تومان" if card.actual_amount_rial else ""
        decided = jalali(card.decided_at) if card.decided_at else ""
        label = DECISION_LABEL.get(card.decision, card.decision)
        lines.append(f"\n✔️ تصمیم: <b>{label}</b>{amount} {decided}")
    return "\n".join(lines)


async def show_review(
    event: Message | CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    review_id: UUID,
) -> None:
    card = await _load(event, bot_domain.review_card, customer, review_id)
    rows = []
    if card.receipts:
        rows.append(
            [button("🧾 مشاهدهٔ رسید (خصوصی)", callback_data=cb("adm-rc", card.id), style="primary")]
        )
    if card.decision is None:
        # One-tap decisions first (OD-1); the guarded wizard below stays for SMS choice,
        # cash credit and every case a single tap refuses.
        accept, reject = quick_buttons(card.id, notice=False)
        rows += [accept] if "ACCEPT" in card.allowed else []
        rows += [reject] if "REJECT" in card.allowed else []
    styles = {"ACCEPT": "success", "CASH_CREDIT": "primary", "REJECT": "danger"}
    for action in card.allowed:
        rows.append(
            [
                button(
                    DECISION_LABEL[action],
                    callback_data=cb("qpd", card.id, action[0]),
                    style=styles[action],
                )
            ]
        )
    if card.decision is None and not card.allowed:
        rows.append([button("فقط مشاهده — مجوز تصمیم ندارید", callback_data=cb("qpr", card.id))])
    rows.append([button("🔄 بروزرسانی", callback_data=cb("qpr", card.id))])
    await edit_or_send(event, review_text(card), _nav(rows, "qp:0"))


@router.callback_query(F.data.startswith("qpr:"))
async def review_detail(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        (packed,), notice = _notice_origin(callback, "qpr", 1)
        review_id = unpack_uuid(packed)
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
        return
    event = await _from_notice(callback) if notice else callback
    try:
        await show_review(event, customer, bot_domain, review_id)
    except _Stop:
        return


ACTIONS = {"A": "ACCEPT", "C": "CASH_CREDIT", "R": "REJECT"}


@router.callback_query(F.data.startswith("qpd:"))
async def decision_start(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        (packed, letter), notice = _notice_origin(callback, "qpd", 2)
        action = ACTIONS[letter]
        review_id = unpack_uuid(packed)
        card = await _load(callback, bot_domain.review_card, customer, review_id)
    except (ValueError, KeyError):
        await answer(callback, INVALID, show_alert=True)
        return
    except _Stop:
        return
    if action not in card.allowed:
        await answer(
            callback,
            DENIED if card.decision is None else "برای این پرداخت قبلاً تصمیم گرفته شده است.",
            show_alert=True,
        )
        return
    draft = {"kind": "pay", "review": str(review_id), "action": action}
    # From a notice, the wizard opens below it; it still ends in the explicit final confirm.
    await _pay_next(await _from_notice(callback) if notice else callback, state, card, draft)


async def _pay_next(
    event: Message | CallbackQuery, state: FSMContext, card: ReviewCard, draft: dict[str, Any]
) -> None:
    """Collect the fields the chosen outcome requires, in the same order as the Web panel."""
    action = draft["action"]
    back = cb("qpr", card.id)
    head = f"<b>{DECISION_LABEL[action]}</b>\n{_who(card.customer)}\n"
    # Only genuine unconsumed bank credits can fund a decision; test, non-credit or already used
    # SMS never force a choice, so independently verified no-SMS acceptance stays possible.
    usable = [sms for sms in card.sms if sms.selectable]
    if action != "REJECT":
        if usable and "sms" not in draft:
            draft["id"] = new_nonce()
            # The tapped number names exactly the SMS shown here, even if the list changes.
            draft["shown_sms"] = [str(sms.event_id) for sms in card.sms]
            await state.set_state(AdminQuick.choose)
            await state.update_data(qd=draft)
            rows = [
                [
                    button(
                        f"{index}. {SMS_CATEGORY.get(sms.category or '', 'نامشخص')} · "
                        + (
                            f"{toman(sms.amount_rial)} تومان"
                            if sms.amount_rial is not None
                            else "—"
                        ),
                        callback_data=f"qps:{draft['id']}:{index}",
                    )
                ]
                for index, sms in enumerate(card.sms, start=1)
                if sms.selectable
            ]
            rows.append(
                [button("بدون پیامک (حساب را مستقیم دیده‌ام)", callback_data=f"qps:{draft['id']}:0")]
            )
            text = head + (
                "پیامک بانکی مرتبط را انتخاب کنید؛ هر پیامک فقط یک‌بار قابل استفاده است.\n"
                "اگر این پیامک‌ها مربوط به واریز دیگری است، «بدون پیامک» را بزنید."
            )
            await _render(event, text, _nav(rows, back, 3))
            return
        if usable and draft.get("sms") is None and not draft.get("override"):
            await _ask_text(
                event,
                state,
                draft,
                "override",
                head + "بدون پیامک: بنویسید چرا پیامک‌های پیوست‌شده مربوط به این واریز نیست و "
                "واریز را چگونه مستقیم در حساب بانکی بررسی کردید.",
                back,
            )
            return
        if "amount" not in draft:
            label = (
                "مبلغ دقیق دیده‌شده در حساب را به تومان بفرستید؛ باید دقیقاً برابر مبلغ سفارش "
                f"({toman(card.expected_amount_rial)} تومان) باشد. مبلغ پیامک خودکار پر نمی‌شود."
                if action == "ACCEPT"
                else "مبلغ واقعی واریزشده را به تومان و بدون اعشار بفرستید. "
                "مبلغ پیامک خودکار پر نمی‌شود."
            )
            await _ask_text(event, state, draft, "amount", head + label, back)
            return
        if action == "ACCEPT" and draft["amount"] != card.expected_amount_rial:
            # Same rule the review workflow enforces; asking again beats a failed final step.
            draft.pop("amount")
            await _ask_text(
                event,
                state,
                draft,
                "amount",
                head + "مبلغ با مبلغ سفارش برابر نیست. مبلغ دقیق را دوباره بفرستید؛ برای مبلغ "
                "متفاوت، تصمیم «شارژ کیف پول مشتری» را انتخاب کنید.",
                back,
            )
            return
        selected = next((sms for sms in usable if str(sms.event_id) == draft.get("sms")), None)
        credits = [sms.amount_rial for sms in usable if sms.amount_rial is not None]
        mismatch = (
            selected is not None
            and selected.category == "CREDIT"
            and selected.amount_rial is not None
            and selected.amount_rial != draft["amount"]
            if action == "ACCEPT"
            else any(amount != draft["amount"] for amount in credits)
        )
        if mismatch and not draft.get("override"):
            await _ask_text(
                event,
                state,
                draft,
                "override",
                head + "مبلغ واردشده با پیامک بانکی متفاوت است. دلیل پذیرش با وجود اختلاف را "
                "بنویسید.",
                back,
            )
            return
        if "bank" not in draft:
            draft["id"] = new_nonce()
            await state.set_state(AdminQuick.text)
            await state.update_data(qd={**draft, "await": "bank"})
            rows = [[button("رد شدن (بدون شمارهٔ پیگیری)", callback_data=f"qpb:{draft['id']}")]]
            await _render(
                event,
                head + "شمارهٔ پیگیری بانکی را بفرستید (اختیاری). در صورت ثبت، همان شماره برای "
                "پرداخت دیگری روی همین حساب قابل استفاده نیست.",
                _nav(rows, back, 3),
            )
            return
    if not draft.get("note"):
        await _ask_text(
            event,
            state,
            draft,
            "note",
            head + ("دلیل رد را بنویسید." if action == "REJECT" else "توضیح بررسی را بنویسید."),
            back,
        )
        return
    if action == "ACCEPT":
        summary = (
            f"سفارش با مبلغ {toman(draft['amount'])} تومان <b>تسویه</b> می‌شود و سرویس تحویل "
            "داده می‌شود."
        )
    elif action == "CASH_CREDIT":
        summary = (
            f"مبلغ {toman(draft['amount'])} تومان به <b>کیف پول نقدی</b> مشتری اضافه می‌شود و "
            "سفارش تسویه نمی‌شود."
        )
    else:
        summary = "این پرداخت <b>رد</b> می‌شود و هیچ مبلغی جابه‌جا نمی‌شود."
    extra = []
    if action != "REJECT" and not draft.get("sms"):
        extra.append(
            "⚠️ بدون پیامک بانکی: فقط اگر همین واریز را مستقیم در حساب بانکی دیده‌اید تأیید کنید."
        )
    if draft.get("bank"):
        extra.append(f"شمارهٔ پیگیری: <code>{safe(draft['bank'])}</code>")
    if draft.get("override"):
        extra.append(f"دلیل اختلاف: {safe(draft['override'])}")
    extra.append(f"توضیح: {safe(draft['note'])}")
    await _confirm(
        event,
        state,
        draft,
        head + summary + "\n" + "\n".join(extra) + "\n\n⚠️ این تصمیم قطعی است.",
        "ثبت قطعی تصمیم",
        back,
    )


@router.callback_query(F.data.startswith("qps:"))
async def decision_sms(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        draft_id, index = _parts(callback, "qps", 2)
        draft = await _draft(state, draft_id, "pay")
        card = await _load(callback, bot_domain.review_card, customer, UUID(draft["review"]))
        if not index.isdigit():
            raise ValueError("Bad index")
        # 0 = no SMS: the admin verified the deposit directly in the bank account.
        sms = None
        if int(index):
            chosen = draft.get("shown_sms", [])[int(index) - 1]
            sms = next(item for item in card.sms if str(item.event_id) == chosen)
        if sms is not None and not sms.selectable:
            raise ValueError("Evidence not selectable")
    except (ValueError, IndexError, StopIteration):
        await answer(callback, EXPIRED, show_alert=True)
        return
    except _Stop:
        return
    draft["sms"] = str(sms.event_id) if sms else None
    await _pay_next(callback, state, card, draft)


@router.callback_query(F.data.startswith("qpb:"))
async def decision_skip_bank(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        (draft_id,) = _parts(callback, "qpb", 1)
        draft = await _draft(state, draft_id, "pay")
        card = await _load(callback, bot_domain.review_card, customer, UUID(draft["review"]))
    except ValueError:
        await answer(callback, EXPIRED, show_alert=True)
        return
    except _Stop:
        return
    draft["bank"] = None
    await _pay_next(callback, state, card, draft)


# ------------------------------------------------------------------ one-tap decisions (3A)

# Owner decision 2026-11-01 (OD-1): «تأیید واریزی» and «رد واریزی» decide in one tap and
# «رد واریزی با دلیل» asks only for the reason, in both payment modes. Every tap is
# authorized, locked and idempotent in the domain (payment_review.quick_decide); a stale
# button, a double tap or another admin's earlier decision changes nothing.
QUICK_ACTIONS: dict[str, QuickAction] = {
    "A": "ACCEPT",
    "R": "REJECT",
    "W": "REJECT_WITH_REASON",
}
QUICK_LABELS = {"A": "تأیید واریزی", "R": "رد واریزی", "W": "رد واریزی با دلیل"}
QUICK_DONE = {
    "ACCEPT": "✅ واریزی تأیید شد.",
    "REJECT": "❌ واریزی رد شد.",
    "REJECT_WITH_REASON": "❌ واریزی رد شد و دلیل برای مشتری ارسال می‌شود.",
}
QUICK_REASON_PROMPT = (
    "<b>رد واریزی با دلیل</b>\n"
    f"دلیل رد را در یک پیام بنویسید (حداکثر {QUICK_REASON_MAX} نویسه). همین متن به مشتری "
    "نمایش داده می‌شود؛ اطلاعات داخلی ننویسید."
)


def quick_buttons(review_id: UUID, *, notice: bool = True) -> list[list[InlineKeyboardButton]]:
    """Exactly the three one-tap decisions: approve on its own row, the two rejections below."""
    suffix = ("n",) if notice else ()
    return [
        [
            button(
                QUICK_LABELS["A"], callback_data=cb("qk", review_id, "A", *suffix), style="success"
            )
        ],
        [
            button(
                QUICK_LABELS["R"], callback_data=cb("qk", review_id, "R", *suffix), style="danger"
            ),
            button(
                QUICK_LABELS["W"], callback_data=cb("qk", review_id, "W", *suffix), style="danger"
            ),
        ],
    ]


def decision_nav() -> InlineKeyboardMarkup:
    """After a payment decision (Issue #95): the review queue and the management menu."""
    return keyboard(
        [
            [button("صف بررسی پرداخت‌ها", callback_data="qp:0", style="primary")],
            [button("منوی مدیریت", callback_data=HOME, icon="home")],
        ]
    )


def _quick_error(error: Exception) -> str:
    if isinstance(error, IdempotencyConflict):
        # The same admin's earlier tap on this review already decided it differently.
        return DECISION_ERRORS["already_decided"]
    if isinstance(error, SoldOut):
        return DECISION_ERRORS["plan_sold_out"]
    return _error_text(error)


async def _quick_run(
    bot_domain: BotDomain,
    customer: VerifiedCustomerPrincipal,
    review_id: UUID,
    action: QuickAction,
    reason: str | None = None,
) -> str | None:
    """Run one decision; the Persian error text, or None on success."""
    try:
        await asyncio.to_thread(bot_domain.quick_decide, customer, review_id, action, reason)
    except (*DENIED_ERRORS, LookupError, ValueError) as error:
        return _quick_error(error)
    return None


@router.callback_query(F.data.startswith("qk:"))
async def quick_decision(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        (packed, letter), notice = _notice_origin(callback, "qk", 2)
        action = QUICK_ACTIONS[letter]
        review_id = unpack_uuid(packed)
    except (ValueError, KeyError):
        await answer(callback, INVALID, show_alert=True)
        return
    if action == "REJECT_WITH_REASON":
        try:
            await asyncio.to_thread(bot_domain.quick_reason_open, customer, review_id)
        except (*DENIED_ERRORS, LookupError, ValueError) as error:
            await answer(callback, _quick_error(error), show_alert=True)
            return
        nonce = new_nonce()
        await state.set_state(AdminQuick.quick_reason)
        await state.update_data(qk={"review": str(review_id), "id": nonce})
        # The notice stays untouched; the prompt is a new message below it.
        target = await _from_notice(callback) if notice else callback
        markup = keyboard([[button("انصراف", callback_data=f"qkc:{nonce}")]])
        await _render(target, QUICK_REASON_PROMPT, markup)
        return
    failure = await _quick_run(bot_domain, customer, review_id, action)
    if notice and isinstance(callback.message, Message):
        # The notice itself becomes the decided outcome without buttons (delivery); the result
        # and the way on are a short message below it (Issue #95).
        await answer(callback)
        await callback.message.answer(failure or QUICK_DONE[action], reply_markup=decision_nav())
        return
    await answer(callback, failure or QUICK_DONE[action], show_alert=failure is not None)
    if notice:
        return  # an inaccessible notice: nothing to render below it
    try:
        # The card shows the decided state with its queue / management navigation.
        await show_review(callback, customer, bot_domain, review_id)
    except _Stop:
        return


@router.callback_query(F.data.startswith("qkc:"))
async def quick_reason_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    try:
        (nonce,) = _parts(callback, "qkc", 1)
        valid_nonce(nonce)
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
        return
    draft = (await state.get_data()).get("qk")
    if not isinstance(draft, dict) or draft.get("id") != nonce:
        await answer(callback, EXPIRED, show_alert=True)
        await edit_or_send(callback, "این مرحله منقضی شده است؛ تصمیمی ثبت نشد.", decision_nav())
        return
    await state.set_state(None)
    await state.update_data(qk=None)
    await answer(callback)
    await edit_or_send(callback, "لغو شد؛ تصمیمی ثبت نشد.", decision_nav())


@router.message(AdminQuick.quick_reason)
async def quick_reason_text(
    message: Message,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    draft = (await state.get_data()).get("qk")
    if not isinstance(draft, dict) or not isinstance(draft.get("review"), str):
        await state.set_state(None)
        await message.answer(EXPIRED, reply_markup=decision_nav())  # never a silent dead end
        return
    review_id = UUID(draft["review"])
    failure = await _quick_run(
        bot_domain, customer, review_id, "REJECT_WITH_REASON", message.text or ""
    )
    if failure == QUICK_DECISION_ERRORS["reason_invalid"]:
        # Still waiting for a usable reason for the same review; «انصراف» still leaves.
        cancel = keyboard([[button("انصراف", callback_data=f"qkc:{draft.get('id', '')}")]])
        await message.answer(failure, reply_markup=cancel)
        return
    await state.set_state(None)
    await state.update_data(qk=None)
    await message.answer(failure or QUICK_DONE["REJECT_WITH_REASON"], reply_markup=decision_nav())


# ------------------------------------------------------------------ free service creation


@router.callback_query(F.data == "qa:create")
async def create_start(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        access = await _access(callback, customer, bot_domain)
    except _Stop:
        return
    if not access.has(PermissionCode.SUBSCRIPTIONS_MANUAL_FREE):
        await answer(callback, DENIED, show_alert=True)
        return
    await _free_recipient_choice(callback, state, {"kind": "free"}, HOME)


async def _free_recipient_choice(
    event: CallbackQuery, state: FSMContext, draft: dict[str, Any], back: str
) -> None:
    draft = {**draft, "kind": "free", "id": new_nonce()}
    await state.clear()
    await state.set_state(AdminQuick.choose)
    await state.update_data(qd=draft)
    rows = [
        [button("👤 برای حساب خودم", callback_data=f"qfw:{draft['id']}:s", style="primary")],
        [button("👥 برای مشتری دیگر", callback_data="qa:find:free", style="primary")],
    ]
    await edit_or_send(
        event,
        "<b>ساخت سرویس رایگان</b>\nسرویس برای چه کسی ساخته شود؟\n"
        "بدون سفارش، بدون پرداخت و بدون کسر از کیف پول.",
        _nav(rows, back),
    )


@router.callback_query(F.data.startswith("qfp:"))
async def free_from_plan(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    """Entry from the normal purchase journey's plan screen (button shown only when allowed)."""
    try:
        product_id = _uuid(callback, "qfp")
        access = await _access(callback, customer, bot_domain)
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
        return
    except _Stop:
        return
    if not access.has(PermissionCode.SUBSCRIPTIONS_MANUAL_FREE):
        await answer(callback, DENIED, show_alert=True)
        return
    await _free_recipient_choice(
        callback, state, {"product": str(product_id)}, cb("plan", product_id)
    )


@router.callback_query(F.data.startswith("qfw:"))
async def free_self(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        draft_id, _ = _parts(callback, "qfw", 2)
        draft = await _draft(state, draft_id, "free")
    except ValueError:
        await answer(callback, EXPIRED, show_alert=True)
        return
    # The admin's own verified Telegram customer identity; never a typed ID.
    draft["user"] = str(customer.user_id)
    await _free_next(callback, customer, bot_domain, state, draft)


@router.callback_query(F.data.startswith("qfc:"))
async def free_for_customer(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    """Entry from Customer Quick View: the recipient is the customer on screen."""
    try:
        user_id = _uuid(callback, "qfc")
        card = await _load(callback, bot_domain.customer_card, customer, user_id)
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
        return
    except _Stop:
        return
    if "free" not in card.actions:
        await answer(callback, DENIED, show_alert=True)
        return
    await state.clear()
    draft = {"kind": "free", "user": str(user_id), "back": cb("qc", user_id)}
    await _free_next(callback, customer, bot_domain, state, draft)


async def _free_next(
    event: Message | CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
    draft: dict[str, Any],
) -> None:
    back = str(draft.get("back") or HOME)
    if "user" not in draft:
        await _notify(event, EXPIRED)
        return
    if "product" not in draft:
        categories = await asyncio.to_thread(bot_domain.categories, customer)
        draft["id"] = new_nonce()
        await state.set_state(AdminQuick.choose)
        await state.update_data(qd=draft)
        rows = [
            [button(item.name, callback_data=cb("qfk", draft["id"], item.id), style="primary")]
            for item in categories
        ]
        text = f"<b>ساخت سرویس رایگان</b>\n{draft.get('who', '')}\nدسته‌بندی پلن را انتخاب کنید."
        if not categories:
            text = "پلن قابل ارائه‌ای وجود ندارد."
        await _render(event, text, _nav(rows, back))
        return
    try:
        preview = await _load(
            event, bot_domain.free_preview, customer, UUID(draft["product"]), UUID(draft["user"])
        )
    except _Stop:
        return
    stock = preview.stock
    if stock and stock.tracked and stock.available == 0:
        await _notify(event, "موجودی این پلن تمام شده است.")
        return
    draft["summary"] = (
        f"پلن: <b>{safe(preview.plan_name)}</b> — {bytes_text(preview.traffic_bytes)} · "
        f"{preview.duration_days} روز\n"
        f"گیرنده: {_who(preview.recipient)}" + (" (حساب خودم)" if preview.is_self else "")
    )
    await _run_now(event, customer, bot_domain, state, draft, FREE_REASON)


# Owner decision 2026-11-30 (spec §6.6): a manual free service and a manual cash credit run as
# soon as their data is complete: no confirmation and no reason step (a fixed reason is audited).
FREE_REASON = "ساخت سرویس رایگان توسط مدیر"
CASH_REASON = "شارژ دستی کیف پول توسط مدیر"


async def _run_now(
    event: Message | CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
    draft: dict[str, Any],
    reason: str,
) -> None:
    """Execute a complete draft. The server-side step nonce is the idempotency key, so a double
    tap or a repeated message replays the same result; RBAC, validation and the ledger/audit
    records are the domain's, as before."""
    params = {
        k: v for k, v in draft.items() if k not in ("await", "id", "back_to", "summary", "who")
    }
    params["reason"] = reason
    key = f"telegram-quick:{draft['id']}"
    try:
        result = await asyncio.to_thread(_perform, bot_domain, customer, params, draft["id"], key)
    except (*DENIED_ERRORS, LookupError, ValueError) as error:
        if isinstance(error, DENIED_ERRORS):
            await state.clear()
        await _notify(event, _error_text(error))
        return
    await state.clear()
    try:
        if params["kind"] == "free" and result is not None:
            status = await _load(event, bot_domain.manual_status, customer, result)
            await _render(event, _manual_status_text(status), _manual_status_markup(status))
        else:
            if not _is_message(event):
                await answer(cast(CallbackQuery, event), "✅ کیف پول نقدی شارژ شد.")
            await show_wallet(event, customer, bot_domain, UUID(params["user"]))
    except _Stop:
        return


@router.callback_query(F.data.startswith("qfk:"))
async def free_category(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        draft_id, packed = _parts(callback, "qfk", 2)
        draft = await _draft(state, draft_id, "free")
        plans = await asyncio.to_thread(bot_domain.plans, customer, unpack_uuid(packed))
    except (ValueError, LookupError, PermissionError):
        await answer(callback, EXPIRED, show_alert=True)
        return
    rows = [
        [
            button(
                f"{item.name} — {bytes_text(item.traffic_bytes)} · {item.duration_days} روز",
                callback_data=cb("qfg", draft["id"], item.id),
                style="primary",
            )
        ]
        for item in plans
    ]
    await edit_or_send(
        callback,
        "<b>ساخت سرویس رایگان</b>\nپلن را انتخاب کنید." if plans else "پلنی در این دسته نیست.",
        _nav(rows, str(draft.get("back") or HOME), 3),
    )


@router.callback_query(F.data.startswith("qfg:"))
async def free_plan(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        draft_id, packed = _parts(callback, "qfg", 2)
        draft = await _draft(state, draft_id, "free")
        draft["product"] = str(unpack_uuid(packed))
    except ValueError:
        await answer(callback, EXPIRED, show_alert=True)
        return
    await _free_next(callback, customer, bot_domain, state, draft)


@router.callback_query(F.data.startswith("qfm:"))
async def free_status(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        status = await _load(callback, bot_domain.manual_status, customer, _uuid(callback, "qfm"))
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
        return
    except _Stop:
        return
    await edit_or_send(callback, _manual_status_text(status), _manual_status_markup(status))


def _manual_status_text(status: Any) -> str:
    if status.state in ("on_hold", "active", "expired", "disabled"):
        line = "✅ <b>آماده</b> — سرویس ساخته شد."
        if status.state == "on_hold":
            line += " اعتبار از اولین اتصال مشتری شروع می‌شود."
    elif status.state == "error" or status.operation_status == "failed":
        reason = PROVIDER_ERROR.get(status.error_code or "", "نامشخص")
        line = f"❌ <b>خطا</b> — ساخت انجام نشد ({safe(reason)}). موجودی رزروشده آزاد می‌شود."
    elif status.operation_status == "uncertain":
        line = "⚠️ <b>نتیجه نامعلوم</b> — هنوز معلوم نیست این عملیات روی پنل انجام شده یا نه."
    else:
        line = "⏳ <b>در صف ساخت</b> — درخواست ثبت شد و به‌زودی ساخته می‌شود."
    return f"<b>سرویس رایگان</b>\n{_who(status.recipient)}\n{line}"


def _manual_status_markup(status: Any) -> InlineKeyboardMarkup:
    return _nav(
        [[button("🔄 بروزرسانی وضعیت", callback_data=cb("qfm", status.subscription_id))]],
        cb("qc", status.recipient.user_id),
    )


# ------------------------------------------------------------------ shared draft steps


async def _render(event: Message | CallbackQuery, text: str, markup: InlineKeyboardMarkup) -> None:
    if _is_message(event):
        await event.answer(text, reply_markup=markup)
    else:
        await edit_or_send(event, text, markup)


async def _draft(state: FSMContext, draft_id: str, kind: str) -> dict[str, Any]:
    valid_nonce(draft_id)
    draft = (await state.get_data()).get("qd")
    if not isinstance(draft, dict) or draft.get("id") != draft_id or draft.get("kind") != kind:
        raise ValueError("Stale draft")
    return dict(draft)


async def _ask_text(
    event: Message | CallbackQuery,
    state: FSMContext,
    draft: dict[str, Any],
    field: str,
    text: str,
    back: str,
) -> None:
    draft = {**draft, "await": field, "id": new_nonce(), "back_to": back}
    await state.set_state(AdminQuick.text)
    await state.update_data(qd=draft)
    await _render(event, text, _nav([], back, 3))


async def _ask_reason(
    event: Message | CallbackQuery,
    state: FSMContext,
    draft: dict[str, Any],
    preset: str,
    text: str,
    back: str,
) -> None:
    draft = {**draft, "await": "reason", "preset": preset, "id": new_nonce(), "back_to": back}
    await state.set_state(AdminQuick.text)
    await state.update_data(qd=draft)
    rows = [
        [button(label, callback_data=f"qrs:{draft['id']}:{index}")]
        for index, label in enumerate(REASONS[preset])
    ]
    await _render(
        event,
        text + "\n\nدلیل را انتخاب کنید یا متن دلیل را بنویسید و بفرستید (ثبت در گزارش فعالیت).",
        _nav(rows, back, 3),
    )


@router.callback_query(F.data.startswith("qrs:"))
async def reason_preset(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        draft_id, index = _parts(callback, "qrs", 2)
        draft = (await state.get_data()).get("qd")
        if not isinstance(draft, dict) or draft.get("id") != valid_nonce(draft_id):
            raise ValueError("Stale draft")
        reason = REASONS[str(draft.get("preset"))][int(index)]
    except (ValueError, KeyError, IndexError):
        await answer(callback, EXPIRED, show_alert=True)
        return
    await _apply_text(callback, customer, bot_domain, state, dict(draft), reason)


@router.message(AdminQuick.text)
async def text_input(
    message: Message,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    draft = (await state.get_data()).get("qd")
    if not isinstance(draft, dict):
        await state.clear()
        await _notify(message, EXPIRED)  # Issue #95: never a silent dead end
        return
    value = (message.text or "").strip()
    if not value:
        await _notify(message, "فقط متن پذیرفته می‌شود.")
        return
    await _apply_text(message, customer, bot_domain, state, dict(draft), value)


async def _apply_text(
    event: Message | CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
    draft: dict[str, Any],
    value: str,
) -> None:
    field = draft.pop("await", None)
    kind = draft.get("kind")
    if field == "amount":
        number = _digits(value)
        exact = re.fullmatch(r"(\d{1,18})(?:[.٫](\d))?", number)
        whole_only = kind == "cash" or draft.get("action") == "CASH_CREDIT"
        if exact is None or (whole_only and exact.group(2)):
            await _notify(event, "مبلغ نامعتبر است؛ فقط عدد تومان بفرستید.")
            return
        rial = int(exact.group(1)) * 10 + int(exact.group(2) or 0)
        if rial <= 0:
            await _notify(event, "مبلغ باید بیشتر از صفر باشد.")
            return
        draft["amount"] = rial
    elif field in ("reason", "note", "override"):
        if len(value) > 1000:
            await _notify(event, "متن حداکثر 1000 نویسه است.")
            return
        draft[field] = value
    elif field == "bank":
        if len(value) > 200:
            await _notify(event, "شمارهٔ پیگیری حداکثر 200 نویسه است.")
            return
        draft["bank"] = _digits(value) if _digits(value).isdigit() else value
    else:
        await state.clear()
        await _notify(event, EXPIRED)
        return
    try:
        await _advance(event, customer, bot_domain, state, draft)
    except _Stop:
        return


async def _advance(
    event: Message | CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
    draft: dict[str, Any],
) -> None:
    kind = draft.get("kind")
    back = str(draft.get("back_to") or HOME)
    if kind == "pay":
        review = await _load(event, bot_domain.review_card, customer, UUID(draft["review"]))
        if draft["action"] not in review.allowed:
            await state.clear()
            await _notify(event, "برای این پرداخت قبلاً تصمیم گرفته شده یا مجوز ندارید.")
            return
        await _pay_next(event, state, review, draft)
        return
    if kind == "cash":
        await _run_now(event, customer, bot_domain, state, draft, CASH_REASON)
        return
    if kind == "block":
        blocked = bool(draft["blocked"])
        verb = "مسدودسازی" if blocked else "آزادسازی"
        effect = (
            "مشتری تا آزادسازی به ربات و خرید دسترسی ندارد."
            if blocked
            else "دسترسی مشتری به ربات بازگردانده می‌شود."
        )
        person = await _load(event, bot_domain.customer_card, customer, UUID(draft["user"]))
        await _confirm(
            event,
            state,
            draft,
            f"<b>تأیید {verb} حساب</b>\n{_who(person.identity)}\nدلیل: {safe(draft['reason'])}\n\n"
            + effect,
            f"تأیید {verb}",
            back,
        )
        return
    if kind == "trial":
        trial = await _load(event, bot_domain.trial_card, customer, UUID(draft["user"]))
        await _confirm(
            event,
            state,
            draft,
            f"<b>فعال‌سازی مجدد تست رایگان — {safe(draft['label'])}</b>\n"
            f"{_who(trial.identity)}\n"
            f"دلیل: {safe(draft['reason'])}",
            "فعال‌سازی مجدد شود",
            back,
        )
        return
    await state.clear()
    await _notify(event, EXPIRED)


# ------------------------------------------------------------------ confirmation and execution


async def _confirm(
    event: Message | CallbackQuery,
    state: FSMContext,
    params: dict[str, Any],
    text: str,
    label: str,
    back: str,
) -> None:
    """Store the exact displayed intent server-side and render its single confirm button."""
    nonce = new_nonce()
    intent = {
        "nonce": nonce,
        "id": str(uuid4()),
        "params": {k: v for k, v in params.items() if k not in ("await", "id")},
        "back": back,
    }
    await state.set_state(AdminQuick.confirm)
    await state.update_data(qi=intent, qd=None)
    style = "danger" if params.get("kind") == "block" and params.get("blocked") else "success"
    rows = [[button(label, callback_data=f"qx:{nonce}", style=style)]]
    rows.append([button("انصراف", callback_data=back)])
    await _render(event, text, keyboard(rows))


@router.callback_query(F.data.startswith("qx:"))
async def execute(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        (nonce,) = _parts(callback, "qx", 1)
        valid_nonce(nonce)
    except ValueError:
        await answer(callback, INVALID, show_alert=True)
        return
    intent = (await state.get_data()).get("qi")
    if not isinstance(intent, dict) or intent.get("nonce") != nonce:
        await answer(callback, EXPIRED, show_alert=True)
        return
    params: dict[str, Any] = intent["params"]
    key = f"telegram-quick:{intent['id']}"
    try:
        result = await asyncio.to_thread(_perform, bot_domain, customer, params, intent["id"], key)
    except (*DENIED_ERRORS, LookupError, ValueError) as error:
        if isinstance(error, DENIED_ERRORS):
            await state.clear()
        text = _error_text(error)
        if params.get("kind") == "pay" and isinstance(error, SoldOut):
            # Nothing was paid or consumed; say how the admin can resolve it.
            text = DECISION_ERRORS["plan_sold_out"]
        await answer(callback, text, show_alert=True)
        return
    # Keep the finished intent so a late double tap re-shows the result instead of an error.
    await state.set_state(None)
    await state.update_data(qi={**intent, "done": True})
    await _done(callback, customer, bot_domain, params, result)


def _perform(
    bot_domain: BotDomain,
    customer: VerifiedCustomerPrincipal,
    params: dict[str, Any],
    intent_id: str,
    key: str,
) -> UUID | None:
    kind = params.get("kind")
    if kind == "free":
        return bot_domain.create_free_service(
            customer,
            UUID(params["product"]),
            UUID(params["user"]),
            reason=params["reason"],
            key=key,
        )
    if kind == "cash":
        return bot_domain.cash_grant(
            customer,
            UUID(params["user"]),
            amount_rial=int(params["amount"]),
            reason=params["reason"],
            key=key,
        )
    if kind == "pay":
        action = params["action"]
        data = DecisionInput(
            action=action,
            note=params["note"],
            actual_amount_rial=int(params["amount"]) if action == "ACCEPT" else None,
            actual_amount_toman=int(params["amount"]) // 10 if action == "CASH_CREDIT" else None,
            sms_event_id=UUID(params["sms"]) if params.get("sms") else None,
            bank_reference=params.get("bank") or None,
            override_reason=params.get("override") or None,
        )
        bot_domain.decide_review(customer, UUID(params["review"]), data, key=key)
        return None
    if kind == "block":
        bot_domain.set_customer_block(
            customer,
            UUID(params["user"]),
            blocked=bool(params["blocked"]),
            reason=params["reason"],
            key=key,
        )
        return None
    if kind == "trial":
        return bot_domain.reset_trial(
            customer,
            UUID(params["user"]),
            offer_id=UUID(params["offer"]) if params.get("offer") else None,
            reason=params["reason"],
            key=key,
        )
    if kind == "toggle":
        # The intent UUID is the durable provider business key: a replay returns the same intent.
        bot_domain.toggle_service(
            customer,
            UUID(params["sub"]),
            enable=bool(params["enable"]),
            business_key=UUID(intent_id),
        )
        return None
    raise ValueError("Unknown intent")


async def _done(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    params: dict[str, Any],
    result: UUID | None,
) -> None:
    kind = params["kind"]
    try:
        if kind == "free" and result is not None:
            status = await _load(callback, bot_domain.manual_status, customer, result)
            await edit_or_send(callback, _manual_status_text(status), _manual_status_markup(status))
            return
        if kind == "pay":
            await answer(callback, "✅ تصمیم ثبت شد.")
            await show_review(callback, customer, bot_domain, UUID(params["review"]))
            return
        if kind == "cash":
            await answer(callback, "✅ کیف پول نقدی شارژ شد.")
            await show_wallet(callback, customer, bot_domain, UUID(params["user"]))
            return
        if kind == "toggle":
            await answer(callback, "✅ درخواست ثبت شد و به‌زودی اعمال می‌شود.")
            await show_service(callback, customer, bot_domain, UUID(params["sub"]))
            return
        if kind == "trial":
            await answer(callback, "✅ تست رایگان دوباره برای این مشتری فعال شد.")
            await show_trials(callback, customer, bot_domain, UUID(params["user"]))
            return
        await answer(callback, "✅ انجام شد.")
        await show_customer(callback, customer, bot_domain, UUID(params["user"]))
    except _Stop:
        return


# ------------------------------------------------------------- sale destinations (Issue #101)

PANEL_NAMES = {"pasarguard": "پاسارگارد", "xui": "X-UI"}
DESTINATION_NOTE = (
    "تغییر مقصد فقط برای فروش‌های جدید است؛ سفارش‌ها، سرویس‌ها و تمدیدهای قبلی "
    "روی همان مقصد قبلی خود می‌مانند."
)


def _pager(
    prefix: str, page: int, total: int, size: int, *extra: UUID
) -> list[InlineKeyboardButton]:
    row = []
    if page > 0:
        row.append(button("قبلی", callback_data=cb(prefix, *extra, page - 1)))
    if (page + 1) * size < total:
        row.append(button("بعدی", callback_data=cb(prefix, *extra, page + 1)))
    return row


@router.callback_query(F.data.startswith("qd:"))
async def destination_products(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    """«مقصد فروش محصولات»: where each product sells now (PasarGuard Group or X-UI Inbound)."""
    try:
        page = int(_parts(callback, "qd", 1)[0])
        items, total = await _load(callback, bot_domain.destination_products, customer, page)
    except _Stop:
        return
    except ValueError:
        await answer(callback, EXPIRED, show_alert=True)
        return
    rows = [
        [button(f"{item.name} — {item.destination}", callback_data=cb("qdp", item.id, 0))]
        for item in items
    ]
    pager = _pager("qd", page, total, bot_domain.DESTINATION_PAGE)
    if pager:
        rows.append(pager)
    text = (
        "<b>مقصد فروش محصولات</b>\nمحصول را انتخاب کنید (نام محصول — مقصد فعلی).\n"
        + DESTINATION_NOTE
        if items
        else "<b>مقصد فروش محصولات</b>\nمحصول منتشرشده‌ای وجود ندارد."
    )
    await edit_or_send(callback, text, _nav(rows, HOME, 1))


async def _destination_screen(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    product_id: UUID,
    page: int,
    notice: str | None = None,
) -> None:
    try:
        product, choices, total = await _load(
            callback, bot_domain.destination_choices, customer, product_id, page
        )
    except _Stop:
        return
    rows = [
        [
            button(
                f"{PANEL_NAMES.get(item.provider_type, item.provider_type)} — {item.name}",
                callback_data=cb("qds", product.id, item.id),
                style="primary" if item.name == product.destination else None,
            )
        ]
        for item in choices
    ]
    pager = _pager("qdp", page, total, bot_domain.DESTINATION_PAGE, product.id)
    if pager:
        rows.append(pager)
    rows.append(
        [button("دریافت دوباره اینباندهای X-UI", callback_data=cb("qdx", product.id), icon="renew")]
    )
    lines = [
        f"<b>مقصد فروش «{escape(product.name)}»</b>",
        f"مقصد فعلی: {escape(product.destination)}",
        "مقصد جدید را انتخاب کنید. فقط اینباندهای Shadowsocks با رمزنگاری aes-256-gcm که "
        "روشن‌اند و محدودیت یا ریست کلی ندارند قابل انتخاب‌اند.",
        DESTINATION_NOTE,
    ]
    if notice:
        lines.insert(1, notice)
    if not choices:
        lines.append("مقصد قابل انتخابی پیدا نشد.")
    await edit_or_send(callback, "\n".join(lines), _nav(rows, "qd:0", 2))


@router.callback_query(F.data.startswith("qdp:"))
async def destination_choices(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        packed, page = _parts(callback, "qdp", 2)
        product_id, number = unpack_uuid(packed), int(page)
    except ValueError:
        await answer(callback, EXPIRED, show_alert=True)
        return
    await _destination_screen(callback, customer, bot_domain, product_id, number)


@router.callback_query(F.data.startswith("qds:"))
async def destination_set(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        product, group = _parts(callback, "qds", 2)
        product_id, group_id = unpack_uuid(product), unpack_uuid(group)
    except ValueError:
        await answer(callback, EXPIRED, show_alert=True)
        return
    try:
        name = await _load(callback, bot_domain.set_destination, customer, product_id, group_id)
    except _Stop:
        return
    await _destination_screen(
        callback,
        customer,
        bot_domain,
        product_id,
        0,
        f"✅ فروش‌های جدید این محصول از این پس روی «{escape(name)}» ساخته می‌شوند.",
    )


@router.callback_query(F.data.startswith("qdx:"))
async def destination_sync(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        product_id = unpack_uuid(_parts(callback, "qdx", 1)[0])
    except ValueError:
        await answer(callback, EXPIRED, show_alert=True)
        return
    # One answer per press: the result screen (or the refusal) answers it.
    try:
        count = await bot_domain.sync_xui_destinations(customer)
    except DENIED_ERRORS:
        await answer(callback, DENIED, show_alert=True)
        return
    except LookupError:
        notice = "پنل X-UI برای سرویس‌های جدید تنظیم نشده است."
    except (ProviderError, ValueError):
        notice = "دریافت فهرست اینباندها از پنل X-UI ممکن نشد؛ کمی بعد دوباره تلاش کنید."
    else:
        notice = f"فهرست اینباندها دریافت شد: {count} اینباند قابل فروش."
    await _destination_screen(callback, customer, bot_domain, product_id, 0, notice)
