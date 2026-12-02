"""Admin brand settings (branding.manage) and the owner-only Telegram profile sync.

`GET /public/brand` exposes only the commercial name and wordmark for page titles; it carries
no identifiers, versions or secrets.
"""

from collections.abc import Iterator
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from flexvpn import branding
from flexvpn.access import PermissionCode, PermissionDenied, effective_access
from flexvpn.admin_auth import AdminDatabase, CurrentAdmin
from flexvpn.admin_sessions import AuthenticationRequired, require_admin_permission
from flexvpn.customer_controls import StaleConfiguration
from flexvpn.idempotency import IdempotencyConflict

router = APIRouter(tags=["branding"])
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]


def _database(session: AdminDatabase) -> Iterator[Session]:
    try:
        yield session
    except AuthenticationRequired:
        raise HTTPException(401, "Admin authentication required") from None
    except PermissionDenied:
        raise HTTPException(403, "Admin permission required") from None
    except LookupError:
        raise HTTPException(404, "not_found") from None
    except StaleConfiguration:
        raise HTTPException(409, "stale") from None
    except IdempotencyConflict:
        raise HTTPException(409, "idempotency_conflict") from None
    except ValueError as error:
        # Issue #93: the Admin explains `internal_name`; other values stay generic.
        raise HTTPException(409, getattr(error, "code", None) or "invalid") from None


Database = Annotated[Session, Depends(_database, scope="function")]


class PublicBrand(BaseModel):
    name: str
    wordmark: str


class SyncView(BaseModel):
    status: str
    created_at: datetime
    brand_configuration_id: UUID
    requested: dict[str, object]
    result: dict[str, object]


class BrandView(BaseModel):
    name: str
    latin_wordmark: str
    description: str
    short_description: str
    revision: UUID | None
    is_default: bool
    # Issue #93: an older saved brand is the internal project name; it is never shown (also
    # not here) and visible surfaces use the neutral label until a commercial name is saved.
    internal_name_saved: bool
    suggested_wordmark: str | None
    literal_texts: list[dict[str, str]]
    can_sync_profile: bool
    last_sync: SyncView | None
    profile_in_sync: bool | None


class BrandSave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    brand: branding.BrandInput
    expected_revision: UUID | None = None


class LiteralFix(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["content", "notification"]
    key: str = Field(min_length=1, max_length=64)
    expected_revision: UUID | None = None


class ProfileSyncInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Explicit confirmation from the dialog; nothing reaches Telegram without it.
    confirm: Literal[True]
    fields: list[Literal["name", "description", "short_description"]] = Field(
        min_length=1, max_length=3
    )
    expected_revision: UUID


def _sync_view(record: object) -> SyncView | None:
    if record is None:
        return None
    return SyncView.model_validate(record, from_attributes=True)


def _view(session: Session, actor: CurrentAdmin) -> BrandView:
    brand = branding.current_brand(session)
    last = branding.last_sync(session)
    in_sync = None
    if last is not None:
        requested = branding.profile_plan(brand, tuple(last.requested)) if brand.version else {}
        in_sync = (
            last.brand_configuration_id == brand.version
            and last.status == "succeeded"
            and requested == last.requested
        )
    name = branding.public_name(brand)
    return BrandView(
        name=name,
        latin_wordmark=brand.wordmark,
        description=brand.description,
        short_description=brand.short_description,
        revision=brand.version,
        is_default=brand.version is None,
        internal_name_saved=brand.version is not None and not brand.configured,
        suggested_wordmark=branding.suggested_wordmark(name) if name else None,
        literal_texts=branding.literal_brand_texts(session),
        can_sync_profile=effective_access(session, actor.admin_id).is_owner,
        last_sync=_sync_view(last),
        profile_in_sync=in_sync,
    )


@router.get("/public/brand", response_model=PublicBrand)
def public_brand(request: Request, response: Response) -> PublicBrand:
    response.headers["Cache-Control"] = "public, max-age=30"
    with Session(request.app.state.database_engine) as session:
        brand = branding.current_brand(session)
    # "" without a commercial brand: each page shows its own neutral title (Issue #93).
    return PublicBrand(name=branding.public_name(brand), wordmark=brand.wordmark)


@router.get("/admin/brand", response_model=BrandView)
def read_brand(session: Database, actor: CurrentAdmin) -> BrandView:
    require_admin_permission(session, actor, PermissionCode.BRANDING_MANAGE)
    return _view(session, actor)


@router.post("/admin/brand", response_model=BrandView)
def save_brand(data: BrandSave, key: Key, session: Database, actor: CurrentAdmin) -> BrandView:
    branding.save_brand(
        session, actor, key=key, data=data.brand, expected_revision=data.expected_revision
    )
    return _view(session, actor)


@router.post("/admin/brand/literal-texts", response_model=BrandView)
def replace_literal_text(
    data: LiteralFix, key: Key, session: Database, actor: CurrentAdmin
) -> BrandView:
    """Guided, Admin-confirmed rewrite of ONE custom text: literal brand → placeholder."""
    from flexvpn import bot_content
    from flexvpn.customer_controls import save_notification_template

    if data.kind == "content":
        _, content = bot_content.current_content(session)
        text = content.texts.get(data.key)
        if text is None:
            raise LookupError("No custom text")
        bot_content.save_text(
            session,
            actor,
            key=key,
            slot=data.key,
            text=branding.replace_literal(text, "content"),
            expected_revision=data.expected_revision,
        )
    else:
        override = branding.notification_overrides(session).get(data.key)
        if override is None or not override.text:
            raise LookupError("No custom text")
        save_notification_template(
            session,
            actor,
            key=key,
            event=data.key,
            expected_revision=data.expected_revision,
            enabled=override.enabled,
            text=branding.replace_literal(override.text, "notification"),
        )
    return _view(session, actor)


@router.post("/admin/brand/telegram-profile", response_model=BrandView)
def sync_telegram_profile(
    data: ProfileSyncInput, request: Request, session: Database, actor: CurrentAdmin
) -> BrandView:
    from flexvpn.bootstrap import load_config

    access = effective_access(session, actor.admin_id)
    require_admin_permission(session, actor, PermissionCode.BRANDING_MANAGE)
    if not access.is_owner:
        raise PermissionDenied("Owner only")
    try:
        config = load_config(request.app.state.settings.config_file)
    except (OSError, ValueError):
        raise HTTPException(503, "bot_not_configured") from None
    api = getattr(request.app.state, "profile_api_factory", branding.HttpProfileApi)(
        config.bot_token.get_secret_value()
    )
    try:
        try:
            bot_id = api.verify_identity()
        except branding.TelegramProfileError as error:
            # 503 with a fixed machine code: Flex OS names the reason; no token or traceback.
            raise HTTPException(503, error.code.replace("telegram.", "telegram_")) from None
        branding.sync_profile(
            session,
            actor,
            api,
            bot_id=bot_id,
            fields=tuple(dict.fromkeys(data.fields)),
            expected_revision=data.expected_revision,
            owner=True,
        )
    finally:
        api.close()
    return _view(session, actor)


@router.get("/admin/brand/telegram-profile", response_model=dict[str, str | None])
def read_telegram_profile(
    request: Request, session: Database, actor: CurrentAdmin
) -> dict[str, str | None]:
    """Current remote values (read-only), so the owner sees what the chat title shows now."""
    from flexvpn.bootstrap import load_config

    require_admin_permission(session, actor, PermissionCode.BRANDING_MANAGE)
    try:
        config = load_config(request.app.state.settings.config_file)
    except (OSError, ValueError):
        raise HTTPException(503, "bot_not_configured") from None
    api = getattr(request.app.state, "profile_api_factory", branding.HttpProfileApi)(
        config.bot_token.get_secret_value()
    )
    try:
        return branding.read_profile(api)
    finally:
        api.close()
