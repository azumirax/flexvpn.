"""Wallet: balances, history, direct top-up and cash transfers (Phase 6)."""

import asyncio
from uuid import UUID

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from flexvpn.customer_wallet import TransferLimit, WalletFeatureUnavailable
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.telegram_bot.callbacks import callback as cb
from flexvpn.telegram_bot.callbacks import new_nonce, pack_uuid, unpack_uuid, valid_nonce
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.formatting import jalali
from flexvpn.telegram_bot.navigation import Navigation
from flexvpn.telegram_bot.routers.common import ensure_current_membership
from flexvpn.telegram_bot.ui import (
    add_navigation,
    button,
    edit_or_send,
    keyboard,
    money_toman,
    safe,
)

router = Router(name="wallet")

DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
TOPUP_STATES = {
    "pending": "در انتظار پرداخت",
    "credited": "تأیید و واریز شد",
    "cash_credited": "پس از بررسی به کیف پول واریز شد",
    "cancelled": "لغو شد",
    "expired": "منقضی شد",
}


class WalletInput(StatesGroup):
    topup_amount = State()
    transfer_recipient = State()
    transfer_amount = State()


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
) -> None:
    await state.clear()
    view = await asyncio.to_thread(bot_domain.wallet_overview, customer)
    text = (
        "<b>💰 کیف پول</b>\n"
        f"موجودی نقدی: <b>{money_toman(view.cash_rial)} تومان</b>\n"
        f"اعتبار هدیه: <b>{money_toman(view.promotional_rial)} تومان</b>\n"
    )
    if view.held_rial:
        text += f"رزروشده برای سفارش در جریان: {money_toman(view.held_rial)} تومان\n"
    text += (
        "\n<i>اعتبار هدیه فقط برای خرید یا تمدید سرویس قابل استفاده است "
        "و قابل انتقال یا برداشت نیست.</i>"
    )
    rows: list[list[InlineKeyboardButton]] = []
    if view.topup_enabled:
        rows.append([button("شارژ کیف پول", callback_data="wallet:topup", style="primary")])
    elif view.support.contact_url:
        text += "\n\nشارژ مستقیم فعلاً فعال نیست؛ برای شارژ با پشتیبانی هماهنگ کنید."
        rows.append([button("درخواست شارژ از پشتیبانی", url=str(view.support.contact_url))])
    second = [button("تراکنش‌ها", callback_data="wallet:hist:0")]
    if view.transfer_enabled:
        second.insert(0, button("انتقال موجودی", callback_data="wallet:transfer"))
    rows.append(second)
    rows.append([button("درخواست‌های شارژ", callback_data="wallet:topups")])
    await edit_or_send(callback, text, keyboard(add_navigation(rows, Navigation(1, "nav:home"))))


@router.callback_query(F.data.startswith("wallet:hist:"))
async def wallet_history(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    value = (callback.data or "").rsplit(":", 1)[1]
    if not value.isascii() or not value.isdigit() or len(value) > 4:
        await callback.answer("این گزینه دیگر معتبر نیست.", show_alert=True)
        return
    page = int(value)
    items, more = await asyncio.to_thread(bot_domain.wallet_history, customer, page)
    lines = []
    for item in items:
        sign = "➕" if item.signed_rial > 0 else "➖"
        source = "هدیه" if item.source == "promotional" else "نقدی"
        lines.append(
            f"{sign} <b>{money_toman(abs(item.signed_rial))}</b> تومان · {safe(item.label)}"
            f" · {source}\n<i>{jalali(item.at)}</i>"
        )
    text = "<b>تراکنش‌های کیف پول</b>\n" + ("\n".join(lines) or "هنوز تراکنشی ثبت نشده است.")
    pager = []
    if page > 0:
        pager.append(button("قبلی ‹", callback_data=f"wallet:hist:{page - 1}"))
    if more:
        pager.append(button("› بعدی", callback_data=f"wallet:hist:{page + 1}"))
    await edit_or_send(callback, text, _wallet_nav([pager]))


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
        await callback.answer("شارژ کیف پول فعلاً در دسترس نیست.", show_alert=True)
        return
    await state.set_state(WalletInput.topup_amount)
    presets = [
        button(f"{money_toman(amount)} تومان", callback_data=f"tu-amt:{amount}")
        for amount in view.topup_presets_rial
    ]
    rows = [presets[index : index + 2] for index in range(0, len(presets), 2)]
    text = (
        "<b>شارژ کیف پول</b>\n"
        f"مبلغ دلخواه را به تومان بفرستید یا یکی از مبالغ را انتخاب کنید.\n"
        f"حداقل {money_toman(view.topup_min_rial)} و حداکثر "
        f"{money_toman(view.topup_max_rial)} تومان."
    )
    if view.bonus_enabled:
        text += "\n🎁 برای مبالغ مشمول، پاداش اعتبار هدیه هم در نظر گرفته می‌شود."
    await edit_or_send(callback, text, _wallet_nav(rows))


async def _topup_confirm(
    event: Message | CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    amount_rial: int,
) -> None:
    try:
        _, bonus = await asyncio.to_thread(bot_domain.topup_quote, customer, amount_rial)
    except (WalletFeatureUnavailable, TransferLimit, ValueError):
        if isinstance(event, CallbackQuery):
            await event.answer("این مبلغ مجاز نیست.", show_alert=True)
        else:
            await event.answer("این مبلغ در محدوده مجاز نیست؛ مبلغ دیگری بفرستید.")
        return
    text = f"<b>تأیید شارژ</b>\nمبلغ شارژ: <b>{money_toman(amount_rial)} تومان</b>\n"
    if bonus:
        text += (
            f"🎁 پاداش: <b>{money_toman(bonus)} تومان</b> اعتبار هدیه "
            "(پس از تأیید پرداخت، فقط برای خرید سرویس)\n"
        )
    text += (
        "\nپس از تأیید، صفحه پرداخت کارت‌به‌کارت باز می‌شود. "
        "موجودی فقط پس از تأیید پرداخت اضافه می‌شود؛ ارسال رسید به‌تنهایی شارژ نیست."
    )
    rows = [
        [
            button(
                "تأیید و پرداخت",
                callback_data=f"tu-ok:{amount_rial}:{new_nonce()}",
                style="success",
            )
        ]
    ]
    markup = _wallet_nav(rows, 3, "wallet:topup")
    if isinstance(event, CallbackQuery):
        await edit_or_send(event, text, markup)
    else:
        await event.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("tu-amt:"))
async def topup_preset(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    value = (callback.data or "").split(":", 1)[1]
    if not value.isascii() or not value.isdigit() or len(value) > 18:
        await callback.answer("این گزینه دیگر معتبر نیست.", show_alert=True)
        return
    await _topup_confirm(callback, customer, bot_domain, int(value))


@router.message(WalletInput.topup_amount)
async def topup_amount(
    message: Message, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    toman = parse_toman(message.text)
    if toman is None or toman <= 0:
        await message.answer("مبلغ را فقط به عدد و به تومان بفرستید؛ مثلاً 500000")
        return
    await _topup_confirm(message, customer, bot_domain, toman * 10)


async def _topup_payment(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    topup_id: UUID,
) -> None:
    me = await bot.me()
    try:
        url = await asyncio.to_thread(bot_domain.topup_payment, customer, topup_id, me.username)
    except (ValueError, LookupError, PermissionError):
        await callback.answer("پرداخت فعلاً آماده نیست؛ کمی بعد تلاش کنید.", show_alert=True)
        return
    view = await asyncio.to_thread(bot_domain.topup, customer, topup_id)
    text = (
        "<b>پرداخت شارژ کیف پول</b>\n"
        f"مبلغ شارژ: <b>{money_toman(view.amount_rial)} تومان</b>\n"
        "مبلغ دقیق قابل واریز و شماره کارت در صفحه پرداخت نمایش داده می‌شود. "
        "پس از واریز، رسید را همان‌جا ارسال کنید."
    )
    rows = [
        [button("باز کردن صفحه پرداخت", web_app_url=url, style="primary")],
        [button("بررسی وضعیت", callback_data=cb("tu-st", topup_id))],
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
        topup = await asyncio.to_thread(
            bot_domain.create_topup, customer, amount, key=f"telegram-topup:{nonce}"
        )
    except PermissionError:
        await callback.answer(
            "چند درخواست شارژ پرداخت‌نشده دارید؛ ابتدا آن‌ها را پرداخت یا لغو کنید.",
            show_alert=True,
        )
        return
    except (ValueError, LookupError):
        await callback.answer("شارژ کیف پول فعلاً در دسترس نیست.", show_alert=True)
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
        await callback.answer("این گزینه دیگر معتبر نیست.", show_alert=True)
        return
    await _topup_payment(callback, bot, customer, bot_domain, topup_id)


TOPUP_DETAIL = {
    "unpaid": "هنوز پرداختی ثبت نشده است.",
    "awaiting": "منتظر واریز و ارسال رسید در صفحه پرداخت هستیم.",
    "in_review": (
        "🧾 رسید شما در حال بررسی است. پس از تأیید، موجودی اضافه می‌شود.\n"
        "اگر مبلغ دقیق واریز نشده باشد، بررسی ممکن است تا ۲۴ ساعت طول بکشد."
    ),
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
        await callback.answer("این درخواست در دسترس نیست.", show_alert=True)
        return
    text = f"<b>شارژ {money_toman(view.amount_rial)} تومان</b>\n"
    if view.bonus_rial:
        text += f"🎁 پاداش: {money_toman(view.bonus_rial)} تومان اعتبار هدیه\n"
    if detail.state == "rejected":
        text += "⚠️ رسید تأیید نشد." + (f"\nدلیل: {safe(detail.reason)}" if detail.reason else "")
    else:
        text += TOPUP_DETAIL.get(detail.state, "در حال بررسی")
    rows = []
    if view.status == "pending" and detail.state in {"unpaid", "awaiting", "expired", "rejected"}:
        rows.append([button("پرداخت", callback_data=cb("tu-pay", topup_id), style="primary")])
        rows.append([button("لغو درخواست", callback_data=cb("tu-x", topup_id), style="danger")])
    if detail.state in {"rejected", "in_review", "lapsed"}:
        rows.append([button("پشتیبانی پرداخت", callback_data="tk-cat:payment")])
    rows.append([button("بررسی دوباره", callback_data=cb("tu-st", topup_id))])
    await edit_or_send(callback, text, _wallet_nav(rows, 2, "wallet:topups"))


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
        await callback.answer(
            "این درخواست قابل لغو نیست؛ اگر رسید فرستاده‌اید، منتظر نتیجه بررسی بمانید.",
            show_alert=True,
        )
        return
    await callback.answer("درخواست شارژ لغو شد.")
    await topups_list(callback, customer, bot_domain)


@router.callback_query(F.data == "wallet:topups")
async def topups_list(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    items = await asyncio.to_thread(bot_domain.recent_topups, customer)
    rows = [
        [
            button(
                f"{money_toman(item.amount_rial)} تومان — {TOPUP_STATES.get(item.status, '')}",
                callback_data=cb("tu-st", item.id),
            )
        ]
        for item in items
    ]
    text = "<b>درخواست‌های شارژ</b>" + ("" if items else "\nهنوز درخواستی ثبت نکرده‌اید.")
    await edit_or_send(callback, text, _wallet_nav(rows))


# ---------------------------------------------------------------- transfer


@router.callback_query(F.data == "wallet:transfer")
async def transfer_start(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    try:
        allowance = await asyncio.to_thread(bot_domain.transfer_allowance, customer)
        view = await asyncio.to_thread(bot_domain.wallet_overview, customer)
    except (WalletFeatureUnavailable, ValueError, LookupError):
        await callback.answer("انتقال موجودی فعلاً در دسترس نیست.", show_alert=True)
        return
    if allowance["remaining_count"] <= 0:
        await callback.answer("سقف تعداد انتقال امروز شما پر شده است.", show_alert=True)
        return
    await state.set_state(WalletInput.transfer_recipient)
    rows = [
        [
            button(
                "کپی شناسه من",
                callback_data="account:copy",
                copy_value=str(view.telegram_id),
            )
        ]
    ]
    await edit_or_send(
        callback,
        "<b>انتقال موجودی نقدی</b>\n"
        f"موجودی نقدی قابل انتقال: <b>{money_toman(view.cash_rial)} تومان</b>\n"
        f"هر انتقال: {money_toman(allowance['min_rial'])} تا "
        f"{money_toman(allowance['max_rial'])} تومان\n\n"
        "شناسه عددی تلگرام گیرنده را بفرستید. گیرنده باید قبلاً عضو ربات شده باشد.\n"
        f"شناسه شما: <code>{view.telegram_id}</code>",
        _wallet_nav(rows),
    )


@router.message(WalletInput.transfer_recipient)
async def transfer_recipient(
    message: Message,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    value = parse_toman(message.text)
    try:
        if value is None or value <= 0:
            raise LookupError("Invalid ID")
        recipient = await asyncio.to_thread(bot_domain.transfer_recipient, customer, value)
    except (LookupError, ValueError, WalletFeatureUnavailable):
        await message.answer("گیرنده با این شناسه پیدا نشد یا امکان دریافت ندارد.")
        return
    await state.update_data(transfer_to=recipient.telegram_id)
    await state.set_state(WalletInput.transfer_amount)
    who = f"@{recipient.username}" if recipient.username else "بدون نام کاربری"
    await message.answer(
        f"گیرنده: <b>{safe(who)}</b> — <code>{recipient.telegram_id}</code>\n"
        "اگر گیرنده درست است، مبلغ انتقال را به تومان بفرستید.",
        reply_markup=_wallet_nav([], 3, "wallet:transfer"),
    )


@router.message(WalletInput.transfer_amount)
async def transfer_amount(
    message: Message,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    toman = parse_toman(message.text)
    data = await state.get_data()
    recipient = data.get("transfer_to")
    if toman is None or toman <= 0 or not isinstance(recipient, int):
        await message.answer("مبلغ را فقط به عدد و به تومان بفرستید.")
        return
    try:
        allowance = await asyncio.to_thread(bot_domain.transfer_allowance, customer)
        target = await asyncio.to_thread(bot_domain.transfer_recipient, customer, recipient)
    except (LookupError, ValueError, WalletFeatureUnavailable):
        await state.clear()
        await message.answer("انتقال فعلاً در دسترس نیست.")
        return
    amount = toman * 10
    if not allowance["min_rial"] <= amount <= allowance["max_rial"]:
        await message.answer("این مبلغ در محدوده مجاز انتقال نیست؛ مبلغ دیگری بفرستید.")
        return
    # The confirmation is bound to this exact amount and recipient: an older confirm button
    # (shown for a different amount) can never execute the newest entry.
    nonce = new_nonce()
    await state.update_data(transfer_amount=amount, transfer_nonce=nonce)
    who = f"@{target.username}" if target.username else "بدون نام کاربری"
    rows = [
        [
            button(
                "تأیید انتقال",
                callback_data=f"tr-ok:{nonce}",
                style="success",
            )
        ],
        [button("انصراف", callback_data="menu:wallet")],
    ]
    await message.answer(
        "<b>تأیید انتقال</b>\n"
        f"مبلغ: <b>{money_toman(amount)} تومان</b> از موجودی نقدی\n"
        f"گیرنده: <b>{safe(who)}</b> — <code>{target.telegram_id}</code>\n\n"
        "لطفاً شناسه گیرنده را با دقت بررسی کنید. اعتبار هدیه قابل انتقال نیست.",
        reply_markup=keyboard(rows),
    )


@router.callback_query(F.data.startswith("tr-ok:"), WalletInput.transfer_amount)
async def transfer_confirm(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    data = await state.get_data()
    recipient, amount = data.get("transfer_to"), data.get("transfer_amount")
    try:
        nonce = valid_nonce((callback.data or "").split(":", 1)[1])
        if (
            not isinstance(recipient, int)
            or not isinstance(amount, int)
            or nonce != data.get("transfer_nonce")
        ):
            await callback.answer(
                "این تأیید قدیمی است؛ از آخرین پیام تأیید استفاده کنید.", show_alert=True
            )
            return
        view = await asyncio.to_thread(
            bot_domain.create_transfer,
            customer,
            recipient,
            amount,
            key=f"telegram-transfer:{pack_uuid(customer.user_id)}:{nonce}",
        )
    except TransferLimit:
        await callback.answer("سقف انتقال امروز یا محدوده مبلغ رعایت نشده است.", show_alert=True)
        return
    except (ValueError, LookupError, PermissionError, WalletFeatureUnavailable):
        await callback.answer(
            "انتقال انجام نشد؛ موجودی نقدی یا شرایط گیرنده را بررسی کنید.", show_alert=True
        )
        return
    await state.clear()
    await edit_or_send(
        callback,
        f"✅ مبلغ <b>{money_toman(view.amount_rial)} تومان</b> به "
        f"<code>{view.recipient_telegram_id}</code> منتقل شد.",
        _wallet_nav([], 1, "nav:home"),
    )
