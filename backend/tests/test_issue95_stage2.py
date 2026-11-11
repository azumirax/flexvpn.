"""Issue #95 stage 2: compact order/payment history list."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

from stage55_previews import ACTOR, _callback, _run

from flexvpn.customer_history import HistoryItem
from flexvpn.telegram_bot.routers import history


def _item(kind: str, state: str, source: str = "order") -> HistoryItem:
    return HistoryItem(uuid4(), source, kind, 1_200_000, datetime(2026, 11, 8, tzinfo=UTC), state)


def test_history_list_is_compact_grouped_and_never_repeats_summaries_on_buttons():
    items = [
        _item("purchase", "awaiting"),
        _item("renewal", "delivered"),
        _item("gift_purchase", "rejected"),
        _item("purchase", "in_review"),
        _item("topup", "paid", "topup"),
    ]
    domain = SimpleNamespace(history_page=MagicMock(return_value=(items, True)))
    shot = _run(history, lambda: history.render_list(_callback("oh:a:1"), ACTOR, domain, "a", 1))
    assert [history._group(item) for item in items] == [
        "action",
        "done",
        "failed",
        "pending",
        "done",
    ]
    # One summary line per item with its kind, amount and state; numbering follows the page.
    for index, label in zip(
        range(9, 14), ("خرید", "تمدید", "خرید هدیه", "خرید", "شارژ"), strict=True
    ):
        assert f"{index}. {label}" in shot.text
    assert shot.text.count("120,000 تومان") == len(items)
    for state in ("در انتظار واریز", "تحویل شد", "رد شد", "رسید در حال بررسی", "شارژ شد"):
        assert state in shot.text
    assert "صفحه 2" in shot.text
    rows = shot.markup.inline_keyboard
    numbers = [b for row in rows[:2] for b in row]
    # Detail buttons are short numbers (4 per row) that open the unchanged detail callbacks.
    assert [len(row) for row in rows[:2]] == [4, 1]
    assert all(b.text.lstrip("💳✅❌⏳ ").isdigit() for b in numbers)
    assert numbers[0].callback_data.startswith("oh-o:") and numbers[0].style == "primary"
    assert numbers[4].callback_data.startswith("oh-t:") and numbers[4].callback_data.endswith(":a1")
    assert all(b.style is None for b in numbers[1:])
    # Paging, filters and the way back are kept.
    callbacks = [b.callback_data for row in rows for b in row]
    assert {"oh:a:0", "oh:a:2", "oh:o:0", "oh:t:0", "nav:home"} <= set(callbacks)


def test_empty_history_keeps_its_message_and_way_back():
    domain = SimpleNamespace(history_page=MagicMock(return_value=([], False)))
    shot = _run(
        history, lambda: history.render_list(_callback("menu:history"), ACTOR, domain, "a", 0)
    )
    assert "هنوز سفارش یا درخواست شارژی ثبت نکرده‌اید" in shot.text
    assert "nav:home" in [b.callback_data for row in shot.markup.inline_keyboard for b in row]


def test_home_over_the_same_image_edits_only_caption_and_keyboard(monkeypatch):
    """Item 10: a photo screen already showing this exact image keeps its media
    (editMessageCaption); a different image is still replaced with editMessageMedia."""
    import asyncio
    from unittest.mock import AsyncMock

    from aiogram.types import CallbackQuery, Message

    from flexvpn.telegram_bot import ui
    from flexvpn.telegram_bot.media_cache import Photo, PhotoCache

    cache = PhotoCache()
    monkeypatch.setattr(ui, "photos", cache)

    def sent(unique):
        message = MagicMock(spec=Message)
        message.photo = [SimpleNamespace(file_id=f"F-{unique}", file_unique_id=unique)]
        return message

    def callback(shown):
        message = sent(shown) if shown else MagicMock(spec=Message)
        if not shown:
            message.photo = None
        message.edit_media = AsyncMock(return_value=sent("U1"))
        message.edit_caption = AsyncMock(return_value=True)
        event = MagicMock(spec=CallbackQuery)
        event.message, event.answer = message, AsyncMock()
        return event

    photo = Photo(("dashboard", "same"), lambda: b"png")
    first = callback(None)  # a text screen: the photo is uploaded once
    asyncio.run(ui.dashboard_message(first, caption="c", image=photo, reply_markup=None))
    assert first.message.edit_media.await_count == 1
    assert cache.unique_ids.get(photo.key) == "U1"

    again = callback("U1")  # Home over Home with unchanged values
    asyncio.run(ui.dashboard_message(again, caption="c2", image=photo, reply_markup=None))
    assert again.message.edit_caption.await_count == 1
    assert again.message.edit_media.await_count == 0

    other = callback("U0")  # a different (older) image: the media is replaced
    asyncio.run(ui.dashboard_message(other, caption="c", image=photo, reply_markup=None))
    assert other.message.edit_media.await_count == 1
    assert other.message.edit_caption.await_count == 0


def test_home_title_prefers_admin_title_then_single_channel_then_brand(monkeypatch):
    """Item 9: «داشبورد» is replaced by the Admin title, the one active channel or the brand;
    several channels never pick one, and an internal-name title is never shown."""
    from flexvpn import bot_content
    from flexvpn.telegram_bot import domain

    state = {"texts": {}, "channels": [], "brand": SimpleNamespace(name="", configured=False)}

    def channel(title, *, enabled=True, archived=False, chat_id=-100):
        return {
            "chat_id": chat_id,
            "title": title,
            "join_url": "https://t.me/example",
            "enabled": enabled,
            "archived": archived,
        }

    monkeypatch.setattr(
        bot_content,
        "current_content",
        lambda _s: (None, SimpleNamespace(texts=state["texts"])),
    )
    monkeypatch.setattr(
        domain,
        "latest_configuration",
        lambda _s, _k: SimpleNamespace(settings={"channels": state["channels"]}),
    )
    monkeypatch.setattr(domain, "current_brand", lambda _s: state["brand"])

    assert domain.home_title(None) == ("", False)  # neutral «داشبورد»
    state["brand"] = SimpleNamespace(name="Nova", configured=True)
    assert domain.home_title(None) == ("Nova", False)
    state["channels"] = [channel("کانال نوا"), channel("قدیمی", archived=True, chat_id=-101)]
    assert domain.home_title(None) == ("کانال نوا", False)
    state["channels"].append(channel("دوم", chat_id=-102))
    assert domain.home_title(None) == ("Nova", False)  # two active channels: never guessed
    state["texts"] = {"dashboard_title": bot_content.TEXTS["dashboard_title"].default}
    assert domain.home_title(None) == ("Nova", False)  # the saved default is not custom
    state["texts"] = {"dashboard_title": "{{emoji:star}} فروشگاه من"}
    assert domain.home_title(None) == ("فروشگاه من", True)
    state["texts"] = {"dashboard_title": "FlexVPN"}
    assert domain.home_title(None)[0] != "FlexVPN"
