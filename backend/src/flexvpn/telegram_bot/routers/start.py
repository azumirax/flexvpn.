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
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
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
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    await show_dashboard(callback, bot_domain, customer)
