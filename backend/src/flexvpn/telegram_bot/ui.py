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


async def _retire(message: Message) -> None:
    """Remove the superseded screen so a replacement never leaves a second live keyboard."""
    try:
        await message.delete()
    except TelegramBadRequest:
        pass


async def answer_quietly(event: CallbackQuery) -> None:
    # A handler may already have shown an alert for this callback.
    try:
        await event.answer()
    except TelegramBadRequest:
        pass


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
        await answer_quietly(event)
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
                sent = await event.message.answer(text, reply_markup=reply_markup)
                await _retire(event.message)
                return sent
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
        await answer_quietly(event)
        if isinstance(event.message, Message):
            try:
                return await event.message.edit_media(
                    InputMediaPhoto(media=photo, caption=caption, show_caption_above_media=True),
                    reply_markup=reply_markup,
                )
            except TelegramBadRequest as error:
                if _message_unchanged(error):
                    return event.message
                sent = await event.message.answer_photo(
                    photo,
                    caption=caption,
                    reply_markup=reply_markup,
                    show_caption_above_media=True,
                )
                await _retire(event.message)
                return sent
        return None
    return await event.answer_photo(
        photo, caption=caption, reply_markup=reply_markup, show_caption_above_media=True
    )


def money_toman(rial: int) -> str:
    whole, remainder = divmod(rial, 10)
    return f"{whole:,}" + (f"٫{remainder}" if remainder else "")


def safe(value: object) -> str:
    return escape(str(value), quote=True)


class AttachmentTooLarge(ValueError):
    pass


async def incoming_attachment(
    bot: object, message: Message, *, maximum: int
) -> tuple[bytes, str | None] | None:
    """Download a photo or document after a declared-size check; content is validated later."""
    from aiogram import Bot

    if message.photo:
        item = message.photo[-1]
        file_id, size, name = item.file_id, item.file_size, None
    elif message.document:
        file_id, size, name = (
            message.document.file_id,
            message.document.file_size,
            message.document.file_name,
        )
    else:
        return None
    if size is not None and size > maximum:
        raise AttachmentTooLarge("Attachment too large")
    assert isinstance(bot, Bot)
    stream = await bot.download(file_id)
    if stream is None:
        raise ValueError("Attachment unavailable")
    content = stream.read(maximum + 1)
    if len(content) > maximum:
        raise AttachmentTooLarge("Attachment too large")
    return content, name


async def send_file(
    event: CallbackQuery,
    content: bytes,
    content_type: str,
    filename: str,
    caption: str,
    *,
    protect: bool = False,
) -> None:
    await answer_quietly(event)
    if not isinstance(event.message, Message):
        return
    payload = BufferedInputFile(content, filename=filename)
    if content_type in ("image/jpeg", "image/png", "image/webp"):
        await event.message.answer_photo(payload, caption=caption, protect_content=protect)
    else:
        await event.message.answer_document(payload, caption=caption, protect_content=protect)
