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
from bisect import bisect_left, bisect_right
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

# Every character whose `fold` contains "f" or "ف": each pattern above starts with one of the two
# and `fold` maps characters one by one, so a text without any of these cannot name the project
# and skips folding and matching (most visible text). Generated from the whole Unicode range;
# `test_trigger_characters_cover_unicode` recomputes it, so a Unicode update cannot go unnoticed.
TRIGGERS = frozenset(
    "FfƑƒϜϝفᶠḞḟ℉ℱ℻⒡Ⓕⓕ"
    "㎊㎋㎌㎙ꟳﬀﬁﬂﬃﬄﰭﰮﰯﰰﰱ"
    "ﰲﱼﱽﲾﲿﳀﳁﵼﵽﷁﻑﻒﻓﻔＦ"
    "ｆ\U0001d405\U0001d41f\U0001d439\U0001d453\U0001d46d\U0001d487\U0001d4bb\U0001d4d5"
    "\U0001d4ef\U0001d509\U0001d523\U0001d53d\U0001d557\U0001d571\U0001d58b\U0001d5a5\U0001d5bf"
    "\U0001d5d9\U0001d5f3\U0001d60d\U0001d627\U0001d641\U0001d65b\U0001d675\U0001d68f\U0001d7ca"
    "\U0001d7cb\U0001ee10\U0001ee30\U0001ee70\U0001ee90\U0001eeb0\U0001f115\U0001f135"
)


def may_name(text: str) -> bool:
    """False when `text` certainly does not name the project (no character folds to f/ف)."""
    return not TRIGGERS.isdisjoint(text)


def _fold_character(character: str) -> str:
    if character in _DROPPED or unicodedata.category(character) == "Cf":
        return ""
    out: list[str] = []
    for part in unicodedata.normalize("NFKD", character):
        if unicodedata.category(part) in ("Mn", "Me"):
            continue
        for lowered in part.casefold():
            out.append(_LOOKALIKE.get(lowered, lowered))
    return "".join(out)


class _FoldTable(dict[int, str]):
    """`str.translate` table of `_fold_character`, filled on first use of each character.

    `fold` maps every character on its own, so the skeleton is `text.translate(_TABLE)` (C
    speed). Bounded: past MAX entries a character is folded each time and not stored."""

    MAX = 8192

    def __missing__(self, code: int) -> str:
        value = _fold_character(chr(code))
        if len(self) < self.MAX:
            self[code] = value
        return value


_TABLE = _FoldTable()


def skeleton(text: str) -> str:
    """The comparison skeleton alone (`fold(text)[0]`), without the origin positions."""
    return text.translate(_TABLE)


def fold(text: str) -> tuple[str, list[int]]:
    """Comparison skeleton of `text` and, per skeleton character, its index in `text`."""
    out: list[str] = []
    origin: list[int] = []
    for index, character in enumerate(text):
        folded = _TABLE[ord(character)]
        out.append(folded)
        origin.extend([index] * len(folded))
    return "".join(out), origin


def _spans(text: str, pattern: re.Pattern[str]) -> list[tuple[int, int]]:
    if not may_name(text) or pattern.search(skeleton(text)) is None:
        return []  # the common case: no match, so no origin positions are needed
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
    if not text or not may_name(text):
        return False
    folded = skeleton(text)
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


def _replace(text: str, replacement: str, protect: tuple[str, ...]) -> str:
    spans = _spans(text, INTERNAL_NAME)
    if not spans:
        return text
    guarded = protected_spans(text, protect)
    parts: list[str] = []
    last = 0
    index = 0  # both lists are sorted: one merge pass instead of comparing every pair
    for start, end in spans:
        while index < len(guarded) and guarded[index][1] <= start:
            index += 1
        if start < last or (index < len(guarded) and guarded[index][0] < end):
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
        return _replace(text, escape(replacement, quote=False), PROTECT_HTML)
    return _replace(text, replacement, PROTECT_PLAIN)


def replace_everywhere(text: str, replacement: str) -> str:
    """Owner-confirmed rewrite of stored text (also inside handles; links stay untouched)."""
    return _replace(text, replacement, ("url",))


# Never rewritten: changing them would break a link, address, username or markup. These are
# the spans of the leftmost-first alternation, in this order (`re.IGNORECASE`, HTML adds the first
# two with `re.DOTALL`):
#   <(code|pre)\b[^>]*>.*?</\1\s*>  |  <[^>]*>  |
#   (?:[a-z][a-z0-9+.\-]*://|www\.|t\.me/|telegram\.me/)[^\s<>"']+  |
#   [\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+  |  (?<![\w@])@[A-Za-z0-9_]{3,32}
# That expression, run as one regular expression, retries its unbounded parts from every start
# position and is quadratic on long runs ("aaaa…", "<<<<…", "a.a.a.…"). `protected_spans` finds
# the same spans in O(n log n): every piece below is a bounded or a run-at-once pattern, and
# where an alternative can start is looked up instead of retried.
PROTECT_PLAIN = ("url", "email", "handle")
PROTECT_HTML = ("block", "tag", "url", "email", "handle")
_RUN = re.compile(r"[^\s<>\"']+")  # a URL ends where this run ends
_RUN_CHAR = re.compile(r"[^\s<>\"']")
_SCHEME_RUN = re.compile(r"[a-z0-9+.\-]+", re.IGNORECASE)
_SCHEME_START = re.compile(r"[a-z]", re.IGNORECASE)
_FIXED = re.compile(r"(?=(?:www\.|t\.me/|telegram\.me/))", re.IGNORECASE)
_FIXED_AT = re.compile(r"www\.|t\.me/|telegram\.me/", re.IGNORECASE)
_LOCAL_RUN = re.compile(r"[\w.+\-]+", re.IGNORECASE)
_DOMAIN = re.compile(r"@[\w\-]+(?:\.[\w\-]+)+", re.IGNORECASE)
_HANDLE = re.compile(r"(?<![\w@])@[A-Za-z0-9_]{3,32}", re.IGNORECASE)
_OPEN = re.compile(r"<(code|pre)\b", re.IGNORECASE)
_CLOSE = re.compile(r"</(code|pre)\s*>", re.IGNORECASE)


class _Starts:
    """Sorted candidate (start, end) pairs; `next(pos)` is the first with start >= pos."""

    def __init__(self, items: list[tuple[int, int]]) -> None:
        self.items = items
        self.keys = [start for start, _ in items]

    def next(self, pos: int) -> tuple[int, int] | None:
        index = bisect_left(self.keys, pos)
        return self.items[index] if index < len(self.items) else None


class _Runs:
    """Runs (first, stop, end): a match may start anywhere in [first, stop) and ends at `end`."""

    def __init__(self, items: list[tuple[int, int, int]]) -> None:
        self.items = items
        self.stops = [stop for _, stop, _ in items]

    def next(self, pos: int) -> tuple[int, int] | None:
        index = bisect_right(self.stops, pos)
        if index == len(self.items):
            return None
        first, _, end = self.items[index]
        return max(first, pos), end


def _url(text: str) -> tuple[_Starts, _Runs]:
    run_ends = [(m.start(), m.end()) for m in _RUN.finditer(text)]
    run_starts = [start for start, _ in run_ends]

    def run_end(position: int) -> int:
        return run_ends[bisect_right(run_starts, position) - 1][1]

    def has_tail(position: int) -> bool:
        return _RUN_CHAR.match(text, position) is not None

    fixed: list[tuple[int, int]] = []
    for match in _FIXED.finditer(text):
        prefix = _FIXED_AT.match(text, match.start())
        if prefix is not None and has_tail(prefix.end()):
            fixed.append((match.start(), run_end(match.start())))
    letters = [m.start() for m in _SCHEME_START.finditer(text)]
    scheme: list[tuple[int, int, int]] = []
    for run in _SCHEME_RUN.finditer(text):
        stop = run.end()
        if text.startswith("://", stop) and has_tail(stop + 3):
            # Any letter of the run can start the scheme; split the run at its first letter.
            index = bisect_left(letters, run.start())
            if index < len(letters) and letters[index] < stop:
                scheme.append((letters[index], stop, run_end(stop)))
    return _Starts(fixed), _SchemeRuns(scheme, letters)


class _SchemeRuns(_Runs):
    """A scheme starts at a letter (`[a-z]`), not at any character of its run."""

    def __init__(self, items: list[tuple[int, int, int]], letters: list[int]) -> None:
        super().__init__(items)
        self.letters = letters

    def next(self, pos: int) -> tuple[int, int] | None:
        index = bisect_right(self.stops, pos)
        while index < len(self.items):
            first, stop, end = self.items[index]
            letter = bisect_left(self.letters, max(first, pos))
            if letter < len(self.letters) and self.letters[letter] < stop:
                return self.letters[letter], end
            index += 1
        return None


def _email(text: str) -> _Runs:
    runs: list[tuple[int, int, int]] = []
    for run in _LOCAL_RUN.finditer(text):
        domain = _DOMAIN.match(text, run.end())
        if domain is not None:
            runs.append((run.start(), run.end(), domain.end()))
    return _Runs(runs)


def _blocks(text: str) -> _Starts:
    closes: dict[str, list[tuple[int, int]]] = {"code": [], "pre": []}
    for match in _CLOSE.finditer(text):
        closes[match.group(1).lower()].append(match.span())
    starts = {name: [start for start, _ in items] for name, items in closes.items()}
    blocks: list[tuple[int, int]] = []
    gt = -1
    for match in _OPEN.finditer(text):
        name = match.group(1).lower()
        if gt < match.end():
            # openers come in order, so the first `>` after an earlier opener is still the
            # first one after this opener while it lies past it: each character is scanned
            # once, even for many openers before one `>`
            gt = text.find(">", match.end())
        if gt < 0:
            break  # no later opening tag can be closed either
        index = bisect_left(starts[name], gt + 1)
        if index < len(starts[name]):
            blocks.append((match.start(), closes[name][index][1]))
    return _Starts(blocks)


def _tags(text: str) -> _Starts:
    tags: list[tuple[int, int]] = []
    gt = -1
    for index, character in enumerate(text):
        if character == "<":
            if gt <= index:
                gt = text.find(">", index + 1)
                if gt < 0:
                    break
            tags.append((index, gt + 1))
    return _Starts(tags)


def protected_spans(text: str, kinds: tuple[str, ...]) -> list[tuple[int, int]]:
    """Spans of links, e-mail addresses, @usernames (and with HTML, tags and code blocks), as
    the leftmost-first alternation described above finds them."""
    finders: list[Any] = []
    for kind in kinds:
        if kind == "url":
            finders.extend(_url(text))  # one alternative: either prefix form ends the same
        elif kind == "email":
            finders.append(_email(text))
        elif kind == "handle":
            finders.append(_Starts([m.span() for m in _HANDLE.finditer(text)]))
        elif kind == "block":
            finders.append(_blocks(text))
        elif kind == "tag":
            finders.append(_tags(text))
    spans: list[tuple[int, int]] = []
    pos = 0
    while pos < len(text):
        best: tuple[int, int] | None = None
        for finder in finders:
            found = finder.next(pos)
            if found is not None and (best is None or found[0] < best[0]):
                best = found  # equal starts keep the earlier alternative
        if best is None:
            break
        spans.append(best)
        pos = best[1]
    return spans


_EDGE = " \t\n-–—|:·،,"


def clean_name(name: str | None, brand: str | None) -> str | None:
    """A short display name without the internal name: it becomes the configured brand, or
    disappears when there is none. None when nothing readable is left."""
    if not name:
        return None
    if not contains_internal(name):
        return name
    shown = configured_brand(brand)
    cleaned = " ".join(_replace(name, f" {shown} " if shown else " ", ()).split())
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
