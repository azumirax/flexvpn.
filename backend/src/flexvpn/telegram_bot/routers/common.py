"""Shared membership and dashboard rendering for Telegram routers."""

import asyncio
from collections.abc import Callable, Mapping
from functools import partial

from aiogram import Bot
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from flexvpn.bot_appearance import EffectiveEmoji
from flexvpn.channel_membership import verify_telegram_membership
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.dashboard import DASHBOARD_VERSION, render_png
from flexvpn.telegram_bot.domain import BotDomain, DashboardView
from flexvpn.telegram_bot.media_cache import Photo
from flexvpn.telegram_bot.ui import (
    answer,
    button,
    dashboard_message,
    edit_or_send,
    keyboard,
)

Event = Message | CallbackQuery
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
        rows.append([item("admin", "پنل مدیریت", "admin:menu")])
    elif view.emoji_admin:
        rows.append([item("admin", "مدیریت ایموجی‌ها", "emoji:menu")])
    if view.admin_app_url:
        rows.append([button("وب‌اپ مدیریت", web_app_url=view.admin_app_url, icon="admin")])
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
    before this decision, so a denial still owns the native popup.
    """
    verified = await verify_telegram_membership(domain.engine, actor, bot, fresh=fresh)
    if not verified:
        await show_membership_gate(event, domain, actor, alert=alert)
    return verified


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
    """Caption above the dashboard image; values follow the image's right-to-left order."""
    stats = view.stats
    lead = [p.line(p.Html(texts["welcome"]))] if first and texts.get("welcome") else []
    return p.screen(
        *lead,
        p.Title("star", p.Html(texts["dashboard_title"])),
        p.fields(
            p.Field("کیف پول", f"{p.toman(stats.wallet_rial)} تومان", "wallet"),
            p.Field("سرویس فعال", stats.active_services, "service"),
            p.Field("زیرمجموعه‌ها", stats.referrals, "referral"),
        ),
        p.note("یکی از گزینه‌های زیر را انتخاب کنید."),
    ).html()


async def show_dashboard(
    event: Event,
    domain: BotDomain,
    actor: VerifiedCustomerPrincipal,
    *,
    first: bool = False,
) -> None:
    # Emoji come from the shared snapshot: Home reads only its values and texts.
    view, _, texts = await asyncio.to_thread(
        domain.home_screen, actor, (), ("welcome", "dashboard_title")
    )
    rows = main_menu_rows(view, p.appearance.snapshot(MAIN_MENU_EMOJI_KEYS))
    # The key is every rendered value plus the design version and the brand wordmark: a cached
    # image or Telegram file ID is never stale, also after a brand change.
    image = Photo(
        ("dashboard", DASHBOARD_VERSION, view.wordmark, view.stats),
        partial(render_png, view.stats, view.wordmark),
    )
    await dashboard_message(
        event,
        caption=home_caption(view, texts, first=first),
        image=image,
        reply_markup=keyboard(rows),
    )
