"""`flexvpn watch`: owner alerts for this instance, run by a systemd timer every five minutes.

Checks (Issue #102): disk space where PostgreSQL, Docker and the backups live (default levels
80, 90 and 95 percent), a failed or overdue scheduled backup, stopped or unhealthy containers,
abnormal restarts (default three within an hour), a silent bot (its queue status or polling
heartbeat) and an unusual backlog (the bot's update queue, the durable outbox).

Messages go only to the owner, through the instance's bot: one when a problem starts (or gets
worse), a reminder every 24 hours while it lasts and one when it is resolved. The state lives in
`state/watch-state.json` (root, 0600), so a restart of the server or of the timer never repeats
or forgets an alert. When Telegram cannot be reached the messages wait in that file and are
sent once it can, unless the problem was resolved meanwhile (then nothing is sent for it; the
manager log keeps the record). Nothing here changes the instance.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from flexvpn_ops import manifest
from flexvpn_ops.manifest import Instance

STATE_FILE = "watch-state.json"
CONFIG_FILE = "watch.json"
REMINDER_SECONDS = 24 * 3600
RESTART_WINDOW = 3600
DEFAULTS: dict[str, Any] = {
    "disk_levels": [80, 90, 95],
    "restarts_per_hour": 3,
    "bot_status_max_age": 180,
    "queue_wait_seconds": 120,
    "queue_depth": 500,
    "outbox_minutes": 15,
    "outbox_count": 200,
}
SYSTEMD_DIR = Path(os.environ.get("FLEXVPN_OPS_SYSTEMD", "/etc/systemd/system"))
UNIT_MARKER = "# Installed by the FlexVPN server manager"
SERVICES = ("db", "redis", "api", "worker", "ops", "admin", "payment", "bot")


# Every Telegram text this module sends, as fixed English templates (reviewed by
# backend/tests/test_p5_part3_brand_audit.py; nothing else reaches the chat).
MESSAGES = {
    "disk": "Disk {used}% full on the volume holding {label} ({free} GiB free).",
    "missing": "The {name} container is missing.",
    "state": "The {name} container is {state}.",
    "restarts": "The {name} container restarted {count} times in the last hour.",
    "backup_failed": "The last scheduled backup failed.",
    "backup_stale": "No successful scheduled backup recently (last: {age}).",
    "bot_silent": "The bot has not reported for {minutes} minutes.",
    "bot_workers": "{count} bot worker process(es) are not answering.",
    "bot_backlog": "Bot updates are waiting: {depth} queued, oldest {wait} s.",
    "outbox": "{count} background tasks (notifications, provider work) have waited over {minutes} minutes.",
    "start": "Alert on {label}: {text}",
    "worse": "Alert (worse) on {label}: {text}",
    "reminder": "Still unresolved on {label}: {text}",
    "resolved": "Resolved on {label}: {text}",
}
DISK_LABELS = ("the application", "backups", "Docker", "PostgreSQL data")


def server_label(instance: Instance) -> str:
    """The instance name, unless it is not neutral (Issue #93): then "this server"."""
    from flexvpn_ops import visible_text

    name = instance.name
    return "this server" if visible_text.contains_internal(name, strict=True) else name


@dataclass(frozen=True)
class Problem:
    key: str
    level: int  # higher is worse; a rise is reported again
    text: str


class Probes(Protocol):
    """What the checks read (real: docker, the database and Redis; tests: fakes)."""

    def services(self) -> dict[str, dict[str, str]]: ...
    def restart_count(self, service: str) -> int | None: ...
    def disks(self) -> dict[str, Path]: ...
    def db_scalar(self, sql: str) -> str | None: ...
    def bot_status(self) -> dict[str, Any] | None: ...
    def bot_expected(self) -> bool: ...


def load_config(instance: Instance) -> dict[str, Any]:
    path = instance.state_dir / CONFIG_FILE
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    return {**DEFAULTS, **{k: v for k, v in stored.items() if k in DEFAULTS}}


def save_config(instance: Instance, values: dict[str, Any]) -> None:
    levels = values.get("disk_levels", DEFAULTS["disk_levels"])
    if not (
        isinstance(levels, list)
        and 1 <= len(levels) <= 3
        and all(isinstance(v, int) and 50 <= v <= 99 for v in levels)
        and levels == sorted(set(levels))
    ):
        raise ValueError("Disk levels must be 1-3 increasing whole percentages between 50 and 99.")
    restarts = values.get("restarts_per_hour", DEFAULTS["restarts_per_hour"])
    if not isinstance(restarts, int) or not 1 <= restarts <= 50:
        raise ValueError("Restarts per hour must be between 1 and 50.")
    manifest.write_private_json(instance.state_dir / CONFIG_FILE, {**load_config(instance), **values})


# -- checks -----------------------------------------------------------------------------------


def _disk(probes: Probes, config: dict[str, Any]) -> list[Problem]:
    problems, seen = [], set()
    levels = config["disk_levels"]
    for label, path in probes.disks().items():
        try:
            device = path.stat().st_dev
            usage = shutil.disk_usage(path)
        except OSError:
            continue
        if device in seen:
            continue
        seen.add(device)
        used = round(100 * (usage.total - usage.free) / usage.total) if usage.total else 0
        level = sum(1 for threshold in levels if used >= threshold)
        if level:
            free_gib = usage.free / 2**30
            problems.append(
                Problem(
                    f"disk:{device}",
                    level,
                    MESSAGES["disk"].format(used=used, label=label, free=f"{free_gib:.1f}"),
                )
            )
    return problems


def _containers(probes: Probes) -> list[Problem]:
    problems = []
    states = probes.services()
    for name in SERVICES:
        if name == "bot" and not probes.bot_expected():
            continue
        state = states.get(name)
        if state is None:
            if name in ("db", "redis", "api", "worker"):
                problems.append(Problem(f"container:{name}", 1, MESSAGES["missing"].format(name=name)))
            continue
        if state.get("state") != "running":
            problems.append(
                Problem(
                    f"container:{name}",
                    1,
                    MESSAGES["state"].format(name=name, state=_word(state.get("state"), "stopped")),
                )
            )
        elif state.get("health") not in ("", "healthy", "starting"):
            problems.append(
                Problem(
                    f"container:{name}",
                    1,
                    MESSAGES["state"].format(name=name, state=_word(state.get("health"), "unhealthy")),
                )
            )
    return problems


def _restarts(probes: Probes, config: dict[str, Any], state: dict[str, Any], at: float) -> list[Problem]:
    history: dict[str, list[list[float]]] = state.setdefault("restarts", {})
    problems = []
    for name in SERVICES:
        count = probes.restart_count(name)
        if count is None:
            continue
        samples = [s for s in history.get(name, []) if at - s[0] <= RESTART_WINDOW]
        samples.append([at, count])
        history[name] = samples
        baseline = min(s[1] for s in samples)
        recent = count - baseline if count >= baseline else count  # a recreated container
        if recent >= config["restarts_per_hour"]:
            problems.append(Problem(f"restarts:{name}", 1, MESSAGES["restarts"].format(name=name, count=recent)))
    return problems


BACKUP_SQL = (
    "SELECT concat_ws('|', "
    "coalesce((SELECT settings::text FROM backup_policies ORDER BY created_at DESC LIMIT 1), '{}'), "
    "coalesce((SELECT extract(epoch FROM max(finished_at))::bigint::text FROM backup_runs "
    "WHERE state = 'succeeded' AND trigger = 'scheduled'), ''), "
    "coalesce((SELECT extract(epoch FROM max(started_at))::bigint::text FROM backup_runs "
    "WHERE state = 'failed'), ''))"
)
OUTBOX_SQL = (
    "SELECT count(*) FROM outbox_events WHERE status = 'pending' "
    "AND created_at < now() - make_interval(mins => {minutes})"
)


def _backups(probes: Probes, at: float) -> list[Problem]:
    row = probes.db_scalar(BACKUP_SQL)
    if row is None:
        return []
    policy_text, succeeded, failed = (row.split("|") + ["", "", ""])[:3]
    try:
        policy = json.loads(policy_text)
    except ValueError:
        policy = {}
    problems = []
    last_ok = float(succeeded) if succeeded else None
    if failed and (last_ok is None or float(failed) > last_ok):
        problems.append(Problem("backup:failed", 1, MESSAGES["backup_failed"]))
    if policy.get("enabled"):
        interval = int(policy.get("interval_hours") or 12) * 3600
        if last_ok is None or at - last_ok > 2 * interval + 3600:
            age = "never" if last_ok is None else f"{(at - last_ok) / 3600:.0f} hours ago"
            problems.append(Problem("backup:stale", 1, MESSAGES["backup_stale"].format(age=age)))
    return problems


def _bot(probes: Probes, config: dict[str, Any], at: float) -> list[Problem]:
    if not probes.bot_expected() or probes.services().get("bot", {}).get("state") != "running":
        return []  # a stopped bot is reported by the container check
    status = probes.bot_status()
    if status is None:
        return []  # single-process bot: its polling is covered by `flexvpn status`
    problems = []
    age = at - float(status.get("at") or 0)
    if age > config["bot_status_max_age"]:
        problems.append(Problem("bot:silent", 1, MESSAGES["bot_silent"].format(minutes=f"{age / 60:.0f}")))
        return problems
    dead = [w for w in status.get("workers", []) if not w.get("alive") or (w.get("beat_age_s") or 0) > 60]
    if dead:
        problems.append(Problem("bot:workers", 1, MESSAGES["bot_workers"].format(count=len(dead))))
    wait, depth = float(status.get("oldest_wait_s") or 0), int(status.get("queued") or 0)
    if wait > config["queue_wait_seconds"] or depth > config["queue_depth"]:
        text = MESSAGES["bot_backlog"].format(depth=depth, wait=f"{wait:.0f}")
        problems.append(Problem("bot:backlog", 1, text))
    return problems


def _outbox(probes: Probes, config: dict[str, Any]) -> list[Problem]:
    count = probes.db_scalar(OUTBOX_SQL.format(minutes=int(config["outbox_minutes"])))
    if count is None or not count.isdigit() or int(count) <= config["outbox_count"]:
        return []
    text = MESSAGES["outbox"].format(count=int(count), minutes=int(config["outbox_minutes"]))
    return [Problem("outbox:backlog", 1, text)]


def evaluate(probes: Probes, config: dict[str, Any], state: dict[str, Any], at: float) -> list[Problem]:
    problems = [*_disk(probes, config), *_containers(probes), *_restarts(probes, config, state, at)]
    for check in (lambda: _backups(probes, at), lambda: _bot(probes, config, at), lambda: _outbox(probes, config)):
        problems.extend(check())
    return problems


# -- alert state ------------------------------------------------------------------------------


@dataclass
class Outcome:
    sent: list[str] = field(default_factory=list)
    queued: int = 0
    active: list[str] = field(default_factory=list)


def _message(kind: str, alert: dict[str, Any], label: str) -> str:
    return MESSAGES[kind].format(label=label, text=alert["text"])


_WORDS = {"running", "exited", "stopped", "paused", "restarting", "dead", "created", "removing"}
_WORDS |= {"unhealthy", "missing"}


def _word(value: str | None, default: str) -> str:
    """Docker state words only (anything unexpected reads as the default)."""
    return value if value in _WORDS else default


def step(state: dict[str, Any], problems: list[Problem], at: float, send: Callable[[str], bool], label: str) -> Outcome:
    """Update `state` for this round's problems and send what is due; `send` returns False when
    Telegram could not take the message (it stays queued)."""
    alerts: dict[str, dict[str, Any]] = state.setdefault("alerts", {})
    queue: list[dict[str, Any]] = state.setdefault("queue", [])
    current = {problem.key: problem for problem in problems}

    def enqueue(key: str, kind: str, text: str | None = None) -> None:
        if not any(item["key"] == key and item["kind"] == kind for item in queue):
            queue.append({"key": key, "kind": kind, "text": text, "at": at})

    for key, problem in current.items():
        alert = alerts.get(key)
        if alert is None:
            alerts[key] = {"since": at, "level": problem.level, "text": problem.text, "notified_at": None}
            enqueue(key, "start")
            continue
        worse = problem.level > alert.get("notified_level", alert["level"]) and alert["notified_at"]
        alert.update(level=problem.level, text=problem.text)
        if worse:
            enqueue(key, "worse")
        elif alert["notified_at"] and at - alert["notified_at"] >= REMINDER_SECONDS:
            enqueue(key, "reminder")
    for key in [k for k in alerts if k not in current]:
        alert = alerts.pop(key)
        # undelivered news about a problem that is already over is dropped (logged only)
        queue[:] = [item for item in queue if item["key"] != key]
        if alert["notified_at"]:
            enqueue(key, "resolved", _message("resolved", alert, label))
    outcome = Outcome(active=sorted(alerts))
    while queue:
        item = queue[0]
        alert = alerts.get(item["key"])
        text = item["text"] or (_message(item["kind"], alert, label) if alert else None)
        if text is None:
            queue.pop(0)
            continue
        if not send(text):
            break
        queue.pop(0)
        outcome.sent.append(text)
        if alert is not None:
            alert["notified_at"], alert["notified_level"] = at, alert["level"]
    outcome.queued = len(queue)
    return outcome


def load_state(instance: Instance) -> dict[str, Any]:
    try:
        data = json.loads((instance.state_dir / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(instance: Instance, state: dict[str, Any]) -> None:
    manifest.write_private_json(instance.state_dir / STATE_FILE, state)


def run_once(instance: Instance, probes: Probes, send: Callable[[str], bool], at: float | None = None) -> Outcome:
    at = time.time() if at is None else at
    state = load_state(instance)
    problems = evaluate(probes, load_config(instance), state, at)
    outcome = step(state, problems, at, send, server_label(instance))
    save_state(instance, state)
    return outcome


# -- systemd timer ------------------------------------------------------------------------------


def unit_names(instance: Instance) -> tuple[Path, Path]:
    base = f"flexvpn-watch-{instance.name}"
    return SYSTEMD_DIR / f"{base}.service", SYSTEMD_DIR / f"{base}.timer"


def unit_texts(instance: Instance) -> tuple[str, str]:
    service = (
        f"{UNIT_MARKER}\n[Unit]\nDescription=Server manager health watch ({instance.name})\n"
        "After=docker.service\n\n[Service]\nType=oneshot\n"
        f"ExecStart={manifest.MANAGER_BIN} --instance {instance.name} --no-color watch\n"
        "Nice=10\n"
    )
    timer = (
        f"{UNIT_MARKER}\n[Unit]\nDescription=Server manager health watch every 5 minutes ({instance.name})\n\n"
        "[Timer]\nOnBootSec=3min\nOnUnitActiveSec=5min\nAccuracySec=30s\nPersistent=true\n\n"
        "[Install]\nWantedBy=timers.target\n"
    )
    return service, timer


def owned(path: Path) -> bool:
    try:
        return UNIT_MARKER in path.read_text(encoding="utf-8")
    except OSError:
        return False


# -- the real instance ----------------------------------------------------------------------------


class InstanceProbes:
    """Read-only probes of one instance through docker, its database and its Redis."""

    def __init__(self, instance: Instance, compose: Any) -> None:
        self.instance, self.compose, self.runner = instance, compose, compose.runner
        self._services: dict[str, dict[str, str]] | None = None

    def _docker(self, *args: str) -> str:
        result = self.runner.run(["docker", *args], check=False, timeout=60)
        return result.stdout.strip() if result.returncode == 0 else ""

    def services(self) -> dict[str, dict[str, str]]:
        if self._services is None:
            try:
                self._services = self.compose.service_states()
            except Exception:  # noqa: BLE001 - docker unreachable: every container reads as missing
                self._services = {}
        return self._services

    def restart_count(self, service: str) -> int | None:
        value = self._docker("inspect", "--format", "{{.RestartCount}}", f"{self.instance.project}-{service}-1")
        return int(value) if value.isdigit() else None

    def volume(self, name: str) -> Path | None:
        value = self._docker("volume", "inspect", "--format", "{{.Mountpoint}}", f"{self.instance.project}_{name}")
        return Path(value) if value else None

    def disks(self) -> dict[str, Path]:
        paths: dict[str, Path] = {"the application": self.instance.base_dir, "backups": self.instance.backup_dir}
        root = self._docker("info", "--format", "{{.DockerRootDir}}")
        if root:
            paths["Docker"] = Path(root)
        data = self.volume("postgres")
        if data is not None:
            paths["PostgreSQL data"] = data
        return paths

    def db_scalar(self, sql: str) -> str | None:
        if self.services().get("db", {}).get("state") != "running":
            return None
        try:
            return self.compose.db_scalar(sql)
        except Exception:  # noqa: BLE001 - reported by the container check
            return None

    def bot_status(self) -> dict[str, Any] | None:
        bot_id = self.instance.settings.get("bot_id")
        if not bot_id or self.services().get("redis", {}).get("state") != "running":
            return None
        result = self.compose.run(
            "exec", "-T", "redis", "redis-cli", "--raw", "GET", f"flexvpn:bot:{int(bot_id)}:status",
            check=False, timeout=30,
        )  # fmt: skip
        try:
            data = json.loads(result.stdout.strip() or "null")
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def bot_expected(self) -> bool:
        return bool(self.instance.settings.get("start_bot", True))

    def bot_token(self) -> str | None:
        """From the private configuration volume (works while the API container is down)."""
        mount = self.volume("configuration")
        try:
            data = json.loads((mount / "bootstrap.json").read_text(encoding="utf-8")) if mount else {}
        except (OSError, ValueError):
            data = {}
        token = data.get("bot_token") if isinstance(data, dict) else None
        return token if isinstance(token, str) and token else None


def ensure_timer(instance: Instance, runner: Any, ui: Any) -> bool:
    """Install (or refresh) this instance's watch timer; False where systemd is not running."""
    from flexvpn_ops import system

    if not system.systemd_running() or not system.which("systemctl"):
        ui.info("systemd is not running here: run `sudo flexvpn watch` from cron every 5 minutes instead.")
        return False
    service_path, timer_path = unit_names(instance)
    for path in (service_path, timer_path):
        if path.exists() and not owned(path):
            raise ValueError(f"{path} exists and was not installed by the server manager; refusing to replace it.")
    service, timer = unit_texts(instance)
    from flexvpn_ops import config

    config.write_text_private(service_path, service, 0o644)
    config.write_text_private(timer_path, timer, 0o644)
    runner.run(["systemctl", "daemon-reload"], timeout=60)
    runner.run(["systemctl", "enable", "--now", timer_path.name], timeout=60)
    return True


def remove_timer(instance: Instance, runner: Any) -> list[Path]:
    """Remove only the watch units this manager installed for this instance."""
    from flexvpn_ops import system

    removed = []
    service_path, timer_path = unit_names(instance)
    if timer_path.exists() and owned(timer_path) and system.which("systemctl"):
        runner.run(["systemctl", "disable", "--now", timer_path.name], check=False, timeout=60)
    for path in (timer_path, service_path):
        if path.exists() and owned(path):
            path.unlink()
            removed.append(path)
    if removed and system.which("systemctl"):
        runner.run(["systemctl", "daemon-reload"], check=False, timeout=60)
    return removed
