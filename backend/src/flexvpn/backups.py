"""Restorable private ZIP backups: consistent PostgreSQL dump, private files and a manifest.

Safety model (docs/PHASE5B3_CHECKPOINT.md §Backups):
- One snapshot: a REPEATABLE READ transaction exports its snapshot to `pg_dump --snapshot`, and
  the manifest's row counts, ledger totals and file selection are read in that same snapshot.
- Archives are written to a private 0700 temporary directory, verified (per-entry SHA-256 and
  a streamed `pg_restore --list`), then hard-linked into place; nothing is overwritten.
- Retention removes only older *finalized* archives, and only after a new backup succeeded.
  Emergency (pre-restore) archives are never removed automatically.
- Restore is never in place: archives are verified and staged into a new database and a new
  files root, then an operator switches configuration (documented, reversible).
- No application-level ZIP encryption (owner decision); privacy comes from private storage,
  owner-only permissions and authorized no-store downloads. Credentials are never archived.
"""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, create_engine, func, select, text, update
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.models import BackupPolicy, BackupRun
from flexvpn.settings import Settings

FORMAT = "flexvpn-backup"
FORMAT_VERSION = 1
NAME = re.compile(r"^flexvpn-backup-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}\.zip$")
STORED_PREFIX = "flexvpn-"
FILE_ENTRY = re.compile(r"^files/[0-9a-f]{32}$")
FIXED_ENTRIES = frozenset({"manifest.json", "database.dump", "config/restore.json"})
LEASE = timedelta(hours=2)
RETRY_AFTER_FAILURE = timedelta(minutes=30)
MAX_ENTRIES = 200_000
CHUNK = 1024 * 1024
TELEGRAM_DOCUMENT_LIMIT = 49 * 1024 * 1024


# The same names Flex OS shows (apps/admin/lib/b3.ts RUN_TRIGGERS).
TRIGGER_LABELS = {
    "manual": "پشتیبان دستی",
    "scheduled": "پشتیبان زمان‌بندی‌شده",
    "emergency": "پشتیبان اضطراری (پیش از بازیابی)",
}


def delivery_caption(run: BackupRun, shown: str) -> str:
    """Persian label and Iran time of a delivered archive; the file name stays on its own line."""
    from flexvpn.telegram_bot.formatting import jalali

    at = run.finished_at or run.started_at
    when = f" — {jalali(at)} به وقت ایران" if at else ""
    return f"{TRIGGER_LABELS.get(run.trigger, 'پشتیبان')}{when}\n{shown}"


def display_archive_name(name: str) -> str:
    """Issue #93: the name people see (Telegram document, Admin download): the stored archive
    name without the technical product prefix. Stored names, files and checks are unchanged."""
    return name.removeprefix(STORED_PREFIX)


# Row counts recorded in the manifest and re-checked after an isolated restore.
COUNTED_TABLES = (
    "users",
    "telegram_identities",
    "admins",
    "service_orders",
    "order_settlements",
    "journal_entries",
    "journal_lines",
    "admin_audit_logs",
    "stored_files",
    "subscriptions",
    "refund_cases",
    "payment_receipts",
    "support_tickets",
    "promotional_grants",
)
REQUIRED_ENVIRONMENT = (
    "FLEXVPN_DATABASE_URL",
    "FLEXVPN_REDIS_URL",
    "FLEXVPN_PRIVATE_STORAGE_ROOT",
    "FLEXVPN_CONFIG_FILE (bot token; re-run the install wizard if lost)",
    "FLEXVPN_ADMIN_SESSION_ORIGINS",
)


class BackupError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class BackupBusy(ValueError):
    """Another backup is queued or running."""


class StaleBackupPolicy(ValueError):
    pass


# ------------------------------------------------------------------ policy


class BackupPolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: bool = Field(default=False, strict=True)
    interval_hours: int = Field(default=12, strict=True, ge=1, le=168)
    retention_count: int = Field(default=7, strict=True, ge=1, le=60)
    receipt_images: int = Field(default=25, strict=True, ge=0, le=200)
    include_support_attachments: bool = Field(default=True, strict=True)
    include_sms_raw: bool = Field(default=True, strict=True)
    telegram_delivery: bool = Field(default=False, strict=True)


def current_policy(session: Session) -> tuple[BackupPolicy | None, BackupPolicyInput]:
    row = session.scalar(
        select(BackupPolicy).order_by(BackupPolicy.created_at.desc(), BackupPolicy.id.desc())
    )
    return row, BackupPolicyInput.model_validate(row.settings) if row else BackupPolicyInput()


def _lock(session: Session) -> None:
    session.execute(select(func.pg_advisory_xact_lock(func.hashtext("flexvpn.backups"))))


def publish_policy(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    key: str,
    data: BackupPolicyInput,
    expected_revision: UUID | None,
) -> UUID:
    require_admin_permission(session, actor, PermissionCode.BACKUPS_MANAGE)

    def effect() -> Outcome:
        _lock(session)
        row, _ = current_policy(session)
        if (row.id if row else None) != expected_revision:
            raise StaleBackupPolicy("Backup policy changed")
        policy = BackupPolicy(settings=data.model_dump(mode="json"), actor_admin_id=actor.admin_id)
        session.add(policy)
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.BACKUP_CONFIGURED,
            target_type=AuditTarget.BACKUP,
            target_id=policy.id,
        )
        return Outcome("backup_policy", policy.id)

    return execute_once(
        session,
        scope=f"backup.policy.{actor.admin_id}",
        key=key,
        request={**data.model_dump(mode="json"), "expected": str(expected_revision)},
        effect=effect,
    ).result_id


# ------------------------------------------------------------------ private directory


class BackupDirectory:
    """openat-based access to the private backup root; no path from a caller is trusted."""

    def __init__(self, root: Path):
        from flexvpn.storage import validate_root

        self.root = validate_root(root)
        with self.fd():
            pass

    @contextmanager
    def fd(self) -> Iterator[int]:
        fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
        try:
            for part in self.root.parts[1:]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise BackupError("backup_root_unsafe")
            yield fd
        finally:
            os.close(fd)

    def open_archive(self, name: str) -> IO[bytes]:
        if NAME.fullmatch(name) is None:
            raise LookupError("Backup archive not found")
        with self.fd() as directory:
            try:
                handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
            except FileNotFoundError:
                raise LookupError("Backup archive not found") from None
            info = os.fstat(handle)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o077:
                os.close(handle)
                raise BackupError("archive_unsafe")
            return os.fdopen(handle, "rb")

    def remove_archive(self, name: str) -> None:
        if NAME.fullmatch(name) is None:
            raise ValueError("Invalid archive name")
        with self.fd() as directory:
            try:
                os.unlink(name, dir_fd=directory)
            except FileNotFoundError:
                pass
            os.fsync(directory)

    def free_bytes(self) -> int:
        return shutil.disk_usage(self.root).free

    def unknown_entries(self, known: set[str]) -> int:
        with self.fd() as directory:
            return sum(1 for name in os.listdir(directory) if name not in known)


# ------------------------------------------------------------------ database tools


def _tool(settings: Settings, name: str) -> str:
    return str(settings.pg_bin_dir / name) if settings.pg_bin_dir else name


def _pg_environment(database_url: str) -> dict[str, str]:
    """libpq environment: the password never appears on a command line or in the manifest."""
    url = make_url(database_url)
    environment = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PGCONNECT_TIMEOUT": "10",
        "PGAPPNAME": "flexvpn-backup",
    }
    for variable, value in (
        ("PGHOST", url.host),
        ("PGPORT", str(url.port) if url.port else None),
        ("PGUSER", url.username),
        ("PGPASSWORD", url.password),
        ("PGDATABASE", url.database),
    ):
        if value:
            environment[variable] = str(value)
    return environment


def _sqlalchemy_url(engine: Engine) -> str:
    return engine.url.render_as_string(hide_password=False)


# ------------------------------------------------------------------ archive creation


@dataclass
class Selection:
    files: list[tuple[str, str, int, str]]  # (storage_key, sha256, bytes, class)
    excluded: dict[str, int]
    unavailable: list[str]
    counts: dict[str, int]
    ledger: dict[str, int]
    schema_head: str
    server_version: str


FILE_CLASSES = """
WITH receipts AS (
    SELECT file_id FROM payment_receipts ORDER BY created_at DESC, id DESC LIMIT :receipts
)
SELECT f.id, f.storage_key, f.checksum_sha256, f.byte_size, f.status,
    CASE
        WHEN EXISTS (SELECT 1 FROM payment_receipts r WHERE r.file_id = f.id) THEN
            CASE WHEN f.id IN (SELECT file_id FROM receipts) THEN 'receipt' ELSE 'receipt_old' END
        WHEN EXISTS (SELECT 1 FROM support_ticket_messages m WHERE m.attachment_id = f.id)
            THEN 'support_attachment'
        WHEN EXISTS (SELECT 1 FROM sms_events e WHERE e.raw_file_id = f.id) THEN 'sms_raw'
        ELSE 'essential'
    END AS class
FROM stored_files f
ORDER BY f.created_at, f.id
"""


def _select(connection: Connection, policy: BackupPolicyInput) -> Selection:
    files: list[tuple[str, str, int, str]] = []
    excluded: dict[str, int] = {}
    unavailable: list[str] = []
    for _, key, checksum, size, status, kind in connection.execute(
        text(FILE_CLASSES), {"receipts": policy.receipt_images}
    ):
        reason = None
        if status != "stored":
            reason = "deleted_file"
        elif kind == "receipt_old":
            reason = "receipt_beyond_limit"
        elif kind == "support_attachment" and not policy.include_support_attachments:
            reason = "support_attachment_disabled"
        elif kind == "sms_raw" and not policy.include_sms_raw:
            reason = "sms_raw_disabled"
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
        else:
            files.append((key, checksum, int(size), kind))
    counts = {
        table: int(connection.scalar(text(f"SELECT count(*) FROM {table}")) or 0)
        for table in COUNTED_TABLES
    }
    debit, credit = connection.execute(
        text(
            "SELECT coalesce(sum(l.amount_rials) FILTER (WHERE l.side = 'debit'), 0), "
            "coalesce(sum(l.amount_rials) FILTER (WHERE l.side = 'credit'), 0) "
            "FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
            "WHERE e.status = 'posted'"
        )
    ).one()
    return Selection(
        files=files,
        excluded=excluded,
        unavailable=unavailable,
        counts=counts,
        ledger={"posted_debit_rials": int(debit), "posted_credit_rials": int(credit)},
        schema_head=str(connection.scalar(text("SELECT version_num FROM alembic_version"))),
        server_version=str(connection.scalar(text("SHOW server_version"))),
    )


def _hash_copy(source: IO[bytes], target: IO[bytes], limit: int) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    while chunk := source.read(CHUNK):
        size += len(chunk)
        if size > limit:
            raise BackupError("archive_too_large")
        digest.update(chunk)
        target.write(chunk)
    return digest.hexdigest(), size


@dataclass
class Created:
    archive_name: str
    byte_size: int
    checksum_sha256: str
    manifest: dict[str, object]


def _restore_notes(selection: Selection) -> dict[str, object]:
    return {
        "schema_head": selection.schema_head,
        "postgres_server_version": selection.server_version,
        "required_environment": list(REQUIRED_ENVIRONMENT),
        "secrets_excluded": [
            "database password",
            "Telegram bot token (bootstrap configuration)",
            "dedicated Telegram backup bot token",
        ],
        "limitations": [
            "Receipt images beyond the configured recent count are not included; their "
            "database records, checksums and financial history are retained.",
            "Excluded or deleted private files are listed by class in manifest.excluded.",
        ],
    }


def build_archive(
    engine: Engine, settings: Settings, policy: BackupPolicyInput, *, trigger: str
) -> Created:
    """Create, verify and publish one archive. Raises BackupError; never deletes others."""
    from flexvpn.storage import LocalPrivateStorage

    directory = BackupDirectory(settings.backup_root)
    storage = LocalPrivateStorage(settings.private_storage_root)
    staging = f".incomplete-{uuid4().hex}"
    with directory.fd() as root:
        os.mkdir(staging, 0o700, dir_fd=root)
    try:
        with directory.fd() as root:
            work = os.open(staging, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
        try:
            return _build(engine, settings, policy, trigger, directory, storage, staging, work)
        finally:
            os.close(work)
    finally:
        _remove_staging(directory, staging)


def _remove_staging(directory: BackupDirectory, staging: str) -> None:
    with directory.fd() as root:
        try:
            work = os.open(staging, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
        except FileNotFoundError:
            return
        try:
            for name in os.listdir(work):
                os.unlink(name, dir_fd=work)
        finally:
            os.close(work)
        os.rmdir(staging, dir_fd=root)


def _open_new(work: int, name: str) -> IO[bytes]:
    handle = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=work)
    return os.fdopen(handle, "w+b")


def _build(
    engine: Engine,
    settings: Settings,
    policy: BackupPolicyInput,
    trigger: str,
    directory: BackupDirectory,
    storage: Any,
    staging: str,
    work: int,
) -> Created:
    limit = settings.backup_max_bytes
    environment = _pg_environment(_sqlalchemy_url(engine))
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            snapshot = connection.scalar(text("SELECT pg_export_snapshot()"))
            selection = _select(connection, policy)
            estimate = int(
                connection.scalar(text("SELECT pg_database_size(current_database())")) or 0
            ) + sum(size for _, _, size, _ in selection.files)
            if directory.free_bytes() < 2 * estimate + 64 * 1024 * 1024:
                raise BackupError("insufficient_space")
            with _open_new(work, "database.dump") as dump:
                try:
                    completed = subprocess.run(
                        [
                            _tool(settings, "pg_dump"),
                            "--format=custom",
                            "--no-owner",
                            "--no-privileges",
                            f"--snapshot={snapshot}",
                        ],
                        stdout=dump,
                        stderr=subprocess.PIPE,
                        env=environment,
                        timeout=3600,
                        check=False,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    raise BackupError("dump_unavailable") from None
                if completed.returncode != 0:
                    raise BackupError("dump_failed")
                dump.flush()
                os.fsync(dump.fileno())
    timestamp = datetime.now(UTC)
    entries: list[dict[str, object]] = []
    part = "archive.zip.part"
    with _open_new(work, part) as target:
        with zipfile.ZipFile(target, "w", allowZip64=True) as archive:
            with (
                os.fdopen(
                    os.open("database.dump", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=work), "rb"
                ) as dump,
                archive.open(_info("database.dump", timestamp), "w") as out,
            ):
                checksum, size = _hash_copy(dump, out, limit)
            entries.append(
                {"path": "database.dump", "sha256": checksum, "bytes": size, "class": "database"}
            )
            for key, expected, expected_size, kind in selection.files:
                try:
                    source = storage.open(key)
                except (FileNotFoundError, ValueError):
                    selection.unavailable.append(key)
                    continue
                with source, archive.open(_info(f"files/{key}", timestamp), "w") as out:
                    checksum, size = _hash_copy(source, out, limit)
                if checksum != expected or size != expected_size:
                    raise BackupError("private_file_corrupt")
                entries.append(
                    {"path": f"files/{key}", "sha256": checksum, "bytes": size, "class": kind}
                )
            notes = json.dumps(_restore_notes(selection), ensure_ascii=False, indent=2).encode()
            archive.writestr(_info("config/restore.json", timestamp), notes)
            entries.append(
                {
                    "path": "config/restore.json",
                    "sha256": hashlib.sha256(notes).hexdigest(),
                    "bytes": len(notes),
                    "class": "configuration",
                }
            )
            manifest: dict[str, object] = {
                "format": FORMAT,
                "format_version": FORMAT_VERSION,
                "created_at": timestamp.isoformat(),
                "trigger": trigger,
                "schema_head": selection.schema_head,
                "postgres_server_version": selection.server_version,
                "policy": policy.model_dump(mode="json"),
                "row_counts": selection.counts,
                "ledger": selection.ledger,
                "entries": entries,
                "excluded": selection.excluded,
                "unavailable_files": len(selection.unavailable),
            }
            archive.writestr(
                _info("manifest.json", timestamp),
                json.dumps(manifest, ensure_ascii=False, indent=2).encode(),
            )
        target.flush()
        os.fsync(target.fileno())
    with os.fdopen(os.open(part, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=work), "rb") as built:
        size = os.fstat(built.fileno()).st_size
        if size > limit:
            raise BackupError("archive_too_large")
        verify_archive(built, settings, max_bytes=limit)
        built.seek(0)
        digest = hashlib.sha256()
        while chunk := built.read(CHUNK):
            digest.update(chunk)
    name = f"flexvpn-backup-{timestamp.strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}.zip"
    with directory.fd() as root:
        # Hard-link publication is atomic and refuses to overwrite an existing archive.
        os.link(part, name, src_dir_fd=work, dst_dir_fd=root, follow_symlinks=False)
        os.fsync(root)
    summary = {k: v for k, v in manifest.items() if k != "entries"}
    summary["entry_count"] = len(entries)
    summary["file_count"] = len(entries) - 2
    return Created(name, size, digest.hexdigest(), summary)


def _zip_time(at: datetime) -> tuple[int, int, int, int, int, int]:
    return (at.year, at.month, at.day, at.hour, at.minute, at.second)


def _info(name: str, at: datetime) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, _zip_time(at))
    info.compress_type = zipfile.ZIP_DEFLATED if name.endswith(".json") else zipfile.ZIP_STORED
    info.external_attr = (stat.S_IFREG | 0o600) << 16
    return info


# ------------------------------------------------------------------ verification


@dataclass
class Verification:
    manifest: dict[str, Any]
    entries: int
    total_bytes: int
    schema_head: str
    schema_relation: Literal["current", "older"]
    dump_objects: int
    warnings: list[str] = field(default_factory=list)


def known_revisions() -> tuple[list[str], str]:
    """(all revisions oldest→newest, head) from this build's migration scripts."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config()
    config.set_main_option("script_location", "flexvpn:migrations")
    script = ScriptDirectory.from_config(config)
    head = script.get_current_head()
    assert head is not None
    revisions = [r.revision for r in reversed(list(script.walk_revisions()))]
    return revisions, head


def _entry_type_safe(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
    # Unix type bits may be absent (other zip tools); symlinks, devices and dirs are refused.
    return not info.is_dir() and stat.S_IFMT(mode) in (0, stat.S_IFREG)


def verify_archive(source: IO[bytes], settings: Settings, *, max_bytes: int) -> Verification:
    """Reject tampered, incomplete, unsafe or foreign archives before any restore step."""
    try:
        archive = zipfile.ZipFile(source)
    except (zipfile.BadZipFile, OSError):
        raise BackupError("archive_invalid") from None
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ENTRIES:
            raise BackupError("archive_too_many_entries")
        names = [info.filename for info in infos]
        if len(set(names)) != len(names):
            raise BackupError("archive_duplicate_entry")
        for info in infos:
            # ZIP-slip, absolute paths, directories and symlinks are refused by name and type.
            if (
                info.filename not in FIXED_ENTRIES and FILE_ENTRY.fullmatch(info.filename) is None
            ) or not _entry_type_safe(info):
                raise BackupError("archive_unsafe_entry")
        if not FIXED_ENTRIES <= set(names):
            raise BackupError("archive_incomplete")
        manifest = _read_json(archive, "manifest.json", 32 * 1024 * 1024)
        if manifest.get("format") != FORMAT or manifest.get("format_version") != FORMAT_VERSION:
            raise BackupError("archive_foreign")
        listed = manifest.get("entries")
        if not isinstance(listed, list):
            raise BackupError("archive_manifest_invalid")
        expected: dict[str, tuple[str, int]] = {}
        for entry in listed:
            if not isinstance(entry, dict):
                raise BackupError("archive_manifest_invalid")
            path, checksum, size = entry.get("path"), entry.get("sha256"), entry.get("bytes")
            if (
                not isinstance(path, str)
                or not isinstance(checksum, str)
                or re.fullmatch(r"[0-9a-f]{64}", checksum) is None
                or type(size) is not int
                or size < 0
            ):
                raise BackupError("archive_manifest_invalid")
            expected[path] = (checksum, size)
        if set(expected) != set(names) - {"manifest.json"}:
            raise BackupError("archive_manifest_mismatch")
        revisions, head = known_revisions()
        schema_head = manifest.get("schema_head")
        if schema_head not in revisions:
            raise BackupError("archive_schema_unknown")
        if sum(size for _, size in expected.values()) > max_bytes:
            raise BackupError("archive_too_large")
        total = 0
        dump_objects = 0
        for path, (checksum, size) in expected.items():
            # Hash the actual decompressed bytes with a hard bound; ZIP headers are not trusted.
            digest = hashlib.sha256()
            with archive.open(path) as member:
                if path == "database.dump":
                    dump_objects = _list_dump(member, settings, digest, size)
                else:
                    _bounded_digest(member, digest, size)
            if digest.hexdigest() != checksum:
                raise BackupError("archive_checksum_mismatch")
            total += size
        return Verification(
            manifest=manifest,
            entries=len(expected),
            total_bytes=total,
            schema_head=str(schema_head),
            schema_relation="current" if schema_head == head else "older",
            dump_objects=dump_objects,
        )


def _read_json(archive: zipfile.ZipFile, name: str, limit: int) -> dict[str, Any]:
    with archive.open(name) as member:
        content = member.read(limit + 1)
    if len(content) > limit:
        raise BackupError("archive_manifest_invalid")
    try:
        value = json.loads(content)
    except ValueError:
        raise BackupError("archive_manifest_invalid") from None
    if not isinstance(value, dict):
        raise BackupError("archive_manifest_invalid")
    return value


def _bounded_digest(member: IO[bytes], digest: Any, size: int) -> None:
    seen = 0
    while chunk := member.read(CHUNK):
        seen += len(chunk)
        if seen > size:
            raise BackupError("archive_size_mismatch")
        digest.update(chunk)
    if seen != size:
        raise BackupError("archive_size_mismatch")


def _drain(stream: IO[bytes], into: list[bytes]) -> None:
    into.append(stream.read())


def _list_dump(member: IO[bytes], settings: Settings, digest: Any, size: int) -> int:
    """Stream the dump through `pg_restore --list` while hashing it (no disk extraction)."""
    try:
        process = subprocess.Popen(
            [_tool(settings, "pg_restore"), "--list"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        )
    except OSError:
        raise BackupError("restore_tool_unavailable") from None
    assert process.stdin is not None and process.stdout is not None
    import threading

    listing: list[bytes] = []
    reader = threading.Thread(target=_drain, args=(process.stdout, listing))
    reader.start()
    seen, piping = 0, True
    try:
        while chunk := member.read(CHUNK):
            seen += len(chunk)
            if seen > size:
                raise BackupError("archive_size_mismatch")
            digest.update(chunk)
            # pg_restore --list stops after the table of contents; keep hashing the rest.
            if piping:
                try:
                    process.stdin.write(chunk)
                except BrokenPipeError:
                    piping = False
    finally:
        try:
            process.stdin.close()
        except BrokenPipeError:
            pass
        reader.join(timeout=600)
        code = process.wait(timeout=600)
    if seen != size:
        raise BackupError("archive_size_mismatch")
    if code != 0:
        raise BackupError("archive_dump_invalid")
    return sum(
        1 for line in b"".join(listing).splitlines() if line.strip() and not line.startswith(b";")
    )


# ------------------------------------------------------------------ isolated restore


@dataclass
class RestoreReport:
    database: str
    files_root: str
    schema_head: str
    row_counts_match: bool
    ledger_balanced: bool
    ledger_matches: bool
    files_restored: int
    files_verified: int
    mismatches: list[str]


def restore_isolated(
    source: IO[bytes],
    settings: Settings,
    *,
    target_database_url: str,
    files_root: Path,
    max_bytes: int,
) -> RestoreReport:
    """Restore into a NEW empty database and an empty private files root, then prove integrity.

    The target database must already exist and be empty; the live database is never touched.
    """
    verification = verify_archive(source, settings, max_bytes=max_bytes)
    manifest = verification.manifest
    target = create_engine(target_database_url)
    try:
        with target.connect() as connection:
            existing = connection.scalar(
                text(
                    "SELECT count(*) FROM pg_tables WHERE schemaname NOT IN "
                    "('pg_catalog','information_schema')"
                )
            )
        if existing:
            raise BackupError("restore_target_not_empty")
        source.seek(0)
        with zipfile.ZipFile(source) as archive:
            with archive.open("database.dump") as dump:
                _pg_restore(dump, settings, target_database_url)
            restored = _restore_files(archive, manifest, files_root)
        with target.connect() as connection:
            mismatches = []
            head = connection.scalar(text("SELECT version_num FROM alembic_version"))
            if head != manifest["schema_head"]:
                mismatches.append("schema_head")
            for table, count in dict(manifest["row_counts"]).items():
                if table not in COUNTED_TABLES:
                    raise BackupError("archive_manifest_invalid")
                actual = connection.scalar(text(f"SELECT count(*) FROM {table}"))
                if actual != count:
                    mismatches.append(f"rows:{table}")
            debit, credit = connection.execute(
                text(
                    "SELECT coalesce(sum(l.amount_rials) FILTER (WHERE l.side = 'debit'), 0), "
                    "coalesce(sum(l.amount_rials) FILTER (WHERE l.side = 'credit'), 0) "
                    "FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
                    "WHERE e.status = 'posted'"
                )
            ).one()
            ledger = dict(manifest["ledger"])
            ledger_matches = (int(debit), int(credit)) == (
                ledger["posted_debit_rials"],
                ledger["posted_credit_rials"],
            )
            verified = 0
            for key, checksum in restored:
                row = connection.execute(
                    text("SELECT checksum_sha256 FROM stored_files WHERE storage_key = :key"),
                    {"key": key},
                ).one_or_none()
                if row is None or row[0] != checksum:
                    mismatches.append(f"file:{key[:8]}")
                else:
                    verified += 1
        return RestoreReport(
            database=str(make_url(target_database_url).database),
            files_root=str(files_root),
            schema_head=str(head),
            row_counts_match=not any(item.startswith("rows:") for item in mismatches),
            ledger_balanced=int(debit) == int(credit),
            ledger_matches=ledger_matches,
            files_restored=len(restored),
            files_verified=verified,
            mismatches=mismatches,
        )
    finally:
        target.dispose()


def _pg_restore(dump: IO[bytes], settings: Settings, database_url: str) -> None:
    try:
        process = subprocess.Popen(
            [
                _tool(settings, "pg_restore"),
                "--no-owner",
                "--no-privileges",
                "--exit-on-error",
                "--single-transaction",
                "--dbname",
                str(make_url(database_url).database),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=_pg_environment(database_url),
        )
    except OSError:
        raise BackupError("restore_tool_unavailable") from None
    assert process.stdin is not None
    try:
        while chunk := dump.read(CHUNK):
            process.stdin.write(chunk)
    except BrokenPipeError:
        pass
    finally:
        try:
            process.stdin.close()
        except BrokenPipeError:
            pass
    if process.wait(timeout=3600) != 0:
        raise BackupError("restore_failed")


def _restore_files(
    archive: zipfile.ZipFile, manifest: dict[str, Any], files_root: Path
) -> list[tuple[str, str]]:
    from flexvpn.storage import validate_root

    root = validate_root(files_root)
    info = os.lstat(root)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise BackupError("restore_files_root_unsafe")
    if os.listdir(root):
        raise BackupError("restore_files_root_not_empty")
    restored = []
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for entry in manifest["entries"]:
            path = entry["path"]
            if FILE_ENTRY.fullmatch(path) is None:
                continue
            key = path.removeprefix("files/")
            handle = os.open(
                key, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory
            )
            with os.fdopen(handle, "wb") as target, archive.open(path) as member:
                checksum, _ = _hash_copy(member, target, int(entry["bytes"]))
                target.flush()
                os.fsync(target.fileno())
            if checksum != entry["sha256"]:
                raise BackupError("archive_checksum_mismatch")
            restored.append((key, checksum))
        os.fsync(directory)
    finally:
        os.close(directory)
    return restored


# ------------------------------------------------------------------ runs and scheduling


def request_backup(session: Session, actor: AuthenticatedAdmin, *, key: str) -> UUID:
    require_admin_permission(session, actor, PermissionCode.BACKUPS_MANAGE)

    def effect() -> Outcome:
        _lock(session)
        busy = session.scalar(
            select(BackupRun.id).where(BackupRun.state.in_(("queued", "running")))
        )
        if busy is not None:
            raise BackupBusy("A backup is already queued or running")
        policy, _ = current_policy(session)
        run = BackupRun(
            trigger="manual",
            state="queued",
            requested_by_admin_id=actor.admin_id,
            policy_id=policy.id if policy else None,
        )
        session.add(run)
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.BACKUP_CREATED,
            target_type=AuditTarget.BACKUP,
            target_id=run.id,
        )
        return Outcome("backup_run", run.id)

    return execute_once(
        session, scope=f"backup.request.{actor.admin_id}", key=key, request={}, effect=effect
    ).result_id


def _now(session: Session) -> datetime:
    value = session.scalar(select(func.clock_timestamp()))
    assert isinstance(value, datetime)
    return value


def claim(engine: Engine, *, emergency: bool = False) -> UUID | None:
    """Reconcile interrupted runs, then claim the queued or due scheduled run (one at a time)."""
    with Session(engine) as session, session.begin():
        _lock(session)
        at = _now(session)
        session.execute(
            update(BackupRun)
            .where(BackupRun.state == "running", BackupRun.lease_until < at)
            .values(state="failed", finished_at=at, error_code="interrupted")
        )
        if session.scalar(select(BackupRun.id).where(BackupRun.state == "running")):
            return None
        policy_row, policy = current_policy(session)
        if emergency:
            if session.scalar(select(BackupRun.id).where(BackupRun.state == "queued")):
                return None
            run = BackupRun(trigger="emergency", policy_id=policy_row.id if policy_row else None)
            session.add(run)
        else:
            queued = session.scalar(
                select(BackupRun)
                .where(BackupRun.state == "queued")
                .order_by(BackupRun.started_at, BackupRun.id)
                .limit(1)
            )
            if queued is not None:
                run = queued
            else:
                if not policy.enabled:
                    return None
                last = session.execute(
                    select(BackupRun.state, BackupRun.started_at)
                    .where(BackupRun.trigger == "scheduled")
                    .order_by(BackupRun.started_at.desc())
                    .limit(1)
                ).one_or_none()
                if last is not None:
                    state, started = last
                    wait = (
                        min(timedelta(hours=policy.interval_hours), RETRY_AFTER_FAILURE)
                        if state == "failed"
                        else timedelta(hours=policy.interval_hours)
                    )
                    if started + wait > at:
                        return None
                run = BackupRun(
                    trigger="scheduled", policy_id=policy_row.id if policy_row else None
                )
                session.add(run)
        run.state, run.started_at, run.lease_until = "running", at, at + LEASE
        session.flush()
        return run.id


def execute(engine: Engine, settings: Settings, run_id: UUID) -> BackupRun:
    with Session(engine) as session:
        run = session.get(BackupRun, run_id)
        assert run is not None and run.state == "running"
        policy_row = session.get(BackupPolicy, run.policy_id) if run.policy_id else None
        policy = (
            BackupPolicyInput.model_validate(policy_row.settings)
            if policy_row
            else BackupPolicyInput()
        )
        trigger = run.trigger
    try:
        created = build_archive(engine, settings, policy, trigger=trigger)
    except BackupError as error:
        code = error.code
        created = None
    except Exception:
        code, created = "unexpected_error", None
    with Session(engine, expire_on_commit=False) as session, session.begin():
        run = session.get(BackupRun, run_id, with_for_update=True)
        assert run is not None
        at = _now(session)
        if created is None:
            run.state, run.finished_at, run.error_code = "failed", at, code
            return run
        run.state, run.finished_at = "succeeded", at
        run.archive_name, run.byte_size = created.archive_name, created.byte_size
        run.checksum_sha256, run.manifest = created.checksum_sha256, created.manifest
        configured = settings.backup_telegram_bot_token and settings.backup_telegram_chat_id
        run.delivery_state = (
            "pending" if configured and policy.telegram_delivery else ("not_configured")
        )
        session.flush()
        _retention(session, settings, policy, keep=run.id)
        return run


def _retention(
    session: Session, settings: Settings, policy: BackupPolicyInput, *, keep: UUID
) -> None:
    """Remove only finalized, non-emergency archives beyond the retention count. An archive
    held by history retention (Issue #102, `retention_hold`) is neither removed nor counted."""
    _lock(session)
    rows = list(
        session.scalars(
            select(BackupRun)
            .where(
                BackupRun.state == "succeeded",
                BackupRun.trigger != "emergency",
                BackupRun.retention_hold.is_(False),
            )
            .order_by(BackupRun.finished_at.desc(), BackupRun.id.desc())
            .with_for_update()
        )
    )
    directory = BackupDirectory(settings.backup_root)
    at = _now(session)
    for run in rows[policy.retention_count :]:
        if run.id == keep or run.archive_name is None:
            continue
        directory.remove_archive(run.archive_name)
        run.state, run.deleted_at = "deleted", at


def delete_backup(
    session: Session, actor: AuthenticatedAdmin, settings: Settings, run_id: UUID
) -> None:
    require_admin_permission(session, actor, PermissionCode.BACKUPS_MANAGE)
    _lock(session)
    run = session.get(BackupRun, run_id, with_for_update=True)
    if run is None or run.state != "succeeded" or run.archive_name is None:
        raise LookupError("Backup not found")
    newest = session.scalar(
        select(BackupRun.id)
        .where(BackupRun.state == "succeeded")
        .order_by(BackupRun.finished_at.desc(), BackupRun.id.desc())
        .limit(1)
    )
    if newest == run.id:
        raise BackupBusy("The newest valid backup cannot be deleted")
    BackupDirectory(settings.backup_root).remove_archive(run.archive_name)
    run.state, run.deleted_at = "deleted", _now(session)
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.BACKUP_DELETED,
        target_type=AuditTarget.BACKUP,
        target_id=run.id,
    )


Sender = Callable[[IO[bytes], str, str], None]


def deliver_pending(engine: Engine, settings: Settings, sender: Sender | None) -> int:
    """Send finished archives to the optional dedicated Telegram destination (at-least-once)."""
    with Session(engine) as session:
        pending = list(
            session.scalars(
                select(BackupRun)
                .where(
                    BackupRun.state == "succeeded",
                    BackupRun.delivery_state == "pending",
                    BackupRun.delivery_attempts < 3,
                )
                .order_by(BackupRun.finished_at)
                .limit(3)
            )
        )
        session.expunge_all()
    sent = 0
    for run in pending:
        state, error = "failed", None
        if sender is None:
            error = "not_configured"
        elif (run.byte_size or 0) > TELEGRAM_DOCUMENT_LIMIT:
            error = "too_large"
        else:
            try:
                assert run.archive_name is not None
                with BackupDirectory(settings.backup_root).open_archive(run.archive_name) as file:
                    shown = display_archive_name(run.archive_name)
                    sender(file, shown, delivery_caption(run, shown))
                state = "sent"
                sent += 1
            except Exception:
                error = "send_failed"
        with Session(engine) as session, session.begin():
            row = session.get(BackupRun, run.id, with_for_update=True)
            assert row is not None
            row.delivery_attempts += 1
            if state == "sent":
                row.delivery_state, row.delivered_at = "sent", _now(session)
            elif error in ("too_large", "not_configured") or row.delivery_attempts >= 3:
                row.delivery_state = "failed"
                row.error_code = f"delivery_{error}"
    return sent


def telegram_sender(settings: Settings) -> Sender | None:
    token, chat = settings.backup_telegram_bot_token, settings.backup_telegram_chat_id
    if token is None or chat is None:
        return None

    def send(file: IO[bytes], filename: str, caption: str) -> None:
        import asyncio

        from aiogram import Bot
        from aiogram.types import BufferedInputFile

        async def run() -> None:
            bot = Bot(token=token.get_secret_value())
            try:
                await bot.send_document(
                    chat, BufferedInputFile(file.read(), filename=filename), caption=caption
                )
            finally:
                await bot.session.close()

        asyncio.run(run())

    return send


def process(engine: Engine, settings: Settings, sender: Sender | None = None) -> UUID | None:
    """Worker entry: run at most one backup per call, then attempt pending deliveries."""
    run_id = claim(engine)
    if run_id is not None:
        execute(engine, settings, run_id)
    deliver_pending(engine, settings, sender)
    return run_id


def run_emergency(engine: Engine, settings: Settings) -> BackupRun:
    run_id = claim(engine, emergency=True)
    if run_id is None:
        raise BackupBusy("Another backup is queued or running")
    run = execute(engine, settings, run_id)
    if run.state != "succeeded":
        raise BackupError(run.error_code or "emergency_backup_failed")
    return run


# ------------------------------------------------------------------ status view


class BackupRunView(BaseModel):
    id: UUID
    trigger: str
    state: str
    started_at: datetime
    finished_at: datetime | None
    archive_name: str | None
    byte_size: int | None
    checksum_sha256: str | None
    error_code: str | None
    delivery_state: str
    file_count: int | None
    excluded: dict[str, int]
    schema_head: str | None


def run_view(run: BackupRun) -> BackupRunView:
    manifest = run.manifest or {}
    excluded = manifest.get("excluded")
    file_count = manifest.get("file_count")
    head = manifest.get("schema_head")
    return BackupRunView(
        id=run.id,
        trigger=run.trigger,
        state=run.state,
        started_at=run.started_at,
        finished_at=run.finished_at,
        # Display name (Issue #93); the stored name stays internal to the server.
        archive_name=display_archive_name(run.archive_name) if run.archive_name else None,
        byte_size=run.byte_size,
        checksum_sha256=run.checksum_sha256,
        error_code=run.error_code,
        delivery_state=run.delivery_state,
        file_count=file_count if isinstance(file_count, int) else None,
        excluded={str(k): int(v) for k, v in excluded.items()}
        if isinstance(excluded, dict)
        else {},
        schema_head=head if isinstance(head, str) else None,
    )
