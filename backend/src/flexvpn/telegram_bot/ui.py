"""Native Telegram screen transitions, buttons and callback acknowledgement.

Screen rules (U04):
- A text screen never inherits a photo. Telegram cannot turn a photo message into a text
  message, so leaving any photo screen (Home dashboard, service card, banner) sends the new
  text screen and then retires the photo (deleted, or its keyboard removed when Telegram no
  longer allows deletion). Text to photo is an in-place `editMessageMedia`.
- Screen updates of one chat run in order; a second tap on a screen that a first tap already
  replaced is acknowledged and dropped, so double taps never leave two live screens.
- Every callback is answered exactly once. An alert answered first (membership, errors)
  wins; the screen update's own acknowledgement then becomes a no-op.
"""

import asyncio
import logging
import weakref
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass
from typing import Any

from aiogram.exceptions import TelegramBadRequest, TelegramNotFound
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputRichBlockPhoto,
    InputRichMessage,
    Message,
    ReplyKeyboardRemove,
    WebAppInfo,
)

from flexvpn.telegram_bot.media_cache import Photo, photos
from flexvpn.telegram_bot.navigation import Navigation, labels
from flexvpn.telegram_bot.presentation import (
    CUSTOM_EMOJI,
    Screen,
    appearance,
    custom_emoji_error,
    toman,
    without_custom_emoji,
)
from flexvpn.telegram_bot.presentation import safe as safe  # re-export

logger = logging.getLogger(__name__)
money_toman = toman
Event = Message | CallbackQuery
# P5-X07: an answer is always visible. A keyboard on a screen this process already replaced
# gets OLD_SCREEN; re-rendering an identical screen gets the caller's `notice` or UNCHANGED.
OLD_SCREEN = "این صفحه قدیمی است؛ از صفحهٔ جدید ادامه دهید."
UNCHANGED = "اطلاعات این صفحه تغییری نکرده است."
Markup = InlineKeyboardMarkup | None
STYLES = (None, "primary", "success", "danger")


class _Recent:
    """Small bounded insertion-ordered map for per-process transient UI state."""

    def __init__(self, capacity: int) -> None:
        self._capacity = capacity
        self._items: OrderedDict[Hashable, Any] = OrderedDict()

    def __contains__(self, key: Hashable) -> bool:
        return key in self._items

    def get(self, key: Hashable) -> Any:
        return self._items.get(key)

    def put(self, key: Hashable, value: Any = True) -> None:
        self._items[key] = value
        self._items.move_to_end(key)
        while len(self._items) > self._capacity:
            self._items.popitem(last=False)

    def clear(self) -> None:
        self._items.clear()


Recent = _Recent
_answered = _Recent(8192)
_superseded = _Recent(8192)
_screens = _Recent(20_000)
# Render count per message: a delayed follow-up (refresh result) edits only the screen it left.
_versions = _Recent(20_000)
_chat_locks: "weakref.WeakValueDictionary[Hashable, asyncio.Lock]" = weakref.WeakValueDictionary()
_background: set[asyncio.Task[None]] = set()
# P5 Part 3: durable chat cleanup (chat_retention.Cleaner) once the bot configures it. Without
# it (tests, tools) the Part 2 in-process retire/disarm behaviour is unchanged.
_cleaner: Any = None


def configure_cleanup(cleaner: Any) -> None:
    global _cleaner
    _cleaner = cleaner


def transient(sent: object, category: str = "input_error") -> None:
    """Schedule a routine reply (input error, Admin step notice, QR) for durable removal."""
    chat, message_id = _chat_id(sent), getattr(sent, "message_id", None)
    if _cleaner is not None and isinstance(chat, int) and isinstance(message_id, int):
        _cleaner.later(chat, message_id, category)


async def reply(
    message: Message,
    text: str,
    reply_markup: Markup | ReplyKeyboardRemove = None,
    *,
    category: str = "input_error",
) -> Message:
    """A short routine reply under a typed step: shown now, removed by the next screen or
    after the short retention window. Never for receipts, money, tickets or alerts."""
    sent = await message.answer(text, reply_markup=reply_markup)
    transient(sent, category)
    return sent


def reset_state() -> None:
    """Forget transient UI state (tests start clean)."""
    for item in (_answered, _superseded, _screens, _versions):
        item.clear()


KEYBOARD_PRESS = "keyboard:"


def keyboard_press(message: Message, data: str) -> CallbackQuery:
    """A reply-keyboard press as the callback its inline button sends, so it reaches the same
    handler through the same identity and permission checks. The screen is sent as a new
    message (the typed press cannot be edited) and the press is then removed."""
    assert message.from_user is not None
    return CallbackQuery(
        id=f"{KEYBOARD_PRESS}{message.chat.id}:{message.message_id}",
        from_user=message.from_user,
        chat_instance=KEYBOARD_PRESS,
        message=message,
        data=data,
    ).as_(message.bot)


def _typed(message: Message) -> bool:
    """A message the user typed (a keyboard press), which the bot cannot edit."""
    user = getattr(message, "from_user", None)
    return getattr(user, "is_bot", None) is False


def _key(event: object) -> str | None:
    value = getattr(event, "id", None)
    return value if isinstance(value, str) else None


def _chat_id(message: object) -> int | None:
    value = getattr(getattr(message, "chat", None), "id", None)
    return value if isinstance(value, int) else None


def _chat_key(message: Message) -> Hashable:
    chat = _chat_id(message)
    return chat if chat is not None else ("message", id(message))


def _message_key(message: Message) -> Hashable:
    return _chat_key(message), getattr(message, "message_id", None)


def _lock(message: Message) -> asyncio.Lock:
    key = _chat_key(message)
    lock = _chat_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _chat_locks[key] = lock
    return lock


def screen_version(message: Message) -> int:
    return int(_versions.get(_message_key(message)) or 0)


def version_of(chat_id: object, message_id: object) -> int:
    """The render count of one screen, by its chat and message id (rate_limits' retry)."""
    return int(_versions.get((chat_id, message_id)) or 0)


def _claim(message: Message, expected: int | None) -> bool:
    """Inside the chat lock: refuse a follow-up whose screen was re-rendered meanwhile."""
    key = _message_key(message)
    current = int(_versions.get(key) or 0)
    if expected is not None and current != expected:
        return False
    _versions.put(key, current + 1)
    return True


def _message_unchanged(error: TelegramBadRequest) -> bool:
    return "message is not modified" in str(error).casefold()


async def answer(
    event: CallbackQuery, text: str | None = None, *, show_alert: bool = False
) -> bool:
    """Answer a callback exactly once; later calls for the same callback do nothing. True when
    this call's answer reached Telegram."""
    key = _key(event)
    if key is not None and key.startswith(KEYBOARD_PRESS):
        # A reply-keyboard press has no callback to answer: a message carries the notice.
        if text is not None and isinstance(event.message, Message):
            await event.message.answer(text)
        return True
    if key is not None:
        if key in _answered:
            return False
        _answered.put(key)
    try:
        if show_alert:
            await event.answer(text, show_alert=True)
        elif text is not None:
            await event.answer(text)
        else:
            await event.answer()
    except TelegramBadRequest:
        return False  # expired or already-answered query: nothing left to acknowledge
    return True


def answered(event: CallbackQuery) -> bool:
    key = _key(event)
    return key is not None and key in _answered


async def answer_quietly(event: CallbackQuery) -> None:
    await answer(event)


COPY_TEXT_LIMIT = 256


def button(
    text: str,
    *,
    callback_data: str | None = None,
    url: str | None = None,
    web_app_url: str | None = None,
    custom_emoji_id: str | None = None,
    style: str | None = None,
    copy_value: str | None = None,
    icon: str | None = None,
) -> InlineKeyboardButton:
    """One inline button with an official style (primary, success, danger or neutral).

    `icon` is a semantic emoji key: the Admin-mapped Premium button icon when available,
    otherwise its Unicode fallback in the label, never both.
    """
    payload: dict[str, object] = {"text": text}
    if (
        copy_value is not None
        # Telegram's copy button holds at most 256 characters; a longer value is never cut:
        # the button falls back to its callback and the full text stays copyable in the message.
        and len(copy_value) <= COPY_TEXT_LIMIT
        and "copy_text" in InlineKeyboardButton.model_fields
    ):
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
    if style not in STYLES:
        raise ValueError("Unsupported Telegram button style")
    if icon is not None and not custom_emoji_id:
        value = appearance.emoji(icon)
        if value.button_custom_emoji_id:
            custom_emoji_id = value.button_custom_emoji_id
        else:
            payload["text"] = f"{value.fallback} {text}"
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
        # Back and Home stay neutral: colour is reserved for meaningful actions.
        rows.append(
            [
                button(
                    label,
                    callback_data=callback,
                    icon="home" if label == "خانه" else "back",
                )
                for label, callback in items
            ]
        )
    return rows


# ---------------------------------------------------------------- Premium emoji fallback


def _has_custom_emoji(text: str | None, markup: Markup) -> bool:
    if text and CUSTOM_EMOJI.search(text):
        return True
    return bool(
        isinstance(markup, InlineKeyboardMarkup)
        and any(item.icon_custom_emoji_id for row in markup.inline_keyboard for item in row)
    )


def _plain_button(item: InlineKeyboardButton) -> InlineKeyboardButton:
    """The same button without its custom icon, labelled with the semantic Unicode fallback."""
    if not item.icon_custom_emoji_id:
        return item
    fallback = appearance.fallback_for(item.icon_custom_emoji_id)
    text = item.text
    if fallback and not text.startswith(fallback):
        text = f"{fallback} {text}"
    return item.model_copy(update={"icon_custom_emoji_id": None, "text": text})


def _plain_markup(markup: Markup) -> Markup:
    if not isinstance(markup, InlineKeyboardMarkup):
        return markup
    return InlineKeyboardMarkup(
        inline_keyboard=[[_plain_button(item) for item in row] for row in markup.inline_keyboard]
    )


async def _premium_safe[T](
    call: Callable[[str | None, Markup], Awaitable[T]], text: str | None, markup: Markup
) -> T:
    """Send with Premium emoji; if Telegram rejects them, fall back to Unicode and remember."""
    try:
        return await call(text, markup)
    except TelegramBadRequest as error:
        # Only an emoji-specific rejection is retried; anything else is the caller's to handle.
        if not (_has_custom_emoji(text, markup) and custom_emoji_error(error)):
            raise
        appearance.premium_rejected()
        logger.warning("Telegram rejected custom emoji; using Unicode fallbacks for a while")
        return await call(without_custom_emoji(text) if text else text, _plain_markup(markup))


# ---------------------------------------------------------------- transitions


async def _acknowledged[T](event: CallbackQuery, action: Callable[[], Awaitable[T]]) -> T:
    """Answer the callback once, concurrently with the screen update (one less round trip)."""
    acknowledgement = asyncio.create_task(answer(event))
    try:
        result = await action()
    except BaseException:
        await asyncio.gather(acknowledgement, return_exceptions=True)
        raise
    await acknowledgement
    return result


async def _retire(message: Message) -> None:
    """Remove a superseded screen; if Telegram no longer allows deletion, disarm its keyboard."""
    try:
        await message.delete()
        return
    except TelegramBadRequest:
        pass
    try:
        await message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass


def _retire_soon(message: Message) -> None:
    """Retire a replaced screen without delaying the new one.

    The replacement is already visible and the old message is marked superseded first, so a
    late tap on it is dropped while the deletion finishes in the background.
    """
    _superseded.put(_message_key(message))
    chat = _chat_id(message)
    if _cleaner is not None and isinstance(chat, int):
        # Durable: survives a restart; past 48 h the cleaner disarms the keyboard instead.
        _cleaner.retire(chat, message.message_id)
        return

    async def run() -> None:
        try:
            await _retire(message)
        except Exception:  # noqa: BLE001 - cosmetic cleanup; never fails the shown screen
            logger.debug("Could not retire a replaced screen", exc_info=True)

    task = asyncio.create_task(run())
    _background.add(task)
    task.add_done_callback(_background.discard)


def background(coroutine: Awaitable[object]) -> None:
    """Run a cosmetic Telegram call (delete, chat action) without delaying the reply."""

    async def run() -> None:
        try:
            await coroutine
        except Exception:  # noqa: BLE001 - cosmetic clean-up never fails the visible reply
            logger.debug("Background screen clean-up failed", exc_info=True)

    task = asyncio.create_task(run())
    _background.add(task)
    task.add_done_callback(_background.discard)


def discard_input(message: object) -> None:
    """Delete a typed input after it was processed successfully (P5-U13), in the background.

    Only for transient answers (lookup IDs, names, amounts, codes). Receipts, tickets,
    broadcast sources and anything that is evidence are never passed here. Telegram may refuse
    (e.g. after 48 hours); the message then simply stays, it carries no buttons.
    """
    delete = getattr(message, "delete", None)
    chat = _chat_id(message)
    if _cleaner is not None and isinstance(message, Message) and isinstance(chat, int):
        _cleaner.discard_input(chat, message.message_id)
        return
    if isinstance(message, Message) and callable(delete):
        background(delete())


async def settle() -> None:
    """Wait for background screen clean-up (tests and orderly shutdown)."""
    while pending := [task for task in _background if not task.done()]:
        await asyncio.gather(*pending, return_exceptions=True)


def _remember(chat: Hashable, shown: object) -> None:
    message_id = getattr(shown, "message_id", None)
    if isinstance(message_id, int):
        previous = _screens.get(chat)
        if isinstance(previous, int) and message_id < previous:
            # A late completion for an older screen: the newer one stays current (Telegram
            # message IDs grow within a chat); the durable record retires the older one.
            if _cleaner is not None and isinstance(chat, int):
                _cleaner.shown(chat, message_id)
            return
        _screens.put(chat, message_id)
        if _cleaner is not None and isinstance(chat, int) and previous != message_id:
            # One current screen per chat: older screens and transient replies go now.
            retire = (previous,) if isinstance(previous, int) else ()
            _cleaner.shown(chat, message_id, retire)


def _retire_previous(event: Message, sent: object) -> None:
    """A fresh screen sent for a typed message disarms the chat's previous screen keyboard."""
    chat = _chat_id(event)
    if chat is None:
        return
    previous = _screens.get(chat)
    _remember(chat, sent)
    if _cleaner is not None:
        return  # the previous screen is deleted (or disarmed past 48 h) by the cleaner
    bot = getattr(event, "bot", None)
    if bot is None or not isinstance(previous, int):
        return
    if previous == getattr(sent, "message_id", None):
        return

    async def disarm() -> None:
        try:
            await bot.edit_message_reply_markup(chat_id=chat, message_id=previous)
        except Exception:  # noqa: BLE001 - cosmetic; the old screen may already be gone
            pass

    task = asyncio.create_task(disarm())
    _background.add(task)
    task.add_done_callback(_background.discard)


async def _send_text(target: Message, text: str, markup: Markup) -> Message:
    async def call(value: str | None, keys: Markup) -> Message:
        return await target.answer(value or "", reply_markup=keys)

    return await _premium_safe(call, text, markup)


async def _send_rich(target: Message, rich: Screen, markup: Markup) -> Message | None:
    """Send a Rich Message; None when Telegram rejected it (the caller then shows classic)."""
    from flexvpn.telegram_bot.preferences import modes

    try:
        return await target.answer_rich(rich.rich(), reply_markup=markup)
    except TelegramNotFound:
        modes.reject(_chat_id(target), everywhere=True)
    except TelegramBadRequest as error:
        logger.info("Rich message rejected: %s", error)
        modes.reject(_chat_id(target))
    return None


async def send_rich(target: Message, rich: Screen, markup: Markup) -> Message | None:
    """A fresh Rich screen for a typed command; None if Telegram rejected Rich."""
    sent = await _send_rich(target, rich, markup)
    if sent is not None:
        _retire_previous(target, sent)
    return sent


async def _rich_update(message: Message, rich: Screen, markup: Markup) -> Message | bool | None:
    from flexvpn.telegram_bot.preferences import modes

    if not message.photo and not _typed(message):
        try:
            return await message.edit_text(rich_message=rich.rich(), reply_markup=markup)
        except TelegramNotFound:
            modes.reject(_chat_id(message), everywhere=True)
            return None
        except TelegramBadRequest as error:
            if _message_unchanged(error):
                return message
    sent = await _send_rich(message, rich, markup)
    if sent is not None:
        _retire_soon(message)
    return sent


async def _classic(message: Message, text: str, markup: Markup) -> Message | bool:
    if message.photo:
        # A caption edit would leave the old photo on a text screen (U04).
        sent = await _send_text(message, text, markup)
        _retire_soon(message)
        return sent

    async def edit(value: str | None, keys: Markup) -> Message | bool:
        return await message.edit_text(value or "", reply_markup=keys)

    if not _typed(message):
        try:
            return await _premium_safe(edit, text, markup)
        except TelegramBadRequest as error:
            if _message_unchanged(error):
                return message
    sent = await _send_text(message, text, markup)
    _retire_soon(message)
    return sent


async def edit_or_send(
    event: Event,
    text: str,
    reply_markup: Markup,
    *,
    rich: Screen | None = None,
    notice: str | None = None,
    if_version: int | None = None,
) -> Message | bool | None:
    """Show a text screen: classic HTML `text`, or `rich` for customers who opted in.

    A Rich screen Telegram rejects is shown as the same content in classic HTML instead.
    With `notice` (status re-checks, refreshes) the callback is answered after the update with
    that short toast, or with UNCHANGED when Telegram reports an identical screen; without it
    the acknowledgement runs concurrently with the update. `if_version` (from
    `screen_version`) makes the update a no-op if the screen changed after that version.
    """
    if isinstance(event, CallbackQuery):
        message = event.message
        if not isinstance(message, Message):
            await answer(event, OLD_SCREEN)
            return None
        if _message_key(message) in _superseded:
            await answer(event, OLD_SCREEN)
            return None

        async def update() -> Message | bool | None:
            async with _lock(message):
                if _message_key(message) in _superseded or not _claim(message, if_version):
                    return None  # an earlier tap on this screen already replaced it
                result = None if rich is None else await _rich_update(message, rich, reply_markup)
                if result is None:
                    result = await _classic(message, text, reply_markup)
                _remember(_chat_key(message), result if isinstance(result, Message) else message)
                return result

        if notice is None:
            return await _acknowledged(event, update)
        # Unanswered on failure: the error handler then shows its alert (P5-X07).
        result = await update()
        if result is None:
            await answer(event, OLD_SCREEN)
        else:
            # The edit helpers return the original message object only for "not modified".
            await answer(event, UNCHANGED if result is message else notice)
        return result
    sent = None if rich is None else await _send_rich(event, rich, reply_markup)
    if sent is None:
        sent = await _send_text(event, text, reply_markup)
    _retire_previous(event, sent)
    return sent


async def _photo_message(
    event: Event,
    photo: BufferedInputFile | str,
    caption: str,
    reply_markup: Markup,
    *,
    unique_id: str | None = None,
) -> Message | bool | None:
    """`unique_id`: the image's Telegram file_unique_id when known; a photo screen that already
    shows it only gets its caption and keyboard edited (editMessageCaption keeps the media), so
    Telegram does not replace the photo in the chat."""

    async def send_to(target: Message, value: str | None, keys: Markup) -> Message:
        return await target.answer_photo(
            photo, caption=value, reply_markup=keys, show_caption_above_media=True
        )

    if not isinstance(event, CallbackQuery):
        sent = await _premium_safe(lambda v, k: send_to(event, v, k), caption, reply_markup)
        _retire_previous(event, sent)
        return sent
    message = event.message
    if not isinstance(message, Message) or _message_key(message) in _superseded:
        await answer(event, OLD_SCREEN)
        return None

    async def edit(value: str | None, keys: Markup) -> Message | bool:
        # Replaces a photo, or (Bot API 10.3) a text screen, with this photo in place.
        media = InputMediaPhoto(media=photo, caption=value, show_caption_above_media=True)
        return await message.edit_media(media, reply_markup=keys)

    async def caption_only(value: str | None, keys: Markup) -> Message | bool:
        return await message.edit_caption(
            caption=value, reply_markup=keys, show_caption_above_media=True
        )

    photo_sizes = getattr(message, "photo", None)
    shown = photo_sizes[-1] if photo_sizes else None
    same = bool(unique_id) and getattr(shown, "file_unique_id", None) == unique_id

    async def update() -> Message | bool | None:
        async with _lock(message):
            if _message_key(message) in _superseded or not _claim(message, None):
                return None
            try:
                result: Message | bool = await _premium_safe(
                    caption_only if same else edit, caption, reply_markup
                )
            except TelegramBadRequest as error:
                if _message_unchanged(error):
                    return message
                result = await _premium_safe(
                    lambda v, k: send_to(message, v, k), caption, reply_markup
                )
                _retire_soon(message)
            _remember(_chat_key(message), result if isinstance(result, Message) else message)
            return result

    return await _acknowledged(event, update)


async def dashboard_message(
    event: Event,
    *,
    caption: str,
    image: bytes | Photo,
    reply_markup: Markup,
) -> Message | bool | None:
    """Send or replace a photo screen; a cached Telegram file ID avoids a repeated upload."""
    if not isinstance(image, Photo):
        upload = BufferedInputFile(image, filename="dashboard.png")
        return await _photo_message(event, upload, caption, reply_markup)
    file_id = photos.file_ids.get(image.key)
    if file_id is not None:
        try:
            return await _photo_message(
                event, file_id, caption, reply_markup, unique_id=photos.unique_ids.get(image.key)
            )
        except TelegramBadRequest:
            # Both the edit and the replacement rejected the stored ID; upload it again.
            photos.file_ids.discard(image.key)
    content = await asyncio.to_thread(photos.content, image)
    sent = await _photo_message(
        event, BufferedInputFile(content, filename=image.filename), caption, reply_markup
    )
    if isinstance(sent, Message):
        _cache_photo(image, sent.photo)
    return sent


def _cache_photo(image: Photo, sizes: object) -> None:
    """Remember the Telegram file ID of an uploaded rendered image (largest size)."""
    if isinstance(sizes, list) and sizes:
        photos.file_ids.put(image.key, sizes[-1].file_id)
        unique = getattr(sizes[-1], "file_unique_id", None)
        if isinstance(unique, str):
            photos.unique_ids.put(image.key, unique)


@dataclass
class _WithPhoto(Screen):
    """A Rich screen whose last block is a photo: Home shows its table first, the image below."""

    photo: str | BufferedInputFile | None = None

    def rich(self) -> InputRichMessage:
        message = super().rich()
        if self.photo is not None and message.blocks is not None:
            message.blocks.append(InputRichBlockPhoto(photo=InputMediaPhoto(media=self.photo)))
        return message


async def rich_dashboard(
    event: Event, content: Screen, image: Photo, reply_markup: Markup
) -> Message | bool | None:
    """Home as one Rich message (Bot API 10.3 sendRichMessage): heading, table, then the dashboard
    image. None when Telegram rejected Rich; the caller then shows the classic photo screen."""
    file_id = photos.file_ids.get(image.key)
    media = file_id or BufferedInputFile(
        await asyncio.to_thread(photos.content, image), filename=image.filename
    )
    rich = _WithPhoto(list(content.blocks), media)
    if not isinstance(event, CallbackQuery):
        sent: Message | bool | None = await send_rich(event, rich, reply_markup)
    else:
        message = event.message
        if not isinstance(message, Message) or _message_key(message) in _superseded:
            await answer(event, OLD_SCREEN)
            return False

        async def update() -> Message | bool | None:
            async with _lock(message):
                if _message_key(message) in _superseded or not _claim(message, None):
                    return False
                result = await _rich_update(message, rich, reply_markup)
                if result is not None:
                    _remember(
                        _chat_key(message), result if isinstance(result, Message) else message
                    )
                return result

        sent = await _acknowledged(event, update)
    if file_id is None and isinstance(sent, Message) and sent.rich_message is not None:
        for block in sent.rich_message.blocks or []:
            if getattr(block, "type", None) == "photo":
                _cache_photo(image, getattr(block, "photo", None))
    return sent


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
    await answer(event)
    if not isinstance(event.message, Message):
        return
    payload = BufferedInputFile(content, filename=filename)
    if content_type in ("image/jpeg", "image/png", "image/webp"):
        await event.message.answer_photo(payload, caption=caption, protect_content=protect)
    else:
        await event.message.answer_document(payload, caption=caption, protect_content=protect)
