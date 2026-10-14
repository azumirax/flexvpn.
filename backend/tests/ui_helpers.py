"""Helpers for asserting on native Telegram screens independent of semantic icons."""

import unicodedata


def plain(label: str) -> str:
    """A button label without its leading Unicode-fallback icon (P2 semantic icons)."""
    head, _, rest = label.partition(" ")
    if rest and head and all(unicodedata.category(char)[0] in "SCMZ" for char in head):
        return rest
    return label
