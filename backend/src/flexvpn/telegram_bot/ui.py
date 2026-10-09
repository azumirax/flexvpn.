"""Small aiogram UI helpers with safe capability fallbacks."""

from html import escape

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Message,
    WebAppInfo,
)

from flexvpn.telegram_bot.navigation import Navigation, labels


def _message_unchanged(error: TelegramBadRequest) -> bool:
    return "message is not modified" in str(error).casefold()


def button(
    text: str,
    *,
    callback_data: str | None = None,
    url: str | None = None,
    web_app_url: str | None = None,
    custom_emoji_id: str | None = None,
    style: str | None = None,
    copy_value: str | None = None,
) -> InlineKeyboardButton:
    payload: dict[str, object] = {"text": text}
    if copy_value is not None and "copy_text" in InlineKeyboardButton.model_fields:
        payload["copy_text"] = {"text": copy_value}
    elif callback_data is not None:
        if len(callback_data.encode("utf-8")) > 64:
            raise ValueError("Telegram callback data exceeds 64 bytes")
        payload["callback_data"] = callback_data
    elif web_app_url is not None:
        payload["web_app"] = WebAppInfo(url=web_app_url)
    elif url is not None:
        payload["url"] = url
    else:
        raise ValueError("Button action required")
    fields = InlineKeyboardButton.model_fields
    if custom_emoji_id and "icon_custom_emoji_id" in fields:
        payload["icon_custom_emoji_id"] = custom_emoji_id
    if style and "style" in fields:
        payload["style"] = style
    return InlineKeyboardButton.model_validate(payload)


def keyboard(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[row for row in rows if row])


def add_navigation(
    rows: list[list[InlineKeyboardButton]], navigation: Navigation
) -> list[list[InlineKeyboardButton]]:
    items = labels(navigation)
    if items:
        rows.append([button(label, callback_data=callback) for label, callback in items])
    return rows


async def edit_or_send(
    event: Message | CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup,
) -> Message | bool | None:
    if isinstance(event, CallbackQuery):
        await event.answer()
        if isinstance(event.message, Message):
            try:
                if event.message.photo:
                    return await event.message.edit_caption(
                        caption=text, reply_markup=reply_markup, show_caption_above_media=True
                    )
                return await event.message.edit_text(text, reply_markup=reply_markup)
            except TelegramBadRequest as error:
                if _message_unchanged(error):
                    return event.message
                return await event.message.answer(text, reply_markup=reply_markup)
        return None
    return await event.answer(text, reply_markup=reply_markup)


async def dashboard_message(
    event: Message | CallbackQuery,
    *,
    caption: str,
    image: bytes,
    reply_markup: InlineKeyboardMarkup,
) -> Message | bool | None:
    photo = BufferedInputFile(image, filename="flexvpn-dashboard.png")
    if isinstance(event, CallbackQuery):
        await event.answer()
        if isinstance(event.message, Message):
            try:
                return await event.message.edit_media(
                    InputMediaPhoto(media=photo, caption=caption, show_caption_above_media=True),
                    reply_markup=reply_markup,
                )
            except TelegramBadRequest as error:
                if _message_unchanged(error):
                    return event.message
                return await event.message.answer_photo(
                    photo,
                    caption=caption,
                    reply_markup=reply_markup,
                    show_caption_above_media=True,
                )
        return None
    return await event.answer_photo(
        photo, caption=caption, reply_markup=reply_markup, show_caption_above_media=True
    )


def money_toman(rial: int) -> str:
    whole, remainder = divmod(rial, 10)
    return f"{whole:,}" + (f"٫{remainder}" if remainder else "")


def safe(value: object) -> str:
    return escape(str(value), quote=True)
