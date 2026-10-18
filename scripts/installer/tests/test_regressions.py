"""Regressions found by the disposable GitHub Actions installation."""

import os
import re
import subprocess
from pathlib import Path

import pytest

from flexvpn_ops import health, install, preflight, proxy, system
from flexvpn_ops.system import Runner


def test_probe_labels_distinguish_choice_warning_and_failure() -> None:
    assert health.Probe("bot", True, "stopped by choice", info=True).label == "INFO"
    assert health.Probe("bot", False, "cannot reach Telegram").label == "WARN"
    assert health.Probe("https-admin", False, "no certificate").label == "WARN"
    assert health.Probe("api", False, "not ready").label == "FAIL"
    result = health.Health()
    result.add("containers", True, "ok")
    result.add("bot", True, "stopped by choice", info=True)
    assert result.core_ok and result.all_ok


@pytest.mark.parametrize(("installed", "expected"), [(False, "FAIL"), (True, "PASS")])
def test_disk_threshold_depends_on_installation_state(
    monkeypatch: pytest.MonkeyPatch, ui, tmp_path: Path, installed: bool, expected: str
) -> None:
    # 8.9 GB free: too little to build images, plenty for an installed instance.
    monkeypatch.setattr(system, "disk_free", lambda path: (int(8.9 * 1024**3), 1_000_000))
    plan = preflight.Plan(instance="demo", base_dir=tmp_path / "opt" / "demo", resume=installed, installed=installed)
    report = preflight.run(Runner(ui), plan, network_checks=False)
    statuses = {check.status for check in report.checks if check.id.startswith("disk:")}
    # Installed: 8.9 GB is above the 2 GB minimum and above the 5 GB recommendation.
    assert statuses == {expected}


def test_installed_instance_still_fails_on_genuinely_low_disk(
    monkeypatch: pytest.MonkeyPatch, ui, tmp_path: Path
) -> None:
    monkeypatch.setattr(system, "disk_free", lambda path: (int(1.5 * 1024**3), 1_000_000))
    plan = preflight.Plan(instance="demo", base_dir=tmp_path / "x" / "demo", resume=True, installed=True)
    report = preflight.run(Runner(ui), plan, network_checks=False)
    assert {c.status for c in report.checks if c.id.startswith("disk:")} == {"FAIL"}


def test_reading_the_source_checkout_never_rewrites_its_index(
    monkeypatch: pytest.MonkeyPatch, ui, tmp_path: Path
) -> None:
    repo = tmp_path / "checkout"
    repo.mkdir()
    git = ["git", "-c", "user.email=t@example.test", "-c", "user.name=t", "-C", str(repo)]
    subprocess.run([*git, "init", "-q"], check=True)
    (repo / "compose.yaml").write_text("services: {}\n")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "init"], check=True)
    # A changed mtime makes a plain `git status` refresh and rewrite the index.
    os.utime(repo / "compose.yaml", (1, 1))
    index = repo / ".git" / "index"
    before = (index.stat().st_mtime_ns, index.stat().st_ino)
    monkeypatch.setattr(install, "SOURCE_ROOT", repo)
    commit, _, _, _ = install.source_revision(Runner(ui))
    assert len(commit) == 40
    assert (index.stat().st_mtime_ns, index.stat().st_ino) == before


@pytest.mark.parametrize(
    ("port80", "port443", "expected"),
    [
        ([], [], "caddy"),
        ([], ["xray"], "caddy-alt-port"),
        (["caddy"], ["xray"], "caddy-alt-port"),
        (["haproxy"], ["xray"], "manual"),
        (["nginx"], ["nginx"], "nginx"),
    ],
)
def test_proxy_recommendation_never_displaces_port_owners(
    monkeypatch: pytest.MonkeyPatch, port80: list[str], port443: list[str], expected: str
) -> None:
    from flexvpn_ops import ports

    listeners = [ports.Listener("0.0.0.0", 80, 1, port80)] if port80 else []
    listeners += [ports.Listener("0.0.0.0", 443, 2, port443)] if port443 else []
    monkeypatch.setattr(preflight.system, "which", lambda name: f"/usr/bin/{name}")
    report = preflight.Report()
    preflight._web_ports(listeners, set(port80 + port443), preflight.Plan(), report)
    assert report.facts["proxy_recommendation"] == expected


def test_nginx_ipv6_listener_only_when_the_host_supports_ipv6(instance) -> None:
    # Regression: an unconditional `listen [::]` made `nginx -t` fail on hosts without IPv6.
    instance.settings["proxy"] = {
        "mode": "nginx",
        "https_port": 8443,
        "admin_cert": "/c/a.crt",
        "admin_key": "/c/a.key",
        "payment_cert": "/c/p.crt",
        "payment_key": "/c/p.key",
    }
    without = proxy.render_nginx(instance, ipv6=False)
    assert "listen [::]" not in without and without.count("listen 8443 ssl;") == 2
    with_v6 = proxy.render_nginx(instance, ipv6=True)
    assert with_v6.count("listen [::]:8443 ssl;") == 2


def test_server_tools_are_english_only() -> None:
    # The installer and manager must never show Persian/Arabic-script text to the operator.
    root = Path(__file__).resolve().parents[1]
    sources = [*root.joinpath("flexvpn_ops").glob("*.py"), root / "main.py"]
    sources += [root.parents[0] / "install.sh", root.parents[0] / "preflight.sh"]
    arabic_script = re.compile("[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")
    offenders = [
        f"{path.name}:{number}"
        for path in sources
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if arabic_script.search(line)
    ]
    assert len(sources) > 10 and not offenders


def test_long_running_bot_is_not_reported_as_unconfirmed_polling() -> None:
    """P5 Part 3 (C08): aiogram logs "Run polling" once; the 10-minute heartbeat keeps a
    healthy bot confirmed after the 30-minute log window, and a later problem still wins."""
    from types import SimpleNamespace

    from flexvpn_ops import health

    class Logs:
        def __init__(self, text: str) -> None:
            self.text = text

        def run(self, *args: object, **kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(stdout=self.text, stderr="")

    beat = "INFO flexvpn.bot Polling heartbeat for bot @shop_bot\n"
    assert health.bot_log_state(Logs(beat)) == (True, "polling as @shop_bot")  # type: ignore[arg-type]
    assert health.bot_log_state(Logs("")) == (False, "no polling confirmation in recent logs")  # type: ignore[arg-type]
    problem = next(iter(health.BOT_PROBLEMS))
    ok, _ = health.bot_log_state(Logs(beat + problem + "\n"))  # type: ignore[arg-type]
    assert not ok
