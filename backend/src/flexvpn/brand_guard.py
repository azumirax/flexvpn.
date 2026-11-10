"""Issue #93 (owner directive, P0): the project's internal name never reaches visible output.

The internal project name, in any case, spacing, hyphenation, Unicode or Persian spelling, is
a technical identifier only (packages, the server CLI, environment variables, database names).
Everything a customer, an admin or the owner can read uses the installation's configured
commercial brand or a neutral label. This module is the single detector and display rule:

- `fold` maps text to a comparison skeleton (NFKD without marks, casefold, look-alike letters,
  Arabic letter forms, no joiners, tatweel or invisible format characters) and remembers where
  each skeleton character came from, so a match can be replaced in the original text.
- `contains_internal(text)` finds the name as a word (also "Flex VPN", "FLEX-OS", the Persian
  spellings with or without joiners, fullwidth, Cyrillic look-alikes, ...); `strict=True` also
  flags any fragment (for audits, tests and validation of new input).
- `display_brand(name)` is the configured brand when it may be shown, else `NEUTRAL_BRAND`.
- `scrub(text, replacement)` replaces the name in prose and never inside URLs, e-mail
  addresses, @usernames, HTML tags or <code>/<pre> blocks (links and identifiers must keep
  working; those are reported for the owner to fix, never rewritten).
- `clean_name(name, brand)` is the same for short names (service labels, plan and test-offer
  names): the internal name becomes the brand, or disappears when no brand is configured.

Pure functions, no database: the bot, notifications, APIs and tests share them.
"""

from __future__ import annotations

import re
import unicodedata
from html import escape
from typing import Any

# API error code (HTTP 409) of a refused new Admin value; the Admin explains it in Persian.
INTERNAL_NAME_CODE = "internal_name"

# Shown where a brand would stand when none (or only the internal name) is configured.
NEUTRAL_BRAND = "فروشگاه"
MAX_BRAND = 64

# Letters from other scripts that look like the Latin letters of the name, folded before
# matching. Fullwidth, circled and mathematical letters are already handled by NFKD.
_LOOKALIKE = {
    "а": "a",
    "е": "e",
    "ё": "e",
    "є": "e",
    "о": "o",
    "р": "p",
    "с": "c",
    "х": "x",
    "ѕ": "s",
    "і": "i",
    "ӏ": "l",
    "ѵ": "v",
    "ν": "v",
    "ο": "o",
    "ρ": "p",
    "χ": "x",
    "ε": "e",
    "ι": "i",
    "ϝ": "f",
    "ƒ": "f",
    "ǀ": "l",
    "×": "x",
    "ⅹ": "x",
    # Arabic letter forms typed on Arabic keyboards are compared as the Persian letters.
    "ك": "ک",
    "ڪ": "ک",
    "ي": "ی",
    "ى": "ی",
    "ئ": "ی",
}
# Removed before matching: tatweel and the joiners/format characters a name can hide behind.
_DROPPED = {"\u0640"}

# Between the words of the name ("Flex VPN") and, guarded by word boundaries, between letters.
_SEP = r"[\s\-_.\u00b7*'\u2019/\\|]"
# Inside one word only: never whitespace, so «قفل کسی» or "half lexicon" is no fragment.
_JOIN = r"[\-_.\u00b7*'\u2019/\\|]"
_LATIN_WORD = rf"f{_SEP}{{0,2}}[l1i|]{_SEP}{{0,2}}[e3]{_SEP}{{0,2}}x"
_LATIN_PART = rf"f{_JOIN}{{0,2}}[l1i|]{_JOIN}{{0,2}}[e3]{_JOIN}{{0,2}}x"
_PERSIAN_STEM = rf"\u0641{_JOIN}{{0,2}}\u0644{_JOIN}{{0,2}}\u06a9{_JOIN}{{0,2}}\u0633"
_PERSIAN_WORD = rf"\u0641{_SEP}{{0,2}}\u0644{_SEP}{{0,2}}\u06a9{_SEP}{{0,2}}\u0633"
_SUFFIX = (
    rf"(?:{_SEP}{{0,3}}(?:v{_SEP}{{0,2}}p{_SEP}{{0,2}}n|o{_SEP}{{0,2}}[s5]|360"
    rf"|\u0648{_SEP}{{0,2}}\u06cc{_SEP}{{0,2}}\u067e{_SEP}{{0,2}}\u06cc{_SEP}{{0,2}}\u0627{_SEP}{{0,2}}\u0646))?"
)
# A word: "flex" alone or with its suffixes, never inside "reflex" or "flexible".
INTERNAL_NAME = re.compile(
    rf"(?<![a-z0-9]){_LATIN_WORD}{_SUFFIX}(?![a-z])"
    rf"|(?<![\u0600-\u06ff]){_PERSIAN_WORD}{_SUFFIX}"
)
# Any fragment, for audits and for validating new input ("FlexVPNBot", "Flexi", "رفلکس").
INTERNAL_FRAGMENT = re.compile(rf"{_LATIN_PART}|{_PERSIAN_STEM}")

# Never rewritten: changing them would break a link, address, username or markup.
_URL = r"(?:[a-z][a-z0-9+.\-]*://|www\.|t\.me/|telegram\.me/)[^\s<>\"']+"
_EMAIL = r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+"
_HANDLE = r"(?<![\w@])@[A-Za-z0-9_]{3,32}"
PROTECTED_PLAIN = re.compile(rf"{_URL}|{_EMAIL}|{_HANDLE}", re.IGNORECASE)
PROTECTED_HTML = re.compile(
    rf"<(code|pre)\b[^>]*>.*?</\1\s*>|<[^>]*>|{_URL}|{_EMAIL}|{_HANDLE}",
    re.IGNORECASE | re.DOTALL,
)


def fold(text: str) -> tuple[str, list[int]]:
    """Comparison skeleton of `text` and, per skeleton character, its index in `text`."""
    out: list[str] = []
    origin: list[int] = []
    for index, character in enumerate(text):
        if character in _DROPPED or unicodedata.category(character) == "Cf":
            continue
        for part in unicodedata.normalize("NFKD", character):
            if unicodedata.category(part) in ("Mn", "Me"):
                continue
            for lowered in part.casefold():
                folded = _LOOKALIKE.get(lowered, lowered)
                for item in folded:
                    out.append(item)
                    origin.append(index)
    return "".join(out), origin


def _spans(text: str, pattern: re.Pattern[str]) -> list[tuple[int, int]]:
    folded, origin = fold(text)
    spans: list[tuple[int, int]] = []
    for match in pattern.finditer(folded):
        start, end = origin[match.start()], origin[match.end() - 1] + 1
        # Marks and tatweel attached to the last letter belong to the name.
        while end < len(text) and (
            text[end] in _DROPPED or unicodedata.category(text[end]) in ("Mn", "Me")
        ):
            end += 1
        spans.append((start, end))
    return spans


def contains_internal(text: str | None, *, strict: bool = False) -> bool:
    """Whether `text` names the project (as a word; `strict` also catches any fragment)."""
    if not text:
        return False
    folded, _ = fold(text)
    if INTERNAL_NAME.search(folded):
        return True
    return bool(strict and INTERNAL_FRAGMENT.search(folded))


def findings(text: str | None) -> list[str]:
    """The literal occurrences (as written) that a strict audit flags."""
    if not text:
        return []
    found = [text[start:end] for start, end in _spans(text, INTERNAL_NAME)]
    found += [text[start:end] for start, end in _spans(text, INTERNAL_FRAGMENT)]
    return list(dict.fromkeys(found))


def configured_brand(name: str | None) -> str | None:
    """The brand when customers may see it: present, readable and not the internal name."""
    if not isinstance(name, str):
        return None
    text = " ".join(unicodedata.normalize("NFC", name).split())
    if not text or len(text) > MAX_BRAND:
        return None
    if not any(unicodedata.category(character)[0] in "LN" for character in text):
        return None
    if any(
        unicodedata.category(character)[0] == "C" and character != "\u200c" for character in text
    ):
        return None
    return None if contains_internal(text, strict=True) else text


def display_brand(name: str | None) -> str:
    """What visible copy shows for the brand: the configured one, else the neutral label."""
    return configured_brand(name) or NEUTRAL_BRAND


def _replace(text: str, replacement: str, protected: re.Pattern[str] | None) -> str:
    spans = _spans(text, INTERNAL_NAME)
    if not spans:
        return text
    guarded = [match.span() for match in protected.finditer(text)] if protected else []
    parts: list[str] = []
    last = 0
    for start, end in spans:
        if start < last or any(start < g_end and g_start < end for g_start, g_end in guarded):
            continue
        parts.append(text[last:start])
        parts.append(replacement)
        last = end
    parts.append(text[last:])
    return "".join(parts)


def scrub(text: str, replacement: str = NEUTRAL_BRAND, *, html: bool = False) -> str:
    """`text` with the internal name replaced in prose (HTML-aware when `html`)."""
    if not text:
        return text
    if html:
        return _replace(text, escape(replacement, quote=False), PROTECTED_HTML)
    return _replace(text, replacement, PROTECTED_PLAIN)


def replace_everywhere(text: str, replacement: str) -> str:
    """Owner-confirmed rewrite of stored text (also inside handles; links stay untouched)."""
    return _replace(text, replacement, re.compile(_URL, re.IGNORECASE))


_EDGE = " \t\n-–—|:·،,"


def clean_name(name: str | None, brand: str | None) -> str | None:
    """A short display name without the internal name: it becomes the configured brand, or
    disappears when there is none. None when nothing readable is left."""
    if not name:
        return None
    if not contains_internal(name):
        return name
    shown = configured_brand(brand)
    cleaned = " ".join(_replace(name, f" {shown} " if shown else " ", None).split())
    cleaned = cleaned.strip(_EDGE)
    if not cleaned or not any(unicodedata.category(c)[0] in "LN" for c in cleaned):
        return shown
    return cleaned


class InternalNameError(ValueError):
    """A new visible Admin name or text names the project (Issue #93); never saved."""

    code = INTERNAL_NAME_CODE

    def __init__(self) -> None:
        super().__init__(INTERNAL_NAME_CODE)


def refuse_internal(value: Any) -> Any:
    """Input validator: a new name or text with any spelling or fragment is refused."""
    if isinstance(value, str) and contains_internal(value, strict=True):
        raise InternalNameError()
    return value


def refuse_internal_in(value: Any, key: str = "") -> None:
    """Refuse a whole new configuration (dicts, lists, models) that names the project in any
    visible text. Link targets (`…url` fields, http(s) values) are not visible text."""
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    if isinstance(value, dict):
        for name, item in value.items():
            refuse_internal_in(item, str(name))
    elif isinstance(value, list | tuple):
        for item in value:
            refuse_internal_in(item, key)
    elif isinstance(value, str) and not (
        key.endswith("url") or value.startswith(("https://", "http://", "tg://"))
    ):
        refuse_internal(value)
