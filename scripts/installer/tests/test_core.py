import ast
import io
import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from conftest import SECOND_TOKEN, SYNTHETIC_TOKEN
from flexvpn_ops import manifest, ports, prereqs, telegram
from flexvpn_ops.ui import UI, NeedsInput

FIXTURES = Path(__file__).parent / "fixtures"
PACKAGE = Path(__file__).resolve().parents[1] / "flexvpn_ops"


# -- ports ----------------------------------------------------------------------------------

TCP = """  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 0100007F:1F40 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 1001 1 0
   1: 00000000:0050 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 1002 1 0
   2: 0A00000A:01BB 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 1003 1 0
   3: 0100007F:3E80 0100007F:9C40 01 00000000:00000000 00:00000000 00000000     0        0 1004 1 0
"""
TCP6 = """  sl  local_address                         remote_address                        st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 00000000000000000000000000000000:1538 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 1005 1 0
"""


def fake_proc(tmp_path: Path) -> Path:
    proc = tmp_path / "proc"
    (proc / "net").mkdir(parents=True)
    (proc / "net" / "tcp").write_text(TCP)
    (proc / "net" / "tcp6").write_text(TCP6)
    (proc / "net" / "udp").write_text("  sl  local_address\n   0: 00000000:01BB 00000000:0000 07\n")
    process = proc / "4242"
    (process / "fd").mkdir(parents=True)
    (process / "comm").write_text("xray\n")
    os.symlink("socket:[1003]", process / "fd" / "3")
    return proc


def test_listeners_decoded_from_proc(tmp_path: Path) -> None:
    listeners = ports.tcp_listeners(fake_proc(tmp_path))
    found = {(lsn.address, lsn.port) for lsn in listeners}
    assert found == {("127.0.0.1", 8000), ("0.0.0.0", 80), ("10.0.0.10", 443), ("::", 5432)}
    owner = next(lsn for lsn in listeners if lsn.port == 443)
    assert owner.processes == ["xray"] and owner.scope == "address 10.0.0.10"
    assert ports.udp_bound(443, fake_proc(tmp_path / "again"))


def test_conflict_rules_distinguish_specific_addresses(tmp_path: Path) -> None:
    listeners = ports.tcp_listeners(fake_proc(tmp_path))
    assert ports.conflicts(listeners, 8000)  # same loopback address
    assert ports.conflicts(listeners, 80)  # wildcard
    assert ports.conflicts(listeners, 5432)  # IPv6 wildcard
    assert not ports.conflicts(listeners, 443)  # bound to another specific address
    assert ports.conflicts(listeners, 443, "0.0.0.0")
    assert not ports.conflicts(listeners, 16000)  # established connection, not a listener


# -- Docker repository key ------------------------------------------------------------------


def test_docker_key_fingerprint_verified_without_gpg() -> None:
    armored = (FIXTURES / "docker-release-key.asc").read_text()
    assert prereqs.openpgp_fingerprint(armored) == prereqs.DOCKER_KEY_FINGERPRINT


@pytest.mark.parametrize(
    "payload", ["not a key", "-----BEGIN PGP PUBLIC KEY BLOCK-----\n\nAAAA\n-----END PGP PUBLIC KEY BLOCK-----"]
)
def test_malformed_keys_refused(payload: str) -> None:
    with pytest.raises((prereqs.PrereqError, ValueError)):
        prereqs.openpgp_fingerprint(payload)


def test_tampered_key_changes_fingerprint() -> None:
    lines = (FIXTURES / "docker-release-key.asc").read_text().splitlines()
    index = next(i for i, line in enumerate(lines) if len(line) > 60 and i > 3)
    lines[index] = lines[index][:-4] + ("AAAA" if not lines[index].endswith("AAAA") else "BBBB")
    assert prereqs.openpgp_fingerprint("\n".join(lines)) != prereqs.DOCKER_KEY_FINGERPRINT


# -- terminal UI ----------------------------------------------------------------------------


def test_secrets_are_redacted_in_output_and_log(tmp_path: Path) -> None:
    stream = io.StringIO()
    ui = UI(interactive=False, color=False, stream=stream)
    ui.open_log(tmp_path / "state" / "ops.log")
    ui.redact.add(SYNTHETIC_TOKEN)
    ui.write(f"token={SYNTHETIC_TOKEN}")
    ui.close_log()
    log = (tmp_path / "state" / "ops.log").read_text()
    assert SYNTHETIC_TOKEN not in stream.getvalue() + log
    assert "[REDACTED]" in stream.getvalue()
    assert (tmp_path / "state" / "ops.log").stat().st_mode & 0o777 == 0o600


def test_prompts_refuse_in_non_interactive_mode(ui: UI) -> None:
    for prompt in (lambda: ui.ask("Name"), lambda: ui.ask_secret("Token"), lambda: ui.confirm("Go?")):
        with pytest.raises(NeedsInput):
            prompt()
    with pytest.raises(NeedsInput):
        ui.type_to_confirm("main", "Destructive")


def test_secret_prompt_is_hidden_and_never_logged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stream = io.StringIO()
    ui = UI(interactive=True, color=False, stream=stream)
    ui.open_log(tmp_path / "ops.log")
    monkeypatch.setattr("getpass.getpass", lambda prompt: SYNTHETIC_TOKEN)
    assert ui.ask_secret("Bot token") == SYNTHETIC_TOKEN
    ui.close_log()
    assert SYNTHETIC_TOKEN not in (tmp_path / "ops.log").read_text() + stream.getvalue()


def test_typed_confirmation_defaults_to_abort(monkeypatch: pytest.MonkeyPatch) -> None:
    ui = UI(interactive=True, color=False, stream=io.StringIO())
    for answer, expected in (("", False), ("MAIN", False), ("yes", False), ("main", True)):
        monkeypatch.setattr("builtins.input", lambda prompt, a=answer: a)
        assert ui.type_to_confirm("main", "x") is expected


PERSIAN_OR_ARABIC = re.compile("[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")


def test_server_tools_contain_no_persian_or_arabic_strings() -> None:
    """The server-side installer and manager are English-only by requirement."""
    for path in [
        *PACKAGE.rglob("*.py"),
        PACKAGE.parent / "main.py",
        PACKAGE.parents[1] / "install.sh",
        PACKAGE.parents[1] / "preflight.sh",
    ]:
        assert not PERSIAN_OR_ARABIC.search(path.read_text(encoding="utf-8")), path


def test_all_user_visible_literals_are_ascii() -> None:
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert node.value.isascii(), f"{path.name}: {node.value[:40]!r}"


# -- Telegram -----------------------------------------------------------------------------


class FakeTelegram(BaseHTTPRequestHandler):
    calls: list[str] = []
    webhook = ""
    bots = {SYNTHETIC_TOKEN: (123456789, "FlexTestBot"), SECOND_TOKEN: (223456789, "FlexShopBot")}
    started_chats: set[int] = {100000001}

    def log_message(self, *args: object) -> None:
        pass

    def _reply(self, status: int, payload: dict[str, object]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self) -> None:
        match = re.fullmatch(r"/bot([^/]+)/(\w+)", self.path)
        assert match
        token, method = match.groups()
        self.calls.append(method)
        if token not in self.bots:
            self._reply(401, {"ok": False, "error_code": 401, "description": "Unauthorized"})
        elif method == "getMe":
            bot_id, username = self.bots[token]
            self._reply(200, {"ok": True, "result": {"id": bot_id, "is_bot": True, "username": username}})
        elif method == "getWebhookInfo":
            self._reply(200, {"ok": True, "result": {"url": self.webhook, "pending_update_count": 0}})
        elif method == "sendMessage":
            length = int(self.headers.get("Content-Length", 0))
            fields = dict(item.split("=", 1) for item in self.rfile.read(length).decode().split("&"))
            if int(fields["chat_id"]) in self.started_chats:
                self._reply(200, {"ok": True, "result": {"message_id": 1}})
            else:
                self._reply(403, {"ok": False, "description": "Forbidden: bot can't initiate conversation with a user"})
        else:
            self._reply(404, {"ok": False, "description": "Not Found"})

    do_GET = _handle
    do_POST = _handle


@pytest.fixture
def fake_api(monkeypatch: pytest.MonkeyPatch):
    server = HTTPServer(("127.0.0.1", 0), FakeTelegram)
    FakeTelegram.calls = []
    FakeTelegram.webhook = ""
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("FLEXVPN_OPS_TELEGRAM_API", f"http://127.0.0.1:{server.server_port}")
    yield FakeTelegram
    server.shutdown()


def test_telegram_checks_use_only_safe_methods(fake_api) -> None:
    assert telegram.get_me(SYNTHETIC_TOKEN).data["username"] == "FlexTestBot"
    assert telegram.webhook_info(SYNTHETIC_TOKEN).data["url"] == ""
    assert telegram.send_message(SYNTHETIC_TOKEN, 100000001, "test").ok
    refused = telegram.send_message(SYNTHETIC_TOKEN, 100000002, "test")
    assert refused.kind == "forbidden" and "START" in telegram.explain(refused, action="Test")
    rejected = telegram.get_me("999:" + "B" * 35)
    assert rejected.kind == "unauthorized"
    assert "getUpdates" not in fake_api.calls


def test_telegram_unreachable_reports_without_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FLEXVPN_OPS_TELEGRAM_API", "http://127.0.0.1:9")
    result = telegram.get_me(SYNTHETIC_TOKEN)
    assert result.kind == "unreachable" and SYNTHETIC_TOKEN not in result.detail


def test_only_loopback_api_override_is_honored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FLEXVPN_OPS_TELEGRAM_API", "https://evil.example.com")
    assert telegram.api_base() == telegram.DEFAULT_API


# -- manifest -----------------------------------------------------------------------------


def test_manifest_is_private_atomic_and_locked(instance, registry: Path) -> None:
    instance.state_dir.mkdir(parents=True)
    instance.save()
    assert instance.manifest_path.stat().st_mode & 0o777 == 0o600
    manifest.register(instance)
    loaded = manifest.load_registered("demo")
    assert loaded.instance_id == instance.instance_id
    with loaded.lock():
        with pytest.raises(manifest.ManifestError):
            with instance.lock():
                pass


def test_manifest_refuses_symlink_and_newer_schema(instance, tmp_path: Path) -> None:
    target = tmp_path / "elsewhere.json"
    target.write_text("{}")
    instance.state_dir.mkdir(parents=True)
    instance.manifest_path.symlink_to(target)
    with pytest.raises(manifest.ManifestError):
        instance.save()
    instance.manifest_path.unlink()
    instance.data["schema"] = 99
    instance.save()
    with pytest.raises(manifest.ManifestError):
        manifest.load(instance.manifest_path)


def test_manifest_writable_by_others_is_refused(instance) -> None:
    instance.state_dir.mkdir(parents=True)
    instance.save()
    instance.manifest_path.chmod(0o666)
    with pytest.raises(manifest.ManifestError):
        manifest.load(instance.manifest_path)


def test_registry_mismatch_is_refused(instance, registry: Path) -> None:
    instance.state_dir.mkdir(parents=True)
    instance.save()
    manifest.write_private_json(
        registry / "demo.json", {"instance": "demo", "instance_id": "other", "base_dir": str(instance.base_dir)}
    )
    with pytest.raises(manifest.ManifestError):
        manifest.load_registered("demo")


def test_second_instance_cannot_reuse_a_bot(instance, registry: Path) -> None:
    from flexvpn_ops import install

    instance.state_dir.mkdir(parents=True)
    instance.save()
    manifest.register(instance)
    with pytest.raises(ValueError, match="already used by FlexVPN instance 'demo'"):
        install.check_bot_unused(SYNTHETIC_TOKEN)
    assert install.check_bot_unused(SECOND_TOKEN) == SECOND_TOKEN


def test_prerequisite_record_survives_aborted_runs(registry: Path) -> None:
    prereqs._record(["curl", "docker-ce"], ["/etc/apt/sources.list.d/docker.list"])
    prereqs._record(["caddy", "curl"], [])
    data = prereqs.recorded()
    assert data["packages"] == ["caddy", "curl", "docker-ce"]
    assert data["files"] == ["/etc/apt/sources.list.d/docker.list"]
    assert prereqs.record_path().stat().st_mode & 0o777 == 0o600


def test_unsupported_distribution_gets_no_automatic_installation(monkeypatch: pytest.MonkeyPatch, ui) -> None:
    from flexvpn_ops import docker, system
    from flexvpn_ops.system import OsInfo, Runner

    monkeypatch.setattr(
        system, "os_info", lambda root=Path("/"): OsInfo("debian", "12", "Debian GNU/Linux 12", "bookworm", "")
    )
    monkeypatch.setattr(prereqs.system, "os_info", system.os_info)
    monkeypatch.setattr(docker, "inspect_docker", lambda runner: docker.DockerState(False, False, "", "", "missing"))
    monkeypatch.setattr(prereqs.system, "which", lambda name: None)
    plan = prereqs.plan(Runner(ui))
    assert plan.empty and plan.blockers and "not a verified distribution" in plan.blockers[0]


def test_busy_or_interrupted_package_manager_refuses(monkeypatch: pytest.MonkeyPatch, ui) -> None:
    from flexvpn_ops.system import Runner

    plan = prereqs.PrereqPlan([prereqs.Action("Install curl", ("curl",))])
    monkeypatch.setattr(prereqs.system, "package_manager_busy", lambda: ["unattended-upgr"])
    with pytest.raises(prereqs.PrereqError, match="unattended-upgrades"):
        prereqs.execute(Runner(ui), ui, plan)
    monkeypatch.setattr(prereqs.system, "package_manager_busy", lambda: [])
    monkeypatch.setattr(prereqs.system, "dpkg_interrupted", lambda: True)
    with pytest.raises(prereqs.PrereqError, match="dpkg --audit"):
        prereqs.execute(Runner(ui), ui, plan)
