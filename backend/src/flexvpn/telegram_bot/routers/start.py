"""Trusted /start onboarding, membership gate and home navigation."""

import asyncio
import logging

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.fsm import group_of
from flexvpn.telegram_bot.routers.common import (
    MEMBERSHIP_PENDING,
    ensure_current_membership,
    show_dashboard,
)
from flexvpn.telegram_bot.ui import (
    button,
    discard_input,
    edit_or_send,
    keyboard,
)

router = Router(name="start")
logger = logging.getLogger(__name__)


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
    presentation: p.Presentation | None = None,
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
    await show_dashboard(message, bot_domain, customer, first=first, presentation=presentation)
    # The processed /start is a transient input: the chat keeps only the Home screen.
    discard_input(message)


@router.callback_query(F.data == "membership:recheck")
async def membership_recheck(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
) -> None:
    if not await ensure_current_membership(
        callback, bot, bot_domain, customer, alert=MEMBERSHIP_PENDING
    ):
        return
    first = await asyncio.to_thread(bot_domain.onboarding, customer, None)
    await show_dashboard(callback, bot_domain, customer, first=first, presentation=presentation)


@router.callback_query(F.data == "nav:home")
async def home(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    await show_dashboard(callback, bot_domain, customer, presentation=presentation)


@router.callback_query(F.data == "maintenance:recheck")
async def maintenance_recheck(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
) -> None:
    # Reached only when the maintenance middleware lets the customer through again.
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    await show_dashboard(callback, bot_domain, customer, presentation=presentation)


# Universal exit from any typed-input step (P5-X11). Registered in the first router, so a
# waiting prompt can never consume these as its answer.
CANCEL_WORDS = frozenset({"لغو", "انصراف", "cancel"})
ADMIN_HOMES = {"AdminQuick": "admin:menu", "EmojiInput": "emoji:menu"}


def exit_markup(group: str | None) -> InlineKeyboardMarkup:
    rows = []
    if group in ADMIN_HOMES:
        rows.append([button("منوی مدیریت", callback_data=ADMIN_HOMES[group], icon="admin")])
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
