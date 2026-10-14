"""Wallet, TestOffer, account, referrals and guide screens."""

import asyncio

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery

from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.telegram_bot.callbacks import callback as cb
from flexvpn.telegram_bot.callbacks import unpack_uuid
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.formatting import bytes_text, hours_text
from flexvpn.telegram_bot.guides import PLATFORM_NAMES, builtin_guide_text, guide_platforms
from flexvpn.telegram_bot.navigation import Navigation
from flexvpn.telegram_bot.routers.common import ensure_current_membership, screen
from flexvpn.telegram_bot.ui import (
    add_navigation,
    button,
    edit_or_send,
    keyboard,
    money_toman,
    safe,
)
from flexvpn.telegram_bot.wallet_domain import joined_text

router = Router(name="customer")


@router.callback_query(F.data == "menu:account")
async def account_screen(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    summary = await asyncio.to_thread(bot_domain.account_summary, customer)
    username = f"@{summary.username}" if summary.username else "ثبت نشده"
    rows = [
        [
            button(
                "کپی شناسه عددی",
                callback_data="account:copy",
                copy_value=str(summary.telegram_id),
            )
        ],
        [
            button("سرویس‌های من", callback_data="menu:services"),
            button("کیف پول", callback_data="menu:wallet"),
        ],
    ]
    # Policy pages appear only once the owner has published their text.
    policies = await asyncio.to_thread(bot_domain.texts, ("terms", "privacy"))
    rows.append(
        [
            button(label, callback_data=f"account:{key}")
            for key, label in (("terms", "قوانین استفاده"), ("privacy", "حریم خصوصی"))
            if policies[key]
        ]
    )
    active = f"سرویس فعال: <b>{summary.active_services}</b>"
    if summary.awaiting_first_connection:
        active += f" · آماده اولین اتصال: <b>{summary.awaiting_first_connection}</b>"
    await edit_or_send(
        callback,
        "<b>👤 حساب کاربری</b>\n"
        f"شناسه تلگرام: <code>{summary.telegram_id}</code>\n"
        f"نام کاربری: <b>{safe(username)}</b>\n"
        f"عضویت از: {joined_text(summary.joined_at)}\n\n"
        f"{active}\n"
        f"مجموع خریدها: <b>{money_toman(summary.total_purchase_rial)} تومان</b>\n"
        f"سرویس‌های ساخته‌شده: <b>{summary.subscriptions_created}</b>\n"
        f"تراکنش‌ها: <b>{summary.transactions}</b>\n"
        f"زیرمجموعه‌ها: <b>{summary.referrals}</b>",
        keyboard(add_navigation(rows, Navigation(1, "nav:home"))),
    )


@router.callback_query(F.data.in_({"account:terms", "account:privacy"}))
async def account_policy(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    key = (callback.data or "").split(":", 1)[1]
    text = (await asyncio.to_thread(bot_domain.texts, (key,)))[key]
    if not text:
        await callback.answer("این بخش هنوز منتشر نشده است.", show_alert=True)
        return
    title = "قوانین استفاده" if key == "terms" else "حریم خصوصی"
    await edit_or_send(
        callback,
        f"<b>{title}</b>\n{text}",
        keyboard(add_navigation([], Navigation(2, "menu:account"))),
    )


@router.callback_query(F.data == "account:copy")
async def account_copy_fallback(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    account = await asyncio.to_thread(bot_domain.account, customer)
    await callback.answer(str(account.telegram_id), show_alert=True)


@router.callback_query(F.data == "menu:referrals")
async def referral_screen(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    view = await asyncio.to_thread(bot_domain.referral, customer)
    me = await bot.me()
    invite = (
        f"https://t.me/{me.username}?start=ref_{view.invite_token}"
        if me.username
        else view.invite_token
    )
    rows = [[button("کپی لینک دعوت", callback_data="referral:copy", copy_value=invite)]]
    intro = (await asyncio.to_thread(bot_domain.texts, ("referral_intro",)))["referral_intro"]
    await edit_or_send(
        callback,
        "<b>زیرمجموعه‌ها</b>\n"
        + (f"{intro}\n" if intro else "")
        + f"تعداد دعوت‌شده‌ها: <b>{view.count}</b>\n"
        f"کمیسیون دریافت‌شده: <b>{money_toman(view.earned_rial)} تومان</b>\n"
        f"لینک دعوت:\n<code>{safe(invite)}</code>",
        keyboard(add_navigation(rows, Navigation(1, "nav:home"))),
    )


@router.callback_query(F.data == "referral:copy")
async def referral_copy(callback: CallbackQuery) -> None:
    await callback.answer("لینک را از پیام بالا کپی کنید.", show_alert=True)


@router.callback_query(F.data == "menu:guides")
async def guides_screen(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    config = await asyncio.to_thread(bot_domain.guides, customer)
    rows = [
        [button(PLATFORM_NAMES[platform], callback_data=f"guide:{platform}")]
        for platform in guide_platforms(config)
    ]
    intro = (await asyncio.to_thread(bot_domain.texts, ("guides_intro",)))["guides_intro"]
    text = intro if rows else "در حال حاضر راهنمای فعالی وجود ندارد."
    await screen(
        callback,
        f"<b>آموزش اتصال</b>\n{text}".rstrip(),
        keyboard(add_navigation(rows, Navigation(1, "nav:home"))),
        await asyncio.to_thread(bot_domain.banner, "guides") if rows else None,
    )


@router.callback_query(F.data.startswith("guide:"))
async def guide_detail(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    platform = (callback.data or "").split(":", 1)[1]
    config = await asyncio.to_thread(bot_domain.guides, customer)
    if platform not in guide_platforms(config):
        await callback.answer("این راهنما دیگر در دسترس نیست.", show_alert=True)
        return
    guide = next((item for item in config.platforms if item.platform == platform), None)
    navigation = Navigation(2, "menu:guides")
    if guide is None:
        await edit_or_send(
            callback,
            builtin_guide_text(platform, with_link=False),
            keyboard(add_navigation([], navigation)),
        )
        return
    rows = [[button(f"دانلود {guide.recommended.name}", url=str(guide.recommended.download_url))]]
    for alternative in guide.alternatives:
        rows.append([button(f"دانلود {alternative.name}", url=str(alternative.download_url))])
    text = (
        f"<b>{PLATFORM_NAMES[guide.platform]} — {safe(guide.recommended.name)}</b>\n"
        f"{safe(guide.recommended.instructions)}"
    )
    await edit_or_send(callback, text, keyboard(add_navigation(rows, navigation)))


@router.callback_query(F.data == "menu:test")
async def test_offers_screen(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    offers = await asyncio.to_thread(bot_domain.test_offer_views, customer)
    if not offers:
        await callback.answer("تست رایگان در حال حاضر در دسترس نیست.", show_alert=True)
        return
    rows = [[button(item.name, callback_data=cb("test-claim", item.id))] for item in offers]
    details = "\n".join(
        f"• <b>{safe(item.name)}</b> — {bytes_text(item.traffic_bytes)} · "
        f"{hours_text(item.duration_seconds)}"
        + (f"\n  {safe(item.description)}" if item.description else "")
        for item in offers
    )
    await edit_or_send(
        callback,
        "<b>🧪 تست رایگان</b>\n"
        f"{details}\n\nهر تست یک بار قابل دریافت است و زمان آن از اولین اتصال شروع می‌شود.",
        keyboard(add_navigation(rows, Navigation(1, "nav:home"))),
    )


@router.callback_query(F.data.startswith("test-claim:"))
async def test_offer_claim(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    try:
        offer_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        available = await asyncio.to_thread(bot_domain.test_offer_views, customer)
        if offer_id not in {item.id for item in available}:
            raise ValueError
        await asyncio.to_thread(bot_domain.claim_test_offer, customer, offer_id)
    except (ValueError, LookupError, PermissionError):
        await callback.answer("این تست دیگر در دسترس نیست.", show_alert=True)
        return
    await edit_or_send(
        callback,
        "🧪 <b>درخواست تست ثبت شد.</b>\n"
        "سرویس تست در حال آماده‌سازی است و پس از آماده شدن همین‌جا اطلاع داده می‌شود. "
        "زمان آن از اولین اتصال شروع می‌شود.",
        keyboard(
            add_navigation(
                [[button("سرویس‌های من", callback_data="menu:services", style="primary")]],
                Navigation(1, "nav:home"),
            )
        ),
    )
