"""P2 native Telegram UX: transitions, acknowledgements, membership popup, presentation,
Premium emoji fallback, button styles, dashboard legibility and optional Rich Messages."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNotFound
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from flexvpn.bot_appearance import DEFAULT_EMOJIS, EffectiveEmoji
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot import ui
from flexvpn.telegram_bot.dashboard import (
    DASHBOARD_VERSION,
    DashboardStats,
    _face,
    _shape,
    _text_mask,
    render_png,
    visual_runs,
)
from flexvpn.telegram_bot.media_cache import Photo, PhotoCache
from flexvpn.telegram_bot.preferences import modes

ACTOR = VerifiedCustomerPrincipal(uuid4())


def run(coroutine):
    """Run a bot flow and its background screen clean-up to completion."""

    async def complete():
        result = await coroutine
        await ui.settle()
        return result

    return asyncio.run(complete())


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    ui.reset_state()
    modes.clear()
    p.appearance.reset()
    monkeypatch.setattr(ui, "photos", PhotoCache())
    yield
    ui.reset_state()
    modes.clear()
    p.appearance.reset()


def bad(text: str) -> TelegramBadRequest:
    return TelegramBadRequest(method=MagicMock(), message=text)


def message(*, photo: bool, message_id: int = 10, chat: int = 501) -> MagicMock:
    item = MagicMock(spec=Message)
    item.photo = [SimpleNamespace(file_id="old")] if photo else None
    item.chat = SimpleNamespace(id=chat)
    item.message_id = message_id
    item.edit_text = AsyncMock(return_value=item)
    item.edit_caption = AsyncMock()
    item.edit_media = AsyncMock(return_value=item)
    item.edit_reply_markup = AsyncMock()
    item.delete = AsyncMock()
    sent = MagicMock(spec=Message)
    sent.message_id = message_id + 1
    sent.photo = None
    item.answer = AsyncMock(return_value=sent)
    item.answer_photo = AsyncMock(return_value=sent)
    item.answer_rich = AsyncMock(return_value=sent)
    return item


def callback(source: MagicMock, callback_id: str = "cb-1") -> MagicMock:
    event = MagicMock(spec=CallbackQuery)
    event.id = callback_id
    event.message = source
    event.answer = AsyncMock()
    return event


def premium(**ids: str) -> None:
    """Install an emoji snapshot with Premium IDs for some keys (as the Admin would map)."""
    snapshot = {
        key: EffectiveEmoji(key, fallback, ids.get(key), ids.get(key), ids.get(key), True)
        for key, (fallback, _) in DEFAULT_EMOJIS.items()
    }
    p.appearance._emoji = snapshot
    p.appearance._loaded_at = float("inf")


# -- U04: the Home dashboard photo never survives on a text screen --------------------------


def test_photo_screen_to_text_sends_new_text_and_retires_the_photo():
    home = message(photo=True)
    event = callback(home)
    run(ui.edit_or_send(event, "<b>حساب</b>", None))
    home.edit_caption.assert_not_awaited()  # the old bug: caption edit kept the photo
    home.edit_text.assert_not_awaited()
    home.answer.assert_awaited_once()
    home.delete.assert_awaited_once()
    event.answer.assert_awaited_once_with()


def test_text_screen_is_edited_in_place_and_text_to_photo_uses_edit_media():
    text = message(photo=False)
    run(ui.edit_or_send(callback(text), "متن", None))
    text.edit_text.assert_awaited_once()
    text.answer.assert_not_awaited()
    screen = message(photo=False, message_id=20)
    photo = Photo(("dashboard", DASHBOARD_VERSION, "k"), lambda: b"png")
    run(ui.dashboard_message(callback(screen, "cb-2"), caption="c", image=photo, reply_markup=None))
    screen.edit_media.assert_awaited_once()
    screen.delete.assert_not_awaited()


def test_retired_photo_that_cannot_be_deleted_loses_its_keyboard():
    home = message(photo=True)
    home.delete = AsyncMock(side_effect=bad("message can't be deleted for everyone"))
    run(ui.edit_or_send(callback(home), "متن", None))
    home.edit_reply_markup.assert_awaited_once_with(reply_markup=None)


def test_deleted_or_uneditable_message_still_shows_the_next_screen():
    gone = message(photo=False)
    gone.edit_text = AsyncMock(side_effect=bad("message to edit not found"))
    gone.delete = AsyncMock(side_effect=bad("message to delete not found"))
    gone.edit_reply_markup = AsyncMock(side_effect=bad("message to edit not found"))
    result = run(ui.edit_or_send(callback(gone), "متن", None))
    assert result is gone.answer.return_value
    gone.answer.assert_awaited_once()


def test_unchanged_screen_is_not_resent():
    same = message(photo=False)
    same.edit_text = AsyncMock(side_effect=bad("message is not modified"))
    run(ui.edit_or_send(callback(same), "متن", None))
    same.answer.assert_not_awaited()
    same.delete.assert_not_awaited()


def test_rapid_double_tap_on_home_leaves_one_live_screen_and_answers_both():
    home = message(photo=True)

    async def slow_send(*_args, **_kwargs):
        await asyncio.sleep(0.01)
        return home.answer.return_value

    home.answer.side_effect = slow_send
    first, second = callback(home, "a"), callback(home, "b")

    async def taps():
        await asyncio.gather(
            ui.edit_or_send(first, "کیف پول", None), ui.edit_or_send(second, "حساب", None)
        )

    run(taps())
    assert home.answer.await_count == 1 and home.delete.await_count == 1
    first.answer.assert_awaited_once()
    second.answer.assert_awaited_once()


def test_screens_of_different_chats_are_not_serialized():
    order: list[int] = []

    def chat_message(chat: int) -> MagicMock:
        item = message(photo=False, chat=chat)

        async def edit(*_args, **_kwargs):
            order.append(chat)
            await asyncio.sleep(0.02 if chat == 1 else 0)
            order.append(chat)
            return item

        item.edit_text = AsyncMock(side_effect=edit)
        return item

    async def both():
        await asyncio.gather(
            ui.edit_or_send(callback(chat_message(1), "x"), "a", None),
            ui.edit_or_send(callback(chat_message(2), "y"), "b", None),
        )

    run(both())
    assert order == [1, 2, 2, 1]  # chat 2 finished while chat 1 was still waiting


# -- exactly-once callback answers and the membership popup (U05) ---------------------------


def test_alert_answered_first_wins_and_screen_update_does_not_answer_again():
    screen = message(photo=False)
    event = callback(screen)

    async def flow():
        await ui.answer(event, "هشدار", show_alert=True)
        await ui.edit_or_send(event, "متن", None)

    run(flow())
    event.answer.assert_awaited_once_with("هشدار", show_alert=True)


def _membership(monkeypatch, verified: bool):
    from flexvpn.customer_controls import ChannelConfiguration
    from flexvpn.telegram_bot.routers import common

    async def verify(*_args, **_kwargs):
        return "member" if verified else "not_member"

    monkeypatch.setattr(common, "check_telegram_membership", verify)
    domain = SimpleNamespace(
        engine=None, channel_configuration=MagicMock(return_value=ChannelConfiguration())
    )
    return common, domain


def test_unjoined_button_press_gets_one_native_popup_then_the_gate(monkeypatch):
    common, domain = _membership(monkeypatch, verified=False)
    screen = message(photo=True)  # pressed on the Home photo
    event = callback(screen)
    allowed = run(common.ensure_current_membership(event, object(), domain, ACTOR))
    assert allowed is False
    event.answer.assert_awaited_once_with(common.MEMBERSHIP_ALERT, show_alert=True)
    text = screen.answer.await_args.args[0]
    markup = screen.answer.await_args.kwargs["reply_markup"]
    assert "عضویت در کانال" in text and "عضو شدم" in text
    recheck = [b for row in markup.inline_keyboard for b in row][-1]
    assert recheck.callback_data == "membership:recheck" and recheck.style == "success"
    screen.delete.assert_awaited_once()  # the Home photo does not stay behind the gate


def test_start_message_gets_the_gate_without_a_popup(monkeypatch):
    common, domain = _membership(monkeypatch, verified=False)
    start = MagicMock(spec=Message)
    start.chat = SimpleNamespace(id=9)
    start.answer = AsyncMock(return_value=SimpleNamespace(message_id=3))
    assert not run(common.ensure_current_membership(start, object(), domain, ACTOR))
    start.answer.assert_awaited_once()
    assert "عضویت در کانال" in start.answer.await_args.args[0]


def test_member_navigation_shows_no_popup(monkeypatch):
    common, domain = _membership(monkeypatch, verified=True)
    event = callback(message(photo=False))
    assert run(common.ensure_current_membership(event, object(), domain, ACTOR))
    event.answer.assert_not_awaited()


def test_failed_recheck_explains_instead_of_silently_redrawing(monkeypatch):
    from flexvpn.telegram_bot.routers import start

    common, domain = _membership(monkeypatch, verified=False)
    event = callback(message(photo=False))
    run(start.membership_recheck(event, object(), ACTOR, domain))
    event.answer.assert_awaited_once_with(common.MEMBERSHIP_PENDING, show_alert=True)


def test_error_handler_never_answers_a_callback_twice():
    from flexvpn.telegram_bot.routers import fallback

    event = callback(message(photo=False), "err-1")
    run(ui.answer(event, "رسید پرداخت تأیید نشد.", show_alert=True))
    failure = SimpleNamespace(
        update=SimpleNamespace(update_id=1, callback_query=event), exception=RuntimeError("x")
    )
    run(fallback.unexpected_error(failure))
    event.answer.assert_awaited_once()
    # The alert could not show, so the chat says it: a failed tap never ends silently.
    assert "خطای موقتی" in event.message.answer.await_args.args[0]


def test_a_failed_tap_too_old_to_answer_is_reported_in_the_chat():
    from aiogram.exceptions import TelegramBadRequest

    from flexvpn.telegram_bot.routers import fallback

    event = callback(message(photo=False), "err-old")
    event.answer.side_effect = TelegramBadRequest(method=MagicMock(), message="query is too old")
    failure = SimpleNamespace(
        update=SimpleNamespace(update_id=2, callback_query=event, message=None),
        exception=RuntimeError("x"),
    )
    assert run(fallback.unexpected_error(failure)) is True
    event.message.answer.assert_awaited_once()

    fresh = callback(message(photo=False), "err-fresh")
    failure.update.callback_query = fresh
    run(fallback.unexpected_error(failure))
    fresh.answer.assert_awaited_once()  # the alert showed: no extra chat message
    fresh.message.answer.assert_not_awaited()


# -- U07/U08: Persian layout, escaping, bidi and Premium emoji ------------------------------


def test_screen_html_escapes_values_isolates_dates_and_keeps_codes_clean():
    when = p.ltr("1405/07/22 · 14:30")
    html = p.screen(
        p.Title("account", "حساب <کاربری>"),
        p.fields(
            p.Field("نام", "<script>"),
            p.Field("شناسه", p.Code("123456")),
            p.Field("عضویت از", when),
        ),
        p.note("یادداشت"),
    ).html()
    assert "&lt;script&gt;" in html and "<script>" not in html
    assert "<code>123456</code>" in html  # copyable value has no control characters inside
    assert f"{p.LRI}1405/07/22 · 14:30{p.PDI}" in html
    # Stage 5.5 (#86): a bold title and a blank line, never a drawn separator line.
    assert "<blockquote>" in html and "━" not in html and "</b>\n\n<blockquote>" in html
    lines = [line for line in html.replace("<blockquote>", "\n").split("\n") if line]
    persian = [line for line in lines if not line.startswith("</")]
    assert all(line.startswith(p.RLM) for line in persian)


def test_money_is_exact_with_latin_digits():
    assert p.toman(0) == "0"
    assert p.toman(12_500_000) == "1,250,000"
    assert p.toman(12_505) == "1,250.5"  # a rial remainder is shown, never rounded away
    assert ui.money_toman(10) == "1"


def test_semantic_emoji_use_premium_ids_with_unicode_fallback():
    assert p.icon("wallet") == "💰"
    button = ui.button("کیف پول", callback_data="menu:wallet", icon="wallet", style="primary")
    assert button.text == "💰 کیف پول" and button.icon_custom_emoji_id is None
    premium(wallet="5368324170671202286")
    assert p.icon("wallet") == '<tg-emoji emoji-id="5368324170671202286">💰</tg-emoji>'
    button = ui.button("کیف پول", callback_data="menu:wallet", icon="wallet", style="primary")
    # Telegram draws the icon itself; the label never repeats the fallback.
    assert button.text == "کیف پول" and button.icon_custom_emoji_id == "5368324170671202286"
    assert button.callback_data == "menu:wallet" and button.style == "primary"
    p.appearance.premium_rejected()
    assert p.icon("wallet") == "💰"
    assert ui.button("x", callback_data="y", icon="wallet").icon_custom_emoji_id is None


def test_rejected_custom_emoji_are_retried_once_as_unicode():
    premium(wallet="5368324170671202286")
    screen = message(photo=False)
    screen.edit_text = AsyncMock(side_effect=[bad("DOCUMENT_INVALID"), screen])
    markup = ui.keyboard([[ui.button("کیف پول", callback_data="menu:wallet", icon="wallet")]])
    run(ui.edit_or_send(callback(screen), p.icon("wallet") + " متن", markup))
    retried_text = screen.edit_text.await_args.args[0]
    retried_markup = screen.edit_text.await_args.kwargs["reply_markup"]
    assert "tg-emoji" not in retried_text and retried_text.startswith("💰")
    retried_button = retried_markup.inline_keyboard[0][0]
    # The stripped icon is replaced by its semantic Unicode fallback, exactly once.
    assert retried_button.icon_custom_emoji_id is None and retried_button.text == "💰 کیف پول"
    assert p.icon("wallet") == "💰"  # remembered: later screens use fallbacks


@pytest.mark.parametrize(
    "reason",
    [
        "Bad Request: message is too long",
        "Bad Request: chat not found",
        "Bad Request: BUTTON_DATA_INVALID",
    ],
)
def test_unrelated_rejections_neither_retry_nor_disable_premium(reason):
    premium(wallet="5368324170671202286")
    screen = message(photo=False)
    screen.edit_text = AsyncMock(side_effect=bad(reason))
    markup = ui.keyboard([[ui.button("کیف پول", callback_data="menu:wallet", icon="wallet")]])

    async def call(text, keys):
        return await screen.edit_text(text, reply_markup=keys)

    with pytest.raises(TelegramBadRequest):
        run(ui._premium_safe(call, p.icon("wallet") + " متن", markup))
    assert screen.edit_text.await_count == 1
    assert not p.appearance.blocked() and "tg-emoji" in p.icon("wallet")


def test_custom_emoji_error_classification():
    for reason in ("DOCUMENT_INVALID", "Bad Request: CUSTOM_EMOJI_INVALID", "ENTITY_TEXT_INVALID"):
        assert p.custom_emoji_error(bad(reason))
    for reason in ("message is too long", "can't parse entities: unclosed tag", "query is too old"):
        assert not p.custom_emoji_error(bad(reason))


def test_unknown_or_unmapped_keys_never_produce_empty_labels():
    label = ui.button("پشتیبانی", callback_data="menu:support", icon="no_such_key").text
    assert label == "• پشتیبانی"  # never empty, never a missing glyph
    with pytest.raises(ValueError):
        ui.button("x", callback_data="y", style="purple")


def test_notification_text_gets_premium_emoji_only_when_mapped_and_stays_escaped():
    assert p.premium_plain("✅ پرداخت <b>تأیید</b> شد.") is None
    premium(success="777")
    rendered = p.premium_plain("✅ پرداخت <b>تأیید</b> شد.")
    assert rendered == '<tg-emoji emoji-id="777">✅</tg-emoji> پرداخت &lt;b&gt;تأیید&lt;/b&gt; شد.'


def test_notification_sender_falls_back_to_plain_text(monkeypatch):
    from aiogram import Bot

    from flexvpn.notifications import Message as Notice
    from flexvpn.telegram_delivery import AiogramSender

    premium(success="777")
    bot = MagicMock(spec=Bot)
    bot.send_message = AsyncMock(
        side_effect=[bad("ENTITY_TEXT_INVALID"), SimpleNamespace(message_id=5)]
    )
    notice = Notice("✅ آماده شد", ((("مشاهده سرویس", "svc:x", "callback"),),))
    assert run(AiogramSender(bot).send(1, notice)) == 5
    first, second = bot.send_message.await_args_list
    assert first.kwargs["parse_mode"] == "HTML" and second.kwargs["parse_mode"] is None
    assert second.args[1] == "✅ آماده شد"
    assert second.kwargs["reply_markup"].inline_keyboard[0][0].style == "primary"
    assert p.appearance.blocked()  # an emoji rejection backs off Premium


def test_notification_sender_does_not_blame_premium_for_unrelated_errors():
    from aiogram import Bot

    from flexvpn.notifications import Message as Notice
    from flexvpn.telegram_delivery import AiogramSender

    premium(success="777")
    bot = MagicMock(spec=Bot)
    bot.send_message = AsyncMock(side_effect=bad("Bad Request: chat not found"))
    with pytest.raises(TelegramBadRequest):
        run(AiogramSender(bot).send(1, Notice("✅ آماده شد")))
    assert bot.send_message.await_count == 1 and not p.appearance.blocked()
    # An HTML-only failure is resent as the canonical plain text, without a Premium backoff.
    bot.send_message = AsyncMock(
        side_effect=[bad("can't parse entities"), SimpleNamespace(message_id=6)]
    )
    assert run(AiogramSender(bot).send(1, Notice("✅ آماده شد"))) == 6
    assert not p.appearance.blocked()


# -- every callback is answered exactly once ---------------------------------------------


def test_confirmed_admin_action_toast_is_the_only_answer(monkeypatch):
    from flexvpn.telegram_bot.routers import admin_quick

    async def screen(event, *_args):
        await ui.edit_or_send(event, "<b>کیف پول</b>", None)

    monkeypatch.setattr(admin_quick, "show_wallet", screen)
    event = callback(message(photo=False), "cash-1")
    params = {"kind": "cash", "user": str(uuid4())}
    run(admin_quick._done(event, ACTOR, SimpleNamespace(), params, None))
    event.answer.assert_awaited_once_with("✅ کیف پول نقدی شارژ شد.")


def test_routers_answer_callbacks_only_through_the_exactly_once_helper():
    from pathlib import Path

    import flexvpn.telegram_bot.routers as routers

    offenders = [
        f"{path.name}:{number}"
        for path in Path(routers.__file__).parent.glob("*.py")
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if "callback.answer(" in line or "callback_or_message.answer(" in line
    ]
    assert offenders == []


# -- U09: button colours keep callbacks and meaning -----------------------------------------


def _markup_buttons(markup: InlineKeyboardMarkup):
    return [b for row in markup.inline_keyboard for b in row]


def test_home_menu_is_coloured_and_back_navigation_stays_neutral():
    from flexvpn.telegram_bot.domain import DashboardView
    from flexvpn.telegram_bot.routers.common import (
        MAIN_MENU_EMOJI_KEYS,
        main_menu_rows,
        more_menu_rows,
    )

    view = DashboardView(DashboardStats(0, 0, 0), True, False, True, None, True)
    rows = main_menu_rows(view, p.appearance.snapshot(MAIN_MENU_EMOJI_KEYS))
    styles = {b.callback_data: b.style for row in rows for b in row}
    # Stage 5.5 (#86): one primary (buy), one success (test), everything else neutral.
    assert styles["menu:buy"] == "primary" and styles["menu:test"] == "success"
    assert [k for k, v in styles.items() if v] == ["menu:buy", "menu:test"]
    more = more_menu_rows(view, p.appearance.snapshot(MAIN_MENU_EMOJI_KEYS))
    assert all(b.style is None for row in more for b in row)
    assert "admin:menu" in [b.callback_data for row in more for b in row]
    nav = ui.add_navigation([], ui.Navigation(2, "menu:account"))
    assert [b.style for b in nav[0]] == [None, None]
    assert [b.callback_data for b in nav[0]] == ["menu:account", "nav:home"]


def test_destructive_and_confirming_actions_use_matching_colours(monkeypatch):
    from flexvpn.telegram_bot.routers import services

    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    monkeypatch.setattr(services, "ensure_current_membership", AsyncMock(return_value=True))
    sub_id = uuid4()
    domain = SimpleNamespace(
        service=MagicMock(return_value=SimpleNamespace(label="خانه")),
        deletion_preview=MagicMock(return_value=None),
    )
    from flexvpn.telegram_bot.callbacks import pack_uuid

    event = SimpleNamespace(data=f"svc-del:{pack_uuid(sub_id)}", answer=AsyncMock())
    run(services.service_delete_confirm(event, object(), ACTOR, domain))
    buttons = _markup_buttons(rendered.await_args.args[2])
    assert buttons[0].style == "danger" and buttons[0].callback_data.startswith("svc-del-ok:")
    assert buttons[1].style is None  # cancel stays neutral


# -- U10: dashboard digits are clear Latin numerals -----------------------------------------


def test_dashboard_digits_are_latin_and_zero_is_a_hollow_oval():
    def ink(mask) -> int:
        return sum(mask.histogram()[129:])

    zero = _text_mask("0", "bold", 64.0).mask
    left, top, right, bottom = zero.getbbox()
    assert bottom - top >= 64 * 0.7  # full figure height, not a small mark
    assert zero.getpixel(((left + right) // 2, (top + bottom) // 2)) == 0  # hollow centre
    assert ink(zero) > 4 * ink(_text_mask(".", "bold", 64.0).mask)
    assert len({_text_mask(d, "bold", 64.0).mask.tobytes() for d in "0123456789"}) == 10
    # Figures are shaped from Latin code points, never Persian or Arabic-Indic digit glyphs.
    latin = {glyph for glyph, _, _ in _shape("0123456789", "bold")[0]}
    persian = {glyph for glyph, _, _ in _shape("۰۱۲۳۴۵۶۷۸۹", "bold")[0]}
    assert len(latin) == 10 and not latin & persian


def test_dashboard_persian_text_is_shaped_and_runs_are_ordered():
    # Joined (contextual) letter forms, not isolated letters: HarfBuzz shaping is in effect.
    nominal = {_face("bold").font.get_nominal_glyph(ord(char)) for char in "سرویس"}
    assert {glyph for glyph, _, _ in _shape("سرویس", "bold")[0]} - nominal
    assert visual_runs("پرواز VPN") == [("VPN", False), ("پرواز ", True)]
    assert visual_runs("Azumi VPN") == [("Azumi VPN", False)]
    assert visual_runs("سرویس 24") == [("24", False), ("سرویس ", True)]


def test_dashboard_render_is_deterministic_and_cached_by_exact_values():
    stats = DashboardStats(12_505, 3, 12)
    assert render_png(stats) == render_png(stats)
    assert render_png(stats) != render_png(DashboardStats(12_500, 3, 12))
    cache = PhotoCache()
    first = Photo(("dashboard", DASHBOARD_VERSION, stats), lambda: render_png(stats))
    cache.content(first)
    other = Photo(("dashboard", DASHBOARD_VERSION, replace(stats, referrals=13)), lambda: b"x")
    assert cache.images.get(other.key) is None


HOME_HINT = "از منوی پایین، گزینه موردنظر خود را انتخاب کنید."


def test_home_shows_only_the_bold_brand_and_the_menu_hint():
    """Owner decision 2026-12-03: no welcome, title emoji or values in the Home text."""
    from flexvpn.telegram_bot.domain import DashboardView
    from flexvpn.telegram_bot.routers.common import home_caption

    view = DashboardView(DashboardStats(12_505, 3, 12), False, False, brand="DINO VPN")
    assert home_caption(view) == f"{p.RLM}<b>DINO VPN</b>\n{p.RLM}{HOME_HINT}"


# -- U11: classic default, Rich opt-in and recovery ------------------------------------------


def _rich_screen() -> p.Screen:
    return p.screen(
        p.Title("account", "حساب"),
        p.fields(p.Field("شناسه", p.Code("42")), p.Field("موجودی", "1,000 تومان", "wallet")),
        p.quote("خط یک", "خط دو", expandable=True),
        p.note("یادداشت"),
    )


def test_rich_rendering_is_rtl_structured_and_serializable():
    rich = _rich_screen().rich()
    assert rich.is_rtl is True
    kinds = [block.type for block in rich.blocks]
    # Stage 5.5 (#86): no automatic divider under the title (or anywhere).
    assert kinds[:2] == ["heading", "table"] and "expandable_blockquote" in kinds
    assert "divider" not in kinds
    payload = rich.model_dump(mode="json", exclude_none=True)
    assert payload["blocks"][1]["cells"][0][1]["text"]["text"]["text"] == "42"


def test_no_presentation_means_classic():
    assert run(p.rich_form(None, _rich_screen())) is None


def test_rich_screen_edits_in_place_when_telegram_accepts_it():
    screen = message(photo=False)
    run(ui.edit_or_send(callback(screen), "classic", None, rich=_rich_screen()))
    kwargs = screen.edit_text.await_args.kwargs
    assert kwargs["rich_message"].is_rtl is True and "text" not in kwargs


def test_rejected_rich_falls_back_to_the_same_screen_in_classic_and_backs_off():
    screen = message(photo=False)
    screen.chat = SimpleNamespace(id=777)
    screen.edit_text = AsyncMock(side_effect=[bad("RICH_MESSAGE_INVALID"), screen])
    screen.answer_rich = AsyncMock(side_effect=bad("RICH_MESSAGE_INVALID"))
    run(ui.edit_or_send(callback(screen), "classic", None, rich=_rich_screen()))
    assert screen.edit_text.await_args.args[0] == "classic"
    assert modes.blocked(777)
    screen.delete.assert_not_awaited()  # nothing replaced: navigation stays on this message


def test_unknown_rich_method_disables_rich_for_everyone():
    screen = message(photo=True)
    screen.answer_rich = AsyncMock(side_effect=TelegramNotFound(method=MagicMock(), message="x"))
    run(ui.edit_or_send(callback(screen), "classic", None, rich=_rich_screen()))
    assert modes.blocked(123456)
    screen.answer.assert_awaited_once()  # classic text replaced the photo instead


def test_rich_from_a_photo_screen_replaces_and_retires_the_photo():
    home = message(photo=True)
    run(ui.edit_or_send(callback(home), "classic", None, rich=_rich_screen()))
    home.answer_rich.assert_awaited_once()
    home.delete.assert_awaited_once()
    home.answer.assert_not_awaited()


def _home_photo() -> Photo:
    stats = DashboardStats(12_505, 3, 12)
    return Photo(("dashboard", DASHBOARD_VERSION, "rich-home", stats), lambda: b"PNG")


def test_rich_home_is_the_centred_brand_and_hint_with_the_image_below():
    """/start in Rich Mode is one Rich message (Bot API 10.3): the brand bold in one centred,
    borderless cell, the hint, then the dashboard photo; its file ID is reused next time."""
    from aiogram.types import BufferedInputFile, PhotoSize, RichBlockPhoto, RichTextBold

    from flexvpn.telegram_bot.domain import DashboardView
    from flexvpn.telegram_bot.routers.common import home_content

    start = message(photo=False)
    sent = start.answer_rich.return_value
    sent.rich_message = SimpleNamespace(
        blocks=[
            RichBlockPhoto(photo=[PhotoSize(file_id="F1", file_unique_id="U1", width=1, height=1)])
        ]
    )
    image = _home_photo()
    view = DashboardView(DashboardStats(12_505, 3, 12), False, False, brand="DINO VPN")
    content = home_content(view)
    run(ui.rich_dashboard(start, content, image, None))
    rich = start.answer_rich.await_args.args[0]
    assert [block.type for block in rich.blocks] == ["table", "paragraph", "photo"]
    assert rich.is_rtl and not rich.blocks[0].is_bordered
    [[cell]] = rich.blocks[0].cells
    assert cell.align == "center" and cell.text == RichTextBold(text="DINO VPN")
    assert HOME_HINT in str(rich.blocks[1].text)
    assert isinstance(rich.blocks[-1].photo.media, BufferedInputFile)
    start.answer_photo.assert_not_awaited()
    again = message(photo=False)
    run(ui.rich_dashboard(again, content, image, None))
    assert again.answer_rich.await_args.args[0].blocks[-1].photo.media == "F1"


def test_rejected_rich_home_falls_back_to_the_classic_photo_home(monkeypatch):
    from flexvpn.telegram_bot.domain import DashboardView
    from flexvpn.telegram_bot.routers import common

    start = message(photo=False)
    start.chat = SimpleNamespace(id=778)
    start.answer_rich = AsyncMock(side_effect=bad("RICH_MESSAGE_INVALID"))
    assert run(ui.rich_dashboard(start, _rich_screen(), _home_photo(), None)) is None
    assert modes.blocked(778)
    view = DashboardView(DashboardStats(12_505, 3, 12), False, False)
    domain = SimpleNamespace(home_screen=lambda *a: (view, None, {}))
    classic = AsyncMock()
    monkeypatch.setattr(common, "rich_dashboard", AsyncMock(return_value=None))
    monkeypatch.setattr(common, "dashboard_message", classic)
    presentation = SimpleNamespace(rich=AsyncMock(return_value=True))
    run(common.show_dashboard(start, domain, MagicMock(), presentation=presentation))
    common.rich_dashboard.assert_awaited_once()
    caption = classic.await_args.kwargs["caption"]
    assert HOME_HINT in caption and "کیف پول" not in caption


def test_account_screen_shows_grouped_statistics_without_a_mode_toggle(monkeypatch):
    from flexvpn.customer_wallet import AccountSummary
    from flexvpn.telegram_bot.routers import customer

    rendered = AsyncMock()
    monkeypatch.setattr(customer, "edit_or_send", rendered)
    summary = AccountSummary(
        42, "user_1", datetime(2026, 1, 1, tzinfo=UTC), 1_234_560, 5, 7, 2, 1, 1
    )
    domain = SimpleNamespace(
        account_summary=MagicMock(return_value=summary),
        texts=MagicMock(return_value={"terms": "", "privacy": ""}),
    )
    event = SimpleNamespace(data="menu:account", answer=AsyncMock())
    run(customer.account_screen(event, ACTOR, domain))
    text, markup = rendered.await_args.args[1], rendered.await_args.args[2]
    assert rendered.await_args.kwargs["rich"] is None  # no presentation: classic
    for section in ("سرویس‌ها", "آمار"):
        assert section in text
    assert "<code>42</code>" in text and "123,456 تومان" in text
    buttons = _markup_buttons(markup)
    assert not any((b.callback_data or "").startswith("pref:") for b in buttons)
    # Stage 5.5 (#86, owner clarification): the ID itself is the copy button, no «کپی» label.
    copy = [b for b in buttons if b.copy_text]
    assert len(copy) == 1 and copy[0].copy_text.text == "42" and copy[0].text.endswith("42")
    assert not any("کپی شناسه" in b.text for b in buttons)
