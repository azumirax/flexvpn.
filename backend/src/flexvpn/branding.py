"""Per-installation commercial brand (P5-U14) and the owner-initiated Telegram profile sync.

Each installation owns one brand in its own database: versioned `customer_configurations`
rows (kind `brand`), compare-and-set saves, idempotency and audit like every other setting.

Issue #93 (owner directive): the project's internal name is never a brand. Without a saved row,
or when an older row holds the internal name, every visible surface shows the neutral label
(`brand_guard.NEUTRAL_BRAND`) and the Home image the neutral title; a new save of the internal
name is refused. Stored rows are never rewritten: `Brand.name` is the display-safe value and
`Brand.stored_name` the saved one (only for the owner's editor and audit).

Only commercial *display* copy uses it. Internal identifiers (the server CLI, packages,
environment variables, database names, headers, ownership markers) never change.

The Telegram profile (the title above the chat, descriptions) is a separate, explicitly
confirmed owner action: saving a brand never calls Telegram, and the bot @username cannot be
changed by any Bot API method. A sync reads the values back and records the real result.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from html import escape
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flexvpn import brand_guard
from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.customer_controls import StaleConfiguration, latest_configuration
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.models import BotProfileSync, CustomerConfiguration

# No brand saved yet: visible copy uses the neutral label, the Home image has no wordmark.
DEFAULT_NAME = ""
DEFAULT_WORDMARK = ""
MAX_NAME = 32  # well inside Telegram's 64-character bot name
# Telegram Bot API limits: setMyDescription 0-512, setMyShortDescription 0-120 characters.
MAX_DESCRIPTION = 512
MAX_SHORT_DESCRIPTION = 120
# Latin capitals, digits, space, dot and hyphen: exactly what the Home image's stroke face can
# draw. A Persian-only brand simply has no image wordmark (Telegram shapes the caption text).
WORDMARK = re.compile(r"[A-Z0-9](?:[A-Z0-9 .-]{0,14}[A-Z0-9])?")
NAME_PUNCTUATION = set(" .-_&+!'")
ALLOWED_FORMAT = {"‌"}  # ZWNJ, needed in Persian words
BRAND_PLACEHOLDER = "{{brand}}"
INTERNAL_NAME_ERROR = "The internal project name cannot be used in visible brand text"


def _clean(value: str, *, maximum: int, allow_newlines: bool = False) -> str:
    text = unicodedata.normalize("NFC", value).replace("\r\n", "\n").strip()
    if len(text) > maximum:
        raise ValueError("Brand text too long")
    for character in text:
        category = unicodedata.category(character)
        if character == "\n" and allow_newlines:
            continue
        if category.startswith("C") and character not in ALLOWED_FORMAT:
            raise ValueError("Brand text contains a control or invisible character")
    if "{" in text or "}" in text or "<" in text or ">" in text:
        raise ValueError("Brand text cannot contain markup or placeholders")
    return text


def validate_name(value: str) -> str:
    name = " ".join(_clean(value, maximum=MAX_NAME).split())
    if not name:
        raise ValueError("Brand name is required")
    if not any(unicodedata.category(c)[0] in "LN" for c in name):
        raise ValueError("Brand name must contain a letter or digit")
    for character in name:
        if unicodedata.category(character)[0] not in "LMN" and character not in (
            NAME_PUNCTUATION | ALLOWED_FORMAT
        ):
            raise ValueError("Brand name contains an unsupported character")
    _refuse_internal(name)
    return name


def _refuse_internal(text: str) -> str:
    """Issue #93: no spelling or fragment of the internal project name in brand text."""
    if brand_guard.contains_internal(text, strict=True):
        raise ValueError(INTERNAL_NAME_ERROR)
    return text


def suggested_wordmark(name: str) -> str | None:
    """An ASCII brand gives its own wordmark ("Azumi VPN" -> "AZUMI VPN"); Persian gives none."""
    candidate = " ".join(name.upper().replace("_", " ").split())[:16].strip()
    if brand_guard.contains_internal(candidate, strict=True):
        return None
    return candidate if WORDMARK.fullmatch(candidate) else None


class BrandInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    # None = derive from an ASCII name (or no image wordmark); "" = deliberately none.
    latin_wordmark: str | None = Field(default=None, max_length=64)
    description: str = Field(default="", max_length=2000)
    short_description: str = Field(default="", max_length=500)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return validate_name(value)

    @field_validator("latin_wordmark")
    @classmethod
    def _wordmark(cls, value: str | None) -> str | None:
        if value is None:
            return None
        mark = " ".join(unicodedata.normalize("NFKC", value).upper().split())
        if mark and not WORDMARK.fullmatch(mark):
            raise ValueError("Wordmark: up to 16 Latin capitals, digits, spaces, dots or hyphens")
        return _refuse_internal(mark)

    @field_validator("description")
    @classmethod
    def _description(cls, value: str) -> str:
        return _refuse_internal(_clean(value, maximum=MAX_DESCRIPTION, allow_newlines=True))

    @field_validator("short_description")
    @classmethod
    def _short(cls, value: str) -> str:
        return _refuse_internal(_clean(value, maximum=MAX_SHORT_DESCRIPTION))


class BrandConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str = DEFAULT_NAME
    latin_wordmark: str = DEFAULT_WORDMARK  # "" = no wordmark in the Home image
    description: str = ""
    short_description: str = ""


@dataclass(frozen=True)
class Brand:
    """`name`, `wordmark` and the descriptions are display-safe (Issue #93); `stored_name` is
    the saved value, which an older release may have saved as the internal project name."""

    name: str
    wordmark: str
    description: str
    short_description: str
    version: UUID | None
    stored_name: str = ""

    @property
    def html(self) -> str:
        return escape(self.name, quote=False)

    @property
    def configured(self) -> bool:
        """A commercial brand customers may see is saved (not missing, not internal)."""
        return brand_guard.configured_brand(self.stored_name) is not None


def public_name(brand: Brand) -> str:
    """The brand for web clients and the Home image: the configured one, or "" so each surface
    uses its own approved neutral wording («پرداخت», «داشبورد», ...)."""
    return brand.name if brand.configured else ""


def current_brand(session: Session) -> Brand:
    row = latest_configuration(session, "brand")
    config = BrandConfiguration.model_validate(row.settings) if row else BrandConfiguration()
    name = brand_guard.display_brand(config.name)
    wordmark = config.latin_wordmark
    if brand_guard.contains_internal(wordmark, strict=True):
        wordmark = ""
    return Brand(
        name,
        wordmark,
        brand_guard.scrub(config.description, name),
        brand_guard.scrub(config.short_description, name),
        row.id if row else None,
        config.name,
    )


def save_brand(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    key: str,
    data: BrandInput,
    expected_revision: UUID | None,
) -> UUID:
    """New brand version; a concurrent edit (stale `expected_revision`) is refused."""
    require_admin_permission(session, actor, PermissionCode.BRANDING_MANAGE)
    wordmark = suggested_wordmark(data.name) if data.latin_wordmark is None else data.latin_wordmark
    config = BrandConfiguration(
        name=data.name,
        latin_wordmark=wordmark or "",
        description=data.description,
        short_description=data.short_description,
    )

    def effect() -> Outcome:
        session.execute(select(func.pg_advisory_xact_lock(func.hashtext("config:brand"))))
        if current_brand(session).version != expected_revision:
            raise StaleConfiguration("Brand changed")
        row = CustomerConfiguration(
            kind="brand", settings=config.model_dump(mode="json"), actor_admin_id=actor.admin_id
        )
        session.add(row)
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.BRAND_CHANGED,
            target_type=AuditTarget.CUSTOMER_CONFIGURATION,
            target_id=row.id,
        )
        return Outcome("customer_configuration", row.id)

    return execute_once(
        session,
        scope=f"brand.{actor.admin_id}",
        key=key,
        request={**config.model_dump(mode="json"), "expected": str(expected_revision)},
        effect=effect,
    ).result_id


def history(session: Session, actor: AuthenticatedAdmin, limit: int = 20) -> list[dict[str, Any]]:
    require_admin_permission(session, actor, PermissionCode.BRANDING_MANAGE)
    rows = session.scalars(
        select(CustomerConfiguration)
        .where(CustomerConfiguration.kind == "brand")
        .order_by(CustomerConfiguration.created_at.desc(), CustomerConfiguration.id.desc())
        .limit(limit)
    )
    return [
        {"id": row.id, "created_at": row.created_at, "name": row.settings.get("name")}
        for row in rows
    ]


# ------------------------------------------------------------------ custom texts (no silent edits)


def literal_brand_texts(session: Session) -> list[dict[str, str]]:
    """Admin-edited texts that still spell the internal name (never rewritten silently; the
    bot already shows the brand instead, see `brand_guard.scrub`)."""
    from flexvpn.bot_content import TEXTS, current_content
    from flexvpn.notification_templates import TEMPLATES

    found: list[dict[str, str]] = []
    row, content = current_content(session)
    for slot, text in sorted(content.texts.items()):
        if slot in TEXTS and brand_guard.contains_internal(text):
            found.append(
                {
                    "kind": "content",
                    "key": slot,
                    "label": TEXTS[slot].label,
                    "revision": str(row.id) if row else "",
                }
            )
    notifications = latest_configuration(session, "notifications")
    for event, override in sorted(notification_overrides(session).items()):
        if event in TEMPLATES and override.text and brand_guard.contains_internal(override.text):
            found.append(
                {
                    "kind": "notification",
                    "key": event,
                    "label": event,
                    "revision": str(notifications.id) if notifications else "",
                }
            )
    return found


def notification_overrides(session: Session) -> dict[str, Any]:
    from flexvpn.notification_templates import NotificationConfiguration

    row = latest_configuration(session, "notifications")
    return dict(NotificationConfiguration.model_validate(row.settings).templates) if row else {}


def replace_literal(text: str, kind: str) -> str:
    """The guided replacement an Admin confirms: internal-name spellings → the placeholder."""
    placeholder = BRAND_PLACEHOLDER if kind == "content" else "{brand}"
    return brand_guard.replace_everywhere(text, placeholder)


# ------------------------------------------------------------------ Telegram profile sync


class ProfileApi(Protocol):
    """The few Bot API calls the sync needs; the HTTP client is supplied by the caller."""

    def call(self, method: str, payload: dict[str, object]) -> Any: ...


class TelegramProfileError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


FIELDS = {
    "name": ("setMyName", "getMyName", "name"),
    "description": ("setMyDescription", "getMyDescription", "description"),
    "short_description": ("setMyShortDescription", "getMyShortDescription", "short_description"),
}


def profile_plan(brand: Brand, fields: tuple[str, ...]) -> dict[str, str]:
    values = {
        "name": brand.name,
        "description": brand.description,
        "short_description": brand.short_description,
    }
    unknown = set(fields) - set(FIELDS)
    if not fields or unknown:
        raise ValueError("Choose the Telegram profile fields to update")
    return {field: values[field] for field in fields}


def read_profile(api: ProfileApi) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    for field, (_, getter, attribute) in FIELDS.items():
        try:
            value = api.call(getter, {})
            result[field] = str(value.get(attribute, "")) if isinstance(value, dict) else None
        except TelegramProfileError:
            result[field] = None
    return result


def sync_profile(
    session: Session,
    actor: AuthenticatedAdmin,
    api: ProfileApi,
    *,
    bot_id: int,
    fields: tuple[str, ...],
    expected_revision: UUID | None,
    owner: bool,
) -> BotProfileSync:
    """Owner only, after an explicit confirmation in the Admin UI: set, then read back.

    Every field is attempted and verified independently; nothing local changes on failure,
    and the record (actor, brand version, requested values, read-back, error codes) is kept.
    """
    require_admin_permission(session, actor, PermissionCode.BRANDING_MANAGE)
    if not owner:
        from flexvpn.access import PermissionDenied

        raise PermissionDenied("Only the installation owner can change the Telegram profile")
    brand = current_brand(session)
    if brand.version is None or brand.version != expected_revision:
        raise StaleConfiguration("Save the brand before applying it to Telegram")
    if not brand.configured:
        # Issue #93: an older saved row holds the internal name; it never reaches Telegram.
        raise ValueError(INTERNAL_NAME_ERROR)
    requested = profile_plan(brand, fields)
    outcome: dict[str, dict[str, object]] = {}
    for field, value in requested.items():
        setter, _, _ = FIELDS[field]
        try:
            api.call(setter, {field: value})
            outcome[field] = {"applied": True}
        except TelegramProfileError as error:
            outcome[field] = {"applied": False, "error": error.code}
    readback = read_profile(api)
    for field, value in requested.items():
        outcome[field]["remote"] = readback.get(field)
        outcome[field]["verified"] = readback.get(field) == value
    verified = [item["verified"] for item in outcome.values()]
    status = "succeeded" if all(verified) else "partial" if any(verified) else "failed"
    record = BotProfileSync(
        actor_admin_id=actor.admin_id,
        brand_configuration_id=brand.version,
        bot_id=bot_id,
        requested=requested,
        status=status,
        result=outcome,
    )
    session.add(record)
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.BOT_PROFILE_SYNCED,
        target_type=AuditTarget.BOT_PROFILE,
        target_id=record.id,
    )
    return record


def last_sync(session: Session) -> BotProfileSync | None:
    return session.scalar(
        select(BotProfileSync).order_by(BotProfileSync.created_at.desc()).limit(1)
    )


_TOKEN_IN_URL = re.compile(r"/bot[0-9]+:[A-Za-z0-9_-]+")


class _RedactBotToken(logging.Filter):
    """httpx logs request URLs at INFO; a Bot API URL contains the token. Never let it through."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if _TOKEN_IN_URL.search(message):
            record.msg, record.args = _TOKEN_IN_URL.sub("/bot<redacted>", message), None
        return True


logging.getLogger("httpx").addFilter(_RedactBotToken())


class HttpProfileApi:
    """Authenticated Bot API client over httpx; the token never appears in errors or logs."""

    BASE = "https://api.telegram.org"

    def __init__(self, token: str, *, timeout: float = 10.0, client: Any = None) -> None:
        import httpx

        self._token = token
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False)

    @property
    def bot_id(self) -> int:
        return int(self._token.split(":", 1)[0])

    def call(self, method: str, payload: dict[str, object]) -> Any:
        import httpx

        try:
            response = self._client.post(f"{self.BASE}/bot{self._token}/{method}", json=payload)
        except httpx.HTTPError:
            raise TelegramProfileError("telegram.unreachable") from None
        try:
            body = response.json()
        except ValueError:
            raise TelegramProfileError(f"telegram.http_{response.status_code}") from None
        if not isinstance(body, dict) or not body.get("ok"):
            code = body.get("error_code") if isinstance(body, dict) else None
            if code == 429:
                raise TelegramProfileError("telegram.flood")
            if code in (401, 404):
                raise TelegramProfileError("telegram.unauthorized")
            if code == 400:
                raise TelegramProfileError("telegram.rejected")
            raise TelegramProfileError("telegram.failed")
        return body.get("result")

    def close(self) -> None:
        self._client.close()

    def verify_identity(self) -> int:
        """getMe: the token is valid and belongs to the bot this installation configured."""
        me = self.call("getMe", {})
        if not isinstance(me, dict) or me.get("id") != self.bot_id or not me.get("is_bot"):
            raise TelegramProfileError("telegram.identity_mismatch")
        return self.bot_id
