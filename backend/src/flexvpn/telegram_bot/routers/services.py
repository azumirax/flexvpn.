"""Compact service list, detail, label, renewal and auto-renew customer UI."""

import asyncio
from datetime import UTC, datetime
from uuid import UUID

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.link_rotation import RotationUnavailable
from flexvpn.orders import LegacyRenewalClosed, RenewalGroupUnavailable
from flexvpn.paid_checkout import ProviderUnavailable
from flexvpn.providers.base import ProviderError
from flexvpn.service_import import ImportRefused
from flexvpn.service_lifecycle import (
    LINK_STATES,
    TIMELINE_LABELS,
    ServiceBusy,
    ServiceLinks,
    qr_png,
)
from flexvpn.service_refresh import RefreshStatus, RefreshThrottled
from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.callbacks import callback as cb
from flexvpn.telegram_bot.callbacks import new_nonce, unpack_uuid
from flexvpn.telegram_bot.domain import AutoRenewView, BotDomain, ServiceView
from flexvpn.telegram_bot.formatting import bytes_text, clock, expiry_text, jalali
from flexvpn.telegram_bot.guides import (
    PLATFORM_NAMES,
    builtin_guide,
    builtin_guide_text,
    configured_guide,
    guide_platforms,
)
from flexvpn.telegram_bot.navigation import Navigation
from flexvpn.telegram_bot.routers.commerce import (
    checkout_lines,
    checkout_rows,
    session_expired,
    split_intent,
)
from flexvpn.telegram_bot.routers.common import ensure_current_membership, member_call
from flexvpn.telegram_bot.ui import (
    OLD_SCREEN,
    Recent,
    add_navigation,
    answer,
    background,
    button,
    discard_input,
    edit_or_send,
    keyboard,
    money_toman,
    screen_version,
    transient,
)
from flexvpn.telegram_bot.ui import reply as routine

router = Router(name="services")
BUSY = "این سرویس یک سفارش یا عملیات در جریان دارد؛ پس از تکمیل یا لغو آن دوباره تلاش کنید."
__all__ = ["builtin_guide_text"]


STATE_LABELS = {
    "provisioning": "در حال آماده‌سازی",
    "on_hold": "آمادهٔ اولین اتصال",
    "active": "فعال",
    "expired": "منقضی",
    "disabled": "غیرفعال",
    "error": "نیازمند بررسی",
    "exhausted": "حجم تمام شده",
}
STATE_ICONS = {
    "provisioning": "settings",
    "on_hold": "time",
    "active": "success",
    "expired": "warning",
    "disabled": "error",
    "error": "warning",
    "exhausted": "traffic",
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
    "exhausted": "حجم این سرویس تمام شده است؛ برای ادامه، گزینهٔ تمدید را ببینید.",
}


def display_state(service: ServiceView) -> str:
    """Presentation state: an active service with no traffic left is shown as exhausted."""
    if service.state == "active" and service.remaining_bytes == 0:
        return "exhausted"
    return service.state


def _usage_bar(remaining: int | None, total: int | None) -> str:
    if remaining is None or not total:
        return ""
    filled = max(0, min(10, round(10 * remaining / total)))
    return f"{'▰' * filled}{'▱' * (10 - filled)} {round(100 * remaining / total)}%"


def service_view(service: ServiceView) -> p.Screen:
    state = display_state(service)
    traffic = _bytes(service.remaining_bytes)
    if service.remaining_bytes is None and service.last_observed_at is not None:
        # A verified older reading, labelled as such; never presented as fresh.
        traffic = f"{_bytes(service.last_remaining_bytes)} (ممکن است قدیمی باشد)"
    if service.purchased_bytes:
        traffic += f" از {_bytes(service.purchased_bytes)}"
    validity = _expiry(service.expiry_at)
    if service.remaining_seconds is not None and service.state == "active":
        validity += f" ({-(-service.remaining_seconds // 86400)} روز مانده)"
    bar = _usage_bar(service.remaining_bytes, service.purchased_bytes)
    hint = STATE_HINTS.get(state)
    if service.renewal_closed and state in ("expired", "exhausted"):
        hint = "این سرویس دیگر قابل تمدید نیست؛ برای ادامه یک پلن جدید بخرید."
    # Last verified provider read; without a poll record, the newest verified usage reading.
    seen = service.checked_at or service.last_observed_at
    checked = jalali(seen) if seen else "هنوز ثبت نشده"
    return p.screen(
        p.Title("service", service.label),
        p.fields(
            p.Field("وضعیت", STATE_LABELS.get(state, "نامشخص"), STATE_ICONS.get(state, "info")),
            p.Field("پلن", service.plan_name or "—", "plan"),
            p.Field("حجم باقی‌مانده", traffic, "traffic"),
            p.Field("اعتبار", validity, "time"),
            p.Field("آخرین بروزرسانی", checked, "history"),
        ),
        p.line(bar) if bar else None,
        p.note(OUTAGE) if service.outage else None,
        p.note(hint) if hint else None,
        p.note(LEGACY_NOTE)
        if service.renewal_closed and state not in ("expired", "exhausted")
        else None,
    )


OUTAGE = "ارتباط با سرور سرویس فعلاً برقرار نیست؛ اطلاعات آخرین بررسی موفق نمایش داده شده است."
LEGACY_NOTE = "این سرویس قابل تمدید نیست؛ پس از پایان آن می‌توانید پلن جدید بخرید."


def _service_text(service: ServiceView) -> str:
    return service_view(service).html()


def _needs_renewal(service: ServiceView) -> bool:
    return display_state(service) in ("expired", "exhausted")


def _service_markup(service: ServiceView, page: int) -> InlineKeyboardMarkup:
    """Stage 5.5 (#86): link and QR, renewal (or a new plan for a legacy service) and refresh
    first; every less frequent action is one tap away in «تنظیمات سرویس». Colour marks only
    the most important allowed action for the service's state."""
    urgent = _needs_renewal(service)
    usable = service.state in LINK_STATES
    rows = [
        [
            button(
                "لینک اتصال و QR",
                callback_data=cb("svc-link", service.id),
                style="primary" if usable and not urgent else None,
                icon="link",
            )
        ]
    ]
    if service.kind == "paid":
        if service.renewal_closed:
            # Issue #78: never offer the blocked renewal; the customer buys a new plan.
            rows.append(
                [
                    button(
                        "خرید پلن جدید",
                        callback_data="menu:buy",
                        style="primary" if urgent else None,
                        icon="buy",
                    )
                ]
            )
        else:
            rows.append(
                [
                    button(
                        "تمدید",
                        callback_data=cb("renew", service.id),
                        style="primary" if urgent else None,
                        icon="renew",
                    )
                ]
            )
    last = [button("تنظیمات سرویس", callback_data=cb("svc-set", service.id), icon="settings")]
    if usable:
        last.insert(0, button("بروزرسانی", callback_data=cb("svc-rf", service.id), icon="renew"))
    rows.append(last)
    return keyboard(add_navigation(rows, Navigation(2, f"svcs:{page}")))


def _settings_markup(service: ServiceView) -> InlineKeyboardMarkup:
    """«تنظیمات سرویس». Auto-renew is not offered for a legacy service (it stays reachable while
    it is on, so the customer can still turn it off)."""
    renewable = service.kind == "paid" and not service.renewal_closed
    rows = [
        [
            button("تغییر لینک", callback_data=cb("svc-rot", service.id), icon="security"),
        ],
    ]
    history = [button("تاریخچه", callback_data=cb("svc-tl", service.id), icon="history")]
    if (renewable and service.auto_renew_offered) or (
        service.kind == "paid" and service.auto_renew_enabled
    ):
        history.append(button("تمدید خودکار", callback_data=cb("auto", service.id), icon="auto"))
    rows.append(history)
    rows.append(
        [button("حذف سرویس", callback_data=cb("svc-del", service.id), style="danger", icon="trash")]
    )
    return keyboard(add_navigation(rows, Navigation(3, cb("svc", service.id))))


async def _show_service(
    callback: CallbackQuery,
    domain: BotDomain,
    actor: VerifiedCustomerPrincipal,
    subscription_id_text: str,
    *,
    notice: str | None = None,
    lead: p.Block | None = None,
    presentation: p.Presentation | None = None,
) -> None:
    """Text only (P5-U06/U08): no per-service image is rendered or uploaded. Rich-mode
    customers get the same blocks as a Rich Message (Stage 5.5, #86)."""
    try:
        subscription_id = unpack_uuid(subscription_id_text)
        service, page = await asyncio.to_thread(domain.service_detail, actor, subscription_id)
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "این سرویس دیگر در دسترس نیست.", show_alert=True)
        return
    content = service_view(service)
    if lead is not None:
        content.blocks.insert(0, lead)
    await edit_or_send(
        callback,
        content.html(),
        _service_markup(service, page),
        notice=notice,
        rich=await p.rich_form(presentation, content),
    )


# «بروزرسانی وضعیت» (P5 D04/D05): a real PasarGuard read by the ops executor, never a relabel
# of cached data. The press is answered at once; the bot then waits briefly for that read and
# shows its verified result on the same screen, unless the customer has moved on meanwhile.
REFRESH_WAIT_SECONDS = 10.0
REFRESH_POLL_SECONDS = 0.5
REFRESH_ERRORS = {
    "refresh_timeout": "پاسخ سرور سرویس دیر رسید.",
    "timeout": "پاسخ سرور سرویس دیر رسید.",
    "network": "ارتباط با سرور سرویس برقرار نشد.",
    "provider_unavailable": "سرور سرویس در دسترس نیست.",
}


def _refresh_pending_screen(
    subscription_id: UUID, waited: bool
) -> tuple[str, InlineKeyboardMarkup]:
    rows = [
        [
            button(
                "مشاهدهٔ نتیجه",
                callback_data=cb("svc-rf-st", subscription_id),
                style="primary",
                icon="renew",
            )
        ]
    ]
    text = p.screen(
        p.Title("renew", "بروزرسانی وضعیت"),
        p.line(
            "هنوز پاسخی از سرور سرویس نرسیده است؛ کمی بعد «مشاهدهٔ نتیجه» را بزنید."
            if waited
            else "در حال دریافت وضعیت تازه از سرور سرویس…"
        ),
        p.note(f"آخرین بررسی: {clock(datetime.now(UTC))}"),
    ).html()
    return text, keyboard(add_navigation(rows, Navigation(3, cb("svc", subscription_id))))


def _refresh_outcome(status: RefreshStatus) -> tuple[p.Block, str] | None:
    """Lead line and toast for a settled refresh; None while the read is still pending."""
    if status.state == "succeeded" and status.observed_at is not None:
        text = f"وضعیت از سرور به‌روز شد ({jalali(status.observed_at)})."
        return p.line(p.Emoji("success"), " ", text), "وضعیت به‌روز شد."
    if status.state == "busy":
        text = "عملیات دیگری روی این سرویس در جریان است؛ پس از اتمام دوباره تلاش کنید."
        return p.note(text), "عملیات دیگری در جریان است."
    if status.state == "failed":
        reason = REFRESH_ERRORS.get(status.error_code or "", "دریافت وضعیت از سرور ممکن نشد.")
        text = f"بروزرسانی ناموفق بود: {reason} اطلاعات آخرین بررسی موفق نمایش داده شده است."
        return p.note(text), "بروزرسانی ناموفق بود."
    if status.state == "idle":
        return p.note("درخواست بروزرسانی ثبت نشده است."), "درخواستی ثبت نشده است."
    return None


async def _refresh_result(
    callback: CallbackQuery,
    bot_domain: BotDomain,
    customer: VerifiedCustomerPrincipal,
    subscription_id: UUID,
    status: RefreshStatus,
    *,
    if_version: int | None = None,
    waited: bool = False,
) -> bool:
    """Render a settled outcome (True) or the pending screen (False)."""
    outcome = _refresh_outcome(status)
    if outcome is None:
        text, markup = _refresh_pending_screen(subscription_id, waited)
        notice = "هنوز در حال بروزرسانی است." if waited else "در حال بروزرسانی…"
        await edit_or_send(callback, text, markup, notice=notice, if_version=if_version)
        return False
    lead, notice = outcome
    try:
        service, page = await asyncio.to_thread(
            bot_domain.service_detail, customer, subscription_id
        )
    except (LookupError, PermissionError):
        await answer(callback, "این سرویس دیگر در دسترس نیست.", show_alert=True)
        return True
    content = service_view(service)
    content.blocks.insert(0, lead)
    await edit_or_send(
        callback,
        content.html(),
        _service_markup(service, page),
        notice=notice,
        if_version=if_version,
    )
    return True


@router.callback_query(F.data.startswith("svc-rf:"))
async def service_refresh(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    bot: Bot | None = None,
) -> None:
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        # Issue #95: a lapsed membership check is re-verified here, not reported as "unavailable".
        status = await member_call(
            callback, bot, bot_domain, customer, bot_domain.request_service_refresh, subscription_id
        )
    except RefreshThrottled:
        await answer(
            callback,
            "درخواست‌های بروزرسانی زیاد بود؛ حدود یک دقیقه دیگر دوباره تلاش کنید.",
            show_alert=True,
        )
        return
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "بروزرسانی وضعیت برای این سرویس فعلاً ممکن نیست.", show_alert=True)
        return
    message = callback.message
    if await _refresh_result(callback, bot_domain, customer, subscription_id, status):
        return
    if not isinstance(message, Message):
        return
    version = screen_version(message)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + REFRESH_WAIT_SECONDS
    while loop.time() < deadline:
        await asyncio.sleep(REFRESH_POLL_SECONDS)
        if screen_version(message) != version:
            return  # the customer opened another screen; the result waits for «مشاهدهٔ نتیجه»
        try:
            status = await member_call(
                callback,
                bot,
                bot_domain,
                customer,
                bot_domain.service_refresh_status,
                subscription_id,
            )
        except (LookupError, PermissionError):
            return
        if status.state != "pending":
            break
    await _refresh_result(
        callback, bot_domain, customer, subscription_id, status, if_version=version, waited=True
    )


@router.callback_query(F.data.startswith("svc-rf-st:"))
async def service_refresh_check(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    bot: Bot | None = None,
) -> None:
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        status = await member_call(
            callback, bot, bot_domain, customer, bot_domain.service_refresh_status, subscription_id
        )
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "این سرویس دیگر در دسترس نیست.", show_alert=True)
        return
    await _refresh_result(callback, bot_domain, customer, subscription_id, status, waited=True)


async def _show_services(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    page: int,
    presentation: p.Presentation | None = None,
) -> None:
    listing = await asyncio.to_thread(bot_domain.services_page, customer, page)
    rows = []
    for item in listing.items:
        state = display_state(item)
        # Equal choices stay neutral; the state is in the label (Stage 5.5, #86).
        rows.append(
            [
                button(
                    f"{item.label} — {STATE_LABELS.get(state, 'نامشخص')}",
                    callback_data=cb("svc", item.id),
                    icon=STATE_ICONS.get(state, "service"),
                )
            ]
        )
    content = p.screen(p.Title("service", "سرویس‌های من"))
    if not listing.items:
        content.add(p.line("هنوز سرویسی ندارید."), p.note("با «خرید سرویس» اولین سرویس را بسازید."))
        rows.append([button("خرید سرویس", callback_data="menu:buy", style="primary", icon="buy")])
    else:
        content.add(p.line("برای جزئیات، لینک اتصال و تمدید یک سرویس را انتخاب کنید."))
        if listing.pages == 1:
            counts: dict[str, int] = {}
            for item in listing.items:
                label = STATE_LABELS.get(display_state(item), "نامشخص")
                counts[label] = counts.get(label, 0) + 1
            content.add(p.note("، ".join(f"{label}: {count}" for label, count in counts.items())))
        if listing.pages > 1:
            pager = []
            if listing.page > 0:
                pager.append(button("قبلی ‹", callback_data=f"svcs:{listing.page - 1}"))
            # Tapping the indicator re-renders the same page.
            pager.append(
                button(
                    f"صفحه {listing.page + 1} از {listing.pages}",
                    callback_data=f"svcs:{listing.page}",
                )
            )
            if listing.page < listing.pages - 1:
                pager.append(button("› بعدی", callback_data=f"svcs:{listing.page + 1}"))
            rows.append(pager)
    # Issue #110: a service bought earlier outside the bot joins this same list.
    rows.append([button("افزودن سرویس قبلی", callback_data="svc-add", icon="link")])
    await edit_or_send(
        callback,
        content.html(),
        keyboard(add_navigation(rows, Navigation(1, "nav:home"))),
        rich=await p.rich_form(presentation, content),
    )


# ----------------------------------------------------------- add a previous service (#110)


class ServiceImport(StatesGroup):
    link = State()


IMPORT_PROMPT = "لینک اشتراک یا کانفیگ Shadowsocks سرویس قبلی خود را ارسال کنید."
IMPORT_ERRORS = {
    "invalid_input": (
        "این پیام لینک اشتراک یا کانفیگ Shadowsocks معتبری نیست؛ لینک کامل را بفرستید."
    ),
    "unsupported_config": (
        "این کانفیگ پشتیبانی نمی‌شود؛ فقط کانفیگ Shadowsocks با رمزنگاری aes-256-gcm اضافه می‌شود."
    ),
    "unknown_address": "این لینک به سرورهای این ربات تعلق ندارد.",
    "not_found": "سرویسی با این لینک پیدا نشد؛ ممکن است لینک تغییر کرده یا باطل شده باشد.",
    "ambiguous": "این لینک به‌طور قطعی به یک سرویس نمی‌رسد؛ برای افزودن با پشتیبانی در ارتباط باشید.",
    "unsupported_service": (
        "این سرویس در ربات قابل مدیریت نیست (مثلاً حجم یا زمان نامحدود دارد، غیرفعال است یا "
        "روی سرور پشتیبانی‌نشده است)؛ با پشتیبانی در ارتباط باشید."
    ),
    "taken": "این سرویس قبلاً در ربات ثبت شده است و دوباره اضافه نمی‌شود.",
    "panel_unavailable": "ارتباط با سرور سرویس فعلاً برقرار نیست؛ چند دقیقه بعد دوباره تلاش کنید.",
    "busy": "تعداد تلاش‌ها زیاد بود؛ چند دقیقه بعد دوباره تلاش کنید.",
}


def _import_markup() -> InlineKeyboardMarkup:
    return keyboard(add_navigation([], Navigation(2, "menu:services")))


@router.callback_query(F.data == "svc-add")
async def import_start(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    await state.set_state(ServiceImport.link)
    content = p.screen(
        p.Title("link", "افزودن سرویس قبلی"),
        p.line(IMPORT_PROMPT),
        p.note(
            "همان سرویس با حجم، مصرف، اعتبار و لینک فعلی‌اش به «سرویس‌های من» اضافه می‌شود "
            "و چیزی از آن تغییر نمی‌کند."
        ),
    )
    await edit_or_send(callback, content.html(), _import_markup())


@router.message(ServiceImport.link)
async def import_link(
    message: Message,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        added = await bot_domain.add_previous_service(customer, message.text or "")
    except ImportRefused as refused:
        text = IMPORT_ERRORS.get(refused.code, IMPORT_ERRORS["invalid_input"])
        await message.answer(f"{p.icon('warning')} {text}", reply_markup=_import_markup())
        return
    await state.clear()
    discard_input(message)  # the link or config is not kept in the chat
    try:
        service, page = await asyncio.to_thread(
            bot_domain.service_detail, customer, added.subscription_id
        )
    except (LookupError, PermissionError):
        await message.answer("سرویس شما با موفقیت اضافه شد.", reply_markup=_import_markup())
        return
    content = service_view(service)
    content.blocks.insert(
        0,
        p.line(
            "این سرویس از قبل در «سرویس‌های من» است."
            if added.existing
            else "سرویس شما با موفقیت اضافه شد."
        ),
    )
    await edit_or_send(message, content.html(), _service_markup(service, page))


@router.callback_query(F.data == "menu:services")
async def services_list(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
) -> None:
    await _show_services(callback, customer, bot_domain, 0, presentation)


@router.callback_query(F.data.startswith("svcs:"))
async def services_page(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
) -> None:
    value = (callback.data or "").split(":", 1)[1]
    if not value.isascii() or not value.isdigit() or len(value) > 6:
        await answer(callback, "این گزینه دیگر معتبر نیست.", show_alert=True)
        return
    await _show_services(callback, customer, bot_domain, int(value), presentation)


@router.callback_query(F.data.startswith("svc:"))
async def service_detail(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
) -> None:
    await _show_service(
        callback,
        bot_domain,
        customer,
        (callback.data or "").split(":", 1)[1],
        presentation=presentation,
    )


@router.callback_query(F.data.startswith("svc-set:"))
async def service_settings(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    """Stage 5.5 (#86) «تنظیمات سرویس»: rename, link change, history, auto-renew, gift code and
    deletion, each with the same handler and checks as before."""
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        service = await asyncio.to_thread(bot_domain.service, customer, subscription_id)
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "این سرویس دیگر در دسترس نیست.", show_alert=True)
        return
    content = p.screen(
        p.Title("settings", "تنظیمات سرویس"),
        p.fields(
            p.Field("سرویس", service.label, "service"),
            p.Field(
                "تمدید خودکار",
                "روشن" if service.auto_renew_enabled else "خاموش",
                "auto",
            )
            if service.kind == "paid" and (service.auto_renew_offered or service.auto_renew_enabled)
            else None,
        ),
        p.note("تغییر لینک و حذف سرویس پیش از انجام، تأیید جداگانه می‌خواهند."),
    )
    await edit_or_send(callback, content.html(), _settings_markup(service))


async def _legacy_renewal(
    callback: CallbackQuery, subscription_id: UUID, error: LegacyRenewalClosed
) -> None:
    """Issue #78: the service's panel was replaced; offer a new plan instead of a renewal."""
    text = p.screen(p.Title("renew", "تمدید"), p.line(str(error))).html()
    rows = [[button("خرید سرویس", callback_data="menu:buy", style="primary", icon="buy")]]
    await edit_or_send(
        callback,
        text,
        keyboard(add_navigation(rows, Navigation(3, cb("svc", subscription_id)))),
    )


@router.callback_query(F.data.startswith("renew:"))
async def renewal_plans(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    """«تمدید»: every plan of this service's Group on one screen (shortest first)."""
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        plans = await asyncio.to_thread(bot_domain.renewal_plans, customer, subscription_id)
    except LegacyRenewalClosed as error:
        await _legacy_renewal(callback, subscription_id, error)
        return
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "تمدید این سرویس در دسترس نیست.", show_alert=True)
        return
    rows = [
        [
            button(
                f"{plan.name} — {plan.duration_days} روز — {money_toman(plan.price_rial)} تومان",
                callback_data=cb("renew-plan", subscription_id, plan.id),
                icon="plan",
            )
        ]
        for plan in plans
    ]
    text = p.screen(
        p.Title("renew", "تمدید"),
        p.line("پلن تمدید را انتخاب کنید.")
        if plans
        else p.line("در حال حاضر پلنی برای تمدید این سرویس در دسترس نیست."),
    ).html()
    await edit_or_send(
        callback, text, keyboard(add_navigation(rows, Navigation(3, cb("svc", subscription_id))))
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


@router.callback_query(F.data.startswith("renew-plan:"))
async def renewal_confirmation(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    try:
        subscription_id, product_id = _two_ids(callback.data or "", "renew-plan")
    except ValueError:
        await answer(callback, "این تمدید دیگر معتبر نیست.", show_alert=True)
        return
    await renewal_screen(callback, customer, bot_domain, subscription_id, product_id)


async def renewal_screen(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    subscription_id: UUID,
    product_id: UUID,
    warning: str | None = None,
) -> None:
    """Renewal preview with the payment buttons; shown again with fresh terms when they
    changed after the customer saw them."""
    try:
        preview = await asyncio.to_thread(
            bot_domain.renewal_preview, customer, subscription_id, product_id
        )
        # #51: the payment buttons are on the preview; a button creates the renewal order.
        offer = await asyncio.to_thread(
            bot_domain.renewal_offer, customer, subscription_id, product_id
        )
    except RenewalGroupUnavailable as error:
        await answer(callback, str(error), show_alert=True)
        return
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "این تمدید دیگر معتبر نیست.", show_alert=True)
        return
    content = p.screen(
        p.Title("renew", f"پیش‌نمایش تمدید «{preview.service.label}»"),
        p.line(p.Emoji("warning"), " ", warning) if warning else None,
        p.Section("traffic", "حجم"),
    )
    if preview.resulting_bytes is not None:
        content.add(
            p.fields(
                p.Field("حجم خریداری‌شده", _bytes(preview.plan.traffic_bytes)),
                p.Field("حجم باقی‌مانده", _bytes(preview.remaining_bytes)),
                p.Field("حجم پس از تمدید", _bytes(preview.resulting_bytes)),
            )
        )
    else:
        content.add(
            p.fields(p.Field("حجم خریداری‌شده", _bytes(preview.plan.traffic_bytes))),
            p.line("حجم باقی‌مانده سرویس حفظ می‌شود و حجم جدید به آن اضافه می‌شود."),
        )
    content.add(
        p.Section("time", "زمان"),
        p.line(p.Html(_renewal_validity(preview.service.state, preview.plan.duration_days))),
        p.Section("payment", "پرداخت"),
        p.fields(p.Field("مبلغ", f"{money_toman(offer.amount_rial)} تومان")),
        *checkout_lines(offer),
    )
    rows = checkout_rows(offer)
    await edit_or_send(
        callback,
        content.html(),
        keyboard(
            add_navigation(
                rows,
                Navigation(4, cb("renew", subscription_id)),
            )
        ),
    )


@router.callback_query(F.data.startswith("renew-buy:"))
async def renewal_create(callback: CallbackQuery) -> None:
    """Keyboards from before the checkout sessions carry no server-side session: expired."""
    await session_expired(callback)


def _auto_view(view: AutoRenewView) -> p.Screen:
    service = view.service
    triggers = []
    if view.time_enabled:
        triggers.append(f"زمان کمتر از {view.remaining_time_threshold_seconds // 3600} ساعت")
    if view.traffic_enabled:
        triggers.append(f"حجم کمتر از {_bytes(view.remaining_traffic_threshold_bytes)}")
    content = p.screen(
        p.Title("auto", f"تمدید خودکار — {service.label}"),
        p.fields(
            p.Field(
                "انتخاب شما",
                "روشن" if service.auto_renew_enabled else "خاموش",
                "success" if service.auto_renew_enabled else "settings",
            ),
            p.Field(
                "وضعیت عملیاتی",
                AUTO_STATES.get(service.auto_renew_state or "", "بدون وضعیت فعال"),
                "info",
            ),
            p.Field("شرط اجرا", " یا ".join(triggers) or "در حال حاضر غیرفعال", "time"),
        ),
        p.note("تمدید خودکار فقط از موجودی کیف پول انجام می‌شود و پرداخت بانکی خودکار ندارد."),
    )
    if service.auto_renew_enabled and service.auto_renew_state == "WAITING_TOPUP_CONFIRMATION":
        quote = view.renewal_quote
        if quote is None:
            content.add(p.line("پلن این سرویس فعلاً در دسترس نیست؛ تمدید انجام نمی‌شود."))
        else:
            content.add(
                p.Section("warning", "تأیید تمدید"),
                p.line("موجودی شما اکنون کافی است. برای تمدید تأیید کنید:"),
                p.fields(
                    p.Field("پلن", quote.name, "plan"),
                    p.Field("مبلغ از کیف پول", f"{money_toman(quote.price_rial)} تومان", "wallet"),
                ),
            )
    return content


def _auto_text(view: AutoRenewView) -> str:
    return _auto_view(view).html()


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
                    icon="success",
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
                icon="auto",
            )
        ]
    )
    return keyboard(add_navigation(rows, Navigation(3, cb("svc-set", subscription_id))))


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
        await answer(callback, "تمدید خودکار برای این سرویس در دسترس نیست.", show_alert=True)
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
        await member_call(
            callback,
            bot,
            bot_domain,
            customer,
            bot_domain.set_auto_renew,
            subscription_id,
            parts[2] == "1",
        )
        view = await asyncio.to_thread(bot_domain.auto_renew, customer, subscription_id)
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "این تغییر قابل انجام نیست.", show_alert=True)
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
                # The alert owns this callback's answer; the refreshed screen then edits quietly.
                await answer(
                    callback, "پلن یا مبلغ تغییر کرده است؛ صفحه به‌روز شد.", show_alert=True
                )
                await edit_or_send(
                    callback, _auto_text(current), _auto_markup(current, subscription_id)
                )
                return
        await member_call(
            callback,
            bot,
            bot_domain,
            customer,
            bot_domain.confirm_auto_recovery,
            subscription_id,
            accept,
        )
    except ProviderUnavailable:
        await answer(
            callback, "بررسی وضعیت سرویس فعلاً ممکن نیست؛ کمی بعد دوباره تلاش کنید.", show_alert=True
        )
        return
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "این درخواست دیگر معتبر نیست.", show_alert=True)
        return
    view = await asyncio.to_thread(bot_domain.auto_renew, customer, subscription_id)
    await edit_or_send(callback, _auto_text(view), _auto_markup(view, subscription_id))


# Access link, QR, timeline and permanent deletion.


async def _link(
    callback: CallbackQuery, bot: Bot, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> tuple[UUID, ServiceLinks] | None:
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        links = await member_call(
            callback, bot, bot_domain, customer, bot_domain.access_link, subscription_id
        )
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "لینک این سرویس در دسترس نیست.", show_alert=True)
        return None
    except ProviderError:
        await answer(callback, LINK_UNAVAILABLE, show_alert=True)
        return None
    return subscription_id, links


# Issue #101: what the customer is told when one X-UI link could not be prepared (the other is
# shown as usual). Asking again («دریافت دوباره») only reads; it never creates or charges.
LINK_PENDING = {
    "subscription_disabled": "در تنظیمات سرور غیرفعال است؛ لطفاً به پشتیبانی خبر دهید.",
    "subscription_address_invalid": (
        "در تنظیمات سرور نشانی معتبری ندارد؛ لطفاً به پشتیبانی خبر دهید."
    ),
}


def _pending_text(name: str, code: str | None) -> str:
    reason = LINK_PENDING.get(
        code or "", "فعلاً آماده نیست؛ چند دقیقه بعد «دریافت دوباره» را بزنید."
    )
    return f"{name} {reason}"


def _xui_link_screen(
    subscription_id: UUID, links: ServiceLinks
) -> tuple[str, list[list[InlineKeyboardButton]]]:
    """Both links at once, each with its own copy and QR button; a missing one never hides the
    other, and «دریافت دوباره» fetches them again (Issue #101)."""
    rows: list[list[InlineKeyboardButton]] = []
    parts: list[p.Block | None] = [p.Title("link", "لینک‌های اتصال")]
    if links.subscription is not None:
        value = links.subscription.get_secret_value()
        parts += [p.line("لینک اشتراک:"), p.line(p.Code(value))]
        rows.append(
            [
                button(
                    "کپی لینک اشتراک",
                    callback_data="svc-copy",
                    copy_value=value,
                    style="primary",
                    icon="copy",
                ),
                button("نمایش QR اشتراک", callback_data=cb("svc-qr", subscription_id), icon="qr"),
            ]
        )
    if links.config is not None:
        value = links.config.get_secret_value()
        parts += [p.line("کانفیگ مستقیم:"), p.line(p.Code(value))]
        rows.append(
            [
                button("کپی کانفیگ", callback_data="svc-copy", copy_value=value, icon="copy"),
                button("نمایش QR کانفیگ", callback_data=cb("svc-qrc", subscription_id), icon="qr"),
            ]
        )
    if links.subscription is None:
        parts.append(p.note(_pending_text("لینک اشتراک", links.subscription_error)))
    if links.config is None:
        parts.append(p.note(_pending_text("کانفیگ مستقیم", links.config_error)))
    if links.subscription is None or links.config is None:
        rows.append(
            [button("دریافت دوباره", callback_data=cb("svc-link", subscription_id), icon="renew")]
        )
    parts.append(
        p.note(
            "این لینک‌ها شخصی‌اند؛ آن‌ها را در اختیار دیگران قرار ندهید. "
            "مشاهده یا وارد کردن لینک، زمان سرویس را شروع نمی‌کند."
        )
    )
    return p.screen(*parts).html(), rows


@router.callback_query(F.data.startswith("svc-link:"))
async def service_link(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    result = await _link(callback, bot, customer, bot_domain)
    if result is None:
        return
    subscription_id, links = result
    if not links.any:
        # Neither link could be proven: the service is not reported as delivered here.
        text, rows = _xui_link_screen(subscription_id, links)
        await edit_or_send(
            callback,
            text,
            keyboard(add_navigation(rows, Navigation(3, cb("svc", subscription_id)))),
        )
        return
    guides = await asyncio.to_thread(bot_domain.guides, customer)
    platform_buttons = [
        button(
            PLATFORM_NAMES[platform],
            callback_data=cb("svc-gd", subscription_id, platform),
            icon="device",
        )
        for platform in guide_platforms(guides)
    ]
    if links.xui:
        text, rows = _xui_link_screen(subscription_id, links)
        rows.extend(
            platform_buttons[index : index + 2] for index in range(0, len(platform_buttons), 2)
        )
        await edit_or_send(
            callback,
            text,
            keyboard(add_navigation(rows, Navigation(3, cb("svc", subscription_id)))),
        )
        return
    assert links.subscription is not None
    value = links.subscription.get_secret_value()
    rows = [
        [
            button(
                "کپی لینک",
                callback_data="svc-copy",
                copy_value=value,
                style="primary",
                icon="copy",
            )
        ],
        [button("نمایش QR", callback_data=cb("svc-qr", subscription_id), icon="qr")],
    ]
    rows.extend(platform_buttons[index : index + 2] for index in range(0, len(platform_buttons), 2))
    # The link stays a plain copyable code entity: no directional marks inside it.
    text = p.screen(
        p.Title("link", "لینک اتصال"),
        p.line(p.Code(value)),
        p.note(
            "این لینک شخصی است؛ آن را در اختیار دیگران قرار ندهید. "
            "مشاهده یا وارد کردن لینک، زمان سرویس را شروع نمی‌کند."
        ),
        p.line("برای راهنمای اتصال، دستگاه خود را انتخاب کنید.") if platform_buttons else None,
    ).html()
    await edit_or_send(
        callback, text, keyboard(add_navigation(rows, Navigation(3, cb("svc", subscription_id))))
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
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    parts = (callback.data or "").split(":")
    try:
        if len(parts) != 3 or parts[2] not in PLATFORM_NAMES:
            raise ValueError("Malformed callback")
        subscription_id = unpack_uuid(parts[1])
        links = await member_call(
            callback, bot, bot_domain, customer, bot_domain.access_link, subscription_id
        )
        config = await asyncio.to_thread(bot_domain.guides, customer)
        link = links.subscription or links.config
        if link is None:
            raise LookupError("No link")
    except (ValueError, LookupError, PermissionError, ProviderError):
        await answer(callback, "راهنمای این سرویس فعلاً در دسترس نیست.", show_alert=True)
        return
    if parts[2] not in guide_platforms(config):
        await answer(callback, "این راهنما دیگر در دسترس نیست.", show_alert=True)
        return
    rows = [
        [
            button(
                "کپی لینک اشتراک" if links.xui and links.subscription else "کپی لینک اتصال",
                callback_data="svc-copy",
                copy_value=link.get_secret_value(),
                style="primary",
                icon="copy",
            )
        ],
    ]
    navigation = Navigation(4, cb("svc-link", subscription_id))
    guide = next((item for item in config.platforms if item.platform == parts[2]), None)
    if guide is None:
        await edit_or_send(
            callback,
            builtin_guide(parts[2]).html(),
            keyboard(add_navigation(rows, navigation)),
        )
        return
    rows.append(
        [
            button(
                f"دانلود {guide.recommended.name}",
                url=str(guide.recommended.download_url),
                icon="download",
            )
        ]
    )
    rows.extend(
        [button(f"دانلود {app.name}", url=str(app.download_url), icon="download")]
        for app in guide.alternatives
    )
    await edit_or_send(
        callback,
        configured_guide(guide, steps=True).html(),
        keyboard(add_navigation(rows, navigation)),
    )


@router.callback_query(F.data == "svc-copy")
async def service_copy_fallback(callback: CallbackQuery) -> None:
    # Older Telegram apps, or a link longer than the copy button allows: copy from the text.
    await answer(callback, "لینک را از متن پیام کپی کنید؛ با لمس آن کپی می‌شود.", show_alert=True)


QR_PREPARING = "در حال آماده‌سازی QR…"
LINK_UNAVAILABLE = "دریافت لینک از سرور فعلاً ممکن نیست؛ کمی بعد دوباره تلاش کنید."
QR_NAME_LIMIT = 64
# Last QR photos per chat, so a new QR or a link change removes the old (now useless or soon
# invalid) image. Per process: after a restart old QR photos keep only their delete button.
_qr_photos = Recent(4096)


def qr_caption(name: str, title: str | None = None) -> str:
    """«QR اتصال — <name>» (P5-U12), escaped; the name is bounded far below Telegram's limit.
    X-UI services say which link the image holds («QR اشتراک» or «QR کانفیگ»)."""
    shown = name if len(name) <= QR_NAME_LIMIT else name[: QR_NAME_LIMIT - 1] + "…"
    return p.screen(
        p.Title("qr", f"{title or 'QR اتصال'} — {shown}"),
        p.note("این تصویر را با دیگران به اشتراک نگذارید."),
    ).html()


def _retire_qr(bot: object, chat_id: int, subscription_id: UUID) -> None:
    held = _qr_photos.get(chat_id) or {}
    message_id = held.pop(subscription_id, None)
    if message_id is None or not isinstance(bot, Bot):
        return
    _qr_photos.put(chat_id, held)
    background(bot.delete_message(chat_id=chat_id, message_id=message_id))


async def _qr_failed(message: Message, subscription_id: UUID, text: str) -> None:
    # The callback was already answered with progress, so the failure is a short message.
    await routine(
        message,
        f"{p.icon('warning')} {text}",
        reply_markup=keyboard(add_navigation([], Navigation(3, cb("svc", subscription_id)))),
    )


@router.callback_query(F.data.startswith("svc-qr:") | F.data.startswith("svc-qrc:"))
async def service_qr(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    message = callback.message
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
    except ValueError:
        await answer(callback, "درخواست نامعتبر است.", show_alert=True)
        return
    if not isinstance(message, Message):
        await answer(callback, OLD_SCREEN)
        return
    config_qr = (callback.data or "").startswith("svc-qrc:")
    # Immediate progress (P5-U05): the provider read below can take a few seconds.
    await answer(callback, QR_PREPARING)
    if isinstance(bot, Bot):
        background(bot.send_chat_action(chat_id=message.chat.id, action="upload_photo"))
    try:
        # The caption name is read while the provider answers; both recheck ownership.
        links, name = await asyncio.gather(
            member_call(
                callback, bot, bot_domain, customer, bot_domain.access_link, subscription_id
            ),
            asyncio.to_thread(bot_domain.qr_name, customer, subscription_id),
        )
        link = links.config if config_qr else links.subscription
        if link is None:
            raise LookupError("Link not ready")
    except (ValueError, LookupError, PermissionError):
        await _qr_failed(message, subscription_id, "لینک این سرویس در دسترس نیست.")
        return
    except ProviderError:
        await _qr_failed(
            message,
            subscription_id,
            "دریافت لینک از سرور فعلاً ممکن نیست؛ کمی بعد دوباره تلاش کنید.",
        )
        return
    # Generated in memory from the current, owner-checked provider link; never stored on disk
    # or cached (the image is the private link). A separate message: the link screen stays.
    image = await asyncio.to_thread(qr_png, link)
    sent = await message.answer_photo(
        BufferedInputFile(image, filename="qr.png"),
        caption=qr_caption(name, "QR کانفیگ" if config_qr else "QR اشتراک" if links.xui else None),
        reply_markup=keyboard(
            [[button("حذف این تصویر", callback_data="svc-qr-x", style="danger", icon="trash")]]
        ),
    )
    _retire_qr(bot, message.chat.id, subscription_id)
    # Durable expiry too (P5 Part 3): an old QR leaves the chat after the short window.
    transient(sent, "qr")
    if isinstance(getattr(sent, "message_id", None), int):
        held = _qr_photos.get(message.chat.id) or {}
        _qr_photos.put(message.chat.id, {**held, subscription_id: sent.message_id})


@router.callback_query(F.data == "svc-qr-x")
async def service_qr_delete(callback: CallbackQuery) -> None:
    await answer(callback, "تصویر QR حذف شد.")
    if isinstance(callback.message, Message):
        try:
            await callback.message.delete()
        except TelegramBadRequest:
            # Too old to delete (Telegram limit): at least remove the button.
            try:
                await callback.message.edit_reply_markup(reply_markup=None)
            except TelegramBadRequest:
                pass


@router.callback_query(F.data.startswith("svc-tl:"))
async def service_timeline(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
) -> None:
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        items = await asyncio.to_thread(bot_domain.timeline, customer, subscription_id)
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "تاریخچه این سرویس در دسترس نیست.", show_alert=True)
        return
    content = p.screen(p.Title("history", "تاریخچه سرویس"))
    if items:
        content.add(
            p.quote(
                *(
                    ("• ", TIMELINE_LABELS.get(kind, kind), " — ", expiry_text(at))
                    for kind, at in items
                ),
                expandable=len(items) > 8,
            )
        )
    else:
        content.add(p.line("هنوز رویدادی ثبت نشده است."))
    await edit_or_send(
        callback,
        content.html(),
        keyboard(add_navigation([], Navigation(3, cb("svc-set", subscription_id)))),
        rich=await p.rich_form(presentation, content),
    )


@router.callback_query(F.data.startswith("svc-del:"))
async def service_delete_confirm(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        service = await asyncio.to_thread(bot_domain.service, customer, subscription_id)
        preview = await member_call(
            callback, bot, bot_domain, customer, bot_domain.deletion_preview, subscription_id
        )
    except ServiceBusy:
        await answer(callback, BUSY, show_alert=True)
        return
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "این سرویس در دسترس نیست.", show_alert=True)
        return
    consequences = [
        "• سرویس و لینک اتصال برای همیشه حذف می‌شود.",
        "• حجم و زمان باقی‌مانده از بین می‌رود.",
        "• حق درخواست بازپرداخت عادی این سرویس از بین می‌رود.",
    ]
    if preview.gifted:
        consequences.append(
            "• این سرویس هدیه است؛ با حذف آن، حق بازپرداخت خریدار هدیه نیز از بین می‌رود."
        )
    text = p.screen(
        p.Title("trash", f"حذف دائمی «{service.label}»"),
        p.line(p.Emoji("warning"), " ", p.Bold("این کار برگشت‌پذیر نیست:")),
        p.quote(*consequences),
        p.note("سوابق پرداخت و تراکنش‌ها حفظ می‌شود."),
    ).html()
    rows = [
        [
            button(
                "بله، برای همیشه حذف شود",
                callback_data=cb("svc-del-ok", subscription_id),
                style="danger",
                icon="trash",
            )
        ],
        [button("انصراف", callback_data=cb("svc-set", subscription_id))],
    ]
    await edit_or_send(
        callback,
        text,
        keyboard(add_navigation(rows, Navigation(3, cb("svc-set", subscription_id)))),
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
        await member_call(
            callback, bot, bot_domain, customer, bot_domain.delete_service, subscription_id
        )
    except ServiceBusy:
        await answer(callback, BUSY, show_alert=True)
        return
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "این سرویس دیگر قابل حذف نیست.", show_alert=True)
        return
    text = p.screen(
        p.Title("success", "سرویس حذف شد"),
        p.line("حذف از سرور به‌صورت خودکار انجام و نتیجه اطلاع داده می‌شود."),
    ).html()
    await edit_or_send(
        callback,
        text,
        keyboard(
            add_navigation(
                [
                    [
                        button(
                            "سرویس‌های من",
                            callback_data="menu:services",
                            style="primary",
                            icon="service",
                        )
                    ]
                ],
                Navigation(1, "nav:home"),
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
# Short toast for each re-check so a tap is never silent (P5-U04).
ROTATION_NOTICE = {
    "pending": "هنوز در صف انجام است؛ نتیجه را اطلاع می‌دهیم.",
    "running": "هنوز در حال انجام است؛ نتیجه را اطلاع می‌دهیم.",
    "uncertain": "در حال بررسی نهایی است؛ نتیجه را اطلاع می‌دهیم.",
    "succeeded": "لینک جدید آماده است.",
    "failed": "تغییر لینک انجام نشد.",
}


@router.callback_query(F.data.startswith("svc-rot:"))
async def rotation_confirm(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    try:
        subscription_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        service = await asyncio.to_thread(bot_domain.service, customer, subscription_id)
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "این سرویس در دسترس نیست.", show_alert=True)
        return
    rows = [
        [
            button(
                "تأیید تغییر لینک",
                callback_data=cb("svc-rot-ok", subscription_id, new_nonce()),
                style="danger",
                icon="security",
            )
        ],
        [button("انصراف", callback_data=cb("svc-set", subscription_id))],
    ]
    text = p.screen(
        p.Title("security", f"تغییر لینک «{service.label}»"),
        p.line(p.Emoji("warning"), " ", ROTATION_WARNING),
    ).html()
    await edit_or_send(
        callback,
        text,
        keyboard(add_navigation(rows, Navigation(3, cb("svc-set", subscription_id)))),
    )


async def _rotation_status(
    callback: CallbackQuery, status: str | None, subscription_id: UUID
) -> None:
    """The operation's real state, read now; the check time keeps each re-check visible."""
    rows = []
    if status == "succeeded":
        rows.append(
            [
                button(
                    "نمایش لینک جدید",
                    callback_data=cb("svc-link", subscription_id),
                    style="primary",
                    icon="link",
                )
            ]
        )
    elif status in ("pending", "running", "uncertain"):
        rows.append(
            [button("بررسی وضعیت", callback_data=cb("svc-rot-st", subscription_id), icon="renew")]
        )
    text = p.screen(
        p.Title("link", "تغییر لینک"),
        p.line(ROTATION_STATUS.get(status or "", "درخواستی برای تغییر لینک ثبت نشده است.")),
        p.note(f"آخرین بررسی: {clock(datetime.now(UTC))}"),
    ).html()
    await edit_or_send(
        callback,
        text,
        keyboard(add_navigation(rows, Navigation(3, cb("svc-set", subscription_id)))),
        notice=ROTATION_NOTICE.get(status or "", "درخواستی برای تغییر لینک ثبت نشده است."),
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
        await member_call(
            callback,
            bot,
            bot_domain,
            customer,
            bot_domain.request_link_rotation,
            subscription_id,
            f"telegram-rotate:{subscription_id}:{nonce}",
        )
        screen = getattr(callback, "message", None)
        if isinstance(screen, Message):
            # The QR photo shows the link being replaced; remove it with the request.
            _retire_qr(bot, screen.chat.id, subscription_id)
        status = await asyncio.to_thread(bot_domain.link_rotation_status, customer, subscription_id)
    except RotationUnavailable as error:
        await answer(
            callback,
            BUSY
            if "progress" in str(error)
            else "سقف تغییر لینک برای امروز پر شده است؛ فردا دوباره تلاش کنید.",
            show_alert=True,
        )
        return
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "تغییر لینک برای این سرویس در دسترس نیست.", show_alert=True)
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
        await answer(callback, "این سرویس در دسترس نیست.", show_alert=True)
        return
    await _rotation_status(callback, status, subscription_id)
