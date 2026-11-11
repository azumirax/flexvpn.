"""TestOffer, account, presentation preference, referrals and guide screens."""

import asyncio
from urllib.parse import quote

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery

from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.callbacks import callback as cb
from flexvpn.telegram_bot.callbacks import new_nonce, unpack_uuid, valid_nonce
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
from flexvpn.telegram_bot.routers.common import (
    MAIN_MENU_EMOJI_KEYS,
    ensure_current_membership,
    member_call,
    more_menu_rows,
    screen,
)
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
        # Stage 5.5 (#86): the exact numeric ID alone inside native code text, outside any
        # table, so one tap copies it in classic and Rich (the ID button below copies too).
        p.line(p.Emoji("id"), " شناسهٔ عددی: ", p.Code(str(summary.telegram_id))),
        p.note("برای کپی، روی شناسه یا دکمهٔ آن بزنید."),
        p.fields(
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
                else "نمایش: کلاسیک — برای نمایش پیشرفته /rich"
            )
        ),
    )


@router.callback_query(F.data == "menu:more")
async def more_screen(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    """Stage 5.5 (#86) «امکانات بیشتر»: account, referrals, guides, quick top-up and, for
    authorized users only, the management entries. Back returns Home."""
    view = await asyncio.to_thread(bot_domain.dashboard, customer)
    rows = more_menu_rows(view, p.appearance.snapshot(MAIN_MENU_EMOJI_KEYS))
    content = p.screen(p.Title("more", "امکانات بیشتر"), p.line("بخش موردنظر را انتخاب کنید."))
    await edit_or_send(
        callback, content.html(), keyboard(add_navigation(rows, Navigation(1, "nav:home")))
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
        # Owner clarification (2026-11-08, #86): the ID itself is the one-tap copy control —
        # Telegram's native copy_text with the exact digits as label and clipboard value. Older
        # Bot API models fall back to `account:copy`, which shows the same digits.
        [
            button(
                str(summary.telegram_id),
                callback_data="account:copy",
                copy_value=str(summary.telegram_id),
                icon="id",
            )
        ],
        [
            button("سرویس‌ها", callback_data="menu:services", icon="service"),
            button("کیف پول", callback_data="menu:wallet", icon="wallet"),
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
            button("نمایش کلاسیک", callback_data="pref:classic", icon="settings")
            if rich
            else button("نمایش پیشرفته (Rich)", callback_data="pref:rich", icon="star")
        ]
    )
    view = account_view(summary, rich=rich, notice=notice)
    await edit_or_send(
        callback,
        view.html(),
        keyboard(add_navigation(rows, Navigation(2, "menu:more"))),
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
            notice="تلگرام نمایش پیشرفته را برای این گفت‌وگو نپذیرفت؛ نمایش کلاسیک فعال ماند.",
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


# Stage 5.5 (#86): the account screen no longer shows a copy button (the ID itself is copyable
# code text). A keyboard from an older message still answers with the exact ID.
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
        keyboard(add_navigation(rows, Navigation(2, "menu:more"))),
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
    markup = keyboard(add_navigation(rows, Navigation(2, "menu:more")))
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


TEST_UNAVAILABLE = {
    "used": (
        "شما تست رایگان را قبلاً دریافت کرده‌اید و در حال حاضر تست دیگری برای حساب شما فعال نیست.",
        "سرویس تست شما در بخش «سرویس‌ها» است.",
    ),
    "unavailable": (
        "در حال حاضر تست رایگانی برای حساب شما فعال نیست.",
        "در صورت فعال شدن تست جدید، از همین بخش قابل دریافت است.",
    ),
}


@router.callback_query(F.data == "menu:test")
async def test_offers_screen(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    """Stage 5.5 (#86): always on Home. Without an offer this explains why; the offers and
    their limits come from the TestOffer policy alone, and claiming re-checks them."""
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    offers, reason = await asyncio.to_thread(bot_domain.test_offer_status, customer)
    if not offers:
        text, hint = TEST_UNAVAILABLE.get(reason, TEST_UNAVAILABLE["unavailable"])
        rows = [[button("خرید سرویس", callback_data="menu:buy", style="primary", icon="buy")]]
        if reason == "used":
            rows.append([button("سرویس‌ها", callback_data="menu:services", icon="service")])
        content = p.screen(p.Title("test", "تست رایگان"), p.line(text), p.note(hint))
        await edit_or_send(
            callback, content.html(), keyboard(add_navigation(rows, Navigation(1, "nav:home")))
        )
        return
    # Issue #95: an authorized admin's own account claims a new independent test per screen;
    # the per-screen nonce keeps a double tap to one claim.
    extra = (new_nonce(),) if reason == "unlimited" else ()
    rows = [
        [
            button(
                item.name,
                callback_data=cb("test-claim", item.id, *extra),
                style="success",
                icon="test",
            )
        ]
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
    content.add(
        p.note(
            "به‌عنوان مدیر، هر درخواست یک تست مستقل جدید برای حساب شما می‌سازد؛ "
            "تست‌های قبلی دست نمی‌خورند."
            if reason == "unlimited"
            else "هر تست یک بار قابل دریافت است و زمان آن از اولین اتصال شروع می‌شود."
        )
    )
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
        parts = (callback.data or "").split(":")
        if len(parts) not in (2, 3):
            raise ValueError("Malformed callback")
        offer_id = unpack_uuid(parts[1])
        nonce = valid_nonce(parts[2]) if len(parts) == 3 else None
        # The domain checks availability and returns the existing grant for a repeated tap.
        result = await member_call(
            callback, bot, bot_domain, customer, bot_domain.claim_test_offer, offer_id, nonce
        )
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "این تست دیگر در دسترس نیست.", show_alert=True)
        return
    content = p.screen(
        p.Title("success", "درخواست تست قبلاً ثبت شده" if result.repeated else "درخواست تست ثبت شد"),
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
                            "سرویس‌ها",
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
