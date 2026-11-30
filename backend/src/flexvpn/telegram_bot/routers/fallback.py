"""Safe replies for stale buttons, free text and unexpected handler failures."""

import logging

from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, ErrorEvent, InlineKeyboardMarkup, Message

from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.ui import answer, button, keyboard
from flexvpn.telegram_bot.ui import reply as routine

router = Router(name="fallback")
logger = logging.getLogger(__name__)


EXIT_CALLBACKS = frozenset({"nav:home", "admin:menu"})
TEMPORARY_ERROR = "خطای موقتی رخ داد؛ کمی بعد دوباره تلاش کنید."


@router.callback_query()
async def stale_callback(callback: CallbackQuery) -> None:
    await answer(callback, "این گزینه دیگر معتبر نیست؛ از منوی اصلی ادامه دهید.", show_alert=True)
    # Issue #95: a stale keyboard without a way home gets one; its other buttons stay.
    message = getattr(callback, "message", None)
    if not isinstance(message, Message):
        return
    rows = list(message.reply_markup.inline_keyboard) if message.reply_markup else []
    if any(item.callback_data in EXIT_CALLBACKS for row in rows for item in row):
        return
    home = button("منوی اصلی", callback_data="nav:home", style="primary", icon="home")
    try:
        await message.edit_reply_markup(reply_markup=keyboard([*rows, [home]]))
    except TelegramAPIError:
        logger.info("Could not add a home button to stale message %s", message.message_id)


def home_markup() -> InlineKeyboardMarkup:
    return keyboard([[button("منوی اصلی", callback_data="nav:home", style="primary", icon="home")]])


@router.message()
async def unexpected_message(message: Message) -> None:
    # Also reached by the answer to a prompt whose step expired or was lost in a restart: the
    # text is not acted on, and the customer is told how to continue (P5-X04).
    await routine(
        message,
        f"{p.icon('info')} برای ادامه از دکمه‌های ربات استفاده کنید.\n"
        "اگر پاسخ مرحله‌ای را فرستادید، آن مرحله منقضی شده است؛ از منو دوباره شروع کنید.",
        reply_markup=home_markup(),
    )


async def unexpected_error(event: ErrorEvent) -> bool:
    from flexvpn.telegram_bot.routers.common import MembershipGated

    if isinstance(event.exception, MembershipGated):
        return True  # the channel gate or its retry notice is already shown (Issue #95)
    logger.error(
        "Telegram update %s failed: %s",
        event.update.update_id,
        type(event.exception).__name__,
        exc_info=event.exception,
    )
    callback = event.update.callback_query
    message = getattr(event.update, "message", None)
    if callback is not None:
        shown = False
        try:
            # No-op if the handler already answered this callback (exactly once).
            shown = await answer(callback, TEMPORARY_ERROR, show_alert=True)
        except Exception:  # noqa: BLE001 - the original failure is already logged
            logger.warning("Could not answer failed callback %s", callback.id)
        # A callback answered before the failure, or too old to answer (a queued or
        # redelivered update), shows no alert: say it in the chat, so a purchase, renewal or
        # payment tap never ends silently.
        if not shown and isinstance(getattr(callback, "message", None), Message):
            message = callback.message
    if message is not None:
        try:
            await routine(
                message,
                f"{p.icon('warning')} {TEMPORARY_ERROR}",
                reply_markup=home_markup(),
            )
        except Exception:  # noqa: BLE001 - the original failure is already logged
            logger.warning("Could not answer failed message update %s", event.update.update_id)
    return True
