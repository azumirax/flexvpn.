"""Private local bytes and internal metadata services; no HTTP authorization surface.

Business modules must authorize callers before using file IDs. A key is never a
capability. Filesystem work owns separate short metadata transactions, never a
financial/domain transaction. A record nothing refers to (its transaction failed) is
removed after a week by `data_retention`; a crash between saving the bytes and their record
may still leave an unrecorded blob, which is never removed automatically.
"""

import hashlib
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.models import StoredFile


def validate_root(root: Path) -> Path:
    if not root.is_absolute() or ".." in root.parts or root == Path("/"):
        raise ValueError("Private storage requires an absolute isolated root")
    forbidden = {"public", "static", "www", "html", "htdocs", ".next"}
    if any(part.lower() in forbidden for part in root.parts):
        raise ValueError("Private storage cannot be a public/static web path")
    for part in (root, *root.parents):
        if part.is_symlink():
            raise ValueError("Private storage root cannot traverse symlinks")
    return root


@dataclass(frozen=True)
class Blob:
    key: str
    byte_size: int
    checksum_sha256: str


class PrivateStorage(Protocol):
    def save(self, source: BinaryIO) -> Blob: ...
    def open(self, key: str) -> BinaryIO: ...
    def delete(self, key: str) -> None: ...
    def exists(self, key: str) -> bool: ...


class LocalPrivateStorage:
    def __init__(self, root: Path):
        self.root = validate_root(root)
        # The deployment/volume owns provisioning; fail closed on missing roots.
        with self._directory():
            pass

    @contextmanager
    def _directory(self) -> Iterator[int]:
        # Walk from / with openat+O_NOFOLLOW, including every ancestor, so a
        # symlink swap cannot redirect operations outside the configured root.
        fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
        try:
            for part in self.root.parts[1:]:
                next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = next_fd
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError("Storage root must be owned by the process with mode 0700")
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def _key(key: str) -> str:
        if re.fullmatch(r"[0-9a-f]{32}", key) is None:
            raise ValueError("Invalid opaque storage key")
        return key

    def save(self, source: BinaryIO) -> Blob:
        key, temporary = uuid4().hex, ".incomplete-" + uuid4().hex
        digest, size = hashlib.sha256(), 0
        with self._directory() as directory:
            fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=directory,
            )
            published = False
            try:
                with os.fdopen(fd, "wb") as target:
                    while chunk := source.read(1024 * 1024):
                        target.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
                    target.flush()
                    os.fsync(target.fileno())
                # Hard-link publication is atomic and refuses to overwrite a collision.
                os.link(
                    temporary,
                    key,
                    src_dir_fd=directory,
                    dst_dir_fd=directory,
                    follow_symlinks=False,
                )
                published = True
                os.unlink(temporary, dir_fd=directory)
                os.fsync(directory)
            except BaseException:
                if published:
                    os.unlink(key, dir_fd=directory)
                try:
                    os.unlink(temporary, dir_fd=directory)
                except FileNotFoundError:
                    pass
                raise
        return Blob(key, size, digest.hexdigest())

    def open(self, key: str) -> BinaryIO:
        key = self._key(key)
        with self._directory() as directory:
            fd = os.open(key, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                os.close(fd)
                raise ValueError("Stored object must be a private regular file")
            return os.fdopen(fd, "rb")

    def exists(self, key: str) -> bool:
        try:
            with self.open(key):
                return True
        except FileNotFoundError:
            return False

    def delete(self, key: str) -> None:
        key = self._key(key)
        with self._directory() as directory:
            try:
                os.unlink(key, dir_fd=directory)
                os.fsync(directory)
            except FileNotFoundError:
                pass


class FileIntegrityError(ValueError):
    pass


class FileService:
    """Trusted internal primitive. Authorization belongs to later business modules."""

    def __init__(self, engine: Engine, storage: PrivateStorage):
        self.engine, self.storage = engine, storage

    def store(
        self, source: BinaryIO, *, content_type: str, original_filename: str | None = None
    ) -> UUID:
        if not content_type.strip() or len(content_type) > 200:
            raise ValueError("Content type metadata is required")
        if original_filename is not None and (
            len(original_filename) > 255 or "\x00" in original_filename
        ):
            raise ValueError("Invalid filename display metadata")
        blob = self.storage.save(source)
        # On ambiguous commit failure retain the complete private blob. Deleting it
        # could leave committed metadata pointing at missing bytes. No record exists
        # until save succeeds; `data_retention` removes records nothing refers to.
        with Session(self.engine) as session, session.begin():
            record = StoredFile(
                storage_key=blob.key,
                byte_size=blob.byte_size,
                checksum_sha256=blob.checksum_sha256,
                content_type=content_type,
                original_filename=original_filename,
            )
            session.add(record)
            session.flush()
            file_id = record.id
        return file_id

    def metadata(self, file_id: UUID) -> StoredFile:
        with Session(self.engine) as session:
            record = session.get(StoredFile, file_id)
            if record is None:
                raise LookupError("Stored file not found")
            session.expunge(record)
            return record

    def open(self, file_id: UUID) -> BinaryIO:
        record = self.metadata(file_id)
        if record.status != "stored":
            raise LookupError("File is no longer available")
        stream = self.storage.open(record.storage_key)
        try:
            digest, size = hashlib.sha256(), 0
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
            if size != record.byte_size or digest.hexdigest() != record.checksum_sha256:
                raise FileIntegrityError("Stored bytes do not match metadata")
            stream.seek(0)
            return stream
        except BaseException:
            stream.close()
            raise

    def exists(self, file_id: UUID) -> bool:
        try:
            with self.open(file_id):
                return True
        except (FileNotFoundError, LookupError):
            return False

    def delete(self, file_id: UUID) -> None:
        # Persist an unavailable/deleting tombstone before touching bytes. A crash
        # or filesystem error leaves a resumable deletion, never an available record.
        with Session(self.engine) as session, session.begin():
            record = session.scalar(
                select(StoredFile).where(StoredFile.id == file_id).with_for_update()
            )
            if record is None:
                raise LookupError("Stored file not found")
            if record.status == "deleted":
                return
            key = record.storage_key
            record.status = "deleting"
        self.storage.delete(key)
        with Session(self.engine) as session, session.begin():
            record = session.scalar(
                select(StoredFile).where(StoredFile.id == file_id).with_for_update()
            )
            assert record is not None
            if record.status != "deleted":
                record.status, record.deleted_at = (
                    "deleted",
                    session.scalar(select(func.clock_timestamp())),
                )
