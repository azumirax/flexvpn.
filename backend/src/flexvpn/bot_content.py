"""Admin-editable customer-bot content, banners and the global maintenance switch (Q50/Q56).

Content is stored as versioned `customer_configurations` rows (kinds `content`, `maintenance`);
every save appends a new row, so earlier wording stays as history. Texts are plain text: the
bot HTML-escapes them and only `{{emoji:<semantic key>}}` placeholders are expanded, through
the central emoji registry. Financial notices, order evidence and receipts are never editable.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from html import escape
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn import brand_guard
from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.bot_appearance import DEFAULT_EMOJIS
from flexvpn.customer_controls import StaleConfiguration, latest_configuration
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.models import CustomerConfiguration, Installation, MediaAsset

PLACEHOLDER = re.compile(r"\{\{emoji:([a-z][a-z0-9_]{0,63})\}\}")
# The installation's commercial brand (P5-U14), filled in at render time.
BRAND = "{{brand}}"
BRACES = re.compile(r"[{}]")
ContentChange = Callable[[Session, dict[str, str], dict[str, UUID]], None]


@dataclass(frozen=True)
class TextSlot:
    label: str
    surface: str
    default: str
    max_length: int
    help: str


TEXTS: dict[str, TextSlot] = {
    "welcome": TextSlot(
        "خوش‌آمدگویی اولین ورود",
        "داشبورد (فقط اولین /start)",
        "خوش آمدید!",
        500,
        "فقط یک بار، در اولین ورود کاربر بالای داشبورد نمایش داده می‌شود.",
    ),
    "dashboard_title": TextSlot(
        "عنوان داشبورد",
        "داشبورد اصلی",
        f"داشبورد {BRAND}",
        120,
        "عنوان پررنگ بالای موجودی، سرویس فعال و زیرمجموعه‌ها. بدون تغییر: نام تنها کانال "
        "عضویت، وگرنه نام برند.",
    ),
    "store_intro": TextSlot(
        "متن معرفی خرید",
        "خرید سرویس",
        "نوع خرید را انتخاب کنید.",
        1000,
        "زیر عنوان «خرید سرویس» قبل از دکمه‌های خرید نمایش داده می‌شود.",
    ),
    "guides_intro": TextSlot(
        "متن معرفی آموزش اتصال",
        "آموزش اتصال",
        "سیستم‌عامل را انتخاب کنید.",
        1000,
        "زیر عنوان «آموزش اتصال» و بالای دکمه‌های سیستم‌عامل‌ها.",
    ),
    "referral_intro": TextSlot(
        "توضیح زیرمجموعه‌گیری",
        "زیرمجموعه‌ها",
        "",
        1000,
        "خالی یعنی بدون توضیح اضافه. مبلغ و درصد پورسانت را اینجا ننویسید؛ از تنظیمات مالی می‌آید.",
    ),
    "terms": TextSlot(
        "قوانین استفاده",
        "حساب کاربری › قوانین استفاده",
        "",
        3500,
        "تا وقتی خالی است دکمه‌اش در ربات نمایش داده نمی‌شود. متن حقوقی نهایی را مالک تأیید کند.",
    ),
    "privacy": TextSlot(
        "حریم خصوصی",
        "حساب کاربری › حریم خصوصی",
        "",
        3500,
        "تا وقتی خالی است دکمه‌اش در ربات نمایش داده نمی‌شود. متن حقوقی نهایی را مالک تأیید کند.",
    ),
}
BANNERS: dict[str, str] = {
    "store": "بنر صفحهٔ خرید سرویس",
    "guides": "بنر صفحهٔ آموزش اتصال",
}


class ContentConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    texts: dict[str, str] = Field(default_factory=dict)
    banners: dict[str, UUID] = Field(default_factory=dict)


def validate_text(key: str, text: str) -> str:
    slot = TEXTS.get(key)
    if slot is None:
        raise LookupError("Unknown content key")
    text = text.replace("\r\n", "\n").strip()
    if len(text) > slot.max_length or "\x00" in text:
        raise ValueError("Content text too long")
    # Only known semantic emoji placeholders; no other template syntax reaches the bot.
    unknown = [m for m in PLACEHOLDER.findall(text) if m not in DEFAULT_EMOJIS]
    if unknown or BRACES.search(PLACEHOLDER.sub("", text).replace(BRAND, "")):
        raise ValueError("Invalid placeholder")
    if not text and slot.default and key in ("welcome", "dashboard_title"):
        raise ValueError("Content text is empty")
    # Issue #93: shown exactly as written; {{brand}} instead of the project's internal name.
    brand_guard.refuse_internal(text)
    return text


def current_content(session: Session) -> tuple[CustomerConfiguration | None, ContentConfiguration]:
    row = latest_configuration(session, "content")
    return row, ContentConfiguration.model_validate(row.settings) if row else ContentConfiguration()


def banner_slots(session: Session) -> dict[str, UUID]:
    return dict(current_content(session)[1].banners)


def effective_text(session: Session, key: str) -> str:
    _, content = current_content(session)
    return content.texts.get(key, TEXTS[key].default)


# Issue #93: without a commercial brand, the untouched default title matches the Home image's
# neutral title (spec §1.5) instead of «داشبورد <neutral label>».
UNBRANDED_DEFAULTS = {"dashboard_title": "داشبورد"}


def unbranded(key: str, text: str, configured: bool) -> str:
    """The default text of `key` without a brand placeholder when no brand is configured."""
    if not configured and key in TEXTS and text == TEXTS[key].default:
        return UNBRANDED_DEFAULTS.get(key, text)
    return text


def render(text: str, emoji: dict[str, str], brand: str = brand_guard.NEUTRAL_BRAND) -> str:
    """Telegram HTML: escaped text with registry emoji (custom where configured) and brand.

    An older custom text that still spells the internal project name shows the brand instead
    (Issue #93); the stored text is unchanged until the owner confirms the Brand page fix.
    """
    brand = brand_guard.display_brand(brand)
    text = brand_guard.scrub(text, brand)
    parts, last = [], 0
    for match in PLACEHOLDER.finditer(text):
        parts.append(escape(text[last : match.start()], quote=False))
        parts.append(emoji.get(match.group(1), ""))
        last = match.end()
    parts.append(escape(text[last:], quote=False))
    return "".join(parts).replace(BRAND, escape(brand, quote=False))


def plain_preview(text: str, brand: str = brand_guard.NEUTRAL_BRAND) -> str:
    """Unicode-fallback rendering for Admin previews (no HTML, no Telegram call)."""
    brand = brand_guard.display_brand(brand)
    text = PLACEHOLDER.sub(lambda m: DEFAULT_EMOJIS.get(m.group(1), ("", ""))[0], text)
    return brand_guard.scrub(text, brand).replace(BRAND, brand)


def _publish(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    key: str,
    scope: str,
    request: dict[str, object],
    expected_revision: UUID | None,
    change: ContentChange,
) -> UUID:
    require_admin_permission(session, actor, PermissionCode.CONTENT_MANAGE)

    def effect() -> Outcome:
        session.execute(select(func.pg_advisory_xact_lock(func.hashtext("config:content"))))
        row, content = current_content(session)
        if (row.id if row else None) != expected_revision:
            raise StaleConfiguration("Content changed")
        texts, banners = dict(content.texts), dict(content.banners)
        change(session, texts, banners)
        config = CustomerConfiguration(
            kind="content",
            settings=ContentConfiguration(texts=texts, banners=banners).model_dump(mode="json"),
            actor_admin_id=actor.admin_id,
        )
        session.add(config)
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.CONTENT_PUBLISHED,
            target_type=AuditTarget.CUSTOMER_CONFIGURATION,
            target_id=config.id,
        )
        return Outcome("customer_configuration", config.id)

    return execute_once(
        session,
        scope=f"content.{scope}.{actor.admin_id}",
        key=key,
        request={**request, "expected": str(expected_revision)},
        effect=effect,
    ).result_id


def save_text(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    key: str,
    slot: str,
    text: str | None,
    expected_revision: UUID | None,
) -> UUID:
    """Set one text override; None (or the default text) restores the default."""
    require_admin_permission(session, actor, PermissionCode.CONTENT_MANAGE)
    value = None if text is None else validate_text(slot, text)

    def change(_: Session, texts: dict[str, str], __: dict[str, UUID]) -> None:
        texts.pop(slot, None)
        if value is not None and value != TEXTS[slot].default:
            texts[slot] = value

    return _publish(
        session,
        actor,
        key=key,
        scope=f"text.{slot}",
        request={"slot": slot, "text": value},
        expected_revision=expected_revision,
        change=change,
    )


def save_banner(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    key: str,
    slot: str,
    asset_id: UUID | None,
    expected_revision: UUID | None,
) -> UUID:
    require_admin_permission(session, actor, PermissionCode.CONTENT_MANAGE)
    if slot not in BANNERS:
        raise LookupError("Unknown banner slot")

    def change(session: Session, _: dict[str, str], banners: dict[str, UUID]) -> None:
        banners.pop(slot, None)
        if asset_id is not None:
            asset = session.get(MediaAsset, asset_id)
            if asset is None or asset.purpose != "banner" or asset.archived_at is not None:
                raise ValueError("Banner asset unavailable")
            banners[slot] = asset_id

    return _publish(
        session,
        actor,
        key=key,
        scope=f"banner.{slot}",
        request={"slot": slot, "asset_id": str(asset_id) if asset_id else None},
        expected_revision=expected_revision,
        change=change,
    )


# ------------------------------------------------------------------ maintenance


DEFAULT_MAINTENANCE = (
    "ربات در حال به‌روزرسانی است و به‌زودی دوباره در دسترس خواهد بود. "
    "سفارش‌ها و پرداخت‌های ثبت‌شدهٔ شما محفوظ است."
)


class MaintenanceConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    # False = ordinary customers see only the maintenance message (admins are unaffected).
    customer_bot_enabled: bool = Field(default=True, strict=True)
    message: str = Field(default=DEFAULT_MAINTENANCE, min_length=1, max_length=1000)


def current_maintenance(
    session: Session,
) -> tuple[CustomerConfiguration | None, MaintenanceConfiguration]:
    row = latest_configuration(session, "maintenance")
    return row, (
        MaintenanceConfiguration.model_validate(row.settings) if row else MaintenanceConfiguration()
    )


def customer_bot_availability(session: Session, user_id: UUID) -> tuple[bool, str]:
    """(may use the customer bot now, maintenance message); active admins always may."""
    from flexvpn.models import Admin

    _, config = current_maintenance(session)
    if config.customer_bot_enabled:
        return True, config.message
    admin = session.scalar(
        select(Admin.id).where(Admin.user_id == user_id, Admin.is_active.is_(True))
    )
    return admin is not None, config.message


def maintenance_active(session: Session) -> bool:
    return not current_maintenance(session)[1].customer_bot_enabled


def _write_maintenance(session: Session, admin_id: UUID, data: MaintenanceConfiguration) -> UUID:
    session.execute(select(func.pg_advisory_xact_lock(func.hashtext("config:maintenance"))))
    config = CustomerConfiguration(
        kind="maintenance", settings=data.model_dump(mode="json"), actor_admin_id=admin_id
    )
    session.add(config)
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=admin_id,
        action=AuditAction.MAINTENANCE_CHANGED,
        target_type=AuditTarget.CUSTOMER_CONFIGURATION,
        target_id=config.id,
    )
    return config.id


def save_maintenance(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    key: str,
    data: MaintenanceConfiguration,
    expected_revision: UUID | None,
) -> UUID:
    require_admin_permission(session, actor, PermissionCode.MAINTENANCE_MANAGE)
    message = data.message.strip()
    if not message or BRACES.search(message):
        raise ValueError("Invalid maintenance message")
    brand_guard.refuse_internal(message)
    data = MaintenanceConfiguration(customer_bot_enabled=data.customer_bot_enabled, message=message)

    def effect() -> Outcome:
        session.execute(select(func.pg_advisory_xact_lock(func.hashtext("config:maintenance"))))
        row, _ = current_maintenance(session)
        if (row.id if row else None) != expected_revision:
            raise StaleConfiguration("Maintenance changed")
        return Outcome("customer_configuration", _write_maintenance(session, actor.admin_id, data))

    return execute_once(
        session,
        scope=f"maintenance.{actor.admin_id}",
        key=key,
        request={**data.model_dump(mode="json"), "expected": str(expected_revision)},
        effect=effect,
    ).result_id


def emergency_enable_bot(engine: Engine) -> UUID:
    """Operator break-glass: re-enable the customer bot as the installed owner (audited)."""
    return emergency_set_bot(engine, enabled=True)


def emergency_set_bot(engine: Engine, *, enabled: bool) -> UUID:
    """Operator switch used by the server manager around updates (audited as the owner)."""
    with Session(engine) as session, session.begin():
        owner = session.scalar(select(Installation.owner_admin_id))
        if owner is None:
            raise LookupError("Installation owner not found")
        _, current = current_maintenance(session)
        return _write_maintenance(
            session,
            owner,
            MaintenanceConfiguration(customer_bot_enabled=enabled, message=current.message),
        )


if __name__ == "__main__":
    import sys

    from sqlalchemy import create_engine

    from flexvpn.settings import Settings

    commands = ("enable-bot", "disable-bot", "status")
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        raise SystemExit("usage: python -m flexvpn.bot_content {enable-bot|disable-bot|status}")
    engine = create_engine(Settings().database_url.get_secret_value())
    try:
        if sys.argv[1] == "status":
            with Session(engine) as session:
                print("maintenance" if maintenance_active(session) else "enabled")
        else:
            print(emergency_set_bot(engine, enabled=sys.argv[1] == "enable-bot"))
    finally:
        engine.dispose()
