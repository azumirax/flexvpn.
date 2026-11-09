"""Health of one instance: containers, HTTP endpoints, bot polling, schema and HTTPS."""

from __future__ import annotations

import json
import re
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from flexvpn_ops.docker import Compose
from flexvpn_ops.manifest import Instance

REVISION = re.compile(r'^revision\s*=\s*"([^"]+)"', re.M)
DOWN_REVISION = re.compile(r"^down_revision\s*=\s*(.+)$", re.M)
BOT_POLLING = "Run polling for bot @"
# Emitted every 10 minutes by bots from P5 Part 3 on; older images only log BOT_POLLING at start.
BOT_HEARTBEAT = "Polling heartbeat for bot @"
BOT_PROBLEMS = {
    "TelegramConflictError": "another process is polling this bot token (duplicate consumer)",
    "terminated by other getUpdates": "another process is polling this bot token (duplicate consumer)",
    "can't use getUpdates method while webhook is active": "a webhook is set for this token",
    "TelegramUnauthorizedError": "Telegram rejected the bot token",
    "Bot configuration missing or invalid": "bot configuration is missing; run `sudo flexvpn repair`",
    "TelegramNetworkError": "the bot cannot reach api.telegram.org (DNS, routing or egress filtering)",
}


@dataclass
class Probe:
    name: str
    ok: bool
    detail: str
    # An expected, operator-chosen state (e.g. bot deliberately not started): shown as INFO.
    info: bool = False

    @property
    def label(self) -> str:
        if self.info:
            return "INFO"
        if self.ok:
            return "PASS"
        # Public HTTPS and Telegram depend on DNS/egress outside this server's control.
        return "WARN" if self.name.startswith(("https", "bot")) else "FAIL"


@dataclass
class Health:
    probes: list[Probe] = field(default_factory=list)
    services: dict[str, dict[str, str]] = field(default_factory=dict)

    def add(self, name: str, ok: bool, detail: str, *, info: bool = False) -> Probe:
        probe = Probe(name, ok, detail, info)
        self.probes.append(probe)
        return probe

    def get(self, name: str) -> Probe | None:
        return next((probe for probe in self.probes if probe.name == name), None)

    @property
    def core_ok(self) -> bool:
        core = ("containers", "api", "admin", "payment", "schema")
        return all(probe.ok for probe in self.probes if probe.name in core)

    @property
    def all_ok(self) -> bool:
        return all(probe.ok for probe in self.probes)


_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_json(url: str, timeout: float = 8) -> tuple[int, dict[str, object] | None]:
    try:
        with _NO_PROXY.open(url, timeout=timeout) as response:  # noqa: S310
            body = response.read(65536)
            return response.status, json.loads(body or b"null")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read(65536) or b"null")
        except ValueError:
            return error.code, None
    except (urllib.error.URLError, OSError, ValueError):
        return 0, None


def https_check(origin: str, component: str, timeout: float = 10) -> tuple[bool, str]:
    """Public HTTPS: DNS, certificate and routing to the expected app (system CA store)."""
    context = ssl.create_default_context()
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context))
    try:
        with opener.open(f"{origin}/health", timeout=timeout) as response:  # noqa: S310
            data = json.loads(response.read(65536) or b"null")
    except ssl.SSLError as error:
        return False, f"TLS error ({error.__class__.__name__})"
    except urllib.error.HTTPError as error:
        return False, f"HTTP {error.code}"
    except urllib.error.URLError as error:
        reason = error.reason
        if isinstance(reason, ssl.SSLError):
            return False, "TLS certificate not valid yet (is DNS pointing here and port 80/443 open?)"
        return False, f"not reachable ({reason.__class__.__name__})"
    except (OSError, ValueError) as error:
        return False, error.__class__.__name__
    if isinstance(data, dict) and data.get("component") == component:
        return True, "valid certificate, app reachable"
    return False, "reached a server, but not the FlexVPN app (check the proxy routes)"


def code_heads(app_dir: Path) -> set[str]:
    versions = app_dir / "backend/src/flexvpn/migrations/versions"
    revisions: set[str] = set()
    parents: set[str] = set()
    for path in versions.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        match = REVISION.search(text)
        if not match:
            continue
        revisions.add(match.group(1))
        down = DOWN_REVISION.search(text)
        if down:
            parents.update(re.findall(r'"([^"]+)"', down.group(1)))
    return revisions - parents


def known_revisions(app_dir: Path) -> set[str]:
    versions = app_dir / "backend/src/flexvpn/migrations/versions"
    found = set()
    for path in versions.glob("*.py"):
        match = REVISION.search(path.read_text(encoding="utf-8"))
        if match:
            found.add(match.group(1))
    return found


def bot_log_state(compose: Compose, since: str = "30m", username: str | None = None) -> tuple[bool, str]:
    """Polling state from recent bot logs; with `username`, only that bot's confirmation counts."""
    logs = compose.run("logs", "--no-color", "--since", since, "bot", check=False, timeout=60)
    text = logs.stdout + logs.stderr
    last_ok = max(text.rfind(BOT_POLLING), text.rfind(BOT_HEARTBEAT))
    for marker, meaning in BOT_PROBLEMS.items():
        if marker in text:
            last_problem = text.rfind(marker)
            if last_problem > last_ok:
                return False, meaning
    if last_ok >= 0 and username is not None:
        names = re.findall(r"(?:Run polling|Polling heartbeat) for bot @(\w+)", text)
        if names and names[-1].lower() == username.lower():
            return True, f"polling as @{names[-1]}"
        return False, "no polling confirmation in recent logs"
    if last_ok >= 0:
        match = re.search(r"(?:Run polling|Polling heartbeat) for bot @(\w+)", text)
        return True, f"polling as @{match.group(1)}" if match else "polling"
    return False, "no polling confirmation in recent logs"


def collect(instance: Instance, compose: Compose, *, public: bool = True) -> Health:
    health = Health()
    services = compose.service_states()
    health.services = services
    expected = [name for name in ("db", "redis", "api", "worker", "ops", "admin", "payment") if compose.defines(name)]
    bad = []
    for name in expected:
        state = services.get(name, {})
        if state.get("state") != "running" or state.get("health") not in ("", "healthy"):
            bad.append(f"{name}={state.get('health') or state.get('state') or 'missing'}")
    health.add("containers", not bad, "all core containers running and healthy" if not bad else ", ".join(bad))
    ports = instance.settings.get("ports", {})
    status, body = http_json(f"http://127.0.0.1:{ports.get('api')}/health/ready")
    if status == 200 and isinstance(body, dict) and body.get("status") == "ready":
        health.add("api", True, "ready (database, migrations, Redis)")
    else:
        checks = body.get("checks") if isinstance(body, dict) else None
        failing = ", ".join(k for k, v in checks.items() if not v) if isinstance(checks, dict) else ""
        detail = f"not ready (HTTP {status or 'no answer'})" + (f": {failing} failing" if failing else "")
        health.add("api", False, detail)
    for app in ("admin", "payment"):
        status, body = http_json(f"http://127.0.0.1:{ports.get(app)}/health")
        ok = status == 200 and isinstance(body, dict) and body.get("component") == app
        health.add(app, ok, "responding" if ok else f"HTTP {status or 'no answer'}")
    revision = compose.alembic_revision()
    heads = code_heads(instance.app_dir)
    if revision and revision in heads:
        health.add("schema", True, f"{revision} (head)")
    else:
        health.add(
            "schema", False, f"database {revision or 'unknown'}, code head {', '.join(sorted(heads)) or 'unknown'}"
        )
    bot = services.get("bot", {})
    if bot.get("state") not in ("running", "restarting") and not instance.settings.get("start_bot", True):
        health.add(
            "bot",
            True,
            "stopped by the operator's choice; start it with `sudo flexvpn start bot`",
            info=True,
        )
    elif bot.get("state") in ("running", "restarting"):
        ok, detail = bot_log_state(compose)
        restarts = compose.runner.run(
            ["docker", "inspect", "--format", "{{.RestartCount}}", f"{instance.project}-bot-1"], check=False
        ).stdout.strip()
        if restarts.isdigit() and int(restarts) >= 3:
            ok = False
            detail += (
                f"; the bot container restarted {restarts} times (stop it with `sudo flexvpn stop bot` until fixed)"
            )
        health.add("bot", ok, detail)
    else:
        health.add("bot", False, f"bot container {bot.get('state') or 'not created'}")
    if public:
        for app, key in (("admin", "admin_origin"), ("payment", "payment_origin")):
            origin = instance.settings.get(key)
            if origin:
                ok, detail = https_check(origin, app)
                health.add(f"https-{app}", ok, f"{origin}: {detail}")
    return health


def wait_ready(instance: Instance, compose: Compose, timeout: float = 240) -> Health:
    deadline = time.monotonic() + timeout
    while True:
        health = collect(instance, compose, public=False)
        if health.core_ok or time.monotonic() > deadline:
            return health
        time.sleep(5)


def wait_bot(
    compose: Compose, timeout: float = 60, *, since: str | None = None, username: str | None = None
) -> tuple[bool, str]:
    """Wait for a polling confirmation.

    With `since` (a timestamp taken just before a restart), only logs of the new run count and a
    bot container that is not running is never success; with `username`, only that bot counts.
    """
    deadline = time.monotonic() + timeout
    while True:
        ok, detail = bot_log_state(compose, since=since or "5m", username=username)
        if since is not None:
            state = compose.service_states().get("bot", {}).get("state", "")
            if state not in ("running", "restarting") or (ok and state != "running"):
                return False, f"bot container {state or 'missing'}"
        if ok or detail != "no polling confirmation in recent logs" or time.monotonic() > deadline:
            return ok, detail
        time.sleep(4)
