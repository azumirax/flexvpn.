"""Shared membership and dashboard rendering for Telegram routers."""

import asyncio
from collections.abc import Mapping
from functools import partial

from aiogram import Bot
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from flexvpn.bot_appearance import EffectiveEmoji
from flexvpn.channel_membership import verify_telegram_membership
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.telegram_bot.dashboard import render_png
from flexvpn.telegram_bot.domain import BotDomain, DashboardView
from flexvpn.telegram_bot.media_cache import Photo
from flexvpn.telegram_bot.ui import (
    button,
    dashboard_message,
    edit_or_send,
    keyboard,
    money_toman,
    safe,
)

Event = Message | CallbackQuery
MAIN_MENU_EMOJI_KEYS = (
    "buy",
    "service",
    "wallet",
    "payment",
    "test",
    "account",
    "referral",
    "guide",
    "support",
)


def main_menu_rows(
    view: DashboardView, emoji: Mapping[str, EffectiveEmoji]
) -> list[list[InlineKeyboardButton]]:
    def item(
        key: str, label: str, callback_data: str, *, style: str | None = None
    ) -> InlineKeyboardButton:
        value = emoji[key]
        # Telegram renders the custom icon itself; repeating the fallback would show two icons.
        text = label if value.button_custom_emoji_id else f"{value.fallback} {label}"
        return button(
            text,
            callback_data=callback_data,
            custom_emoji_id=value.button_custom_emoji_id,
            style=style,
        )

    rows = [[item("buy", "خرید سرویس", "menu:buy", style="primary")]]
    rows.append(
        [
            item("service", "سرویس‌های من / تمدید", "menu:services"),
            item("wallet", "کیف پول / شارژ", "menu:wallet"),
        ]
    )
    optional = []
    if view.topup_enabled:
        optional.append(item("payment", "شارژ کیف پول", "wallet:topup"))
    if view.test_available:
        optional.append(item("test", "تست رایگان", "menu:test"))
    optional.extend(
        [
            item("account", "حساب کاربری", "menu:account"),
            item("referral", "زیرمجموعه‌ها", "menu:referrals"),
            item("guide", "آموزش اتصال", "menu:guides"),
            item("support", "پشتیبانی", "menu:support"),
        ]
    )
    rows.extend(optional[index : index + 2] for index in range(0, len(optional), 2))
    if view.admin_panel:
        rows.append([button("پنل مدیریت", callback_data="admin:menu")])
    elif view.emoji_admin:
        rows.append([button("مدیریت ایموجی‌ها", callback_data="emoji:menu")])
    if view.admin_app_url:
        rows.append([button("وب‌اپ مدیریت", web_app_url=view.admin_app_url)])
    return rows


async def show_membership_gate(
    event: Event, domain: BotDomain, actor: VerifiedCustomerPrincipal
) -> None:
    config = await asyncio.to_thread(domain.channel_configuration, actor)
    rows = [
        [button(channel.title, url=str(channel.join_url))]
        for channel in sorted(config.channels, key=lambda item: (item.display_order, item.chat_id))
        if channel.enabled and not channel.archived
    ]
    rows.append([button("عضو شدم", callback_data="membership:recheck", style="success")])
    await edit_or_send(event, config.message, keyboard(rows))


async def ensure_current_membership(
    event: Event,
    bot: Bot,
    domain: BotDomain,
    actor: VerifiedCustomerPrincipal,
    *,
    fresh: bool = True,
) -> bool:
    """Gate a customer action on required-channel membership.

    `fresh=False` is for plain navigation only: it reuses a still-valid verified check
    within the Admin-configured cache window. Entry, recheck and every purchase, renewal,
    funding or mutation keep the default fresh Telegram check.
    """
    verified = await verify_telegram_membership(domain.engine, actor, bot, fresh=fresh)
    if not verified:
        await show_membership_gate(event, domain, actor)
    return verified


async def show_maintenance(event: Event, message: str) -> None:
    rows = [
        [button("ارتباط با پشتیبانی", callback_data="menu:support")],
        [button("بررسی دوباره", callback_data="maintenance:recheck")],
    ]
    await edit_or_send(event, f"⚙️ <b>در حال به‌روزرسانی</b>\n{safe(message)}", keyboard(rows))


async def screen(
    event: Event, text: str, reply_markup: InlineKeyboardMarkup, image: Photo | None
) -> None:
    """A screen with an optional Admin-managed banner; without one it is a normal edit."""
    if image is None:
        await edit_or_send(event, text, reply_markup)
    else:
        await dashboard_message(event, caption=text, image=image, reply_markup=reply_markup)


async def show_dashboard(
    event: Event,
    domain: BotDomain,
    actor: VerifiedCustomerPrincipal,
    *,
    first: bool = False,
) -> None:
    view, emoji, texts = await asyncio.to_thread(
        domain.home_screen, actor, MAIN_MENU_EMOJI_KEYS, ("welcome", "dashboard_title")
    )
    rows = main_menu_rows(view, emoji)
    lead = f"{texts['welcome']}\n\n" if first and texts["welcome"] else ""
    caption = (
        f"{lead}<b>{texts['dashboard_title']}</b>\n"
        f"کیف پول: <b>{money_toman(view.stats.wallet_rial)} تومان</b>\n"
        f"سرویس فعال: <b>{view.stats.active_services}</b>\n"
        f"زیرمجموعه‌ها: <b>{view.stats.referrals}</b>"
    )
    # The key is every rendered value, so a cached image or file ID is never stale.
    image = Photo(("dashboard", view.stats), partial(render_png, view.stats))
    await dashboard_message(event, caption=caption, image=image, reply_markup=keyboard(rows))
