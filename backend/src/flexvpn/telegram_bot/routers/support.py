"""Customer support: configured contact plus native tickets with private attachments."""

import asyncio
from uuid import UUID

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.support import CATEGORIES, MAX_ATTACHMENT_BYTES, TicketView
from flexvpn.telegram_bot.callbacks import callback as cb
from flexvpn.telegram_bot.callbacks import pack_uuid, unpack_uuid
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.formatting import jalali
from flexvpn.telegram_bot.navigation import Navigation
from flexvpn.telegram_bot.ui import (
    AttachmentTooLarge,
    add_navigation,
    button,
    edit_or_send,
    incoming_attachment,
    keyboard,
    safe,
    send_file,
)

router = Router(name="support")

STATUS = {"open": "باز", "closed": "بسته"}
AWAITING = {"admin": "در انتظار پاسخ پشتیبانی", "customer": "پاسخ داده شد"}
ERRORS = {
    "attachment": "فقط تصویر (JPG، PNG، WEBP) یا فایل PDF تا ۱۰ مگابایت پذیرفته می‌شود.",
    "limit": "حداکثر ۳ تیکت باز می‌توانید داشته باشید. ابتدا یکی از تیکت‌ها را ببندید.",
    "empty": "پیام خالی است؛ متن یا فایل بفرستید.",
    "closed": "این تیکت بسته شده است.",
}


class SupportInput(StatesGroup):
    new_ticket = State()
    reply = State()


def _source(message: Message) -> str:
    return f"tg:{message.chat.id}:{message.message_id}"


def ticket_text(view: TicketView) -> str:
    ticket = view.ticket
    lines = [
        f"<b>تیکت #{ticket.number}</b> — {CATEGORIES.get(ticket.category, '')}",
        f"وضعیت: <b>{STATUS[ticket.status]}</b>"
        + (f" — {AWAITING[ticket.awaiting]}" if ticket.status == "open" else ""),
        "",
    ]
    for item in view.messages:
        who = "پشتیبانی" if item.author == "admin" else "شما"
        body = safe(item.body[:600]) if item.body else ""
        attachment = " 📎" if item.has_attachment else ""
        lines.append(f"<b>{who}</b> · {jalali(item.created_at)}{attachment}\n{body}".rstrip())
    return "\n".join(lines)[:3900]


def ticket_markup(view: TicketView) -> InlineKeyboardMarkup:
    ticket = view.ticket
    rows = []
    if ticket.status == "open":
        rows.append(
            [
                button("ارسال پیام", callback_data=cb("tk-reply", ticket.id), style="primary"),
                button("بستن تیکت", callback_data=cb("tk-close", ticket.id)),
            ]
        )
    elif view.can_reopen:
        rows.append([button("بازگشایی تیکت", callback_data=cb("tk-open", ticket.id))])
    attachments = [item for item in view.messages if item.has_attachment]
    rows.extend(
        [button(f"پیوست {index}", callback_data=cb("tk-file", item.id))]
        for index, item in enumerate(attachments[-3:], start=1)
    )
    rows.append([button("بروزرسانی", callback_data=cb("tk", ticket.id))])
    return keyboard(add_navigation(rows, Navigation(2, "tk:list")))


@router.callback_query(F.data == "menu:support")
async def support_home(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    config = await asyncio.to_thread(bot_domain.support, customer)
    rows = [
        [button("تیکت جدید", callback_data="tk:new", style="primary")],
        [button("تیکت‌های من", callback_data="tk:list")],
    ]
    if config.contact_url:
        rows.append([button(config.label, url=str(config.contact_url))])
    text = "<b>پشتیبانی</b>\nسؤال یا مشکل خود را با ثبت تیکت مطرح کنید."
    if config.message:
        text += f"\n\n{safe(config.message)}"
    await edit_or_send(callback, text, keyboard(add_navigation(rows, Navigation(1, "nav:home"))))


@router.callback_query(F.data == "tk:new")
async def new_ticket(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    rows = [[button(title, callback_data=f"tk-cat:{key}")] for key, title in CATEGORIES.items()]
    await edit_or_send(
        callback,
        "<b>تیکت جدید</b>\nموضوع تیکت را انتخاب کنید.",
        keyboard(add_navigation(rows, Navigation(2, "menu:support"))),
    )


@router.callback_query(F.data.startswith("tk-cat:"))
async def ticket_category(callback: CallbackQuery, state: FSMContext) -> None:
    category = (callback.data or "").split(":", 1)[1]
    if category not in CATEGORIES:
        await callback.answer("این گزینه معتبر نیست.", show_alert=True)
        return
    await state.set_state(SupportInput.new_ticket)
    # Payment context comes only from a verified Mini App handoff, never from this menu.
    await state.update_data(ticket_category=category, payment_attempt=None)
    await edit_or_send(
        callback,
        f"<b>{CATEGORIES[category]}</b>\n"
        "پیام خود را بنویسید. می‌توانید یک تصویر یا فایل PDF هم همراه توضیح بفرستید.",
        keyboard(add_navigation([], Navigation(3, "tk:new"))),
    )


async def _payload(
    message: Message, bot: Bot, bot_domain: BotDomain
) -> tuple[str | None, UUID | None]:
    body = message.text or message.caption
    attachment_id = None
    downloaded = await incoming_attachment(bot, message, maximum=MAX_ATTACHMENT_BYTES)
    if downloaded is not None:
        content, name = downloaded
        attachment_id = await asyncio.to_thread(bot_domain.store_attachment, content, name)
    elif not body or not body.strip():
        raise LookupError("empty")
    return body, attachment_id


async def _show_ticket(event: Message | CallbackQuery, view: TicketView) -> None:
    await edit_or_send(event, ticket_text(view), ticket_markup(view))


@router.message(SupportInput.new_ticket)
async def ticket_message(
    message: Message,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    category = str(data.get("ticket_category", "other"))
    reference = data.get("payment_attempt")
    try:
        payment_attempt = unpack_uuid(reference) if isinstance(reference, str) else None
        body, attachment_id = await _payload(message, bot, bot_domain)
        view = await asyncio.to_thread(
            bot_domain.create_ticket,
            customer,
            category,
            body,
            attachment_id,
            _source(message),
            payment_attempt,
        )
    except AttachmentTooLarge:
        await message.answer(ERRORS["attachment"])
        return
    except LookupError:
        await message.answer(ERRORS["empty"])
        return
    except PermissionError:
        await state.clear()
        await message.answer(ERRORS["limit"])
        return
    except ValueError:
        await message.answer(ERRORS["attachment"])
        return
    await state.clear()
    await message.answer("✅ تیکت شما ثبت شد. پاسخ پشتیبانی همین‌جا اطلاع داده می‌شود.")
    await _show_ticket(message, view)


@router.callback_query(F.data == "tk:list")
async def ticket_list(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    tickets = await asyncio.to_thread(bot_domain.tickets, customer)
    rows = [
        [
            button(
                f"#{item.number} — {CATEGORIES.get(item.category, '')} — {STATUS[item.status]}",
                callback_data=cb("tk", item.id),
            )
        ]
        for item in tickets
    ]
    text = "<b>تیکت‌های من</b>" if tickets else "هنوز تیکتی ثبت نکرده‌اید."
    if not tickets:
        rows.append([button("تیکت جدید", callback_data="tk:new", style="primary")])
    await edit_or_send(
        callback, text, keyboard(add_navigation(rows, Navigation(2, "menu:support")))
    )


def _ticket_id(data: str | None) -> UUID:
    return unpack_uuid((data or "").split(":", 1)[1])


@router.callback_query(F.data.startswith("tk:"))
async def ticket_detail(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        view = await asyncio.to_thread(bot_domain.ticket, customer, _ticket_id(callback.data))
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این تیکت در دسترس نیست.", show_alert=True)
        return
    await _show_ticket(callback, view)


@router.callback_query(F.data.startswith("tk-reply:"))
async def ticket_reply_start(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        ticket_id = _ticket_id(callback.data)
        view = await asyncio.to_thread(bot_domain.ticket, customer, ticket_id)
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این تیکت در دسترس نیست.", show_alert=True)
        return
    if view.ticket.status != "open":
        await callback.answer(ERRORS["closed"], show_alert=True)
        return
    await state.set_state(SupportInput.reply)
    await state.update_data(ticket_id=pack_uuid(ticket_id))
    await edit_or_send(
        callback,
        f"پیام خود برای تیکت #{view.ticket.number} را بفرستید (متن، تصویر یا PDF).",
        keyboard(add_navigation([], Navigation(3, cb("tk", ticket_id)))),
    )


@router.message(SupportInput.reply)
async def ticket_reply(
    message: Message,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    try:
        ticket_id = unpack_uuid(str(data.get("ticket_id", "")))
        body, attachment_id = await _payload(message, bot, bot_domain)
        view = await asyncio.to_thread(
            bot_domain.reply_ticket, customer, ticket_id, body, attachment_id, _source(message)
        )
    except AttachmentTooLarge:
        await message.answer(ERRORS["attachment"])
        return
    except LookupError as error:
        if str(error) == "empty":
            await message.answer(ERRORS["empty"])
            return
        await state.clear()
        await message.answer("این تیکت در دسترس نیست.")
        return
    except PermissionError:
        await state.clear()
        return
    except ValueError as error:
        if str(error) == "Ticket closed":
            await state.clear()
            await message.answer(ERRORS["closed"])
        else:
            await message.answer(ERRORS["attachment"])
        return
    await state.clear()
    await _show_ticket(message, view)


@router.callback_query(F.data.startswith("tk-close:"))
async def ticket_close_confirm(callback: CallbackQuery) -> None:
    try:
        ticket_id = _ticket_id(callback.data)
    except ValueError:
        await callback.answer("درخواست نامعتبر است.", show_alert=True)
        return
    rows = [[button("بله، تیکت بسته شود", callback_data=cb("tk-close-ok", ticket_id))]]
    await edit_or_send(
        callback,
        "آیا این تیکت بسته شود؟ تا ۷ روز بعد می‌توانید آن را دوباره باز کنید.",
        keyboard(add_navigation(rows, Navigation(3, cb("tk", ticket_id)))),
    )


@router.callback_query(F.data.startswith("tk-close-ok:"))
async def ticket_close(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        ticket_id = _ticket_id(callback.data)
        await asyncio.to_thread(bot_domain.close_ticket, customer, ticket_id)
        view = await asyncio.to_thread(bot_domain.ticket, customer, ticket_id)
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این تیکت در دسترس نیست.", show_alert=True)
        return
    await _show_ticket(callback, view)


@router.callback_query(F.data.startswith("tk-open:"))
async def ticket_reopen(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        ticket_id = _ticket_id(callback.data)
        await asyncio.to_thread(bot_domain.reopen_ticket, customer, ticket_id)
        view = await asyncio.to_thread(bot_domain.ticket, customer, ticket_id)
    except PermissionError:
        await callback.answer(ERRORS["limit"], show_alert=True)
        return
    except (ValueError, LookupError):
        await callback.answer("امکان بازگشایی این تیکت وجود ندارد.", show_alert=True)
        return
    await _show_ticket(callback, view)


@router.callback_query(F.data.startswith("tk-file:"))
async def ticket_file(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        payload = await asyncio.to_thread(
            bot_domain.customer_attachment, customer, _ticket_id(callback.data)
        )
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این پیوست در دسترس نیست.", show_alert=True)
        return
    await send_file(callback, payload.content, payload.content_type, payload.filename, "پیوست تیکت")
