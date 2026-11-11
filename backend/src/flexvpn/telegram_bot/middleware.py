"""Trusted polling-ingress identity middleware."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, cast

from aiogram import BaseMiddleware
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Chat, Message, TelegramObject, User
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.bot_content import customer_bot_availability
from flexvpn.identity import (
    VerifiedCustomerPrincipal,
    current_customer,
    link_telegram_user,
    require_customer,
)


class TrustedIdentityMiddleware(BaseMiddleware):
    def __init__(self, engine: Engine):
        self.engine = engine

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        telegram_user = data.get("event_from_user")
        chat = data.get("event_chat")
        if (
            not isinstance(telegram_user, User)
            or telegram_user.is_bot
            or not isinstance(chat, Chat)
            or chat.type != "private"
        ):
            return None

        def link() -> tuple[VerifiedCustomerPrincipal, tuple[bool, str]]:
            # Ordinary updates from known users are one lock-free read; only new users,
            # username changes and periodic re-observation take the identity locks.
            with Session(self.engine) as session:
                principal = current_customer(
                    session, telegram_id=telegram_user.id, username=telegram_user.username
                )
                if principal is not None:
                    return principal, customer_bot_availability(session, principal.user_id)
            with Session(self.engine) as session, session.begin():
                identity = link_telegram_user(session, telegram_user)
                principal = VerifiedCustomerPrincipal(identity.user_id)
                require_customer(session, principal)
                return principal, customer_bot_availability(session, principal.user_id)

        try:
            data["customer"], data["bot_availability"] = await asyncio.to_thread(link)
        except PermissionError:
            return None
        return await handler(event, data)


# Callbacks that continue an active text-input flow; any other button leaves the flow so a
# later free-text message is never consumed by a stale prompt.
FLOW_CALLBACKS = {
    "GiftPurchase": ("gift:", "gift-cat:", "gift-plan:", "gift-buy:"),
    # P5-X01: without this entry the selecting step was cleared before its own handlers ran.
    "GiftRenewal": ("giftcode:plans", "giftcode-plan:", "giftcode-buy:"),
    "RenameService": ("label-ok:",),
    "EmojiInput": (),
    "SupportInput": (),
    "AdminInput": ("adm-bco:",),
    "LateReceipt": (),
    # Wallet top-up amount and transfer steps continue only through their own buttons.
    "WalletInput": ("tu-amt:", "tu-ok:", "tr-ok:"),
    # Admin quick-panel drafts survive only their own step buttons and the confirm button.
    "AdminQuick": (
        "qrs:",
        "qps:",
        "qpb:",
        "qfw:",
        "qfy:",
        "qfk:",
        "qfg:",
        "qx:",
        "qa:find:free",
        # Issue #95: «انصراف» of the one-tap rejection reason must see its own draft.
        "qkc:",
    ),
}


class NavigationStateMiddleware(BaseMiddleware):
    """Leave conversational input modes when a callback exits their flow."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        callback_data = getattr(event, "data", None)
        state = data.get("state")
        if isinstance(state, FSMContext) and isinstance(callback_data, str):
            current = await state.get_state()
            if current is not None:
                group = current.split(":", 1)[0]
                if not callback_data.startswith(FLOW_CALLBACKS.get(group, ())):
                    await state.clear()
        return await handler(event, data)


# During maintenance ordinary customers keep support and existing-payment status continuity.
MAINTENANCE_CALLBACKS = (
    "menu:support",
    "tk",
    "pay-status:",
    "pay-late:",
    "menu:history",
    "oh:",
    "oh-o:",
    "oh-t:",
    "oh-p:",
    "oh-s:",
)
MAINTENANCE_STATES = ("SupportInput", "LateReceipt")


class MaintenanceMiddleware(BaseMiddleware):
    """Global customer-bot availability switch; admins and continuity flows pass through."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        customer = data.get("customer")
        domain = data.get("bot_domain")
        if customer is None or domain is None:
            return await handler(event, data)
        # Read by the identity middleware in the same session; recomputed only if absent.
        availability = data.get("bot_availability")
        if availability is None:
            availability = await asyncio.to_thread(domain.bot_available, customer)
        available, message = cast(tuple[bool, str], availability)
        if available:
            return await handler(event, data)
        callback_data = getattr(event, "data", None)
        if isinstance(callback_data, str) and callback_data.startswith(MAINTENANCE_CALLBACKS):
            return await handler(event, data)
        state = data.get("state")
        if isinstance(event, Message) and isinstance(state, FSMContext):
            current = await state.get_state()
            if current is not None and current.split(":", 1)[0] in MAINTENANCE_STATES:
                return await handler(event, data)
        if isinstance(event, Message | CallbackQuery):
            from flexvpn.telegram_bot.routers.common import show_maintenance

            await show_maintenance(event, message)
        return None
