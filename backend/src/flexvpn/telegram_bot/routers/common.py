"""Shared membership and dashboard rendering for Telegram routers."""

import asyncio
import inspect
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any

from aiogram import Bot
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from flexvpn.bot_appearance import EffectiveEmoji
from flexvpn.channel_membership import check_telegram_membership
from flexvpn.customer_controls import MembershipRequired
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.dashboard import DASHBOARD_VERSION, FALLBACK_TITLE, render_png
from flexvpn.telegram_bot.domain import BotDomain, DashboardView
from flexvpn.telegram_bot.media_cache import Photo
from flexvpn.telegram_bot.ui import (
    answer,
    button,
    dashboard_message,
    edit_or_send,
    keyboard,
    rich_dashboard,
)

Event = Message | CallbackQuery


async def payment_support_button(
    bot_domain: BotDomain, customer: VerifiedCustomerPrincipal, fallback: str = "tk-cat:payment"
) -> InlineKeyboardButton:
    """«پشتیبانی پرداخت» (owner decision 2026-12-02): opens the support account set in the
    Admin's support settings directly, so it works in maintenance too; without one, the payment
    ticket (`fallback`, also allowed in maintenance)."""
    try:
        url = (await asyncio.to_thread(bot_domain.support, customer)).contact_url
    except (LookupError, PermissionError, ValueError):
        url = None
    if url:
        return button("پشتیبانی پرداخت", url=str(url), style="primary", icon="support")
    return button("پشتیبانی پرداخت", callback_data=fallback, style="primary", icon="support")


MAIN_MENU_EMOJI_KEYS = (
    "buy",
    "service",
    "wallet",
    "history",
    "payment",
    "test",
    "account",
    "referral",
    "guide",
    "support",
    "admin",
    "more",
)
MEMBERSHIP_ALERT = "برای استفاده از این بخش ابتدا در کانال‌های الزامی عضو شوید."
MEMBERSHIP_PENDING = "عضویت شما هنوز تأیید نشده است؛ پس از عضویت در همهٔ کانال‌ها دوباره بزنید."
MEMBERSHIP_UNAVAILABLE = "بررسی عضویت در این لحظه ممکن نشد؛ چند لحظه بعد دوباره تلاش کنید."


class MembershipGated(Exception):
    """The channel gate (or the retry notice) is already on screen; the handler just stops.

    Deliberately not a PermissionError: handlers that turn refusals into their own error text
    let it pass, and the router's error handler ends the update silently."""


MenuItem = Callable[..., InlineKeyboardButton]


def _menu_item(emoji: Mapping[str, EffectiveEmoji]) -> MenuItem:
    def item(
        key: str, label: str, callback_data: str, *, style: str | None = None
    ) -> InlineKeyboardButton:
        value = emoji.get(key) or p.appearance.emoji(key)
        # Telegram renders the custom icon itself; repeating the fallback would show two icons.
        text = label if value.button_custom_emoji_id else f"{value.fallback} {label}"
        return button(
            text,
            callback_data=callback_data,
            custom_emoji_id=value.button_custom_emoji_id,
            style=style,
        )

    return item


def main_menu_rows(
    view: DashboardView, emoji: Mapping[str, EffectiveEmoji]
) -> list[list[InlineKeyboardButton]]:
    """Stage 5.5 (#86) Home: five rows in a fixed order, colour only where it means something.

    «خرید سرویس» is the one primary action and «تست رایگان» the one success action; it is always
    shown, and its screen explains eligibility (TestOffer limits are enforced there). Labels in
    two-column rows stay short enough for a narrow iPhone. Everything else is in «امکانات بیشتر».
    """
    item = _menu_item(emoji)
    return [
        [item("buy", "خرید سرویس", "menu:buy", style="primary")],
        [item("service", "سرویس‌ها", "menu:services"), item("wallet", "کیف پول", "menu:wallet")],
        [item("test", "تست رایگان", "menu:test", style="success")],
        [item("history", "سفارش‌ها", "menu:history"), item("support", "پشتیبانی", "menu:support")],
        [item("more", "امکانات بیشتر", "menu:more")],
    ]


def more_menu_rows(
    view: DashboardView, emoji: Mapping[str, EffectiveEmoji]
) -> list[list[InlineKeyboardButton]]:
    """«امکانات بیشتر»: secondary customer entries, then management entries for authorized
    users only. Hiding an entry is UX; every admin screen re-authorizes on the backend."""
    item = _menu_item(emoji)
    rows = [
        [
            item("account", "حساب کاربری", "menu:account"),
            item("referral", "زیرمجموعه‌ها", "menu:referrals"),
        ],
        [item("guide", "آموزش اتصال", "menu:guides")],
    ]
    if view.topup_enabled:
        rows.append([item("payment", "شارژ سریع کیف پول", "wallet:topup")])
    if view.admin_panel:
        rows.append([item("admin", "منوی مدیریت", "admin:menu")])
    elif view.emoji_admin:
        rows.append([item("admin", "ایموجی‌های ربات", "emoji:menu")])
    if view.admin_app_url:
        rows.append([button("پنل مدیریت وب", web_app_url=view.admin_app_url, icon="admin")])
    return rows


async def show_membership_gate(
    event: Event,
    domain: BotDomain,
    actor: VerifiedCustomerPrincipal,
    *,
    alert: str | None = MEMBERSHIP_ALERT,
) -> None:
    """Join/recheck screen. A button press first gets Telegram's native popup (U05);
    `/start` and typed messages have no callback, so they see only this screen."""
    if isinstance(event, CallbackQuery) and alert:
        await answer(event, alert, show_alert=True)
    config = await asyncio.to_thread(domain.channel_configuration, actor)
    rows = [
        [button(channel.title, url=str(channel.join_url), style="primary", icon="channel")]
        for channel in sorted(config.channels, key=lambda item: (item.display_order, item.chat_id))
        if channel.enabled and not channel.archived
    ]
    rows.append(
        [button("عضو شدم", callback_data="membership:recheck", style="success", icon="success")]
    )
    text = p.screen(
        p.Title("channel", "عضویت در کانال"),
        p.line(config.message),
        p.note("پس از عضویت در همهٔ کانال‌ها، «عضو شدم» را بزنید."),
    ).html()
    await edit_or_send(event, text, keyboard(rows))


async def show_membership_unavailable(event: Event) -> None:
    """Telegram could not answer: not a "join the channel" verdict (Issue #95). A button press
    keeps its screen (the same button can be tried again); a typed message gets a way out."""
    if isinstance(event, CallbackQuery):
        await answer(event, MEMBERSHIP_UNAVAILABLE, show_alert=True)
        return
    rows = [
        [button("بررسی دوباره", callback_data="membership:recheck", style="primary", icon="renew")],
        [button("ارتباط با پشتیبانی", callback_data="menu:support", icon="support")],
    ]
    text = p.screen(p.Title("channel", "بررسی عضویت"), p.line(MEMBERSHIP_UNAVAILABLE)).html()
    await edit_or_send(event, text, keyboard(rows))


async def ensure_current_membership(
    event: Event,
    bot: Bot,
    domain: BotDomain,
    actor: VerifiedCustomerPrincipal,
    *,
    fresh: bool = True,
    alert: str | None = MEMBERSHIP_ALERT,
) -> bool:
    """Gate a customer action on required-channel membership.

    `fresh=False` is for plain navigation only: it reuses a still-valid verified check
    within the Admin-configured cache window. Entry, recheck and every purchase, renewal,
    funding or mutation keep the default fresh Telegram check. The callback is not answered
    before this decision, so a denial still owns the native popup. A Telegram failure fails
    closed too, but is reported as a temporary failure, never as "not a member".
    """
    state = await check_telegram_membership(domain.engine, actor, bot, fresh=fresh)
    if state == "unavailable":
        await show_membership_unavailable(event)
    elif state != "member":
        await show_membership_gate(event, domain, actor, alert=alert)
    return state == "member"


async def member_call(
    event: Event,
    bot: Bot | None,
    domain: Any,
    actor: VerifiedCustomerPrincipal,
    call: Callable[..., Any],
    *args: Any,
    **kwargs: Any,
) -> Any:
    """Run a domain call (sync in a worker thread, or async) whose transaction requires a
    current membership check (`require_membership`), the one shared membership path of every
    customer action (Issue #95).

    The domain trusts only a still-valid verified check. When that cache lapsed, Telegram is
    asked once, only then, and the call is retried: a member simply continues. A non-member
    sees the channel gate and a Telegram failure a retry notice; both raise MembershipGated so
    the handler stops without an unrelated error. The first call failed before any effect,
    so retrying it cannot repeat a purchase or payment.
    """

    async def run() -> Any:
        if inspect.iscoroutinefunction(call):
            return await call(actor, *args, **kwargs)
        return await asyncio.to_thread(call, actor, *args, **kwargs)

    try:
        return await run()
    except MembershipRequired:
        if bot is None:  # only direct unit calls; aiogram always injects the bot
            raise
    assert bot is not None
    if not await ensure_current_membership(event, bot, domain, actor, fresh=False):
        raise MembershipGated
    return await run()


async def show_maintenance(event: Event, message: str) -> None:
    rows = [
        [button("ارتباط با پشتیبانی", callback_data="menu:support", icon="support")],
        [button("بررسی دوباره", callback_data="maintenance:recheck", style="primary")],
    ]
    text = p.screen(p.Title("settings", "در حال به‌روزرسانی"), p.line(message)).html()
    await edit_or_send(event, text, keyboard(rows))


async def screen(
    event: Event, text: str, reply_markup: InlineKeyboardMarkup, image: Photo | None
) -> None:
    """A screen with an optional Admin-managed banner; without one it is a normal text screen."""
    if image is None:
        await edit_or_send(event, text, reply_markup)
    else:
        await dashboard_message(event, caption=text, image=image, reply_markup=reply_markup)


def home_caption(view: DashboardView, texts: Mapping[str, str], *, first: bool) -> str:
    """Classic Home: the caption above the dashboard image."""
    return home_content(view, texts, first=first).html()


def home_content(view: DashboardView, texts: Mapping[str, str], *, first: bool) -> p.Screen:
    """Home text; values follow the image's right-to-left order (a table in Rich Mode)."""
    stats = view.stats
    lead = [p.line(p.Html(texts["welcome"]))] if first and texts.get("welcome") else []
    return p.screen(
        *lead,
        # Issue #95: the Admin's own title, else the Home image title (channel or brand).
        p.Title(
            "star",
            p.Html(texts["dashboard_title"]) if view.custom_title else view.brand or FALLBACK_TITLE,
        ),
        p.fields(
            p.Field("کیف پول", f"{p.toman(stats.wallet_rial)} تومان", "wallet"),
            p.Field("سرویس فعال", stats.active_services, "service"),
            p.Field("زیرمجموعه‌ها", stats.referrals, "referral"),
        ),
        p.note("یکی از گزینه‌های زیر را انتخاب کنید."),
    )


async def show_dashboard(
    event: Event,
    domain: BotDomain,
    actor: VerifiedCustomerPrincipal,
    *,
    first: bool = False,
    presentation: p.Presentation | None = None,
) -> None:
    """Rich Mode: one Rich message with the table and the dashboard image below the text;
    classic (or when Telegram rejects Rich): the photo with its caption above it."""
    # Emoji come from the shared snapshot: Home reads only its values and texts.
    view, _, texts = await asyncio.to_thread(
        domain.home_screen, actor, (), ("welcome", "dashboard_title")
    )
    rows = main_menu_rows(view, p.appearance.snapshot(MAIN_MENU_EMOJI_KEYS))
    # The key is every rendered value plus the design version and the brand name: a cached
    # image or Telegram file ID is never stale, also after a brand change.
    image = Photo(
        ("dashboard", DASHBOARD_VERSION, view.brand, view.stats),
        partial(render_png, view.stats, view.brand),
    )
    content = home_content(view, texts, first=first)
    if await p.rich_form(presentation, content) is not None:
        if await rich_dashboard(event, content, image, keyboard(rows)) is not None:
            return
    await dashboard_message(event, caption=content.html(), image=image, reply_markup=keyboard(rows))
