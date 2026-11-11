"""Owner-level backup management: status, policy, manual run, download, delete and verify.

There is deliberately no HTTP restore: restoring is an operator-assisted, staged workflow
(`python -m flexvpn.backup_cli`) that never replaces the live database or files in place.
"""

from collections.abc import Iterator
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn import backups
from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.admin_auth import AdminDatabase, CurrentAdmin
from flexvpn.admin_sessions import (
    AuthenticationRequired,
    current_admin_id,
    require_admin_permission,
)
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.models import BackupRun

router = APIRouter(prefix="/admin/backups", tags=["backups"])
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
    except backups.StaleBackupPolicy:
        raise HTTPException(409, "stale") from None
    except backups.BackupBusy:
        raise HTTPException(409, "busy") from None
    except backups.BackupError as error:
        raise HTTPException(409, error.code) from None
    except ValueError:
        raise HTTPException(409, "unavailable") from None


Database = Annotated[Session, Depends(_database, scope="function")]


class Status(BaseModel):
    policy: backups.BackupPolicyInput
    policy_revision: UUID | None
    policy_updated_at: datetime | None
    telegram_destination_configured: bool
    storage_ready: bool
    free_bytes: int | None
    max_archive_bytes: int
    unknown_entries: int | None
    last_success_at: datetime | None
    runs: list[backups.BackupRunView]
    generated_at: datetime


@router.get("", response_model=Status)
def status(request: Request, session: Database, actor: CurrentAdmin) -> Status:
    require_admin_permission(session, actor, PermissionCode.BACKUPS_READ)
    settings = request.app.state.settings
    row, policy = backups.current_policy(session)
    runs = list(
        session.scalars(
            select(BackupRun).order_by(BackupRun.started_at.desc(), BackupRun.id).limit(30)
        )
    )
    known = {
        name
        for name in session.scalars(
            select(BackupRun.archive_name).where(BackupRun.state == "succeeded")
        )
        if name
    }
    try:
        directory = backups.BackupDirectory(settings.backup_root)
        free: int | None = directory.free_bytes()
        # Anything else in the private root (orphans, interrupted staging) is surfaced, not deleted.
        unknown: int | None = directory.unknown_entries(known)
        ready = True
    except (OSError, backups.BackupError, ValueError):
        free, unknown, ready = None, None, False
    last = session.scalar(
        select(BackupRun.finished_at)
        .where(BackupRun.state.in_(("succeeded", "deleted")), BackupRun.archive_name.is_not(None))
        .order_by(BackupRun.finished_at.desc())
        .limit(1)
    )
    return Status(
        policy=policy,
        policy_revision=row.id if row else None,
        policy_updated_at=row.created_at if row else None,
        telegram_destination_configured=bool(
            settings.backup_telegram_bot_token and settings.backup_telegram_chat_id
        ),
        storage_ready=ready,
        free_bytes=free,
        max_archive_bytes=settings.backup_max_bytes,
        unknown_entries=unknown,
        last_success_at=last,
        runs=[backups.run_view(run) for run in runs],
        generated_at=backups._now(session),
    )


class PolicyInput(backups.BackupPolicyInput):
    model_config = ConfigDict(extra="forbid", frozen=True)
    expected_revision: UUID | None = None


class Reference(BaseModel):
    id: UUID


@router.post("/policy", response_model=Reference)
def save_policy(data: PolicyInput, key: Key, session: Database, actor: CurrentAdmin) -> Reference:
    values = backups.BackupPolicyInput.model_validate(
        data.model_dump(exclude={"expected_revision"})
    )
    return Reference(
        id=backups.publish_policy(
            session, actor, key=key, data=values, expected_revision=data.expected_revision
        )
    )


@router.post("", response_model=Reference)
def request_backup(key: Key, session: Database, actor: CurrentAdmin) -> Reference:
    return Reference(id=backups.request_backup(session, actor, key=key))


class DeleteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # The operator retypes the archive name: a specific confirmation, not click-to-destroy.
    confirm_name: str = Field(min_length=1, max_length=100)


@router.post("/{run_id}/delete", status_code=204)
def delete_backup(
    run_id: UUID, data: DeleteInput, request: Request, session: Database, actor: CurrentAdmin
) -> None:
    require_admin_permission(session, actor, PermissionCode.BACKUPS_MANAGE)
    run = session.get(BackupRun, run_id)
    # The shown (display) name or the stored one; both name exactly this archive.
    names = (run.archive_name, backups.display_archive_name(run.archive_name or "")) if run else ()
    if run is None or not run.archive_name or data.confirm_name not in names:
        raise HTTPException(409, "confirmation_mismatch")
    backups.delete_backup(session, actor, request.app.state.settings, run_id)


def _archive(session: Session, run_id: UUID) -> str:
    run = session.get(BackupRun, run_id)
    if run is None or run.state != "succeeded" or run.archive_name is None:
        raise LookupError("Backup not found")
    return run.archive_name


@router.get("/{run_id}/download")
def download(
    run_id: UUID, request: Request, session: Database, actor: CurrentAdmin
) -> StreamingResponse:
    require_admin_permission(session, actor, PermissionCode.BACKUPS_MANAGE)
    name = _archive(session, run_id)
    settings = request.app.state.settings
    file = backups.BackupDirectory(settings.backup_root).open_archive(name)
    size = file.seek(0, 2)
    file.seek(0)
    record_admin_action(
        session,
        actor_admin_id=current_admin_id(session, actor),
        action=AuditAction.BACKUP_DOWNLOADED,
        target_type=AuditTarget.BACKUP,
        target_id=run_id,
    )

    def body() -> Iterator[bytes]:
        with file:
            while chunk := file.read(backups.CHUNK):
                yield chunk

    return StreamingResponse(
        body(),
        media_type="application/zip",
        headers={
            "Content-Disposition": (f'attachment; filename="{backups.display_archive_name(name)}"'),
            "Content-Length": str(size),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


class VerificationView(BaseModel):
    archive_name: str
    valid: bool
    error_code: str | None
    entries: int | None
    total_bytes: int | None
    schema_head: str | None
    schema_relation: str | None
    dump_objects: int | None
    row_counts: dict[str, int]
    excluded: dict[str, int]
    created_at: str | None


@router.post("/{run_id}/verify", response_model=VerificationView)
def verify(
    run_id: UUID, request: Request, session: Database, actor: CurrentAdmin
) -> VerificationView:
    """Read-only dry run of an existing archive: structure, checksums, schema and dump."""
    require_admin_permission(session, actor, PermissionCode.BACKUPS_RESTORE)
    name = _archive(session, run_id)
    settings = request.app.state.settings
    try:
        with backups.BackupDirectory(settings.backup_root).open_archive(name) as file:
            result = backups.verify_archive(file, settings, max_bytes=settings.backup_max_bytes)
    except backups.BackupError as error:
        view = VerificationView(
            archive_name=backups.display_archive_name(name),
            valid=False,
            error_code=error.code,
            entries=None,
            total_bytes=None,
            schema_head=None,
            schema_relation=None,
            dump_objects=None,
            row_counts={},
            excluded={},
            created_at=None,
        )
    else:
        manifest = result.manifest
        view = VerificationView(
            archive_name=backups.display_archive_name(name),
            valid=True,
            error_code=None,
            entries=result.entries,
            total_bytes=result.total_bytes,
            schema_head=result.schema_head,
            schema_relation=result.schema_relation,
            dump_objects=result.dump_objects,
            row_counts={str(k): int(v) for k, v in dict(manifest.get("row_counts", {})).items()},
            excluded={str(k): int(v) for k, v in dict(manifest.get("excluded", {})).items()},
            created_at=str(manifest.get("created_at")),
        )
    record_admin_action(
        session,
        actor_admin_id=current_admin_id(session, actor),
        action=AuditAction.BACKUP_VERIFIED,
        target_type=AuditTarget.BACKUP,
        target_id=run_id,
    )
    return view
