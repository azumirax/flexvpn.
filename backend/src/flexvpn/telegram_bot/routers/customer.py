"""Wallet, TestOffer, account, referrals and guide screens."""

import asyncio

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery

from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.telegram_bot.callbacks import callback as cb
from flexvpn.telegram_bot.callbacks import unpack_uuid
from flexvpn.telegram_bot.domain import BotDomain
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

router = Router(name="customer")

PLATFORMS = {
    "android": "Android",
    "ios": "iOS",
    "windows": "Windows",
    "macos": "macOS",
}


@router.callback_query(F.data == "menu:wallet")
async def wallet_screen(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    cash, promotional, support = await asyncio.to_thread(bot_domain.wallet, customer)
    text = (
        "<b>کیف پول / شارژ</b>\n"
        f"موجودی نقدی: <b>{money_toman(cash)} تومان</b>\n"
        f"اعتبار هدیه‌ای: <b>{money_toman(promotional)} تومان</b>"
    )
    rows = []
    if support.contact_url:
        text += "\n\nدرخواست شارژ با هماهنگی پشتیبانی انجام می‌شود و خودکار نیست."
        rows.append([button("درخواست شارژ حساب", url=str(support.contact_url))])
    else:
        text += "\n\nشارژ مستقیم کیف پول در حال حاضر در دسترس نیست."
    await edit_or_send(callback, text, keyboard(add_navigation(rows, Navigation(1, "nav:home"))))


@router.callback_query(F.data == "menu:account")
async def account_screen(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    account = await asyncio.to_thread(bot_domain.account, customer)
    username = f"@{account.username}" if account.username else "ثبت نشده"
    rows = [
        [
            button(
                "کپی شناسه عددی",
                callback_data="account:copy",
                copy_value=str(account.telegram_id),
            )
        ]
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
    await edit_or_send(
        callback,
        "<b>حساب کاربری</b>\n"
        f"شناسه تلگرام: <code>{account.telegram_id}</code>\n"
        f"نام کاربری: <b>{safe(username)}</b>",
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
    platforms = sorted(
        (item for item in config.platforms if item.enabled),
        key=lambda item: (item.display_order, item.platform),
    )
    rows = [
        [button(PLATFORMS[item.platform], callback_data=f"guide:{item.platform}")]
        for item in platforms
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
    guide = next(
        (item for item in config.platforms if item.enabled and item.platform == platform), None
    )
    if guide is None:
        await callback.answer("این راهنما دیگر در دسترس نیست.", show_alert=True)
        return
    rows = [[button(f"دانلود {guide.recommended.name}", url=str(guide.recommended.download_url))]]
    for alternative in guide.alternatives:
        rows.append([button(f"دانلود {alternative.name}", url=str(alternative.download_url))])
    text = (
        f"<b>{PLATFORMS[guide.platform]} — {safe(guide.recommended.name)}</b>\n"
        f"{safe(guide.recommended.instructions)}"
    )
    await edit_or_send(
        callback,
        text,
        keyboard(add_navigation(rows, Navigation(2, "menu:guides"))),
    )


@router.callback_query(F.data == "menu:test")
async def test_offers_screen(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    offers = await asyncio.to_thread(bot_domain.test_offer_views, customer)
    if not offers:
        await callback.answer("تست رایگان در حال حاضر در دسترس نیست.", show_alert=True)
        return
    rows = [[button(item.name, callback_data=cb("test-claim", item.id))] for item in offers]
    await edit_or_send(
        callback,
        "<b>تست رایگان</b>\nیکی از گزینه‌های فعال را انتخاب کنید.",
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
        "درخواست تست ثبت شد و در حال آماده‌سازی است.",
        keyboard(add_navigation([], Navigation(1, "nav:home"))),
    )
