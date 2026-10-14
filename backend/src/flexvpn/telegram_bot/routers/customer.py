"""TestOffer, account, presentation preference, referrals and guide screens."""

import asyncio
from urllib.parse import quote

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery

from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.callbacks import callback as cb
from flexvpn.telegram_bot.callbacks import unpack_uuid
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.formatting import bytes_text, hours_text
from flexvpn.telegram_bot.guides import (
    PLATFORM_NAMES,
    builtin_guide,
    configured_guide,
    guide_platforms,
)
from flexvpn.telegram_bot.navigation import Navigation
from flexvpn.telegram_bot.preferences import modes
from flexvpn.telegram_bot.routers.common import ensure_current_membership, screen
from flexvpn.telegram_bot.ui import (
    add_navigation,
    answer,
    button,
    edit_or_send,
    keyboard,
)
from flexvpn.telegram_bot.wallet_domain import joined_text

router = Router(name="customer")


def account_view(summary: object, *, rich: bool, notice: str | None = None) -> p.Screen:
    from flexvpn.customer_wallet import AccountSummary

    assert isinstance(summary, AccountSummary)
    username = f"@{summary.username}" if summary.username else "ثبت نشده"
    return p.screen(
        p.Title("account", "حساب کاربری"),
        p.Section("id", "مشخصات"),
        p.fields(
            p.Field("شناسه عددی", p.Code(str(summary.telegram_id))),
            p.Field("نام کاربری", username),
            p.Field("عضویت از", joined_text(summary.joined_at)),
        ),
        p.Section("service", "سرویس‌ها"),
        p.fields(
            p.Field("سرویس فعال", summary.active_services),
            p.Field("آمادهٔ اولین اتصال", summary.awaiting_first_connection)
            if summary.awaiting_first_connection
            else None,
            p.Field("سرویس‌های ساخته‌شده", summary.subscriptions_created),
        ),
        p.Section("stats", "آمار"),
        p.fields(
            p.Field("مجموع خریدها", f"{p.toman(summary.total_purchase_rial)} تومان"),
            p.Field("تراکنش‌ها", summary.transactions),
            p.Field("زیرمجموعه‌ها", summary.referrals),
        ),
        p.note(
            notice
            or (
                "نمایش: پیشرفته (Rich) — بازگشت با /classic"
                if rich
                else "نمایش: عادی — برای نمایش پیشرفته /rich"
            )
        ),
    )


@router.callback_query(F.data == "menu:account")
async def account_screen(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
    notice: str | None = None,
) -> None:
    summary = await asyncio.to_thread(bot_domain.account_summary, customer)
    rich = presentation is not None and await presentation.rich()
    rows = [
        [
            button(
                "کپی شناسه عددی",
                callback_data="account:copy",
                copy_value=str(summary.telegram_id),
                icon="copy",
            )
        ],
        [
            button("سرویس‌های من", callback_data="menu:services", style="primary", icon="service"),
            button("کیف پول", callback_data="menu:wallet", style="primary", icon="wallet"),
        ],
    ]
    # Policy pages appear only once the owner has published their text.
    policies = await asyncio.to_thread(bot_domain.texts, ("terms", "privacy"))
    rows.append(
        [
            button(label, callback_data=f"account:{key}", icon="info")
            for key, label in (("terms", "قوانین استفاده"), ("privacy", "حریم خصوصی"))
            if policies[key]
        ]
    )
    rows.append(
        [
            button("نمایش عادی", callback_data="pref:classic", icon="settings")
            if rich
            else button("نمایش پیشرفته (Rich)", callback_data="pref:rich", icon="star")
        ]
    )
    view = account_view(summary, rich=rich, notice=notice)
    await edit_or_send(
        callback,
        view.html(),
        keyboard(add_navigation(rows, Navigation(1, "nav:home"))),
        rich=view if rich else None,
    )


@router.callback_query(F.data.in_({"pref:rich", "pref:classic"}))
async def presentation_toggle(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
) -> None:
    """Opt in or out from the account screen; /rich and /classic do the same by message."""
    if presentation is None or presentation.telegram_id is None:
        await answer(callback, "این تنظیم فعلاً در دسترس نیست.", show_alert=True)
        return
    rich = callback.data == "pref:rich"
    await modes.set(bot_domain.engine, customer.user_id, presentation.telegram_id, rich)
    await account_screen(callback, customer, bot_domain, presentation)
    if rich and modes.blocked(presentation.telegram_id):
        # Telegram refused the Rich screen; the classic one was shown instead. Stay classic.
        await modes.set(bot_domain.engine, customer.user_id, presentation.telegram_id, False)
        await account_screen(
            callback,
            customer,
            bot_domain,
            presentation,
            notice="تلگرام نمایش پیشرفته را برای این گفت‌وگو نپذیرفت؛ نمایش عادی فعال ماند.",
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
        await answer(callback, "این بخش هنوز منتشر نشده است.", show_alert=True)
        return
    title = "قوانین استفاده" if key == "terms" else "حریم خصوصی"
    view = p.screen(p.Title("info", title), p.line(p.Html(text)))
    await edit_or_send(
        callback, view.html(), keyboard(add_navigation([], Navigation(2, "menu:account")))
    )


@router.callback_query(F.data == "account:copy")
async def account_copy_fallback(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    account = await asyncio.to_thread(bot_domain.account, customer)
    await answer(callback, str(account.telegram_id), show_alert=True)


@router.callback_query(F.data == "menu:referrals")
async def referral_screen(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
) -> None:
    view = await asyncio.to_thread(bot_domain.referral, customer)
    me = await bot.me()
    invite = (
        f"https://t.me/{me.username}?start=ref_{view.invite_token}"
        if me.username
        else view.invite_token
    )
    rows = [
        [
            button(
                "کپی لینک دعوت",
                callback_data="referral:copy",
                copy_value=invite,
                style="primary",
                icon="copy",
            )
        ]
    ]
    if me.username:
        # Telegram's official share sheet; the link itself is the same copyable invite.
        rows.append(
            [
                button(
                    "ارسال برای دوستان",
                    url=f"https://t.me/share/url?url={quote(invite, safe='')}",
                    style="success",
                    icon="gift",
                )
            ]
        )
    intro = (await asyncio.to_thread(bot_domain.texts, ("referral_intro",)))["referral_intro"]
    content = p.screen(
        p.Title("referral", "زیرمجموعه‌ها"),
        p.line(p.Html(intro)) if intro else None,
        p.fields(
            p.Field("دعوت‌شده‌ها", view.count, "referral"),
            p.Field("کمیسیون دریافت‌شده", f"{p.toman(view.earned_rial)} تومان", "wallet"),
        ),
        p.Section("link", "لینک دعوت شما"),
        p.line(p.Code(invite)),
        p.note("لینک را کپی کنید یا مستقیم برای دوستانتان بفرستید."),
    )
    await edit_or_send(
        callback,
        content.html(),
        keyboard(add_navigation(rows, Navigation(1, "nav:home"))),
        rich=await p.rich_form(presentation, content),
    )


@router.callback_query(F.data == "referral:copy")
async def referral_copy(callback: CallbackQuery) -> None:
    await answer(callback, "لینک را از پیام بالا کپی کنید.", show_alert=True)


@router.callback_query(F.data == "menu:guides")
async def guides_screen(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
) -> None:
    config = await asyncio.to_thread(bot_domain.guides, customer)
    rows = [
        [
            button(
                PLATFORM_NAMES[platform],
                callback_data=f"guide:{platform}",
                style="primary",
                icon="device",
            )
        ]
        for platform in guide_platforms(config)
    ]
    intro = (await asyncio.to_thread(bot_domain.texts, ("guides_intro",)))["guides_intro"]
    content = p.screen(
        p.Title("guide", "آموزش اتصال"),
        p.line(p.Html(intro)) if rows and intro else None,
        None if rows else p.line("در حال حاضر راهنمای فعالی وجود ندارد."),
    )
    banner = await asyncio.to_thread(bot_domain.banner, "guides") if rows else None
    markup = keyboard(add_navigation(rows, Navigation(1, "nav:home")))
    if banner is None and presentation is not None and await presentation.rich():
        await edit_or_send(callback, content.html(), markup, rich=content)
        return
    await screen(callback, content.html(), markup, banner)


@router.callback_query(F.data.startswith("guide:"))
async def guide_detail(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
) -> None:
    platform = (callback.data or "").split(":", 1)[1]
    config = await asyncio.to_thread(bot_domain.guides, customer)
    if platform not in guide_platforms(config):
        await answer(callback, "این راهنما دیگر در دسترس نیست.", show_alert=True)
        return
    guide = next((item for item in config.platforms if item.platform == platform), None)
    navigation = Navigation(2, "menu:guides")
    if guide is None:
        content = builtin_guide(platform, with_link=False)
        rows = []
    else:
        content = configured_guide(guide)
        rows = [
            [
                button(
                    f"دانلود {guide.recommended.name}",
                    url=str(guide.recommended.download_url),
                    style="primary",
                    icon="download",
                )
            ]
        ]
        for alternative in guide.alternatives:
            rows.append(
                [
                    button(
                        f"دانلود {alternative.name}",
                        url=str(alternative.download_url),
                        icon="download",
                    )
                ]
            )
    await edit_or_send(
        callback,
        content.html(),
        keyboard(add_navigation(rows, navigation)),
        rich=await p.rich_form(presentation, content),
    )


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
        await answer(callback, "تست رایگان در حال حاضر در دسترس نیست.", show_alert=True)
        return
    rows = [
        [button(item.name, callback_data=cb("test-claim", item.id), style="success", icon="test")]
        for item in offers
    ]
    content = p.screen(p.Title("test", "تست رایگان"))
    for item in offers:
        content.add(
            p.Section("gift", item.name),
            p.fields(
                p.Field("حجم", bytes_text(item.traffic_bytes), "traffic"),
                p.Field("مدت", hours_text(item.duration_seconds), "time"),
            ),
            p.line(item.description) if item.description else None,
        )
    content.add(p.note("هر تست یک بار قابل دریافت است و زمان آن از اولین اتصال شروع می‌شود."))
    await edit_or_send(
        callback, content.html(), keyboard(add_navigation(rows, Navigation(1, "nav:home")))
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
        await answer(callback, "این تست دیگر در دسترس نیست.", show_alert=True)
        return
    content = p.screen(
        p.Title("success", "درخواست تست ثبت شد"),
        p.line("سرویس تست در حال آماده‌سازی است و پس از آماده شدن همین‌جا اطلاع داده می‌شود."),
        p.note("زمان سرویس تست از اولین اتصال شروع می‌شود."),
    )
    await edit_or_send(
        callback,
        content.html(),
        keyboard(
            add_navigation(
                [
                    [
                        button(
                            "سرویس‌های من",
                            callback_data="menu:services",
                            style="primary",
                            icon="service",
                        )
                    ]
                ],
                Navigation(1, "nav:home"),
            )
        ),
    )
