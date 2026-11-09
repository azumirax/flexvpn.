"""Central semantic emoji registry and Telegram-admin management boundary."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from aiogram.types import MessageEntity
from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode, require_permission
from flexvpn.models import BotAppearanceEvent, BotAppearanceSetting, SemanticEmoji

DEFAULT_EMOJIS: dict[str, tuple[str, str]] = {
    "wallet": ("💰", "کیف پول"),
    "service": ("🛡️", "سرویس"),
    "buy": ("🛒", "خرید"),
    "renew": ("🔄", "تمدید"),
    "traffic": ("📦", "حجم"),
    "time": ("⏳", "زمان"),
    "support": ("🎧", "پشتیبانی"),
    "refund": ("↩️", "بازپرداخت"),
    "success": ("✅", "موفق"),
    "warning": ("⚠️", "هشدار"),
    "error": ("❌", "خطا"),
    "gift": ("🎁", "هدیه"),
    "referral": ("👥", "زیرمجموعه"),
    "download": ("📥", "دانلود"),
    "payment": ("💳", "پرداخت"),
    "receipt": ("🧾", "رسید"),
    "guide": ("📚", "راهنما"),
    "account": ("👤", "حساب"),
    "home": ("🏠", "خانه"),
    "back": ("◀️", "بازگشت"),
    "copy": ("📋", "کپی"),
    "security": ("🔐", "امنیت"),
    "bank": ("🏦", "بانک"),
    "channel": ("📢", "کانال"),
    "test": ("🧪", "تست"),
    # P2 (migration 0025): more surfaces get their own Admin-mappable icon.
    "id": ("🆔", "شناسه"),
    "calendar": ("📅", "تاریخ"),
    "stats": ("📊", "آمار"),
    "link": ("🔗", "لینک اتصال"),
    "qr": ("🔳", "کد QR"),
    "info": ("💡", "راهنمایی"),
    "settings": ("⚙️", "تنظیمات"),
    "star": ("✨", "ویژه"),
    "notify": ("🔔", "اعلان"),
    "plan": ("💎", "پلن"),
    "trash": ("🗑️", "حذف"),
    "edit": ("✏️", "ویرایش"),
    "history": ("🕘", "تاریخچه"),
    "admin": ("🛠️", "مدیریت"),
    "device": ("📱", "دستگاه"),
    "auto": ("♻️", "تمدید خودکار"),
    "transfer": ("🔁", "انتقال"),
    # Stage 5.5 (migration 0043): the Home «امکانات بیشتر» entry.
    "more": ("🧩", "امکانات بیشتر"),
}


@dataclass(frozen=True)
class EffectiveEmoji:
    semantic_key: str
    fallback: str
    custom_emoji_id: str | None
    message_custom_emoji_id: str | None
    button_custom_emoji_id: str | None
    enabled: bool


def _authorize(session: Session, admin_id: UUID) -> None:
    if not session.in_transaction():
        raise ValueError("Emoji management requires a caller-owned transaction")
    require_permission(session, admin_id, PermissionCode.BOT_APPEARANCE_MANAGE)


def _setting(session: Session, *, lock: bool = False) -> BotAppearanceSetting:
    query = select(BotAppearanceSetting).where(BotAppearanceSetting.id == 1)
    if lock:
        query = query.with_for_update()
    setting = session.scalar(query.execution_options(populate_existing=True))
    if setting is None:
        setting = BotAppearanceSetting(id=1)
        session.add(setting)
        session.flush()
    return setting


def list_registry(session: Session) -> list[SemanticEmoji]:
    return list(
        session.scalars(
            select(SemanticEmoji).order_by(SemanticEmoji.display_order, SemanticEmoji.semantic_key)
        )
    )


def _premium_enabled(session: Session) -> bool:
    # Read-only: a missing settings row means the column default (disabled), never an insert.
    return bool(
        session.scalar(
            select(BotAppearanceSetting.premium_enabled).where(BotAppearanceSetting.id == 1)
        )
    )


def effective_many(session: Session, keys: Iterable[str]) -> dict[str, EffectiveEmoji]:
    """Effective emoji for several keys in two queries; unknown keys raise LookupError."""
    wanted = list(dict.fromkeys(keys))
    if not wanted:
        return {}
    rows = {
        row.semantic_key: row
        for row in session.scalars(
            select(SemanticEmoji).where(SemanticEmoji.semantic_key.in_(wanted))
        )
    }
    premium = _premium_enabled(session) if rows else False
    result: dict[str, EffectiveEmoji] = {}
    for key in wanted:
        row = rows.get(key)
        if row is None:
            default = DEFAULT_EMOJIS.get(key)
            if default is None:
                raise LookupError("Unknown semantic emoji")
            result[key] = EffectiveEmoji(key, default[0], None, None, None, True)
            continue
        custom = row.custom_emoji_id if premium and row.enabled else None
        result[key] = EffectiveEmoji(
            row.semantic_key,
            row.unicode_fallback,
            row.custom_emoji_id,
            custom if row.message_available else None,
            custom if row.button_available else None,
            row.enabled,
        )
    return result


def effective(session: Session, semantic_key: str) -> EffectiveEmoji:
    return effective_many(session, (semantic_key,))[semantic_key]


def message_markup(value: EffectiveEmoji) -> str:
    if value.message_custom_emoji_id:
        return f'<tg-emoji emoji-id="{value.message_custom_emoji_id}">{value.fallback}</tg-emoji>'
    return value.fallback


def render_message(session: Session, semantic_key: str) -> str:
    return message_markup(effective(session, semantic_key))


def set_master(session: Session, admin_id: UUID, *, enabled: bool) -> BotAppearanceSetting:
    _authorize(session, admin_id)
    if type(enabled) is not bool:
        raise TypeError("Boolean master setting required")
    setting = _setting(session, lock=True)
    setting.premium_enabled = enabled
    setting.updated_by_admin_id = admin_id
    session.add(
        BotAppearanceEvent(
            actor_admin_id=admin_id,
            action="master_changed",
            details={"enabled": enabled},
        )
    )
    session.flush()
    return setting


def update_mapping(
    session: Session,
    admin_id: UUID,
    semantic_key: str,
    *,
    custom_emoji_id: str | None,
    enabled: bool | None = None,
    message_available: bool | None = None,
    button_available: bool | None = None,
) -> SemanticEmoji:
    _authorize(session, admin_id)
    row = session.scalar(
        select(SemanticEmoji)
        .where(SemanticEmoji.semantic_key == semantic_key)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise LookupError("Unknown semantic emoji")
    if custom_emoji_id is not None and re.fullmatch(r"[0-9]{1,32}", custom_emoji_id) is None:
        raise ValueError("Trusted Telegram custom emoji ID required")
    for value in (enabled, message_available, button_available):
        if value is not None and type(value) is not bool:
            raise TypeError("Boolean mapping option required")
    row.custom_emoji_id = custom_emoji_id
    if enabled is not None:
        row.enabled = enabled
    if message_available is not None:
        row.message_available = message_available
    if button_available is not None:
        row.button_available = button_available
    row.updated_by_admin_id = admin_id
    session.add(
        BotAppearanceEvent(
            actor_admin_id=admin_id,
            semantic_key=semantic_key,
            action="mapping_changed" if custom_emoji_id else "mapping_removed",
            details={
                "enabled": row.enabled,
                "message_available": row.message_available,
                "button_available": row.button_available,
                "has_custom_mapping": custom_emoji_id is not None,
            },
        )
    )
    session.flush()
    return row


def reset_mapping(session: Session, admin_id: UUID, semantic_key: str) -> SemanticEmoji:
    _authorize(session, admin_id)
    default = DEFAULT_EMOJIS.get(semantic_key)
    if default is None:
        raise LookupError("Unknown semantic emoji")
    row = session.scalar(
        select(SemanticEmoji).where(SemanticEmoji.semantic_key == semantic_key).with_for_update()
    )
    if row is None:
        raise LookupError("Unknown semantic emoji")
    row.unicode_fallback = default[0]
    row.description = default[1]
    row.custom_emoji_id = None
    row.enabled = row.message_available = row.button_available = True
    row.updated_by_admin_id = admin_id
    session.add(
        BotAppearanceEvent(
            actor_admin_id=admin_id,
            semantic_key=semantic_key,
            action="mapping_reset",
            details={"default": True},
        )
    )
    session.flush()
    return row


def extract_custom_emoji_id(entities: list[MessageEntity] | None) -> str:
    """Accept only IDs extracted by aiogram from trusted Telegram message entities."""
    ids = {
        entity.custom_emoji_id
        for entity in entities or []
        if entity.type == "custom_emoji" and entity.custom_emoji_id is not None
    }
    if len(ids) != 1:
        raise ValueError("یک ایموجی پرمیوم ارسال کنید.")
    value = ids.pop()
    if re.fullmatch(r"[0-9]{1,32}", value) is None:
        raise ValueError("ایموجی معتبر نیست.")
    return value
