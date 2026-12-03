# ruff: noqa: F811
"""Phase 5-B3 backups: real backup -> simulated loss -> isolated restore -> integrity proof."""

import json
import os
import re
import subprocess
import zipfile
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from paid_fixtures import availability
from pydantic import SecretStr
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session
from test_admin_core import as_admin, key, make_admin
from test_orders_wallet import data, make_order  # noqa: F401
from test_payments import RECEIPT, setup, submit  # noqa: F401

from flexvpn import backups, orders, payments
from flexvpn.access import PermissionCode as P
from flexvpn.models import (
    AdminAuditLog,
    BackupRun,
    PaymentAttempt,
    PaymentReceipt,
    PaymentReview,
    StoredFile,
)
from flexvpn.payment_matching import reevaluate_attempt
from flexvpn.payment_review import DecisionInput, decide_review
from flexvpn.settings import Settings
from flexvpn.storage import LocalPrivateStorage

pytestmark = pytest.mark.integration


def _major(output: str) -> int:
    match = re.search(r"(\d+)(?:\.\d+)?", output)
    return int(match.group(1)) if match else 0


@pytest.fixture
def tools(engine):
    """pg_dump/pg_restore must be at least the server's major version (CI installs them)."""
    settings = Settings()
    binary = str(settings.pg_bin_dir / "pg_dump") if settings.pg_bin_dir else "pg_dump"
    try:
        client = _major(
            subprocess.run([binary, "--version"], capture_output=True, text=True).stdout
        )
    except OSError:
        client = 0
    with engine.connect() as connection:
        server = _major(str(connection.scalar(text("SHOW server_version"))))
    if client < server:
        message = f"pg_dump {client} cannot dump PostgreSQL {server}"
        if os.environ.get("FLEXVPN_REQUIRE_BACKUP_TOOLS") == "1":
            pytest.fail(message)
        pytest.skip(message)
    return settings.pg_bin_dir


@pytest.fixture
def settings(engine, setup, tools, tmp_path, monkeypatch):
    root = tmp_path / "backups"
    root.mkdir(mode=0o700)
    url = engine.url.render_as_string(hide_password=False)
    monkeypatch.setenv("FLEXVPN_BACKUP_ROOT", str(root))
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(setup.files.storage.root))
    return Settings(
        database_url=SecretStr(url),
        backup_root=root,
        private_storage_root=setup.files.storage.root,
        pg_bin_dir=tools,
    )


def settled_bank_order(engine, setup, data, owner):
    with Session(engine) as s, s.begin():
        order = make_order(s, data)
        orders.reserve_funding(
            s,
            data.actor,
            order.id,
            key=str(uuid4()),
            mode="combined",
            verification=availability(s, order.id),
        )
        attempt = payments.create_attempt(
            s, data.actor, order.id, key=str(uuid4()), verification=availability(s, order.id)
        )
    # Receipt evidence is single-use by checksum, so each synthetic receipt is distinct.
    submit(engine, setup, data, attempt, key=str(uuid4()), content=RECEIPT + uuid4().bytes)
    with Session(engine) as s, s.begin():
        attempt_id = s.scalar(select(PaymentAttempt.id).where(PaymentAttempt.order_id == order.id))
        reevaluate_attempt(s, attempt_id)
        review = s.scalar(select(PaymentReview).where(PaymentReview.attempt_id == attempt_id))
        decide_review(
            s,
            owner.principal,
            review.id,
            key=str(uuid4()),
            data=DecisionInput(
                action="ACCEPT", note="Synthetic", actual_amount_rial=attempt.expected_amount_rial
            ),
        )
    return order.id


@pytest.fixture
def seeded(engine, setup, data, phase2_owner):
    """Two settled bank orders: posted ledger, receipts, transfer-details file and audit."""
    return [settled_bank_order(engine, setup, data, phase2_owner) for _ in range(2)]


def policy(engine, owner, **values):
    with Session(engine) as s, s.begin():
        row, _ = backups.current_policy(s)
        backups.publish_policy(
            s,
            owner.principal,
            key=str(uuid4()),
            data=backups.BackupPolicyInput(**values),
            expected_revision=row.id if row else None,
        )


def manual(engine, owner, settings):
    with Session(engine) as s, s.begin():
        run_id = backups.request_backup(s, owner.principal, key=str(uuid4()))
    assert backups.process(engine, settings) == run_id
    with Session(engine, expire_on_commit=False) as s:
        return s.get(BackupRun, run_id)


@pytest.fixture
def restore_database(engine):
    name = f"flexvpn_restore_{uuid4().hex[:10]}_test"
    admin = create_engine(engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.exec_driver_sql(f"CREATE DATABASE {name}")
    yield engine.url.set(database=name).render_as_string(hide_password=False)
    with admin.connect() as connection:
        connection.exec_driver_sql(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    admin.dispose()


def test_backup_loss_isolated_restore_and_integrity(
    engine, setup, seeded, phase2_owner, settings, restore_database, tmp_path
):
    policy(engine, phase2_owner, receipt_images=1)
    run = manual(engine, phase2_owner, settings)
    assert run.state == "succeeded", run.error_code
    archive_path = settings.backup_root / run.archive_name
    assert archive_path.stat().st_mode & 0o777 == 0o600
    assert run.manifest["excluded"] == {"receipt_beyond_limit": 1}
    assert run.manifest["unavailable_files"] == 0
    with zipfile.ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        classes = sorted(e["class"] for e in manifest["entries"])
    assert classes.count("receipt") == 1 and "essential" in classes
    assert manifest["row_counts"]["order_settlements"] == 2
    assert manifest["ledger"]["posted_debit_rials"] == manifest["ledger"]["posted_credit_rials"]
    with Session(engine) as s:
        receipts = s.scalars(
            select(StoredFile.storage_key)
            .join(PaymentReceipt, PaymentReceipt.file_id == StoredFile.id)
            .order_by(PaymentReceipt.created_at.desc())
        ).all()
        audits = s.scalar(select(func.count()).select_from(AdminAuditLog))
    assert f"files/{receipts[0]}" in {e["path"] for e in manifest["entries"]}
    assert f"files/{receipts[1]}" not in {e["path"] for e in manifest["entries"]}

    # Simulated loss: restore into a brand-new database and an empty private files root.
    files_root = tmp_path / "restored-files"
    files_root.mkdir(mode=0o700)
    with archive_path.open("rb") as archive:
        report = backups.restore_isolated(
            archive,
            settings,
            target_database_url=restore_database,
            files_root=files_root,
            max_bytes=settings.backup_max_bytes,
        )
    assert report.mismatches == [] and report.row_counts_match
    assert report.ledger_balanced and report.ledger_matches
    files = sum(1 for e in manifest["entries"] if e["path"].startswith("files/"))
    assert report.files_restored == report.files_verified == files
    restored = create_engine(restore_database)
    try:
        with restored.connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM admin_audit_logs")) == audits
            assert connection.scalar(text("SELECT count(*) FROM order_settlements")) == 2
    finally:
        restored.dispose()
    original = LocalPrivateStorage(setup.files.storage.root)
    copy = LocalPrivateStorage(files_root)
    with original.open(receipts[0]) as left, copy.open(receipts[0]) as right:
        assert left.read() == right.read()  # byte-identical private file
    assert not (files_root / receipts[1]).exists()  # excluded old receipt is not fabricated


def _rewrite(source: Path, target: Path, change) -> None:
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "w") as new:
        for info in old.infolist():
            content = old.read(info.filename)
            name, content = change(info.filename, content)
            if name is not None:
                new.writestr(name, content)


@pytest.mark.parametrize(
    "case,code",
    [
        ("tamper_file", "archive_checksum_mismatch"),
        ("zip_slip", "archive_unsafe_entry"),
        ("foreign_schema", "archive_schema_unknown"),
        ("missing_dump", "archive_incomplete"),
        ("not_zip", "archive_invalid"),
    ],
)
def test_unsafe_or_tampered_archives_are_rejected(
    engine, seeded, phase2_owner, settings, tmp_path, case, code
):
    run = manual(engine, phase2_owner, settings)
    source = settings.backup_root / run.archive_name
    target = tmp_path / "candidate.zip"

    def change(name, content):
        if case == "tamper_file" and name.startswith("files/"):
            return name, content[:-1] + bytes([content[-1] ^ 1])
        if case == "zip_slip" and name == "config/restore.json":
            return "../../etc/evil", content
        if case == "foreign_schema" and name == "manifest.json":
            manifest = json.loads(content)
            manifest["schema_head"] = "9999_from_the_future"
            return name, json.dumps(manifest).encode()
        if case == "missing_dump" and name == "database.dump":
            return None, b""
        return name, content

    if case == "not_zip":
        target.write_bytes(b"PK\x03\x04 definitely not a zip")
    else:
        _rewrite(source, target, change)
    with target.open("rb") as file, pytest.raises(backups.BackupError) as error:
        backups.verify_archive(file, settings, max_bytes=settings.backup_max_bytes)
    assert error.value.code == code


def test_retention_interruption_and_emergency(engine, seeded, phase2_owner, settings):
    policy(engine, phase2_owner, retention_count=1)
    first = manual(engine, phase2_owner, settings)
    # An interrupted run (expired lease) is reconciled as failed and deletes nothing.
    with Session(engine) as s, s.begin():
        s.add(
            BackupRun(
                trigger="scheduled",
                state="running",
                lease_until=s.scalar(select(func.now())) - timedelta(minutes=1),
            )
        )
    emergency = backups.run_emergency(engine, settings)
    assert emergency.state == "succeeded"
    with Session(engine) as s:
        states = dict(s.execute(select(BackupRun.trigger, BackupRun.state)).tuples().all())
        assert s.get(BackupRun, first.id).state == "succeeded"
    assert states["scheduled"] == "failed"
    second = manual(engine, phase2_owner, settings)
    with Session(engine) as s:
        assert s.get(BackupRun, first.id).state == "deleted"  # beyond retention, after success
        assert s.get(BackupRun, emergency.id).state == "succeeded"  # never auto-removed
        assert s.get(BackupRun, second.id).state == "succeeded"
    assert not (settings.backup_root / first.archive_name).exists()
    assert (settings.backup_root / emergency.archive_name).exists()
    leftovers = [p for p in settings.backup_root.iterdir() if p.name.startswith(".incomplete")]
    assert leftovers == []


def test_failed_dump_keeps_previous_archive(engine, seeded, phase2_owner, settings, tmp_path):
    good = manual(engine, phase2_owner, settings)
    broken = settings.model_copy(update={"pg_bin_dir": tmp_path / "missing-tools"})
    with Session(engine) as s, s.begin():
        run_id = backups.request_backup(s, phase2_owner.principal, key=str(uuid4()))
    backups.process(engine, broken)
    with Session(engine) as s:
        failed = s.get(BackupRun, run_id)
        assert failed.state == "failed" and failed.error_code == "dump_unavailable"
        assert s.get(BackupRun, good.id).state == "succeeded"
    assert (settings.backup_root / good.archive_name).exists()


def test_telegram_delivery_uses_injected_sender_only(engine, seeded, phase2_owner, settings):
    configured = settings.model_copy(
        update={
            "backup_telegram_bot_token": SecretStr("123:synthetic"),
            "backup_telegram_chat_id": -1001,
        }
    )
    policy(engine, phase2_owner, telegram_delivery=True)
    sent = []
    with Session(engine) as s, s.begin():
        backups.request_backup(s, phase2_owner.principal, key=str(uuid4()))
    backups.process(
        engine, configured, lambda file, name, caption: sent.append((name, file.read(4), caption))
    )
    assert len(sent) == 1 and sent[0][1] == b"PK\x03\x04"
    # Item 20: a Persian label and Iran time; the archive name on its own line.
    label, archive = sent[0][2].split("\n")
    assert label.startswith("پشتیبان دستی — ") and label.endswith("به وقت ایران")
    assert archive == sent[0][0]
    with Session(engine) as s:
        assert s.scalar(select(BackupRun.delivery_state)) == "sent"
    backups.process(engine, configured, lambda *args: sent.append(args))
    assert len(sent) == 1  # delivered once


def test_backup_api_permissions_download_and_verify(
    engine, seeded, phase2_owner, settings, phase2_browser
):
    # `settings` first: it points the app's backup root at the private test directory.
    reader, _ = make_admin(engine, [(P.BACKUPS_READ, "global")])
    with phase2_browser as client:
        response = client.post("/admin/backups", headers=key())
        assert response.status_code == 200, response.text
        assert client.post("/admin/backups", headers=key()).json()["detail"] == "busy"
        backups.process(engine, settings)
        status = client.get("/admin/backups").json()
        run = status["runs"][0]
        assert run["state"] == "succeeded" and status["storage_ready"] is True
        assert status["telegram_destination_configured"] is False
        download = client.get(f"/admin/backups/{run['id']}/download")
        assert download.status_code == 200
        assert download.headers["cache-control"] == "no-store"
        assert download.content[:4] == b"PK\x03\x04"
        verified = client.post(f"/admin/backups/{run['id']}/verify", headers=key()).json()
        assert verified["valid"] is True and verified["schema_relation"] == "current"
        newest = client.post(
            f"/admin/backups/{run['id']}/delete",
            json={"confirm_name": run["archive_name"]},
            headers=key(),
        )
        assert newest.status_code == 409  # the newest valid backup is protected
        mismatch = client.post(
            f"/admin/backups/{run['id']}/delete", json={"confirm_name": "x"}, headers=key()
        )
        assert mismatch.json()["detail"] == "confirmation_mismatch"

        as_admin(client, reader)
        assert client.get("/admin/backups").status_code == 200
        assert client.post("/admin/backups", headers=key()).status_code == 403
        assert client.get(f"/admin/backups/{run['id']}/download").status_code == 403
        assert client.post(f"/admin/backups/{run['id']}/verify", headers=key()).status_code == 403
        policy_change = client.post("/admin/backups/policy", json={"enabled": True}, headers=key())
        assert policy_change.status_code == 403
    with Session(engine) as s:
        actions = set(s.scalars(select(AdminAuditLog.action)))
    assert {"backup.created", "backup.downloaded", "backup.verified"} <= actions


def test_operator_cli_verify_drill_and_stage_guards(engine, seeded, phase2_owner, settings, capsys):
    from flexvpn import backup_cli

    run = manual(engine, phase2_owner, settings)
    archive = str(settings.backup_root / run.archive_name)
    assert backup_cli.main(["verify", archive]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True
    assert backup_cli.main(["drill", archive]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["mismatches"] == [] and report["ledger_matches"] is True
    with engine.connect() as connection:
        leftover = connection.scalar(
            text("SELECT count(*) FROM pg_database WHERE datname LIKE 'flexvpn_restore_drill_%'")
        )
    assert leftover == 0  # the disposable drill database was dropped
    live = engine.url.database
    with pytest.raises(SystemExit):  # wrong confirmation: nothing happens
        backup_cli.main(
            ["stage", archive, "--database", "x_new", "--files-root", "/tmp", "--confirm", "00"]
        )
    with pytest.raises(SystemExit):
        backup_cli.create_database(settings, live)  # never restore over the live database
    with Session(engine) as s:
        assert s.scalar(select(func.count()).where(BackupRun.trigger == "emergency")) == 0


def test_a_backup_held_by_history_retention_is_neither_removed_nor_counted(
    engine, seeded, phase2_owner, settings
):
    """Issue #102: the backup guarding the history-retention backlog survives backup retention
    until data_retention releases it, and does not take a regular backup's place."""
    policy(engine, phase2_owner, retention_count=1)
    held = manual(engine, phase2_owner, settings)
    with Session(engine) as s, s.begin():
        s.get(BackupRun, held.id).retention_hold = True
    second = manual(engine, phase2_owner, settings)
    third = manual(engine, phase2_owner, settings)
    with Session(engine) as s:
        assert s.get(BackupRun, held.id).state == "succeeded"
        assert s.get(BackupRun, second.id).state == "deleted"  # the one regular slot moved on
        assert s.get(BackupRun, third.id).state == "succeeded"
    assert (settings.backup_root / held.archive_name).exists()
