"""Shared native-Telegram presentation: semantic emoji, Persian RTL text and screen layout.

A `Screen` is a small list of semantic blocks built from trusted view data. It renders to
classic Bot API HTML (always available, the fallback for every screen) or, for customers in
Rich mode, to a Rich Message; the Rich form is built only when actually sent. Neither form
draws separator lines: structure comes from headings and spacing (Stage 5.5, #86).

Semantic emoji come from a process-wide snapshot of the Admin-managed registry, refreshed by
`PresentationMiddleware` at most every `EMOJI_TTL` seconds, so screens add no database work.
"""

import asyncio
import html
import re
import threading
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import (
    InputRichBlockBlockQuotation,
    InputRichBlockExpandableBlockQuotation,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    RichBlockTableCell,
    RichTextBold,
    RichTextCode,
    RichTextCustomEmoji,
    RichTextItalic,
    TelegramObject,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.bot_appearance import DEFAULT_EMOJIS, EffectiveEmoji, effective_many
from flexvpn.telegram_bot.formatting import LRI, PDI
from flexvpn.telegram_bot.formatting import ltr as ltr  # re-export
from flexvpn.telegram_bot.formatting import toman as toman  # re-export

RLM = "\u200f"
EMOJI_TTL = 30.0
# After Telegram rejects a custom emoji (owner Premium lapsed, invalid ID), Unicode
# fallbacks are used for this long before custom emoji are tried again.
PREMIUM_BACKOFF = 600.0


# ---------------------------------------------------------------- semantic emoji snapshot


def _defaults() -> dict[str, EffectiveEmoji]:
    return {
        key: EffectiveEmoji(key, fallback, None, None, None, True)
        for key, (fallback, _) in DEFAULT_EMOJIS.items()
    }


class Appearance:
    """Effective emoji for every semantic key; readers never block or query."""

    def __init__(self) -> None:
        self._emoji: dict[str, EffectiveEmoji] = _defaults()
        self._loaded_at = -float("inf")
        self._blocked_until = 0.0
        self._lock = threading.Lock()

    def stale(self) -> bool:
        return time.monotonic() - self._loaded_at >= EMOJI_TTL

    def load(self, engine: Engine) -> None:
        """Worker-thread refresh; concurrent callers wait for one load instead of repeating it."""
        with self._lock:
            if not self.stale():
                return
            with Session(engine) as session:
                emoji = effective_many(session, DEFAULT_EMOJIS)
            self._emoji, self._loaded_at = emoji, time.monotonic()

    def invalidate(self) -> None:
        self._loaded_at = -float("inf")

    def failed(self) -> None:
        # Keep the current snapshot and retry shortly instead of on every update.
        self._loaded_at = time.monotonic() - EMOJI_TTL + 5

    def premium_rejected(self) -> None:
        self._blocked_until = time.monotonic() + PREMIUM_BACKOFF

    def blocked(self) -> bool:
        return time.monotonic() < self._blocked_until

    def fallback_for(self, custom_emoji_id: str) -> str | None:
        """Unicode fallback of the semantic emoji that maps to this custom emoji ID."""
        for value in self._emoji.values():
            if custom_emoji_id in (
                value.custom_emoji_id,
                value.message_custom_emoji_id,
                value.button_custom_emoji_id,
            ):
                return value.fallback
        return None

    def reset(self) -> None:
        self.__init__()  # type: ignore[misc]

    def emoji(self, key: str) -> EffectiveEmoji:
        value = self._emoji.get(key)
        if value is None:
            fallback = DEFAULT_EMOJIS.get(key, ("•", ""))[0]
            return EffectiveEmoji(key, fallback, None, None, None, True)
        if time.monotonic() < self._blocked_until and value.custom_emoji_id:
            return replace(value, message_custom_emoji_id=None, button_custom_emoji_id=None)
        return value

    def snapshot(self, keys: Iterable[str]) -> dict[str, EffectiveEmoji]:
        return {key: self.emoji(key) for key in keys}


appearance = Appearance()


def icon(key: str) -> str:
    """Message HTML for a semantic emoji: Premium custom emoji where enabled, else Unicode."""
    value = appearance.emoji(key)
    if value.message_custom_emoji_id:
        return f'<tg-emoji emoji-id="{value.message_custom_emoji_id}">{value.fallback}</tg-emoji>'
    return value.fallback


# Telegram error text that points at a custom emoji (message entity or button icon). Only these
# justify a Unicode retry and the Premium backoff; any other rejection is a real error.
CUSTOM_EMOJI_ERRORS = (
    "emoji",
    "document_invalid",
    "sticker",
    "button_icon",
    "icon_custom",
    "entity_text_invalid",
    "premium",
)


def custom_emoji_error(reason: object) -> bool:
    text = str(reason).casefold()
    return any(fragment in text for fragment in CUSTOM_EMOJI_ERRORS)


CUSTOM_EMOJI = re.compile(r'<tg-emoji emoji-id="(\d+)">(.*?)</tg-emoji>', re.S)


def without_custom_emoji(text: str) -> str:
    return CUSTOM_EMOJI.sub(r"\2", text)


def premium_plain(text: str) -> str | None:
    """Plain notification text as escaped HTML with Premium emoji, or None if none apply.

    Admin notification copy is plain text; only exact Unicode fallbacks of mapped semantic
    emoji are swapped, everything else is escaped, so no template value becomes markup.
    """
    custom = {
        value.fallback: value.message_custom_emoji_id
        for value in appearance.snapshot(DEFAULT_EMOJIS).values()
        if value.message_custom_emoji_id
    }
    if not custom or not any(fallback in text for fallback in custom):
        return None
    pattern = re.compile("|".join(re.escape(key) for key in sorted(custom, key=len, reverse=True)))
    parts, last = [], 0
    for match in pattern.finditer(text):
        parts.append(html.escape(text[last : match.start()], quote=False))
        parts.append(f'<tg-emoji emoji-id="{custom[match.group(0)]}">{match.group(0)}</tg-emoji>')
        last = match.end()
    parts.append(html.escape(text[last:], quote=False))
    return "".join(parts)


# ---------------------------------------------------------------- Persian RTL text


def rtl_line(text: str) -> str:
    """Anchor a Persian line right-to-left even when it starts with a number or Latin name."""
    return text if text.startswith(RLM) else RLM + text


def admin_heading(text: str) -> str:
    """Native admin screens: a bold first line gets the Admin-mappable `admin` icon."""
    if text.startswith("<b>"):
        return rtl_line(f"{icon('admin')} {text}")
    return text


def safe(value: object) -> str:
    return html.escape(str(value), quote=True)


# ---------------------------------------------------------------- screen model

Span = Any  # str | Bold | Italic | Code | Emoji | Html | Ltr | tuple[Span, ...]


@dataclass(frozen=True)
class Bold:
    value: Span


@dataclass(frozen=True)
class Italic:
    value: Span


@dataclass(frozen=True)
class Code:
    """Copyable monospace value (Telegram copies it on tap); never wrapped in controls."""

    value: str


@dataclass(frozen=True)
class Emoji:
    key: str


@dataclass(frozen=True)
class Html:
    """Already-safe HTML from Admin content rendering (escaped text plus custom emoji)."""

    value: str


@dataclass(frozen=True)
class Ltr:
    value: Span


@dataclass(frozen=True)
class Title:
    emoji: str | None
    text: Span


@dataclass(frozen=True)
class Banner:
    """A bold, centred name (Rich); classic captions cannot centre, so it is a bold line."""

    text: Span


@dataclass(frozen=True)
class Section:
    emoji: str | None
    text: Span


@dataclass(frozen=True)
class Line:
    spans: tuple[Span, ...]


@dataclass(frozen=True)
class Field:
    label: str
    value: Span
    emoji: str | None = None


@dataclass(frozen=True)
class Fields:
    rows: tuple[Field, ...]


@dataclass(frozen=True)
class Quote:
    lines: tuple[Span, ...]
    expandable: bool = False


@dataclass(frozen=True)
class Note:
    spans: tuple[Span, ...]


@dataclass(frozen=True)
class Rule:
    """A semantic break between groups: a blank line (classic) or nothing (Rich, whose blocks
    are already spaced). Stage 5.5 (#86): never a drawn line or other decorative pattern."""


Block = Title | Banner | Section | Line | Fields | Quote | Note | Rule


def line(*spans: Span) -> Line:
    return Line(spans)


def note(*spans: Span) -> Note:
    return Note(spans)


def fields(*rows: Field | None) -> Fields:
    return Fields(tuple(row for row in rows if row is not None))


def quote(*lines: Span, expandable: bool = False) -> Quote:
    return Quote(tuple(item for item in lines if item not in (None, "")), expandable)


@dataclass
class Screen:
    blocks: list[Block] = field(default_factory=list)

    def add(self, *blocks: Block | None) -> "Screen":
        self.blocks.extend(block for block in blocks if block is not None)
        return self

    def html(self) -> str:
        return render_html(self)

    def rich(self) -> InputRichMessage:
        return render_rich(self)


def screen(*blocks: Block | None) -> Screen:
    return Screen().add(*blocks)


# ---------------------------------------------------------------- classic HTML renderer


def span_html(value: Span) -> str:
    if isinstance(value, str):
        return safe(value)
    if isinstance(value, tuple | list):
        return "".join(span_html(item) for item in value)
    if isinstance(value, Bold):
        return f"<b>{span_html(value.value)}</b>"
    if isinstance(value, Italic):
        return f"<i>{span_html(value.value)}</i>"
    if isinstance(value, Code):
        return f"<code>{safe(value.value)}</code>"
    if isinstance(value, Emoji):
        return icon(value.key)
    if isinstance(value, Html):
        return value.value
    if isinstance(value, Ltr):
        return ltr(span_html(value.value))
    if isinstance(value, int):
        return f"{value:,}"
    raise TypeError(f"Unsupported span {type(value).__name__}")


def _heading(emoji: str | None, text: Span) -> str:
    return rtl_line((f"{icon(emoji)} " if emoji else "") + f"<b>{span_html(text)}</b>")


def _field(row: Field) -> str:
    prefix = f"{icon(row.emoji)} " if row.emoji else ""
    return rtl_line(f"{prefix}{safe(row.label)}: <b>{span_html(row.value)}</b>")


def _block_html(block: Block) -> str | None:
    if isinstance(block, Title | Section):
        return _heading(block.emoji, block.text)
    if isinstance(block, Banner):
        return rtl_line(f"<b>{span_html(block.text)}</b>")
    if isinstance(block, Line):
        return rtl_line(span_html(block.spans))
    if isinstance(block, Fields):
        if not block.rows:
            return None
        return "<blockquote>" + "\n".join(_field(row) for row in block.rows) + "</blockquote>"
    if isinstance(block, Quote):
        if not block.lines:
            return None
        body = "\n".join(rtl_line(span_html(item)) for item in block.lines)
        tag = "blockquote expandable" if block.expandable else "blockquote"
        return f"<{tag}>{body}</blockquote>"
    if isinstance(block, Note):
        return rtl_line(f"<i>{span_html(block.spans)}</i>")
    return None  # Rule: only spacing


def render_html(value: Screen) -> str:
    """Classic HTML with semantic spacing only (Stage 5.5, #86): a bold title, then a blank
    line; a blank line before each section and at each `Rule`. No drawn separators."""
    parts: list[str] = []
    gap = False
    previous: Block | None = None
    for block in value.blocks:
        if isinstance(block, Rule):
            gap = True
            continue
        rendered = _block_html(block)
        if rendered is None:
            continue
        if parts:
            spaced = gap or isinstance(block, Section) or isinstance(previous, Title)
            parts.append("\n\n" if spaced else "\n")
        parts.append(rendered)
        gap, previous = False, block
    return "".join(parts).strip()


# ---------------------------------------------------------------- Rich Message renderer


def _html_rich(value: str) -> list[Any]:
    """Admin content HTML (escaped text with custom emoji tags) as rich text parts."""
    result: list[Any] = []
    last = 0
    for match in CUSTOM_EMOJI.finditer(value):
        if match.start() > last:
            result.append(html.unescape(value[last : match.start()]))
        result.append(
            RichTextCustomEmoji(
                custom_emoji_id=match.group(1), alternative_text=html.unescape(match.group(2))
            )
        )
        last = match.end()
    if last < len(value):
        result.append(html.unescape(value[last:]))
    return result


def span_rich(value: Span) -> Any:
    if isinstance(value, str):
        return value
    if isinstance(value, tuple | list):
        return [span_rich(item) for item in value]
    if isinstance(value, Bold):
        return RichTextBold(text=span_rich(value.value))
    if isinstance(value, Italic):
        return RichTextItalic(text=span_rich(value.value))
    if isinstance(value, Code):
        return RichTextCode(text=value.value)
    if isinstance(value, Emoji):
        emoji = appearance.emoji(value.key)
        if emoji.message_custom_emoji_id:
            return RichTextCustomEmoji(
                custom_emoji_id=emoji.message_custom_emoji_id, alternative_text=emoji.fallback
            )
        return emoji.fallback
    if isinstance(value, Html):
        return _html_rich(value.value)
    if isinstance(value, Ltr):
        return [LRI, span_rich(value.value), PDI]
    if isinstance(value, int):
        return f"{value:,}"
    raise TypeError(f"Unsupported span {type(value).__name__}")


def _rich_heading(emoji: str | None, text: Span, size: int) -> InputRichBlockSectionHeading:
    parts = ([span_rich(Emoji(emoji)), " "] if emoji else []) + [span_rich(text)]
    return InputRichBlockSectionHeading(text=parts, size=size)


def _cell(text: Any, align: str, *, header: bool = False) -> RichBlockTableCell:
    return RichBlockTableCell(text=text, align=align, valign="middle", is_header=header or None)


def render_rich(value: Screen) -> InputRichMessage:
    blocks: list[Any] = []
    for block in value.blocks:
        if isinstance(block, Title):
            # Stage 5.5 (#86): a heading only; Rich blocks carry their own spacing.
            blocks.append(_rich_heading(block.emoji, block.text, 2))
        elif isinstance(block, Banner):
            # Only table cells can be aligned in Rich Mode: one borderless, centred cell.
            cell = _cell(RichTextBold(text=span_rich(block.text)), "center")
            blocks.append(InputRichBlockTable(cells=[[cell]], is_bordered=False))
        elif isinstance(block, Section):
            blocks.append(_rich_heading(block.emoji, block.text, 4))
        elif isinstance(block, Line):
            blocks.append(InputRichBlockParagraph(text=span_rich(block.spans)))
        elif isinstance(block, Fields) and block.rows:
            cells = [
                [
                    _cell(
                        ([span_rich(Emoji(row.emoji)), " "] if row.emoji else []) + [row.label],
                        "right",
                    ),
                    _cell(RichTextBold(text=span_rich(row.value)), "left"),
                ]
                for row in block.rows
            ]
            blocks.append(InputRichBlockTable(cells=cells, is_striped=True, is_compact=True))
        elif isinstance(block, Quote) and block.lines:
            if block.expandable:
                text: list[Any] = []
                for index, item in enumerate(block.lines):
                    text += (["\n"] if index else []) + [span_rich(item)]
                blocks.append(InputRichBlockExpandableBlockQuotation(text=text))
            else:
                blocks.append(
                    InputRichBlockBlockQuotation(
                        blocks=[InputRichBlockParagraph(text=span_rich(i)) for i in block.lines]
                    )
                )
        elif isinstance(block, Note):
            blocks.append(InputRichBlockParagraph(text=RichTextItalic(text=span_rich(block.spans))))
    return InputRichMessage(blocks=blocks, is_rtl=True)


# ---------------------------------------------------------------- per-user presentation mode


class Presentation:
    """Lazy per-update view of the customer's presentation preference."""

    def __init__(self, engine: Engine | None, user_id: object, telegram_id: int | None) -> None:
        self._engine, self._user_id, self.telegram_id = engine, user_id, telegram_id

    async def rich(self) -> bool:
        from flexvpn.telegram_bot.preferences import modes

        if self._engine is None or self.telegram_id is None:
            return False
        return await modes.rich(self._engine, self._user_id, self.telegram_id)


async def rich_form(presentation: "Presentation | None", value: Screen) -> Screen | None:
    """The screen itself when this customer opted in to Rich Messages, else None (classic)."""
    if presentation is not None and await presentation.rich():
        return value
    return None


class PresentationMiddleware(BaseMiddleware):
    """Keeps the emoji snapshot fresh and offers a lazy presentation-mode lookup."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if appearance.stale():
            try:
                await asyncio.to_thread(appearance.load, self.engine)
            except Exception:  # noqa: BLE001 - Unicode fallbacks keep every screen usable
                appearance.failed()
        customer = data.get("customer")
        user = data.get("event_from_user")
        data["presentation"] = Presentation(
            self.engine,
            getattr(customer, "user_id", None),
            getattr(user, "id", None) if customer is not None else None,
        )
        return await handler(event, data)


def emoji_map(keys: Iterable[str]) -> Mapping[str, EffectiveEmoji]:
    return appearance.snapshot(keys)
