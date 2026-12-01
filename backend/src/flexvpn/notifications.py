"""Backend-owned Telegram notification catalog over existing outbox intents.

Recipients and safe template variables are resolved from authoritative rows at send
time. Payload values are references only; no secrets, links or payment credentials.
"""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn import brand_guard
from flexvpn.access import PermissionCode, has_permission
from flexvpn.customer_controls import delivery_allowed, latest_configuration
from flexvpn.models import (
    Admin,
    AutoRenewAttempt,
    GiftConfirmation,
    Installation,
    PaymentAttempt,
    PaymentReceipt,
    PaymentReview,
    Product,
    ProductVersion,
    RefundCase,
    ServiceOrder,
    ServicePresentation,
    ServiceRevocation,
    Subscription,
    SubscriptionRestriction,
    SubscriptionTerm,
    SupportTicket,
    TelegramIdentity,
    User,
    WalletTopup,
)
from flexvpn.notification_templates import TEMPLATES, NotificationConfiguration
from flexvpn.outbox import Claim
from flexvpn.payment_reasons import reason_label
from flexvpn.scheduled_reports import EVENTS as REPORT_EVENTS
from flexvpn.scheduled_reports import chosen as report_chosen
from flexvpn.scheduled_reports import fresh as report_fresh
from flexvpn.telegram_bot.formatting import (
    bytes_text,
    expiry_text,
    hours_text,
    jalali,
    ltr,
    toman,
)
from flexvpn.telegram_bot.reactions import HEART, PARTY

GIFT_STATUS = {
    ("settled", "purchaser"): "پرداخت هدیه تأیید شد و سرویس گیرنده در حال آماده‌سازی است.",
    ("delivered", "purchaser"): "هدیه شما به گیرنده تحویل شد.",
    ("settled", "recipient"): "یک سرویس هدیه برای شما ثبت شد و در حال آماده‌سازی است.",
    ("delivered", "recipient"): "سرویس هدیه شما آماده است. آن را در «سرویس‌های من» ببینید.",
    ("refund_wallet_completed", "recipient"): "سرویس هدیه شما با درخواست خریدار بازپرداخت شد.",
    ("refund_bank_pending", "recipient"): "سرویس هدیه شما با درخواست خریدار بازپرداخت شد.",
}
REFUND_STATUS = {
    "submitted": "درخواست بازپرداخت شما ثبت شد و در حال بررسی است.",
    "rejected": "درخواست بازپرداخت شما تأیید نشد.",
    "wallet_completed": "بازپرداخت انجام شد و مبلغ به کیف پول شما برگشت.",
    "bank_pending": "بازپرداخت تأیید شد و واریز بانکی در حال انجام است.",
    "bank_completed": "واریز بانکی بازپرداخت انجام شد.",
}


Button = tuple[str, str, Literal["callback", "url", "web_app"]]
# A callback button with an explicit Telegram style (default for callbacks: primary).
StyledButton = tuple[str, str, Literal["callback"], Literal["primary", "success", "danger"]]
Keyboard = list[list[Button | StyledButton]]


@dataclass(frozen=True)
class OrderStage:
    """#50B: this notice is one state of the order's single status message for its recipient.

    `rank` orders the states (a lower one never replaces a higher one); `final` marks the
    successful end state, after which the chat copy follows the status retention.
    """

    order_id: UUID
    rank: int
    final: bool


# (event, template) → (rank, final success). Gift purchaser and recipient each have their own
# message (separate recipients are never merged). Auto-renewal results stay independent
# (the wallet was charged without a tap); refunds and rejections are separate notices.
ORDER_STAGES: dict[tuple[str, str], tuple[int, bool]] = {
    ("customer.order_paid", "payment_confirmed"): (1, False),
    ("gift.settled", "gift_purchaser"): (1, False),
    ("gift.settled", "gift_recipient"): (1, False),
    ("customer.fulfillment_delayed", "fulfillment_delayed"): (2, False),
    ("customer.service_ready", "service_ready"): (3, True),
    ("customer.service_ready", "renewal_succeeded"): (3, True),
    ("gift.delivered", "gift_purchaser"): (3, True),
    ("gift.delivered", "gift_recipient"): (3, True),
}


# Issue #98: the Telegram reaction (big animation) on the delivered notice of a confirmed
# success; no other notice reacts. Each intent is delivered once per recipient, so each new
# event reacts once. A purchase's status message shows ❤ when paid, then 🎉 when ready (a bot
# keeps one reaction per message). A test or service reacts only once the provider confirmed
# it; a commission only once it was credited; a paid order only for a new purchase.
SUCCESS_REACTIONS: dict[tuple[str, str], str] = {
    ("customer.test_ready", "test_ready"): HEART,
    ("customer.service_ready", "service_ready"): PARTY,
    ("customer.manual_ready", "service_ready"): PARTY,
    ("customer.order_paid", "payment_confirmed"): HEART,
    ("referral.earned", "referral_earned"): HEART,
}


def success_reaction(session: Session, claim: Claim, key: str) -> str | None:
    emoji = SUCCESS_REACTIONS.get((claim.event_type, key))
    if emoji is not None and claim.event_type == "customer.order_paid":
        order = session.get(ServiceOrder, claim.aggregate_id)
        if order is None or order.kind != "purchase" or order.status != "paid":
            return None
    return emoji


def order_stage(claim: Claim, key: str) -> OrderStage | None:
    stage = ORDER_STAGES.get((claim.event_type, key))
    if stage is None:
        return None
    raw = claim.payload.get("order_id") if claim.event_type.startswith("gift.") else None
    order_id = UUID(str(raw)) if raw else claim.aggregate_id
    return OrderStage(order_id, *stage)


@dataclass(frozen=True)
class ReferralBatch:
    """Stage 5.5 (#86): this notice is counted into the referrer's current window for `kind`
    and shown as that window's one message (see `referral_notices`)."""

    kind: Literal["invite", "commission"]
    amount_rial: int = 0
    rate_bps: int | None = None


@dataclass(frozen=True)
class Message:
    text: str
    buttons: tuple[tuple[Button | StyledButton, ...], ...] = ()
    # Template key or Admin event: decides how long the chat copy stays (chat_retention).
    key: str | None = None
    order_stage: OrderStage | None = None
    referral: ReferralBatch | None = None
    # Issue #98: reaction Telegram shows on this notice once it is delivered (None: none).
    reaction: str | None = None
    # Text already built as Telegram HTML with every value escaped (business reports).
    html: bool = False


@dataclass(frozen=True)
class Copy:
    from_chat_id: int
    message_id: int
    forward: bool = False


@dataclass(frozen=True)
class Receipt:
    """A payment receipt from private storage, sent as a photo (a document for a legacy PDF)
    with a plain-text caption and its buttons (Stage 3B receipt notice)."""

    file_id: UUID
    content_type: str
    caption: str
    buttons: tuple[tuple[Button | StyledButton, ...], ...] = ()
    key: str | None = None


Content = Message | Copy | Receipt


@dataclass
class Context:
    values: dict[str, str] = field(default_factory=dict)
    buttons: list[list[Button]] = field(default_factory=list)


def _configuration(session: Session) -> NotificationConfiguration:
    row = latest_configuration(session, "notifications")
    return (
        NotificationConfiguration.model_validate(row.settings)
        if row
        else (NotificationConfiguration())
    )


def render(session: Session, key: str, context: Context) -> Message | None:
    template = TEMPLATES[key]
    override = _configuration(session).templates.get(key)
    if override is not None and not override.enabled:
        return None
    text = override.text if override and override.text else template.default
    values = {name: context.values.get(name, "—") for name in template.variables}
    values.setdefault("customer_name", "کاربر گرامی")
    if "{brand}" in text:
        from flexvpn.branding import current_brand

        values["brand"] = current_brand(session).name
    rendered = text.format_map(values)
    if brand_guard.contains_internal(rendered):
        # Issue #93: an older custom template, plan or service name that still spells the
        # internal project name shows the brand instead (links and @usernames untouched).
        from flexvpn.branding import current_brand

        rendered = brand_guard.scrub(rendered, current_brand(session).name)
    return Message(rendered[:4000], tuple(tuple(row) for row in context.buttons if row), key)


def _customer_name(session: Session, user_id: UUID) -> str:
    username = session.scalar(
        select(TelegramIdentity.username).where(TelegramIdentity.user_id == user_id)
    )
    return f"@{username}" if username else "کاربر گرامی"


def _restricted(session: Session, subscription_id: UUID) -> bool:
    restriction = session.get(SubscriptionRestriction, subscription_id)
    return restriction is not None and restriction.reason != "ROLLBACK"


def _service(session: Session, sub: Subscription, context: Context) -> None:
    label = session.scalar(
        select(ServicePresentation.label).where(
            ServicePresentation.subscription_id == sub.id,
            ServicePresentation.released_at.is_(None),
        )
    )
    term = session.get(SubscriptionTerm, sub.confirmed_term_id) if sub.confirmed_term_id else None
    plan = None
    if term and term.product_version_id:
        plan = session.scalar(
            select(Product.name)
            .join(ProductVersion, ProductVersion.product_id == Product.id)
            .where(ProductVersion.id == term.product_version_id)
        )
    context.values.update(
        service=label or "سرویس شما",
        plan=plan or "—",
        expiry=expiry_text(sub.expiry_at),
    )


def _service_buttons(sub_id: UUID, *, renew: bool, buy: bool = False) -> list[Button]:
    from flexvpn.telegram_bot.callbacks import callback

    row: list[Button] = [("مشاهده سرویس", callback("svc", sub_id), "callback")]
    if renew:
        row.append(("تمدید", callback("renew", sub_id), "callback"))
    if buy:
        # Issue #78: a legacy service is not renewable; offer the new panel's plans instead.
        row.append(("خرید پلن جدید", "menu:buy", "callback"))
    return row


def _order_plan(session: Session, order: ServiceOrder) -> str:
    return session.scalar(select(Product.name).where(Product.id == order.product_id)) or "—"


# Customer events: (recipient, template key and context) or None to skip silently.
Resolved = tuple[UUID, str, Context] | None


def _ended_buy(session: Session, sub: Subscription) -> Button:
    """Issue #102: «خرید سرویس» from an end message names only the product (never the
    service, which may be removed by then); the bot opens that plan while it is on sale and
    the purchase menu otherwise."""
    from flexvpn import service_end
    from flexvpn.telegram_bot.callbacks import pack_uuid

    product = session.scalar(
        select(ProductVersion.product_id)
        .join(SubscriptionTerm, SubscriptionTerm.product_version_id == ProductVersion.id)
        .where(SubscriptionTerm.id == sub.confirmed_term_id)
    )
    data = f"endbuy:{pack_uuid(product)}" if product else "menu:buy"
    return (service_end.config(session).buy_button_text, data, "callback")


def _end_values(session: Session, sub: Subscription, row: Any, context: Context) -> None:
    from flexvpn import service_end

    context.values["end_reason"] = service_end.CAUSES[row.cause]
    removal = service_end.removal_at(row, service_end.config(session))
    left = (removal - service_end._now(session)).total_seconds() if removal else None
    context.values["removal_in"] = hours_text(max(3600, int(left))) if left is not None else "—"


END_EVENTS = {
    "subscription.traffic_exhausted",
    "subscription.expired",
    "subscription.test_expired",
}


def _subscription_event(
    session: Session, claim: Claim, key: str, *, renew: bool, buy: bool = False
) -> Resolved:
    sub = session.get(Subscription, claim.aggregate_id)
    if sub is None or _restricted(session, sub.id):
        return None
    context = Context()
    if claim.event_type in END_EVENTS and "slot" in claim.payload:
        # Issue #102: the first service-end message; dropped if the cycle was renewed
        # meanwhile, carries the removal time and the buy button
        from flexvpn import service_end

        row = service_end.reminder_still_valid(session, sub, claim.payload)
        if row is None:
            return None
        _end_values(session, sub, row, context)
        _service(session, sub, context)
        context.buttons.append(_service_buttons(sub.id, renew=renew and sub.kind == "paid"))
        context.buttons.append([_ended_buy(session, sub)])
        return sub.user_id, key, context
    _service(session, sub, context)
    threshold = claim.payload.get("threshold")
    if isinstance(threshold, int):
        if claim.event_type == "subscription.usage_warning":
            context.values["percent"] = str(threshold)
        else:
            context.values["left"] = hours_text(threshold)
    from flexvpn.subscriptions import latest_usage

    usage = latest_usage(session, sub.id)
    context.values["remaining"] = bytes_text(usage.remaining_bytes if usage else None)
    context.buttons.append(_service_buttons(sub.id, renew=renew and sub.kind == "paid", buy=buy))
    return sub.user_id, key, context


def _order_paid(session: Session, claim: Claim) -> Resolved:
    order = session.get(ServiceOrder, claim.aggregate_id)
    if order is None or order.status != "paid":
        return None
    automatic = session.scalar(
        select(AutoRenewAttempt.id).where(AutoRenewAttempt.order_id == order.id)
    )
    if session.get(GiftConfirmation, order.id) is not None or automatic is not None:
        return None  # Gift and auto-renew intents already describe this payment.
    context = Context(
        {"amount": toman(order.service_amount_rial), "plan": _order_plan(session, order)}
    )
    return order.purchaser_user_id, "payment_confirmed", context


def _service_ready(session: Session, claim: Claim) -> Resolved:
    order = session.get(ServiceOrder, claim.aggregate_id)
    if order is None or session.get(GiftConfirmation, order.id) is not None:
        return None  # Gift delivery has its own purchaser/recipient intents.
    sub_id = order.target_subscription_id
    if sub_id is None:
        sub_id = session.scalar(
            select(SubscriptionTerm.subscription_id).where(SubscriptionTerm.source_ref == order.id)
        )
    sub = session.get(Subscription, sub_id) if sub_id else None
    if sub is None or _restricted(session, sub.id):
        return None
    context = Context()
    _service(session, sub, context)
    context.values["plan"] = _order_plan(session, order)
    context.buttons.append(_service_buttons(sub.id, renew=False))
    if order.kind == "purchase":
        return order.beneficiary_user_id, "service_ready", context
    automatic = session.scalar(
        select(AutoRenewAttempt.id).where(AutoRenewAttempt.order_id == order.id)
    )
    key = "auto_renew_succeeded" if automatic else "renewal_succeeded"
    return order.beneficiary_user_id, key, context


def _order_customer(session: Session, claim: Claim, key: str) -> Resolved:
    order = session.get(ServiceOrder, claim.aggregate_id)
    if order is None:
        return None
    context = Context({"plan": _order_plan(session, order)})
    if order.target_subscription_id:
        sub = session.get(Subscription, order.target_subscription_id)
        if sub is not None:
            _service(session, sub, context)
    recipient = order.beneficiary_user_id if key == "renewal_disabled" else order.purchaser_user_id
    return recipient, key, context


def _gift(session: Session, claim: Claim) -> Resolved:
    template = str(claim.payload.get("template", ""))
    event = claim.event_type.removeprefix("gift.")
    audience = "recipient" if template.endswith("_recipient") else "purchaser"
    if audience == "purchaser" and event.startswith("refund_"):
        return None  # The purchaser receives the refund.* intent for the same change.
    status = GIFT_STATUS.get((event, audience))
    order_id = claim.payload.get("order_id")
    order = session.get(ServiceOrder, UUID(str(order_id))) if order_id else None
    if status is None or order is None:
        return None
    if audience == "purchaser":
        context = Context({"status": status, "plan": _order_plan(session, order)})
        return order.purchaser_user_id, "gift_purchaser", context
    gift = session.get(GiftConfirmation, order.id)
    if gift is None:
        return None
    sender = f"@{gift.sender_username}" if gift.sender_username else str(gift.sender_telegram_id)
    context = Context(
        {
            "status": status,
            "sender": sender,
            "traffic": bytes_text(order.traffic_bytes),
            "days": str(order.duration_days),
        }
    )
    if event == "delivered":
        context.buttons.append([("سرویس‌های من", "menu:services", "callback")])
    return order.beneficiary_user_id, "gift_recipient", context


def _refund(session: Session, claim: Claim) -> Resolved:
    case = session.get(RefundCase, UUID(str(claim.payload.get("refund_id"))))
    status = REFUND_STATUS.get(claim.event_type.removeprefix("refund."))
    if case is None or status is None:
        return None
    return case.user_id, "refund_update", Context({"status": status})


BUY_BUTTON: list[list[Button]] = [[("خرید سرویس", "menu:buy", "callback")]]


def _credited_commission(session: Session, claim: Claim) -> int | None:
    """The commission this intent reports, confirmed against the credited row.

    The payload is fixed by the settlement trigger (rate, amount, template), so the order comes
    from the intent's deduplication key `referral.earned.<order id>`. Only a positive commission
    with a posted credit to this referrer counts; a finalized refund (which recovers the
    commission under the unchanged refund rules) makes a not-yet-shown notice obsolete.
    """
    from flexvpn.models import OutboxEvent, ReferralCommission

    amount = claim.payload.get("amount_rial")
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        return None
    key = session.scalar(
        select(OutboxEvent.deduplication_key).where(OutboxEvent.id == claim.event_id)
    )
    prefix = "referral.earned."
    if key is None or not key.startswith(prefix):
        return None
    try:
        order_id = UUID(key.removeprefix(prefix))
    except ValueError:
        return None
    commission = session.get(ReferralCommission, order_id)
    if (
        commission is None
        or commission.referrer_id != claim.aggregate_id
        or commission.journal_entry_id is None
        or commission.amount_rial != amount
    ):
        return None
    refund = session.scalar(select(RefundCase.state).where(RefundCase.order_id == order_id))
    if refund in ("BANK_PAYOUT_PENDING", "COMPLETED"):
        return None
    return int(commission.amount_rial)


def _referral(session: Session, claim: Claim) -> Resolved:
    from flexvpn.referrals import commission_detail

    rate, amount = claim.payload.get("rate_bps"), _credited_commission(session, claim)
    if not isinstance(rate, int) or amount is None:
        return None
    detail = commission_detail(count=1, total_rial=amount, rate_bps=rate)
    return (
        claim.aggregate_id,
        "referral_earned",
        Context(
            {"detail": detail, "count": "1", "total": toman(amount)},
            [list(row) for row in BUY_BUTTON],
        ),
    )


def _referral_joined(session: Session, claim: Claim) -> Resolved:
    """A valid new referral: the relationship still points at this referrer."""
    from flexvpn.models import ReferralRelationship
    from flexvpn.referrals import invite_detail

    try:
        referee = UUID(str(claim.payload.get("referee_id")))
    except ValueError:
        return None
    relationship = session.get(ReferralRelationship, referee)
    if relationship is None or relationship.referrer_id != claim.aggregate_id:
        return None
    return (
        claim.aggregate_id,
        "referral_joined",
        Context({"detail": invite_detail(1), "count": "1"}),
    )


def referral_window_message(
    session: Session,
    user_id: UUID,
    batch: ReferralBatch,
    *,
    count: int,
    total_rial: int,
) -> Message | None:
    """The current text of a referrer's window message (count and credited total so far)."""
    from flexvpn.referrals import commission_detail, invite_detail

    if batch.kind == "invite":
        context = Context({"detail": invite_detail(count), "count": str(count)})
        key = "referral_joined"
    else:
        rate = batch.rate_bps if count == 1 and total_rial == batch.amount_rial else None
        context = Context(
            {
                "detail": commission_detail(count=count, total_rial=total_rial, rate_bps=rate),
                "count": str(count),
                "total": toman(total_rial),
            },
            [list(row) for row in BUY_BUTTON],
        )
        key = "referral_earned"
    context.values.setdefault("customer_name", _customer_name(session, user_id))
    message = render(session, key, context)
    return None if message is None else replace(message, referral=batch)


REFERRAL_EVENTS = {"referral.joined": "invite", "referral.earned": "commission"}


def _ticket(session: Session, claim: Claim, key: str) -> Resolved:
    from flexvpn.telegram_bot.callbacks import callback

    ticket = session.get(SupportTicket, claim.aggregate_id)
    if ticket is None:
        return None
    context = Context({"ticket": str(ticket.number)})
    context.buttons.append([("مشاهده تیکت", callback("tk", ticket.id), "callback")])
    return ticket.user_id, key, context


def _rotation(session: Session, claim: Claim, key: str) -> Resolved:
    from flexvpn.telegram_bot.callbacks import callback

    sub = session.get(Subscription, claim.aggregate_id)
    if sub is None or _restricted(session, sub.id):
        return None
    context = Context()
    _service(session, sub, context)
    if key == "link_rotated":
        # The link itself is fetched live by the owner; it is never placed in a notification.
        context.buttons.append([("نمایش لینک جدید", callback("svc-link", sub.id), "callback")])
    else:
        context.buttons.append(_service_buttons(sub.id, renew=False))
    return sub.user_id, key, context


def _service_end_reminder(session: Session, claim: Claim) -> Resolved:
    """Issue #102: the second and third messages of an ended service's grace period."""
    from flexvpn import service_end

    sub = session.get(Subscription, claim.aggregate_id)
    if sub is None or _restricted(session, sub.id):
        return None
    row = service_end.reminder_still_valid(session, sub, claim.payload)
    if row is None:
        return None
    context = Context()
    _service(session, sub, context)
    _end_values(session, sub, row, context)
    renewable = sub.kind == "paid"
    context.buttons.append(_service_buttons(sub.id, renew=renewable))
    context.buttons.append([_ended_buy(session, sub)])
    slot = claim.payload.get("slot")
    return sub.user_id, "service_end_final" if slot == 2 else "service_end_reminder", context


def _revoked(session: Session, claim: Claim) -> Resolved:
    sub = session.get(Subscription, claim.aggregate_id)
    if sub is None:
        return None
    revocation = session.get(ServiceRevocation, sub.id)
    if revocation is not None and revocation.automatic:
        return None  # Issue #102: the reminders already said it; no fourth message
    context = Context()
    label = session.scalar(
        select(ServicePresentation.label).where(ServicePresentation.subscription_id == sub.id)
    )
    context.values["service"] = label or "سرویس شما"
    return sub.user_id, "service_deleted", context


def _topup_credited(session: Session, claim: Claim) -> Resolved:
    topup = session.get(WalletTopup, claim.aggregate_id)
    if topup is None or topup.status != "credited" or topup.payment_id is None:
        return None
    from flexvpn.models import AcceptedPayment

    payment = session.get(AcceptedPayment, topup.payment_id)
    assert payment is not None
    bonus = (
        f"\n🎁 پاداش شارژ: {toman(topup.bonus_rial)} تومان اعتبار هدیه"
        if topup.bonus_grant_id is not None
        else ""
    )
    return (
        topup.user_id,
        "topup_credited",
        Context({"amount": toman(payment.amount_rial), "bonus": bonus}),
    )


def _cash_credited(session: Session, claim: Claim) -> Resolved:
    from flexvpn.models import AcceptedPayment

    payment = session.get(AcceptedPayment, claim.aggregate_id)
    if payment is None or payment.purpose != "CASH_WALLET":
        return None
    context = Context({"amount": toman(payment.amount_rial)})
    context.buttons.append([("کیف پول", "menu:wallet", "callback")])
    return payment.user_id, "payment_cash_credited", context


def _credit_reconciled(session: Session, claim: Claim) -> Resolved:
    from flexvpn.models import SmsCreditReconciliation

    reconciliation = session.get(SmsCreditReconciliation, claim.aggregate_id)
    if reconciliation is None:
        return None
    context = Context({"amount": toman(reconciliation.amount_rial)})
    context.buttons.append([("کیف پول", "menu:wallet", "callback")])
    return reconciliation.user_id, "payment_cash_credited", context


def _review_completed(session: Session, claim: Claim) -> Resolved:
    review = session.get(PaymentReview, claim.aggregate_id)
    attempt = session.get(PaymentAttempt, review.attempt_id) if review else None
    if review is None or attempt is None or review.decision != "REJECT":
        return None  # Acceptance and cash credit have their own customer intents.
    from flexvpn.payment_review import payer
    from flexvpn.payments import attempt_purpose

    context = Context(
        {
            "title": attempt_purpose(session, attempt)[1],
            "reason": review.customer_visible_reason() or "—",
        }
    )
    # Issue #95: support for the rejected receipt, and a way back to the main menu.
    context.buttons.append(
        [("پشتیبانی", "menu:support", "callback"), ("منوی اصلی", "nav:home", "callback")]
    )
    return payer(session, attempt), "payment_rejected", context


CUSTOMER_EVENTS: dict[str, Callable[[Session, Claim], Resolved]] = {
    "customer.topup_credited": _topup_credited,
    "customer.cash_credited": _cash_credited,
    "customer.credit_reconciled": _credit_reconciled,
    "payment.review_completed": _review_completed,
    "customer.order_paid": _order_paid,
    "customer.service_ready": _service_ready,
    "customer.fulfillment_delayed": lambda s, c: _order_customer(s, c, "fulfillment_delayed"),
    "customer.renewed_disabled": lambda s, c: _order_customer(s, c, "renewal_disabled"),
    "customer.test_ready": lambda s, c: _subscription_event(s, c, "test_ready", renew=False),
    # Issue #95: an admin-granted free service, once the provider confirmed it.
    "customer.manual_ready": lambda s, c: _subscription_event(s, c, "service_ready", renew=False),
    "subscription.activated": lambda s, c: _subscription_event(
        s, c, "service_activated", renew=False
    ),
    "subscription.usage_warning": lambda s, c: _subscription_event(
        s, c, "traffic_warning", renew=True
    ),
    "subscription.time_warning": lambda s, c: _subscription_event(s, c, "time_warning", renew=True),
    "subscription.traffic_exhausted": lambda s, c: _subscription_event(
        s, c, "traffic_exhausted", renew=True
    ),
    "subscription.expired": lambda s, c: _subscription_event(s, c, "service_expired", renew=True),
    "subscription.test_expired": lambda s, c: _subscription_event(
        s, c, "test_expired", renew=False
    ),
    "subscription.revoked": _revoked,
    "subscription.service_end_reminder": _service_end_reminder,
    "subscription.link_rotated": lambda s, c: _rotation(s, c, "link_rotated"),
    "subscription.link_rotation_failed": lambda s, c: _rotation(s, c, "link_rotation_failed"),
    "auto_renew.insufficient_balance": lambda s, c: _subscription_event(
        s, c, "auto_renew_waiting_balance", renew=True
    ),
    "auto_renew.topup_confirmation_required": lambda s, c: _subscription_event(
        s, c, "auto_renew_confirmation", renew=True
    ),
    "auto_renew.plan_unavailable": lambda s, c: _subscription_event(
        s, c, "auto_renew_plan_unavailable", renew=True
    ),
    "auto_renew.sold_out": lambda s, c: _subscription_event(
        s, c, "auto_renew_sold_out", renew=False
    ),
    "auto_renew.legacy_renewal_closed": lambda s, c: _subscription_event(
        s, c, "auto_renew_legacy_closed", renew=False, buy=True
    ),
    "auto_renew.admin_paused": lambda s, c: _subscription_event(
        s, c, "auto_renew_paused", renew=True
    ),
    # Financial acceptance is followed by the provider-confirmed customer.service_ready.
    "auto_renew.financially_accepted": lambda s, c: None,
    "referral.earned": _referral,
    "referral.joined": _referral_joined,
    "support.admin_replied": lambda s, c: _ticket(s, c, "support_reply"),
    "support.ticket_closed": lambda s, c: _ticket(s, c, "support_closed"),
}
for _event in ("settled", "delivered", *(f"refund_{k}" for k in REFUND_STATUS)):
    CUSTOMER_EVENTS[f"gift.{_event}"] = _gift
for _event in REFUND_STATUS:
    CUSTOMER_EVENTS[f"refund.{_event}"] = _refund


@dataclass(frozen=True)
class AdminNotice:
    permissions: tuple[PermissionCode, ...]
    text: Callable[[Session, Claim], str | None]
    # Rendered per recipient admin (session, claim, admin_id): only actions it may open.
    buttons: Callable[[Session, Claim, UUID], Keyboard] = lambda s, c, a: []
    assignee_only: bool = False
    # Every permission is needed (the receipt notice: read, accept and reject), not any one.
    require_all: bool = False
    # Full content per recipient (the receipt photo); default: text and buttons.
    render: Callable[..., "Content | None"] | None = None
    # Only admins the owner chose (business reports), rechecked before every send.
    chosen: Callable[[Session, UUID], bool] | None = None
    # The text is escaped Telegram HTML (bold headings in business reports).
    html: bool = False

    def allowed(self, session: Session, admin_id: UUID) -> bool:
        if self.chosen is not None and not self.chosen(session, admin_id):
            return False
        check = all if self.require_all else any
        return check(has_permission(session, admin_id, code) for code in self.permissions)


REVIEW_NOTICE_PERMISSIONS = (
    PermissionCode.PAYMENT_REVIEW_READ,
    PermissionCode.PAYMENT_ACCEPT,
    PermissionCode.PAYMENT_REJECT,
)
CAPTION_LIMIT = 1024
OPERATION = {
    "purchase": "خرید",
    "renewal": "تمدید",
    "gift": "خرید هدیه",
    "topup": "شارژ کیف پول",
}
OUTCOME = {
    "ACCEPT": "✅ واریزی تأیید شد",
    "AUTO_ACCEPT": "✅ با پیامک بانکی خودکار تأیید شد",
    "CASH_CREDIT": "💳 به کیف پول نقدی مشتری واریز شد",
    "REJECT": "❌ واریزی رد شد",
}


def _short(text: str, limit: int = 64) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _who(session: Session, user_id: UUID) -> str:
    identity = session.scalar(select(TelegramIdentity).where(TelegramIdentity.user_id == user_id))
    if identity is None:
        return "—"
    if identity.username:
        return f"@{_short(identity.username, 32)} · {identity.telegram_id}"
    return str(identity.telegram_id)


def admin_label(session: Session, admin_id: UUID | None) -> str:
    admin = session.get(Admin, admin_id) if admin_id else None
    if admin is None:
        return "مدیر"
    identity = session.scalar(
        select(TelegramIdentity).where(TelegramIdentity.user_id == admin.user_id)
    )
    if identity is None:
        return "مدیر"
    return f"@{_short(identity.username, 32)}" if identity.username else str(identity.telegram_id)


def latest_receipt(session: Session, attempt_id: UUID) -> PaymentReceipt | None:
    return session.scalar(
        select(PaymentReceipt)
        .where(PaymentReceipt.attempt_id == attempt_id)
        .order_by(PaymentReceipt.created_at.desc(), PaymentReceipt.id.desc())
        .limit(1)
    )


def _card(files: object, attempt: PaymentAttempt, session: Session) -> str:
    """Bank and the last four digits of the destination, read from private storage."""
    from flexvpn.models import BankDestination
    from flexvpn.payment_config import read_transfer_details

    destination = session.get(BankDestination, attempt.destination_id)
    if files is None or destination is None:
        return attempt.bank_name
    try:
        number = read_transfer_details(files, destination.details_file_id).number  # type: ignore[arg-type]
    except (LookupError, ValueError, OSError):
        return attempt.bank_name
    kind = "کارت" if destination.kind == "card" else "حساب"
    return f"{attempt.bank_name} · {kind} ****{number.get_secret_value()[-4:]}"


def review_caption(
    session: Session, review: PaymentReview, *, files: object = None, outcome: bool = False
) -> str:
    """Receipt-notice caption: customer, operation, plan, bank and toman-only amounts
    (owner decision 2026-11-01, OD-2: exact toman, a rial remainder kept as a decimal)."""
    from flexvpn.payment_review import payer
    from flexvpn.payments import attempt_purpose

    attempt = session.get(PaymentAttempt, review.attempt_id)
    assert attempt is not None
    purpose, _ = attempt_purpose(session, attempt)
    lines = [f"🧾 رسید واریز — {OPERATION.get(purpose, purpose)}"]
    lines.append(f"مشتری: {_who(session, payer(session, attempt))}")
    if attempt.order_id is not None:
        order = session.get(ServiceOrder, attempt.order_id)
        assert order is not None
        if order.kind == "renewal" and order.target_subscription_id is not None:
            label = session.scalar(
                select(ServicePresentation.label).where(
                    ServicePresentation.subscription_id == order.target_subscription_id
                )
            )
            if label:
                lines.append(f"سرویس: {_short(label)}")
        lines.append(f"پلن: {_short(_order_plan(session, order))}")
        lines.append(f"مبلغ سفارش: {toman(order.service_amount_rial)} تومان")
    else:
        topup = session.get(WalletTopup, attempt.topup_id)
        assert topup is not None
        lines.append(f"مبلغ شارژ: {toman(topup.amount_rial)} تومان")
    lines.append(f"مبلغ دقیق واریز: {toman(attempt.expected_amount_rial)} تومان")
    lines.append(f"بانک: {_card(files, attempt, session)}")
    receipt = latest_receipt(session, attempt.id)
    if receipt is not None:
        lines.append(f"زمان رسید: {jalali(receipt.created_at)}")
    reasons = [code for code in review.reasons if code != "MANUAL_MODE"]
    if reasons:
        lines.append(f"علت بررسی: {'، '.join(reason_label(code) for code in reasons)}")
    if outcome and review.decision is not None:
        by = (
            "پیامک بانکی"
            if review.decision == "AUTO_ACCEPT"
            else admin_label(session, review.actor_admin_id)
        )
        when = jalali(review.decided_at) if review.decided_at else ""
        lines.append("")
        lines.append(f"{OUTCOME.get(review.decision, review.decision)} — {by} — {when}")
    text = "\n".join(lines)
    return text if len(text) <= CAPTION_LIMIT else text[: CAPTION_LIMIT - 1] + "…"


def _review_text(session: Session, claim: Claim) -> str | None:
    review = session.get(PaymentReview, claim.aggregate_id)
    if review is None or review.decision is not None:
        return None
    return review_caption(session, review)


def review_notice(
    session: Session, claim: Claim, admin_id: UUID, files: object = None
) -> Content | None:
    """The receipt photo, its caption and exactly three decision buttons; None once decided
    (an AUTO approval or another admin's decision never produces a late notice)."""
    review = session.get(PaymentReview, claim.aggregate_id)
    if review is None or review.decision is not None:
        return None
    receipt = latest_receipt(session, review.attempt_id)
    if receipt is None:
        return None
    caption = review_caption(session, review, files=files)
    rows = _review_buttons(session, claim, admin_id)
    return Receipt(
        receipt.file_id,
        receipt.content_type,
        caption,
        tuple(tuple(row) for row in rows),
        claim.event_type,
    )


def _review_buttons(
    session: Session, claim: Claim, admin_id: UUID
) -> list[list[Button | StyledButton]]:
    """Exactly three buttons (OD-1, both payment modes): «تأیید واریزی» alone on the first row,
    «رد واریزی» and «رد واریزی با دلیل» below. When one tap cannot approve safely (ambiguous or
    already spent bank SMS), the first button opens the guarded details instead. Recipients
    hold all three review permissions; the domain still rechecks everything on every tap."""
    from flexvpn.payment_review import quick_accept_ready
    from flexvpn.telegram_bot.callbacks import callback

    review = session.get(PaymentReview, claim.aggregate_id)
    if review is None or review.decision is not None:
        return []
    rid = claim.aggregate_id
    first: Button | StyledButton = (
        ("تأیید واریزی", callback("qk", rid, "A", "n"), "callback", "success")
        if quick_accept_ready(session, review)
        else ("🔎 بررسی و تأیید با جزئیات", callback("qpr", rid, "n"), "callback", "primary")
    )
    return [
        [first],
        [
            ("رد واریزی", callback("qk", rid, "R", "n"), "callback", "danger"),
            ("رد واریزی با دلیل", callback("qk", rid, "W", "n"), "callback", "danger"),
        ],
    ]


def _credit_text(session: Session, claim: Claim) -> str | None:
    """A bank credit without a definite owner; never names a customer or full account."""
    from flexvpn.models import Bank, SmsEvidenceConsumption, SmsProcessing
    from flexvpn.payment_matching import has_receipt
    from flexvpn.sms_config import policy

    result = session.get(SmsProcessing, claim.aggregate_id)
    if result is None or result.amount_rial is None:
        return None
    if session.get(SmsEvidenceConsumption, result.event_id) is not None:
        return None  # settled or reconciled before this notice went out
    if not claim.payload.get("related") or policy(session).verification_mode != "SMS_ASSISTED":
        # Spec §4.5/§4.6 (#48): an unrelated deposit stays in the Admin Web only, and in MANUAL
        # mode SMS never notifies; notices queued before the upgrade are skipped here.
        return None
    candidates = [UUID(value) for value in result.candidate_ids or []]
    if candidates and all(has_receipt(session, attempt_id) for attempt_id in candidates):
        return None  # each candidate's receipt notice already covers this review
    bank = session.get(Bank, result.bank_id) if result.bank_id else None
    where = f" · {bank.name}" if bank else ""
    if claim.payload.get("related"):
        return (
            f"🧾 واریز {toman(result.amount_rial)} تومان{where} با سفارش هم‌مبلغ ثبت شد ولی "
            "خودکار به آن وصل نشد و باید در «بررسی پرداخت‌ها» بررسی شود."
        )
    return (
        f"🧾 واریز بدون سفارش: {toman(result.amount_rial)} تومان{where}.\n"
        "به هیچ سفارشی وصل نشده است؛ در پنل «واریزهای بدون سفارش» بررسی کنید."
    )


def _ticket_text(session: Session, claim: Claim) -> str | None:
    ticket = session.get(SupportTicket, claim.aggregate_id)
    if ticket is None or ticket.status != "open":
        return None
    return f"🎧 پیام جدید در تیکت #{ticket.number} ({_category(ticket.category)})"


def _ticket_buttons(
    session: Session, claim: Claim, admin_id: UUID
) -> list[list[Button | StyledButton]]:
    """Tickets are answered in the web Admin; the alert opens the ticket there."""
    origin = session.scalar(select(Installation.admin_url))
    if not origin:
        return []
    return [[("باز کردن تیکت", f"{origin}/support/{claim.aggregate_id}", "web_app")]]


def _report_text(session: Session, claim: Claim) -> str | None:
    """Written once per period when queued (scheduled_reports); each admin gets the same text.
    None (skip) once the period is older than its late limit, e.g. after a Telegram outage."""
    text = claim.payload.get("text")
    if not isinstance(text, str) or not text:
        return None
    return text if report_fresh(session, claim.event_type, claim.payload.get("period")) else None


def _report_buttons(
    session: Session, claim: Claim, admin_id: UUID
) -> list[list[Button | StyledButton]]:
    """Opens the business page in the admin Mini App, which verifies Telegram itself."""
    origin = session.scalar(select(Installation.admin_url))
    if not origin:
        return []
    return [[("مشاهده داشبورد مالی", f"{origin}/business", "web_app")]]


def _category(value: str) -> str:
    return {"payment": "پرداخت", "service": "سرویس", "technical": "فنی", "other": "سایر"}.get(
        value, value
    )


def _fixed(text: str) -> Callable[[Session, Claim], str | None]:
    return lambda session, claim: text


# Issue #83: provider notices name only the connection, the group/capability and plan names
# (admin data); never a key, link, account or panel response text.
CAPABILITY_TEXT = {
    "create": "ساخت سرویس جدید",
    "modify": "تمدید و تغییر حجم/زمان",
    "next_plan": "آماده‌سازی تمدید سرویس غیرفعال",
    "activate_next": "فعال‌سازی تمدید سرویس غیرفعال",
    "disable": "غیرفعال/فعال‌سازی سرویس",
    "revoke_sub": "تعویض لینک",
    "delete": "حذف سرویس از پنل",
}
NOTICE_PLAN_LIMIT = 8  # provider_compatibility.NOTICE_PLANS names at most this many
RESTRICTION_REASON = {
    "request_rejected": "پنل درخواست را رد کرد",
    "missing_scope": "کلید API مجوز این کار را ندارد",
    "schema_incompatible": "پاسخ پنل با قرارداد یکی نبود",
}


def _plans_line(claim: Claim) -> str:
    count = claim.payload.get("plan_count")
    if not isinstance(count, int) or count <= 0:
        return ""
    names = str(claim.payload.get("plans") or "")
    more = f" و {count - NOTICE_PLAN_LIMIT:,} پلن دیگر" if count > NOTICE_PLAN_LIMIT else ""
    return f"\nپلن‌های متأثر ({count:,}): {names}{more}"


def _capability_text(session: Session, claim: Claim) -> str | None:
    capability = str(claim.payload.get("capability") or "")
    label = CAPABILITY_TEXT.get(capability)
    if label is None:
        return None
    reason = RESTRICTION_REASON.get(str(claim.payload.get("code") or ""), "خطای واقعی پنل")
    plan = claim.payload.get("plan")
    where = f"برای پلن «{plan}» روی همین پنل" if plan else "روی همین پنل"
    return (
        f"⚠️ پنل «{claim.payload.get('connection')}»: «{label}» با خطای واقعی روبه‌رو شد "
        f"({reason}). فقط همین عملیات {where} موقتاً متوقف شد و درخواستی تکرار نمی‌شود؛ "
        "سایر عملیات، پلن‌ها و پنل‌ها عادی کار می‌کنند و پول یا سرویس مشتری تغییری نکرده است."
        f"{_plans_line(claim)}"
        "\nپس از رفع مشکل (یا آپدیت پنل) در «سرویس‌دهنده ← سازگاری پنل» محدودیت را بردارید."
    )


def _group_removed_text(session: Session, claim: Claim) -> str | None:
    orders = claim.payload.get("open_orders")
    services = claim.payload.get("services")
    extra = ""
    if isinstance(orders, int) and orders > 0:
        extra += (
            f"\n{orders:,} سفارش پرداخت‌شدهٔ در انتظار تحویل روی این گروه به بررسی شما نیاز دارد."
        )
    if isinstance(services, int) and services > 0:
        extra += f"\n{services:,} سرویس فعلی مشتری روی این گروه ثبت است (سابقه و لینک‌ها حفظ شده)."
    return (
        f"⚠️ گروه «{claim.payload.get('group')}» (#{ltr(claim.payload.get('external_id'))}) در پنل "
        f"«{claim.payload.get('connection')}» دیگر وجود ندارد. فقط پلن‌های همین گروه دیگر فروخته "
        "نمی‌شوند؛ سایر گروه‌ها، پلن‌ها و پنل‌ها بدون وقفه کار می‌کنند."
        f"{_plans_line(claim)}{extra}"
    )


def _group_restored_text(session: Session, claim: Claim) -> str | None:
    return (
        f"✅ گروه «{claim.payload.get('group')}» (#{ltr(claim.payload.get('external_id'))}) "
        f"دوباره در پنل «{claim.payload.get('connection')}» دیده شد. پلن‌هایی که خودتان "
        "غیرفعال کرده‌اید غیرفعال می‌مانند؛ پیش از فروش، تنظیم گروه را بررسی کنید."
        f"{_plans_line(claim)}"
    )


ADMIN_EVENTS: dict[str, AdminNotice] = {
    "payment.review_required": AdminNotice(
        REVIEW_NOTICE_PERMISSIONS,
        _review_text,
        _review_buttons,
        require_all=True,
        render=review_notice,
    ),
    "payment.amounts_exhausted": AdminNotice(
        (PermissionCode.PAYMENTS_MANAGE,),
        _fixed(
            "⚠️ همهٔ مبلغ‌های یکتای پرداخت روی کارت‌های فعال موقتاً در حال استفاده است و مشتری "
            "پیام «موقتاً در دسترس نیست» دید. کارت دیگری فعال کنید یا سقف افزایش مبلغ را "
            "(حداکثر ۱٬۵۰۰ تومان) بالاتر ببرید."
        ),
    ),
    "payment.no_sms_route": AdminNotice(
        (PermissionCode.PAYMENTS_MANAGE,),
        _fixed(
            "⚠️ برای یک پرداخت جدید هیچ کارت آماده با مسیر پیامک بانکی در دسترس نبود؛ مشتری به "
            "کارت بدون پیامک هدایت شد و پیام «این پرداخت نیازمند بررسی دستی است» را دید. "
            "آمادگی پیامکی کارت‌ها را در «بانک‌ها و کارت‌ها» بررسی کنید."
        ),
    ),
    "payment.unresolved_credit": AdminNotice((PermissionCode.PAYMENT_REVIEW_READ,), _credit_text),
    # No longer emitted (#44: one editable message per incident, sms_connectivity); kept so
    # notices queued before the upgrade still deliver.
    "sms.device_unhealthy": AdminNotice(
        (PermissionCode.SMS_READ,), _fixed("⚠️ ارتباط دستگاه پیامک قطع یا ناپایدار شده است.")
    ),
    "sms.device_recovered": AdminNotice(
        (PermissionCode.SMS_READ,), _fixed("✅ ارتباط دستگاه پیامک برقرار شد.")
    ),
    "sms.parser_suspended": AdminNotice(
        (PermissionCode.SMS_READ,), _fixed("⚠️ پردازش خودکار پیامک یک بانک معلق شد.")
    ),
    "provider.fulfillment_delayed": AdminNotice(
        (PermissionCode.SUBSCRIPTIONS_MANAGE, PermissionCode.PROVIDERS_MANAGE),
        _fixed("⚠️ تحویل یک سفارش پرداخت‌شده با تأخیر مواجه شده است."),
    ),
    "provider.fulfillment_resolved": AdminNotice(
        (PermissionCode.SUBSCRIPTIONS_MANAGE, PermissionCode.PROVIDERS_MANAGE),
        _fixed("✅ تحویل سفارش دارای تأخیر انجام شد."),
    ),
    "provider.fulfillment_cutover_review": AdminNotice(
        (PermissionCode.SUBSCRIPTIONS_MANAGE, PermissionCode.PROVIDERS_MANAGE),
        _fixed(
            "🔴 یک سفارش پرداخت‌شدهٔ پنل قبلی پس از تعویض پنل تحویل نشده و منتظر تأیید و تحویل "
            "مدیر است. در پنل مدیریت «سرویس‌دهنده ← سفارش‌های منتظر تحویل» آن را روی پنل جدید "
            "تحویل دهید یا به بازپرداخت بفرستید."
        ),
    ),
    "provider.fulfillment_manual_review": AdminNotice(
        (PermissionCode.SUBSCRIPTIONS_MANAGE, PermissionCode.PROVIDERS_MANAGE),
        _fixed("⚠️ تحویل یک سفارش پرداخت‌شده به بررسی دستی نیاز دارد."),
    ),
    "provider.reenable_manual_review": AdminNotice(
        (PermissionCode.SUBSCRIPTIONS_MANAGE,),
        _fixed("⚠️ فعال‌سازی مجدد یک سرویس به بررسی دستی نیاز دارد."),
    ),
    "provider.capability_restricted": AdminNotice(
        (PermissionCode.PROVIDERS_MANAGE,), _capability_text
    ),
    "provider.group_removed": AdminNotice(
        (PermissionCode.PROVIDERS_MANAGE, PermissionCode.SUBSCRIPTIONS_MANAGE),
        _group_removed_text,
    ),
    "provider.group_restored": AdminNotice(
        (PermissionCode.PROVIDERS_MANAGE,), _group_restored_text
    ),
    "provider.presale_unavailable": AdminNotice(
        (PermissionCode.PROVIDERS_MANAGE,),
        _fixed("⚠️ فروش یک پلن به دلیل در دسترس نبودن سرور متوقف شد."),
    ),
    "provider.presale_resolved": AdminNotice(
        (PermissionCode.PROVIDERS_MANAGE,), _fixed("✅ سرور پلن دوباره برای فروش در دسترس است.")
    ),
    "membership.operational_error": AdminNotice(
        (PermissionCode.CHANNELS_MANAGE,),
        _fixed("⚠️ بررسی عضویت کانال‌های اجباری با خطا مواجه شد."),
    ),
    "provider.rotation_manual_review": AdminNotice(
        (PermissionCode.SUBSCRIPTIONS_MANAGE,),
        _fixed("⚠️ نتیجه تغییر لینک یک سرویس نامشخص است و به بررسی دستی نیاز دارد."),
    ),
    "provider.refund_manual_review": AdminNotice(
        (PermissionCode.SUBSCRIPTIONS_MANAGE,),
        _fixed("⚠️ اعمال بازپرداخت یک سرویس روی سرور X-UI به بررسی دستی نیاز دارد."),
    ),
    "service.revocation_manual_review": AdminNotice(
        (PermissionCode.SUBSCRIPTIONS_MANAGE,),
        _fixed("⚠️ حذف یک سرویس در سرور به بررسی دستی نیاز دارد."),
    ),
    "support.customer_message": AdminNotice(
        (PermissionCode.SUPPORT_TICKETS_READ,), _ticket_text, _ticket_buttons, assignee_only=True
    ),
}

for _kind, _event in REPORT_EVENTS.items():
    ADMIN_EVENTS[_event] = AdminNotice(
        (PermissionCode.BUSINESS_DASHBOARD_READ,),
        _report_text,
        _report_buttons,
        chosen=report_chosen(_kind),
        html=True,
    )

DELIVERABLE_EVENTS = (*CUSTOMER_EVENTS, *ADMIN_EVENTS, "broadcast.deliver")


def _admin_users(session: Session, notice: AdminNotice, claim: Claim) -> list[UUID]:
    candidates = list(
        session.execute(
            select(Admin.id, Admin.user_id)
            .join(User, User.id == Admin.user_id)
            .join(TelegramIdentity, TelegramIdentity.user_id == Admin.user_id)
            .where(Admin.is_active.is_(True), User.is_active.is_(True))
            .order_by(Admin.created_at, Admin.id)
        )
    )
    if notice.assignee_only:
        ticket = session.get(SupportTicket, claim.aggregate_id)
        if ticket is not None and ticket.assigned_admin_id is not None:
            assigned = [row for row in candidates if row[0] == ticket.assigned_admin_id]
            if assigned and notice.allowed(session, assigned[0][0]):
                candidates = assigned
    return [user_id for admin_id, user_id in candidates if notice.allowed(session, admin_id)]


def recipients(session: Session, claim: Claim) -> list[UUID]:
    """Durable recipient plan; admin permission and customer gates are rechecked on send."""
    if claim.event_type == "broadcast.deliver":
        return [claim.aggregate_id]
    if claim.event_type in ADMIN_EVENTS:
        return _admin_users(session, ADMIN_EVENTS[claim.event_type], claim)
    handler = CUSTOMER_EVENTS.get(claim.event_type)
    resolved = handler(session, claim) if handler else None
    return [resolved[0]] if resolved else []


def content(
    session: Session, claim: Claim, user_id: UUID, *, files: object = None
) -> Content | None:
    """Fresh authorization and rendering immediately before a send; None means skip."""
    if claim.event_type in ADMIN_EVENTS:
        notice = ADMIN_EVENTS[claim.event_type]
        admin_id = session.scalar(select(Admin.id).where(Admin.user_id == user_id))
        if admin_id is None or not notice.allowed(session, admin_id):
            return None
        if notice.render is not None:
            return notice.render(session, claim, admin_id, files)
        text = notice.text(session, claim)
        if text is None:
            return None
        rows = notice.buttons(session, claim, admin_id)
        return Message(text, tuple(tuple(row) for row in rows), claim.event_type, html=notice.html)
    if not delivery_allowed(session, user_id):
        return None
    if claim.event_type == "broadcast.deliver":
        from flexvpn.models import BroadcastJob

        job = session.get(BroadcastJob, UUID(str(claim.payload.get("job_id"))))
        if job is None or job.stopped_at is not None:
            return None  # a stopped broadcast skips every recipient not yet sent
        if job.content_kind == "text":
            return Message(job.message or "")
        assert job.source_chat_id is not None and job.source_message_id is not None
        return Copy(job.source_chat_id, job.source_message_id, job.content_kind == "forward")
    handler = CUSTOMER_EVENTS.get(claim.event_type)
    resolved = handler(session, claim) if handler else None
    if resolved is None or resolved[0] != user_id:
        return None
    _, key, context = resolved
    context.values.setdefault("customer_name", _customer_name(session, user_id))
    message = render(session, key, context)
    if message is None:
        return None
    message = replace(message, reaction=success_reaction(session, claim, key))
    if claim.event_type in REFERRAL_EVENTS:
        rate = claim.payload.get("rate_bps")
        amount = _credited_commission(session, claim) if key == "referral_earned" else 0
        batch = ReferralBatch(
            "invite" if key == "referral_joined" else "commission",
            amount or 0,
            rate if isinstance(rate, int) and not isinstance(rate, bool) else None,
        )
        return replace(message, referral=batch)
    stage = order_stage(claim, key)
    if stage is None:
        return message
    return replace(message, order_stage=stage)
