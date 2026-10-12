"""Compact service list, detail, label, renewal and auto-renew customer UI."""

import asyncio
from uuid import UUID

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardMarkup, Message
from pydantic import SecretStr

from flexvpn.customer_controls import GuideConfiguration
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.link_rotation import RotationUnavailable
from flexvpn.paid_checkout import ProviderUnavailable
from flexvpn.providers.base import ProviderError
from flexvpn.service_lifecycle import TIMELINE_LABELS, ServiceBusy, qr_png
from flexvpn.telegram_bot.callbacks import callback as cb
from flexvpn.telegram_bot.callbacks import new_nonce, pack_uuid, unpack_uuid
from flexvpn.telegram_bot.domain import AutoRenewView, BotDomain, ServiceView
from flexvpn.telegram_bot.formatting import bytes_text, expiry_text
from flexvpn.telegram_bot.navigation import Navigation
from flexvpn.telegram_bot.routers.commerce import _show_order, split_intent
from flexvpn.telegram_bot.routers.common import ensure_current_membership, show_membership_gate
from flexvpn.telegram_bot.ui import (
    add_navigation,
    button,
    dashboard_message,
    edit_or_send,
    keyboard,
    money_toman,
    safe,
)

router = Router(name="services")
BUSY = "این سرویس یک سفارش یا عملیات در جریان دارد؛ پس از تکمیل یا لغو آن دوباره تلاش کنید."


class RenameService(StatesGroup):
    waiting_label = State()


STATE_LABELS = {
    "provisioning": "در حال آماده‌سازی",
    "on_hold": "آمادهٔ اولین اتصال",
    "active": "فعال",
    "expired": "منقضی",
    "disabled": "غیرفعال",
    "error": "نیازمند بررسی",
}

AUTO_STATES = {
    "ACTIVE": "فعال",
    "WAITING_BALANCE": "در انتظار موجودی",
    "WAITING_TOPUP_CONFIRMATION": "در انتظار تأیید شما",
    "PLAN_UNAVAILABLE": "پلن در دسترس نیست",
    "SOLD_OUT": "موجودی پلن تمام شده",
    "ADMIN_PAUSED": "موقتاً متوقف",
    "SERVICE_UNAVAILABLE": "سرویس فعلاً واجد شرایط نیست",
    "DISABLED_BY_USER": "خاموش",
    "AWAITING_FULFILLMENT": "تمدید در حال آماده‌سازی",
    "CYCLE_COMPLETED": "چرخه پایان یافته",
}


_bytes = bytes_text
_expiry = expiry_text


STATE_HINTS = {
    "provisioning": "سرویس در حال آماده‌سازی است؛ پس از آماده شدن اطلاع می‌دهیم.",
    "on_hold": "زمان سرویس از اولین اتصال موفق شروع می‌شود.",
    "expired": "اعتبار سرویس تمام شده است؛ با تمدید دوباره قابل استفاده می‌شود.",
    "disabled": "سرویس غیرفعال است؛ برای پیگیری با پشتیبانی در ارتباط باشید.",
    "error": "سرویس نیازمند بررسی است و موضوع در حال پیگیری است.",
}


def _usage_bar(remaining: int | None, total: int | None) -> str:
    if remaining is None or not total:
        return ""
    filled = max(0, min(10, round(10 * remaining / total)))
    return f"{'▰' * filled}{'▱' * (10 - filled)} {round(100 * remaining / total)}٪\n"


def _service_text(service: ServiceView) -> str:
    text = (
        f"<b>🛡️ {safe(service.label)}</b>\n"
        f"وضعیت: <b>{STATE_LABELS.get(service.state, 'نامشخص')}</b>\n"
        f"پلن: <b>{safe(service.plan_name or '—')}</b>\n"
        f"📦 حجم باقی‌مانده: <b>{_bytes(service.remaining_bytes)}</b>"
        + (f" از {_bytes(service.purchased_bytes)}" if service.purchased_bytes else "")
        + "\n"
        + _usage_bar(service.remaining_bytes, service.purchased_bytes)
        + f"⏳ اعتبار: <b>{_expiry(service.expiry_at)}</b>"
    )
    if service.remaining_seconds is not None and service.state == "active":
        days = -(-service.remaining_seconds // 86400)
        text += f" ({days} روز مانده)"
    hint = STATE_HINTS.get(service.state)
    return text + (f"\n<i>{hint}</i>" if hint else "")


def _card(service: ServiceView) -> bytes | None:
    from flexvpn.telegram_bot.dashboard import ServiceCardStats, render_service_card

    if service.state not in ("active", "on_hold", "expired", "disabled"):
        return None
    try:
        return render_service_card(
            ServiceCardStats(
                service.remaining_bytes,
                service.purchased_bytes,
                service.remaining_seconds,
                service.term_seconds,
                service.state,
            )
        )
    except ValueError:
        return None


async def _show_service(
    callback: CallbackQuery,
    domain: BotDomain,
    actor: VerifiedCustomerPrincipal,
    subscription_id_text: str,
) -> None:
    try:
        subscription_id = unpack_uuid(subscription_id_text)
        service = await asyncio.to_thread(domain.service, actor, subscription_id)
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این سرویس دیگر در دسترس نیست.", show_alert=True)
        return
    rows = []
    if service.kind == "paid":
        rows.append([button("تمدید", callback_data=cb("renew", service.id), style="primary")])
    rows.append(
        [
            button("لینک اتصال و QR", callback_data=cb("svc-link", service.id)),
            button("تاریخچه", callback_data=cb("svc-tl", service.id)),
        ]
    )
    second = [
        button("تغییر نام", callback_data=cb("label", service.id)),
        button("تغییر لینک", callback_data=cb("svc-rot", service.id)),
    ]
    if service.kind == "paid":
        second.insert(0, button("تمدید خودکار", callback_data=cb("auto", service.id)))
    rows.append(second)
    if service.kind == "paid":
        rows.append([button("دریافت کد تمدید هدیه", callback_data=cb("gcode", service.id))])
    rows.append([button("حذف سرویس", callback_data=cb("svc-del", service.id), style="danger")])
    try:
        page = await asyncio.to_thread(domain.service_page_index, actor, service.id)
    except (ValueError, LookupError, PermissionError):
        page = 0
    image = await asyncio.to_thread(_card, service)
    markup = keyboard(add_navigation(rows, Navigation(2, f"svcs:{page}")))
    if image is None:
        await edit_or_send(callback, _service_text(service), markup)
    else:
        # One concise graphic card per service; text fallback when rendering is unavailable.
        await dashboard_message(
            callback, caption=_service_text(service), image=image, reply_markup=markup
        )


async def _show_services(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    page: int,
) -> None:
    listing = await asyncio.to_thread(bot_domain.services_page, customer, page)
    rows = [
        [
            button(
                f"{item.label} — {STATE_LABELS.get(item.state, 'نامشخص')}",
                callback_data=cb("svc", item.id),
            )
        ]
        for item in listing.items
    ]
    text = "<b>سرویس‌های من</b>\nیک سرویس را انتخاب کنید."
    if not listing.items:
        text = "هنوز سرویسی ندارید."
        rows.append([button("خرید سرویس", callback_data="menu:buy", style="primary")])
    elif listing.pages > 1:
        pager = []
        if listing.page > 0:
            pager.append(button("قبلی ‹", callback_data=f"svcs:{listing.page - 1}"))
        # Tapping the indicator re-renders the same page.
        pager.append(
            button(f"{listing.page + 1} / {listing.pages}", callback_data=f"svcs:{listing.page}")
        )
        if listing.page < listing.pages - 1:
            pager.append(button("› بعدی", callback_data=f"svcs:{listing.page + 1}"))
        rows.append(pager)
    await edit_or_send(callback, text, keyboard(add_navigation(rows, Navigation(1, "nav:home"))))


@router.callback_query(F.data == "menu:services")
async def services_list(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    await _show_services(callback, customer, bot_domain, 0)


@router.callback_query(F.data.startswith("svcs:"))
async def services_page(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    value = (callback.data or "").split(":", 1)[1]
    if not value.isascii() or not value.isdigit() or len(value) > 6:
        await callback.answer("این گزینه دیگر معتبر نیست.", show_alert=True)
        return
    await _show_services(callback, customer, bot_domain, int(value))


@router.callback_query(F.data.startswith("svc:"))
async def service_detail(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    await _show_service(callback, bot_domain, customer, (callback.data or "").split(":", 1)[1])


@router.callback_query(F.data.startswith("label:"))
async def label_start(callback: CallbackQuery, state: FSMContext) -> None:
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
    except ValueError:
        await callback.answer("درخواست نامعتبر است.", show_alert=True)
        return
    await state.set_state(RenameService.waiting_label)
    await state.update_data(label_subscription=pack_uuid(subscription_id))
    await edit_or_send(
        callback,
        "یک نام کوتاه فارسی یا ایموجی‌دار برای سرویس بفرستید.",
        keyboard(add_navigation([], Navigation(3, cb("svc", subscription_id)))),
    )


@router.message(RenameService.waiting_label)
async def label_proposal(
    message: Message,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    try:
        subscription_id = unpack_uuid(str(data.get("label_subscription", "")))
        proposal = await asyncio.to_thread(
            bot_domain.propose_service_label,
            customer,
            subscription_id,
            message.text or "",
        )
    except (ValueError, LookupError, PermissionError):
        await message.answer("این نام قابل استفاده نیست؛ یک نام کوتاه دیگر بفرستید.")
        return
    wording = (
        f"این نام قبلاً استفاده شده است. پیشنهاد: <b>{safe(proposal.proposed)}</b>"
        if proposal.adjusted
        else f"نام جدید: <b>{safe(proposal.proposed)}</b>"
    )
    rows = [[button("تأیید نام", callback_data=cb("label-ok", proposal.id), style="success")]]
    await message.answer(
        wording,
        reply_markup=keyboard(add_navigation(rows, Navigation(3, cb("svc", subscription_id)))),
    )


@router.callback_query(F.data.startswith("label-ok:"))
async def label_confirm(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        proposal_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        service = await asyncio.to_thread(bot_domain.confirm_service_label, customer, proposal_id)
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این پیشنهاد دیگر معتبر نیست؛ دوباره تلاش کنید.", show_alert=True)
        return
    await state.clear()
    await _show_service(callback, bot_domain, customer, pack_uuid(service.id))


@router.callback_query(F.data.startswith("renew:"))
async def renewal_durations(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        durations = await asyncio.to_thread(bot_domain.renewal_durations, customer, subscription_id)
    except (ValueError, LookupError, PermissionError):
        await callback.answer("تمدید این سرویس در دسترس نیست.", show_alert=True)
        return
    rows = [
        [
            button(
                f"{duration} روز",
                callback_data=cb("renew-days", subscription_id, duration),
            )
        ]
        for duration in durations
    ]
    await edit_or_send(
        callback,
        "<b>مدت تمدید</b>\nمدت موردنظر را انتخاب کنید.",
        keyboard(add_navigation(rows, Navigation(3, cb("svc", subscription_id)))),
    )


def _renewal_validity(state: str, duration_days: int) -> str:
    # Mirrors the backend renewal planner; the provider lifecycle remains authoritative.
    if state == "on_hold":
        return (
            "این سرویس هنوز اولین اتصال را نداشته است؛ زمان سرویس تغییری نمی‌کند "
            "و فقط حجم اضافه می‌شود."
        )
    if state == "expired":
        return f"اعتبار جدید: <b>{duration_days} روز</b> از اولین اتصال بعدی"
    if state == "disabled":
        return (
            "سرویس غیرفعال می‌ماند و حجم باقی‌مانده حفظ می‌شود؛ "
            "اعتبار تمدید پس از فعال‌سازی مجدد توسط پشتیبانی شروع می‌شود."
        )
    return f"اعتبار جدید: <b>{duration_days} روز</b> از زمان تمدید"


def _two_ids(data: str, prefix: str) -> tuple[UUID, UUID]:
    parts = data.split(":")
    if len(parts) != 3 or parts[0] != prefix:
        raise ValueError("Malformed callback")
    return unpack_uuid(parts[1]), unpack_uuid(parts[2])


def _id_and_days(data: str, prefix: str) -> tuple[UUID, int]:
    parts = data.split(":")
    if len(parts) != 3 or parts[0] != prefix or not parts[2].isascii() or not parts[2].isdigit():
        raise ValueError("Malformed callback")
    days = int(parts[2])
    if not 1 <= days <= 2**31 - 1:
        raise ValueError("Malformed callback")
    return unpack_uuid(parts[1]), days


@router.callback_query(F.data.startswith("renew-days:"))
async def renewal_plans(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    try:
        subscription_id, duration_days = _id_and_days(callback.data or "", "renew-days")
        plans = await asyncio.to_thread(
            bot_domain.renewal_plans,
            customer,
            subscription_id,
            duration_days,
        )
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این گزینه دیگر معتبر نیست.", show_alert=True)
        return
    rows = [
        [
            button(
                f"{plan.name} — {money_toman(plan.price_rial)} تومان",
                callback_data=cb("renew-plan", subscription_id, plan.id),
            )
        ]
        for plan in plans
    ]
    await edit_or_send(
        callback,
        "<b>انتخاب پلن تمدید</b>",
        keyboard(add_navigation(rows, Navigation(4, cb("renew", subscription_id)))),
    )


@router.callback_query(F.data.startswith("renew-plan:"))
async def renewal_confirmation(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    try:
        subscription_id, product_id = _two_ids(callback.data or "", "renew-plan")
        preview = await asyncio.to_thread(
            bot_domain.renewal_preview, customer, subscription_id, product_id
        )
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این تمدید دیگر معتبر نیست.", show_alert=True)
        return
    text = (
        f"<b>پیش‌نمایش تمدید {safe(preview.service.label)}</b>\n"
        f"حجم خریداری‌شده: <b>{_bytes(preview.plan.traffic_bytes)}</b>\n"
    )
    if preview.resulting_bytes is not None:
        text += (
            f"حجم باقی‌مانده: <b>{_bytes(preview.remaining_bytes)}</b>\n"
            f"حجم پس از تمدید: <b>{_bytes(preview.resulting_bytes)}</b>\n"
        )
    else:
        text += "حجم باقی‌مانده سرویس حفظ می‌شود و حجم جدید به آن اضافه می‌شود.\n"
    text += (
        f"{_renewal_validity(preview.service.state, preview.plan.duration_days)}\n"
        f"مبلغ: <b>{money_toman(preview.plan.price_rial)} تومان</b>\n"
        f"کیف نقدی: {money_toman(preview.cash_available_rial)} تومان\n"
        f"اعتبار هدیه‌ای: {money_toman(preview.promotional_available_rial)} تومان"
    )
    rows = [
        [
            button(
                "تأیید و ساخت سفارش",
                callback_data=cb("renew-buy", subscription_id, product_id, new_nonce()),
                style="success",
            )
        ]
    ]
    await edit_or_send(
        callback,
        text,
        keyboard(
            add_navigation(
                rows,
                Navigation(
                    5,
                    cb("renew-days", subscription_id, preview.plan.duration_days),
                ),
            )
        ),
    )


@router.callback_query(F.data.startswith("renew-buy:"))
async def renewal_create(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    try:
        (subscription_id, product_id), nonce = split_intent(
            callback.data or "", "renew-buy", identities=2
        )
        order = await asyncio.to_thread(
            bot_domain.create_order,
            customer,
            product_id,
            subscription_id=subscription_id,
            key=f"telegram-renew:{subscription_id}:{product_id}:{nonce}",
        )
    except (ValueError, LookupError, PermissionError):
        await callback.answer(
            "تمدید قابل ایجاد نیست؛ شرایط سرویس را دوباره بررسی کنید.", show_alert=True
        )
        return
    await _show_order(callback, order.id, order.service_amount_rial, order.renewal_warning)


def _auto_text(view: AutoRenewView) -> str:
    service = view.service
    status = "روشن" if service.auto_renew_enabled else "خاموش"
    operation = AUTO_STATES.get(service.auto_renew_state or "", "بدون وضعیت فعال")
    triggers = []
    if view.time_enabled:
        triggers.append(f"زمان کمتر از {view.remaining_time_threshold_seconds // 3600} ساعت")
    if view.traffic_enabled:
        triggers.append(f"حجم کمتر از {_bytes(view.remaining_traffic_threshold_bytes)}")
    trigger_text = " یا ".join(triggers) if triggers else "در حال حاضر غیرفعال"
    return (
        f"<b>تمدید خودکار — {safe(service.label)}</b>\n"
        f"وضعیت انتخاب شما: <b>{status}</b>\n"
        f"وضعیت عملیاتی: <b>{operation}</b>\n"
        f"شرط اجرا: {trigger_text}\n\n"
        "تمدید خودکار فقط از موجودی کیف پول انجام می‌شود و پرداخت بانکی خودکار ندارد."
        + _recovery_text(view)
    )


def _recovery_text(view: AutoRenewView) -> str:
    if not (
        view.service.auto_renew_enabled
        and view.service.auto_renew_state == "WAITING_TOPUP_CONFIRMATION"
    ):
        return ""
    quote = view.renewal_quote
    if quote is None:
        return "\n\nپلن این سرویس فعلاً در دسترس نیست؛ تمدید انجام نمی‌شود."
    return (
        "\n\nموجودی شما اکنون کافی است. برای تمدید تأیید کنید:\n"
        f"پلن: <b>{safe(quote.name)}</b>\n"
        f"مبلغ: <b>{money_toman(quote.price_rial)} تومان</b> از موجودی کیف پول"
    )


def _auto_markup(view: AutoRenewView, subscription_id: UUID) -> InlineKeyboardMarkup:
    desired = not view.service.auto_renew_enabled
    rows = []
    if (
        view.service.auto_renew_enabled
        and view.service.auto_renew_state == "WAITING_TOPUP_CONFIRMATION"
        and view.renewal_quote is not None
    ):
        rows.append(
            [
                button(
                    "تأیید و تمدید",
                    # The shown price rides the tap so a changed price is re-shown, not charged.
                    callback_data=cb("auto-rc", subscription_id, 1, view.renewal_quote.price_rial),
                    style="success",
                ),
                button("فعلاً نه", callback_data=cb("auto-rc", subscription_id, 0)),
            ]
        )
    rows.append(
        [
            button(
                "روشن کردن" if desired else "خاموش کردن",
                callback_data=cb("auto-set", subscription_id, int(desired)),
                style="success" if desired else "danger",
            )
        ]
    )
    return keyboard(add_navigation(rows, Navigation(3, cb("svc", subscription_id))))


@router.callback_query(F.data.startswith("auto:"))
async def auto_page(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        view = await asyncio.to_thread(bot_domain.auto_renew, customer, subscription_id)
    except (ValueError, LookupError, PermissionError):
        await callback.answer("تمدید خودکار برای این سرویس در دسترس نیست.", show_alert=True)
        return
    await edit_or_send(callback, _auto_text(view), _auto_markup(view, subscription_id))


@router.callback_query(F.data.startswith("auto-set:"))
async def auto_set(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    try:
        parts = (callback.data or "").split(":")
        if len(parts) != 3 or parts[2] not in {"0", "1"}:
            raise ValueError
        subscription_id = unpack_uuid(parts[1])
        await asyncio.to_thread(
            bot_domain.set_auto_renew, customer, subscription_id, parts[2] == "1"
        )
        view = await asyncio.to_thread(bot_domain.auto_renew, customer, subscription_id)
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این تغییر قابل انجام نیست.", show_alert=True)
        return
    await edit_or_send(callback, _auto_text(view), _auto_markup(view, subscription_id))


@router.callback_query(F.data.startswith("auto-rc:"))
async def auto_recovery(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    try:
        parts = (callback.data or "").split(":")
        accept = len(parts) == 4 and parts[2] == "1"
        if not (accept or (len(parts) == 3 and parts[2] == "0")):
            raise ValueError
        subscription_id = unpack_uuid(parts[1])
        if accept:
            if not parts[3].isascii() or not parts[3].isdigit():
                raise ValueError
            current = await asyncio.to_thread(bot_domain.auto_renew, customer, subscription_id)
            if current.renewal_quote is None or current.renewal_quote.price_rial != int(parts[3]):
                await callback.answer("پلن یا مبلغ تغییر کرده است؛ صفحه به‌روز شد.", show_alert=True)
                await edit_or_send(
                    callback, _auto_text(current), _auto_markup(current, subscription_id)
                )
                return
        await bot_domain.confirm_auto_recovery(customer, subscription_id, accept)
    except ProviderUnavailable:
        await callback.answer(
            "بررسی وضعیت سرویس فعلاً ممکن نیست؛ کمی بعد دوباره تلاش کنید.", show_alert=True
        )
        return
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این درخواست دیگر معتبر نیست.", show_alert=True)
        return
    view = await asyncio.to_thread(bot_domain.auto_renew, customer, subscription_id)
    await edit_or_send(callback, _auto_text(view), _auto_markup(view, subscription_id))


# Access link, QR, timeline and permanent deletion.


async def _link(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> tuple[UUID, SecretStr] | None:
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        link = await bot_domain.access_link(customer, subscription_id)
    except PermissionError:
        await show_membership_gate(callback, bot_domain, customer)
        return None
    except (ValueError, LookupError):
        await callback.answer("لینک این سرویس در دسترس نیست.", show_alert=True)
        return None
    except ProviderError:
        await callback.answer(
            "دریافت لینک از سرور فعلاً ممکن نیست؛ کمی بعد دوباره تلاش کنید.", show_alert=True
        )
        return None
    return subscription_id, link


@router.callback_query(F.data.startswith("svc-link:"))
async def service_link(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    result = await _link(callback, customer, bot_domain)
    if result is None:
        return
    subscription_id, link = result
    value = link.get_secret_value()
    rows = [
        [button("کپی لینک", callback_data="svc-copy", copy_value=value, style="primary")],
        [button("نمایش QR", callback_data=cb("svc-qr", subscription_id))],
    ]
    guides = await asyncio.to_thread(bot_domain.guides, customer)
    platform_buttons = [
        button(PLATFORM_NAMES[platform], callback_data=cb("svc-gd", subscription_id, platform))
        for platform in guide_platforms(guides)
    ]
    rows.extend(platform_buttons[index : index + 2] for index in range(0, len(platform_buttons), 2))
    await edit_or_send(
        callback,
        "<b>🔗 لینک اتصال</b>\n"
        f"<code>{safe(value)}</code>\n\n"
        "این لینک شخصی است؛ آن را در اختیار دیگران قرار ندهید. "
        "مشاهده یا وارد کردن لینک، زمان سرویس را شروع نمی‌کند."
        + ("\n\nبرای راهنمای اتصال، دستگاه خود را انتخاب کنید." if platform_buttons else ""),
        keyboard(add_navigation(rows, Navigation(3, cb("svc", subscription_id)))),
    )


PLATFORM_NAMES = {"android": "اندروید", "ios": "آیفون (iOS)", "windows": "ویندوز", "macos": "مک"}
# Owner-approved client apps, shown until the Admin configures that platform's guide. Download
# links are never invented: the customer installs from the official store.
BUILTIN_GUIDE_APPS = {
    "android": ("v2rayNG", "HAPP"),
    "ios": ("Streisand", "HAPP"),
    "windows": ("NetMod",),
    "macos": ("Streisand", "HAPP"),
}


def guide_platforms(config: GuideConfiguration) -> list[str]:
    """Enabled Admin guides first; platforms the Admin never configured use the built-in apps."""
    configured = sorted(config.platforms, key=lambda item: (item.display_order, item.platform))
    named = {item.platform for item in config.platforms}
    return [item.platform for item in configured if item.enabled] + [
        platform for platform in PLATFORM_NAMES if platform not in named
    ]


def builtin_guide_text(platform: str) -> str:
    apps = BUILTIN_GUIDE_APPS[platform]
    return (
        f"<b>{PLATFORM_NAMES[platform]} — {' یا '.join(apps)}</b>\n"
        f"۱. یکی از برنامه‌های {'، '.join(apps)} را از فروشگاه رسمی دستگاه خود نصب کنید.\n"
        "۲. لینک اتصال را با دکمهٔ زیر کپی کنید.\n"
        "۳. در برنامه، گزینهٔ افزودن یا وارد کردن لینک از کلیپ‌بورد را بزنید.\n"
        "۴. سرویس افزوده‌شده را انتخاب و متصل کنید."
    )


@router.callback_query(F.data.startswith("svc-gd:"))
async def service_guide(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    """Device guide beside the link: copy, recommended apps and import steps.

    Telegram inline buttons only open http(s)/tg links, so client import schemes are never
    offered as buttons; the customer copies the link and follows the app's import steps.
    """
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    parts = (callback.data or "").split(":")
    try:
        if len(parts) != 3 or parts[2] not in PLATFORM_NAMES:
            raise ValueError("Malformed callback")
        subscription_id = unpack_uuid(parts[1])
        link = await bot_domain.access_link(customer, subscription_id)
        config = await asyncio.to_thread(bot_domain.guides, customer)
    except PermissionError:
        await show_membership_gate(callback, bot_domain, customer)
        return
    except (ValueError, LookupError, ProviderError):
        await callback.answer("راهنمای این سرویس فعلاً در دسترس نیست.", show_alert=True)
        return
    if parts[2] not in guide_platforms(config):
        await callback.answer("این راهنما دیگر در دسترس نیست.", show_alert=True)
        return
    rows = [
        [
            button(
                "کپی لینک اتصال",
                callback_data="svc-copy",
                copy_value=link.get_secret_value(),
                style="primary",
            )
        ],
    ]
    guide = next((item for item in config.platforms if item.platform == parts[2]), None)
    if guide is None:
        await edit_or_send(
            callback,
            builtin_guide_text(parts[2]),
            keyboard(add_navigation(rows, Navigation(4, cb("svc-link", subscription_id)))),
        )
        return
    rows.append(
        [button(f"دانلود {guide.recommended.name}", url=str(guide.recommended.download_url))]
    )
    rows.extend(
        [button(f"دانلود {app.name}", url=str(app.download_url))] for app in guide.alternatives
    )
    text = (
        f"<b>{PLATFORM_NAMES[guide.platform]} — {safe(guide.recommended.name)}</b>\n"
        "۱. برنامه را نصب کنید.\n۲. لینک اتصال را کپی کنید.\n"
        "۳. طبق راهنمای زیر لینک را در برنامه وارد کنید.\n\n"
        f"{safe(guide.recommended.instructions)}"
    )
    for app in guide.alternatives:
        if app.instructions:
            text += f"\n\n<b>{safe(app.name)}</b>\n{safe(app.instructions)}"
    await edit_or_send(
        callback,
        text[:3900],
        keyboard(add_navigation(rows, Navigation(4, cb("svc-link", subscription_id)))),
    )


@router.callback_query(F.data == "svc-copy")
async def service_copy_fallback(callback: CallbackQuery) -> None:
    await callback.answer("لینک را از متن پیام کپی کنید.", show_alert=True)


@router.callback_query(F.data.startswith("svc-qr:"))
async def service_qr(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    result = await _link(callback, customer, bot_domain)
    if result is None or not isinstance(callback.message, Message):
        return
    _, link = result
    image = await asyncio.to_thread(qr_png, link)
    await callback.answer()
    # Generated in memory from the current provider link; nothing is stored on disk.
    await callback.message.answer_photo(
        BufferedInputFile(image, filename="flexvpn-qr.png"),
        caption="QR اتصال سرویس — این تصویر را با دیگران به اشتراک نگذارید.",
        reply_markup=keyboard([[button("حذف این تصویر", callback_data="svc-qr-x")]]),
    )


@router.callback_query(F.data == "svc-qr-x")
async def service_qr_delete(callback: CallbackQuery) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        try:
            await callback.message.delete()
        except TelegramBadRequest:
            pass


@router.callback_query(F.data.startswith("svc-tl:"))
async def service_timeline(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        items = await asyncio.to_thread(bot_domain.timeline, customer, subscription_id)
    except (ValueError, LookupError, PermissionError):
        await callback.answer("تاریخچه این سرویس در دسترس نیست.", show_alert=True)
        return
    lines = [f"• {TIMELINE_LABELS.get(kind, kind)} — {expiry_text(at)}" for kind, at in items]
    await edit_or_send(
        callback,
        "<b>تاریخچه سرویس</b>\n" + ("\n".join(lines) or "هنوز رویدادی ثبت نشده است."),
        keyboard(add_navigation([], Navigation(3, cb("svc", subscription_id)))),
    )


@router.callback_query(F.data.startswith("svc-del:"))
async def service_delete_confirm(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        service = await asyncio.to_thread(bot_domain.service, customer, subscription_id)
        preview = await asyncio.to_thread(bot_domain.deletion_preview, customer, subscription_id)
    except ServiceBusy:
        await callback.answer(BUSY, show_alert=True)
        return
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این سرویس در دسترس نیست.", show_alert=True)
        return
    text = (
        f"<b>حذف دائمی «{safe(service.label)}»</b>\n\n"
        "⚠️ این کار برگشت‌پذیر نیست:\n"
        "• سرویس و لینک اتصال برای همیشه حذف می‌شود.\n"
        "• حجم و زمان باقی‌مانده از بین می‌رود.\n"
        "• حق درخواست بازپرداخت عادی این سرویس از بین می‌رود.\n"
    )
    if preview.gifted:
        text += "• این سرویس هدیه است؛ با حذف آن، حق بازپرداخت خریدار هدیه نیز از بین می‌رود.\n"
    text += "\nسوابق پرداخت و تراکنش‌ها حفظ می‌شود."
    rows = [
        [
            button(
                "بله، برای همیشه حذف شود",
                callback_data=cb("svc-del-ok", subscription_id),
                style="danger",
            )
        ],
        [button("انصراف", callback_data=cb("svc", subscription_id))],
    ]
    await edit_or_send(
        callback, text, keyboard(add_navigation(rows, Navigation(3, cb("svc", subscription_id))))
    )


@router.callback_query(F.data.startswith("svc-del-ok:"))
async def service_delete(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        await asyncio.to_thread(bot_domain.delete_service, customer, subscription_id)
    except ServiceBusy:
        await callback.answer(BUSY, show_alert=True)
        return
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این سرویس دیگر قابل حذف نیست.", show_alert=True)
        return
    await edit_or_send(
        callback,
        "✅ سرویس حذف شد. حذف از سرور به‌صورت خودکار انجام و نتیجه اطلاع داده می‌شود.",
        keyboard(
            add_navigation(
                [[button("سرویس‌های من", callback_data="menu:services")]], Navigation(1, "nav:home")
            )
        ),
    )


ROTATION_WARNING = (
    "با تغییر لینک، لینک و اطلاعات اتصال قبلی از کار می‌افتد و باید از لینک جدید استفاده کنید."
)
ROTATION_STATUS = {
    "pending": "درخواست تغییر لینک ثبت شده و در صف انجام است.",
    "running": "تغییر لینک در حال انجام است.",
    "uncertain": "تغییر لینک در حال بررسی نهایی است؛ نتیجه را اطلاع می‌دهیم.",
    "succeeded": "✅ لینک جدید آماده است. لینک و اطلاعات اتصال قبلی دیگر کار نمی‌کند.",
    "failed": "تغییر لینک انجام نشد و لینک فعلی همچنان معتبر است.",
}


@router.callback_query(F.data.startswith("svc-rot:"))
async def rotation_confirm(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        service = await asyncio.to_thread(bot_domain.service, customer, subscription_id)
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این سرویس در دسترس نیست.", show_alert=True)
        return
    rows = [
        [
            button(
                "تأیید تغییر لینک",
                callback_data=cb("svc-rot-ok", subscription_id, new_nonce()),
                style="danger",
            )
        ],
        [button("انصراف", callback_data=cb("svc", subscription_id))],
    ]
    await edit_or_send(
        callback,
        f"<b>تغییر لینک «{safe(service.label)}»</b>\n\n⚠️ {ROTATION_WARNING}",
        keyboard(add_navigation(rows, Navigation(3, cb("svc", subscription_id)))),
    )


async def _rotation_status(
    callback: CallbackQuery, status: str | None, subscription_id: UUID
) -> None:
    rows = []
    if status == "succeeded":
        rows.append([button("نمایش لینک جدید", callback_data=cb("svc-link", subscription_id))])
    elif status in ("pending", "running", "uncertain"):
        rows.append([button("بررسی وضعیت", callback_data=cb("svc-rot-st", subscription_id))])
    await edit_or_send(
        callback,
        ROTATION_STATUS.get(status or "", "درخواستی برای تغییر لینک ثبت نشده است."),
        keyboard(add_navigation(rows, Navigation(3, cb("svc", subscription_id)))),
    )


@router.callback_query(F.data.startswith("svc-rot-ok:"))
async def rotation_request(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    try:
        (subscription_id,), nonce = split_intent(callback.data or "", "svc-rot-ok")
        # The nonce is minted per confirmation screen: double taps and redelivered updates are one
        # intent, while a later confirmation of the same service is a new rotation.
        await asyncio.to_thread(
            bot_domain.request_link_rotation,
            customer,
            subscription_id,
            f"telegram-rotate:{subscription_id}:{nonce}",
        )
        status = await asyncio.to_thread(bot_domain.link_rotation_status, customer, subscription_id)
    except RotationUnavailable as error:
        await callback.answer(
            BUSY
            if "progress" in str(error)
            else "سقف تغییر لینک برای امروز پر شده است؛ فردا دوباره تلاش کنید.",
            show_alert=True,
        )
        return
    except (ValueError, LookupError, PermissionError):
        await callback.answer("تغییر لینک برای این سرویس در دسترس نیست.", show_alert=True)
        return
    await _rotation_status(callback, status, subscription_id)


@router.callback_query(F.data.startswith("svc-rot-st:"))
async def rotation_status(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        status = await asyncio.to_thread(bot_domain.link_rotation_status, customer, subscription_id)
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این سرویس در دسترس نیست.", show_alert=True)
        return
    await _rotation_status(callback, status, subscription_id)


@router.callback_query(F.data.startswith("gcode:"))
async def gift_code_issue(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        issued = await asyncio.to_thread(bot_domain.issue_renewal_code, customer, subscription_id)
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این سرویس در حال حاضر قابل تمدید نیست.", show_alert=True)
        return
    rows = [[button("لغو این کد", callback_data=cb("gcode-x", subscription_id), style="danger")]]
    await edit_or_send(
        callback,
        f"<b>کد تمدید هدیه</b>\n<code>{safe(issued.raw)}</code>\n"
        "این کد را برای کسی که هزینهٔ تمدید را می‌پردازد بفرستید. "
        "کد دسترسی به سرویس یا کانفیگ نمی‌دهد، فقط یک‌بار قابل استفاده است "
        "و ۴۸ ساعت اعتبار دارد. صدور کد جدید، کد قبلی را باطل می‌کند.",
        keyboard(add_navigation(rows, Navigation(3, cb("svc", subscription_id)))),
    )


@router.callback_query(F.data.startswith("gcode-x:"))
async def gift_code_revoke(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        revoked = await asyncio.to_thread(bot_domain.revoke_renewal_code, customer, subscription_id)
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این سرویس دیگر در دسترس نیست.", show_alert=True)
        return
    await callback.answer("کد لغو شد." if revoked else "کد فعالی وجود ندارد.", show_alert=True)
    await _show_service(callback, bot_domain, customer, pack_uuid(subscription_id))
