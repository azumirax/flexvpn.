"""Wallet: balances, history and direct top-up (Phase 6)."""

import asyncio
from uuid import UUID

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from flexvpn.customer_wallet import TransferLimit, WalletFeatureUnavailable
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.callbacks import callback as cb
from flexvpn.telegram_bot.callbacks import new_nonce, unpack_uuid, valid_nonce
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.formatting import jalali
from flexvpn.telegram_bot.navigation import Navigation
from flexvpn.telegram_bot.routers.common import ensure_current_membership, member_call
from flexvpn.telegram_bot.ui import (
    add_navigation,
    answer,
    button,
    discard_input,
    edit_or_send,
    keyboard,
    money_toman,
)

router = Router(name="wallet")

DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


class WalletInput(StatesGroup):
    topup_amount = State()


def parse_toman(text: str | None) -> int | None:
    """Whole tomans from Persian/Arabic/ASCII digits with ordinary separators, else None."""
    if not text:
        return None
    value = text.translate(DIGITS)
    for separator in (",", "٬", "،", " ", "‌", "_"):
        value = value.replace(separator, "")
    value = value.removesuffix("تومان").strip()
    if not value.isascii() or not value.isdigit() or len(value) > 15:
        return None
    return int(value)


def _wallet_nav(
    rows: list[list[InlineKeyboardButton]], depth: int = 2, back: str = "menu:wallet"
) -> InlineKeyboardMarkup:
    return keyboard(add_navigation(rows, Navigation(depth, back)))


@router.callback_query(F.data == "menu:wallet")
async def wallet_screen(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
    presentation: p.Presentation | None = None,
) -> None:
    await state.clear()
    view = await asyncio.to_thread(bot_domain.wallet_overview, customer)
    content = p.screen(
        p.Title("wallet", "کیف پول"),
        p.fields(
            p.Field("موجودی نقدی", f"{money_toman(view.cash_rial)} تومان", "wallet"),
            p.Field("اعتبار هدیه", f"{money_toman(view.promotional_rial)} تومان", "gift"),
            p.Field("رزرو سفارش در جریان", f"{money_toman(view.held_rial)} تومان", "time")
            if view.held_rial
            else None,
        ),
        p.note(
            "اعتبار هدیه فقط برای خرید یا تمدید سرویس قابل استفاده است "
            "و قابل انتقال یا برداشت نیست."
        ),
    )
    rows: list[list[InlineKeyboardButton]] = []
    if view.topup_enabled:
        rows.append(
            [button("شارژ کیف پول", callback_data="wallet:topup", style="primary", icon="payment")]
        )
    elif view.support.contact_url:
        content.add(p.line("شارژ مستقیم فعلاً فعال نیست؛ برای شارژ با پشتیبانی هماهنگ کنید."))
        rows.append(
            [
                button(
                    "درخواست شارژ از پشتیبانی",
                    url=str(view.support.contact_url),
                    style="primary",
                    icon="support",
                )
            ]
        )
    second = [button("تراکنش‌ها", callback_data="wallet:hist:0", icon="history")]
    rows.append(second)
    rows.append([button("درخواست‌های شارژ کیف پول", callback_data="wallet:topups", icon="receipt")])
    await edit_or_send(
        callback,
        content.html(),
        keyboard(add_navigation(rows, Navigation(1, "nav:home"))),
        rich=await p.rich_form(presentation, content),
    )


@router.callback_query(F.data.startswith("wallet:hist:"))
async def wallet_history(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
) -> None:
    value = (callback.data or "").rsplit(":", 1)[1]
    if not value.isascii() or not value.isdigit() or len(value) > 4:
        await answer(callback, "این گزینه دیگر معتبر نیست.", show_alert=True)
        return
    page = int(value)
    items, more = await asyncio.to_thread(bot_domain.wallet_history, customer, page)
    content = p.screen(p.Title("history", "تراکنش‌های کیف پول"))
    for item in items:
        sign = "➕" if item.signed_rial > 0 else "➖"
        source = "هدیه" if item.source == "promotional" else "نقدی"
        content.add(
            p.quote(
                (sign, " ", p.Bold(f"{money_toman(abs(item.signed_rial))} تومان"), " · ", source),
                (item.label,),
                (p.Italic(jalali(item.at)),),
            )
        )
    if not items:
        content.add(p.line("هنوز تراکنشی ثبت نشده است."))
    pager = []
    if page > 0:
        pager.append(button("قبلی ‹", callback_data=f"wallet:hist:{page - 1}"))
    if more:
        pager.append(button("› بعدی", callback_data=f"wallet:hist:{page + 1}"))
    await edit_or_send(
        callback,
        content.html(),
        _wallet_nav([pager]),
        rich=await p.rich_form(presentation, content),
    )


# ---------------------------------------------------------------- top-up


@router.callback_query(F.data == "wallet:topup")
async def topup_start(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    view = await asyncio.to_thread(bot_domain.wallet_overview, customer)
    if not view.topup_enabled or view.topup_min_rial is None or view.topup_max_rial is None:
        await answer(callback, "شارژ کیف پول فعلاً در دسترس نیست.", show_alert=True)
        return
    await state.set_state(WalletInput.topup_amount)
    presets = [
        button(f"{money_toman(amount)} تومان", callback_data=f"tu-amt:{amount}")
        for amount in view.topup_presets_rial
    ]
    rows = [presets[index : index + 2] for index in range(0, len(presets), 2)]
    content = p.screen(
        p.Title("payment", "شارژ کیف پول"),
        p.line("مبلغ دلخواه را به تومان بفرستید یا یکی از مبالغ زیر را انتخاب کنید."),
        p.fields(
            p.Field("حداقل", f"{money_toman(view.topup_min_rial)} تومان"),
            p.Field("حداکثر", f"{money_toman(view.topup_max_rial)} تومان"),
        ),
        p.note(p.Emoji("gift"), " برای مبالغ مشمول، پاداش اعتبار هدیه هم در نظر گرفته می‌شود.")
        if view.bonus_enabled
        else None,
    )
    await edit_or_send(callback, content.html(), _wallet_nav(rows))


async def _topup_confirm(
    event: Message | CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    amount_rial: int,
) -> bool:
    try:
        _, bonus = await asyncio.to_thread(bot_domain.topup_quote, customer, amount_rial)
    except (WalletFeatureUnavailable, TransferLimit, ValueError):
        if isinstance(event, CallbackQuery):
            await answer(event, "این مبلغ مجاز نیست.", show_alert=True)
        else:
            await event.answer(
                "این مبلغ در محدوده مجاز نیست؛ مبلغ دیگری بفرستید.", reply_markup=_wallet_nav([])
            )
        return False
    text = p.screen(
        p.Title("receipt", "تأیید شارژ"),
        p.fields(
            p.Field("مبلغ شارژ", f"{money_toman(amount_rial)} تومان", "payment"),
            p.Field("پاداش اعتبار هدیه", f"{money_toman(bonus)} تومان", "gift") if bonus else None,
        ),
        p.line(
            "پس از تأیید، صفحهٔ پرداخت کارت‌به‌کارت باز می‌شود. موجودی فقط پس از تأیید پرداخت "
            "اضافه می‌شود؛ ارسال رسید به‌تنهایی شارژ نیست."
        ),
        p.note("پاداش هدیه پس از تأیید پرداخت و فقط برای خرید سرویس است.") if bonus else None,
    ).html()
    rows = [
        [
            button(
                "تأیید و پرداخت",
                callback_data=f"tu-ok:{amount_rial}:{new_nonce()}",
                style="success",
                icon="success",
            )
        ]
    ]
    markup = _wallet_nav(rows, 3, "wallet:topup")
    # Typed amounts get a fresh screen that also disarms the previous one.
    await edit_or_send(event, text, markup)
    return True


@router.callback_query(F.data.startswith("tu-amt:"))
async def topup_preset(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    value = (callback.data or "").split(":", 1)[1]
    if not value.isascii() or not value.isdigit() or len(value) > 18:
        await answer(callback, "این گزینه دیگر معتبر نیست.", show_alert=True)
        return
    await _topup_confirm(callback, customer, bot_domain, int(value))


@router.message(WalletInput.topup_amount)
async def topup_amount(
    message: Message, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    toman = parse_toman(message.text)
    if toman is None or toman <= 0:
        await message.answer(
            f"{p.icon('warning')} مبلغ را فقط به عدد و به تومان بفرستید؛ مثلاً 500000",
            reply_markup=_wallet_nav([]),
        )
        return
    if await _topup_confirm(message, customer, bot_domain, toman * 10):
        discard_input(message)


async def _topup_payment(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    topup_id: UUID,
) -> None:
    me = await bot.me()
    try:
        url = await member_call(
            callback, bot, bot_domain, customer, bot_domain.topup_payment, topup_id, me.username
        )
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "پرداخت فعلاً آماده نیست؛ کمی بعد تلاش کنید.", show_alert=True)
        return
    view = await asyncio.to_thread(bot_domain.topup, customer, topup_id)
    text = p.screen(
        p.Title("payment", "پرداخت شارژ کیف پول"),
        p.fields(p.Field("مبلغ شارژ", f"{money_toman(view.amount_rial)} تومان", "wallet")),
        p.line("مبلغ دقیق قابل واریز، شماره کارت و مهلت پرداخت در صفحهٔ پرداخت نمایش داده می‌شود."),
        p.note("پس از واریز، رسید را همان‌جا ارسال کنید."),
    ).html()
    rows = [
        [button("باز کردن صفحه پرداخت", web_app_url=url, style="primary", icon="payment")],
        [button("بررسی وضعیت", callback_data=cb("tu-st", topup_id), icon="renew")],
    ]
    await edit_or_send(callback, text, _wallet_nav(rows))


@router.callback_query(F.data.startswith("tu-ok:"))
async def topup_create(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    parts = (callback.data or "").split(":")
    try:
        if len(parts) != 3 or not parts[1].isascii() or not parts[1].isdigit():
            raise ValueError("Malformed callback")
        amount = int(parts[1])
        nonce = valid_nonce(parts[2])
        topup = await member_call(
            callback,
            bot,
            bot_domain,
            customer,
            bot_domain.create_topup,
            amount,
            key=f"telegram-topup:{nonce}",
        )
    except PermissionError:
        await answer(
            callback,
            "چند درخواست شارژ پرداخت‌نشده دارید؛ ابتدا آن‌ها را پرداخت یا لغو کنید.",
            show_alert=True,
        )
        return
    except (ValueError, LookupError):
        await answer(callback, "شارژ کیف پول فعلاً در دسترس نیست.", show_alert=True)
        return
    await state.clear()
    await _topup_payment(callback, bot, customer, bot_domain, topup.id)


@router.callback_query(F.data.startswith("tu-pay:"))
async def topup_pay(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    try:
        topup_id = unpack_uuid((callback.data or "").split(":", 1)[1])
    except ValueError:
        await answer(callback, "این گزینه دیگر معتبر نیست.", show_alert=True)
        return
    await _topup_payment(callback, bot, customer, bot_domain, topup_id)


TOPUP_DETAIL = {
    "unpaid": "هنوز پرداختی ثبت نشده است.",
    "awaiting": "منتظر واریز و ارسال رسید در صفحه پرداخت هستیم.",
    "in_review": (
        "🧾 رسید شما در حال بررسی است. پس از تأیید، موجودی اضافه می‌شود.\n"
        "اگر مبلغ دقیق واریز نشده باشد، بررسی ممکن است تا 24 ساعت طول بکشد."
    ),
    "late_review": "🧾 رسید واریز بعد از پایان مهلت در حال بررسی است؛ پرداخت دوباره لازم نیست.",
    "expired": "مهلت پرداخت تمام شده است؛ برای پرداخت دوباره روی «پرداخت» بزنید.",
    "paid": "✅ شارژ تأیید و به کیف پول اضافه شد.",
    "cash_credited": "💰 مبلغ واریزی پس از بررسی به کیف پول نقدی اضافه شد.",
    "closed": "این درخواست لغو شده است.",
    "lapsed": (
        "مهلت این درخواست تمام شده است. اگر واریز کرده‌اید، از «پشتیبانی پرداخت» پیگیری کنید؛ "
        "برای شارژ تازه، درخواست جدید ثبت کنید."
    ),
}


@router.callback_query(F.data.startswith("tu-st:"))
async def topup_status(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        topup_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        view = await asyncio.to_thread(bot_domain.topup, customer, topup_id)
        detail = await asyncio.to_thread(bot_domain.topup_detail, customer, topup_id)
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "این درخواست در دسترس نیست.", show_alert=True)
        return
    content = p.screen(
        p.Title("receipt", f"شارژ {money_toman(view.amount_rial)} تومان"),
        p.fields(p.Field("پاداش اعتبار هدیه", f"{money_toman(view.bonus_rial)} تومان", "gift"))
        if view.bonus_rial
        else None,
    )
    if detail.state == "rejected":
        content.add(
            p.line(p.Emoji("warning"), " ", p.Bold("رسید تأیید نشد.")),
            p.quote(f"دلیل: {detail.reason}") if detail.reason else None,
        )
    else:
        content.add(p.line(TOPUP_DETAIL.get(detail.state, "در حال بررسی")))
    rows = []
    if view.status == "pending" and detail.state in {"unpaid", "awaiting", "expired", "rejected"}:
        rows.append(
            [
                button(
                    "پرداخت", callback_data=cb("tu-pay", topup_id), style="primary", icon="payment"
                )
            ]
        )
        rows.append(
            [
                button(
                    "لغو درخواست", callback_data=cb("tu-x", topup_id), style="danger", icon="trash"
                )
            ]
        )
    if detail.state in {"rejected", "in_review", "late_review", "lapsed"}:
        rows.append([button("پشتیبانی پرداخت", callback_data="tk-cat:payment", icon="support")])
    rows.append([button("بررسی دوباره", callback_data=cb("tu-st", topup_id), icon="renew")])
    await edit_or_send(callback, content.html(), _wallet_nav(rows, 2, "wallet:topups"))


@router.callback_query(F.data.startswith("tu-x:"))
async def topup_cancel(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        topup_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        await asyncio.to_thread(
            bot_domain.cancel_topup, customer, topup_id, key=f"telegram-topup-x:{topup_id}"
        )
    except (ValueError, LookupError, PermissionError):
        await answer(
            callback,
            "این درخواست قابل لغو نیست؛ اگر رسید فرستاده‌اید، منتظر نتیجه بررسی بمانید.",
            show_alert=True,
        )
        return
    await answer(callback, "درخواست شارژ لغو شد.")
    await topups_list(callback, customer, bot_domain)


@router.callback_query(F.data == "wallet:topups")
async def topups_list(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    """Every top-up request, paginated (Stage 2 #49: no five-item cap)."""
    from flexvpn.telegram_bot.routers.history import render_list

    await render_list(callback, customer, bot_domain, "t", 0)
