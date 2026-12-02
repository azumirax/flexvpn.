"""`flexvpn` server manager: English-only interactive menu and scriptable subcommands."""

from __future__ import annotations

import argparse
import copy
import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from flexvpn_ops import (
    OFFICIAL_REPOSITORY,
    OPS_VERSION,
    backup,
    config,
    docker,
    health,
    install,
    manifest,
    preflight,
    proxy,
    system,
    telegram,
    uninstall,
    update,
)
from flexvpn_ops import ports as port_tools
from flexvpn_ops.docker import Compose
from flexvpn_ops.manifest import Instance
from flexvpn_ops.notification_metrics import NOTIFICATION_SQL
from flexvpn_ops.system import CommandError, Runner
from flexvpn_ops.ui import UI, Abort

DOCS = "https://github.com/azumirax/flexvpn./blob/main/docs"
SERVICES = ("api", "worker", "ops", "bot", "admin", "payment", "db", "redis")
ERROR_PATTERN = re.compile(r"error|critical|fatal|traceback|exception|panic|refused|denied", re.I)
TOKEN_PATTERN = re.compile(r"\b\d{5,20}:[A-Za-z0-9_-]{30,}\b")
CARD_PATTERN = re.compile(r"(?<!\d)(?:\d[ -]?){12,15}(\d{4})(?!\d)")
URL_CREDENTIALS = re.compile(r"(\w+(?:\+\w+)?://)[^/\s:@]+:[^/\s@]+@")
# Issue #93: Telegram messages of the manager never name the internal project (telegram.py
# refuses any that do); they say what they are, without a product name.
TEST_MESSAGE = "Server manager test message: the bot can reach you."
SWITCH_TEST_MESSAGE = "Server manager test message: the new bot can reach you."
# The Admin shows backend backup archives without the stored technical prefix (Issue #93).
ADMIN_ARCHIVE = re.compile(r"backup-\d{8}T\d{6}Z-[0-9a-f]{8}\.zip")


def mutation_mode(value: str | None) -> str:
    """0 is the operator's emergency stop, 1 forces writes on; anything else is automatic."""
    return {"0": "STOPPED (emergency stop)", "1": "always on"}.get(value or "", "automatic")


def stored_archive_name(name: str) -> str:
    """The file name in the backups volume for a name shown in the Admin (either form)."""
    return f"flexvpn-{name}" if ADMIN_ARCHIVE.fullmatch(name) else name


class Exit(Exception):
    def __init__(self, code: int) -> None:
        self.code = code


# -- helpers ----------------------------------------------------------------------------------


def redact_log_line(line: str, ui: UI) -> str:
    line = ui.redact(line)
    line = TOKEN_PATTERN.sub("[REDACTED-TOKEN]", line)
    line = URL_CREDENTIALS.sub(r"\1[REDACTED]@", line)
    return CARD_PATTERN.sub(lambda m: "****" + m.group(1), line)


def require_root(ui: UI) -> None:
    if not system.is_root():
        ui.fail("This command needs root privileges because it controls Docker. Use: sudo flexvpn ...")
        raise Exit(2)


def resolve_instance(args: argparse.Namespace, ui: UI) -> Instance:
    if args.instance:
        return manifest.load_registered(config.instance_name(args.instance))
    names = sorted(manifest.registered())
    if not names:
        ui.fail("No FlexVPN instance is installed on this server. Install one with: sudo bash scripts/install.sh")
        raise Exit(1)
    if len(names) == 1:
        return manifest.load_registered(names[0])
    if not ui.interactive:
        ui.fail("Several instances are installed; choose one with --instance NAME: " + ", ".join(names))
        raise Exit(2)
    choice = ui.choose("Which FlexVPN instance?", [(name, name) for name in names], names[0])
    return manifest.load_registered(choice)


def secrets_of(instance: Instance, ui: UI) -> dict[str, str]:
    try:
        values = config.read_env(instance.env_file)
    except (OSError, ValueError):
        return {}
    for key in config.SECRET_KEYS:
        ui.redact.add(values.get(key))
    return values


def confirm(ui: UI, args: argparse.Namespace, question: str) -> bool:
    if getattr(args, "yes", False):
        return True
    if not ui.interactive:
        ui.fail("Confirmation required: rerun interactively or add --yes.")
        return False
    return ui.confirm(question, default=False)


def bot_token(compose: Compose, ui: UI) -> str:
    result = compose.run(
        "exec",
        "-T",
        "api",
        "python",
        "-c",
        "import json;print(json.load(open('/run/flexvpn/bootstrap.json'))['bot_token'])",
        check=False,
        timeout=60,
    )
    token = result.stdout.strip()
    ui.redact.add(token)
    if result.returncode != 0 or not config.BOT_TOKEN.fullmatch(token):
        raise CommandError(
            ["read bot configuration"],
            result.returncode,
            "The API container is not running or the configuration is missing",
        )
    return token


def maintenance_state(compose: Compose) -> str:
    result = compose.run("exec", "-T", "api", "python", "-m", "flexvpn.bot_content", "status", check=False, timeout=60)
    value = result.stdout.strip()
    return {
        "maintenance": "maintenance mode (customers see the maintenance message)",
        "enabled": "open to customers",
    }.get(value, "unknown")


# -- overview -------------------------------------------------------------------------------


def cmd_status(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    compose = Compose(instance, runner)
    secrets_of(instance, ui)
    result = health.collect(instance, compose, public=not args.no_https)
    settings = instance.settings
    started = runner.run(
        ["docker", "inspect", "--format", "{{.State.StartedAt}}", f"{instance.project}-api-1"], check=False
    ).stdout.strip()
    stats = runner.run(["docker", "stats", "--no-stream", "--format", "{{json .}}"], check=False, timeout=60)
    usage = []
    for row in docker.json_lines(stats.stdout):
        name = str(row.get("Name", ""))
        if name.startswith(instance.project + "-"):
            usage.append(
                (
                    name.removeprefix(instance.project + "-"),
                    str(row.get("CPUPerc", "")),
                    str(row.get("MemUsage", "")).split(" / ")[0],
                )
            )
    if args.json:
        print(
            json.dumps(
                {
                    "instance": instance.name,
                    "status": instance.status,
                    "commit": instance.commit,
                    "describe": instance.data.get("source", {}).get("describe"),
                    "project_version": install.project_version(instance.app_dir),
                    "manager_version": install.manager_version(),
                    "services": result.services,
                    "probes": [p.__dict__ for p in result.probes],
                    "maintenance": maintenance_state(compose),
                },
                indent=2,
            )
        )
        return 0 if result.core_ok else 3
    ui.header(f"FlexVPN instance '{instance.name}' - overview")
    source = instance.data.get("source", {})
    good = instance.data.get("last_known_good") or {}
    ui.table(
        [
            ("Instance status", instance.status),
            (
                "Installed version",
                f"{install.project_version(instance.app_dir)} - {source.get('describe', '?')} "
                f"(commit {instance.commit[:12]}, channel {source.get('channel', 'pinned')})",
            ),
            ("Manager version", install.manager_version()),
            ("Last known good", f"{str(good.get('commit', '-'))[:12]} at {good.get('at', '-')}"),
            ("Compose project", instance.project),
            ("Install directory", str(instance.base_dir)),
            ("Admin", settings.get("admin_origin", "?")),
            ("Payment Mini App", settings.get("payment_origin", "?")),
            ("Bot", f"@{settings.get('bot_username') or '?'} (id {settings.get('bot_id', '?')})"),
            ("Owner Telegram ID", str(settings.get("owner_telegram_id", "?"))),
            ("Customer bot", maintenance_state(compose)),
            (
                "Reverse proxy",
                f"{settings.get('proxy', {}).get('mode', '?')} ({settings.get('proxy', {}).get('state', 'unknown')})",
            ),
            ("API started", started or "not running"),
        ]
    )
    ui.section("Services")
    rows = [("Service", "State", "Health")]
    for name in ("db", "redis", "api", "worker", "ops", "admin", "payment", "bot"):
        state = result.services.get(name, {})
        rows.append((name, state.get("state", "missing") or "missing", state.get("health") or "-"))
    ui.table(rows)
    if usage:
        ui.section("Resource usage (docker stats)")
        ui.table([("Container", "CPU", "Memory"), *sorted(usage)])
    ui.section("Health checks")
    for probe in result.probes:
        ui.status_line(probe.label, probe.name, probe.detail)
    return 0 if result.core_ok else 3


# -- service control ------------------------------------------------------------------------


DISRUPTION = {
    "api": "the Admin, the payment Mini App and SMS webhooks stop responding",
    "worker": "payment matching, expirations, alerts and backups pause",
    "ops": "PasarGuard provisioning, link changes, deletions and status refresh pause",
    "bot": "the Telegram bot stops answering customers and admins",
    "admin": "the Admin web app is unavailable",
    "payment": "customers cannot open the payment Mini App",
    "db": "every FlexVPN service fails until the database is back",
    "redis": "background jobs and some bot features fail",
}


def cmd_service(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    compose = Compose(instance, runner)
    services = list(args.services) or []
    for name in services:
        if name not in SERVICES:
            ui.fail(f"Unknown service '{name}'. Choose from: {', '.join(SERVICES)}")
            return 2
    targets = services or [name for name in SERVICES if compose.defines(name)]
    if args.action in ("stop", "restart"):
        ui.warn(f"{args.action.capitalize()} affects only instance '{instance.name}':")
        for name in targets:
            ui.info(f"{name}: {DISRUPTION[name]}")
        if not confirm(ui, args, f"{args.action.capitalize()} now?"):
            return 1
    with instance.lock():
        if "bot" in targets and args.action in ("start", "stop"):
            # Remember the operator's intent so repair, restore and updates respect it.
            instance.settings["start_bot"] = args.action == "start"
            instance.save()
        if args.action == "start":
            compose.start(targets)
        elif args.action == "stop":
            compose.run("stop", *services, timeout=600)
        else:
            compose.run("restart", *services, timeout=600)
    ui.ok(f"{args.action.capitalize()} completed for: {', '.join(targets)}")
    if args.action != "stop":
        result = health.wait_ready(instance, compose, timeout=120)
        for probe in result.probes:
            ui.status_line(probe.label, probe.name, probe.detail)
    return 0


# -- logs ---------------------------------------------------------------------------------------


def cmd_logs(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    compose = Compose(instance, runner)
    secrets_of(instance, ui)
    services = list(args.services)
    if "proxy" in services:
        services.remove("proxy")
        mode = instance.settings.get("proxy", {}).get("mode")
        unit = {"caddy": "caddy", "nginx": "nginx"}.get(str(mode))
        if unit and system.which("journalctl"):
            command = ["journalctl", "-u", unit, "-n", str(args.tail), "--no-pager"]
            if args.follow:
                command.append("-f")
            _stream(command, ui, args.errors)
        else:
            ui.warn("Proxy logs are available only for a systemd-managed Caddy or Nginx.")
    for name in services:
        if name not in (*SERVICES, "migrate"):
            ui.fail(f"Unknown service '{name}'. Choose from: {', '.join(SERVICES)}, migrate, proxy")
            return 2
    if services or not args.services:
        command = [*compose.base_args(), "logs", "--no-color", "--tail", str(args.tail)]
        if args.since:
            command += ["--since", args.since]
        if args.follow:
            command.append("--follow")
        _stream(command + services, ui, args.errors)
    return 0


def _stream(command: list[str], ui: UI, errors_only: bool) -> None:
    ui.log("$ " + " ".join(command))
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    assert process.stdout is not None
    try:
        for line in process.stdout:
            if errors_only and not ERROR_PATTERN.search(line):
                continue
            sys.stdout.write(redact_log_line(line, ui))
            sys.stdout.flush()
    except KeyboardInterrupt:
        process.terminate()
    finally:
        process.wait()


# -- doctor ---------------------------------------------------------------------------------


def cmd_doctor(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    compose = Compose(instance, runner)
    secrets_of(instance, ui)
    settings = instance.settings
    plan = preflight.Plan(
        instance=instance.name,
        base_dir=instance.base_dir,
        ports={},
        domains=(settings.get("admin_host", ""), settings.get("payment_host", "")),
        resume=True,
        installed=True,
    )
    report = preflight.run(runner, plan, network_checks=not args.offline)
    add = report.add
    own_ports = set(settings.get("ports", {}).values())
    try:
        published = compose.published_ports()
        unexpected = [p for p in published if p[1] != "127.0.0.1" or p[2] not in own_ports]
        add(
            "compose",
            "Instance",
            "FAIL" if unexpected else "PASS",
            "Effective Compose configuration",
            "unexpected host ports: " + ", ".join(f"{s} {ip}:{p}" for s, ip, p, _ in unexpected)
            if unexpected
            else "valid; only loopback ports published",
        )
    except (CommandError, ValueError) as error:
        add(
            "compose",
            "Instance",
            "FAIL",
            "Effective Compose configuration",
            str(error).splitlines()[0],
            "Run `sudo flexvpn repair`.",
        )
    listeners = port_tools.tcp_listeners()
    for service, number in settings.get("ports", {}).items():
        holders = [lsn for lsn in listeners if lsn.port == number]
        foreign = [lsn for lsn in holders if not set(lsn.processes) <= {"docker-proxy"}]
        if foreign:
            add(
                f"own-port:{service}",
                "Instance",
                "FAIL",
                f"Port 127.0.0.1:{number} ({service})",
                "held by " + ", ".join(lsn.process_label for lsn in foreign),
                "Change it: sudo flexvpn config set-ports",
            )
    for volume in config.VOLUMES:
        labels = docker.labels_of(runner, "volume", f"{instance.project}_{volume}")
        if labels is None:
            add(f"volume:{volume}", "Instance", "WARN", f"Volume {volume}", "missing")
        elif labels.get("io.flexvpn.instance-id") != instance.instance_id:
            add(
                f"volume:{volume}",
                "Instance",
                "FAIL",
                f"Volume {volume}",
                "ownership label mismatch",
                "Investigate before any repair.",
            )
    caddy_access = proxy.access_report(instance, runner)
    if caddy_access:
        status, detail = caddy_access
        add(
            "caddy-access",
            "Instance",
            status,
            "Caddy access to the FlexVPN site file",
            detail,
            "" if status == "PASS" else "Run `sudo flexvpn repair` (it repairs only FlexVPN's own files).",
        )
    for path in (instance.env_file, instance.manifest_path):
        try:
            mode = path.stat().st_mode & 0o777
            add(
                f"perm:{path.name}",
                "Instance",
                "PASS" if mode & 0o077 == 0 else "FAIL",
                f"Permissions of {path.name}",
                oct(mode),
                "" if mode & 0o077 == 0 else f"chmod 600 {path}",
            )
        except OSError:
            add(f"perm:{path.name}", "Instance", "FAIL", f"{path.name}", "missing", "Restore it from a backup.")
    git = ["git", "--no-optional-locks", "-c", f"safe.directory={instance.app_dir}", "-C", str(instance.app_dir)]
    head = runner.run([*git, "rev-parse", "HEAD"], check=False).stdout.strip()
    dirty = runner.run([*git, "status", "--porcelain", "--untracked-files=no"], check=False).stdout.strip()
    add(
        "source",
        "Instance",
        "PASS" if head == instance.commit and not dirty else "FAIL",
        "Installed source",
        f"{head[:12]}{' with local modifications' if dirty else ''}",
        ""
        if head == instance.commit and not dirty
        else "The checkout differs from the manifest; run `sudo flexvpn repair`.",
    )
    result = health.collect(instance, compose, public=not args.offline)
    for probe in result.probes:
        add(
            f"health:{probe.name}",
            "Health",
            probe.label,
            probe.name,
            probe.detail,
        )
    snapshots = backup.snapshots(instance)
    add(
        "backups",
        "Backups",
        "PASS" if snapshots else "WARN",
        "Server backups",
        f"{len(snapshots)} (latest {snapshots[-1].created_at})" if snapshots else "none",
        "" if snapshots else "Create one: sudo flexvpn backup create",
    )
    if args.telegram:
        try:
            token = bot_token(compose, ui)
            hook = telegram.webhook_info(token)
            if hook.ok and hook.data.get("url"):
                add(
                    "webhook",
                    "Telegram",
                    "FAIL",
                    "Bot webhook",
                    "a webhook is set; polling cannot receive updates",
                    "Remove the webhook of the other program (deleteWebhook).",
                )
            elif hook.ok:
                add("webhook", "Telegram", "PASS", "Bot webhook", "none")
            else:
                add("webhook", "Telegram", "WARN", "Bot webhook", telegram.explain(hook, action="getWebhookInfo"))
        except CommandError as error:
            add("webhook", "Telegram", "WARN", "Bot webhook", str(error))
    if args.json:
        print(report.to_json())
    else:
        preflight.print_report(ui, report)
    return 1 if report.failures else 0


# -- configuration ----------------------------------------------------------------------------


def cmd_config(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    compose = Compose(instance, runner)
    values = secrets_of(instance, ui)
    action = args.config_action or "show"
    if action == "show":
        settings = instance.settings
        ui.header(f"Configuration of '{instance.name}' (secrets hidden)")
        ui.table(
            [
                ("Admin origin", settings.get("admin_origin")),
                ("Payment origin", settings.get("payment_origin")),
                ("Loopback ports", ", ".join(f"{k} 127.0.0.1:{v}" for k, v in settings.get("ports", {}).items())),
                (
                    "Reverse proxy",
                    json.dumps({k: v for k, v in settings.get("proxy", {}).items() if not k.endswith(("_key",))}),
                ),
                ("Owner Telegram ID", settings.get("owner_telegram_id")),
                ("Bot", f"@{settings.get('bot_username') or '?'} (id {settings.get('bot_id')})"),
            ]
        )
        ui.section("Private settings (instance.env)")
        # Read separately from the redaction registry above: no secret value reaches this table.
        try:
            shown = config.redacted_env(config.read_env(instance.env_file))
        except (OSError, ValueError):
            shown = {}
        ui.table(sorted(shown.items()))
        ui.info("Origins and the owner are fixed by the first-install wizard and cannot be changed here.")
        return 0
    restart: tuple[str, ...] = ()
    with instance.lock():
        if action == "set-ports":
            restart = _set_ports(args, ui, instance)
            if not restart:
                return 1
        elif action == "set-pasarguard":
            origin_name, key_name, reference = config.PASARGUARD_SLOTS[args.slot]
            origin = args.origin or ui.ask("PasarGuard panel URL (https://...)", validate=config.https_origin)
            origin = config.https_origin(origin)
            key = ui.ask_secret("PasarGuard API key", validate=config.api_key)
            values.update({origin_name: origin, key_name: key})
            restart = ("api", "worker", "ops", "bot")
            ui.info(
                f"In the Admin, the provider connection must use this exact URL and {reference} (slot {args.slot})."
            )
            if args.slot != 1:
                ui.info("A new panel takes new services only after it is chosen for new services in the Admin.")
        elif action == "set-xui":
            url_name, user_name, password_name, reference = config.XUI_SLOT
            url = args.url or ui.ask("X-UI panel URL with its base path (https://...)", validate=config.xui_url)
            url = config.xui_url(url)
            username = ui.ask("X-UI panel username", validate=config.xui_username)
            password = ui.ask_secret("X-UI panel password", validate=config.xui_password)
            values.update({url_name: url, user_name: config.xui_username(username), password_name: password})
            restart = ("api", "worker", "ops", "bot")
            ui.info(f"In the Admin, the X-UI connection must use this exact URL and {reference}.")
            ui.info("Back up the X-UI panel database (x-ui.db) separately: FlexVPN backups do not include it.")
        elif action == "clear-xui":
            values.update({name: "" for name in config.XUI_SLOT[:3]})
            if not config.configured_slots(values) and values.get("FLEXVPN_PROVIDER_MUTATIONS_ENABLED") == "1":
                values["FLEXVPN_PROVIDER_MUTATIONS_ENABLED"] = "auto"
            restart = ("api", "worker", "ops", "bot")
        elif action == "clear-pasarguard":
            origin_name, key_name, _ = config.PASARGUARD_SLOTS[args.slot]
            values.update({origin_name: "", key_name: ""})
            if (
                not config.configured_slots(values)
                and not config.xui_configured(values)
                and values.get("FLEXVPN_PROVIDER_MUTATIONS_ENABLED") == "1"
            ):
                values["FLEXVPN_PROVIDER_MUTATIONS_ENABLED"] = "auto"
            restart = ("api", "worker", "ops", "bot")
        elif action == "set-backup-bot":
            token = ui.ask_secret("Backup bot token", validate=config.bot_token)
            chat = args.chat_id or ui.ask("Backup chat ID", validate=lambda v: str(config.chat_id(v)))
            values.update(
                FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN=token, FLEXVPN_BACKUP_TELEGRAM_CHAT_ID=str(config.chat_id(str(chat)))
            )
            restart = ("api", "worker")
        elif action == "clear-backup-bot":
            values.update(FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN="", FLEXVPN_BACKUP_TELEGRAM_CHAT_ID="")
            restart = ("api", "worker")
        elif action == "provider-mutations":
            if args.state == "enable":
                if not config.configured_slots(values) and not config.xui_configured(values):
                    ui.fail(
                        "Configure the panel credentials first: sudo flexvpn config set-pasarguard "
                        "or sudo flexvpn config set-xui"
                    )
                    return 1
                ui.warn("Enabling provider mutations lets the ops service create, renew, disable and delete")
                ui.warn("real PasarGuard and X-UI users for paid orders. Enable only after verifying a test node.")
                if not (args.yes or ui.type_to_confirm("enable", "This changes live VPN accounts.")):
                    ui.warn("Unchanged.")
                    return 1
            values["FLEXVPN_PROVIDER_MUTATIONS_ENABLED"] = {"enable": "1", "disable": "0"}.get(args.state, "auto")
            if args.state == "auto":
                ui.info("Provider changes start automatically once the panel for new services is verified.")
            restart = ("ops",)
        elif action == "proxy-apply":
            try:
                outcome = proxy.apply(instance, runner, ui)
            except (proxy.ProxyError, CommandError) as error:
                ui.fail(str(error))
                return 1
            instance.settings.setdefault("proxy", {})["state"] = outcome
            instance.save()
            return 0
        if action != "set-ports":
            config.write_env(instance.env_file, values, instance)
        install.write_override(instance)
        compose.run("config", "--quiet", timeout=120)
        # Releases before the ops service read the provider settings in the worker.
        restart = tuple(dict.fromkeys(n if compose.defines(n) else "worker" for n in restart))
        if not instance.settings.get("start_bot", True):
            # A bot the operator stopped stays stopped (e.g. while it runs on another server).
            restart = tuple(name for name in restart if name != "bot")
        ui.info(f"Applying: recreate {', '.join(restart)}")
        compose.run("up", "-d", "--no-deps", "--wait", "--wait-timeout", "300", *restart, timeout=900)
        if action == "set-ports":
            try:
                instance.settings.setdefault("proxy", {})["state"] = proxy.apply(instance, runner, ui)
            except (proxy.ProxyError, CommandError) as error:
                ui.warn(f"Update your reverse proxy: {error}")
        instance.add_history("config", action)
        instance.save()
    ui.ok("Configuration updated.")
    return 0


def _set_ports(args: argparse.Namespace, ui: UI, instance: Instance) -> tuple[str, ...]:
    current = dict(instance.settings["ports"])
    listeners = [lsn for lsn in port_tools.tcp_listeners() if lsn.port not in current.values()]
    wanted = {}
    for service in ("api", "admin", "payment"):
        given = getattr(args, service)
        if given is None and ui.interactive:
            given = ui.ask(
                f"Loopback port for {service}", default=str(current[service]), validate=lambda v: str(config.port(v))
            )
        number = config.port(given if given is not None else current[service])
        clash = port_tools.conflicts(listeners, number)
        if clash:
            ui.fail(f"127.0.0.1:{number} is in use by {clash[0].process_label}.")
            return ()
        wanted[service] = number
    if len(set(wanted.values())) != 3:
        ui.fail("Each service needs its own port.")
        return ()
    if wanted == current:
        ui.info("Ports unchanged.")
        return ()
    instance.settings["ports"] = wanted
    instance.save()
    return ("api", "admin", "payment")


# -- bot and owner ----------------------------------------------------------------------------


def cmd_bot(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    compose = Compose(instance, runner)
    settings = instance.settings
    action = args.bot_action or "status"
    if action == "status":
        ok, detail = health.bot_log_state(compose)
        ui.table(
            [
                ("Bot", f"@{settings.get('bot_username') or '?'} (id {settings.get('bot_id')})"),
                ("Owner Telegram ID", str(settings.get("owner_telegram_id"))),
                ("Container", compose.service_states().get("bot", {}).get("state", "missing")),
                (
                    "Container restarts",
                    runner.run(
                        ["docker", "inspect", "--format", "{{.RestartCount}}", f"{instance.project}-bot-1"], check=False
                    ).stdout.strip()
                    or "-",
                ),
                ("Polling", detail),
                ("Customer access", maintenance_state(compose)),
                ("Owner test message", settings.get("owner_message_verified", "not verified yet")),
            ]
        )
        return 0 if ok else 3
    if action in ("open", "close"):
        opening = action == "open"
        question = (
            "Open the bot to customers (leave maintenance mode)?"
            if opening
            else "Put the customer bot in maintenance mode?"
        )
        if not confirm(ui, args, question):
            return 1
        if install.set_bot_availability(compose, open_to_customers=opening):
            ui.ok("Customers can use the bot now." if opening else "Maintenance mode is on; admins are unaffected.")
            return 0
        ui.fail("Could not change the bot availability; is the database running?")
        return 1
    if action == "rotate-token":
        return _rotate_token(args, ui, compose, instance)
    if action == "switch-bot":
        return _switch_bot(args, ui, compose, instance)
    if not (
        args.yes or (ui.interactive and ui.confirm("Contact api.telegram.org with this bot's token now?", default=True))
    ):
        return 1
    token = bot_token(compose, ui)
    if action == "check":
        me = telegram.get_me(token)
        if not me.ok:
            ui.fail(telegram.explain(me, action="getMe"))
            return 1
        ui.ok(f"Token valid for @{me.data.get('username')} (id {me.data.get('id')}).")
        hook = telegram.webhook_info(token)
        if hook.ok and hook.data.get("url"):
            ui.fail("A webhook is set: another program receives this bot's updates. Remove it there (deleteWebhook).")
        elif hook.ok:
            ui.ok("No webhook is set.")
        ok, detail = health.bot_log_state(compose)
        (ui.ok if ok else ui.warn)(f"Polling: {detail}")
        if me.data.get("username") and me.data.get("username") != settings.get("bot_username"):
            settings["bot_username"] = me.data.get("username")
            instance.save()
        return 0 if ok else 3
    owner = int(settings["owner_telegram_id"])
    result = telegram.send_message(token, owner, TEST_MESSAGE)
    if result.ok:
        settings["owner_message_verified"] = manifest.now()
        instance.save()
        ui.ok("Test message delivered to the owner.")
        return 0
    ui.fail(telegram.explain(result, action="Test message"))
    return 1


def _rotate_token(args: argparse.Namespace, ui: UI, compose: Compose, instance: Instance) -> int:
    ui.write("Rotate the token of the SAME bot (after /revoke in @BotFather). A token of a different")
    ui.write("bot is refused: every customer chat belongs to the installed bot.")
    new = ui.ask_secret("New bot token", validate=config.bot_token)
    if config.bot_id_of(new) != instance.settings.get("bot_id"):
        ui.fail("This token belongs to a different bot. Nothing was changed.")
        return 1
    if not confirm(ui, args, "Replace the token and restart the API and bot?"):
        return 1
    with instance.lock():
        result = compose.run(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "setup",
            "python",
            "-m",
            "flexvpn.bootstrap",
            "--rotate-token",
            "--stdin",
            profiles=("setup",),
            input_text=json.dumps({"bot_token": new}),
            check=False,
            timeout=300,
        )
        if result.returncode != 0:
            ui.fail("Rotation refused; the installed configuration is unchanged.")
            return 1
        compose.run("restart", "api", "bot", timeout=300)
        instance.add_history("bot", "token-rotated")
        instance.save()
    ok, detail = health.wait_bot(compose)
    (ui.ok if ok else ui.warn)(f"Token rotated. Bot: {detail}")
    return 0 if ok else 3


def _set_token(compose: Compose, token: str) -> bool:
    """Write a token of a different bot into the installed configuration (backend --switch-bot)."""
    result = compose.run(
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "setup",
        "python",
        "-m",
        "flexvpn.bootstrap",
        "--switch-bot",
        "--stdin",
        profiles=("setup",),
        input_text=json.dumps({"bot_token": token}),
        check=False,
        timeout=300,
    )
    return result.returncode == 0


def _restart_bot(compose: Compose, username: str | None) -> tuple[bool, str]:
    """Restart only the services that read the bot token (API for Mini App initData, the bot).

    Only logs written after this restart by `username` confirm that the bot started.
    """
    since = manifest.now()
    if compose.run("restart", "api", "bot", check=False, timeout=300).returncode != 0:
        return False, "the API and bot could not be restarted"
    return health.wait_bot(compose, since=since, username=username)


def _switch_bot(args: argparse.Namespace, ui: UI, compose: Compose, instance: Instance) -> int:
    """Move this installation to a different bot (Issue #84); data and other settings stay."""
    settings = instance.settings
    ui.write("Switch this installation to a DIFFERENT bot. Database, users, owner, domains and")
    ui.write("payment settings stay unchanged; only the API and bot are restarted.")
    new = ui.ask_secret("New bot token", validate=config.bot_token)
    ui.redact.add(new)
    new_id = config.bot_id_of(new)
    if new_id == settings.get("bot_id"):
        ui.fail("This token belongs to the installed bot; use 'sudo flexvpn bot rotate-token'. Nothing was changed.")
        return 1
    other = install.instance_using_bot(new_id)
    if other and other != instance.name:
        ui.fail(f"This bot is already used by FlexVPN instance '{other}'. Nothing was changed.")
        return 1
    if not confirm(ui, args, "Check the new bot with api.telegram.org and switch to it if the owner has started it?"):
        return 1
    me = telegram.get_me(new)
    if not me.ok or me.data.get("id") != new_id:
        ui.fail(telegram.explain(me, action="getMe") + " Nothing was changed.")
        return 1
    username = str(me.data.get("username") or "")
    owner = int(settings["owner_telegram_id"])
    sent = telegram.send_message(new, owner, SWITCH_TEST_MESSAGE)
    if not sent.ok:
        ui.fail(telegram.explain(sent, action="Test message") + " Nothing was changed.")
        ui.info(f"Open @{username} in Telegram with the owner account, press START (/start), then run this again.")
        return 1
    with instance.lock():
        old = bot_token(compose, ui)
        previous = copy.deepcopy(instance.data)
        if not _set_token(compose, new):
            ui.fail("Switch refused; the installed configuration is unchanged.")
            return 1
        ok, detail = _restart_bot(compose, username)
        if ok:
            settings["bot_id"] = new_id
            settings["bot_username"] = username
            settings["owner_message_verified"] = manifest.now()
            instance.add_history("bot", "switched", bot_id=new_id)
            try:
                instance.save()
            except (OSError, manifest.ManifestError):
                ok = False
                ui.warn("The instance manifest could not be saved; restoring the previous bot.")
        else:
            ui.warn(f"The new bot did not start ({detail}); restoring the previous bot.")
        if not ok:
            # The atomic manifest write keeps the file as it was on failure; match it in memory.
            instance.data = previous
            old_username = instance.settings.get("bot_username") or None
            restored = _set_token(compose, old) and _restart_bot(compose, old_username)[0]
            instance.add_history("bot", "switch-rolled-back" if restored else "switch-rollback-failed")
            try:
                instance.save()
            except (OSError, manifest.ManifestError):
                ui.warn("The switch result could not be recorded in the instance manifest.")
            if restored:
                ui.fail("Switch failed; the previous bot is restored.")
            else:
                ui.fail(
                    "Switch failed and the previous bot could not be restored: the installed token may "
                    "belong to the new bot while the manager still records the previous one. "
                    "Run 'sudo flexvpn bot status'."
                )
            return 1
    ui.ok(f"Switched to @{username} (id {new_id}). Bot: {detail}")
    return 0


# -- providers and payments -----------------------------------------------------------------


def cmd_provider(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    compose = Compose(instance, runner)
    values = secrets_of(instance, ui)
    ui.header("Provider connections (read-only)")
    origin = values.get("PASARGUARD_E2_TEST_PANEL_ORIGIN", "")
    origins = {}
    slots = []
    for slot, (origin_name, key_name, reference) in config.PASARGUARD_SLOTS.items():
        slot_origin = values.get(origin_name, "")
        if slot_origin:
            origins[reference] = slot_origin
        slots += [
            (f"PasarGuard slot {slot} panel URL ({reference})", slot_origin or "not set"),
            (f"PasarGuard slot {slot} API key", "set (hidden)" if values.get(key_name) else "not set"),
        ]
    url_name, user_name, password_name, reference = config.XUI_SLOT
    ui.table(
        [
            *slots,
            (f"X-UI panel URL ({reference})", values.get(url_name) or "not set"),
            ("X-UI panel username", values.get(user_name) or "not set"),
            ("X-UI panel password", "set (hidden)" if values.get(password_name) else "not set"),
            ("Provider mutations", mutation_mode(values.get("FLEXVPN_PROVIDER_MUTATIONS_ENABLED"))),
        ]
    )
    try:
        rows = compose.psql("SELECT name, endpoint, enabled, secret_ref FROM provider_connections ORDER BY created_at")
        ui.section("Connections configured in the Admin")
        ui.table(
            [("Name", "Endpoint", "Enabled", "Secret reference"), *[tuple(r) for r in rows]]
            if rows
            else [("none configured",)]
        )
        for row in rows:
            expected = origins.get(row[3])
            if expected and row[1] != expected and row[2] == "t":
                ui.warn(
                    f"'{row[0]}' uses {row[1]}, which differs from the server setting; provider calls will be refused."
                )
        counts = compose.psql(
            "SELECT status, count(*) FROM provider_operations WHERE created_at > now() - interval '24 hours' GROUP BY status ORDER BY status"
        )
        ui.section("Provider operations in the last 24 hours")
        ui.table([("Status", "Count"), *[tuple(r) for r in counts]] if counts else [("none",)])
    except CommandError:
        ui.warn("The database is not reachable; start the instance first.")
    if args.check_connection and origin:
        from urllib.parse import urlsplit

        host = urlsplit(origin).hostname or ""
        port = urlsplit(origin).port or 443
        if args.yes or (
            ui.interactive
            and ui.confirm(f"Open a TLS connection to {host}:{port} (no API request is sent)?", default=True)
        ):
            ok, detail = preflight._tls_probe(host, port)
            (ui.ok if ok else ui.warn)(f"TLS connection to {host}:{port}: {detail}")
    ui.info("Provider mutations: sudo flexvpn config provider-mutations auto|disable|enable")
    return 0


PAYMENT_SQL = {
    "Verification mode": "SELECT COALESCE((SELECT settings->>'verification_mode' FROM sms_policies WHERE is_current ORDER BY created_at DESC LIMIT 1), 'SMS_ASSISTED (default)')",
    "Active payment destinations": "SELECT count(*) FROM bank_destinations WHERE is_active AND payment_eligible",
    # First-sale readiness (P5 Part 3, 8B): checkout needs a published policy and a sellable plan.
    "Published payment policy": "SELECT CASE WHEN EXISTS (SELECT 1 FROM payment_policy_versions WHERE is_current) THEN 'yes' ELSE 'NO (publish one in Admin > Finance settings)' END",
    "Products on sale (state only)": "SELECT count(*) FROM products p JOIN product_categories c ON c.id = p.category_id WHERE p.state = 'available' AND c.state = 'available'",
    "Products disabled": "SELECT count(*) FROM products WHERE state = 'disabled'",
    "Open payment windows": "SELECT count(*) FROM payment_attempts WHERE status IN ('awaiting_evidence','evidence_submitted')",
    "Receipts waiting for review": "SELECT count(*) FROM payment_reviews WHERE decision IS NULL",
    "Pending wallet top-ups": "SELECT count(*) FROM wallet_topups WHERE status = 'pending'",
    "Accepted payments (24 h)": "SELECT count(*) FROM accepted_payments WHERE created_at > now() - interval '24 hours'",
    "SMS events received (24 h)": "SELECT count(*) FROM sms_events WHERE received_at > now() - interval '24 hours'",
    # Telegram notices and internal background work are counted separately (BUG-006).
    **NOTIFICATION_SQL,
}


def cmd_payments(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    compose = Compose(instance, runner)
    ui.header("Payments and SMS health (counts only; no card numbers or receipts)")
    rows = [(label, compose.db_scalar(sql) or "unknown") for label, sql in PAYMENT_SQL.items()]
    ui.table(rows)
    try:
        devices = compose.psql(
            "SELECT label, health, enabled, COALESCE(to_char(last_heartbeat_at, 'YYYY-MM-DD HH24:MI'), 'never') FROM sms_devices ORDER BY label"
        )
    except CommandError:
        devices = []
    ui.section("SMS gateway devices")
    if devices:
        ui.table([("Device", "Health", "Enabled", "Last heartbeat (UTC)"), *[tuple(d) for d in devices]])
        if any(d[1] in ("STALE", "OFFLINE") and d[2] == "t" for d in devices):
            ui.warn(
                "A device is stale/offline: affected destinations fall back to manual review. Check the phone and its app."
            )
    else:
        ui.info("No SMS gateway device configured: every receipt goes to manual review.")
    ui.info(f"Webhook path for devices: {instance.settings.get('admin_origin')}/webhooks/sms/<device-id>")
    return 0


# -- backups and restore ------------------------------------------------------------------


def cmd_backup(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    compose = Compose(instance, runner)
    secrets_of(instance, ui)
    action = args.backup_action or "list"
    if action == "create":
        if args.consistent:
            ui.warn("Consistent mode stops the API, worker, web apps and bot during the backup.")
            if not confirm(ui, args, "Stop them briefly now?"):
                return 1
        with instance.lock():
            running = compose.running()
            if args.consistent:
                compose.run("stop", *compose.writers(), timeout=300)
            try:
                snapshot = backup.create(instance, compose, runner, ui, kind="manual", writers_stopped=args.consistent)
            finally:
                if args.consistent:
                    compose.start(running, check=False)
        ui.info(f"Copy it off the server: sudo flexvpn backup export {snapshot.id} --to /root/{snapshot.id}.tar.gz")
        return 0
    if action == "list":
        items = backup.snapshots(instance)
        ui.header(f"Server backups in {instance.backup_dir}")
        if not items:
            ui.info("No backups yet. Create one with: sudo flexvpn backup create")
        else:
            ui.table(
                [
                    ("ID", "Kind", "Created (UTC)", "Size", "Schema"),
                    *[
                        (
                            s.id,
                            s.kind,
                            s.created_at,
                            f"{s.size / 1024**2:.1f} MB",
                            str(s.meta.get("alembic_revision", "?")),
                        )
                        for s in items
                    ],
                ]
            )
        ui.info("Admin backup archives (ZIP, from the Admin's Backups page) live in the backups volume;")
        ui.info("verify one with: sudo flexvpn backup verify-app <archive.zip>")
        return 0
    if action == "verify":
        snapshot = backup.find(instance, args.id)
        details = backup.verify(instance, compose, runner, snapshot)
        ui.ok(
            f"Backup {snapshot.id} is intact: {details['database_objects']} database objects, "
            f"archives {details['archive_entries']}."
        )
        return 0
    if action == "verify-app":
        if not re.fullmatch(r"[A-Za-z0-9._-]+\.zip", args.archive):
            ui.fail("Give the archive file name as shown in the Admin's Backups page.")
            return 2
        archive = stored_archive_name(args.archive)
        result = compose.run(
            "exec",
            "-T",
            "worker",
            "python",
            "-m",
            "flexvpn.backup_cli",
            "verify",
            f"/var/lib/flexvpn/backups/{archive}",
            check=False,
            timeout=1800,
        )
        sys.stdout.write(result.stdout)
        if result.returncode != 0:
            ui.fail("The archive did not verify: " + result.stderr.strip()[-300:])
            return 1
        return 0
    if action == "prune":
        removed = backup.prune(instance, ui, args.keep, dry_run=args.dry_run)
        ui.info(
            f"{'Would remove' if args.dry_run else 'Removed'} {len(removed)} manual backups; pre-update and pre-restore backups are never pruned."
        )
        return 0
    if action == "export":
        destination = backup.export(backup.find(instance, args.id), Path(args.to))
        ui.ok(f"Exported to {destination} (mode 0600). It contains secrets and customer data: store it safely.")
        return 0
    if action == "import":
        backup.import_archive(instance, Path(args.file), ui)
        return 0
    return 2


def cmd_restore(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    compose = Compose(instance, runner)
    secrets_of(instance, ui)
    if args.drop_retained:
        if not re.fullmatch(r"flexvpn_before_restore_\d{14}", args.drop_retained):
            ui.fail("Only databases named flexvpn_before_restore_<timestamp> can be dropped here.")
            return 2
        if not (
            ui.interactive
            and ui.type_to_confirm(args.drop_retained, "This permanently deletes the retained pre-restore database.")
        ):
            return 1
        backup._admin_sql(compose, f'DROP DATABASE IF EXISTS "{args.drop_retained}"')
        ui.ok(f"Dropped {args.drop_retained}.")
        return 0
    if not args.id:
        ui.fail("Name the backup to restore (see `sudo flexvpn backup list`).")
        return 2
    snapshot = backup.find(instance, args.id)
    ui.header(f"Restore backup {snapshot.id}")
    details = backup.verify(instance, compose, runner, snapshot)
    ui.ok(f"Integrity verified ({details['database_objects']} database objects).")
    problems = backup.check_compatible(instance, snapshot, compose)
    if snapshot.meta.get("instance_id") != instance.instance_id:
        problems.append(
            "This backup belongs to another instance."
            + (
                ""
                if args.allow_other_instance
                else " Add --allow-other-instance to restore it here (server migration)."
            )
        )
        if args.allow_other_instance:
            problems.pop()
    foreign = snapshot.meta.get("instance_id") != instance.instance_id
    if foreign and not problems:
        identity = backup.identity_of(snapshot)
        other = install.instance_using_bot(int(identity["bot_id"]))
        if other and other != instance.name:
            problems.append(
                f"The backup's bot is used by instance '{other}' on this server; one bot needs one instance."
            )
        else:
            ui.warn(
                f"This instance will take over the backup's identity: {identity['admin_origin']}, "
                f"{identity['payment_origin']}, bot @{identity.get('bot_username') or identity['bot_id']}, "
                f"owner {identity['owner_telegram_id']}."
            )
    if problems:
        for problem in problems:
            ui.fail(problem)
        return 1
    impact = backup.restore_impact(compose, snapshot.created_at)
    ui.warn(f"Restoring replaces the CURRENT database and private files with the state of {snapshot.created_at}.")
    ui.warn("Everything recorded after that time is removed from FlexVPN, including:")
    for label, count in impact.items():
        ui.info(f"{label}: {count}")
    ui.warn("Bank deposits, SMS and receipts after the backup must be reconciled manually afterwards.")
    ui.info("Before restoring, a pre-restore backup is taken and the current database is kept inside")
    ui.info("PostgreSQL under a new name, so this restore itself can be undone.")
    if not ui.interactive:
        ui.fail("Restore requires an interactive terminal and typed confirmations.")
        return 2
    if not ui.type_to_confirm(instance.name, "Step 1 of 2: confirm the instance."):
        ui.warn("Restore aborted. Nothing was changed.")
        return 1
    if not ui.type_to_confirm("RESTORE", "Step 2 of 2: confirm that later data will be removed."):
        ui.warn("Restore aborted. Nothing was changed.")
        return 1
    keep = ui.confirm("Keep customers in maintenance mode until you reconcile payments (recommended)?", default=True)
    with instance.lock():
        backup.restore(instance, compose, runner, ui, snapshot, keep_maintenance=keep, adopt_identity=foreign)
    result = health.wait_ready(instance, compose)
    for probe in result.probes:
        ui.status_line(probe.label, probe.name, probe.detail)
    return 0 if result.core_ok else 3


# -- update, repair, uninstall --------------------------------------------------------------


def cmd_update(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    compose = Compose(instance, runner)
    secrets_of(instance, ui)
    with instance.lock():
        ui.header("Update from GitHub")
        ui.info(f"Source: {OFFICIAL_REPOSITORY}")
        try:
            plan = update.build_plan(instance, runner, args.channel, args.to)
        except update.UpdateError as error:
            ui.fail(str(error))
            return 1
        update.show_plan(ui, instance, plan)
        if plan.target is None:
            return 0
        if args.check or args.dry_run:
            ui.info("Dry run: nothing was changed." if args.dry_run else "Run `sudo flexvpn update` to apply it.")
            return 0
        if args.channel == "main" and not args.to and not args.yes:
            if not ui.type_to_confirm("main", "Confirm that you want the development branch."):
                return 1
        try:
            return update.apply(instance, compose, runner, ui, plan, confirmed=args.yes)
        except (update.UpdateError, CommandError, backup.BackupError) as error:
            ui.fail(str(error))
            return 1


def cmd_repair(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    compose = Compose(instance, runner)
    secrets_of(instance, ui)
    if args.images:
        current = set(f"{name}:{instance.image_tag}" for name in config.image_names(instance).values())
        result = runner.run(
            [
                "docker",
                "image",
                "ls",
                "--filter",
                f"label=io.flexvpn.instance-id={instance.instance_id}",
                "--format",
                "{{.Repository}}:{{.Tag}}",
            ],
            check=False,
        )
        old = [image for image in result.stdout.split() if image not in current]
        if not old:
            ui.info("No old images of this instance.")
            return 0
        ui.info("Old images of this instance: " + ", ".join(old))
        if confirm(ui, args, "Remove them?"):
            runner.run(["docker", "image", "rm", *old], check=False)
        return 0
    if args.logs:
        log = instance.log_path
        if log.is_file() and log.stat().st_size > 5 * 1024**2:
            data = log.read_bytes()[-2 * 1024**2 :]
            config.write_text_private(log, data.decode("utf-8", "replace"))
            ui.ok("Manager log trimmed to its last 2 MB.")
        else:
            ui.info("The manager log is small; nothing to trim.")
        return 0
    with instance.lock():
        if instance.status in ("installing", "failed") and not instance.phase_done("verify"):
            ui.info("Resuming the unfinished installation.")
            return install._resume(instance, args, ui, runner, None)
        if instance.status == "app-removed":
            for phase in ("images", "services", "proxy", "verify"):
                instance.data.get("phases", {}).pop(phase, None)
            instance.save()
            return install._resume(instance, args, ui, runner, None)
        ui.info("Regenerating the Compose override from the manifest and validating it.")
        install.write_override(instance)
        compose.run("config", "--quiet", timeout=120)
        install._check_published_ports(instance, compose)
        install._owned_volumes_ok(instance, runner)
        install.ensure_proxy_trust(instance, compose, runner)
        if not install.images_present(instance, runner):
            install.build_images(instance, compose, runner, ui)
        wanted = compose.with_companions(["db", "redis", "api", "worker", "admin", "payment"])
        if instance.settings.get("start_bot", True):
            wanted.append("bot")
        compose.start(wanted, check=False)
        try:
            instance.settings.setdefault("proxy", {})["state"] = proxy.apply(instance, runner, ui)
        except (proxy.ProxyError, CommandError) as error:
            ui.warn(f"Reverse proxy: {error}")
        try:
            install.install_manager(instance.app_dir, runner, ui)
        except install.InstallError as error:
            ui.warn(str(error))
        result = health.wait_ready(instance, compose)
        instance.data["status"] = "installed" if result.core_ok else "degraded"
        instance.add_history("repair", instance.status)
        instance.save()
    final = health.collect(instance, compose, public=True)
    install.print_health(ui, final)
    return 0 if final.core_ok else 3


def cmd_uninstall(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    purge = args.purge
    ui.header(
        ("FULL DATA PURGE" if purge else "Remove application (data preserved)") + f" - instance '{instance.name}'"
    )
    items, remaining = uninstall.plan(instance, runner, ui, purge=purge, include_backups=args.include_backups)
    uninstall.show(ui, items, remaining, purge=purge)
    if args.dry_run:
        ui.info("Dry run: nothing was changed.")
        return 0
    if purge:
        if ui.interactive:
            if not ui.type_to_confirm(instance.name, "Type the instance name to confirm the purge."):
                ui.warn("Purge aborted. Nothing was changed.")
                return 1
            if not ui.confirm("Last chance: permanently delete all data listed above?", default=False):
                ui.warn("Purge aborted. Nothing was changed.")
                return 1
            if args.include_backups and not ui.confirm("Also delete the server backups listed above?", default=False):
                items, remaining = uninstall.plan(instance, runner, ui, purge=True, include_backups=False)
        elif not (args.yes and args.confirm_instance == instance.name):
            ui.fail("Non-interactive purge requires --yes and --confirm-instance with the instance name.")
            return 2
    elif ui.interactive:
        if not (args.yes or ui.confirm("Remove the application now? Data stays on the server.", default=False)):
            ui.warn("Aborted. Nothing was changed.")
            return 1
    elif not (args.yes and args.confirm_instance == instance.name):
        ui.fail("Non-interactive removal requires --yes and --confirm-instance with the instance name.")
        return 2
    with instance.lock():
        return uninstall.execute(instance, ui, items, purge=purge)


def cmd_watch(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    """Issue #102: one round of owner alerts (the systemd timer runs this every 5 minutes)."""
    from flexvpn_ops import watch

    if args.install_timer:
        if watch.ensure_timer(instance, runner, ui):
            ui.ok(f"Health watch timer enabled ({watch.unit_names(instance)[1].name}, every 5 minutes).")
        return 0
    if args.remove_timer:
        removed = watch.remove_timer(instance, runner)
        ui.ok("Removed: " + ", ".join(str(p) for p in removed) if removed else "No watch timer of this instance.")
        return 0
    if args.disk_levels is not None or args.restarts is not None:
        values: dict[str, object] = {}
        if args.disk_levels is not None:
            values["disk_levels"] = [int(v) for v in args.disk_levels.split(",") if v.strip()]
        if args.restarts is not None:
            values["restarts_per_hour"] = args.restarts
        watch.save_config(instance, values)
        ui.ok("Watch thresholds saved; they apply from the next round.")
        return 0
    if args.status:
        state = watch.load_state(instance)
        settings = watch.load_config(instance)
        ui.header("Health watch")
        ui.table(
            [
                ("Disk alert levels", ", ".join(f"{v}%" for v in settings["disk_levels"])),
                ("Restarts per hour", str(settings["restarts_per_hour"])),
                ("Active alerts", str(len(state.get("alerts", {})))),
                ("Messages waiting for Telegram", str(len(state.get("queue", [])))),
            ]
        )
        for alert in state.get("alerts", {}).values():
            ui.warn(alert["text"])
        return 0
    compose = Compose(instance, runner)
    probes = watch.InstanceProbes(instance, compose)
    owner = instance.settings.get("owner_telegram_id")
    token = probes.bot_token()
    if token:
        ui.redact.add(token)

    def send(text: str) -> bool:
        if not token or not owner:
            return False
        return telegram.send_message(token, int(owner), text).ok

    # Item 18: an update, restore or other manager operation stops containers on purpose; the
    # check is skipped while it holds the instance lock, so no false alert reaches the owner.
    try:
        with instance.lock():
            outcome = watch.run_once(instance, probes, send)
    except manifest.ManifestError:
        ui.info("Another manager operation is running; this health check is skipped.")
        return 0
    for text in outcome.sent:
        ui.log(f"watch sent: {text}")
    if outcome.queued:
        ui.warn(f"{outcome.queued} alert message(s) wait until Telegram can be reached.")
    if outcome.active:
        ui.warn(f"{len(outcome.active)} active alert(s); see `sudo flexvpn watch --status`.")
    else:
        ui.ok("No active alerts.")
    return 0


def cmd_help(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance | None) -> int:
    ui.header("FlexVPN help and documentation")
    ui.table(
        [
            ("Installation guide (English)", f"{DOCS}/installation/README.md"),
            ("Installation guide (Persian)", f"{DOCS}/installation/README.fa.md"),
            ("Troubleshooting (English)", f"{DOCS}/TROUBLESHOOTING.md"),
            ("Troubleshooting (Persian)", f"{DOCS}/TROUBLESHOOTING.fa.md"),
            ("Configuration reference", f"{DOCS}/CONFIGURATION.md"),
            ("Security policy", "https://github.com/azumirax/flexvpn./blob/main/SECURITY.md"),
        ]
    )
    if instance is not None:
        ui.info(f"Local copy of the docs: {instance.app_dir / 'docs'}")
        ui.info(f"Manager log: {instance.log_path}")
    ui.section("Commands")
    ui.table(
        [
            ("sudo flexvpn", "interactive menu"),
            ("sudo flexvpn status", "overview and health"),
            ("sudo flexvpn start|stop|restart [service]", "control this instance only"),
            ("sudo flexvpn logs [service] [--follow] [--errors]", "redacted logs"),
            ("sudo flexvpn doctor", "diagnostics and conflict check"),
            ("sudo flexvpn config [show|set-ports|...]", "configuration"),
            ("sudo flexvpn bot [status|check|test-message|open|close|rotate-token|switch-bot]", "bot and owner"),
            ("sudo flexvpn provider", "provider status"),
            ("sudo flexvpn payments", "payments and SMS health"),
            ("sudo flexvpn backup [create|list|verify|export|import|prune]", "backups"),
            ("sudo flexvpn restore <id>", "guarded restore"),
            ("sudo flexvpn update [--check|--dry-run]", "update from GitHub"),
            ("sudo flexvpn repair", "regenerate, resume, restart"),
            ("sudo flexvpn uninstall [--purge] [--dry-run]", "remove this instance"),
            ("flexvpn preflight", "read-only server check"),
        ]
    )
    ui.info("Every command accepts --help.")
    return 0


# -- interactive menu -------------------------------------------------------------------------

MENU = (
    ("1", "System Overview & Health"),
    ("2", "Start / Stop / Restart Services"),
    ("3", "View Logs"),
    ("4", "Diagnostics & Conflict Check"),
    ("5", "Configuration & Domains"),
    ("6", "Bot & Owner Settings"),
    ("7", "Provider Connections"),
    ("8", "Payments & SMS Health"),
    ("9", "Create / Verify Backups"),
    ("10", "Restore Backup"),
    ("11", "Update from GitHub"),
    ("12", "Repair & Maintenance"),
    ("13", "Uninstall FlexVPN"),
    ("14", "Help & Documentation"),
    ("0", "Exit"),
)


def _count(value: str) -> str:
    if not value.isdigit():
        raise ValueError("Enter a number.")
    return str(int(value))


def _sub(ui: UI, title: str, options: list[tuple[str, str]]) -> str:
    return ui.choose(title, [*options, ("back", "Back to main menu")], options[0][0])


def menu(parser: argparse.ArgumentParser, ui: UI, runner: Runner, instance: Instance, base: list[str]) -> int:
    def run(*argv: str) -> None:
        args = parser.parse_args([*base, *argv])
        try:
            dispatch(args, ui, runner, instance)
        except Exit:
            pass
        except Abort as error:
            ui.warn(str(error) or "Cancelled.")
        except KeyboardInterrupt:
            ui.write("")
            ui.warn("Cancelled.")
        except (
            CommandError,
            manifest.ManifestError,
            backup.BackupError,
            proxy.ProxyError,
            ValueError,
            OSError,
        ) as error:
            ui.fail(str(error))
        ui.pause()

    while True:
        ui.header(f"FlexVPN Server Manager - instance '{instance.name}' ({instance.status})")
        for key, label in MENU:
            ui.write(f"  {key:>2}. {label}")
        try:
            choice = ui._read("Select an option: ").strip()
        except (Abort, KeyboardInterrupt):
            ui.write("")
            return 0
        try:
            if choice == "0":
                return 0
            elif choice == "1":
                run("status")
            elif choice == "2":
                action = _sub(
                    ui,
                    "Service operations",
                    [("start", "Start services"), ("stop", "Stop services"), ("restart", "Restart services")],
                )
                if action != "back":
                    target = ui.choose(
                        "Which services?",
                        [("all", "All services of this instance"), *[(s, s) for s in SERVICES]],
                        "all",
                    )
                    run(action, *(() if target == "all" else (target,)))
            elif choice == "3":
                target = ui.choose(
                    "Which logs?",
                    [("all", "All services"), *[(s, s) for s in SERVICES], ("proxy", "Reverse proxy")],
                    "all",
                )
                view = ui.choose(
                    "View",
                    [
                        ("tail", "Last 200 lines"),
                        ("errors", "Errors only (last 2000 lines)"),
                        ("follow", "Follow live (Ctrl+C to stop)"),
                    ],
                    "tail",
                )
                extra = {
                    "tail": ("--tail", "200"),
                    "errors": ("--tail", "2000", "--errors"),
                    "follow": ("--tail", "50", "--follow"),
                }[view]
                run("logs", *(() if target == "all" else (target,)), *extra)
            elif choice == "4":
                run("doctor")
            elif choice == "5":
                action = _sub(
                    ui,
                    "Configuration",
                    [
                        ("show", "Show configuration (secrets hidden)"),
                        ("set-ports", "Change loopback ports"),
                        ("proxy-apply", "Re-apply reverse-proxy routes"),
                        ("set-backup-bot", "Set backup delivery bot"),
                        ("clear-backup-bot", "Remove backup delivery bot"),
                    ],
                )
                if action != "back":
                    run("config", action)
            elif choice == "6":
                action = _sub(
                    ui,
                    "Bot and owner",
                    [
                        ("status", "Bot status"),
                        ("check", "Verify token and webhook with Telegram"),
                        ("test-message", "Send a test message to the owner"),
                        ("open", "Open the bot to customers"),
                        ("close", "Maintenance mode for customers"),
                        ("rotate-token", "Rotate the bot token"),
                        ("switch-bot", "Switch to a different bot"),
                    ],
                )
                if action != "back":
                    run("bot", action)
            elif choice == "7":
                action = _sub(
                    ui,
                    "Providers",
                    [
                        ("status", "Provider status"),
                        ("set", "Set PasarGuard credentials"),
                        ("clear", "Remove PasarGuard credentials"),
                        ("set-xui", "Set X-UI panel credentials"),
                        ("clear-xui", "Remove X-UI panel credentials"),
                        ("auto", "Provider mutations: automatic (default)"),
                        ("disable", "Provider mutations: emergency stop"),
                        ("enable", "Provider mutations: always on"),
                    ],
                )
                if action == "status":
                    run("provider", "--check-connection")
                elif action == "set":
                    run("config", "set-pasarguard")
                elif action == "clear":
                    run("config", "clear-pasarguard")
                elif action in ("set-xui", "clear-xui"):
                    run("config", action)
                elif action in ("auto", "enable", "disable"):
                    run("config", "provider-mutations", action)
            elif choice == "8":
                run("payments")
            elif choice == "9":
                action = _sub(
                    ui,
                    "Backups",
                    [
                        ("create", "Create a backup now"),
                        ("list", "List backups"),
                        ("verify", "Verify a backup"),
                        ("export", "Export a backup to a file"),
                        ("prune", "Delete old manual backups"),
                    ],
                )
                if action in ("verify", "export"):
                    items = backup.snapshots(instance)
                    if not items:
                        ui.info("No backups yet.")
                        continue
                    chosen = ui.choose("Which backup?", [(s.id, f"{s.id} ({s.kind})") for s in items], items[-1].id)
                    if action == "export":
                        run(
                            "backup",
                            "export",
                            chosen,
                            "--to",
                            ui.ask("Export file path", default=f"/root/{chosen}.tar.gz"),
                        )
                    else:
                        run("backup", "verify", chosen)
                elif action == "prune":
                    run(
                        "backup",
                        "prune",
                        "--keep",
                        ui.ask("Keep how many manual backups", default="10", validate=_count),
                    )
                elif action != "back":
                    run("backup", action)
            elif choice == "10":
                items = backup.snapshots(instance)
                if not items:
                    ui.info("No backups to restore.")
                    continue
                chosen = ui.choose(
                    "Restore which backup?", [(s.id, f"{s.id} ({s.kind}, {s.created_at})") for s in items], items[-1].id
                )
                run("restore", chosen)
            elif choice == "11":
                action = _sub(
                    ui,
                    "Update from GitHub",
                    [
                        ("check", "Check for a stable release"),
                        ("dry-run", "Show the update plan (no changes)"),
                        ("apply", "Update to the latest stable release"),
                        ("main", "Check the development branch (not a stable release)"),
                    ],
                )
                if action == "check":
                    run("update", "--check")
                elif action == "dry-run":
                    run("update", "--dry-run")
                elif action == "apply":
                    run("update")
                elif action == "main":
                    run("update", "--channel", "main", "--check")
            elif choice == "12":
                action = _sub(
                    ui,
                    "Repair and maintenance",
                    [
                        ("repair", "Regenerate configuration, restart and re-check (or resume installation)"),
                        ("images", "Remove old images of this instance"),
                        ("logs", "Trim the manager log"),
                    ],
                )
                if action == "repair":
                    run("repair")
                elif action in ("images", "logs"):
                    run("repair", f"--{action}")
            elif choice == "13":
                action = _sub(
                    ui,
                    "Uninstall",
                    [
                        ("dry", "Show what would be removed (no changes)"),
                        ("app", "Remove the application, keep all data (default)"),
                        ("purge", "FULL DATA PURGE of this instance"),
                    ],
                )
                if action == "dry":
                    run("uninstall", "--dry-run")
                elif action == "app":
                    run("uninstall")
                elif action == "purge":
                    run("uninstall", "--purge", "--include-backups")
                    if instance.name not in manifest.registered():
                        return 0
            elif choice == "14":
                run("help")
            else:
                ui.warn("Enter a number from the menu.")
        except (Abort, KeyboardInterrupt):
            ui.write("")
            continue


# -- parser and dispatch ----------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flexvpn",
        description="FlexVPN server manager. Without a command it opens the interactive menu.",
    )
    parser.add_argument("--instance", help="instance name (needed when several are installed)")
    parser.add_argument("--no-color", action="store_true", help="disable colored output")
    commands = parser.add_subparsers(dest="command")

    preflight_parser = commands.add_parser("preflight", help="read-only server check (no changes)")
    preflight_parser.add_argument("--json", action="store_true", help="machine-readable output")
    preflight_parser.add_argument("--offline", action="store_true", help="skip network reachability checks")
    preflight_parser.add_argument("--instance-name", default="main", help="planned instance name")
    preflight_parser.add_argument("--base-dir", help="planned install directory")
    preflight_parser.add_argument("--admin-domain")
    preflight_parser.add_argument("--payment-domain")
    for service, default in config.DEFAULT_PORTS.items():
        preflight_parser.add_argument(f"--{service}-port", type=int, default=default)

    install_parser = commands.add_parser("install", help="guided installation (run via scripts/install.sh)")
    install_parser.add_argument("--resume", metavar="INSTANCE", help="continue an unfinished installation")
    install_parser.add_argument("--answers", metavar="FILE", help="0600 JSON answers file for --non-interactive")
    install_parser.add_argument("--non-interactive", action="store_true", help="never prompt (requires --answers)")
    install_parser.add_argument(
        "--accept-prerequisites", action="store_true", help="consent to installing missing prerequisites"
    )
    install_parser.add_argument(
        "--accept-plan", action="store_true", help="consent to applying the reviewed configuration"
    )
    install_parser.add_argument("--offline", action="store_true", help="skip network reachability checks")

    status = commands.add_parser("status", help="overview and health")
    status.add_argument("--json", action="store_true")
    status.add_argument("--no-https", action="store_true", help="skip public HTTPS checks")
    for action in ("start", "stop", "restart"):
        sub = commands.add_parser(action, help=f"{action} services of this instance")
        sub.add_argument("services", nargs="*", help=", ".join(SERVICES) + " (default: all)")
        sub.add_argument("--yes", action="store_true")
    logs = commands.add_parser("logs", help="view redacted logs")
    logs.add_argument("services", nargs="*", help=", ".join(SERVICES) + ", migrate, proxy")
    logs.add_argument("--tail", type=int, default=200)
    logs.add_argument("--since", help="e.g. 30m, 2h, 2024-01-01T00:00:00")
    logs.add_argument("--follow", "-f", action="store_true")
    logs.add_argument("--errors", action="store_true", help="only lines that look like errors")
    doctor = commands.add_parser("doctor", help="diagnostics and conflict check")
    doctor.add_argument("--json", action="store_true")
    doctor.add_argument("--offline", action="store_true")
    doctor.add_argument("--telegram", action="store_true", help="also ask Telegram whether a webhook is set")

    config_parser = commands.add_parser("config", help="show or change configuration")
    config_sub = config_parser.add_subparsers(dest="config_action")
    config_sub.add_parser("show")
    ports_parser = config_sub.add_parser("set-ports")
    for service in ("api", "admin", "payment"):
        ports_parser.add_argument(f"--{service}", type=int)
    pasarguard = config_sub.add_parser("set-pasarguard")
    pasarguard.add_argument("--origin")
    # One secret slot per PasarGuard panel (Issue #78); slot 1 is the original setting.
    pasarguard.add_argument("--slot", type=int, choices=(1, 2, 3), default=1)
    clear_pasarguard = config_sub.add_parser("clear-pasarguard")
    clear_pasarguard.add_argument("--slot", type=int, choices=(1, 2, 3), default=1)
    # Issue #101: one X-UI panel; URL and username may be typed, the password is always asked.
    xui = config_sub.add_parser("set-xui")
    xui.add_argument("--url")
    config_sub.add_parser("clear-xui")
    backup_bot = config_sub.add_parser("set-backup-bot")
    backup_bot.add_argument("--chat-id")
    config_sub.add_parser("clear-backup-bot")
    mutations = config_sub.add_parser("provider-mutations")
    mutations.add_argument("state", choices=("auto", "enable", "disable"))
    mutations.add_argument("--yes", action="store_true")
    config_sub.add_parser("proxy-apply")

    bot = commands.add_parser("bot", help="bot and owner settings")
    bot.add_argument(
        "bot_action",
        nargs="?",
        choices=("status", "check", "test-message", "open", "close", "rotate-token", "switch-bot"),
    )
    bot.add_argument("--yes", action="store_true")
    provider_parser = commands.add_parser("provider", help="provider connection status (read-only)")
    provider_parser.add_argument("--check-connection", action="store_true", help="TLS reachability of the panel")
    provider_parser.add_argument("--yes", action="store_true")
    commands.add_parser("payments", help="payments and SMS health (read-only)")

    backup_parser = commands.add_parser("backup", help="create, list and verify backups")
    backup_sub = backup_parser.add_subparsers(dest="backup_action")
    create = backup_sub.add_parser("create")
    create.add_argument("--consistent", action="store_true", help="stop writers during the backup")
    create.add_argument("--yes", action="store_true")
    backup_sub.add_parser("list")
    verify = backup_sub.add_parser("verify")
    verify.add_argument("id")
    verify_app = backup_sub.add_parser("verify-app")
    verify_app.add_argument("archive")
    prune = backup_sub.add_parser("prune")
    prune.add_argument("--keep", type=int, default=10)
    prune.add_argument("--dry-run", action="store_true")
    export = backup_sub.add_parser("export")
    export.add_argument("id")
    export.add_argument("--to", required=True)
    import_parser = backup_sub.add_parser("import")
    import_parser.add_argument("file")

    restore = commands.add_parser("restore", help="guarded restore of a backup")
    restore.add_argument("id", nargs="?")
    restore.add_argument("--allow-other-instance", action="store_true")
    restore.add_argument("--drop-retained", metavar="DATABASE")

    update_parser = commands.add_parser("update", help="update from GitHub")
    update_parser.add_argument("--check", action="store_true", help="only report available versions")
    update_parser.add_argument("--dry-run", action="store_true", help="show the full plan without changes")
    update_parser.add_argument("--channel", choices=("stable", "main"), default="stable")
    update_parser.add_argument("--to", help="a release tag or a commit of the official main branch")
    update_parser.add_argument("--yes", action="store_true")

    repair = commands.add_parser("repair", help="regenerate configuration, resume or restart")
    repair.add_argument("--images", action="store_true", help="remove old images of this instance")
    repair.add_argument("--logs", action="store_true", help="trim the manager log")
    repair.add_argument("--yes", action="store_true")

    remove = commands.add_parser("uninstall", help="remove the application (data kept) or purge")
    remove.add_argument("--purge", action="store_true", help="also delete all data of this instance")
    remove.add_argument("--include-backups", action="store_true", help="with --purge: also delete server backups")
    remove.add_argument("--dry-run", action="store_true")
    remove.add_argument("--yes", action="store_true")
    remove.add_argument("--confirm-instance", help="instance name (non-interactive confirmation)")

    watch_parser = commands.add_parser("watch", help="owner alerts: disk, backups, containers, bot (timer)")
    watch_parser.add_argument("--status", action="store_true", help="show thresholds and active alerts")
    watch_parser.add_argument("--disk-levels", help="comma-separated alert levels in percent (default 80,90,95)")
    watch_parser.add_argument("--restarts", type=int, help="restarts within an hour that raise an alert (default 3)")
    watch_parser.add_argument("--install-timer", action="store_true", help="install the 5-minute systemd timer")
    watch_parser.add_argument("--remove-timer", action="store_true", help="remove this instance's watch timer")
    commands.add_parser("help", help="documentation links and commands")
    commands.add_parser("version", help="manager version")
    return parser


HANDLERS: dict[str, Callable[..., int]] = {
    "status": cmd_status,
    "start": cmd_service,
    "stop": cmd_service,
    "restart": cmd_service,
    "logs": cmd_logs,
    "doctor": cmd_doctor,
    "config": cmd_config,
    "bot": cmd_bot,
    "provider": cmd_provider,
    "payments": cmd_payments,
    "backup": cmd_backup,
    "restore": cmd_restore,
    "update": cmd_update,
    "repair": cmd_repair,
    "uninstall": cmd_uninstall,
    "watch": cmd_watch,
}


def dispatch(args: argparse.Namespace, ui: UI, runner: Runner, instance: Instance) -> int:
    if args.command in ("start", "stop", "restart"):
        args.action = args.command
    return HANDLERS[args.command](args, ui, runner, instance)


def run_preflight(args: argparse.Namespace, ui: UI, runner: Runner) -> int:
    base = config.base_dir(args.base_dir) if args.base_dir else None
    domains = tuple(config.domain(d) for d in (args.admin_domain, args.payment_domain) if d)
    plan = preflight.Plan(
        instance=config.instance_name(args.instance_name),
        base_dir=base,
        ports={"api": args.api_port, "admin": args.admin_port, "payment": args.payment_port},
        domains=domains,
    )
    if not args.json:
        ui.header("FlexVPN preflight (read-only)")
    report = preflight.run(runner, plan, network_checks=not args.offline)
    if args.json:
        print(report.to_json())
    else:
        preflight.print_report(ui, report)
    return 1 if report.failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    ui = UI(color=False if args.no_color else None)
    if getattr(args, "non_interactive", False):
        ui.interactive = False
    runner = Runner(ui)
    try:
        if args.command == "version":
            print(f"flexvpn manager {OPS_VERSION}")
            return 0
        if args.command == "preflight":
            return run_preflight(args, ui, runner)
        if args.command == "install":
            if args.non_interactive and not args.answers:
                ui.fail("--non-interactive requires --answers FILE.")
                return 2
            return install.run(args, ui, runner)
        if args.command == "help":
            # Help never prompts: it names an instance only when that is unambiguous.
            names = sorted(manifest.registered()) if system.is_root() else []
            chosen = args.instance or (names[0] if len(names) == 1 else None)
            return cmd_help(args, ui, runner, manifest.load_registered(chosen) if chosen else None)
        require_root(ui)
        instance = resolve_instance(args, ui)
        if instance.state_dir.is_dir():
            ui.open_log(instance.log_path)
        if args.command is None:
            if not ui.interactive:
                parser.print_help()
                return 2
            base = ["--instance", instance.name] + (["--no-color"] if args.no_color else [])
            return menu(parser, ui, runner, instance, base)
        return dispatch(args, ui, runner, instance)
    except Exit as stop:
        return stop.code
    except KeyboardInterrupt:
        ui.write("")
        ui.warn("Interrupted.")
        return 130
    except Abort as error:
        ui.warn(str(error) or "Aborted.")
        return 1
    except (
        manifest.ManifestError,
        CommandError,
        backup.BackupError,
        proxy.ProxyError,
        update.UpdateError,
        ValueError,
        OSError,
    ) as error:
        ui.fail(str(error))
        return 1
    finally:
        ui.close_log()
