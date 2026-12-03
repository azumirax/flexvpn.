"""Instance snapshots (database + private files + settings) and guarded restore."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tarfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from flexvpn_ops import OPS_VERSION, config, docker, health, manifest, system
from flexvpn_ops.docker import Compose
from flexvpn_ops.manifest import Instance
from flexvpn_ops.system import CommandError, Runner
from flexvpn_ops.ui import UI

FORMAT = 1
# Fixed by the first-install wizard; a restore from another instance (server migration) brings
# the old instance's bot configuration, so the manifest must describe the same identity.
IDENTITY_KEYS = (
    "admin_host",
    "payment_host",
    "admin_origin",
    "payment_origin",
    "owner_telegram_id",
    "owner_username",
    "bot_id",
    "bot_username",
)
BACKUP_ID = re.compile(r"^\d{8}T\d{6}Z-(manual|pre-update|pre-restore|imported)$")
FILE_VOLUMES = ("configuration", "private-files")
KINDS = ("manual", "pre-update", "pre-restore", "imported")


class BackupError(RuntimeError):
    pass


@dataclass
class Snapshot:
    path: Path
    meta: dict[str, Any]

    @property
    def id(self) -> str:
        return self.path.name

    @property
    def kind(self) -> str:
        return str(self.meta.get("kind", "?"))

    @property
    def created_at(self) -> str:
        return str(self.meta.get("created_at", "?"))

    @property
    def size(self) -> int:
        return sum(int(entry["bytes"]) for entry in self.meta.get("files", {}).values())


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def db_image(compose: Compose) -> str:
    image = compose.config_json()["services"]["db"]["image"]
    if not isinstance(image, str) or not image:
        raise BackupError("Cannot determine the database image")
    return image


def _volume(instance: Instance, name: str) -> str:
    return f"{instance.project}_{name}"


def _check_volume_owned(instance: Instance, runner: Runner, volume: str) -> None:
    labels = docker.labels_of(runner, "volume", volume)
    if labels is None:
        raise BackupError(f"Volume {volume} does not exist")
    if labels.get("io.flexvpn.instance-id") != instance.instance_id:
        raise BackupError(f"Volume {volume} does not belong to this instance")


def snapshots(instance: Instance) -> list[Snapshot]:
    found = []
    if not instance.backup_dir.is_dir():
        return found
    for path in sorted(instance.backup_dir.iterdir()):
        if not BACKUP_ID.fullmatch(path.name) or path.is_symlink() or not path.is_dir():
            continue
        try:
            meta = json.loads((path / "metadata.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        found.append(Snapshot(path, meta))
    return found


def find(instance: Instance, backup_id: str) -> Snapshot:
    for snapshot in snapshots(instance):
        if snapshot.id == backup_id:
            return snapshot
    raise BackupError(f"No backup '{backup_id}' in {instance.backup_dir}. List them with `flexvpn backup list`.")


def create(
    instance: Instance,
    compose: Compose,
    runner: Runner,
    ui: UI,
    *,
    kind: str = "manual",
    writers_stopped: bool = False,
    source: dict[str, str] | None = None,
) -> Snapshot:
    """source: the version whose data this is when the checkout already moved on (an update
    switches the code to the target before stopping the old version and taking its backup)."""
    if kind not in KINDS:
        raise BackupError("Unknown backup kind")
    states = compose.service_states()
    if states.get("db", {}).get("state") != "running":
        raise BackupError("The database container is not running; start it with `sudo flexvpn start db`.")
    size = int(compose.db_scalar("SELECT pg_database_size('flexvpn')") or 0)
    free, _ = system.disk_free(instance.backup_dir)
    if free < size * 2 + 512 * 1024**2:
        raise BackupError(f"Not enough free space in {instance.backup_dir} for a backup.")
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    target = instance.backup_dir / f"{stamp}-{kind}"
    instance.backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    target.mkdir(mode=0o700)
    ui.info(f"Creating backup {target.name} ...")
    try:
        files: dict[str, dict[str, Any]] = {}
        dump = target / "database.dump"
        compose.run(
            "exec", "-T", "db", "pg_dump", "-U", "flexvpn", "-d", "flexvpn", "-Fc", stdout_path=dump, timeout=3600
        )
        image = db_image(compose)
        for volume in FILE_VOLUMES:
            name = _volume(instance, volume)
            _check_volume_owned(instance, runner, name)
            archive = target / f"{volume}.tar.gz"
            runner.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--network",
                    "none",
                    "-v",
                    f"{name}:/src:ro",
                    image,
                    "tar",
                    "-C",
                    "/src",
                    "-czf",
                    "-",
                    ".",
                ],
                stdout_path=archive,
                timeout=3600,
            )
        settings_dir = target / "instance"
        settings_dir.mkdir(mode=0o700)
        for settings_file in (instance.env_file, instance.override_file, instance.manifest_path):
            if settings_file.is_file() and not settings_file.is_symlink():
                destination = settings_dir / settings_file.name
                shutil.copyfile(settings_file, destination)
                os.chmod(destination, 0o600)
        for path in sorted(target.rglob("*")):
            if path.is_file():
                os.chmod(path, 0o600)
                files[str(path.relative_to(target))] = {"sha256": _sha256(path), "bytes": path.stat().st_size}
        meta = {
            "format": FORMAT,
            "kind": kind,
            "created_at": manifest.now(),
            "instance": instance.name,
            "instance_id": instance.instance_id,
            "commit": (source or {}).get("commit", instance.commit),
            "describe": (source or {}).get("describe", instance.data.get("source", {}).get("describe", "")),
            "manager_version": OPS_VERSION,
            "alembic_revision": compose.alembic_revision(),
            "postgres_version": compose.db_scalar("SHOW server_version"),
            "writers_stopped": writers_stopped,
            "files": files,
            "contains": [
                "PostgreSQL database (complete, pg_dump custom format)",
                "configuration volume (bot token and owner/origin configuration)",
                "private-files volume (all receipts, SMS evidence, attachments, signing keys)",
                "instance.env (database password and optional credentials)",
            ],
        }
        config.write_text_private(target / "metadata.json", json.dumps(meta, indent=2) + "\n")
        snapshot = Snapshot(target, meta)
        verify(instance, compose, runner, snapshot)
    except (CommandError, BackupError, OSError) as error:
        shutil.rmtree(target, ignore_errors=True)
        raise BackupError(f"Backup failed and the partial backup was removed: {error}") from None
    ui.ok(f"Backup {snapshot.id} created and verified ({snapshot.size / 1024**2:.1f} MB) in {target}")
    return snapshot


def _safe_members(archive: Path) -> int:
    count = 0
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            name = member.name
            if name.startswith("/") or ".." in Path(name).parts:
                raise BackupError(f"Unsafe path in {archive.name}: {name}")
            if not (member.isfile() or member.isdir() or member.issym()):
                raise BackupError(f"Unexpected entry type in {archive.name}: {name}")
            if member.issym() and (member.linkname.startswith("/") or ".." in Path(member.linkname).parts):
                raise BackupError(f"Unsafe link in {archive.name}: {name}")
            count += 1
    return count


def verify(instance: Instance, compose: Compose, runner: Runner, snapshot: Snapshot) -> dict[str, Any]:
    meta = snapshot.meta
    if meta.get("format") != FORMAT:
        raise BackupError("Unsupported backup format")
    files = meta.get("files", {})
    for required in ("database.dump", *(f"{v}.tar.gz" for v in FILE_VOLUMES), "instance/instance.env"):
        if required not in files:
            raise BackupError(f"Backup is incomplete: {required} missing")
    for relative, entry in files.items():
        path = snapshot.path / relative
        if path.is_symlink() or not path.is_file():
            raise BackupError(f"{relative} is missing")
        if _sha256(path) != entry["sha256"]:
            raise BackupError(f"{relative} is corrupted (checksum mismatch)")
    listing = compose.run(
        "exec", "-T", "db", "pg_restore", "--list", stdin_path=snapshot.path / "database.dump", check=False, timeout=600
    )
    if listing.returncode != 0:
        raise BackupError("The database dump cannot be read by pg_restore")
    objects = sum(1 for line in listing.stdout.splitlines() if line and not line.startswith(";"))
    members = {volume: _safe_members(snapshot.path / f"{volume}.tar.gz") for volume in FILE_VOLUMES}
    return {"database_objects": objects, "archive_entries": members}


def prune(instance: Instance, ui: UI, keep: int, *, dry_run: bool) -> list[str]:
    manual = [
        s for s in snapshots(instance) if s.kind == "manual" and s.meta.get("instance_id") == instance.instance_id
    ]
    doomed = manual[:-keep] if keep > 0 else manual
    for snapshot in doomed:
        if dry_run:
            ui.info(f"would delete {snapshot.path}")
        else:
            _remove_snapshot(instance, snapshot)
            ui.info(f"deleted {snapshot.path}")
    return [s.id for s in doomed]


def _remove_snapshot(instance: Instance, snapshot: Snapshot) -> None:
    path = snapshot.path
    if path.parent != instance.backup_dir or path.is_symlink() or not BACKUP_ID.fullmatch(path.name):
        raise BackupError(f"Refusing to delete {path}")
    shutil.rmtree(path)


def export(snapshot: Snapshot, destination: Path) -> Path:
    destination = destination.resolve()
    if destination.exists():
        raise BackupError(f"{destination} already exists")
    if not destination.parent.is_dir():
        raise BackupError(f"{destination.parent} does not exist")
    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as handle, tarfile.open(fileobj=handle, mode="w:gz") as tar:
        tar.add(snapshot.path, arcname=snapshot.id, recursive=True)
    return destination


def import_archive(instance: Instance, source: Path, ui: UI) -> Snapshot:
    """Import an exported backup (for example from another server) after safety checks."""
    with tarfile.open(source, "r:gz") as tar:
        members = tar.getmembers()
        roots = {Path(m.name).parts[0] for m in members if m.name}
        if len(roots) != 1:
            raise BackupError("The archive must contain exactly one backup directory")
        root = roots.pop()
        if not re.fullmatch(r"\d{8}T\d{6}Z-[a-z-]+", root):
            raise BackupError("The archive does not look like a FlexVPN backup export")
        for member in members:
            if (
                member.name.startswith("/")
                or ".." in Path(member.name).parts
                or not (member.isfile() or member.isdir())
            ):
                raise BackupError(f"Unsafe entry {member.name}")
        target = instance.backup_dir / (root.split("-")[0] + "-imported")
        if target.exists():
            raise BackupError(f"{target} already exists")
        staging = instance.backup_dir / f".import-{os.getpid()}"
        staging.mkdir(mode=0o700)
        try:
            for member in members:
                destination = staging / member.name
                if member.isdir():
                    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                extracted = tar.extractfile(member)
                if extracted is None:
                    raise BackupError(f"Cannot read {member.name}")
                with (
                    extracted,
                    open(destination, "xb", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW, 0o600)) as out,
                ):
                    shutil.copyfileobj(extracted, out)
            os.replace(staging / root, target)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    meta = json.loads((target / "metadata.json").read_text(encoding="utf-8"))
    snapshot = Snapshot(target, meta)
    ui.ok(f"Imported as {target.name} (from instance '{meta.get('instance')}', created {meta.get('created_at')}).")
    return snapshot


# -- restore --------------------------------------------------------------------------------


def _admin_sql(compose: Compose, sql: str) -> None:
    compose.run(
        "exec",
        "-T",
        "db",
        "psql",
        "-X",
        "-q",
        "-v",
        "ON_ERROR_STOP=1",
        "-U",
        "flexvpn",
        "-d",
        "postgres",
        "-c",
        sql,
        timeout=600,
    )


def restore_impact(compose: Compose, since: str) -> dict[str, str]:
    """Counts of records newer than the backup that a restore would discard (read-only)."""
    quoted = "'" + since.replace("'", "") + "'::timestamptz"
    queries = {
        "accepted payments": f"SELECT count(*) FROM accepted_payments WHERE created_at > {quoted}",
        "orders": f"SELECT count(*) FROM service_orders WHERE created_at > {quoted}",
        "wallet top-ups": f"SELECT count(*) FROM wallet_topups WHERE created_at > {quoted}",
        "payment receipts": f"SELECT count(*) FROM payment_receipts WHERE created_at > {quoted}",
        "ledger journal entries": f"SELECT count(*) FROM journal_entries WHERE created_at > {quoted}",
    }
    return {label: (compose.db_scalar(sql) or "unknown") for label, sql in queries.items()}


def identity_of(snapshot: Snapshot) -> dict[str, Any]:
    """Domains, owner and bot of the instance that created the backup."""
    try:
        data = json.loads((snapshot.path / "instance" / "manifest.json").read_text(encoding="utf-8"))
        settings = data["settings"]
        identity = {key: settings.get(key) for key in IDENTITY_KEYS}
    except (OSError, ValueError, KeyError, TypeError):
        raise BackupError("The backup does not contain the original instance manifest.") from None
    if not identity["admin_origin"] or not identity["bot_id"]:
        raise BackupError("The backup's instance manifest is incomplete.")
    return identity


def check_compatible(instance: Instance, snapshot: Snapshot, compose: Compose) -> list[str]:
    """Hard incompatibilities; empty means restorable with this code."""
    problems = []
    revision = snapshot.meta.get("alembic_revision")
    if revision not in health.known_revisions(instance.app_dir):
        problems.append(
            f"The backup's database schema ({revision}) is newer than or unknown to the installed "
            "code. Update FlexVPN to the version that created it before restoring."
        )
    backup_major = system.version_tuple(str(snapshot.meta.get("postgres_version", "")))[:1]
    current_major = system.version_tuple(compose.db_scalar("SHOW server_version") or "")[:1]
    if backup_major and current_major and backup_major > current_major:
        problems.append("The backup was taken from a newer PostgreSQL major version.")
    return problems


def _load_files(instance: Instance, compose: Compose, runner: Runner, snapshot: Snapshot) -> None:
    """Replace this instance's file volumes with the snapshot's archives."""
    image = db_image(compose)
    for volume in FILE_VOLUMES:
        name = _volume(instance, volume)
        _check_volume_owned(instance, runner, name)
        runner.run(
            [
                "docker",
                "run",
                "--rm",
                "-i",
                "--network",
                "none",
                "-v",
                f"{name}:/dst",
                image,
                "sh",
                "-c",
                "find /dst -mindepth 1 -delete && tar -xzpf - -C /dst",
            ],
            stdin_path=snapshot.path / f"{volume}.tar.gz",
            timeout=3600,
        )


def restore(
    instance: Instance,
    compose: Compose,
    runner: Runner,
    ui: UI,
    snapshot: Snapshot,
    *,
    keep_maintenance: bool = True,
    adopt_identity: bool = False,
) -> None:
    """Caller has obtained all confirmations. Takes a pre-restore backup first.

    adopt_identity: the backup comes from another instance (server migration); this instance
    takes over its domains, owner and bot, which the restored configuration volume contains.
    """
    identity = identity_of(snapshot) if adopt_identity else {}
    stamp = time.strftime("%Y%m%d%H%M%S", time.gmtime())
    retained = f"flexvpn_before_restore_{stamp}"
    ui.info("Stopping this instance's application services ...")
    running = compose.running() or [name for name in compose.writers() if name != "bot"]
    compose.run("stop", *compose.writers(), timeout=300)
    # The safety copy is taken with nothing writing, so a receipt uploaded meanwhile is never
    # lost between the copy and the restore.
    try:
        pre = create(instance, compose, runner, ui, kind="pre-restore", writers_stopped=True)
    except BaseException:
        compose.start(running, check=False)
        raise
    _admin_sql(
        compose,
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'flexvpn' AND pid <> pg_backend_pid()",
    )
    _admin_sql(compose, f'ALTER DATABASE flexvpn RENAME TO "{retained}"')
    try:
        _admin_sql(compose, "CREATE DATABASE flexvpn OWNER flexvpn")
        compose.run(
            "exec",
            "-T",
            "db",
            "pg_restore",
            "-U",
            "flexvpn",
            "-d",
            "flexvpn",
            "--exit-on-error",
            "--no-owner",
            stdin_path=snapshot.path / "database.dump",
            timeout=7200,
        )
        _load_files(instance, compose, runner, snapshot)
        compose.run("run", "--rm", "migrate", timeout=1800)
    except (CommandError, BackupError) as error:
        # Item 17: never leave the instance stopped on a half restore. The previous database and
        # files come back and what was running starts again; the reason is reported.
        ui.fail("The restore failed; reinstating the previous database and files.")
        try:
            _admin_sql(
                compose,
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'flexvpn' AND pid <> pg_backend_pid()",
            )
            _admin_sql(compose, "DROP DATABASE IF EXISTS flexvpn")
            _admin_sql(compose, f'ALTER DATABASE "{retained}" RENAME TO flexvpn')
            _load_files(instance, compose, runner, pre)
        except (CommandError, BackupError) as again:
            raise BackupError(
                f"Restore failed ({error}) and the previous state could not be reinstated ({again}). "
                f"The services are stopped. Restore the safety copy with: sudo flexvpn restore {pre.id}"
            ) from None
        compose.start(running, check=False)
        instance.add_history("restore", "rolled_back", backup=snapshot.id, pre_restore_backup=pre.id)
        instance.save()
        raise BackupError(f"Restore failed; the previous database and files are active again. {error}") from None
    if identity:
        from urllib.parse import urlsplit

        from flexvpn_ops import install

        instance.settings.update(identity)
        instance.settings.setdefault("proxy", {})["https_port"] = urlsplit(identity["admin_origin"]).port or 443
        instance.save()
        install.write_override(instance)
    if keep_maintenance:
        compose.run(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "migrate",
            "python",
            "-m",
            "flexvpn.bot_content",
            "disable-bot",
            check=False,
            timeout=300,
        )
    try:
        compose.start(running)
    except CommandError as error:
        instance.add_history("restore", "not_started", backup=snapshot.id, pre_restore_backup=pre.id)
        instance.save()
        raise BackupError(
            f"Backup {snapshot.id} was restored but the services did not start: {error}. "
            "Inspect `sudo flexvpn logs`, then run `sudo flexvpn start`."
        ) from None
    if identity:
        from flexvpn_ops import proxy

        try:
            instance.settings["proxy"]["state"] = proxy.apply(instance, runner, ui)
        except (proxy.ProxyError, CommandError) as error:
            ui.warn(f"Update the reverse proxy for the restored domains: {error}")
        ui.warn(
            "Private settings of the old server (PasarGuard credentials, backup bot) were not copied; "
            "set them again with `sudo flexvpn config`. Point the restored domains' DNS at this server."
        )
    instance.add_history(
        "restore", "completed", backup=snapshot.id, pre_restore_backup=pre.id, retained_database=retained
    )
    instance.save()
    ui.ok(f"Restored backup {snapshot.id}.")
    ui.info(f"Safety copies: backup {pre.id}, and the previous database kept as '{retained}' inside PostgreSQL.")
    ui.info(f"Drop it after verification with: sudo flexvpn restore --drop-retained {retained}")
