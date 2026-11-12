"""Customer support: configured contact plus native tickets with private attachments."""

import asyncio
from uuid import UUID

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.support import CATEGORIES, MAX_ATTACHMENT_BYTES, TicketView
from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.callbacks import callback as cb
from flexvpn.telegram_bot.callbacks import pack_uuid, unpack_uuid
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.formatting import jalali
from flexvpn.telegram_bot.navigation import Navigation
from flexvpn.telegram_bot.reactions import THUMBS_UP, react_soon
from flexvpn.telegram_bot.ui import (
    AttachmentTooLarge,
    add_navigation,
    answer,
    button,
    edit_or_send,
    incoming_attachment,
    keyboard,
    send_file,
)
from flexvpn.telegram_bot.ui import reply as routine

router = Router(name="support")

STATUS = {"open": "باز", "closed": "بسته"}
AWAITING = {"admin": "در انتظار پاسخ پشتیبانی", "customer": "پاسخ داده شد"}
ERRORS = {
    "attachment": "فقط تصویر (JPG، PNG، WEBP) یا فایل PDF تا 10 مگابایت پذیرفته می‌شود.",
    "limit": "حداکثر 3 تیکت باز می‌توانید داشته باشید. ابتدا یکی از تیکت‌ها را ببندید.",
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
    status = STATUS[ticket.status] + (
        f" — {AWAITING[ticket.awaiting]}" if ticket.status == "open" else ""
    )
    content = p.screen(
        p.Title(
            "support", f"تیکت {p.ltr(f'#{ticket.number}')} — {CATEGORIES.get(ticket.category, '')}"
        ),
        p.fields(p.Field("وضعیت", status, "success" if ticket.status == "open" else "info")),
    )
    # Newest messages are what the customer came for; older ones are kept within the limit.
    budget = 3000
    for item in reversed(view.messages):
        body = item.body[:600] if item.body else ""
        budget -= len(body) + 80
        if budget < 0:
            break
        who = "پشتیبانی" if item.author == "admin" else "شما"
        header = (p.Bold(who), " · ", jalali(item.created_at), " 📎" if item.has_attachment else "")
        content.blocks.insert(2, p.quote(header, *body.splitlines()))
    return content.html()


def ticket_markup(view: TicketView) -> InlineKeyboardMarkup:
    ticket = view.ticket
    rows = []
    if ticket.status == "open":
        rows.append(
            [
                button(
                    "ارسال پیام",
                    callback_data=cb("tk-reply", ticket.id),
                    style="primary",
                    icon="edit",
                ),
                button("بستن تیکت", callback_data=cb("tk-close", ticket.id), icon="success"),
            ]
        )
    elif view.can_reopen:
        rows.append(
            [
                button(
                    "بازگشایی تیکت",
                    callback_data=cb("tk-open", ticket.id),
                    style="primary",
                    icon="renew",
                )
            ]
        )
    attachments = [item for item in view.messages if item.has_attachment]
    rows.extend(
        [button(f"پیوست {index}", callback_data=cb("tk-file", item.id), icon="download")]
        for index, item in enumerate(attachments[-3:], start=1)
    )
    rows.append([button("بروزرسانی", callback_data=cb("tk", ticket.id), icon="renew")])
    return keyboard(add_navigation(rows, Navigation(2, "tk:list")))


@router.callback_query(F.data == "menu:support")
async def support_home(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    config = await asyncio.to_thread(bot_domain.support, customer)
    rows = [
        [button("تیکت جدید", callback_data="tk:new", style="primary", icon="edit")],
        [button("تیکت‌های من", callback_data="tk:list", icon="history")],
    ]
    if config.contact_url:
        rows.append([button(config.label, url=str(config.contact_url), icon="support")])
    text = p.screen(
        p.Title("support", "پشتیبانی"),
        p.line("سؤال یا مشکل خود را با ثبت تیکت مطرح کنید."),
        p.quote(*config.message.splitlines()) if config.message else None,
    ).html()
    await edit_or_send(callback, text, keyboard(add_navigation(rows, Navigation(1, "nav:home"))))


@router.callback_query(F.data == "tk:new")
async def new_ticket(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    rows = [
        [button(title, callback_data=f"tk-cat:{key}", style="primary")]
        for key, title in CATEGORIES.items()
    ]
    await edit_or_send(
        callback,
        p.screen(p.Title("edit", "تیکت جدید"), p.line("موضوع تیکت را انتخاب کنید.")).html(),
        keyboard(add_navigation(rows, Navigation(2, "menu:support"))),
    )


@router.callback_query(F.data.startswith("tk-cat:"))
async def ticket_category(callback: CallbackQuery, state: FSMContext) -> None:
    category = (callback.data or "").split(":", 1)[1]
    if category not in CATEGORIES:
        await answer(callback, "این گزینه معتبر نیست.", show_alert=True)
        return
    await state.set_state(SupportInput.new_ticket)
    # Payment context comes only from a verified Mini App handoff, never from this menu.
    await state.update_data(ticket_category=category, payment_attempt=None)
    await edit_or_send(
        callback,
        p.screen(
            p.Title("support", CATEGORIES[category]),
            p.line("پیام خود را بنویسید."),
            p.note("می‌توانید یک تصویر یا فایل PDF هم همراه توضیح بفرستید."),
        ).html(),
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


def _typed_markup() -> InlineKeyboardMarkup:
    """Under a reply to typed support input: always a way back (P5-X11)."""
    return keyboard(add_navigation([], Navigation(2, "menu:support")))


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
        await routine(message, ERRORS["attachment"], reply_markup=_typed_markup())
        return
    except LookupError:
        await routine(message, ERRORS["empty"], reply_markup=_typed_markup())
        return
    except PermissionError:
        await state.clear()
        await routine(message, ERRORS["limit"], reply_markup=_typed_markup())
        return
    except ValueError:
        await routine(message, ERRORS["attachment"], reply_markup=_typed_markup())
        return
    await state.clear()
    # Issue #98: 👍 on the customer's own message once the ticket is stored (in the background;
    # a refusal never affects the ticket). Same message, same reaction: attempted once.
    react_soon(bot, message.chat.id, message.message_id, THUMBS_UP)
    await message.answer(
        f"{p.icon('success')} تیکت شما ثبت شد. پاسخ پشتیبانی همین‌جا اطلاع داده می‌شود."
    )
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
                style="primary" if item.status == "open" else None,
            )
        ]
        for item in tickets
    ]
    text = p.screen(
        p.Title("history", "تیکت‌های من"),
        p.line("یک تیکت را انتخاب کنید.") if tickets else p.line("هنوز تیکتی ثبت نکرده‌اید."),
    ).html()
    if not tickets:
        rows.append([button("تیکت جدید", callback_data="tk:new", style="primary", icon="edit")])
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
        await answer(callback, "این تیکت در دسترس نیست.", show_alert=True)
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
        await answer(callback, "این تیکت در دسترس نیست.", show_alert=True)
        return
    if view.ticket.status != "open":
        await answer(callback, ERRORS["closed"], show_alert=True)
        return
    await state.set_state(SupportInput.reply)
    await state.update_data(ticket_id=pack_uuid(ticket_id))
    await edit_or_send(
        callback,
        p.screen(
            p.Title("edit", f"پاسخ به تیکت {p.ltr(f'#{view.ticket.number}')}"),
            p.line("پیام خود را بفرستید (متن، تصویر یا PDF)."),
        ).html(),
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
        await message.answer(ERRORS["attachment"], reply_markup=_typed_markup())
        return
    except LookupError as error:
        if str(error) == "empty":
            await message.answer(ERRORS["empty"], reply_markup=_typed_markup())
            return
        await state.clear()
        await message.answer("این تیکت در دسترس نیست.", reply_markup=_typed_markup())
        return
    except PermissionError:
        await state.clear()
        await message.answer("این تیکت در دسترس نیست.", reply_markup=_typed_markup())
        return
    except ValueError as error:
        if str(error) == "Ticket closed":
            await state.clear()
            await message.answer(ERRORS["closed"], reply_markup=_typed_markup())
        else:
            await message.answer(ERRORS["attachment"], reply_markup=_typed_markup())
        return
    await state.clear()
    await _show_ticket(message, view)


@router.callback_query(F.data.startswith("tk-close:"))
async def ticket_close_confirm(callback: CallbackQuery) -> None:
    try:
        ticket_id = _ticket_id(callback.data)
    except ValueError:
        await answer(callback, "درخواست نامعتبر است.", show_alert=True)
        return
    rows = [
        [
            button(
                "بله، تیکت بسته شود",
                callback_data=cb("tk-close-ok", ticket_id),
                style="success",
                icon="success",
            )
        ]
    ]
    await edit_or_send(
        callback,
        p.screen(
            p.Title("support", "بستن تیکت"),
            p.line("آیا این تیکت بسته شود؟"),
            p.note("تا 7 روز بعد می‌توانید آن را دوباره باز کنید."),
        ).html(),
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
        await answer(callback, "این تیکت در دسترس نیست.", show_alert=True)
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
        await answer(callback, ERRORS["limit"], show_alert=True)
        return
    except (ValueError, LookupError):
        await answer(callback, "امکان بازگشایی این تیکت وجود ندارد.", show_alert=True)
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
        await answer(callback, "این پیوست در دسترس نیست.", show_alert=True)
        return
    await send_file(callback, payload.content, payload.content_type, payload.filename, "پیوست تیکت")
