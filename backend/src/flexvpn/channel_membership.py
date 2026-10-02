"""Telegram adapter for the persisted multi-channel access policy; no UI or live polling."""

import asyncio

from aiogram import Bot
from aiogram.types import ChatMemberRestricted
from sqlalchemy.engine import Engine

from flexvpn.customer_controls import verify_membership
from flexvpn.identity import VerifiedCustomerPrincipal


async def verify_telegram_membership(
    engine: Engine, actor: VerifiedCustomerPrincipal, bot: Bot
) -> bool:
    """Use authenticated bot ingress on entry/recheck/purchase/renewal checkpoints.

    Database transactions run in a worker thread; the configured Bot remains on its
    owning event loop. The policy closes the read transaction before each API call.
    Errors/timeouts fail closed through the existing durable operational intent.
    """
    loop = asyncio.get_running_loop()

    async def member(chat_id: int, user_id: int) -> bool:
        result = await bot.get_chat_member(chat_id=chat_id, user_id=user_id, request_timeout=10)
        if isinstance(result, ChatMemberRestricted):
            return result.is_member
        return result.status in {"member", "administrator", "creator"}

    def check(chat_id: int, user_id: int) -> bool:
        future = asyncio.run_coroutine_threadsafe(member(chat_id, user_id), loop)
        try:
            return future.result(timeout=15)
        except BaseException:
            future.cancel()
            raise

    return await asyncio.to_thread(verify_membership, engine, actor, check)
