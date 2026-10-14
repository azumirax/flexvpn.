import io
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

from flexvpn_ops import backup, manifest, proxy, uninstall, update
from flexvpn_ops.system import Runner


def fake_tool(directory: Path, name: str, script: str) -> None:
    directory.mkdir(exist_ok=True)
    path = directory / name
    path.write_text("#!/bin/sh\n" + script + "\n")
    path.chmod(0o755)


@pytest.fixture
def caddy_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, instance):
    etc = tmp_path / "etc-caddy"
    etc.mkdir()
    (etc / "Caddyfile").write_text('# operator\'s existing configuration\nshop.example.org {\n\trespond "hi"\n}\n')
    bin_dir = tmp_path / "bin"
    # Fake caddy: validation fails when the marker file exists; reload records the call.
    fake_tool(
        bin_dir,
        "caddy",
        f'[ "$1" = validate ] && [ -e {tmp_path}/fail ] && {{ echo "Error: bad site"; exit 1; }}; echo "$@" >> {tmp_path}/calls; exit 0',
    )
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setattr(proxy, "CADDY_DIR", etc)
    monkeypatch.setattr(proxy.system, "systemd_running", lambda: False)
    # Hermetic: the service-account behaviour is covered by test_caddy_access.py.
    monkeypatch.setenv("FLEXVPN_OPS_CADDY_USER", "root")
    monkeypatch.setattr(proxy, "CADDY_ADMIN", "http://127.0.0.1:9")
    instance.state_dir.mkdir(parents=True)
    return etc


def test_caddy_integration_is_scoped_and_validated(caddy_env: Path, instance, ui, tmp_path: Path) -> None:
    original = (caddy_env / "Caddyfile").read_text()
    assert proxy.apply(instance, Runner(ui), ui) == "applied"
    caddyfile = (caddy_env / "Caddyfile").read_text()
    assert caddyfile.startswith(original)  # existing sites untouched
    assert caddyfile.count("import ") == 1 and proxy.IMPORT_MARKER in caddyfile
    snippet = (caddy_env / "flexvpn.d" / "demo.caddy").read_text()
    assert "admin.example.test {" in snippet and "reverse_proxy 127.0.0.1:18000" in snippet
    assert "validate" in (tmp_path / "calls").read_text() and "reload" in (tmp_path / "calls").read_text()
    # Re-applying is idempotent: no second import line.
    proxy.apply(instance, Runner(ui), ui)
    assert (caddy_env / "Caddyfile").read_text().count("import ") == 1


def test_caddy_validation_failure_rolls_back_everything(caddy_env: Path, instance, ui, tmp_path: Path) -> None:
    original = (caddy_env / "Caddyfile").read_text()
    (tmp_path / "fail").touch()
    with pytest.raises(proxy.ProxyError, match="rolled back"):
        proxy.apply(instance, Runner(ui), ui)
    assert (caddy_env / "Caddyfile").read_text() == original
    assert not (caddy_env / "flexvpn.d" / "demo.caddy").exists()
    assert "reload" not in (tmp_path / "calls").read_text() if (tmp_path / "calls").exists() else True


def test_caddy_refuses_foreign_file_with_same_name(caddy_env: Path, instance, ui) -> None:
    (caddy_env / "flexvpn.d").mkdir()
    (caddy_env / "flexvpn.d" / "demo.caddy").write_text("operator content\n")
    with pytest.raises(proxy.ProxyError, match="does not belong"):
        proxy.apply(instance, Runner(ui), ui)
    assert (caddy_env / "flexvpn.d" / "demo.caddy").read_text() == "operator content\n"


def test_proxy_removal_only_removes_owned_file_and_unused_import(caddy_env: Path, instance, ui) -> None:
    runner = Runner(ui)
    proxy.apply(instance, runner, ui)
    other = caddy_env / "flexvpn.d" / "second.caddy"
    other.write_text("# another FlexVPN instance\n")
    proxy.remove(instance, runner, ui)
    assert not (caddy_env / "flexvpn.d" / "demo.caddy").exists()
    assert other.exists() and "import " in (caddy_env / "Caddyfile").read_text()
    other.unlink()
    # Last instance: the import line goes too (re-apply then remove).
    proxy.apply(instance, runner, ui)
    proxy.remove(instance, runner, ui)
    caddyfile = (caddy_env / "Caddyfile").read_text()
    assert "import " not in caddyfile and proxy.IMPORT_MARKER not in caddyfile
    assert "shop.example.org" in caddyfile


def test_nginx_requires_inclusion_and_rolls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, instance, ui) -> None:
    etc = tmp_path / "etc-nginx"
    (etc / "conf.d").mkdir(parents=True)
    certs = {}
    for name in ("admin_cert", "admin_key", "payment_cert", "payment_key"):
        certs[name] = str(tmp_path / f"{name}.pem")
        Path(certs[name]).write_text("synthetic")
    instance.settings["proxy"] = {"mode": "nginx", "https_port": 443, **certs}
    bin_dir = tmp_path / "bin"
    # nginx -T output does not mention the file: conf.d is not included.
    fake_tool(bin_dir, "nginx", "exit 0")
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setattr(proxy, "NGINX_DIR", etc)
    monkeypatch.setattr(proxy.system, "systemd_running", lambda: False)
    instance.state_dir.mkdir(parents=True)
    with pytest.raises(proxy.ProxyError, match="does not include"):
        proxy.apply(instance, Runner(ui), ui)
    assert not (etc / "conf.d" / "flexvpn-demo.conf").exists()
    conf = etc / "conf.d" / "flexvpn-demo.conf"
    fake_tool(bin_dir, "nginx", f'[ "$1" = -T ] && echo "# configuration file {conf}:"; exit 0')
    assert proxy.apply(instance, Runner(ui), ui) == "applied"
    text = conf.read_text()
    assert "location /webhooks/sms/" in text and "proxy_pass http://127.0.0.1:13001;" in text
    assert "listen 443 ssl;" in text and certs["admin_cert"] in text


def test_manual_mode_writes_snippets_without_touching_system(instance, ui, tmp_path: Path) -> None:
    instance.settings["proxy"] = {"mode": "manual", "https_port": 8443}
    instance.state_dir.mkdir(parents=True)
    assert proxy.apply(instance, Runner(ui), ui) == "manual"
    caddy = (instance.proxy_dir / "Caddyfile.snippet").read_text()
    assert "admin.example.test:8443 {" in caddy
    assert (instance.proxy_dir / "nginx.conf.snippet").stat().st_mode & 0o777 == 0o600


# -- uninstall and backup path safety ---------------------------------------------------------


def test_purge_deletes_only_known_children(instance, ui, registry: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = instance.base_dir
    (base / "app" / "nested").mkdir(parents=True)
    (base / "instance.env").write_text("x")
    (base / "operator-notes.txt").write_text("keep me")
    instance.state_dir.mkdir(parents=True)
    instance.save()
    manifest.register(instance)
    runner = Runner(ui)
    monkeypatch.setattr(uninstall, "_ids", lambda *args: [])
    monkeypatch.setattr(uninstall, "_foreign_project_containers", lambda *args: [])
    items, remaining = uninstall.plan(instance, runner, ui, purge=True, include_backups=False)
    assert any(str(base) in item.description for item in items)
    assert uninstall.execute(instance, ui, items, purge=True) == 0
    assert (base / "operator-notes.txt").read_text() == "keep me"
    assert not (base / "app").exists() and not (base / "state").exists()
    assert "demo" not in manifest.registered()


def test_purge_skips_symlinked_base_dir(instance, ui, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / "important").write_text("data")
    instance.base_dir.parent.mkdir(parents=True)
    instance.base_dir.symlink_to(real)
    monkeypatch.setattr(uninstall, "_ids", lambda *args: [])
    monkeypatch.setattr(uninstall, "_foreign_project_containers", lambda *args: [])
    items, _ = uninstall.plan(instance, Runner(ui), ui, purge=True, include_backups=False)
    assert any(item.action is None and "SKIP" in item.description for item in items)
    assert (real / "important").exists()


def test_backup_deletion_refuses_paths_outside_backup_dir(instance, tmp_path: Path) -> None:
    outside = tmp_path / "20260101T000000Z-manual"
    outside.mkdir()
    with pytest.raises(backup.BackupError):
        backup._remove_snapshot(instance, backup.Snapshot(outside, {}))
    assert outside.exists()


def _tar(path: Path, members: dict[str, bytes]) -> None:
    with tarfile.open(path, "w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


@pytest.mark.parametrize("name", ["../escape", "/etc/passwd", "a/../../b"])
def test_archive_traversal_is_refused(tmp_path: Path, name: str) -> None:
    archive = tmp_path / "files.tar.gz"
    _tar(archive, {"./ok": b"1", name: b"2"})
    with pytest.raises(backup.BackupError):
        backup._safe_members(archive)


def test_import_refuses_traversal_and_multiple_roots(instance, ui, tmp_path: Path) -> None:
    instance.backup_dir.mkdir(parents=True)
    bad = tmp_path / "bad.tar.gz"
    _tar(bad, {"20260101T000000Z-manual/metadata.json": b"{}", "20260101T000000Z-manual/../../x": b"!"})
    with pytest.raises(backup.BackupError):
        backup.import_archive(instance, bad, ui)
    two = tmp_path / "two.tar.gz"
    _tar(two, {"20260101T000000Z-manual/a": b"1", "20260102T000000Z-manual/b": b"2"})
    with pytest.raises(backup.BackupError):
        backup.import_archive(instance, two, ui)
    assert list(instance.backup_dir.iterdir()) == []


# -- update source and version rules ----------------------------------------------------------


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=t@example.test", "-c", "user.name=t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def repos(tmp_path: Path, instance, monkeypatch: pytest.MonkeyPatch):
    origin = tmp_path / "origin"
    origin.mkdir()
    git("init", "-q", "-b", "main", cwd=origin)
    (origin / "file").write_text("1")
    git("add", ".", cwd=origin)
    git("commit", "-q", "-m", "one", cwd=origin)
    first = git("rev-parse", "HEAD", cwd=origin)
    git("clone", "-q", str(origin), str(instance.app_dir), cwd=tmp_path)
    instance.data["source"].update(commit=first, repository=str(origin))
    monkeypatch.setattr(update, "OFFICIAL_REPOSITORY", str(origin))
    return origin, first


def test_update_refuses_unofficial_origin(repos, instance, ui) -> None:
    git("remote", "set-url", "origin", "https://example.invalid/fork.git", cwd=instance.app_dir)
    with pytest.raises(update.UpdateError, match="unverified source"):
        update.fetch(instance, Runner(ui))


def test_update_channels_and_downgrade_refusal(repos, instance, ui) -> None:
    origin, first = repos
    runner = Runner(ui)
    update.fetch(instance, runner)
    target, message = update.resolve_target(instance, runner, "stable", None)
    assert target is None and "No stable release" in message
    (origin / "file").write_text("2")
    git("commit", "-qam", "two", cwd=origin)
    second = git("rev-parse", "HEAD", cwd=origin)
    git("tag", "v1.0.0", cwd=origin)
    (origin / "file").write_text("3")
    git("commit", "-qam", "three", cwd=origin)
    update.fetch(instance, runner)
    target, _ = update.resolve_target(instance, runner, "stable", None)
    assert target is not None and target.commit == second and target.label == "v1.0.0"
    target, _ = update.resolve_target(instance, runner, "main", None)
    assert target is not None and target.channel == "main"
    # Installed at the release: the earlier commit is a downgrade.
    instance.data["source"]["commit"] = second
    target, message = update.resolve_target(instance, runner, "stable", first)
    assert target is None and "not a newer version" in message
    target, message = update.resolve_target(instance, runner, "stable", "deadbeef")
    assert target is None and "not found" in message
