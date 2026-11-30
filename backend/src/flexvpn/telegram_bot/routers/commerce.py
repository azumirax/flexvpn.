"""Catalog, new purchase, new-gift purchase and payment handoff."""

import asyncio
import time
from typing import TYPE_CHECKING, Any
from uuid import UUID

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from flexvpn.access import PermissionCode
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.orders import LegacyRenewalClosed
from flexvpn.payment_config import UPLOAD_RECEIPT_TYPES
from flexvpn.renewal_codes import MESSAGES, RenewalCodeConsumed
from flexvpn.support import sniff
from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.callbacks import callback as cb
from flexvpn.telegram_bot.callbacks import new_nonce, pack_uuid, unpack_uuid, valid_nonce
from flexvpn.telegram_bot.domain import (
    BotDomain,
    CategoryView,
    CheckoutChanged,
    CheckoutOfferView,
    FundingAlreadyChosen,
    OfferExpired,
    PaymentHandoff,
    PlanView,
)
from flexvpn.telegram_bot.formatting import bytes_text
from flexvpn.telegram_bot.navigation import Navigation
from flexvpn.telegram_bot.routers.common import ensure_current_membership, member_call, screen
from flexvpn.telegram_bot.ui import (
    AttachmentTooLarge,
    add_navigation,
    answer,
    button,
    discard_input,
    edit_or_send,
    incoming_attachment,
    keyboard,
    money_toman,
)
from flexvpn.telegram_bot.ui import reply as routine

if TYPE_CHECKING:
    from flexvpn.orders import FundingPlan

router = Router(name="commerce")
# Telegram transport bound; the payment policy's own receipt limit is enforced by the service.
RECEIPT_MAX_BYTES = 10 * 1024 * 1024


class GiftPurchase(StatesGroup):
    recipient = State()
    selecting = State()


class GiftRenewal(StatesGroup):
    code = State()
    selecting = State()


def split_intent(data: str, prefix: str, *, identities: int = 1) -> tuple[list[UUID], str]:
    """Parse `prefix:<uuid>...:<nonce>`; the nonce is minted when the confirmation is rendered."""
    parts = data.split(":")
    if len(parts) != identities + 2 or parts[0] != prefix:
        raise ValueError("Malformed callback")
    return [unpack_uuid(item) for item in parts[1:-1]], valid_nonce(parts[-1])


def _categories_markup(
    categories: list[CategoryView], prefix: str, back: str
) -> InlineKeyboardMarkup:
    rows = [
        [button(item.name, callback_data=cb(prefix, item.id), icon="service")]
        for item in categories
    ]
    return keyboard(add_navigation(rows, Navigation(2, back)))


def _plan_rows(plans: list[PlanView], prefix: str) -> list[list[InlineKeyboardButton]]:
    return [
        [
            button(
                f"{item.name} — {money_toman(item.price_rial)} تومان",
                callback_data=cb(prefix, item.id),
                icon="plan",
            )
        ]
        for item in plans
    ]


def _plans_markup(plans: list[PlanView], prefix: str, back: str) -> InlineKeyboardMarkup:
    return keyboard(add_navigation(_plan_rows(plans, prefix), Navigation(3, back)))


def _retry_markup() -> InlineKeyboardMarkup:
    """Under an invalid typed answer: retry by typing again, or leave the step."""
    return keyboard(add_navigation([], Navigation(2, "menu:buy")))


def _code_error(error: PermissionError) -> str:
    """Persian refusal text of a renewal-code step; never an internal English message."""
    from flexvpn.customer_controls import MembershipRequired

    if isinstance(error, MembershipRequired):
        return MESSAGES["unavailable"]
    return str(error) or MESSAGES["invalid"]


def _title(emoji: str, title: str, *lines: str) -> str:
    return p.screen(p.Title(emoji, title), *(p.line(item) for item in lines)).html()


@router.callback_query(F.data == "menu:buy")
async def buy_menu(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    # #51: buying for yourself starts here; the categories are the first choice.
    categories = await asyncio.to_thread(bot_domain.categories, customer)
    rows = [
        [button(item.name, callback_data=cb("cat", item.id), icon="service")] for item in categories
    ]
    if len(categories) == 1:
        # Exactly one category for this customer: its plans directly, no extra screen.
        rows = _plan_rows(
            await asyncio.to_thread(bot_domain.plans, customer, categories[0].id), "plan"
        )
    rows += [
        [button("خرید هدیه جدید", callback_data="gift:start", icon="gift")],
        [button("تمدید هدیه با کد", callback_data="giftcode:start", icon="renew")],
    ]
    intro = (await asyncio.to_thread(bot_domain.texts, ("store_intro",)))["store_intro"]
    await screen(
        callback,
        p.screen(
            p.Title("buy", "خرید سرویس"),
            p.line(p.Html(intro)) if intro else None,
            p.line(
                "برای خرید برای خودتان یک پلن را انتخاب کنید."
                if len(categories) == 1
                else "برای خرید برای خودتان یک دسته را انتخاب کنید."
            )
            if categories
            else p.line("در حال حاضر سرویس قابل خریدی وجود ندارد."),
        ).html(),
        keyboard(add_navigation(rows, Navigation(1, "nav:home"))),
        await asyncio.to_thread(bot_domain.banner, "store"),
    )


@router.callback_query(F.data == "buy:self")
async def purchase_categories(  # older keyboards; «خرید سرویس» now lists the categories
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    categories = await asyncio.to_thread(bot_domain.categories, customer)
    if len(categories) == 1:
        plans = await asyncio.to_thread(bot_domain.plans, customer, categories[0].id)
        await edit_or_send(
            callback,
            _title("plan", "انتخاب پلن", "پلن مناسب را انتخاب کنید."),
            _plans_markup(plans, "plan", "menu:buy"),
        )
        return
    text = _title("buy", "دسته‌بندی سرویس", "یک دسته را انتخاب کنید.")
    if not categories:
        text = _title("buy", "دسته‌بندی سرویس", "در حال حاضر سرویس قابل خریدی وجود ندارد.")
    await edit_or_send(callback, text, _categories_markup(categories, "cat", "menu:buy"))


@router.callback_query(F.data.startswith("cat:"))
async def purchase_plans(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    try:
        category_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        plans = await asyncio.to_thread(bot_domain.plans, customer, category_id)
    except (ValueError, LookupError):
        await answer(callback, "این گزینه دیگر معتبر نیست.", show_alert=True)
        return
    text = _title("plan", "انتخاب پلن", "پلن مناسب را انتخاب کنید.")
    if not plans:
        text = _title("plan", "انتخاب پلن", "پلن فعالی در این دسته وجود ندارد.")
    await edit_or_send(callback, text, _plans_markup(plans, "plan", "menu:buy"))


@router.callback_query(F.data.startswith("plan:"))
async def purchase_confirmation(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    try:
        product_id = unpack_uuid((callback.data or "").split(":", 1)[1])
    except (ValueError, LookupError):
        await answer(callback, "این پلن دیگر در دسترس نیست.", show_alert=True)
        return
    await _purchase_screen(callback, customer, bot_domain, product_id)


@router.callback_query(F.data.startswith("endbuy:"))
async def ended_service_buy(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    """Issue #102: «خرید سرویس» under an ended service's reminder. It names the plan only, so
    it still works after the service is removed: the plan while it is on sale, else the
    purchase menu (never a renewal of the removed service)."""
    try:
        product_id = unpack_uuid((callback.data or "").split(":", 1)[1])
    except (ValueError, LookupError):
        await buy_menu(callback, bot, customer, bot_domain)
        return
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return

    async def fallback() -> None:
        await buy_menu(callback, bot, customer, bot_domain)

    await _purchase_screen(callback, customer, bot_domain, product_id, unavailable=fallback)


async def _purchase_screen(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    product_id: UUID,
    warning: str | None = None,
    *,
    unavailable: Any = None,
) -> None:
    """#51: plan details and the payment buttons on one screen; a button creates the order."""
    try:
        plan, offer = await asyncio.to_thread(bot_domain.purchase_offer, customer, product_id)
    except (ValueError, LookupError, PermissionError):
        if unavailable is not None:
            await unavailable()
            return
        await answer(callback, "این پلن دیگر در دسترس نیست.", show_alert=True)
        return
    text = p.screen(
        p.Title("plan", plan.name),
        p.fields(
            p.Field("حجم", bytes_text(plan.traffic_bytes), "traffic"),
            p.Field("مدت", f"{plan.duration_days} روز", "time"),
            p.Field("مبلغ", f"{money_toman(offer.amount_rial)} تومان", "payment"),
        ),
        p.line(p.Emoji("warning"), " ", warning) if warning else None,
        *checkout_lines(offer),
    ).html()
    rows = checkout_rows(offer)
    # Admin-only shortcut; the free-creation flow re-authorizes subscriptions.manual_free.
    access = await asyncio.to_thread(bot_domain.quick_access, customer)
    if access is not None and access.has(PermissionCode.SUBSCRIPTIONS_MANUAL_FREE):
        rows.append([button("ساخت رایگان سرویس", callback_data=cb("qfp", product_id), icon="gift")])
    await edit_or_send(
        callback,
        text,
        keyboard(add_navigation(rows, Navigation(3, cb("plans", product_id)))),
    )


@router.callback_query(F.data.startswith("plans:"))
async def purchase_plans_from_product(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    try:
        product_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        category_id = await asyncio.to_thread(bot_domain.product_category, customer, product_id)
        plans = await asyncio.to_thread(bot_domain.plans, customer, category_id)
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "این گزینه دیگر معتبر نیست.", show_alert=True)
        return
    await edit_or_send(
        callback,
        _title("plan", "انتخاب پلن", "پلن مناسب را انتخاب کنید."),
        _plans_markup(plans, "plan", "menu:buy"),
    )


SESSION_EXPIRED = "نشست شما به پایان رسیده است. لطفاً دوباره از منوی اصلی شروع کنید."


# Owner decision 2026-11-02: purchase and payment-choice buttons work for 10 minutes after
# their screen was shown; the time is kept server-side (checkout offer row, or the Redis
# conversation state for the gift flows), never taken from the button.
SESSION_SECONDS = 600


async def open_session(state: FSMContext, nonce: str) -> None:
    data = await state.get_data()
    now = time.time()
    sessions = {
        key: value
        for key, value in dict(data.get("checkout_sessions") or {}).items()
        if isinstance(value, int | float) and now - value < SESSION_SECONDS
    }
    sessions[nonce] = now
    await state.update_data(checkout_sessions=sessions)


async def session_valid(state: FSMContext, nonce: str) -> bool:
    started = dict((await state.get_data()).get("checkout_sessions") or {}).get(nonce)
    return isinstance(started, int | float) and 0 <= time.time() - started < SESSION_SECONDS


async def session_expired(callback: CallbackQuery) -> None:
    """A purchase or payment button whose 10-minute session ended, or one from a keyboard
    without a server-side session: nothing is created or charged. Orders, payments in
    progress, receipts, history and services are untouched."""
    await answer(callback)
    await edit_or_send(
        callback,
        p.screen(p.Title("warning", "نشست به پایان رسید"), p.line(SESSION_EXPIRED)).html(),
        keyboard([[button("بازگشت به منوی اصلی", callback_data="nav:home", icon="home")]]),
    )


@router.callback_query(F.data.startswith("order-new:"))
async def create_purchase_order(callback: CallbackQuery) -> None:
    """Keyboards from before the checkout sessions carry no server-side session: expired."""
    await session_expired(callback)


async def _show_order(
    event: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    order_id: UUID,
    warning: str | None = None,
) -> None:
    """After an order exists: its payment buttons at once (#51), or straight to card-to-card
    when there is nothing to choose (no usable balance, or funding already frozen)."""
    try:
        offer = await asyncio.to_thread(bot_domain.order_offer, customer, order_id)
    except (ValueError, LookupError, PermissionError):
        await answer(event, "این سفارش دیگر قابل پرداخت نیست.", show_alert=True)
        return
    if offer is None:
        await _pay(event, bot, customer, bot_domain, order_id, "n", warning)
        return
    text = p.screen(
        p.Title("payment", "پرداخت سفارش"),
        p.fields(p.Field("مبلغ سفارش", f"{money_toman(offer.amount_rial)} تومان", "receipt")),
        p.line(p.Emoji("warning"), " ", warning) if warning else None,
        *checkout_lines(offer),
    ).html()
    await edit_or_send(
        event,
        text,
        keyboard(add_navigation(checkout_rows(offer), Navigation(1, "nav:home"))),
    )


# Funding choice codes carried in the callback: cash, bonus, combined, bank only.
FUNDING_CHOICES = {"c": ("cash", True), "b": ("bonus", True), "x": ("combined", True)}
FUNDING_CHOICES["n"] = ("cash", False)


def _choice_plan(offer: CheckoutOfferView, choice: str) -> "FundingPlan":
    from flexvpn.orders import FundingMode, plan_funding

    mode, use_wallet = FUNDING_CHOICES[choice]
    return plan_funding(
        offer.amount_rial,
        cash_available_rial=offer.cash_rial,
        promotional_available_rial=offer.promotional_rial,
        mode=FundingMode(mode),
        use_wallet=use_wallet,
        gift=offer.gift,
    )


def checkout_rows(offer: CheckoutOfferView) -> list[list[InlineKeyboardButton]]:
    """#51 order: full card-to-card first, cash right below, other sources after.

    Each label states what the tap pays; that tap is the explicit confirmation.
    """
    amount = money_toman(offer.amount_rial)
    promotional = 0 if offer.gift else offer.promotional_rial

    def choice(
        label: str, code: str, icon: str, *, final: bool = False
    ) -> list[InlineKeyboardButton]:
        return [
            button(
                label,
                callback_data=cb("co", offer.offer_id, code),
                style="success" if final else "primary",
                icon=icon,
            )
        ]

    rows = [choice(f"پرداخت کامل کارت‌به‌کارت — {amount} تومان", "n", "bank")]
    if offer.cash_rial:
        rest = _choice_plan(offer, "c").bank_rial
        rows.append(
            choice(f"پرداخت از موجودی نقدی — {amount} تومان", "c", "wallet", final=True)
            if rest == 0
            else choice(f"موجودی نقدی + کارت‌به‌کارت {money_toman(rest)} تومان", "c", "wallet")
        )
    if promotional:
        rest = _choice_plan(offer, "b").bank_rial
        rows.append(
            choice(f"پرداخت با اعتبار هدیه — {amount} تومان", "b", "gift", final=True)
            if rest == 0
            else choice(f"اعتبار هدیه + کارت‌به‌کارت {money_toman(rest)} تومان", "b", "gift")
        )
        if offer.cash_rial:
            rest = _choice_plan(offer, "x").bank_rial
            rows.append(
                choice(f"ترکیبی هدیه و نقدی — {amount} تومان", "x", "star", final=True)
                if rest == 0
                else choice(
                    f"ترکیبی هدیه و نقدی + کارت‌به‌کارت {money_toman(rest)} تومان", "x", "star"
                )
            )
    return rows


def checkout_lines(offer: CheckoutOfferView) -> list[p.Block | None]:
    promotional = 0 if offer.gift else offer.promotional_rial
    if not offer.cash_rial and not promotional:
        return [p.note("با لمس دکمه، سفارش ساخته می‌شود و صفحهٔ پرداخت آماده می‌شود.")]
    return [
        p.fields(
            p.Field("موجودی نقدی", f"{money_toman(offer.cash_rial)} تومان", "wallet")
            if offer.cash_rial
            else None,
            p.Field("اعتبار هدیه", f"{money_toman(promotional)} تومان", "gift")
            if promotional
            else None,
        ),
        p.line("برای خرید هدیه فقط موجودی نقدی یا کارت‌به‌کارت قابل استفاده است.")
        if offer.gift and offer.promotional_rial
        else None,
        p.line("در «ترکیبی» ابتدا اعتبار هدیه و سپس موجودی نقدی استفاده می‌شود.")
        if promotional and offer.cash_rial
        else None,
        p.note(
            "مبلغ روی هر دکمه همان است که با لمس آن پرداخت می‌شود؛ "
            "باقی‌مانده با کارت‌به‌کارت در صفحهٔ پرداخت."
        ),
    ]


@router.callback_query(F.data.startswith("co:"))
async def checkout_choice(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    """One tap on a checkout button: order (if new), funding and the payment page or result."""
    from flexvpn.orders import FundingMode

    parts = (callback.data or "").split(":")
    try:
        if len(parts) != 3 or parts[2] not in FUNDING_CHOICES:
            raise ValueError("Malformed callback")
        offer_id = unpack_uuid(parts[1])
    except ValueError:
        await answer(callback, "این گزینه دیگر معتبر نیست.", show_alert=True)
        return
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    mode, use_wallet = FUNDING_CHOICES[parts[2]]
    try:
        me = await bot.me()
        order, handoff = await member_call(
            callback,
            bot,
            bot_domain,
            customer,
            bot_domain.accept_offer,
            offer_id,
            mode=FundingMode(mode),
            use_wallet=use_wallet,
            bot_username=me.username,
        )
    except OfferExpired:
        await session_expired(callback)
        return
    except FundingAlreadyChosen as chosen:
        await _funding_locked(callback, chosen)
        return
    except CheckoutChanged as changed:
        # Nothing was held or debited; show the current amounts for a fresh choice.
        await answer(callback, CHANGED, show_alert=True)
        if changed.order_id is not None:
            await _show_order(callback, bot, customer, bot_domain, changed.order_id, CHANGED)
        elif changed.product_id is not None and changed.subscription_id is not None:
            from flexvpn.telegram_bot.routers.services import renewal_screen

            await renewal_screen(
                callback, customer, bot_domain, changed.subscription_id, changed.product_id, CHANGED
            )
        elif changed.product_id is not None:
            await _purchase_screen(callback, customer, bot_domain, changed.product_id, CHANGED)
        return
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "پرداخت فعلاً آماده نیست؛ کمی بعد تلاش کنید.", show_alert=True)
        return
    await _handoff_screen(callback, order.id, handoff, order.renewal_warning)


CHANGED = "مبلغ یا موجودی تغییر کرده است؛ مبالغ به‌روز شد، دوباره انتخاب کنید."


async def _funding_locked(callback: CallbackQuery, chosen: FundingAlreadyChosen) -> None:
    """The order's payment method is already frozen: never run another one silently."""
    await answer(callback)
    rows = []
    if chosen.payable:
        rows.append(
            [
                button(
                    "ادامه پرداخت",
                    callback_data=cb("payf", chosen.order_id),
                    style="primary",
                    icon="payment",
                )
            ]
        )
    rows.append(
        [
            button(
                "مشاهده وضعیت سفارش",
                callback_data=cb("pay-status", chosen.order_id),
                icon="receipt",
            )
        ]
    )
    await edit_or_send(
        callback,
        p.screen(
            p.Title("payment", "روش پرداخت قبلاً انتخاب شده است"),
            p.line(
                "روش پرداخت این سفارش قبلاً ثبت شده و قابل تغییر نیست؛ "
                "چیزی دوباره پرداخت یا برداشت نشد."
            ),
        ).html(),
        keyboard(add_navigation(rows, Navigation(1, "nav:home"))),
    )


@router.callback_query(F.data.startswith("payf:"))
async def funding_choice(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    """Show which balance pays the order; skipped when there is nothing to choose."""
    try:
        order_id = unpack_uuid((callback.data or "").split(":", 1)[1])
    except ValueError:
        await answer(callback, "این سفارش دیگر قابل پرداخت نیست.", show_alert=True)
        return
    await _show_order(callback, bot, customer, bot_domain, order_id)


@router.callback_query(F.data.startswith("pay:"))
async def payment(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    parts = (callback.data or "").split(":")
    try:
        order_id = unpack_uuid(parts[1])
        if len(parts) > 3 or (len(parts) == 3 and parts[2] not in FUNDING_CHOICES):
            raise ValueError("Malformed callback")
    except (ValueError, IndexError):
        await answer(callback, "این گزینه دیگر معتبر نیست.", show_alert=True)
        return
    if len(parts) == 3:
        # A funding choice from the old source screen: it had no server-side session.
        await session_expired(callback)
        return
    # «پرداخت جدید»: the order's own screen decides (frozen funding → a fresh payment page;
    # an unfunded order → its checkout with the amounts on every button).
    await _show_order(callback, bot, customer, bot_domain, order_id)


async def _pay(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    order_id: UUID,
    choice: str,
    warning: str | None = None,
) -> None:
    from flexvpn.orders import FundingMode

    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    mode, use_wallet = FUNDING_CHOICES[choice]
    try:
        me = await bot.me()
        handoff = await member_call(
            callback,
            bot,
            bot_domain,
            customer,
            bot_domain.payment_handoff,
            order_id,
            mode=FundingMode(mode),
            use_wallet=use_wallet,
            bot_username=me.username,
        )
    except RenewalCodeConsumed:
        await answer(callback, MESSAGES["used"], show_alert=True)
        return
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "پرداخت فعلاً آماده نیست؛ کمی بعد تلاش کنید.", show_alert=True)
        return
    await _handoff_screen(callback, order_id, handoff, warning)


async def _handoff_screen(
    callback: CallbackQuery,
    order_id: UUID,
    handoff: PaymentHandoff,
    warning: str | None = None,
) -> None:
    rows = []
    alert = p.line(p.Emoji("warning"), " ", warning) if warning else None
    text = p.screen(
        p.Title("success", "پرداخت از کیف پول انجام شد"),
        p.line("سرویس در حال آماده‌سازی است و پس از آماده شدن همین‌جا اطلاع داده می‌شود."),
        alert,
    ).html()
    if not handoff.paid and handoff.url:
        text = p.screen(
            p.Title("bank", "پرداخت کارت‌به‌کارت"),
            alert,
            p.fields(
                p.Field("از کیف پول", f"{money_toman(handoff.wallet_rial)} تومان", "wallet")
                if handoff.wallet_rial
                else None,
                p.Field("باقی‌مانده", f"{money_toman(handoff.bank_rial)} تومان", "payment"),
            ),
            p.line(
                "مبلغ دقیق قابل واریز، شماره کارت و مهلت پرداخت در صفحهٔ پرداخت نمایش داده می‌شود."
            ),
            p.note("پس از واریز، رسید را همان‌جا ارسال کنید."),
        ).html()
        rows.append(
            [
                button(
                    "باز کردن صفحه پرداخت",
                    web_app_url=handoff.url,
                    style="primary",
                    icon="payment",
                )
            ]
        )
    rows.append(
        [button("بررسی وضعیت پرداخت", callback_data=cb("pay-status", order_id), icon="renew")]
    )
    await edit_or_send(
        callback,
        text,
        keyboard(add_navigation(rows, Navigation(1, "nav:home"))),
    )


@router.callback_query(F.data.startswith("pay-status:"))
async def payment_status(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
) -> None:
    try:
        order_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        detail = await asyncio.to_thread(bot_domain.order_detail, customer, order_id)
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "وضعیت سفارش در دسترس نیست.", show_alert=True)
        return
    content = p.screen(
        p.Title("receipt", "وضعیت پرداخت"), p.line(p.Html(payment_state_text(detail)))
    )
    rows = [[button("بررسی دوباره", callback_data=cb("pay-status", order_id), icon="renew")]]
    if detail.state in {"unpaid", "awaiting", "cash_credited"}:
        rows.insert(
            0,
            [button("پرداخت", callback_data=cb("payf", order_id), style="primary", icon="payment")],
        )
    if detail.state in {"rejected", "in_review", "late_review", "cash_credited", "manual_review"}:
        rows.append([button("پشتیبانی پرداخت", callback_data="tk-cat:payment", icon="support")])
    late = await asyncio.to_thread(bot_domain.late_state, customer, order_id)
    # A late receipt already under review never offers a new payment beside it.
    if late.available and detail.state != "late_review":
        content.add(
            p.quote(
                "مهلت پرداخت عادی تمام شده است. اگر پیش از این واریز کرده‌اید، "
                "از «واریز خارج از زمان» رسید را برای بررسی دستی بفرستید؛ "
                "در غیر این صورت با «پرداخت» یک پرداخت جدید بسازید."
            )
        )
        rows.insert(
            0,
            [button("واریز خارج از زمان", callback_data=cb("pay-late", order_id), icon="receipt")],
        )
        rows.insert(
            1,
            [
                button(
                    "پرداخت جدید",
                    callback_data=cb("pay", order_id),
                    style="primary",
                    icon="payment",
                )
            ],
        )
    await edit_or_send(
        callback, content.html(), keyboard(add_navigation(rows, Navigation(1, "nav:home")))
    )


PAYMENT_STATES = {
    "unpaid": "هنوز پرداختی برای این سفارش ثبت نشده است.",
    "awaiting": "منتظر واریز و ارسال رسید در صفحه پرداخت هستیم.",
    "in_review": (
        "🧾 رسید شما دریافت شد و در حال بررسی است. نتیجه همین‌جا اطلاع داده می‌شود.\n"
        "اگر مبلغ دقیق واریز نشده باشد، بررسی ممکن است تا 24 ساعت طول بکشد."
    ),
    "late_review": (
        "🧾 رسید واریز خارج از زمان دریافت شد و دستی بررسی می‌شود؛ پرداخت دوباره لازم نیست."
    ),
    "expired": "مهلت پرداخت این سفارش تمام شده است.",
    "paid": "✅ پرداخت تأیید شده و سرویس در حال آماده‌سازی است.",
    "manual_review": (
        "✅ پرداخت تأیید شده است؛ آماده‌سازی سرویس به بررسی پشتیبانی نیاز دارد و "
        "نتیجه همین‌جا اطلاع داده می‌شود."
    ),
    "delivered": "✅ پرداخت تأیید شده و سرویس آماده است.",
    "closed": "این سفارش دیگر قابل پرداخت نیست.",
}


def payment_state_text(detail: object) -> str:
    from flexvpn.telegram_bot.wallet_domain import PaymentDetail

    assert isinstance(detail, PaymentDetail)
    if detail.state == "rejected":
        return "⚠️ رسید پرداخت تأیید نشد.\n" + (
            f"دلیل: {p.safe(detail.reason)}" if detail.reason else ""
        )
    if detail.state == "cash_credited":
        amount = money_toman(detail.cash_credited_rial or 0)
        return (
            f"💰 مبلغ واریزی شما ({amount} تومان) پس از بررسی به کیف پول نقدی اضافه شد.\n"
            "می‌توانید سفارش را با موجودی کیف پول پرداخت کنید."
        )
    return PAYMENT_STATES.get(detail.state, "وضعیت پرداخت در حال بررسی است.")


class LateReceipt(StatesGroup):
    waiting_receipt = State()


@router.callback_query(F.data.startswith("pay-late:"))
async def late_payment_start(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        order_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        await asyncio.to_thread(bot_domain.create_late_claim, customer, order_id)
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "مهلت واریز خارج از زمان به پایان رسیده است.", show_alert=True)
        return
    await state.set_state(LateReceipt.waiting_receipt)
    await state.update_data(late_order=pack_uuid(order_id))
    await edit_or_send(
        callback,
        p.screen(
            p.Title("receipt", "واریز خارج از زمان"),
            p.line("تصویر رسید واریز (JPG یا PNG) را بفرستید."),
            p.note("این رسید به‌صورت دستی بررسی می‌شود و تا تأیید، سفارش پرداخت‌شده محسوب نمی‌شود."),
        ).html(),
        keyboard(add_navigation([], Navigation(2, cb("pay-status", order_id)))),
    )


def _late_markup(order_id: UUID) -> InlineKeyboardMarkup:
    return keyboard(add_navigation([], Navigation(2, cb("pay-status", order_id))))


@router.message(LateReceipt.waiting_receipt)
async def late_payment_receipt(
    message: Message,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    try:
        order_id = unpack_uuid(str(data.get("late_order", "")))
        downloaded = await incoming_attachment(bot, message, maximum=RECEIPT_MAX_BYTES)
        if downloaded is None:
            await routine(
                message, "تصویر رسید (JPG یا PNG) را بفرستید.", reply_markup=_late_markup(order_id)
            )
            return
        content = downloaded[0]
        kind = sniff(content)
        if kind is None or kind[0] not in UPLOAD_RECEIPT_TYPES:
            raise AttachmentTooLarge("Unsupported receipt")
        await asyncio.to_thread(
            bot_domain.submit_late_receipt,
            customer,
            order_id,
            content,
            kind[0],
            f"telegram-late-receipt:{message.chat.id}:{message.message_id}",
        )
    except AttachmentTooLarge:
        await routine(
            message,
            "رسید باید تصویر JPG یا PNG با حجم مجاز باشد.",
            reply_markup=_late_markup(order_id),
        )
        return
    except (ValueError, LookupError, PermissionError):
        await state.clear()
        await routine(
            message,
            "ثبت رسید ممکن نشد؛ ممکن است مهلت بررسی دستی تمام شده باشد.",
            reply_markup=keyboard(add_navigation([], Navigation(1, "nav:home"))),
        )
        return
    await state.clear()
    await edit_or_send(
        message,
        p.screen(
            p.Title("success", "رسید ثبت شد"),
            p.line("رسید به‌صورت دستی بررسی می‌شود و نتیجه را در همین ربات اطلاع می‌دهیم."),
        ).html(),
        keyboard(
            add_navigation(
                [
                    [
                        button(
                            "بررسی وضعیت پرداخت",
                            callback_data=cb("pay-status", order_id),
                            icon="renew",
                        )
                    ]
                ],
                Navigation(1, "nav:home"),
            )
        ),
    )


@router.callback_query(F.data == "gift:start")
async def gift_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(GiftPurchase.recipient)
    await edit_or_send(
        callback,
        _title("gift", "خرید هدیه جدید", "شناسه عددی تلگرام یا نام کاربری گیرنده را بفرستید."),
        keyboard(add_navigation([], Navigation(2, "menu:buy"))),
    )


@router.message(GiftPurchase.recipient)
async def gift_recipient(
    message: Message,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
    bot: Bot | None = None,
) -> None:
    from flexvpn.gifts import InvalidRecipientLookup, SelfGift

    lookup = (message.text or "").strip()
    try:
        # Issue #95: the purchaser's own lapsed membership check is re-verified (or the gate is
        # shown) first; it is never reported as a recipient problem.
        recipient = await member_call(
            message, bot, bot_domain, customer, bot_domain.resolve_gift, lookup
        )
    except (InvalidRecipientLookup, SelfGift) as error:
        text = (
            "امکان خرید هدیه برای حساب خودتان نیست؛ شناسهٔ گیرندهٔ دیگری را بفرستید."
            if isinstance(error, SelfGift)
            else "شناسهٔ عددی تلگرام (مثلاً 123456789) یا نام کاربری گیرنده را بفرستید."
        )
        await routine(message, f"{p.icon('warning')} {text}", reply_markup=_retry_markup())
        return
    except (ValueError, LookupError, PermissionError):
        # Unknown, inactive, blocked or ambiguous recipients stay one generic answer (spec §12).
        await routine(
            message,
            f"{p.icon('warning')} گیرنده پیدا نشد یا امکان دریافت هدیه ندارد.",
            reply_markup=_retry_markup(),
        )
        return
    await state.update_data(gift_lookup=lookup)
    await state.set_state(GiftPurchase.selecting)
    username = (
        f"@{recipient.identity.username}" if recipient.identity.username else "بدون نام کاربری"
    )
    rows = [
        [button("تأیید گیرنده", callback_data="gift:categories", style="success", icon="success")]
    ]
    text = p.screen(
        p.Title("gift", "گیرندهٔ هدیه"),
        p.fields(
            p.Field("نام کاربری", username, "account"),
            p.Field("شناسه", p.Code(str(recipient.identity.telegram_id)), "id"),
        ),
    ).html()
    await edit_or_send(message, text, keyboard(add_navigation(rows, Navigation(2, "menu:buy"))))
    discard_input(message)


@router.callback_query(F.data == "gift:categories", GiftPurchase.selecting)
async def gift_categories(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    categories = await asyncio.to_thread(bot_domain.categories, customer)
    if len(categories) == 1:
        # Exactly one category: its gift plans directly.
        plans = await asyncio.to_thread(bot_domain.plans, customer, categories[0].id)
        await state.update_data(gift_category=pack_uuid(categories[0].id))
        await edit_or_send(
            callback,
            _title("gift", "پلن هدیه", "پلن هدیه را انتخاب کنید."),
            _plans_markup(plans, "gift-plan", "menu:buy"),
        )
        return
    await edit_or_send(
        callback,
        _title("gift", "پلن هدیه", "دسته‌بندی را انتخاب کنید."),
        _categories_markup(categories, "gift-cat", "menu:buy"),
    )


@router.callback_query(F.data.startswith("gift-cat:"), GiftPurchase.selecting)
async def gift_plans(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        category_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        plans = await asyncio.to_thread(bot_domain.plans, customer, category_id)
    except (ValueError, LookupError):
        await answer(callback, "این گزینه دیگر معتبر نیست.", show_alert=True)
        return
    await state.update_data(gift_category=pack_uuid(category_id))
    single = len(await asyncio.to_thread(bot_domain.categories, customer)) == 1
    await edit_or_send(
        callback,
        _title("gift", "پلن هدیه", "پلن هدیه را انتخاب کنید."),
        _plans_markup(plans, "gift-plan", "menu:buy" if single else "gift:categories"),
    )


@router.callback_query(F.data.startswith("gift-plan:"), GiftPurchase.selecting)
async def gift_plan_confirmation(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    try:
        product_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        plan = await asyncio.to_thread(bot_domain.plan, customer, product_id)
    except (ValueError, LookupError):
        await answer(callback, "این پلن دیگر در دسترس نیست.", show_alert=True)
        return
    data = await state.get_data()
    back = f"gift-cat:{data.get('gift_category', '')}"
    nonce = new_nonce()
    await open_session(state, nonce)
    rows = [
        [
            button(
                "تأیید خرید هدیه",
                callback_data=cb("gift-buy", product_id, nonce),
                style="success",
                icon="gift",
            )
        ]
    ]
    await edit_or_send(
        callback,
        p.screen(
            p.Title("gift", plan.name),
            p.fields(p.Field("مبلغ", f"{money_toman(plan.price_rial)} تومان", "payment")),
        ).html(),
        keyboard(add_navigation(rows, Navigation(3, back))),
    )


@router.callback_query(F.data.startswith("gift-buy:"), GiftPurchase.selecting)
async def gift_create(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    data = await state.get_data()
    lookup = data.get("gift_lookup")
    if not isinstance(lookup, str):
        await answer(callback, "فرایند هدیه منقضی شده است.", show_alert=True)
        return
    try:
        (product_id,), nonce = split_intent(callback.data or "", "gift-buy")
    except ValueError:
        await session_expired(callback)
        return
    if not await session_valid(state, nonce):
        await session_expired(callback)
        return
    try:
        gift = await member_call(
            callback,
            bot,
            bot_domain,
            customer,
            bot_domain.create_gift_order,
            lookup,
            product_id,
            key=f"telegram-gift:{product_id}:{nonce}",
        )
    except (ValueError, LookupError, PermissionError):
        await answer(callback, "گیرنده یا پلن دیگر معتبر نیست؛ دوباره شروع کنید.", show_alert=True)
        return
    await state.clear()
    await _show_order(callback, bot, customer, bot_domain, gift.order_id)


@router.callback_query(F.data == "giftcode:start")
async def giftcode_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(GiftRenewal.code)
    await edit_or_send(
        callback,
        _title(
            "renew", "تمدید هدیه با کد", "کد تمدید هدیه را که صاحب سرویس به شما داده است بفرستید."
        ),
        keyboard(add_navigation([], Navigation(2, "menu:buy"))),
    )


@router.message(GiftRenewal.code)
async def giftcode_resolve(
    message: Message,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
    bot: Bot | None = None,
) -> None:
    try:
        target = await member_call(
            message, bot, bot_domain, customer, bot_domain.resolve_renewal_code, message.text or ""
        )
    except PermissionError as error:
        await routine(message, _code_error(error), reply_markup=_retry_markup())
        return
    except LegacyRenewalClosed as error:
        # Issue #78: the service's panel was replaced; it is not renewable by anyone.
        await state.clear()
        rows = [[button("خرید سرویس", callback_data="menu:buy", style="primary", icon="buy")]]
        await routine(message, str(error), reply_markup=keyboard(rows))
        return
    except (ValueError, LookupError):
        await routine(message, MESSAGES["invalid"], reply_markup=_retry_markup())
        return
    await state.set_state(GiftRenewal.selecting)
    await state.update_data(giftcode_id=pack_uuid(target.code_id))
    username = (
        f"@{target.beneficiary_username}" if target.beneficiary_username else "بدون نام کاربری"
    )
    rows = [
        [
            button(
                "تأیید و انتخاب پلن",
                callback_data="giftcode:plans",
                style="success",
                icon="success",
            )
        ]
    ]
    text = p.screen(
        p.Title("renew", "تمدید هدیه"),
        p.fields(
            p.Field("سرویس", target.label, "service"),
            p.Field("صاحب سرویس", username, "account"),
            p.Field("شناسه", p.Code(str(target.beneficiary_telegram_id)), "id"),
        ),
    ).html()
    await edit_or_send(message, text, keyboard(add_navigation(rows, Navigation(2, "menu:buy"))))
    # The code is a one-time secret: once accepted it is removed from the chat (P5-U13).
    discard_input(message)


async def _code_id(callback: CallbackQuery, state: FSMContext) -> UUID | None:
    value = (await state.get_data()).get("giftcode_id")
    try:
        return unpack_uuid(value) if isinstance(value, str) else None
    except ValueError:
        return None


@router.callback_query(F.data == "giftcode:plans", GiftRenewal.selecting)
async def giftcode_plans(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer, fresh=False):
        return
    code_id = await _code_id(callback, state)
    try:
        if code_id is None:
            raise ValueError("expired")
        plans = await asyncio.to_thread(bot_domain.code_renewal_plans, customer, code_id)
    except (ValueError, LookupError, PermissionError):
        await state.clear()
        await answer(callback, MESSAGES["unavailable"], show_alert=True)
        return
    rows = [
        [
            button(
                f"{item.name} — {money_toman(item.price_rial)} تومان",
                callback_data=cb("giftcode-plan", item.id),
                icon="plan",
            )
        ]
        for item in plans
    ]
    await edit_or_send(
        callback,
        _title("plan", "پلن تمدید هدیه", "پلن موردنظر را انتخاب کنید.")
        if rows
        else _title("plan", "پلن تمدید هدیه", "در حال حاضر پلن سازگاری برای این سرویس وجود ندارد."),
        keyboard(add_navigation(rows, Navigation(3, "menu:buy"))),
    )


@router.callback_query(F.data.startswith("giftcode-plan:"), GiftRenewal.selecting)
async def giftcode_confirmation(
    callback: CallbackQuery,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    code_id = await _code_id(callback, state)
    try:
        if code_id is None:
            raise ValueError("expired")
        product_id = unpack_uuid((callback.data or "").split(":", 1)[1])
        plan, service_state = await asyncio.to_thread(
            bot_domain.code_renewal_preview, customer, code_id, product_id
        )
    except (ValueError, LookupError, PermissionError):
        await answer(callback, MESSAGES["unavailable"], show_alert=True)
        return
    from flexvpn.telegram_bot.routers.services import _renewal_validity

    nonce = new_nonce()
    await open_session(state, nonce)
    rows = [
        [
            button(
                "تأیید و ساخت سفارش",
                callback_data=cb("giftcode-buy", product_id, nonce),
                style="success",
                icon="success",
            )
        ]
    ]
    await edit_or_send(
        callback,
        p.screen(
            p.Title("plan", plan.name),
            p.line(p.Html(_renewal_validity(service_state, plan.duration_days))),
            p.fields(p.Field("مبلغ", f"{money_toman(plan.price_rial)} تومان", "payment")),
        ).html(),
        keyboard(add_navigation(rows, Navigation(4, "giftcode:plans"))),
    )


@router.callback_query(F.data.startswith("giftcode-buy:"), GiftRenewal.selecting)
async def giftcode_create(
    callback: CallbackQuery,
    bot: Bot,
    customer: VerifiedCustomerPrincipal,
    bot_domain: BotDomain,
    state: FSMContext,
) -> None:
    if not await ensure_current_membership(callback, bot, bot_domain, customer):
        return
    code_id = await _code_id(callback, state)
    try:
        (product_id,), nonce = split_intent(callback.data or "", "giftcode-buy")
    except ValueError:
        await session_expired(callback)
        return
    if not await session_valid(state, nonce):
        await session_expired(callback)
        return
    try:
        if code_id is None:
            raise ValueError("expired")
        gift = await member_call(
            callback,
            bot,
            bot_domain,
            customer,
            bot_domain.create_code_renewal_order,
            code_id,
            product_id,
            key=f"telegram-giftrenew:{pack_uuid(code_id)}:{product_id}:{nonce}",
        )
    except PermissionError as error:
        await state.clear()
        await answer(callback, _code_error(error), show_alert=True)
        return
    except (ValueError, LookupError):
        await answer(callback, MESSAGES["unavailable"], show_alert=True)
        return
    await state.clear()
    await _show_order(callback, bot, customer, bot_domain, gift.order_id)
