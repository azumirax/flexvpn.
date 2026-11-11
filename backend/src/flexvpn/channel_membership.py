"""Telegram adapter for the persisted multi-channel access policy; no UI or live polling."""

import asyncio
from typing import Literal

from aiogram import Bot
from aiogram.types import ChatMemberRestricted
from sqlalchemy.engine import Engine

from flexvpn.customer_controls import MembershipPlan, plan_membership, record_membership
from flexvpn.identity import VerifiedCustomerPrincipal

MembershipState = Literal["member", "not_member", "unavailable"]


async def verify_telegram_membership(
    engine: Engine, actor: VerifiedCustomerPrincipal, bot: Bot, *, fresh: bool = True
) -> bool:
    return await check_telegram_membership(engine, actor, bot, fresh=fresh) == "member"


async def check_telegram_membership(
    engine: Engine, actor: VerifiedCustomerPrincipal, bot: Bot, *, fresh: bool = True
) -> MembershipState:
    """Use authenticated bot ingress on entry/recheck/purchase/renewal checkpoints.

    Database work runs in worker threads with no transaction open across the Telegram
    requests, which are awaited on the bot's own event loop so no thread waits on the
    network. Errors/timeouts fail closed through the existing durable operational intent.
    With `fresh=False` a still-valid verified check is reused (never an unverified one).
    "unavailable" (Telegram error/timeout) is still recorded as unverified, but callers can say
    "try again" instead of "join the channel" (Issue #95).
    """
    plan = await asyncio.to_thread(plan_membership, engine, actor, reuse=not fresh)
    if not isinstance(plan, MembershipPlan):
        return "member" if plan else "not_member"

    async def member(chat_id: int) -> bool:
        result = await bot.get_chat_member(
            chat_id=chat_id, user_id=plan.telegram_id, request_timeout=10
        )
        if isinstance(result, ChatMemberRestricted):
            return result.is_member
        return result.status in {"member", "administrator", "creator"}

    failed = False
    try:
        verified = True
        for chat_id in plan.chat_ids:
            async with asyncio.timeout(15):
                if await member(chat_id) is not True:
                    verified = False
                    break
    except Exception:
        verified, failed = False, True
    recorded = await asyncio.to_thread(
        record_membership, engine, actor, plan, verified=verified, failed=failed
    )
    if recorded:
        return "member"
    return "unavailable" if failed else "not_member"
