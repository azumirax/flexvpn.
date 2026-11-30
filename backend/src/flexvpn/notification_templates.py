"""Admin-editable Telegram notification copy with per-event safe variable allowlists."""

from dataclasses import dataclass
from string import Formatter

from pydantic import BaseModel, ConfigDict, Field, model_validator


@dataclass(frozen=True)
class Template:
    default: str
    variables: frozenset[str]
    mandatory: bool = False


# Every template may use the installation's commercial brand (P5-U14).
COMMON_VARIABLES = frozenset({"brand"})

TEMPLATES: dict[str, Template] = {
    "payment_confirmed": Template(
        "✅ پرداخت سفارش شما به مبلغ {amount} تومان تأیید شد.\n"
        "سرویس در حال آماده‌سازی است و نتیجه را همین‌جا اطلاع می‌دهیم.",
        frozenset({"customer_name", "amount", "plan"}),
        mandatory=True,
    ),
    "service_ready": Template(
        "✅ سرویس «{service}» آماده شد.\n"
        "زمان سرویس از اولین اتصال شروع می‌شود. لینک اتصال در «سرویس‌های من» است.",
        frozenset({"customer_name", "service", "plan"}),
        mandatory=True,
    ),
    "renewal_succeeded": Template(
        "🔄 تمدید سرویس «{service}» انجام شد.\nپلن: {plan}\nاعتبار: {expiry}",
        frozenset({"customer_name", "service", "plan", "expiry"}),
        mandatory=True,
    ),
    "auto_renew_succeeded": Template(
        "🔄 تمدید خودکار سرویس «{service}» با موفقیت انجام شد.\nپلن: {plan}\nاعتبار: {expiry}",
        frozenset({"customer_name", "service", "plan", "expiry"}),
        mandatory=True,
    ),
    "renewal_disabled": Template(
        "⚠️ تمدید سرویس «{service}» ثبت شد، اما سرویس هنوز غیرفعال است.\n"
        "برای فعال‌سازی با پشتیبانی در ارتباط باشید.",
        frozenset({"customer_name", "service"}),
        mandatory=True,
    ),
    "fulfillment_delayed": Template(
        "⚠️ پرداخت شما تأیید شده است؛ ساخت سرویس نیازمند پیگیری است.\n"
        "نیازی به پرداخت دوباره نیست؛ نتیجه همین‌جا اطلاع داده می‌شود.",
        frozenset({"customer_name", "plan"}),
        mandatory=True,
    ),
    "test_ready": Template(
        "🧪 سرویس تست شما آماده است. لینک اتصال در «سرویس‌های من» است.",
        frozenset({"customer_name", "service"}),
    ),
    "test_expired": Template(
        "🧪 مهلت سرویس تست «{service}» به پایان رسید.",
        frozenset({"customer_name", "service", "end_reason", "removal_in"}),
    ),
    "service_activated": Template(
        "🛡️ اولین اتصال سرویس «{service}» ثبت شد.\nاعتبار تا: {expiry}",
        frozenset({"customer_name", "service", "expiry"}),
    ),
    "traffic_warning": Template(
        "⚠️ {percent}٪ حجم سرویس «{service}» مصرف شده است.\nحجم باقی‌مانده: {remaining}",
        frozenset({"customer_name", "service", "percent", "remaining", "expiry"}),
    ),
    "time_warning": Template(
        "⏳ کمتر از {left} از اعتبار سرویس «{service}» باقی مانده است.\nپایان اعتبار: {expiry}",
        frozenset({"customer_name", "service", "left", "expiry", "remaining"}),
    ),
    "traffic_exhausted": Template(
        "⚠️ حجم سرویس «{service}» به پایان رسید. برای ادامه، سرویس را تمدید کنید.",
        frozenset({"customer_name", "service", "expiry", "end_reason", "removal_in"}),
    ),
    "service_expired": Template(
        "⚠️ اعتبار سرویس «{service}» به پایان رسید. برای ادامه، سرویس را تمدید کنید.",
        frozenset({"customer_name", "service", "end_reason", "removal_in"}),
    ),
    # Issue #102: the second and third messages while an ended service waits for removal
    # ({end_reason}: «اتمام حجم» or «پایان اعتبار»; {removal_in}: time left before removal).
    "service_end_reminder": Template(
        "⏳ سرویس «{service}» به دلیل {end_reason} متوقف شده است.\n"
        "هر زمان بخواهید می‌توانید سرویس جدید بخرید.",
        frozenset({"customer_name", "service", "end_reason", "removal_in"}),
    ),
    "service_end_final": Template(
        "🗑 سرویس «{service}» ({end_reason}) تا {removal_in} دیگر حذف می‌شود.\n"
        "برای ادامه استفاده، سرویس جدید بخرید.",
        frozenset({"customer_name", "service", "end_reason", "removal_in"}),
    ),
    "auto_renew_waiting_balance": Template(
        "💰 تمدید خودکار سرویس «{service}» به دلیل کافی نبودن موجودی کیف پول انجام نشد.\n"
        "پس از شارژ، تمدید را از صفحه سرویس تأیید کنید.",
        frozenset({"customer_name", "service"}),
    ),
    "auto_renew_confirmation": Template(
        "💰 موجودی برای تمدید خودکار سرویس «{service}» کافی است، اما تمدید نیازمند تأیید شماست.",
        frozenset({"customer_name", "service"}),
    ),
    "auto_renew_plan_unavailable": Template(
        "⚠️ پلن قبلی سرویس «{service}» دیگر در دسترس نیست و تمدید خودکار انجام نشد.\n"
        "لطفاً یک پلن جدید انتخاب کنید.",
        frozenset({"customer_name", "service"}),
    ),
    # Issue #78: the service's panel was replaced; renewal of the old plan is closed.
    "auto_renew_legacy_closed": Template(
        "⚠️ پلن فعلی سرویس «{service}» دیگر قابل تمدید نیست؛ لطفاً از پلن‌های جدید خرید کنید.\n"
        "سرویس فعلی تا پایان اعتبارش مثل قبل کار می‌کند.",
        frozenset({"customer_name", "service"}),
    ),
    "auto_renew_sold_out": Template(
        "⚠️ ظرفیت پلن سرویس «{service}» فعلاً تمام شده و تمدید خودکار انجام نشد.",
        frozenset({"customer_name", "service"}),
    ),
    "auto_renew_paused": Template(
        "⏸ تمدید خودکار سرویس «{service}» موقتاً توسط مدیریت متوقف شده است.",
        frozenset({"customer_name", "service"}),
    ),
    "gift_purchaser": Template(
        "🎁 {status}",
        frozenset({"customer_name", "status", "plan"}),
        mandatory=True,
    ),
    "gift_recipient": Template(
        "🎁 {status}\nفرستنده: {sender}\nحجم: {traffic} — مدت: {days} روز",
        frozenset({"customer_name", "status", "sender", "traffic", "days"}),
        mandatory=True,
    ),
    "refund_update": Template(
        "↩️ {status}",
        frozenset({"customer_name", "status"}),
        mandatory=True,
    ),
    # Stage 5.5 (#86): both referral notices are one message per 60-minute window, edited as
    # more events arrive; {count} and {total} are that window's figures, {detail} the sentence.
    "referral_joined": Template(
        "👥 {detail}",
        frozenset({"customer_name", "detail", "count"}),
    ),
    "referral_earned": Template(
        "👥 {detail}",
        frozenset({"customer_name", "detail", "count", "total"}),
    ),
    "support_reply": Template(
        "🎧 پاسخ جدید برای تیکت #{ticket} ثبت شد.",
        frozenset({"customer_name", "ticket"}),
        mandatory=True,
    ),
    "support_closed": Template(
        "🎧 تیکت #{ticket} توسط پشتیبانی بسته شد. در صورت نیاز می‌توانید آن را دوباره باز کنید.",
        frozenset({"customer_name", "ticket"}),
        mandatory=True,
    ),
    "link_rotated": Template(
        "🔐 لینک سرویس «{service}» تغییر کرد. لینک و اطلاعات اتصال قبلی دیگر کار نمی‌کند؛ "
        "لینک جدید را از دکمه زیر دریافت کنید.",
        frozenset({"customer_name", "service"}),
        mandatory=True,
    ),
    "link_rotation_failed": Template(
        "⚠️ تغییر لینک سرویس «{service}» انجام نشد و لینک فعلی همچنان معتبر است. "
        "در صورت نیاز دوباره تلاش کنید.",
        frozenset({"customer_name", "service"}),
        mandatory=True,
    ),
    "topup_credited": Template(
        "💰 شارژ کیف پول به مبلغ {amount} تومان تأیید شد و به موجودی نقدی شما اضافه شد.{bonus}",
        frozenset({"customer_name", "amount", "bonus"}),
        mandatory=True,
    ),
    "payment_cash_credited": Template(
        "💰 مبلغ {amount} تومان پس از بررسی رسید به کیف پول نقدی شما واریز شد.\n"
        "در صورت نیاز، از همین موجودی برای پرداخت سفارش استفاده کنید.",
        frozenset({"customer_name", "amount"}),
        mandatory=True,
    ),
    "payment_rejected": Template(
        "⚠️ رسید پرداخت شما ({title}) تأیید نشد.\nدلیل: {reason}\n"
        "اگر مبلغی واریز کرده‌اید، از بخش پشتیبانی پیگیری کنید.",
        frozenset({"customer_name", "title", "reason"}),
        mandatory=True,
    ),
    "service_deleted": Template(
        "🗑 سرویس «{service}» به‌طور کامل حذف شد و دیگر قابل استفاده نیست.",
        frozenset({"customer_name", "service"}),
        mandatory=True,
    ),
}


TEMPLATES = {
    key: Template(value.default, value.variables | COMMON_VARIABLES, value.mandatory)
    for key, value in TEMPLATES.items()
}


class TemplateOverride(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: bool = Field(default=True, strict=True)
    text: str | None = Field(default=None, min_length=1, max_length=1500)


# Templates of removed features (wallet transfers).
RETIRED = frozenset({"transfer_received"})


class NotificationConfiguration(BaseModel):
    """Admin-editable copy; placeholders are limited to each event's safe variables."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    templates: dict[str, TemplateOverride] = Field(default_factory=dict, max_length=64)

    @model_validator(mode="before")
    @classmethod
    def _without_retired(cls, data: object) -> object:
        # Stored versions may still hold overrides of templates of removed features.
        if isinstance(data, dict) and isinstance(data.get("templates"), dict):
            templates = {k: v for k, v in data["templates"].items() if k not in RETIRED}
            return {**data, "templates": templates}
        return data

    @model_validator(mode="after")
    def valid(self) -> "NotificationConfiguration":
        for key, override in self.templates.items():
            template = TEMPLATES.get(key)
            if template is None:
                raise ValueError("Unknown notification template")
            if not override.enabled and template.mandatory:
                raise ValueError("Mandatory notifications cannot be disabled")
            if override.text is not None:
                placeholders(override.text, template.variables)
        return self


def placeholders(text: str, allowed: frozenset[str]) -> set[str]:
    names = set()
    try:
        for _, name, spec, conversion in Formatter().parse(text):
            if name is None:
                continue
            if spec or conversion or name not in allowed:
                raise ValueError("Unsupported template variable")
            names.add(name)
    except ValueError as error:
        raise ValueError("Invalid notification template") from error
    return names
