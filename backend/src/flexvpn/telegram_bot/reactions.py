"""Issue #98: Telegram's own message reaction on five confirmed successes, nothing else.

`setMessageReaction` with `is_big=True` asks Telegram to play the big reaction animation; the
reaction then stays under the message. A bot sets at most one standard-emoji reaction per
message, so a later reaction on the same message replaces the earlier one (an order's status
message shows ❤ when the purchase is paid and 🎉 once the service is ready).

Reactions are cosmetic and best effort: they run only after the success is committed (ticket
stored, notice recorded as sent), are attempted once per event and message, are never retried,
and every Telegram refusal (bot-authored or deleted message, blocked bot, flood control,
timeout) is swallowed, so a reaction can never change, delay or mask the operation itself.
Which events react is decided by `notifications.SUCCESS_REACTIONS` (outbox notices) and by the
support router (the customer's own new-ticket message).
"""

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Hashable

logger = logging.getLogger(__name__)

# Bot API spelling (ReactionTypeEmoji): the heart has no U+FE0F variation selector.
HEART = "❤"
PARTY = "\U0001f389"
THUMBS_UP = "\U0001f44d"
ALLOWED = frozenset({HEART, PARTY, THUMBS_UP})
TIMEOUT_SECONDS = 5.0
_CAPACITY = 20_000


class _Attempted:
    """Bounded per-process memory of reaction attempts: a repeat never re-animates."""

    def __init__(self, capacity: int) -> None:
        self._capacity = capacity
        self._items: OrderedDict[Hashable, None] = OrderedDict()

    def claim(self, key: Hashable) -> bool:
        if key in self._items:
            return False
        self._items[key] = None
        while len(self._items) > self._capacity:
            self._items.popitem(last=False)
        return True

    def clear(self) -> None:
        self._items.clear()


_attempted = _Attempted(_CAPACITY)


def reset_state() -> None:
    """Forget attempted reactions (tests start clean)."""
    _attempted.clear()


def _outcome(error: Exception) -> tuple[str, bool]:
    """(short code, worth an info log). Only Telegram's own refusals are worth noting."""
    from aiogram.exceptions import (
        TelegramBadRequest,
        TelegramForbiddenError,
        TelegramNotFound,
        TelegramRetryAfter,
    )

    if isinstance(error, TelegramRetryAfter):
        return "flood", False
    if isinstance(error, TelegramForbiddenError):
        return "forbidden", False  # the customer blocked the bot
    if isinstance(error, TelegramBadRequest | TelegramNotFound):
        return "rejected", True  # e.g. message deleted, or reactions refused for this message
    if isinstance(error, TimeoutError):
        return "timeout", False
    return "unavailable", False


async def react(
    bot: object,
    chat_id: int,
    message_id: int,
    emoji: str,
    *,
    key: Hashable | None = None,
) -> bool:
    """Set `emoji` with the big animation on one message; True only if Telegram accepted it.

    `key` identifies the event (default: chat, message and emoji); a key already attempted in
    this process is skipped, so a double tap, redelivery or retry never animates twice.
    Never raises.
    """
    if emoji not in ALLOWED:
        logger.warning("Telegram reaction skipped: unsupported emoji")
        return False
    if not _attempted.claim(("reaction", chat_id, message_id, emoji) if key is None else key):
        return False
    try:
        from aiogram.types import ReactionTypeEmoji

        async with asyncio.timeout(TIMEOUT_SECONDS):
            await bot.set_message_reaction(  # type: ignore[attr-defined]
                chat_id=chat_id,
                message_id=message_id,
                reaction=[ReactionTypeEmoji(emoji=emoji)],
                is_big=True,
            )
    except Exception as error:  # noqa: BLE001 - cosmetic; the operation already succeeded
        code, notable = _outcome(error)
        if notable:
            # Telegram's short description (e.g. MESSAGE_ID_INVALID, REACTION_INVALID) only;
            # it never contains message text or tokens.
            description = str(getattr(error, "message", "") or "")[:120]
            logger.info("Telegram reaction skipped (%s): %s", code, description)
        else:
            logger.debug("Telegram reaction skipped (%s)", code)
        return False
    return True


def react_soon(
    bot: object,
    chat_id: int,
    message_id: int,
    emoji: str,
    *,
    key: Hashable | None = None,
) -> None:
    """`react` in the background, so the visible reply is never delayed by it."""
    from flexvpn.telegram_bot.ui import background

    background(react(bot, chat_id, message_id, emoji, key=key))
