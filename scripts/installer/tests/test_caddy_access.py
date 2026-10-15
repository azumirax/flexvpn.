"""U03: the Caddy service account must read the FlexVPN site file without any manual chmod.

The checks run against a non-root identity (`nobody`) on real files with real modes. The
directory chain is created under a world-traversable temporary directory so only the modes the
tests set decide the outcome.
"""

import json
import os
import shutil
import stat
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from flexvpn_ops import manifest, proxy, update
from flexvpn_ops.system import Runner

NOBODY = proxy.Identity("nobody", 65534, {65534})


def tool(directory: Path, name: str, script: str) -> None:
    directory.mkdir(exist_ok=True)
    path = directory / name
    path.write_text("#!/bin/sh\n" + script + "\n")
    path.chmod(0o755)


@pytest.fixture
def base() -> Path:
    path = Path(tempfile.mkdtemp(dir="/tmp", prefix="flexvpn-caddy-"))
    path.chmod(0o755)
    yield path
    for item in [path, *path.rglob("*")]:
        if item.is_dir() and not item.is_symlink():
            item.chmod(0o755)
    shutil.rmtree(path)


@pytest.fixture
def caddy(base: Path, monkeypatch: pytest.MonkeyPatch, instance):
    etc = base / "etc-caddy"
    etc.mkdir(mode=0o755)
    etc.chmod(0o755)
    caddyfile = etc / "Caddyfile"
    caddyfile.write_text('# operator site\nshop.example.org {\n\trespond "hi"\n}\n')
    caddyfile.chmod(0o640)
    calls = base / "calls"
    # validate: fails with the `fail` marker. reload: fails with `reload-fail` (`reload-fail-once`
    # only the first time) and records the loaded site files. adapt: prints the hosts of the readable
    # site files, except those listed in `hidden` (what a service account that cannot read them sees).
    tool(
        base / "bin",
        "caddy",
        f"""echo "$@" >> {calls}
case "$1" in
  validate) [ -e {base}/fail ] && {{ echo "Error: bad site"; exit 1; }}; exit 0;;
  reload) [ -e {base}/reload-fail-once ] && {{ rm {base}/reload-fail-once; echo "Error: loading new config: boom"; exit 1; }}
    [ -e {base}/reload-fail ] && {{ echo "Error: loading new config: boom"; exit 1; }}
    cat {etc}/Caddyfile {etc}/flexvpn.d/*.caddy > {base}/loaded 2>/dev/null; exit 0;;
  adapt) for f in {etc}/flexvpn.d/*.caddy; do grep -o '^[a-z0-9.-]*[.][a-z]*' "$f"; done | grep -vxF -f {base}/hidden | sed 's/.*/"&"/';;
esac
exit 0""",
    )
    (base / "hidden").write_text("\n")
    monkeypatch.setenv("PATH", f"{base / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setattr(proxy, "CADDY_DIR", etc)
    monkeypatch.setattr(proxy.system, "systemd_running", lambda: False)
    monkeypatch.setenv("FLEXVPN_OPS_CADDY_USER", "nobody")
    monkeypatch.setattr(proxy, "CADDY_ADMIN", "http://127.0.0.1:9")
    # Run the service-account adapt without switching users (the fake caddy decides what it sees).
    monkeypatch.setattr(proxy, "_as_service", lambda runner, identity, command: command)
    instance.state_dir.mkdir(parents=True)
    return etc


def mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def test_restrictive_site_directory_is_repaired_on_install(caddy: Path, instance, ui, base: Path) -> None:
    site = caddy / "flexvpn.d"
    site.mkdir()
    site.chmod(0o700)
    other_instance = site / "second.caddy"
    other_instance.write_text(
        "# FlexVPN instance second (x). Managed by the FlexVPN installer.\nsecond.example.test {\n}\n"
    )
    other_instance.chmod(0o600)
    private = site / "operator-notes.caddy"
    private.write_text("# not FlexVPN\n")
    private.chmod(0o600)
    assert proxy.access_problems(site / "demo.caddy", NOBODY)  # the reported failure, reproduced

    proxy.apply(instance, Runner(ui), ui)

    assert mode(site) == 0o755
    assert mode(site / "demo.caddy") == 0o644
    assert mode(other_instance) == 0o644  # another FlexVPN site file, also needed by the glob
    assert mode(private) == 0o600  # never touched
    assert mode(caddy / "Caddyfile") == 0o640  # shared file keeps its mode
    assert proxy.access_problems(site / "demo.caddy", NOBODY) == []
    assert "adapt" in (base / "calls").read_text()
    output = ui.out.getvalue()
    assert "mode 0700 -> 0755" in output and "validated as 'nobody'" in output
    # Idempotent: nothing left to repair.
    ui.out.truncate(0)
    proxy.apply(instance, Runner(ui), ui)
    assert "Repaired Caddy access" not in ui.out.getvalue()


def test_new_directory_is_accessible_under_a_restrictive_umask(caddy: Path, instance, ui) -> None:
    previous = os.umask(0o077)
    try:
        proxy.apply(instance, Runner(ui), ui)
    finally:
        os.umask(previous)
    assert mode(caddy / "flexvpn.d") == 0o755 and mode(caddy / "flexvpn.d" / "demo.caddy") == 0o644


def test_world_writable_site_directory_is_tightened(caddy: Path, instance, ui) -> None:
    (caddy / "flexvpn.d").mkdir()
    (caddy / "flexvpn.d").chmod(0o777)
    proxy.apply(instance, Runner(ui), ui)
    assert mode(caddy / "flexvpn.d") == 0o755


def test_untraversable_parent_is_reported_and_not_changed(caddy: Path, instance, ui) -> None:
    original = (caddy / "Caddyfile").read_text()
    caddy.chmod(0o700)
    try:
        with pytest.raises(proxy.ProxyError, match="nobody cannot enter .*etc-caddy.*rolled back"):
            proxy.apply(instance, Runner(ui), ui)
        assert mode(caddy) == 0o700  # outside FlexVPN's scope: reported, never changed
    finally:
        caddy.chmod(0o755)
    assert (caddy / "Caddyfile").read_text() == original
    assert not (caddy / "flexvpn.d" / "demo.caddy").exists()


def test_symlinked_site_directory_is_refused(caddy: Path, instance, ui, base: Path) -> None:
    target = base / "elsewhere"
    target.mkdir()
    target.chmod(0o700)
    (caddy / "flexvpn.d").symlink_to(target)
    with pytest.raises(proxy.ProxyError, match="not a real directory"):
        proxy.apply(instance, Runner(ui), ui)
    assert mode(target) == 0o700


def test_service_account_that_cannot_see_a_site_rolls_back(caddy: Path, instance, ui, base: Path) -> None:
    original = (caddy / "Caddyfile").read_text()
    (base / "hidden").write_text("pay.example.test\n")
    with pytest.raises(proxy.ProxyError, match="'nobody' cannot load the FlexVPN sites \\(pay.example.test missing\\)"):
        proxy.apply(instance, Runner(ui), ui)
    assert (caddy / "Caddyfile").read_text() == original
    assert not (caddy / "flexvpn.d" / "demo.caddy").exists()
    assert "reload" not in (base / "calls").read_text()


class Admin(BaseHTTPRequestHandler):
    body = "{}"

    def log_message(self, *args: object) -> None:
        pass

    def do_GET(self) -> None:  # noqa: N802
        data = self.body.encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def admin_api(monkeypatch: pytest.MonkeyPatch):
    server = HTTPServer(("127.0.0.1", 0), Admin)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(proxy, "CADDY_ADMIN", f"http://127.0.0.1:{server.server_port}")
    yield Admin
    server.shutdown()


def test_running_configuration_must_contain_both_sites(caddy: Path, instance, ui, admin_api) -> None:
    admin_api.body = json.dumps(
        {"apps": {"http": {"servers": {"srv0": {"routes": [{"match": [{"host": ["shop.example.org"]}]}]}}}}}
    )
    with pytest.raises(proxy.ProxyError, match="not serving admin.example.test, pay.example.test"):
        proxy.apply(instance, Runner(ui), ui)
    # Rolled back and reloaded: the operator's Caddyfile is served exactly as before.
    assert not (caddy / "flexvpn.d" / "demo.caddy").exists()
    assert "flexvpn.d" not in (caddy / "Caddyfile").read_text()
    assert "proxy_file" not in instance.owned and "caddy_import_added" not in instance.owned
    admin_api.body = json.dumps({"routes": [{"host": ["admin.example.test"]}, {"host": ["pay.example.test"]}]})
    proxy.apply(instance, Runner(ui), ui)


def _site_files(caddy: Path) -> dict[str, str]:
    return {item.name: item.read_text() for item in sorted((caddy / "flexvpn.d").glob("*"))}


def test_failed_reload_on_first_install_restores_the_previous_configuration(
    caddy: Path, instance, ui, base: Path
) -> None:
    original = (caddy / "Caddyfile").read_bytes()
    (caddy / "flexvpn.d").mkdir()
    other = caddy / "flexvpn.d" / "second.caddy"
    other.write_text("# FlexVPN instance second (x). Managed by the FlexVPN installer.\nsecond.example.test {\n}\n")
    (base / "reload-fail-once").touch()
    with pytest.raises(
        proxy.ProxyError,
        match="could not be reloaded .*boom.*previous Caddy configuration was restored; Caddy reloaded it",
    ):
        proxy.apply(instance, Runner(ui), ui)
    assert (caddy / "Caddyfile").read_bytes() == original
    assert mode(caddy / "Caddyfile") == 0o640
    assert _site_files(caddy) == {"second.caddy": other.read_text()}  # other sites untouched
    assert "proxy_file" not in instance.owned and "caddy_import_added" not in instance.owned
    assert manifest.load(instance.manifest_path).owned == instance.owned  # persisted
    # The restored configuration was the one loaded: the operator's site, no FlexVPN hosts.
    loaded = (base / "loaded").read_text()
    assert "shop.example.org" in loaded and "admin.example.test" not in loaded
    assert (base / "calls").read_text().count("reload") == 2


def test_failed_reload_on_update_restores_the_previous_site_file(caddy: Path, instance, ui, base: Path) -> None:
    runner = Runner(ui)
    proxy.apply(instance, runner, ui)
    caddyfile = (caddy / "Caddyfile").read_bytes()
    before = _site_files(caddy)
    owned = dict(instance.owned)
    instance.settings["admin_host"] = "admin2.example.test"
    (base / "reload-fail-once").touch()
    with pytest.raises(proxy.ProxyError, match="previous Caddy configuration was restored"):
        proxy.apply(instance, runner, ui)
    assert (caddy / "Caddyfile").read_bytes() == caddyfile  # import line kept: it was already there
    assert _site_files(caddy) == before and "admin.example.test" in before["demo.caddy"]
    assert instance.owned == owned
    assert "admin.example.test" in (base / "loaded").read_text()  # the previous sites run again


def test_restore_reload_failure_is_reported(caddy: Path, instance, ui, base: Path) -> None:
    original = (caddy / "Caddyfile").read_bytes()
    (base / "reload-fail").touch()
    with pytest.raises(proxy.ProxyError, match="restored; reloading it also failed .*boom.*systemctl reload caddy"):
        proxy.apply(instance, Runner(ui), ui)
    assert (caddy / "Caddyfile").read_bytes() == original
    assert not (caddy / "flexvpn.d" / "demo.caddy").exists()


def test_caddy_that_cannot_start_is_not_restarted_by_the_rollback(
    caddy: Path, instance, ui, base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # systemd host with Caddy stopped: `enable --now` fails, the files are restored, nothing reloads.
    systemctl = base / "systemctl-calls"
    tool(
        base / "bin",
        "systemctl",
        f"""echo "$@" >> {systemctl}
case "$1" in is-active) exit 3;; enable) echo "Job for caddy.service failed."; exit 1;; esac
exit 0""",
    )
    monkeypatch.setattr(proxy.system, "systemd_running", lambda: True)
    original = (caddy / "Caddyfile").read_bytes()
    with pytest.raises(proxy.ProxyError, match="Caddy is not running and will load the restored files"):
        proxy.apply(instance, Runner(ui), ui)
    assert (caddy / "Caddyfile").read_bytes() == original
    assert not (caddy / "flexvpn.d" / "demo.caddy").exists()
    assert systemctl.read_text().splitlines()[-3:] == [
        "is-active --quiet caddy",
        "enable --now caddy",
        "is-active --quiet caddy",
    ]


def test_update_and_repair_restore_access_without_manual_chmod(caddy: Path, instance, ui, base: Path) -> None:
    runner = Runner(ui)
    proxy.apply(instance, runner, ui)
    site = caddy / "flexvpn.d"
    site.chmod(0o700)  # tightened later, e.g. by a hardening script
    assert proxy.access_report(instance, runner)[0] == "FAIL"
    (base / "calls").write_text("")
    changes = proxy.ensure_access(instance, runner, ui)
    assert changes and mode(site) == 0o755
    assert "reload" in (base / "calls").read_text()
    assert proxy.access_report(instance, runner) == ("PASS", "readable by the Caddy service account 'nobody'")
    (base / "calls").write_text("")
    assert proxy.ensure_access(instance, runner, ui) == []
    assert "reload" not in (base / "calls").read_text()  # no needless reload
    # Repair re-runs proxy.apply, which repairs too; update calls ensure_access after the start.
    site.chmod(0o700)
    proxy.apply(instance, runner, ui)
    assert mode(site) == 0o755
    source = Path(update.__file__).read_text()
    assert "proxy.ensure_access(instance, runner, ui)" in source


def test_removal_keeps_caddyfile_mode(caddy: Path, instance, ui) -> None:
    runner = Runner(ui)
    proxy.apply(instance, runner, ui)
    proxy.remove(instance, runner, ui)
    assert mode(caddy / "Caddyfile") == 0o640
    assert "shop.example.org" in (caddy / "Caddyfile").read_text()


def test_permission_bits_follow_owner_group_other(tmp_path: Path) -> None:
    item = tmp_path / "x"
    item.write_text("")
    info = os.stat_result((0o100750, 0, 0, 1, 0, 33, 0, 0, 0, 0))
    assert proxy.allowed(info, proxy.Identity("caddy", 996, {995, 33}), 0o5)
    assert not proxy.allowed(info, proxy.Identity("caddy", 996, {995}), 0o4)
    assert proxy.allowed(info, proxy.Identity("root", 0, {0}), 0o7)
    owned = os.stat_result((0o100700, 0, 0, 1, 996, 995, 0, 0, 0, 0))
    assert proxy.allowed(owned, proxy.Identity("caddy", 996, {995}), 0o4)


def test_service_identity_comes_from_the_systemd_unit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ui) -> None:
    monkeypatch.delenv("FLEXVPN_OPS_CADDY_USER", raising=False)
    tool(tmp_path / "bin", "systemctl", 'printf "LoadState=loaded\\nUser=nobody\\n"')
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setattr(proxy.system, "systemd_running", lambda: True)
    identity = proxy.caddy_identity(Runner(ui))
    assert identity.user == "nobody" and identity.uid == 65534
    tool(tmp_path / "bin", "systemctl", 'printf "LoadState=loaded\\nUser=\\n"')
    assert proxy.caddy_identity(Runner(ui)).root  # a unit without User= runs as root
