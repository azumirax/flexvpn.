"""P5 Part 3 (owner decision C): compact Home buttons that fit a narrow iPhone row."""

from flexvpn.bot_appearance import DEFAULT_EMOJIS, EffectiveEmoji
from flexvpn.telegram_bot.dashboard import DashboardStats
from flexvpn.telegram_bot.domain import DashboardView
from flexvpn.telegram_bot.routers.common import MAIN_MENU_EMOJI_KEYS, main_menu_rows

# Longest label text (after the emoji) in a two-button row. "سرویس‌های من / تمدید" (20
# characters) was clipped on the owner's iPhone; the other labels (≤ 12) were not.
MAX_TWO_COLUMN = 12


def _rows(**flags: bool) -> list[list[tuple[str, str]]]:
    emoji = {
        key: EffectiveEmoji(key, DEFAULT_EMOJIS[key][0], None, None, None, True)
        for key in MAIN_MENU_EMOJI_KEYS
    }
    view = DashboardView(DashboardStats(0, 0, 0), **flags)
    return [
        [(button.text, button.callback_data or "") for button in row]
        for row in main_menu_rows(view, emoji)
    ]


def test_home_keyboard_snapshot_keeps_callbacks_and_short_labels():
    rows = _rows(test_available=True, emoji_admin=False)
    fallback = {key: DEFAULT_EMOJIS[key][0] for key in MAIN_MENU_EMOJI_KEYS}
    assert rows[0] == [(f"{fallback['buy']} خرید سرویس", "menu:buy")]
    assert rows[1] == [
        (f"{fallback['service']} سرویس‌ها", "menu:services"),
        (f"{fallback['wallet']} کیف پول", "menu:wallet"),
    ]
    callbacks = [callback for row in rows for _, callback in row]
    assert callbacks.count("menu:services") == 1 and callbacks.count("menu:wallet") == 1
    assert "تمدید" not in " ".join(text for row in rows for text, _ in row)
    # Stage 5.5 (#86): the exact Home hierarchy.
    assert callbacks == [
        "menu:buy",
        "menu:services",
        "menu:wallet",
        "menu:test",
        "menu:history",
        "menu:support",
        "menu:more",
    ]


def test_every_two_column_label_fits_a_narrow_phone():
    for flags in (
        {"test_available": True, "emoji_admin": False},
        {"test_available": False, "emoji_admin": True},
    ):
        for row in _rows(**flags):
            assert len(row) <= 2
            if len(row) == 2:
                for text, _ in row:
                    label = text.split(" ", 1)[1]
                    assert len(label) <= MAX_TWO_COLUMN, label
