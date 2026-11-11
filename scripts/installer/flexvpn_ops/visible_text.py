"""Issue #93: the internal project name never appears in a Telegram message of the server tools.

Same detector as backend/src/flexvpn/brand_guard.py (the server tools are standard library only,
English-only and run without the backend package, so non-ASCII letters are built from code
points). `tests/test_visible_text.py` checks that both agree on the shared vectors in
backend/tests/internal_name_vectors.json, so the manager detects the name exactly like the bot,
the Admin and the payment page.
"""

from __future__ import annotations

import re
import unicodedata

# Look-alike letters (Cyrillic, Greek, symbols) and Arabic letter forms, folded before matching.
_LOOKALIKE = {
    chr(code): target if isinstance(target, str) else chr(target)
    for code, target in (
        (0x0430, "a"),
        (0x0435, "e"),
        (0x0451, "e"),
        (0x0454, "e"),
        (0x043E, "o"),
        (0x0440, "p"),
        (0x0441, "c"),
        (0x0445, "x"),
        (0x0455, "s"),
        (0x0456, "i"),
        (0x04CF, "l"),
        (0x0475, "v"),
        (0x03BD, "v"),
        (0x03BF, "o"),
        (0x03C1, "p"),
        (0x03C7, "x"),
        (0x03B5, "e"),
        (0x03B9, "i"),
        (0x03DD, "f"),
        (0x0192, "f"),
        (0x01C0, "l"),
        (0x00D7, "x"),
        (0x2179, "x"),
        (0x0643, 0x06A9),
        (0x06AA, 0x06A9),
        (0x064A, 0x06CC),
        (0x0649, 0x06CC),
        (0x0626, 0x06CC),
    )
}
_TATWEEL = chr(0x0640)

# Between words (and, guarded by word boundaries, letters); _JOIN: inside one word only.
_SEP = r"[\s\-_.\u00b7*'\u2019/\\|]"
_JOIN = r"[\-_.\u00b7*'\u2019/\\|]"
_LATIN_WORD = rf"f{_SEP}{{0,2}}[l1i|]{_SEP}{{0,2}}[e3]{_SEP}{{0,2}}x"
_LATIN_PART = rf"f{_JOIN}{{0,2}}[l1i|]{_JOIN}{{0,2}}[e3]{_JOIN}{{0,2}}x"
_PERSIAN_STEM = rf"\u0641{_JOIN}{{0,2}}\u0644{_JOIN}{{0,2}}\u06a9{_JOIN}{{0,2}}\u0633"
_PERSIAN_WORD = rf"\u0641{_SEP}{{0,2}}\u0644{_SEP}{{0,2}}\u06a9{_SEP}{{0,2}}\u0633"
_SUFFIX = (
    rf"(?:{_SEP}{{0,3}}(?:v{_SEP}{{0,2}}p{_SEP}{{0,2}}n|o{_SEP}{{0,2}}[s5]|360"
    rf"|\u0648{_SEP}{{0,2}}\u06cc{_SEP}{{0,2}}\u067e{_SEP}{{0,2}}\u06cc{_SEP}{{0,2}}\u0627{_SEP}{{0,2}}\u0646))?"
)
INTERNAL_NAME = re.compile(
    rf"(?<![a-z0-9]){_LATIN_WORD}{_SUFFIX}(?![a-z])|(?<![\u0600-\u06ff]){_PERSIAN_WORD}{_SUFFIX}"
)
INTERNAL_FRAGMENT = re.compile(rf"{_LATIN_PART}|{_PERSIAN_STEM}")


def fold(text: str) -> str:
    """Comparison skeleton: NFKD without marks, casefolded, look-alikes mapped, no joiners."""
    out: list[str] = []
    for character in text:
        if character == _TATWEEL or unicodedata.category(character) == "Cf":
            continue
        for part in unicodedata.normalize("NFKD", character):
            if unicodedata.category(part) in ("Mn", "Me"):
                continue
            out.extend(_LOOKALIKE.get(lowered, lowered) for lowered in part.casefold())
    return "".join(out)


def contains_internal(text: str | None, *, strict: bool = False) -> bool:
    """Whether `text` names the project (as a word; `strict` also catches any fragment)."""
    if not text:
        return False
    folded = fold(text)
    if INTERNAL_NAME.search(folded):
        return True
    return bool(strict and INTERNAL_FRAGMENT.search(folded))
