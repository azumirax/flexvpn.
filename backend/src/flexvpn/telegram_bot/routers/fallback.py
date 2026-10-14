"""Safe replies for stale buttons, free text and unexpected handler failures."""

import logging

from aiogram import Router
from aiogram.types import CallbackQuery, ErrorEvent, Message

from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.ui import answer, button, keyboard

router = Router(name="fallback")
logger = logging.getLogger(__name__)


@router.callback_query()
async def stale_callback(callback: CallbackQuery) -> None:
    await answer(callback, "این گزینه دیگر معتبر نیست؛ از منوی اصلی ادامه دهید.", show_alert=True)


@router.message()
async def unexpected_message(message: Message) -> None:
    await message.answer(
        f"{p.icon('info')} برای ادامه از دکمه‌های ربات استفاده کنید.",
        reply_markup=keyboard(
            [[button("منوی اصلی", callback_data="nav:home", style="primary", icon="home")]]
        ),
    )


async def unexpected_error(event: ErrorEvent) -> bool:
    logger.error(
        "Telegram update %s failed: %s",
        event.update.update_id,
        type(event.exception).__name__,
        exc_info=event.exception,
    )
    callback = event.update.callback_query
    if callback is not None:
        try:
            # No-op if the handler already answered this callback (exactly once).
            await answer(callback, "خطای موقتی رخ داد؛ کمی بعد دوباره تلاش کنید.", show_alert=True)
        except Exception:  # noqa: BLE001 - the original failure is already logged
            logger.warning("Could not answer failed callback %s", callback.id)
    return True
