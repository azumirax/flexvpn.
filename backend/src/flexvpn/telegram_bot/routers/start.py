"""Trusted /start onboarding, membership gate and home navigation."""

import asyncio

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.fsm import group_of
from flexvpn.telegram_bot.preferences import modes
from flexvpn.telegram_bot.routers.common import (
    MEMBERSHIP_PENDING,
    ensure_current_membership,
    show_dashboard,
)
from flexvpn.telegram_bot.ui import button, discard_input, edit_or_send, keyboard, send_rich

router = Router(name="start")


def _support_token(message: Message) -> str | None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].startswith("pay_"):
        return None
    return parts[1][4:]


async def _payment_support(
    message: Message,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext | None,
    token: str,
) -> None:
    """Open a payment ticket from the Mini App's opaque reference, never from raw IDs."""
    from flexvpn.telegram_bot.callbacks import pack_uuid
    from flexvpn.telegram_bot.navigation import Navigation
    from flexvpn.telegram_bot.routers.support import SupportInput
    from flexvpn.telegram_bot.ui import add_navigation

    try:
        attempt_id, title = await asyncio.to_thread(bot_domain.payment_support, customer, token)
    except (LookupError, ValueError, PermissionError):
        attempt_id = None
    if state is not None:
        await state.set_state(SupportInput.new_ticket)
        await state.update_data(
            ticket_category="payment",
            payment_attempt=pack_uuid(attempt_id) if attempt_id else None,
        )
    text = p.screen(
        p.Title("support", "پشتیبانی پرداخت"),
        p.fields(p.Field("موضوع", title, "receipt")) if attempt_id else None,
        p.line("مشکل پرداخت را بنویسید."),
        p.note("می‌توانید تصویر رسید یا فایل PDF را هم همراه توضیح بفرستید."),
    ).html()
    await edit_or_send(message, text, keyboard(add_navigation([], Navigation(1, "nav:home"))))


def _referral_token(message: Message) -> str | None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].startswith("ref_"):
        return None
    token = parts[1][4:]
    return token if 1 <= len(token) <= 64 else None


@router.message(CommandStart())
async def command_start(
    message: Message,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext | None = None,
) -> None:
    if state is not None:
        # A restart of the conversation must not leave a stale text prompt consuming input.
        await state.clear()
    support_token = _support_token(message)
    if support_token is not None:
        await _payment_support(message, customer, bot_domain, state, support_token)
        return
    token = _referral_token(message)
    if token:
        # Attribute before the channel gate so a first visitor's invitation is not lost.
        try:
            await asyncio.to_thread(bot_domain.attribute_referral, customer, token)
        except ValueError:
            pass
    if not await ensure_current_membership(message, bot, bot_domain, customer):
        return
    first = await asyncio.to_thread(bot_domain.onboarding, customer, None)
    await show_dashboard(message, bot_domain, customer, first=first)
    # The processed /start is a transient input: the chat keeps only the Home screen.
    discard_input(message)


@router.callback_query(F.data == "membership:recheck")
async def membership_recheck(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(
        callback, bot, bot_domain, customer, alert=MEMBERSHIP_PENDING
    ):
        return
    first = await asyncio.to_thread(bot_domain.onboarding, customer, None)
    await show_dashboard(callback, bot_domain, customer, first=first)


@router.callback_query(F.data == "nav:home")
async def home(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    await show_dashboard(callback, bot_domain, customer)


@router.callback_query(F.data == "maintenance:recheck")
async def maintenance_recheck(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    # Reached only when the maintenance middleware lets the customer through again.
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    await show_dashboard(callback, bot_domain, customer)


# Presentation mode (U11): classic HTML is everyone's default; Rich Messages are opt-in.
# Both commands are plain messages, so /classic works even if a Rich screen never displays.

RICH_DEMO = p.screen(
    p.Title("star", "نمایش پیشرفته فعال شد"),
    p.line(
        "صفحه‌های حساب، کیف پول، سرویس‌ها، زیرمجموعه‌ها و آموزش‌ها از این پس با قالب "
        "پیشرفتهٔ تلگرام نمایش داده می‌شوند. خرید و پرداخت همیشه با قالب عادی می‌ماند."
    ),
    p.fields(
        p.Field("حالت فعلی", "پیشرفته (Rich)", "settings"),
        p.Field("بازگشت به حالت عادی", "/classic", "back"),
    ),
    p.note(
        "اگر این پیام را درست نمی‌بینید، نسخهٔ تلگرام شما از این قابلیت پشتیبانی نمی‌کند؛ "
        "/classic را بفرستید."
    ),
)


def _home_markup() -> InlineKeyboardMarkup:
    return keyboard([[button("منوی اصلی", callback_data="nav:home", style="primary", icon="home")]])


@router.message(Command("rich"))
async def rich_on(
    message: Message, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    telegram_id = message.from_user.id if message.from_user else message.chat.id
    await modes.set(bot_domain.engine, customer.user_id, telegram_id, True)
    if await send_rich(message, RICH_DEMO, _home_markup()) is not None:
        return
    # Telegram rejected Rich for this chat: stay classic rather than promise a broken mode.
    await modes.set(bot_domain.engine, customer.user_id, telegram_id, False)
    await edit_or_send(
        message,
        p.screen(
            p.Title("warning", "نمایش پیشرفته در دسترس نیست"),
            p.line("تلگرام این قالب را برای گفت‌وگوی شما نپذیرفت؛ حالت عادی فعال ماند."),
        ).html(),
        _home_markup(),
    )


@router.message(Command("classic"))
async def rich_off(
    message: Message, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    telegram_id = message.from_user.id if message.from_user else message.chat.id
    await modes.set(bot_domain.engine, customer.user_id, telegram_id, False)
    await edit_or_send(
        message,
        p.screen(
            p.Title("success", "نمایش عادی فعال شد"),
            p.line("همهٔ صفحه‌ها با قالب عادی تلگرام نمایش داده می‌شوند."),
            p.note("برای امتحان نمایش پیشرفته /rich را بفرستید."),
        ).html(),
        _home_markup(),
    )


# Universal exit from any typed-input step (P5-X11). Registered in the first router, so a
# waiting prompt can never consume these as its answer.
CANCEL_WORDS = frozenset({"لغو", "انصراف", "cancel"})
ADMIN_HOMES = {"AdminQuick": "admin:menu", "AdminInput": "admin:menu", "EmojiInput": "emoji:menu"}


def exit_markup(group: str | None) -> InlineKeyboardMarkup:
    rows = []
    if group in ADMIN_HOMES:
        rows.append([button("پنل مدیریت", callback_data=ADMIN_HOMES[group], icon="admin")])
    rows.append([button("منوی اصلی", callback_data="nav:home", style="primary", icon="home")])
    return keyboard(rows)


async def _leave_flow(message: Message, state: FSMContext | None, done: str) -> None:
    group = group_of(await state.get_state()) if state is not None else None
    if state is not None:
        await state.clear()
    text = done if group else "کاری در جریان نیست."
    await edit_or_send(message, p.screen(p.Title("info", text)).html(), exit_markup(group))


def _is_cancel_word(text: str) -> bool:
    return text.strip().casefold() in CANCEL_WORDS


@router.message(Command("cancel"))
async def command_cancel(message: Message, state: FSMContext | None = None) -> None:
    await _leave_flow(message, state, "عملیات لغو شد.")
    discard_input(message)


@router.message(~StateFilter(None), F.text.func(_is_cancel_word))
async def typed_cancel(message: Message, state: FSMContext | None = None) -> None:
    await _leave_flow(message, state, "عملیات لغو شد.")
    discard_input(message)


@router.message(~StateFilter(None), F.text.startswith("/"))
async def other_command_in_flow(message: Message, state: FSMContext | None = None) -> None:
    """Another command ends the waiting step instead of being taken as its answer."""
    await _leave_flow(message, state, "مرحلهٔ قبلی بسته شد؛ از منو ادامه دهید.")
