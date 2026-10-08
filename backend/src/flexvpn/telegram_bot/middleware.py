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


class NavigationStateMiddleware(BaseMiddleware):
    """Leave conversational input modes when centralized navigation exits a flow."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        callback_data = getattr(event, "data", None)
        state = data.get("state")
        if isinstance(state, FSMContext) and isinstance(callback_data, str):
            if (
                callback_data == "nav:home"
                or callback_data.startswith("menu:")
                or callback_data.startswith("svc:")
                or callback_data.startswith("emoji:key:")
            ):
                await state.clear()
        return await handler(event, data)
