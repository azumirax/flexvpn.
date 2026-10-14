"""Trusted /start onboarding, membership gate and home navigation."""

import asyncio

from aiogram import Bot, F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.routers.common import ensure_current_membership, show_dashboard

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
    from flexvpn.telegram_bot.ui import add_navigation, keyboard, safe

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
    context = f"\nموضوع: <b>{safe(title)}</b>" if attempt_id else ""
    await message.answer(
        "<b>🎧 پشتیبانی پرداخت</b>"
        f"{context}\n"
        "مشکل پرداخت را بنویسید. می‌توانید تصویر رسید یا فایل PDF را هم همراه توضیح بفرستید.",
        reply_markup=keyboard(add_navigation([], Navigation(1, "nav:home"))),
    )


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


@router.callback_query(F.data == "membership:recheck")
async def membership_recheck(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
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
