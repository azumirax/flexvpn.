"""Issue #102: `flexvpn watch` alerts the owner once, reminds daily, reports recovery, survives
restarts and Telegram outages, and installs only its own systemd units."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from flexvpn_ops import watch

DAY = 24 * 3600


class Fake:
    def __init__(self, tmp: Path) -> None:
        self.states: dict[str, dict[str, str]] = {
            name: {"state": "running", "health": "healthy"} for name in watch.SERVICES
        }
        self.restarts: dict[str, int] = {name: 0 for name in watch.SERVICES}
        self.paths = {"backups": tmp}
        self.backup_row: str | None = '{"enabled": false}||'
        self.outbox = "0"
        self.status: dict[str, Any] | None = None
        self.expected = True

    def services(self) -> dict[str, dict[str, str]]:
        return self.states

    def restart_count(self, service: str) -> int | None:
        return self.restarts.get(service)

    def disks(self) -> dict[str, Path]:
        return self.paths

    def db_scalar(self, sql: str) -> str | None:
        return self.backup_row if "backup_runs" in sql else self.outbox

    def bot_status(self) -> dict[str, Any] | None:
        return self.status

    def bot_expected(self) -> bool:
        return self.expected


class Telegram:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.up = True

    def __call__(self, text: str) -> bool:
        if not self.up:
            return False
        self.sent.append(text)
        return True


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    # the test machine's own disk must not decide the outcome: 40% used unless a test says so
    monkeypatch.setattr(watch.shutil, "disk_usage", lambda path: SimpleNamespace(total=100, free=60, used=40))
    return Fake(tmp_path)


def test_one_alert_a_daily_reminder_and_one_recovery_across_restarts(instance, fake) -> None:
    telegram = Telegram()
    at = 1_800_000_000.0
    fake.states["worker"] = {"state": "running", "health": "unhealthy"}
    outcome = watch.run_once(instance, fake, telegram, at)
    assert outcome.active == ["container:worker"] and len(telegram.sent) == 1
    assert telegram.sent[0].startswith("Alert on demo: The worker container is unhealthy")
    # every 5 minutes for most of a day (state reloaded from disk each time): nothing new
    for step in range(1, 280):
        watch.run_once(instance, fake, telegram, at + step * 300)
    assert len(telegram.sent) == 1
    watch.run_once(instance, fake, telegram, at + DAY + 1)
    assert telegram.sent[-1].startswith("Still unresolved on demo") and len(telegram.sent) == 2
    fake.states["worker"] = {"state": "running", "health": "healthy"}
    watch.run_once(instance, fake, telegram, at + DAY + 300)
    watch.run_once(instance, fake, telegram, at + DAY + 600)
    assert telegram.sent[-1].startswith("Resolved on demo") and len(telegram.sent) == 3
    state = json.loads((instance.state_dir / watch.STATE_FILE).read_text())
    assert state["alerts"] == {} and state["queue"] == []
    assert oct((instance.state_dir / watch.STATE_FILE).stat().st_mode & 0o777) == "0o600"


def test_a_telegram_outage_queues_and_a_resolved_problem_is_not_reported_late(instance, fake):
    telegram = Telegram()
    telegram.up = False
    at = 1_800_000_000.0
    fake.states["db"] = {"state": "exited", "health": ""}
    outcome = watch.run_once(instance, fake, telegram, at)
    assert outcome.queued == 1 and telegram.sent == []
    fake.states["redis"] = {"state": "exited", "health": ""}
    watch.run_once(instance, fake, telegram, at + 300)
    # the db came back during the outage: its alert is dropped, the redis one is still due
    fake.states["db"] = {"state": "running", "health": "healthy"}
    telegram.up = True
    watch.run_once(instance, fake, telegram, at + 600)
    assert telegram.sent == ["Alert on demo: The redis container is exited."]


def test_disk_levels_raise_a_new_alert_only_when_worse(instance, fake, monkeypatch) -> None:
    telegram = Telegram()
    used = {"value": 85}

    def usage(path):
        return SimpleNamespace(total=100, free=100 - used["value"], used=used["value"])

    monkeypatch.setattr(watch.shutil, "disk_usage", usage)
    at = 1_800_000_000.0
    watch.run_once(instance, fake, telegram, at)
    used["value"] = 88
    watch.run_once(instance, fake, telegram, at + 300)
    assert len(telegram.sent) == 1 and "85% full" in telegram.sent[0]
    used["value"] = 96
    watch.run_once(instance, fake, telegram, at + 600)
    assert telegram.sent[-1].startswith("Alert (worse) on demo: Disk 96% full")
    used["value"] = 70
    watch.run_once(instance, fake, telegram, at + 900)
    assert telegram.sent[-1].startswith("Resolved on demo")


def test_restarts_within_an_hour_backups_bot_and_backlog(instance, fake) -> None:
    telegram = Telegram()
    at = 1_800_000_000.0
    watch.run_once(instance, fake, telegram, at)
    fake.restarts["bot"] = 3
    fake.backup_row = f'{{"enabled": true, "interval_hours": 12}}|{at - 3 * DAY:.0f}|{at - DAY:.0f}'
    fake.status = {
        "at": at + 590,  # reported 10 s before this round
        "workers": [{"alive": True, "beat_age_s": 1}, {"alive": False}],
        "queued": 900,
        "oldest_wait_s": 5,
    }
    fake.outbox = "500"
    outcome = watch.run_once(instance, fake, telegram, at + 600)
    assert set(outcome.active) == {
        "restarts:bot",
        "backup:failed",
        "backup:stale",
        "bot:workers",
        "bot:backlog",
        "outbox:backlog",
    }
    # restarts age out of the one-hour window
    watch.run_once(instance, fake, telegram, at + 2 * 3600)
    assert "restarts:bot" not in watch.load_state(instance)["alerts"]


def test_a_bot_the_operator_stopped_is_not_an_alert(instance, fake) -> None:
    fake.expected = False
    fake.states["bot"] = {"state": "exited", "health": ""}
    outcome = watch.run_once(instance, fake, Telegram(), 1_800_000_000.0)
    assert outcome.active == []


def test_thresholds_are_validated(instance) -> None:
    watch.save_config(instance, {"disk_levels": [70, 85], "restarts_per_hour": 5})
    assert watch.load_config(instance)["disk_levels"] == [70, 85]
    for bad in ({"disk_levels": [90, 80]}, {"disk_levels": [10]}, {"restarts_per_hour": 0}):
        with pytest.raises(ValueError):
            watch.save_config(instance, bad)


def test_the_timer_is_installed_and_removed_only_when_ours(instance, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(watch, "SYSTEMD_DIR", tmp_path / "systemd")
    (tmp_path / "systemd").mkdir()
    from flexvpn_ops import system

    monkeypatch.setattr(system, "systemd_running", lambda: True)
    monkeypatch.setattr(system, "which", lambda name: "/bin/systemctl")
    calls: list[list[str]] = []
    runner = SimpleNamespace(run=lambda args, **kw: calls.append(args) or SimpleNamespace(returncode=0))
    ui = SimpleNamespace(info=lambda text: None)
    assert watch.ensure_timer(instance, runner, ui)
    service, timer = watch.unit_names(instance)
    assert "OnUnitActiveSec=5min" in timer.read_text() and "--instance demo" in service.read_text()
    assert ["systemctl", "enable", "--now", timer.name] in calls
    assert watch.remove_timer(instance, runner) == [timer, service]
    # a unit with the same name that someone else wrote is never replaced or removed
    service.write_text("[Unit]\nDescription=not ours\n")
    with pytest.raises(ValueError):
        watch.ensure_timer(instance, runner, ui)
    assert watch.remove_timer(instance, runner) == [] and service.exists()


def test_the_check_is_skipped_while_another_manager_operation_runs(instance, ui, monkeypatch) -> None:
    """Item 18: a restore or update stops containers on purpose; no false alert is sent."""
    from flexvpn_ops import cli

    ran: list[bool] = []
    monkeypatch.setattr(watch, "run_once", lambda *a, **k: ran.append(True))
    monkeypatch.setattr(watch.InstanceProbes, "bot_token", lambda self: None)
    args = SimpleNamespace(status=False, install_timer=False, remove_timer=False, disk_levels=None, restarts=None)
    with instance.lock():
        assert cli.cmd_watch(args, ui, SimpleNamespace(), instance) == 0
    assert ran == []
