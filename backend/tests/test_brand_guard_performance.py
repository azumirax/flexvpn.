"""brand_guard cost bounds: the trigger-character pre-check and the linear protected-span scan.

Both are pure optimizations; these tests pin that they change no result. The reference below is
the protected-span alternation exactly as it was compiled before (one regular expression), run
on generated text against `brand_guard.protected_spans`, and the scrub built on it.
"""

import random
import re
import sys
import time
import unicodedata

import pytest

from flexvpn import brand_guard

_URL = r"(?:[a-z][a-z0-9+.\-]*://|www\.|t\.me/|telegram\.me/)[^\s<>\"']+"
_EMAIL = r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+"
_HANDLE = r"(?<![\w@])@[A-Za-z0-9_]{3,32}"
REFERENCE = {
    brand_guard.PROTECT_PLAIN: re.compile(rf"{_URL}|{_EMAIL}|{_HANDLE}", re.IGNORECASE),
    brand_guard.PROTECT_HTML: re.compile(
        rf"<(code|pre)\b[^>]*>.*?</\1\s*>|<[^>]*>|{_URL}|{_EMAIL}|{_HANDLE}",
        re.IGNORECASE | re.DOTALL,
    ),
    ("url",): re.compile(_URL, re.IGNORECASE),
}
INTERNAL = "Flex" + "VPN"  # two parts, so this file is no example of the leak itself
PIECES = [
    "a", "Z", "1", ".", "-", "+", "_", "@", ":", "/", "://", " ", "\n", "<", ">", '"', "'",
    "www.", "t.me/", "telegram.me/", "https://", "http", "<code>", "</code>", "<pre class=x>",
    "</pre >", "<CODE>", "</Code>", "<b>", "</b>", "<a href='", "x.com", "@shop_bot", "@ab",
    "mail@", "ex.org", "K", "ſ", "فلکس", "سلام", INTERNAL, "flex", "Flex OS", "é",
    "‌", "codex", "<codex>",
]  # fmt: skip


def generated(rng: random.Random, count: int) -> str:
    return "".join(rng.choice(PIECES) for _ in range(count))


def reference_scrub(text: str, replacement: str, protect: tuple[str, ...]) -> str:
    spans = brand_guard._spans(text, brand_guard.INTERNAL_NAME)
    if not spans:
        return text
    guarded = [m.span() for m in REFERENCE[protect].finditer(text)]
    parts, last = [], 0
    for start, end in spans:
        if start < last or any(start < g_end and g_start < end for g_start, g_end in guarded):
            continue
        parts += [text[last:start], replacement]
        last = end
    parts.append(text[last:])
    return "".join(parts)


@pytest.mark.parametrize("protect", list(REFERENCE))
def test_protected_spans_equal_the_reference_alternation(protect):
    rng = random.Random(93)
    for size in [0, 1, 2, 3, 5, 8, 13, 21, 40] * 600:
        text = generated(rng, size)
        expected = [m.span() for m in REFERENCE[protect].finditer(text)]
        assert brand_guard.protected_spans(text, protect) == expected, text


def test_scrub_equals_the_reference_scrub():
    rng = random.Random(1093)
    for size in [1, 3, 6, 12, 30] * 800:
        text = generated(rng, size)
        assert brand_guard.scrub(text, "Shop") == reference_scrub(
            text, "Shop", brand_guard.PROTECT_PLAIN
        ), text
        assert brand_guard.scrub(text, "<Shop>", html=True) == reference_scrub(
            text, "&lt;Shop&gt;", brand_guard.PROTECT_HTML
        ), text
        assert brand_guard.replace_everywhere(text, "Shop") == reference_scrub(
            text, "Shop", ("url",)
        ), text


def _skeleton_hit(character: str) -> bool:
    folded = brand_guard._fold_character(character)
    return "f" in folded or "ف" in folded


def test_trigger_characters_cover_unicode():
    """`TRIGGERS` is exactly the set of characters whose fold contains f or ف (both patterns
    need one), for this Python's Unicode database."""
    found = {chr(cp) for cp in range(sys.maxunicode + 1) if _skeleton_hit(chr(cp))}
    assert found == set(brand_guard.TRIGGERS), unicodedata.unidata_version


def test_pre_check_never_changes_a_result():
    rng = random.Random(7)
    for size in [1, 4, 9, 20] * 500:
        text = generated(rng, size)
        folded, _ = brand_guard.fold(text)
        word = bool(brand_guard.INTERNAL_NAME.search(folded))
        fragment = bool(brand_guard.INTERNAL_FRAGMENT.search(folded))
        assert brand_guard.contains_internal(text) is word, text
        assert brand_guard.contains_internal(text, strict=True) is (word or fragment), text
    clean = "سلام 👋 موجودی شما: ۱۲۰٬۰۰۰ تومان — plan 50 GB, 30 days"
    assert not brand_guard.may_name(clean)
    assert brand_guard.scrub(clean, "Shop") is clean
    persian = "موجودی کیف پول شما کافی است"  # «ف» passes the pre-check; the skeleton decides
    assert brand_guard.may_name(persian) and not brand_guard.contains_internal(persian)
    assert brand_guard.scrub(persian, "Shop") is persian


def test_skeleton_and_table_equal_the_character_fold():
    rng = random.Random(11)
    for size in [1, 5, 30] * 400:
        text = generated(rng, size) + "".join(chr(rng.randrange(0x20, 0x2FFFF)) for _ in range(5))
        folded, origin = brand_guard.fold(text)
        assert brand_guard.skeleton(text) == folded
        expected = [index for index, c in enumerate(text) for _ in brand_guard._fold_character(c)]
        assert origin == expected
    assert len(brand_guard._TABLE) <= brand_guard._FoldTable.MAX


@pytest.mark.parametrize(
    "unit",
    ["a", "<", "a.", "www.", "<code>", "<pre>", "@", "a@", "a@b", "x:", "-", "t.me/", "a b"],
)
def test_protected_scan_is_not_quadratic(unit):
    """The reference needs seconds on these runs; the scan must stay far below that."""
    text = INTERNAL + " " + unit * (60_000 // len(unit)) + " " + INTERNAL
    started = time.perf_counter()
    brand_guard.scrub(text, "Shop", html=True)
    brand_guard.scrub(text, "Shop")
    assert time.perf_counter() - started < 2.0


@pytest.mark.parametrize("unit", ["<code", "<pre", "<code<pre", "<CODE x"])
def test_block_openers_before_one_bracket_are_linear(unit):
    """Many `<code`/`<pre` openers before a single `>`: each opener used to search for the
    same `>` again (seconds at this size); one scan must stay far below that."""
    text = unit * (2_400_000 // len(unit)) + "></code></pre>"
    started = time.perf_counter()
    blocks = brand_guard._blocks(text)
    assert time.perf_counter() - started < 2.0
    first = re.match(r"<(code|pre)", text, re.IGNORECASE).group(1).lower()
    close = text.index(f"</{first}>") + len(f"</{first}>")
    assert blocks.next(0) == (0, close)  # what the reference alternation matches first
