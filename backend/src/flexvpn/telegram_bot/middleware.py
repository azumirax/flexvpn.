"""Trusted polling-ingress identity middleware."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.fsm.context import FSMContext
from aiogram.types import Chat, TelegramObject, User
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_user, require_customer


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

        def link() -> VerifiedCustomerPrincipal:
            with Session(self.engine) as session, session.begin():
                identity = link_telegram_user(session, telegram_user)
                principal = VerifiedCustomerPrincipal(identity.user_id)
                require_customer(session, principal)
                return principal

        try:
            data["customer"] = await asyncio.to_thread(link)
        except PermissionError:
            return None
        return await handler(event, data)


# Callbacks that continue an active text-input flow; any other button leaves the flow so a
# later free-text message is never consumed by a stale prompt.
FLOW_CALLBACKS = {
    "GiftPurchase": ("gift:", "gift-cat:", "gift-plan:", "gift-buy:"),
    "RenameService": ("label-ok:",),
    "EmojiInput": (),
    "SupportInput": (),
    "AdminInput": ("adm-bco:",),
    "LateReceipt": (),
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
