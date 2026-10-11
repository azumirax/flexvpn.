"""Operator-assisted restore tooling (never an in-place production replacement).

    python -m flexvpn.backup_cli verify ARCHIVE
    python -m flexvpn.backup_cli drill ARCHIVE
    python -m flexvpn.backup_cli stage ARCHIVE --database NEW_DB --files-root EMPTY_DIR \
        --confirm FIRST_12_SHA256_HEX

`drill` restores into a disposable database and temporary files root, verifies and removes
them. `stage` first takes an emergency backup of the current state, then restores into a NEW
database and an empty files root and verifies them; switching FLEXVPN_DATABASE_URL and
FLEXVPN_PRIVATE_STORAGE_ROOT (and back, to roll back) is a documented operator step.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import IO
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, make_url

from flexvpn import backups
from flexvpn.settings import Settings

DATABASE_NAME = re.compile(r"^[a-z][a-z0-9_]{2,62}$")


def open_archive(path: Path) -> IO[bytes]:
    handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    if not stat.S_ISREG(os.fstat(handle).st_mode):
        os.close(handle)
        raise SystemExit("Archive must be a regular file")
    return os.fdopen(handle, "rb")


def _checksum(file: IO[bytes]) -> str:
    digest = hashlib.sha256()
    file.seek(0)
    while chunk := file.read(backups.CHUNK):
        digest.update(chunk)
    file.seek(0)
    return digest.hexdigest()


def _admin_engine(settings: Settings) -> Engine:
    url = make_url(settings.database_url.get_secret_value()).set(database="postgres")
    return create_engine(url, isolation_level="AUTOCOMMIT")


def create_database(settings: Settings, name: str) -> str:
    if DATABASE_NAME.fullmatch(name) is None:
        raise SystemExit("Database name must match [a-z][a-z0-9_]{2,62}")
    current = make_url(settings.database_url.get_secret_value())
    if name == current.database:
        raise SystemExit("Refusing to restore into the configured live database")
    admin = _admin_engine(settings)
    try:
        with admin.connect() as connection:
            connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
    finally:
        admin.dispose()
    return current.set(database=name).render_as_string(hide_password=False)


def drop_database(settings: Settings, name: str) -> None:
    if DATABASE_NAME.fullmatch(name) is None:
        raise ValueError("Invalid database name")
    admin = _admin_engine(settings)
    try:
        with admin.connect() as connection:
            connection.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        admin.dispose()


def drill(settings: Settings, archive: IO[bytes], *, keep: bool = False) -> backups.RestoreReport:
    name = f"flexvpn_restore_drill_{uuid4().hex[:12]}"
    url = create_database(settings, name)
    files_root = Path(tempfile.mkdtemp(prefix="flexvpn-restore-"))
    os.chmod(files_root, 0o700)
    try:
        return backups.restore_isolated(
            archive,
            settings,
            target_database_url=url,
            files_root=files_root,
            max_bytes=settings.backup_max_bytes,
        )
    finally:
        if not keep:
            drop_database(settings, name)
            shutil.rmtree(files_root, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m flexvpn.backup_cli")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("verify", "drill", "stage"):
        sub = commands.add_parser(command)
        sub.add_argument("archive", type=Path)
        if command == "stage":
            sub.add_argument("--database", required=True)
            sub.add_argument("--files-root", required=True, type=Path)
            sub.add_argument("--confirm", required=True)
    args = parser.parse_args(argv)
    settings = Settings()
    with open_archive(args.archive) as archive:
        try:
            if args.command == "verify":
                result = backups.verify_archive(
                    archive, settings, max_bytes=settings.backup_max_bytes
                )
                output: dict[str, object] = {
                    "valid": True,
                    "entries": result.entries,
                    "schema_head": result.schema_head,
                    "schema_relation": result.schema_relation,
                    "dump_objects": result.dump_objects,
                    "sha256": _checksum(archive),
                }
            elif args.command == "drill":
                output = asdict(drill(settings, archive))
            else:
                checksum = _checksum(archive)
                if len(args.confirm) < 12 or not checksum.startswith(args.confirm.lower()):
                    raise SystemExit("--confirm must be the first 12+ hex digits of the SHA-256")
                engine = create_engine(settings.database_url.get_secret_value())
                try:
                    emergency = backups.run_emergency(engine, settings)
                finally:
                    engine.dispose()
                url = create_database(settings, args.database)
                report = backups.restore_isolated(
                    archive,
                    settings,
                    target_database_url=url,
                    files_root=args.files_root,
                    max_bytes=settings.backup_max_bytes,
                )
                output = {
                    **asdict(report),
                    "emergency_backup": emergency.archive_name,
                    "next_steps": [
                        "Enable maintenance mode and stop bot, worker and API.",
                        f"Point FLEXVPN_DATABASE_URL at database {args.database}.",
                        f"Point FLEXVPN_PRIVATE_STORAGE_ROOT at {args.files_root}.",
                        "Run `alembic upgrade head`, start services, verify, then disable "
                        "maintenance. To roll back, restore the previous two settings.",
                    ],
                }
        except backups.BackupError as error:
            print(json.dumps({"valid": False, "error": error.code}), file=sys.stderr)
            return 2
    print(json.dumps(output, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
