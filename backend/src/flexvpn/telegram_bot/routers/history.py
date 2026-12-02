"""Stage 2 (#49): «سفارش‌ها و پرداخت‌های من» — a permanent, paginated history.

Every screen is read-only and rebuilt from database rows, so it survives /start, deleted chat
messages and expired Mini App sessions. Viewing never creates an order, attempt, reservation
or idempotency record: the only payment-page button reopens the current live attempt by its
existing token, and new payments go through the existing explicit `payf:`/`pay:`/`tu-pay:`
buttons. Callbacks: `oh:<f>:<page>` list, `oh-o:`/`oh-t:<id>:<f><page>` detail,
`oh-p:<o|t><id>:<f><page>:<n>` all attempts, `oh-s:<attempt id>` linked payment support.
"""

import asyncio
import re
from uuid import UUID

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton

from flexvpn.customer_history import (
    ATTEMPT_PAGE_SIZE,
    FILTERS,
    MAX_PAGE,
    PAGE_SIZE,
    AttemptRecord,
    HistoryDetail,
    HistoryItem,
)
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.callbacks import callback as cb
from flexvpn.telegram_bot.callbacks import pack_uuid, unpack_uuid
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.formatting import jalali, jalali_date
from flexvpn.telegram_bot.navigation import Navigation
from flexvpn.telegram_bot.routers.common import payment_support_button
from flexvpn.telegram_bot.ui import add_navigation, answer, button, edit_or_send, keyboard
from flexvpn.telegram_bot.ui import money_toman as toman

router = Router(name="history")
UNAVAILABLE = "این مورد در دسترس نیست."
CONTEXT = re.compile(r"^([aot])(\d{1,3})$")

KINDS = {
    "purchase": "خرید",
    "renewal": "تمدید",
    "gift_purchase": "خرید هدیه",
    "gift_renewal": "تمدید هدیه",
    "topup": "شارژ کیف پول",
}
STATES = {
    "unpaid": "در انتظار پرداخت",
    "awaiting": "در انتظار واریز",
    "in_review": "رسید در حال بررسی",
    "late_review": "رسید در حال بررسی",
    "rejected": "رد شد",
    "cash_credited": "به کیف پول نقدی اضافه شد",
    "expired": "مهلت پرداخت تمام شد",
    "paid": "پرداخت تأیید شد",
    "delivered": "تحویل شد",
    "manual_review": "تحویل در حال بررسی",
    "closed": "بسته شد",
    "lapsed": "مهلت درخواست تمام شد",
}
EXPLAIN = {
    "unpaid": "هنوز پرداختی ثبت نشده است.",
    "awaiting": "منتظر واریز و ارسال رسید در صفحه پرداخت هستیم.",
    "in_review": "رسید شما دریافت شده و در حال بررسی است؛ پرداخت دوباره لازم نیست.",
    "late_review": (
        "رسید واریز بعد از پایان مهلت دریافت شده و دستی بررسی می‌شود؛ پرداخت دوباره لازم نیست."
    ),
    "expired": "مهلت این پرداخت تمام شده است؛ مبلغ قبلی را واریز نکنید.",
    "cash_credited": "مبلغ واریزی پس از بررسی به کیف پول نقدی شما اضافه شد.",
    "paid": "پرداخت تأیید شده است.",
    "delivered": "پرداخت تأیید شده و سرویس آماده است.",
    "manual_review": "پرداخت تأیید شده است؛ آماده‌سازی سرویس به بررسی پشتیبانی نیاز دارد و "
    "نتیجه همین‌جا اطلاع داده می‌شود.",
    "closed": "این مورد بسته شده و دیگر قابل پرداخت نیست.",
    "lapsed": "مهلت این درخواست تمام شده است. اگر واریز کرده‌اید، از «پشتیبانی پرداخت» پیگیری کنید.",
}
ATTEMPT_STATES = {
    "awaiting": "در انتظار واریز",
    "in_review": "رسید در حال بررسی",
    "late_review": "رسید واریز بعد از پایان مهلت در حال بررسی",
    "accepted": "تأیید شد",
    "rejected": "رد شد",
    "cash_credited": "به کیف پول نقدی اضافه شد",
    "expired": "مهلت تمام شد",
    "cancelled": "لغو شد",
}
TOPUP_PAID = "شارژ شد"


def _context(value: str) -> tuple[str, int]:
    match = CONTEXT.fullmatch(value)
    if match is None:
        raise ValueError("Malformed context")
    return match.group(1), int(match.group(2))


# Issue #95: every customer state falls in one scannable group with its status mark.
GROUP_EMOJI = {"done": "success", "pending": "time", "action": "payment", "failed": "error"}
GROUP_LABELS = {
    "done": "موفق",
    "pending": "در جریان",
    "action": "نیازمند پرداخت",
    "failed": "ناموفق",
}


def _group(item: HistoryItem) -> str:
    if item.state in {"unpaid", "awaiting"}:
        return "action"
    if item.state in {"delivered", "cash_credited"} or (
        item.source == "topup" and item.state == "paid"
    ):
        return "done"
    if item.state in {"rejected", "expired", "closed", "lapsed"}:
        return "failed"
    return "pending"  # receipt in review, paid and being prepared, delivery under review


def _state(item: HistoryItem | HistoryDetail) -> str:
    if item.source == "topup" and item.state == "paid":
        return TOPUP_PAID
    return STATES.get(item.state, "در حال بررسی")


# ---------------------------------------------------------------- list


@router.callback_query(F.data == "menu:history")
async def history_home(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
) -> None:
    await render_list(callback, customer, bot_domain, "a", 0, presentation)


@router.callback_query(F.data.startswith("oh:"))
async def history_page(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    presentation: p.Presentation | None = None,
) -> None:
    parts = (callback.data or "").split(":")
    if (
        len(parts) != 3
        or parts[1] not in FILTERS
        or not parts[2].isdigit()
        or not 0 <= int(parts[2]) <= MAX_PAGE
    ):
        await answer(callback, "این صفحه دیگر معتبر نیست.", show_alert=True)
        return
    await render_list(callback, customer, bot_domain, parts[1], int(parts[2]), presentation)


async def render_list(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    kind_filter: str,
    page: int,
    presentation: p.Presentation | None = None,
) -> None:
    try:
        items, more = await asyncio.to_thread(bot_domain.history_page, customer, kind_filter, page)
        if not items and page > 0:  # past the end (e.g. an old keyboard): first page instead
            page = 0
            items, more = await asyncio.to_thread(bot_domain.history_page, customer, kind_filter, 0)
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "این صفحه دیگر معتبر نیست.", show_alert=True)
        return
    context = f"{kind_filter}{page}"
    first = page * PAGE_SIZE + 1
    # Issue #95: one scannable line per item (status mark, kind, amount, date, state) and a
    # compact numbered button per item, instead of repeating the same summary on buttons.
    lines: list[p.Line] = []
    for index, item in enumerate(items, start=first):
        lines.append(
            p.line(
                p.Emoji(GROUP_EMOJI[_group(item)]),
                " ",
                p.Bold(f"{index}. {KINDS[item.kind]}"),
                f" · {toman(item.amount_rial)} تومان",
            )
        )
        lines.append(p.line(jalali_date(item.created_at), f" · {_state(item)}"))
    numbered = [
        button(
            str(index),
            callback_data=cb("oh-o" if item.source == "order" else "oh-t", item.id, context),
            style="primary" if _group(item) == "action" else None,
            icon=GROUP_EMOJI[_group(item)],
        )
        for index, item in enumerate(items, start=first)
    ]
    rows: list[list[InlineKeyboardButton]] = [
        numbered[start : start + 4] for start in range(0, len(numbered), 4)
    ]
    pager = []
    if page > 0:
        pager.append(button("قبلی", callback_data=f"oh:{kind_filter}:{page - 1}"))
    if more and page < MAX_PAGE:
        pager.append(button("بعدی", callback_data=f"oh:{kind_filter}:{page + 1}"))
    rows.append(pager)
    labels = {"a": "همه", "o": "سفارش‌ها", "t": "شارژها"}
    rows.append(
        [
            button(("• " if key == kind_filter else "") + label, callback_data=f"oh:{key}:0")
            for key, label in labels.items()
        ]
    )
    content = p.screen(p.Title("history", "سفارش‌ها و پرداخت‌های من"))
    if lines:
        content.add(
            *lines,
            p.note(
                *(
                    (p.Emoji(GROUP_EMOJI[group]), f" {label}  ")
                    for group, label in GROUP_LABELS.items()
                ),
                f"· صفحه {page + 1}" if page or more else "",
            ),
            p.note("برای جزئیات، رسید و نتیجهٔ بررسی، شمارهٔ مورد را بزنید."),
        )
    else:
        content.add(p.line("هنوز سفارش یا درخواست شارژی ثبت نکرده‌اید."))
    back = "menu:wallet" if kind_filter == "t" else "nav:home"
    # Stage 5.5 (#86): an information list, so Rich-mode customers get it as a Rich Message;
    # order and payment details stay classic.
    await edit_or_send(
        callback,
        content.html(),
        keyboard(add_navigation(rows, Navigation(1, back))),
        rich=await p.rich_form(presentation, content),
    )


# ---------------------------------------------------------------- detail


def _attempt_lines(record: AttemptRecord, *, current: bool) -> list[p.Line]:
    status = ATTEMPT_STATES.get(record.state, "در حال بررسی")
    lines = [
        p.line(p.Bold(f"پرداخت {record.number}"), " · ", jalali(record.created_at)),
        # A payable exact amount is shown only on the payment page (bot currency unchanged,
        # OD-2 open); past attempts keep their amount as history, marked not payable.
        p.line(f"بانک: {record.bank_name}")
        if record.state == "awaiting"
        else p.line(f"مبلغ: {toman(record.amount_rial)} تومان · {record.bank_name}"),
        p.line(f"وضعیت: {status}"),
    ]
    if record.receipt_at is not None:
        kind = "بعد از پایان مهلت" if record.receipt_type == "late" else "عادی"
        lines.append(p.line(f"رسید ({kind}): ارسال شد · ", jalali(record.receipt_at)))
    elif record.late_claimed:
        lines.append(p.line("واریز بعد از پایان مهلت اعلام شد؛ رسید هنوز ارسال نشده است."))
    else:
        lines.append(p.line("رسید: ارسال نشده"))
    if record.decided_at is not None and record.state in {"accepted", "rejected", "cash_credited"}:
        lines.append(p.line("زمان بررسی: ", jalali(record.decided_at)))
    if record.reason:
        lines.append(p.line(f"دلیل رد: {record.reason}"))
    if record.cash_credited_rial:
        lines.append(p.line(f"مبلغ اضافه‌شده: {toman(record.cash_credited_rial)} تومان"))
    if record.state == "awaiting" and current:
        lines.append(p.line("مبلغ دقیق، شماره کارت و مهلت را در صفحه پرداخت ببینید."))
    elif record.state in {"expired", "cancelled"}:
        lines.append(p.line("این مبلغ دیگر قابل واریز نیست."))
    return lines


async def _detail(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    source: str,
) -> None:
    prefix = "oh-o" if source == "order" else "oh-t"
    try:
        parts = (callback.data or "").split(":")
        if len(parts) != 3:
            raise ValueError("Malformed callback")
        target_id = unpack_uuid(parts[1])
        kind_filter, page = _context(parts[2])
        read = bot_domain.order_history if source == "order" else bot_domain.topup_history
        detail = await asyncio.to_thread(read, customer, target_id)
        late = (
            await asyncio.to_thread(bot_domain.late_state, customer, target_id)
            if source == "order"
            else None
        )
    except (ValueError, LookupError, PermissionError):
        await answer(callback, UNAVAILABLE, show_alert=True)
        return
    context = f"{kind_filter}{page}"
    content = p.screen(
        p.Title("receipt", detail.title),
        p.fields(
            p.Field("شماره پیگیری", p.Ltr(str(detail.id)[:8]), "id"),
            p.Field("تاریخ ثبت", jalali(detail.created_at), "calendar"),
            p.Field("مبلغ", f"{toman(detail.amount_rial)} تومان", "payment"),
            p.Field("از کیف پول", f"{toman(detail.wallet_rial)} تومان", "wallet")
            if detail.wallet_rial
            else None,
            p.Field("پاداش اعتبار هدیه", f"{toman(detail.bonus_rial)} تومان", "gift")
            if detail.bonus_rial
            else None,
            p.Field("وضعیت", _state(detail), "info"),
        ),
    )
    if detail.source == "topup" and detail.state == "paid":
        content.add(p.line("مبلغ به کیف پول شما اضافه شد."))
    elif detail.state == "rejected" and detail.latest is not None and detail.latest.reason:
        content.add(p.line(p.Emoji("warning"), " ", p.Bold("رسید پرداخت تأیید نشد.")))
        content.add(p.quote(f"دلیل: {detail.latest.reason}"))
    elif detail.state == "rejected":
        content.add(p.line(p.Emoji("warning"), " ", p.Bold("رسید پرداخت تأیید نشد.")))
    else:
        content.add(p.line(EXPLAIN.get(detail.state, "")) if detail.state in EXPLAIN else None)
    latest = detail.latest
    if latest is not None:
        content.add(
            p.Section("payment", "آخرین پرداخت"),
            *_attempt_lines(latest, current=detail.open_token is not None),
        )
    rows: list[list[InlineKeyboardButton]] = []
    if detail.open_token is not None:
        me = await bot.me()
        rows.append(
            [
                button(
                    "باز کردن صفحه پرداخت",
                    web_app_url=bot_domain.payment_url(detail.open_token, me.username),
                    style="primary",
                    icon="payment",
                )
            ]
        )
    rows.extend(_payment_actions(detail, late is not None and late.available))
    if len(detail.attempts) > 1:
        rows.append(
            [
                button(
                    f"سوابق پرداخت ({len(detail.attempts)})",
                    callback_data=cb("oh-p", f"{source[0]}{pack_uuid(detail.id)}", context, "0"),
                    icon="history",
                )
            ]
        )
    support = (
        cb("oh-s", latest.id)
        if latest is not None
        else ("tk-cat:payment" if detail.state not in {"delivered", "paid"} else None)
    )
    if support is not None:
        rows.append([await payment_support_button(bot_domain, customer, support)])
    rows.append(
        [button("بررسی دوباره وضعیت", callback_data=cb(prefix, detail.id, context), icon="renew")]
    )
    await edit_or_send(
        callback,
        content.html(),
        keyboard(add_navigation(rows, Navigation(2, f"oh:{kind_filter}:{page}"))),
    )


def _payment_actions(detail: HistoryDetail, late: bool) -> list[list[InlineKeyboardButton]]:
    """Explicit payment buttons; none while a receipt is under review or the target is closed."""
    rows = []
    if detail.source == "order":
        open_order = detail.status in {"pending", "reserved"}
        if not open_order:
            return []
        if detail.state in {"unpaid", "cash_credited"}:
            rows.append(
                [
                    button(
                        "پرداخت",
                        callback_data=cb("payf", detail.id),
                        style="primary",
                        icon="payment",
                    )
                ]
            )
        elif detail.state == "expired":
            if late:
                rows.append(
                    [
                        button(
                            "واریز بعد از پایان مهلت",
                            callback_data=cb("pay-late", detail.id),
                            icon="receipt",
                        )
                    ]
                )
            rows.append(
                [
                    button(
                        "پرداخت جدید (مبلغ تازه)",
                        callback_data=cb("pay", detail.id),
                        style="primary",
                        icon="payment",
                    )
                ]
            )
        return rows
    if detail.status != "pending":
        return []
    if detail.state in {"unpaid", "expired", "rejected"}:
        label = "پرداخت" if detail.state == "unpaid" else "پرداخت جدید (مبلغ تازه)"
        rows.append(
            [
                button(
                    label,
                    callback_data=cb("tu-pay", detail.id),
                    style="primary",
                    icon="payment",
                )
            ]
        )
    if detail.state in {"unpaid", "awaiting", "expired", "rejected"}:
        rows.append(
            [
                button(
                    "لغو درخواست",
                    callback_data=cb("tu-x", detail.id),
                    style="danger",
                    icon="trash",
                )
            ]
        )
    return rows


@router.callback_query(F.data.startswith("oh-o:"))
async def order_detail(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    await _detail(callback, bot, customer, bot_domain, "order")


@router.callback_query(F.data.startswith("oh-t:"))
async def topup_detail(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    await _detail(callback, bot, customer, bot_domain, "topup")


# ---------------------------------------------------------------- every attempt


@router.callback_query(F.data.startswith("oh-p:"))
async def attempts(
    callback: CallbackQuery, customer: VerifiedCustomerPrincipal, bot_domain: BotDomain
) -> None:
    try:
        parts = (callback.data or "").split(":")
        if len(parts) != 4 or parts[1][:1] not in ("o", "t") or not parts[3].isdigit():
            raise ValueError("Malformed callback")
        source = "order" if parts[1][0] == "o" else "topup"
        target_id = unpack_uuid(parts[1][1:])
        kind_filter, page = _context(parts[2])
        number = int(parts[3])
        read = bot_domain.order_history if source == "order" else bot_domain.topup_history
        detail = await asyncio.to_thread(read, customer, target_id)
    except (ValueError, LookupError, PermissionError):
        await answer(callback, UNAVAILABLE, show_alert=True)
        return
    pages = max(1, -(-len(detail.attempts) // ATTEMPT_PAGE_SIZE))
    number = min(number, pages - 1)
    shown = detail.attempts[number * ATTEMPT_PAGE_SIZE : (number + 1) * ATTEMPT_PAGE_SIZE]
    context = f"{kind_filter}{page}"
    content = p.screen(
        p.Title("history", f"سوابق پرداخت — {detail.title}"),
        p.line(f"{len(detail.attempts)} پرداخت، از جدیدترین."),
    )
    for record in shown:
        content.add(
            p.quote(
                *(
                    item.spans
                    for item in _attempt_lines(record, current=record.id == detail.open_attempt_id)
                )
            )
        )
    key = f"{source[0]}{pack_uuid(detail.id)}"
    pager = []
    if number > 0:
        pager.append(button("قبلی", callback_data=cb("oh-p", key, context, str(number - 1))))
    if number + 1 < pages:
        pager.append(button("بعدی", callback_data=cb("oh-p", key, context, str(number + 1))))
    back = cb("oh-o" if source == "order" else "oh-t", detail.id, context)
    await edit_or_send(
        callback, content.html(), keyboard(add_navigation([pager], Navigation(3, back)))
    )


# ---------------------------------------------------------------- linked support


@router.callback_query(F.data.startswith("oh-s:"))
async def payment_support(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    """A payment ticket linked to one of the customer's own attempts (payer re-checked)."""
    from flexvpn.telegram_bot.routers.support import SupportInput

    try:
        parts = (callback.data or "").split(":")
        if len(parts) != 2:
            raise ValueError("Malformed callback")
        attempt_id: UUID = unpack_uuid(parts[1])
        title = await asyncio.to_thread(bot_domain.history_support, customer, attempt_id)
    except (ValueError, LookupError, PermissionError):
        await answer(callback, UNAVAILABLE, show_alert=True)
        return
    await state.set_state(SupportInput.new_ticket)
    await state.update_data(ticket_category="payment", payment_attempt=pack_uuid(attempt_id))
    text = p.screen(
        p.Title("support", "پشتیبانی پرداخت"),
        p.fields(p.Field("موضوع", title, "receipt")),
        p.line("مشکل پرداخت را بنویسید."),
        p.note("می‌توانید تصویر رسید یا فایل PDF را هم همراه توضیح بفرستید."),
    ).html()
    await edit_or_send(callback, text, keyboard(add_navigation([], Navigation(1, "menu:history"))))
