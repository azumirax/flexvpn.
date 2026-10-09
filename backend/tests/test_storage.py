import hashlib
import io
import os
from pathlib import Path
from uuid import uuid4

import pytest
from public_surface_contract import REVIEWED_NON_ADMIN_OPERATIONS, non_admin_operations
from pydantic import ValidationError
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from flexvpn.api import create_app
from flexvpn.models import StoredFile
from flexvpn.settings import Settings
from flexvpn.storage import FileIntegrityError, FileService, LocalPrivateStorage


@pytest.fixture
def local(tmp_path):
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    return LocalPrivateStorage(root)


def test_save_read_metadata_checksum_roundtrip(engine, local):
    service = FileService(engine, local)
    payload = b"synthetic evidence only\x00\xff"
    file_id = service.store(
        io.BytesIO(payload),
        content_type="application/octet-stream",
        original_filename="example.bin",
    )
    record = service.metadata(file_id)
    assert record.byte_size == len(payload)
    assert record.checksum_sha256 == hashlib.sha256(payload).hexdigest()
    assert record.backend == "local" and record.status == "stored"
    assert record.original_filename == "example.bin" and record.created_at is not None
    assert len(record.storage_key) == 32 and record.storage_key != "example.bin"
    assert (local.root / record.storage_key).stat().st_mode & 0o777 == 0o600
    with service.open(file_id) as stream:
        assert stream.read() == payload
    assert service.exists(file_id)


def test_duplicate_and_pathlike_display_names_never_control_path(engine, local):
    service = FileService(engine, local)
    ids = [
        service.store(io.BytesIO(b"one"), content_type="text/plain", original_filename=name)
        for name in ("same.txt", "same.txt", "../../escape", "/tmp/escape")
    ]
    keys = {service.metadata(file_id).storage_key for file_id in ids}
    assert len(keys) == 4
    assert {file.name for file in local.root.iterdir()} == keys


@pytest.mark.parametrize(
    "key",
    ["../escape", "/tmp/escape", "a/../../escape", "", "a" * 31, "A" * 32, ".incomplete-file"],
)
def test_path_injection_rejected_for_all_operations(local, key):
    for operation in (local.open, local.delete, local.exists):
        with pytest.raises(ValueError, match="key"):
            operation(key)


@pytest.mark.parametrize(
    "root",
    [
        "relative/private",
        "/",
        "/tmp/../private",
        "/var/www/files",
        "/app/public/private",
        "/app/static/files",
        "/app/.next/files",
    ],
)
def test_unsafe_root_configuration_rejected(root):
    with pytest.raises(ValidationError):
        Settings(private_storage_root=Path(root))


def test_missing_insecure_and_symlink_roots_fail_closed(tmp_path):
    with pytest.raises(FileNotFoundError):
        LocalPrivateStorage(tmp_path / "missing")
    insecure = tmp_path / "insecure"
    insecure.mkdir(mode=0o755)
    insecure.chmod(0o755)
    with pytest.raises(ValueError, match="0700"):
        LocalPrivateStorage(insecure)
    linked = tmp_path / "linked"
    linked.symlink_to(insecure, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        LocalPrivateStorage(linked)


def test_symlink_object_cannot_escape_root_or_delete_target(local, tmp_path):
    outside = tmp_path / "outside"
    outside.write_bytes(b"private outside")
    key = uuid4().hex
    (local.root / key).symlink_to(outside)
    with pytest.raises(OSError):
        local.open(key)
    local.delete(key)
    assert outside.read_bytes() == b"private outside"


def test_symlink_root_swap_rejected_at_operation(local, tmp_path):
    original = local.root
    original.rename(tmp_path / "moved")
    original.symlink_to(tmp_path / "moved", target_is_directory=True)
    with pytest.raises(OSError):
        local.save(io.BytesIO(b"data"))


def test_atomic_collision_refuses_overwrite(local, monkeypatch):
    from flexvpn import storage

    key = uuid4()
    (local.root / key.hex).write_bytes(b"original")
    monkeypatch.setattr(storage, "uuid4", lambda: key)
    with pytest.raises(FileExistsError):
        local.save(io.BytesIO(b"replacement"))
    assert (local.root / key.hex).read_bytes() == b"original"
    assert len(list(local.root.iterdir())) == 1


def test_failed_write_leaves_no_metadata_or_temporary_blob(engine, local):
    class Broken(io.BytesIO):
        def read(self, size=-1):
            if self.tell():
                raise OSError("injected read failure")
            return super().read(size)

    with pytest.raises(OSError):
        FileService(engine, local).store(Broken(b"partial"), content_type="text/plain")
    assert list(local.root.iterdir()) == []
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(StoredFile)) == 0


def test_metadata_failure_retains_only_unreferenced_private_blob(engine, local):
    # A real metadata constraint failure cannot create a falsely successful record.
    service = FileService(engine, local)
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE stored_files ADD CONSTRAINT test_reject_files CHECK (byte_size < 0)")
        )
    try:
        with pytest.raises(DBAPIError):
            service.store(io.BytesIO(b"complete private orphan"), content_type="text/plain")
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(StoredFile)) == 0
        assert len(list(local.root.iterdir())) == 1
    finally:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE stored_files DROP CONSTRAINT test_reject_files"))


@pytest.mark.parametrize("tamper", ["missing", "same_size", "different_size"])
def test_integrity_and_missing_content_detected(engine, local, tamper):
    service = FileService(engine, local)
    file_id = service.store(io.BytesIO(b"original"), content_type="text/plain")
    physical = local.root / service.metadata(file_id).storage_key
    if tamper == "missing":
        physical.unlink()
        assert not service.exists(file_id)
        with pytest.raises(FileNotFoundError):
            service.open(file_id)
    else:
        physical.write_bytes(b"modified" if tamper == "same_size" else b"longer modified")
        with pytest.raises(FileIntegrityError):
            service.open(file_id)


def test_metadata_is_immutable_and_deletion_retains_tombstone(engine, local):
    service = FileService(engine, local)
    file_id = service.store(io.BytesIO(b"data"), content_type="text/plain")
    with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
        session.execute(
            update(StoredFile).where(StoredFile.id == file_id).values(storage_key=uuid4().hex)
        )
    service.delete(file_id)
    service.delete(file_id)
    assert not service.exists(file_id)
    record = service.metadata(file_id)
    assert record.status == "deleted" and record.deleted_at is not None
    assert not local.exists(record.storage_key)


def test_failed_delete_is_unavailable_and_resumable(engine, local, monkeypatch):
    service = FileService(engine, local)
    file_id = service.store(io.BytesIO(b"data"), content_type="text/plain")
    original_delete = local.delete

    def fail(_):
        raise OSError("injected")

    monkeypatch.setattr(local, "delete", fail)
    with pytest.raises(OSError):
        service.delete(file_id)
    assert service.metadata(file_id).status == "deleting" and not service.exists(file_id)
    monkeypatch.setattr(local, "delete", original_delete)
    service.delete(file_id)
    assert service.metadata(file_id).status == "deleted"


def assert_public_surface(paths):
    # Every new public business endpoint requires review, regardless of its name.
    # Admin authentication is independently exercised across all routes in
    # test_admin_sessions and test_test_offers; "profiles" is not file exposure.
    assert non_admin_operations(paths) <= REVIEWED_NON_ADMIN_OPERATIONS


def test_no_public_storage_or_ledger_endpoints():
    assert_public_surface(create_app().openapi()["paths"])


@pytest.mark.parametrize(
    "path",
    [
        "/files/{file_id}",
        "/storage/{key}",
        "/ledger",
        "/api/v1/ledger/entries",
        "/downloads",
        "/customer/profile",
        "/customer/payment/history",
    ],
)
def test_public_surface_guard_rejects_added_data_routes(path):
    app = create_app()

    @app.get(path)
    def accidentally_public():
        return {"data": "synthetic"}

    with pytest.raises(AssertionError):
        assert_public_surface(app.openapi()["paths"])


def test_hardlink_and_special_file_read_rejected(local, tmp_path):
    outside = tmp_path / "outside"
    outside.write_bytes(b"outside")
    key = uuid4().hex
    os.link(outside, local.root / key)
    with pytest.raises(ValueError):
        local.open(key)
    fifo = uuid4().hex
    os.mkfifo(local.root / fifo)
    with pytest.raises(ValueError):
        local.open(fifo)


def test_failed_publication_fsync_leaves_no_metadata(engine, local, monkeypatch):
    from flexvpn import storage

    original = storage.os.fsync
    calls = 0

    def fail_directory(fd):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected directory durability failure")
        original(fd)

    monkeypatch.setattr(storage.os, "fsync", fail_directory)
    with pytest.raises(OSError):
        FileService(engine, local).store(io.BytesIO(b"data"), content_type="text/plain")
    assert list(local.root.iterdir()) == []
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(StoredFile)) == 0
