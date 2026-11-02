"""Admin-managed image assets (bot banners, bank icons) validated by bytes, stored privately.

Only JPEG, PNG and WebP are accepted, identified from their headers (never from a name or a
declared type); SVG and other scriptable formats are refused. Dimensions are parsed from the
image headers without decoding pixels. Assets are never served from a public path: Admin
previews go through an authorized no-store relay and the bot uploads the bytes to Telegram.
"""

import hashlib
import io
import struct
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.models import Bank, MediaAsset
from flexvpn.storage import FileService


class AssetRejected(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class AssetInUse(ValueError):
    pass


@dataclass(frozen=True)
class Limits:
    max_bytes: int
    min_side: int
    max_side: int
    max_ratio: float


LIMITS = {
    # Telegram photos allow 10 MB and width + height <= 10000; banners stay well inside it.
    "banner": Limits(max_bytes=5 * 1024 * 1024, min_side=200, max_side=2560, max_ratio=4.0),
    "bank_icon": Limits(max_bytes=512 * 1024, min_side=32, max_side=1024, max_ratio=2.0),
}
PERMISSION = {
    "banner": PermissionCode.CONTENT_MANAGE,
    "bank_icon": PermissionCode.PAYMENTS_MANAGE,
}


@dataclass(frozen=True)
class ImageInfo:
    content_type: str
    width: int
    height: int


def _png(data: bytes) -> ImageInfo | None:
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR" or len(data) < 24:
        return None
    width, height = struct.unpack(">II", data[16:24])
    return ImageInfo("image/png", width, height)


def _jpeg(data: bytes) -> ImageInfo | None:
    if data[:3] != b"\xff\xd8\xff":
        return None
    offset = 2
    while offset + 9 < len(data):
        if data[offset] != 0xFF:
            return None
        marker = data[offset + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            offset += 2
            continue
        (length,) = struct.unpack(">H", data[offset + 2 : offset + 4])
        # Start-of-frame markers (baseline/progressive/etc.) carry the dimensions.
        if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE}:
            height, width = struct.unpack(">HH", data[offset + 5 : offset + 9])
            return ImageInfo("image/jpeg", width, height)
        if length < 2:
            return None
        offset += 2 + length
    return None


def _webp(data: bytes) -> ImageInfo | None:
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP" or len(data) < 30:
        return None
    chunk = data[12:16]
    if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
        width, height = struct.unpack("<HH", data[26:30])
        return ImageInfo("image/webp", width & 0x3FFF, height & 0x3FFF)
    if chunk == b"VP8L" and data[20] == 0x2F:
        bits = int.from_bytes(data[21:25], "little")
        return ImageInfo("image/webp", (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
    if chunk == b"VP8X":
        width = int.from_bytes(data[24:27], "little") + 1
        height = int.from_bytes(data[27:30], "little") + 1
        return ImageInfo("image/webp", width, height)
    return None


def inspect_image(data: bytes, purpose: str) -> ImageInfo:
    limits = LIMITS.get(purpose)
    if limits is None:
        raise AssetRejected("asset_purpose_invalid")
    if not data or len(data) > limits.max_bytes:
        raise AssetRejected("asset_too_large")
    info = _png(data) or _jpeg(data) or _webp(data)
    if info is None:
        raise AssetRejected("asset_type_unsupported")
    small, large = sorted((info.width, info.height))
    if small < limits.min_side or large > limits.max_side or large / small > limits.max_ratio:
        raise AssetRejected("asset_dimensions_invalid")
    return info


def upload(
    engine: Engine,
    files: FileService,
    actor: AuthenticatedAdmin,
    *,
    purpose: str,
    label: str,
    data: bytes,
) -> UUID:
    label = label.strip()
    if not 1 <= len(label) <= 200:
        raise AssetRejected("asset_label_invalid")
    permission = PERMISSION.get(purpose)
    if permission is None:
        raise AssetRejected("asset_purpose_invalid")
    with Session(engine) as session, session.begin():
        require_admin_permission(session, actor, permission)
    info = inspect_image(data, purpose)
    file_id = files.store(io.BytesIO(data), content_type=info.content_type)
    with Session(engine) as session, session.begin():
        # Re-authorize in the recording transaction: a revoked admin cannot finish an upload.
        require_admin_permission(session, actor, permission)
        asset = MediaAsset(
            file_id=file_id,
            purpose=purpose,
            label=label,
            content_type=info.content_type,
            width=info.width,
            height=info.height,
            byte_size=len(data),
            checksum_sha256=hashlib.sha256(data).hexdigest(),
            uploaded_by_admin_id=actor.admin_id,
        )
        session.add(asset)
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.ASSET_UPLOADED,
            target_type=AuditTarget.MEDIA_ASSET,
            target_id=asset.id,
        )
        return asset.id


def in_use(session: Session, asset: MediaAsset) -> bool:
    from flexvpn.bot_content import banner_slots

    if asset.purpose == "bank_icon":
        return (
            session.scalar(select(Bank.id).where(Bank.icon_asset_id == asset.file_id).limit(1))
            is not None
        )
    return asset.id in banner_slots(session).values()


def _any_asset_permission(session: Session, actor: AuthenticatedAdmin) -> None:
    """Fail closed before revealing whether an asset exists."""
    from flexvpn.access import PermissionDenied

    for permission in PERMISSION.values():
        try:
            require_admin_permission(session, actor, permission)
        except PermissionDenied:
            continue
        return
    raise PermissionDenied("Admin permission required")


def archive(session: Session, actor: AuthenticatedAdmin, asset_id: UUID) -> None:
    _any_asset_permission(session, actor)
    asset = session.get(MediaAsset, asset_id, with_for_update=True)
    if asset is None:
        raise LookupError("Asset not found")
    require_admin_permission(session, actor, PERMISSION[asset.purpose])
    if asset.archived_at is not None:
        return
    if in_use(session, asset):
        raise AssetInUse("Asset is in use")
    asset.archived_at = session.scalar(select(func.clock_timestamp()))
    asset.archived_by_admin_id = actor.admin_id
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.ASSET_ARCHIVED,
        target_type=AuditTarget.MEDIA_ASSET,
        target_id=asset.id,
    )


def _locked(session: Session, actor: AuthenticatedAdmin, asset_id: UUID) -> MediaAsset:
    _any_asset_permission(session, actor)
    asset = session.get(MediaAsset, asset_id, with_for_update=True, populate_existing=True)
    if asset is None:
        raise LookupError("Asset not found")
    require_admin_permission(session, actor, PERMISSION[asset.purpose])
    return asset


def restore(session: Session, actor: AuthenticatedAdmin, asset_id: UUID) -> None:
    """Bring an archived asset back to the pickers (G9); its file was never removed."""
    asset = _locked(session, actor, asset_id)
    if asset.archived_at is None:
        return
    asset.archived_at = None
    asset.archived_by_admin_id = None
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.ASSET_RESTORED,
        target_type=AuditTarget.MEDIA_ASSET,
        target_id=asset.id,
    )


def rename(
    session: Session,
    actor: AuthenticatedAdmin,
    asset_id: UUID,
    *,
    label: str,
    expected_label: str,
) -> None:
    """Change an asset's admin label (G9); a stale screen (different current label) is refused."""
    label = label.strip()
    if not 1 <= len(label) <= 200:
        raise AssetRejected("asset_label_invalid")
    asset = _locked(session, actor, asset_id)
    if asset.label != expected_label:
        raise AssetRejected("stale")
    if asset.label == label:
        return
    asset.label = label
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.ASSET_UPDATED,
        target_type=AuditTarget.MEDIA_ASSET,
        target_id=asset.id,
    )


def readable(session: Session, actor: AuthenticatedAdmin, asset_id: UUID) -> MediaAsset:
    _any_asset_permission(session, actor)
    asset = session.get(MediaAsset, asset_id)
    if asset is None:
        raise LookupError("Asset not found")
    require_admin_permission(session, actor, PERMISSION[asset.purpose])
    return asset


def set_bank_icon(
    session: Session, actor: AuthenticatedAdmin, bank_id: UUID, asset_id: UUID | None
) -> None:
    """Link a verified bank-icon asset to a bank (or clear it); payment attempts snapshot it."""
    require_admin_permission(session, actor, PermissionCode.PAYMENTS_MANAGE)
    bank = session.get(Bank, bank_id, with_for_update=True)
    if bank is None:
        raise LookupError("Bank not found")
    file_id = None
    if asset_id is not None:
        asset = session.get(MediaAsset, asset_id)
        if asset is None or asset.purpose != "bank_icon" or asset.archived_at is not None:
            raise AssetRejected("asset_unavailable")
        file_id = asset.file_id
    bank.icon_asset_id = file_id
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.BANK_SAVED,
        target_type=AuditTarget.BANK,
        target_id=bank.id,
    )
