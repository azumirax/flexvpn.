"""Telegram operational panel: tickets, broadcasts and receipt evidence.

The panel home (`admin:menu`) lives in admin_quick; these screens are its existing tools.

Button visibility follows current permissions, but every handler calls a domain service
that rechecks RBAC in its own transaction. Ticket mutations carry the version shown on
screen; a concurrent change by another admin is reported instead of being overwritten.
"""

import asyncio
from typing import Literal, cast
from uuid import UUID

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from flexvpn import brand_guard
from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.customer_controls import BroadcastProgress
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.support import CATEGORIES, MAX_ATTACHMENT_BYTES, AdminTicketView, StaleTicket
from flexvpn.telegram_bot.callbacks import callback as cb
from flexvpn.telegram_bot.callbacks import pack_uuid, unpack_uuid
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.formatting import expiry_text, jalali, toman
from flexvpn.telegram_bot.navigation import Navigation
from flexvpn.telegram_bot.presentation import admin_heading
from flexvpn.telegram_bot.ui import (
    AttachmentTooLarge,
    add_navigation,
    answer,
    button,
    incoming_attachment,
    keyboard,
    safe,
    send_file,
)
from flexvpn.telegram_bot.ui import edit_or_send as _show
from flexvpn.telegram_bot.ui import reply as routine

router = Router(name="admin-panel")


async def edit_or_send(
    event: Message | CallbackQuery, text: str, reply_markup: InlineKeyboardMarkup | None
) -> object:
    """Admin screens share the quick panel's heading style (Admin-mappable icon)."""
    return await _show(event, admin_heading(text), reply_markup)


DENIED = "دسترسی ندارید."
STALE = "این تیکت هم‌زمان توسط ادمین دیگری تغییر کرده است؛ صفحه بروزرسانی شد."
INTERNAL_NAME = (
    "این پیام نام داخلی پروژه را دارد و برای مشتری‌ها ارسال نمی‌شود؛ "
    "متن را با نام تجاری فروشگاه اصلاح کنید و دوباره بفرستید."
)
QUEUES = {
    "waiting": "در انتظار پاسخ",
    "mine": "ارجاع‌شده به من",
    "unassigned": "بدون مسئول",
    "closed": "بسته‌شده",
}
HISTORY = {
    "created": "ثبت",
    "customer_replied": "پیام کاربر",
    "admin_replied": "پاسخ پشتیبانی",
    "assigned": "ارجاع",
    "unassigned": "لغو ارجاع",
    "priority_changed": "تغییر اولویت",
    "closed": "بستن",
    "reopened": "بازگشایی",
}
AUDIENCES = {"all": "همه کاربران", "buyers": "خریداران"}


class AdminInput(StatesGroup):
    ticket_reply = State()
    broadcast = State()


async def _deny(callback: CallbackQuery) -> None:
    await answer(callback, DENIED, show_alert=True)


# Tickets.


@router.callback_query(F.data.startswith("adm-tq:"))
async def ticket_queue(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) != 3 or parts[1] not in QUEUES or not parts[2].isdigit():
        await answer(callback, "درخواست نامعتبر است.", show_alert=True)
        return
    queue = cast(Literal["waiting", "mine", "unassigned", "closed"], parts[1])
    page = int(parts[2])
    try:
        tickets, more = await asyncio.to_thread(bot_domain.admin_queue, customer, queue, page)
    except (PermissionDenied, PermissionError, ValueError):
        await _deny(callback)
        return
    tabs = [
        button(("• " if key == queue else "") + title, callback_data=f"adm-tq:{key}:0")
        for key, title in QUEUES.items()
    ]
    rows: list[list[InlineKeyboardButton]] = [tabs[:2], tabs[2:]]
    for item in tickets:
        flag = "🔴 " if item.priority == "high" else ""
        rows.append(
            [
                button(
                    f"{flag}#{item.number} — {CATEGORIES.get(item.category, '')}"
                    f" — {jalali(item.last_message_at)}",
                    callback_data=cb("adm-tk", item.id),
                )
            ]
        )
    pager = []
    if page:
        pager.append(button("قبلی", callback_data=f"adm-tq:{queue}:{page - 1}"))
    if more:
        pager.append(button("بعدی", callback_data=f"adm-tq:{queue}:{page + 1}"))
    rows.append(pager)
    text = f"<b>تیکت‌ها — {QUEUES[queue]}</b>" + ("" if tickets else "\nموردی وجود ندارد.")
    await edit_or_send(callback, text, keyboard(add_navigation(rows, Navigation(2, "admin:menu"))))


def admin_ticket_text(view: AdminTicketView) -> str:
    ticket, context = view.ticket, view.customer
    username = f"@{context.username}" if context.username else "بدون نام کاربری"
    state = "مسدود" if context.blocked else ("فعال" if context.active else "غیرفعال")
    lines = [
        f"<b>تیکت #{ticket.number}</b> — {CATEGORIES.get(ticket.category, '')}",
        f"وضعیت: {'باز' if ticket.status == 'open' else 'بسته'}"
        f" · اولویت: {'بالا' if ticket.priority == 'high' else 'عادی'}"
        f" · مسئول: {safe(view.assignee or '—')}",
        "",
        f"👤 کاربر: <code>{context.telegram_id or '—'}</code> {safe(username)} — {state}",
    ]
    if context.wallet is not None:
        lines.append(
            f"💰 کیف پول: نقدی {toman(context.wallet[0])} / هدیه {toman(context.wallet[1])} تومان"
        )
    for label, service_state, expiry in (context.services or [])[:3]:
        lines.append(f"🛡️ {safe(label)} — {service_state} — {expiry_text(expiry)}")
    for name, status, amount, created in (context.orders or [])[:3]:
        lines.append(f"🧾 {safe(name)} — {status} — {toman(amount)} تومان — {jalali(created)}")
    if view.payment is not None:
        payment = view.payment
        lines.append(
            f"💳 پرداخت مرتبط: {safe(payment.title)} — {toman(payment.expected_amount_rial)}"
            f" تومان — {safe(payment.bank_name)} — مهلت {jalali(payment.deadline)}"
            f" — رسید: {payment.receipts}"
            + (" — واریز خارج از زمان" if payment.late_claimed else "")
            + (f" — بررسی: {payment.decision}" if payment.decision else "")
        )
    lines.append("")
    for item in view.messages:
        who = "پشتیبانی" if item.author == "admin" else "کاربر"
        body = safe(item.body[:500]) if item.body else ""
        clip = " 📎" if item.has_attachment else ""
        lines.append(f"<b>{who}</b> · {jalali(item.created_at)}{clip}\n{body}".rstrip())
    if view.history:
        lines.append("")
        lines.append(
            "سابقه: "
            + "، ".join(
                f"{HISTORY.get(action, action)} {jalali(at)}" for action, at in view.history[:4]
            )
        )
    return "\n".join(lines)[:3900]


def admin_ticket_markup(view: AdminTicketView) -> InlineKeyboardMarkup:
    ticket = view.ticket
    rows = []
    if view.can_manage:
        version = ticket.version
        if ticket.status == "open":
            rows.append(
                [
                    button("پاسخ", callback_data=cb("adm-tr", ticket.id, version), style="primary"),
                    button(
                        "بستن",
                        callback_data=cb("adm-tx", ticket.id, version, "close"),
                        style="success",
                    ),
                ]
            )
            rows.append(
                [
                    button("ارجاع", callback_data=cb("adm-ta", ticket.id, version)),
                    button(
                        "اولویت عادی" if ticket.priority == "high" else "اولویت بالا",
                        callback_data=cb(
                            "adm-tx",
                            ticket.id,
                            version,
                            "normal" if ticket.priority == "high" else "high",
                        ),
                    ),
                ]
            )
        else:
            rows.append(
                [
                    button(
                        "بازگشایی",
                        callback_data=cb("adm-tx", ticket.id, version, "reopen"),
                        style="primary",
                    )
                ]
            )
    attachments = [item for item in view.messages if item.has_attachment]
    rows.extend(
        [button(f"پیوست {index}", callback_data=cb("adm-tf", item.id))]
        for index, item in enumerate(attachments[-3:], start=1)
    )
    rows.append([button("بروزرسانی", callback_data=cb("adm-tk", ticket.id))])
    return keyboard(add_navigation(rows, Navigation(3, "adm-tq:waiting:0")))


async def show_admin_ticket(
    event: Message | CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    ticket_id: UUID,
) -> None:
    view = await asyncio.to_thread(bot_domain.admin_ticket, customer, ticket_id)
    await edit_or_send(event, admin_ticket_text(view), admin_ticket_markup(view))


@router.callback_query(F.data.startswith("adm-tk:"))
async def ticket_detail(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        ticket_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        await show_admin_ticket(callback, customer, bot_domain, ticket_id)
    except (PermissionDenied, PermissionError):
        await _deny(callback)
    except (ValueError, LookupError):
        await answer(callback, "این تیکت پیدا نشد.", show_alert=True)


def _id_version(data: str | None, prefix: str, extra: int = 0) -> tuple[UUID, int, list[str]]:
    parts = (data or "").split(":")
    if len(parts) != 3 + extra or parts[0] != prefix or not parts[2].isdigit():
        raise ValueError("Malformed callback")
    return unpack_uuid(parts[1]), int(parts[2]), parts[3:]


@router.callback_query(F.data.startswith("adm-tx:"))
async def ticket_action(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        ticket_id, version, (action,) = _id_version(callback.data, "adm-tx", 1)
        if action not in ("close", "reopen", "high", "normal"):
            raise ValueError("Unknown action")
        await asyncio.to_thread(
            bot_domain.admin_ticket_action,
            customer,
            ticket_id,
            version,
            cast(Literal["close", "reopen", "high", "normal"], action),
        )
    except StaleTicket:
        await answer(callback, STALE, show_alert=True)
    except (PermissionDenied, PermissionError):
        await _deny(callback)
        return
    except (ValueError, LookupError):
        await answer(callback, "این عملیات قابل انجام نیست.", show_alert=True)
        return
    await show_admin_ticket(callback, customer, bot_domain, ticket_id)


@router.callback_query(F.data.startswith("adm-ta:"))
async def assign_options(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        ticket_id, version, _ = _id_version(callback.data, "adm-ta")
        admins = await asyncio.to_thread(bot_domain.assignable_admins, customer)
    except (PermissionDenied, PermissionError):
        await _deny(callback)
        return
    except ValueError:
        await answer(callback, "درخواست نامعتبر است.", show_alert=True)
        return
    rows = [
        [button(label, callback_data=cb("adm-tas", ticket_id, version, admin_id))]
        for admin_id, label in admins
    ]
    rows.append([button("بدون مسئول", callback_data=cb("adm-tas", ticket_id, version, "0"))])
    await edit_or_send(
        callback,
        "مسئول تیکت را انتخاب کنید.",
        keyboard(add_navigation(rows, Navigation(4, cb("adm-tk", ticket_id)))),
    )


@router.callback_query(F.data.startswith("adm-tas:"))
async def assign(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        ticket_id, version, (target,) = _id_version(callback.data, "adm-tas", 1)
        assignee = None if target == "0" else unpack_uuid(target)
        await asyncio.to_thread(
            bot_domain.admin_ticket_action,
            customer,
            ticket_id,
            version,
            "assign" if assignee else "unassign",
            assignee,
        )
    except StaleTicket:
        await answer(callback, STALE, show_alert=True)
    except (PermissionDenied, PermissionError):
        await _deny(callback)
        return
    except (ValueError, LookupError):
        await answer(callback, "این ارجاع قابل انجام نیست.", show_alert=True)
        return
    await show_admin_ticket(callback, customer, bot_domain, ticket_id)


@router.callback_query(F.data.startswith("adm-tr:"))
async def reply_start(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        ticket_id, version, _ = _id_version(callback.data, "adm-tr")
        view = await asyncio.to_thread(bot_domain.admin_ticket, customer, ticket_id)
    except (PermissionDenied, PermissionError):
        await _deny(callback)
        return
    except (ValueError, LookupError):
        await answer(callback, "این تیکت پیدا نشد.", show_alert=True)
        return
    if not view.can_manage or view.ticket.status != "open":
        await answer(callback, "پاسخ به این تیکت ممکن نیست.", show_alert=True)
        return
    await state.set_state(AdminInput.ticket_reply)
    await state.update_data(admin_ticket=pack_uuid(ticket_id), admin_version=version)
    await edit_or_send(
        callback,
        f"پاسخ تیکت #{view.ticket.number} را بفرستید (متن، تصویر یا PDF).",
        keyboard(add_navigation([], Navigation(4, cb("adm-tk", ticket_id)))),
    )


def _typed_markup() -> InlineKeyboardMarkup:
    """Under a reply to typed Admin input: always a way back (P5-U10/X11)."""
    return keyboard(add_navigation([], Navigation(1, "admin:menu")))


@router.message(AdminInput.ticket_reply)
async def reply(
    message: Message,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    try:
        ticket_id = unpack_uuid(str(data.get("admin_ticket", "")))
        version = int(data.get("admin_version", 0))
        body = message.text or message.caption
        attachment_id = None
        downloaded = await incoming_attachment(bot, message, maximum=MAX_ATTACHMENT_BYTES)
        if downloaded is not None:
            attachment_id = await asyncio.to_thread(bot_domain.store_attachment, *downloaded)
        await asyncio.to_thread(
            bot_domain.admin_reply,
            customer,
            ticket_id,
            version,
            body,
            attachment_id,
            f"tg:{message.chat.id}:{message.message_id}",
        )
    except StaleTicket:
        await state.clear()
        await routine(message, STALE)
        await show_admin_ticket(message, customer, bot_domain, ticket_id)
        return
    except AttachmentTooLarge:
        await routine(
            message, "فایل باید تصویر یا PDF تا 10 مگابایت باشد.", reply_markup=_typed_markup()
        )
        return
    except (PermissionDenied, PermissionError):
        await state.clear()
        await routine(message, DENIED, reply_markup=_typed_markup())
        return
    except (ValueError, LookupError):
        await routine(
            message, "پاسخ ثبت نشد؛ متن یا فایل معتبر بفرستید.", reply_markup=_typed_markup()
        )
        return
    await state.clear()
    await routine(message, "✅ پاسخ ثبت و برای کاربر ارسال می‌شود.", category="admin_transient")
    await show_admin_ticket(message, customer, bot_domain, ticket_id)


@router.callback_query(F.data.startswith("adm-tf:"))
async def ticket_file(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        message_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        payload = await asyncio.to_thread(bot_domain.admin_attachment, customer, message_id)
    except (PermissionDenied, PermissionError):
        await _deny(callback)
        return
    except (ValueError, LookupError, OSError):
        await answer(callback, "این پیوست در دسترس نیست.", show_alert=True)
        return
    await send_file(callback, payload.content, payload.content_type, payload.filename, "پیوست تیکت")


@router.callback_query(F.data.startswith("adm-rc:"))
async def receipt_file(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        review_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        payload = await asyncio.to_thread(bot_domain.review_receipt, customer, review_id)
    except (PermissionDenied, PermissionError):
        await _deny(callback)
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


# Broadcasts: compose in the admin's own chat, preview by copy, confirm, then durable send.


def progress_text(item: BroadcastProgress) -> str:
    kind = {"text": "متن", "copy": "کپی پیام", "forward": "فوروارد"}.get(item.content_kind, "")
    status = "در حال آماده‌سازی فهرست" if not item.expanded else "در حال ارسال"
    if item.expanded and item.pending == 0:
        status = "پایان یافته"
    return (
        f"<b>پیام همگانی — {AUDIENCES.get(item.audience, '')}</b> ({kind})\n"
        f"{jalali(item.created_at)} — {status}\n"
        f"✅ ارسال‌شده: {item.sent} · ❌ ناموفق: {item.failed} · ⏭ ردشده: {item.skipped}"
        f" · ⏳ در صف: {item.pending}"
        + (f"\n❔ نامشخص (تکرار نمی‌شود): {item.uncertain}" if item.uncertain else "")
    )


@router.callback_query(F.data == "adm-bc")
async def broadcast_menu(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    await state.clear()
    try:
        recent = await asyncio.to_thread(bot_domain.recent_broadcasts, customer)
    except (PermissionDenied, PermissionError):
        await _deny(callback)
        return
    rows = [[button("پیام همگانی جدید", callback_data="adm-bc-new", style="primary")]]
    rows.extend(
        [button(f"وضعیت {jalali(item.created_at)}", callback_data=cb("adm-bcs", item.id))]
        for item in recent
    )
    await edit_or_send(
        callback,
        "<b>پیام همگانی</b>\nمخاطبان را انتخاب کنید یا وضعیت ارسال‌های اخیر را ببینید.",
        keyboard(add_navigation(rows, Navigation(2, "admin:menu"))),
    )


@router.callback_query(F.data == "adm-bc-new")
async def broadcast_audience(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        counts = {
            key: await asyncio.to_thread(
                bot_domain.audience_count, customer, cast(Literal["all", "buyers"], key)
            )
            for key in AUDIENCES
        }
    except (PermissionDenied, PermissionError):
        await _deny(callback)
        return
    rows = [
        [button(f"{title} ({counts[key]} نفر)", callback_data=f"adm-bca:{key}")]
        for key, title in AUDIENCES.items()
    ]
    await edit_or_send(
        callback,
        "مخاطبان پیام را انتخاب کنید. خریداران یعنی کاربرانی که حداقل یک خرید یا تمدید موفق "
        "داشته‌اند؛ دریافت‌کننده هدیه به‌تنهایی خریدار نیست.",
        keyboard(add_navigation(rows, Navigation(3, "adm-bc"))),
    )


@router.callback_query(F.data.startswith("adm-bca:"))
async def broadcast_compose(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    audience = (callback.data or "").split(":", 1)[1]
    if audience not in AUDIENCES:
        await answer(callback, "درخواست نامعتبر است.", show_alert=True)
        return
    permissions = await asyncio.to_thread(bot_domain.panel_permissions, customer)
    if PermissionCode.BROADCASTS_MANAGE not in permissions:
        await _deny(callback)
        return
    await state.set_state(AdminInput.broadcast)
    await state.update_data(broadcast_audience=audience)
    await edit_or_send(
        callback,
        "پیام را بفرستید: متن، تصویر، ویدیو یا فایل.\n"
        "برای ارسال یک پست کانال با حفظ منبع، همان پست را به ربات فوروارد کنید.",
        keyboard(add_navigation([], Navigation(4, "adm-bc-new"))),
    )


@router.message(AdminInput.broadcast)
async def broadcast_preview(
    message: Message,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    audience = str(data.get("broadcast_audience", ""))
    if audience not in AUDIENCES:
        await state.clear()
        await routine(message, STALE, reply_markup=_typed_markup())
        return
    try:
        count = await asyncio.to_thread(
            bot_domain.audience_count, customer, cast(Literal["all", "buyers"], audience)
        )
    except (PermissionDenied, PermissionError):
        await state.clear()
        await routine(message, DENIED, reply_markup=_typed_markup())
        return
    if message.has_protected_content:
        await routine(
            message, "این پیام محافظت‌شده است و قابل ارسال مجدد نیست.", reply_markup=_typed_markup()
        )
        return
    if brand_guard.contains_internal(message.text or message.caption, strict=True):
        # Issue #93: Telegram copies this message verbatim to every customer; it is refused
        # here and the step stays open for a corrected message.
        await routine(message, INTERNAL_NAME, reply_markup=_typed_markup())
        return
    await state.update_data(broadcast_source=message.message_id, broadcast_chat=message.chat.id)
    # Preview is the exact Telegram copy recipients will receive.
    await bot.copy_message(message.chat.id, message.chat.id, message.message_id)
    rows = [[button("تأیید و ارسال (کپی)", callback_data="adm-bco:copy", style="success")]]
    if message.forward_origin is not None:
        rows.insert(
            0, [button("تأیید و ارسال (فوروارد)", callback_data="adm-bco:forward", style="success")]
        )
    rows.append([button("انصراف", callback_data="adm-bc")])
    await message.answer(
        f"پیش‌نمایش بالا برای <b>{AUDIENCES[audience]}</b> ارسال می‌شود.\n"
        f"تعداد تقریبی گیرندگان: <b>{count}</b>\n"
        "کاربرانی که ربات را مسدود کرده‌اند یا دسترسی‌شان محدود است رد می‌شوند.",
        reply_markup=keyboard(rows),
    )


@router.callback_query(F.data.startswith("adm-bco:"))
async def broadcast_confirm(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    kind = (callback.data or "").split(":", 1)[1]
    data = await state.get_data()
    audience, source = data.get("broadcast_audience"), data.get("broadcast_source")
    chat = data.get("broadcast_chat")
    if (
        kind not in ("copy", "forward")
        or audience not in AUDIENCES
        or not isinstance(source, int)
        or not isinstance(chat, int)
    ):
        await answer(callback, "این پیش‌نمایش منقضی شده است؛ دوباره شروع کنید.", show_alert=True)
        return
    try:
        job_id = await asyncio.to_thread(
            bot_domain.create_broadcast,
            customer,
            audience=cast(Literal["all", "buyers"], audience),
            content_kind=cast(Literal["copy", "forward"], kind),
            source_chat_id=chat,
            source_message_id=source,
        )
        progress = await asyncio.to_thread(bot_domain.broadcast_progress, customer, job_id)
    except (PermissionDenied, PermissionError):
        await _deny(callback)
        return
    except ValueError:
        await answer(callback, "ارسال ثبت نشد.", show_alert=True)
        return
    await state.clear()
    rows = [[button("بروزرسانی وضعیت", callback_data=cb("adm-bcs", job_id))]]
    await edit_or_send(
        callback,
        "✅ پیام همگانی ثبت شد و به‌تدریج ارسال می‌شود.\n\n" + progress_text(progress),
        keyboard(add_navigation(rows, Navigation(3, "adm-bc"))),
    )


@router.callback_query(F.data.startswith("adm-bcs:"))
async def broadcast_status(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        job_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        progress = await asyncio.to_thread(bot_domain.broadcast_progress, customer, job_id)
    except (PermissionDenied, PermissionError):
        await _deny(callback)
        return
    except (ValueError, LookupError):
        await answer(callback, "این ارسال پیدا نشد.", show_alert=True)
        return
    rows = [[button("بروزرسانی وضعیت", callback_data=cb("adm-bcs", job_id))]]
    await edit_or_send(
        callback, progress_text(progress), keyboard(add_navigation(rows, Navigation(3, "adm-bc")))
    )
