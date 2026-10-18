"""Wallet: balances, history, direct top-up and cash transfers (Phase 6)."""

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
from flexvpn.telegram_bot.callbacks import new_nonce, pack_uuid, unpack_uuid, valid_nonce
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.formatting import jalali
from flexvpn.telegram_bot.navigation import Navigation
from flexvpn.telegram_bot.routers.common import ensure_current_membership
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
    if view.transfer_enabled:
        second.insert(
            0,
            button(
                "انتقال موجودی", callback_data="wallet:transfer", style="primary", icon="transfer"
            ),
        )
    rows.append(second)
    rows.append([button("درخواست‌های شارژ", callback_data="wallet:topups", icon="receipt")])
    await edit_or_send(
        callback,
        content.html(),
        keyboard(add_navigation(rows, Navigation(1, "nav:home"))),
        rich=await p.rich_form(presentation, content),
    )


@router.callback_query(F.data.startswith("wallet:hist:"))
async def wallet_history(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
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
    await edit_or_send(callback, content.html(), _wallet_nav([pager]))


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
        button(f"{money_toman(amount)} تومان", callback_data=f"tu-amt:{amount}", style="primary")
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
        url = await asyncio.to_thread(bot_domain.topup_payment, customer, topup_id, me.username)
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
        topup = await asyncio.to_thread(
            bot_domain.create_topup, customer, amount, key=f"telegram-topup:{nonce}"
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
    if detail.state in {"rejected", "in_review", "lapsed"}:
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
    items = await asyncio.to_thread(bot_domain.recent_topups, customer)
    rows = [
        [
            button(
                f"{money_toman(item.amount_rial)} تومان — {TOPUP_STATES.get(item.status, '')}",
                callback_data=cb("tu-st", item.id),
                # Requests still awaiting payment are the ones that need an action.
                style="primary" if item.status == "pending" else None,
            )
        ]
        for item in items
    ]
    text = p.screen(
        p.Title("receipt", "درخواست‌های شارژ"),
        p.line("برای دیدن وضعیت، یک درخواست را انتخاب کنید.")
        if items
        else p.line("هنوز درخواستی ثبت نکرده‌اید."),
    ).html()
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
        await answer(callback, "انتقال موجودی فعلاً در دسترس نیست.", show_alert=True)
        return
    if allowance["remaining_count"] <= 0:
        await answer(callback, "سقف تعداد انتقال امروز شما پر شده است.", show_alert=True)
        return
    await state.set_state(WalletInput.transfer_recipient)
    rows = [
        [
            button(
                "کپی شناسه من",
                callback_data="account:copy",
                copy_value=str(view.telegram_id),
                icon="copy",
            )
        ]
    ]
    text = p.screen(
        p.Title("transfer", "انتقال موجودی نقدی"),
        p.fields(
            p.Field("قابل انتقال", f"{money_toman(view.cash_rial)} تومان", "wallet"),
            p.Field(
                "هر انتقال",
                f"{money_toman(allowance['min_rial'])} تا "
                f"{money_toman(allowance['max_rial'])} تومان",
            ),
            p.Field("شناسه شما", p.Code(str(view.telegram_id)), "id"),
        ),
        p.line("شناسه عددی تلگرام گیرنده را بفرستید."),
        p.note("گیرنده باید قبلاً عضو ربات شده باشد."),
    ).html()
    await edit_or_send(callback, text, _wallet_nav(rows))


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
        await message.answer(
            f"{p.icon('warning')} گیرنده با این شناسه پیدا نشد یا امکان دریافت ندارد.",
            reply_markup=_wallet_nav([]),
        )
        return
    await state.update_data(transfer_to=recipient.telegram_id)
    await state.set_state(WalletInput.transfer_amount)
    who = f"@{recipient.username}" if recipient.username else "بدون نام کاربری"
    text = p.screen(
        p.Title("account", "گیرنده"),
        p.fields(
            p.Field("نام کاربری", who),
            p.Field("شناسه", p.Code(str(recipient.telegram_id)), "id"),
        ),
        p.line("اگر گیرنده درست است، مبلغ انتقال را به تومان بفرستید."),
    ).html()
    await edit_or_send(message, text, _wallet_nav([], 3, "wallet:transfer"))
    discard_input(message)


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
        await message.answer("مبلغ را فقط به عدد و به تومان بفرستید.", reply_markup=_wallet_nav([]))
        return
    try:
        allowance = await asyncio.to_thread(bot_domain.transfer_allowance, customer)
        target = await asyncio.to_thread(bot_domain.transfer_recipient, customer, recipient)
    except (LookupError, ValueError, WalletFeatureUnavailable):
        await state.clear()
        await message.answer("انتقال فعلاً در دسترس نیست.", reply_markup=_wallet_nav([]))
        return
    amount = toman * 10
    if not allowance["min_rial"] <= amount <= allowance["max_rial"]:
        await message.answer(
            "این مبلغ در محدوده مجاز انتقال نیست؛ مبلغ دیگری بفرستید.",
            reply_markup=_wallet_nav([]),
        )
        return
    # The confirmation is bound to this exact amount and recipient: an older confirm button
    # (shown for a different amount) can never execute the newest entry.
    nonce = new_nonce()
    await state.update_data(transfer_amount=amount, transfer_nonce=nonce)
    who = f"@{target.username}" if target.username else "بدون نام کاربری"
    rows = [
        [
            # Irreversible money movement: a clear primary action, not a "positive" green.
            button("تأیید انتقال", callback_data=f"tr-ok:{nonce}", style="primary", icon="transfer")
        ],
        [button("انصراف", callback_data="menu:wallet")],
    ]
    text = p.screen(
        p.Title("transfer", "تأیید انتقال"),
        p.fields(
            p.Field("مبلغ", f"{money_toman(amount)} تومان", "wallet"),
            p.Field("گیرنده", who, "account"),
            p.Field("شناسه گیرنده", p.Code(str(target.telegram_id)), "id"),
        ),
        p.line(p.Emoji("warning"), " لطفاً شناسه گیرنده را با دقت بررسی کنید؛ انتقال برگشت ندارد."),
        p.note("انتقال فقط از موجودی نقدی است؛ اعتبار هدیه قابل انتقال نیست."),
    ).html()
    # A fresh screen disarms an older confirmation for a different amount.
    await edit_or_send(message, text, keyboard(rows))
    discard_input(message)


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
            await answer(
                callback, "این تأیید قدیمی است؛ از آخرین پیام تأیید استفاده کنید.", show_alert=True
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
        await answer(callback, "سقف انتقال امروز یا محدوده مبلغ رعایت نشده است.", show_alert=True)
        return
    except (ValueError, LookupError, PermissionError, WalletFeatureUnavailable):
        await answer(
            callback,
            "انتقال انجام نشد؛ موجودی نقدی یا شرایط گیرنده را بررسی کنید.",
            show_alert=True,
        )
        return
    await state.clear()
    text = p.screen(
        p.Title("success", "انتقال انجام شد"),
        p.fields(
            p.Field("مبلغ", f"{money_toman(view.amount_rial)} تومان", "wallet"),
            p.Field("گیرنده", p.Code(str(view.recipient_telegram_id)), "id"),
        ),
    ).html()
    await edit_or_send(
        callback,
        text,
        keyboard(
            add_navigation(
                [[button("کیف پول", callback_data="menu:wallet", style="primary", icon="wallet")]],
                Navigation(1, "nav:home"),
            )
        ),
    )
