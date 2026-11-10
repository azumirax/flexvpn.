"""Admin Web endpoints for maintenance, bot content/banners, media assets, bank icons and the
semantic emoji registry (Phase 5-B3). Each endpoint re-checks its own permission."""

import base64
import binascii
from collections.abc import Iterator
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn import bot_appearance, bot_content, media_assets
from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.admin_auth import AdminDatabase, CurrentAdmin
from flexvpn.admin_sessions import AuthenticationRequired, require_admin_permission
from flexvpn.branding import current_brand
from flexvpn.customer_controls import StaleConfiguration
from flexvpn.idempotency import IdempotencyConflict
from flexvpn.models import BotAppearanceSetting, MediaAsset, SemanticEmoji
from flexvpn.storage import FileService, LocalPrivateStorage

router = APIRouter(prefix="/admin", tags=["content and appearance"])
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
    except media_assets.AssetInUse:
        raise HTTPException(409, "asset_in_use") from None
    except media_assets.AssetRejected as error:
        raise HTTPException(409, error.code) from None
    except ValueError as error:
        code = "invalid_placeholder" if "placeholder" in str(error).lower() else "invalid"
        # Issue #93: a text that names the project gets its own, explained code.
        raise HTTPException(409, getattr(error, "code", None) or code) from None


Database = Annotated[Session, Depends(_database, scope="function")]


class Reference(BaseModel):
    id: UUID


def _files(request: Request) -> FileService:
    return FileService(
        request.app.state.database_engine,
        LocalPrivateStorage(request.app.state.settings.private_storage_root),
    )


# ------------------------------------------------------------------ maintenance


class MaintenanceView(BaseModel):
    customer_bot_enabled: bool
    message: str
    default_message: str
    revision: UUID | None
    updated_at: datetime | None


@router.get("/maintenance", response_model=MaintenanceView)
def read_maintenance(session: Database, actor: CurrentAdmin) -> MaintenanceView:
    require_admin_permission(session, actor, PermissionCode.MAINTENANCE_MANAGE)
    row, config = bot_content.current_maintenance(session)
    return MaintenanceView(
        customer_bot_enabled=config.customer_bot_enabled,
        message=config.message,
        default_message=bot_content.DEFAULT_MAINTENANCE,
        revision=row.id if row else None,
        updated_at=row.created_at if row else None,
    )


class MaintenanceInput(bot_content.MaintenanceConfiguration):
    model_config = ConfigDict(extra="forbid", frozen=True)
    expected_revision: UUID | None = None


@router.post("/maintenance", response_model=Reference)
def save_maintenance(
    data: MaintenanceInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(
        id=bot_content.save_maintenance(
            session,
            actor,
            key=key,
            data=bot_content.MaintenanceConfiguration(
                customer_bot_enabled=data.customer_bot_enabled, message=data.message
            ),
            expected_revision=data.expected_revision,
        )
    )


# ------------------------------------------------------------------ content


class TextView(BaseModel):
    key: str
    label: str
    surface: str
    help: str
    default: str
    max_length: int
    override: str | None
    effective: str


class AssetView(BaseModel):
    id: UUID
    purpose: str
    label: str
    content_type: str
    width: int
    height: int
    byte_size: int
    created_at: datetime
    archived: bool


class ContentView(BaseModel):
    revision: UUID | None
    updated_at: datetime | None
    texts: list[TextView]
    banners: dict[str, UUID | None]
    banner_labels: dict[str, str]
    emoji_keys: list[str]


def _asset_view(asset: MediaAsset) -> AssetView:
    return AssetView(
        id=asset.id,
        purpose=asset.purpose,
        label=asset.label,
        content_type=asset.content_type,
        width=asset.width,
        height=asset.height,
        byte_size=asset.byte_size,
        created_at=asset.created_at,
        archived=asset.archived_at is not None,
    )


@router.get("/content", response_model=ContentView)
def read_content(session: Database, actor: CurrentAdmin) -> ContentView:
    require_admin_permission(session, actor, PermissionCode.CONTENT_MANAGE)
    row, content = bot_content.current_content(session)
    return ContentView(
        revision=row.id if row else None,
        updated_at=row.created_at if row else None,
        texts=[
            TextView(
                key=key,
                label=slot.label,
                surface=slot.surface,
                help=slot.help,
                default=slot.default,
                max_length=slot.max_length,
                override=content.texts.get(key),
                effective=content.texts.get(key, slot.default),
            )
            for key, slot in bot_content.TEXTS.items()
        ],
        banners={slot: content.banners.get(slot) for slot in bot_content.BANNERS},
        banner_labels=bot_content.BANNERS,
        emoji_keys=sorted(bot_appearance.DEFAULT_EMOJIS),
    )


class TextInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # null restores the default text.
    text: str | None = Field(default=None, max_length=4000)
    expected_revision: UUID | None = None


@router.post("/content/texts/{slot}", response_model=Reference)
def save_text(
    slot: str, data: TextInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(
        id=bot_content.save_text(
            session,
            actor,
            key=key,
            slot=slot,
            text=data.text,
            expected_revision=data.expected_revision,
        )
    )


class PreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slot: str = Field(max_length=64)
    text: str = Field(max_length=4000)


class PreviewView(BaseModel):
    valid: bool
    text: str
    length: int
    max_length: int


@router.post("/content/preview", response_model=PreviewView)
def preview(data: PreviewInput, session: Database, actor: CurrentAdmin) -> PreviewView:
    """Validate and render with Unicode fallbacks only; nothing is saved or sent."""
    require_admin_permission(session, actor, PermissionCode.CONTENT_MANAGE)
    slot = bot_content.TEXTS.get(data.slot)
    if slot is None:
        raise LookupError("Unknown content key")
    try:
        text = bot_content.validate_text(data.slot, data.text)
    except ValueError:
        return PreviewView(valid=False, text="", length=len(data.text), max_length=slot.max_length)
    return PreviewView(
        valid=True,
        text=bot_content.plain_preview(text, current_brand(session).name),
        length=len(text),
        max_length=slot.max_length,
    )


class BannerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: UUID | None = None
    expected_revision: UUID | None = None


@router.post("/content/banners/{slot}", response_model=Reference)
def save_banner(
    slot: str, data: BannerInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(
        id=bot_content.save_banner(
            session,
            actor,
            key=key,
            slot=slot,
            asset_id=data.asset_id,
            expected_revision=data.expected_revision,
        )
    )


# ------------------------------------------------------------------ assets


@router.get("/assets", response_model=list[AssetView])
def list_assets(
    session: Database,
    actor: CurrentAdmin,
    purpose: Literal["banner", "bank_icon"] = Query(...),
    include_archived: bool = False,
) -> list[AssetView]:
    require_admin_permission(session, actor, media_assets.PERMISSION[purpose])
    query = select(MediaAsset).where(MediaAsset.purpose == purpose)
    if not include_archived:
        query = query.where(MediaAsset.archived_at.is_(None))
    return [
        _asset_view(asset)
        for asset in session.scalars(query.order_by(MediaAsset.created_at.desc()).limit(100))
    ]


class UploadInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purpose: Literal["banner", "bank_icon"]
    label: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=4, max_length=7 * 1024 * 1024)


@router.post("/assets", response_model=Reference)
def upload_asset(data: UploadInput, request: Request, actor: CurrentAdmin) -> Reference:
    try:
        content = base64.b64decode(data.content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "Invalid content") from None
    try:
        asset_id = media_assets.upload(
            request.app.state.database_engine,
            _files(request),
            actor,
            purpose=data.purpose,
            label=data.label,
            data=content,
        )
    except AuthenticationRequired:
        raise HTTPException(401, "Admin authentication required") from None
    except PermissionDenied:
        raise HTTPException(403, "Admin permission required") from None
    except media_assets.AssetRejected as error:
        raise HTTPException(409, error.code) from None
    return Reference(id=asset_id)


@router.get("/assets/{asset_id}/content")
def asset_content(
    asset_id: UUID, request: Request, session: Database, actor: CurrentAdmin
) -> Response:
    asset = media_assets.readable(session, actor, asset_id)
    with _files(request).open(asset.file_id) as stream:
        content = stream.read()
    return Response(
        content,
        media_type=asset.content_type,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.post("/assets/{asset_id}/archive", status_code=204)
def archive_asset(asset_id: UUID, session: Database, actor: CurrentAdmin) -> None:
    media_assets.archive(session, actor, asset_id)


@router.post("/assets/{asset_id}/restore", status_code=204)
def restore_asset(asset_id: UUID, session: Database, actor: CurrentAdmin) -> None:
    media_assets.restore(session, actor, asset_id)


class AssetLabelInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=200)
    expected_label: str = Field(min_length=1, max_length=200)


@router.post("/assets/{asset_id}/label", status_code=204)
def rename_asset(
    asset_id: UUID, data: AssetLabelInput, session: Database, actor: CurrentAdmin
) -> None:
    media_assets.rename(
        session, actor, asset_id, label=data.label, expected_label=data.expected_label
    )


class BankIconInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: UUID | None = None


@router.post("/payments/banks/{bank_id}/icon", status_code=204)
def bank_icon(bank_id: UUID, data: BankIconInput, session: Database, actor: CurrentAdmin) -> None:
    media_assets.set_bank_icon(session, actor, bank_id, data.asset_id)


@router.get("/payments/bank-icons")
def bank_icons(session: Database, actor: CurrentAdmin) -> dict[str, UUID | None]:
    """bank id -> icon asset id (resolved from the stored file), for the bank editor."""
    require_admin_permission(session, actor, PermissionCode.PAYMENTS_MANAGE)
    from flexvpn.models import Bank

    rows = session.execute(
        select(Bank.id, MediaAsset.id).outerjoin(
            MediaAsset, MediaAsset.file_id == Bank.icon_asset_id
        )
    ).tuples()
    return {str(bank): asset for bank, asset in rows}


# ------------------------------------------------------------------ semantic emoji


class EmojiView(BaseModel):
    key: str
    fallback: str
    description: str | None
    has_custom: bool
    custom_emoji_id: str | None
    enabled: bool
    message_available: bool
    button_available: bool
    display_order: int
    updated_at: datetime | None


class EmojiRegistryView(BaseModel):
    premium_enabled: bool
    items: list[EmojiView]


@router.get("/bot-appearance/emoji", response_model=EmojiRegistryView)
def emoji_registry(session: Database, actor: CurrentAdmin) -> EmojiRegistryView:
    require_admin_permission(session, actor, PermissionCode.BOT_APPEARANCE_MANAGE)
    setting = session.get(BotAppearanceSetting, 1)
    rows = {row.semantic_key: row for row in bot_appearance.list_registry(session)}
    items = []
    for order, (key, (fallback, description)) in enumerate(bot_appearance.DEFAULT_EMOJIS.items()):
        row = rows.get(key)
        items.append(
            EmojiView(
                key=key,
                fallback=row.unicode_fallback if row else fallback,
                description=row.description if row else description,
                has_custom=bool(row and row.custom_emoji_id),
                custom_emoji_id=row.custom_emoji_id if row else None,
                enabled=row.enabled if row else True,
                message_available=row.message_available if row else True,
                button_available=row.button_available if row else True,
                display_order=row.display_order if row else order,
                updated_at=row.updated_at if row else None,
            )
        )
    return EmojiRegistryView(
        premium_enabled=bool(setting and setting.premium_enabled),
        items=sorted(items, key=lambda item: (item.display_order, item.key)),
    )


class MasterInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(strict=True)


@router.post("/bot-appearance/master", status_code=204)
def emoji_master(data: MasterInput, session: Database, actor: CurrentAdmin) -> None:
    require_admin_permission(session, actor, PermissionCode.BOT_APPEARANCE_MANAGE)
    bot_appearance.set_master(session, actor.admin_id, enabled=data.enabled)


class EmojiInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(strict=True)
    message_available: bool = Field(strict=True)
    button_available: bool = Field(strict=True)
    # The Web cannot verify a custom emoji ID; new IDs are captured in the Telegram editor.
    remove_custom: bool = Field(default=False, strict=True)


def _registry_row(session: Session, key: str) -> SemanticEmoji:
    row = session.scalar(select(SemanticEmoji).where(SemanticEmoji.semantic_key == key))
    if row is None:
        raise LookupError("Unknown semantic emoji")
    return row


@router.post("/bot-appearance/emoji/{key}", status_code=204)
def emoji_update(key: str, data: EmojiInput, session: Database, actor: CurrentAdmin) -> None:
    require_admin_permission(session, actor, PermissionCode.BOT_APPEARANCE_MANAGE)
    row = _registry_row(session, key)
    bot_appearance.update_mapping(
        session,
        actor.admin_id,
        key,
        custom_emoji_id=None if data.remove_custom else row.custom_emoji_id,
        enabled=data.enabled,
        message_available=data.message_available,
        button_available=data.button_available,
    )


@router.post("/bot-appearance/emoji/{key}/reset", status_code=204)
def emoji_reset(key: str, session: Database, actor: CurrentAdmin) -> None:
    require_admin_permission(session, actor, PermissionCode.BOT_APPEARANCE_MANAGE)
    bot_appearance.reset_mapping(session, actor.admin_id, key)
