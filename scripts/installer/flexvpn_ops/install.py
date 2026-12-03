"""Guided, resumable installation of one isolated FlexVPN instance."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from flexvpn_ops import (
    OFFICIAL_REPOSITORY,
    OPS_VERSION,
    config,
    docker,
    health,
    manifest,
    preflight,
    prereqs,
    proxy,
    system,
    telegram,
    wizard,
)
from flexvpn_ops.docker import Compose
from flexvpn_ops.manifest import Instance
from flexvpn_ops.system import CommandError, Runner
from flexvpn_ops.ui import UI, Abort

SOURCE_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PREFIX = Path("/opt/flexvpn")
BACKUP_PREFIX = Path(os.environ.get("FLEXVPN_OPS_BACKUP_PREFIX", "/var/backups/flexvpn"))
STEPS = 5
# Issue #93: the owner test message never names the internal project (telegram.py refuses it).
INSTALL_TEST_MESSAGE = "Installation test: this bot can message you. Send /start to open the menu."
PHASES = (
    "directories",
    "source",
    "manager",
    "environment",
    "compose",
    "images",
    "database",
    "bootstrap",
    "maintenance",
    "services",
    "proxy",
    "verify",
)


class InstallError(RuntimeError):
    pass


@dataclass
class Answers:
    instance: str = "main"
    base_dir: Path = DEFAULT_PREFIX / "main"
    bot_token: str = ""
    owner_telegram_id: int = 0
    owner_username: str = ""
    # Commercial brand for this instance (P5-U14); "" shows a neutral label until one is saved.
    brand_name: str = ""
    bot_username: str = ""
    proxy_mode: str = "manual"
    https_port: int = 443
    admin_host: str = ""
    payment_host: str = ""
    certs: dict[str, str] = field(default_factory=dict)
    ports: dict[str, int] = field(default_factory=lambda: dict(config.DEFAULT_PORTS))
    maintenance_on_start: bool = True
    start_bot: bool = True
    sms_gateway_planned: bool = False
    pasarguard_origin: str = ""
    pasarguard_api_key: str = ""
    backup_bot_token: str = ""
    backup_chat_id: str = ""
    telegram_checks: bool = True
    use_pasarguard: bool = False
    use_backup_bot: bool = False
    install_caddy: bool = False

    @property
    def admin_origin(self) -> str:
        return config.origin(self.admin_host, self.https_port)

    @property
    def payment_origin(self) -> str:
        return config.origin(self.payment_host, self.https_port)

    def drop_disabled(self) -> None:
        """Answers kept for Back/edit but switched off before Apply are not applied."""
        if not self.use_pasarguard:
            self.pasarguard_origin = self.pasarguard_api_key = ""
        if not self.use_backup_bot:
            self.backup_bot_token = self.backup_chat_id = ""
        if self.proxy_mode != "nginx":
            self.certs = {}


# -- source repository ----------------------------------------------------------------------


def source_revision(runner: Runner) -> tuple[str, str, bool, str]:
    """(commit, describe, dirty, origin url) of the checkout the installer runs from.

    Read-only: `--no-optional-locks` and no `describe --dirty`, which would rewrite the index of
    the operator's checkout as root.
    """
    if not system.which("git"):
        raise InstallError("Git is required to read the checkout. Install it with: sudo apt-get install -y git")
    if not (SOURCE_ROOT / ".git").exists() or not (SOURCE_ROOT / "compose.yaml").is_file():
        raise InstallError(
            f"{SOURCE_ROOT} is not a FlexVPN git checkout. Clone the repository with git and run "
            "scripts/install.sh from inside it."
        )
    git = ["git", "--no-optional-locks", "-c", f"safe.directory={SOURCE_ROOT}", "-C", str(SOURCE_ROOT)]
    commit = runner.run([*git, "rev-parse", "HEAD"]).stdout.strip()
    describe = runner.run([*git, "describe", "--tags", "--always"], check=False).stdout.strip()
    dirty = bool(runner.run([*git, "status", "--porcelain", "--untracked-files=no"]).stdout.strip())
    origin = runner.run([*git, "remote", "get-url", "origin"], check=False).stdout.strip()
    return commit, describe or commit[:12], dirty, origin


# -- manager installation -------------------------------------------------------------------


def manager_version() -> str:
    """The installed `flexvpn` command's version (this process's when none is installed)."""
    try:
        return (manifest.MANAGER_LIB / "VERSION").read_text(encoding="ascii").split()[0]
    except (OSError, IndexError, UnicodeDecodeError):
        return OPS_VERSION


def project_version(app_dir: Path) -> str:
    """The application version declared by the installed checkout (backend/pyproject.toml)."""
    try:
        text = (app_dir / "backend" / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return "unknown"
    found = re.search(r'^version = "([^"]+)"', text, re.MULTILINE)
    return found.group(1) if found else "unknown"


def install_manager(source: Path, runner: Runner, ui: UI) -> None:
    """Copy the manager into a root-owned location and install the `flexvpn` wrapper."""
    lib = manifest.MANAGER_LIB
    wrapper = manifest.MANAGER_BIN
    if wrapper.exists() or wrapper.is_symlink():
        content = wrapper.read_text(encoding="utf-8", errors="replace") if wrapper.is_file() else ""
        if wrapper.is_symlink() or manifest.OWNED_MARKER not in content:
            raise InstallError(f"{wrapper} exists and was not installed by FlexVPN; refusing to replace it.")
    installed = lib / "VERSION"
    if installed.is_file():
        current = system.version_tuple(installed.read_text().split()[0])
        if current > system.version_tuple(OPS_VERSION):
            ui.info(f"A newer FlexVPN manager ({installed.read_text().split()[0]}) is already installed; keeping it.")
            return
    staging = lib.with_name(lib.name + ".new")
    if staging.exists():
        shutil.rmtree(staging)
    shutil.copytree(
        source / "scripts" / "installer", staging, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests")
    )
    (staging / "VERSION").write_text(f"{OPS_VERSION}\n", encoding="ascii")
    for path in [staging, *staging.rglob("*")]:
        os.chown(path, 0, 0)
        os.chmod(path, 0o755 if path.is_dir() else 0o644)
    old = lib.with_name(lib.name + ".old")
    if old.exists():
        shutil.rmtree(old)
    if lib.exists():
        os.replace(lib, old)
    os.replace(staging, lib)
    if old.exists():
        shutil.rmtree(old)
    python = "/usr/bin/python3" if Path("/usr/bin/python3").exists() else shutil.which("python3") or "python3"
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    config.write_text_private(
        wrapper,
        f'#!/bin/sh\n{manifest.OWNED_MARKER}\nexec {python} -I {lib}/main.py "$@"\n',
        0o755,
    )
    ui.ok(f"Installed the `flexvpn` manager command ({wrapper}).")


# -- wizard -----------------------------------------------------------------------------------


def instance_using_bot(bot_id: int) -> str | None:
    """Name of another installed instance that already polls this bot."""
    for name in manifest.registered():
        try:
            other = manifest.load_registered(name)
        except (manifest.ManifestError, OSError, ValueError):
            continue
        if other.settings.get("bot_id") == bot_id and other.status != "app-removed":
            return name
    return None


def check_instance_free(name: str) -> str:
    if name in manifest.registered():
        raise InstallError(f"An instance named '{name}' is already installed.")
    return name


def check_bot_unused(token: str) -> str:
    owner = instance_using_bot(config.bot_id_of(token))
    if owner:
        raise ValueError(
            f"This bot is already used by FlexVPN instance '{owner}'. A bot token must be polled by "
            "exactly one program; create another bot in @BotFather for this instance."
        )
    return token


def telegram_notice(ui: UI) -> None:
    ui.header("Before you continue: prepare your Telegram bot")
    for number, text in enumerate(
        (
            "In Telegram, open @BotFather, send /newbot (or /mybots for an existing bot) and copy the "
            "bot token. Keep it private: anyone with it controls the bot.",
            "Open YOUR new bot in Telegram with the account that will own FlexVPN and press START (or "
            "send /start). Telegram bots cannot start a private chat with someone who never started "
            "them, so without this step the bot cannot message you.",
            "Find your numeric Telegram user ID (digits only, e.g. 123456789). A @username is not an "
            "ID and never proves ownership.",
        ),
        start=1,
    ):
        ui.paragraph(f"{number}. {text}", hanging=3)
    ui.write("")
    ui.paragraph(
        "Pressing START does not configure anything by itself: the bot answers only after this "
        "installation finishes and its services are running. Do not run this token in another bot "
        "program at the same time: Telegram delivers updates to only one consumer."
    )


PORT_LABELS = {"api": "API (private)", "admin": "Admin web app", "payment": "Payment Mini App"}
PROXY_OPTIONS = (
    ("caddy", "Caddy on this server: automatic HTTPS (installs Caddy if missing, or adds a site file to your Caddy)"),
    ("nginx", "Existing Nginx: adds FlexVPN server blocks; you provide existing certificate files"),
    ("manual", "Manual: route snippets for your own proxy or tunnel; you configure it yourself"),
)
CERT_KEYS = (
    ("admin_cert", "admin", "certificate", "fullchain.pem"),
    ("admin_key", "admin", "private key", "privkey.pem"),
    ("payment_cert", "payment", "certificate", "fullchain.pem"),
    ("payment_key", "payment", "private key", "privkey.pem"),
)


def wizard_steps(ui: UI, answers: Answers, report: preflight.Report, wiz: wizard.Wizard) -> list[wizard.Step]:
    """Every pre-apply question. Values are read from and written to `answers` only."""
    from flexvpn_ops import ports as port_tools

    Step = wizard.Step
    existing = set(manifest.registered())
    listeners = port_tools.tcp_listeners()
    owners = report.facts.get("web_port_owners", {})
    detected = [check.detail for check in report.checks if check.id == "proxy"]

    def attr(name: str) -> dict[str, Any]:
        return {"load": lambda: getattr(answers, name), "store": lambda value: setattr(answers, name, value)}

    def show_detected() -> None:
        for detail in detected:
            ui.info(f"Detected: {detail}")

    def validate_name(value: str) -> str:
        name = config.instance_name(value)
        if name in existing:
            raise ValueError(f"An instance named '{name}' is already installed.")
        return name

    def validate_token(value: str) -> str:
        return check_bot_unused(config.bot_token(value))

    def validate_owner(value: str) -> int:
        number = config.telegram_id(value)
        if answers.bot_token and number == config.bot_id_of(answers.bot_token):
            raise ValueError("That is the bot's own ID; enter your personal account's ID.")
        return number

    def foreign_https_owner() -> bool:
        proxy_name = {"caddy": "caddy", "nginx": "nginx"}.get(answers.proxy_mode)
        return bool(proxy_name and set(owners.get(443, [])) - {proxy_name})

    def https_note() -> None:
        if answers.proxy_mode == "caddy" and foreign_https_owner():
            ui.warn("Port 443 is used by another program; FlexVPN never displaces it, so Caddy needs another port.")

    def https_after(value: int) -> None:
        if answers.proxy_mode == "caddy" and value != 443 and set(owners.get(80, [])) - {"caddy"}:
            ui.warn("Port 80 is busy: Caddy needs port 80 (or 443) to obtain certificates. Consider manual mode.")

    def validate_payment(value: str) -> str:
        host = config.domain(value)
        if host == answers.admin_host:
            raise ValueError("Use a different name than the Admin domain.")
        return host

    def domains_after(host: str) -> None:
        if config.is_reserved_domain(host):
            ui.warn(f"{host} is a reserved example name and can never receive a public certificate.")
        if answers.admin_host and answers.payment_host and answers.admin_host != answers.payment_host:
            ui.pairs([("Admin origin", answers.admin_origin), ("Payment origin", answers.payment_origin)])
            ui.paragraph("These origins are fixed after installation (the bootstrap refuses later changes).")

    def cert_step(key: str, site: str, kind: str, example: str) -> wizard.Step:
        host = (lambda: answers.admin_host) if site == "admin" else (lambda: answers.payment_host)
        return Step(
            key=f"cert_{key}",
            section="Domains and HTTPS",
            label=f"{site.capitalize()} {kind}",
            help=f"Existing {kind} file for the {site} domain, for example /etc/letsencrypt/live/<name>/{example}.",
            load=lambda: answers.certs.get(key, ""),
            store=lambda value: answers.certs.__setitem__(key, value),
            parse=_existing_file,
            when=lambda: answers.proxy_mode == "nginx",
            depends=(f"{site}_host",),
            before=lambda: ui.info(f"Domain: {host()}"),
        )

    def port_step(service: str) -> wizard.Step:
        def others() -> set[int]:
            return {answers.ports[name] for name in PORT_LABELS if name != service and f"port_{name}" in wiz.answered}

        def validate(value: str) -> int:
            number = config.port(value)
            if number in others():
                raise ValueError("Each service needs its own port.")
            clash = port_tools.conflicts(listeners, number)
            if clash:
                raise ValueError(f"127.0.0.1:{number} is in use by {clash[0].process_label}.")
            return number

        def default() -> str:
            return str(preflight.free_port_suggestion(listeners, config.DEFAULT_PORTS[service], others()))

        return Step(
            key=f"port_{service}",
            section="Local ports",
            label=f"{PORT_LABELS[service]} port",
            help=(
                "FlexVPN publishes three services on 127.0.0.1 only, for the reverse proxy; the "
                "database and Redis are never published."
                if service == "api"
                else ""
            ),
            load=lambda: answers.ports[service],
            store=lambda value: answers.ports.__setitem__(service, value),
            parse=validate,
            default=default,
        )

    def pasarguard_enabled() -> bool:
        return answers.use_pasarguard

    def backup_enabled() -> bool:
        return answers.use_backup_bot

    def validate_backup_token(value: str) -> str:
        token = config.bot_token(value)
        if token == answers.bot_token:
            raise ValueError("Use a separate bot for backups, not the customer bot.")
        return token

    yes_no = {"yes": True, "no": False}
    return [
        Step(
            key="instance",
            section="Instance",
            label="Instance name",
            help="Identifies this installation (Compose project, data volumes, directories). "
            "Use another name for a second, independent installation.",
            parse=validate_name,
            default=lambda: "main" if "main" not in existing else None,
            **attr("instance"),
        ),
        Step(
            key="base_dir",
            section="Instance",
            label="Install directory",
            help="Holds the code, private settings and state of this instance.",
            parse=lambda value: config.base_dir(value),
            default=lambda: str(DEFAULT_PREFIX / answers.instance),
            depends=("instance",),
            **attr("base_dir"),
        ),
        Step(
            key="bot_token",
            section="Telegram bot",
            label="Bot token",
            kind="secret",
            help="From @BotFather, shaped like 123456789:AA... It is hidden while you type and stored "
            "only in the instance's private configuration volume.",
            parse=validate_token,
            **attr("bot_token"),
        ),
        Step(
            key="owner_telegram_id",
            section="Telegram bot",
            label="Owner Telegram ID",
            help="Numeric user ID of the main owner: the account that pressed START in the bot.",
            parse=validate_owner,
            **attr("owner_telegram_id"),
        ),
        Step(
            key="owner_username",
            section="Telegram bot",
            label="Owner username",
            help="Optional @username of the owner. Descriptive only; it never proves ownership.",
            parse=config.telegram_username,
            optional=True,
            **attr("owner_username"),
        ),
        Step(
            key="proxy_mode",
            section="Domains and HTTPS",
            label="HTTPS integration",
            kind="choice",
            help="Telegram opens the Admin and the payment Mini App only over valid HTTPS. You need two "
            "DNS names (A/AAAA records) pointing to this server, such as admin.your-domain.com and "
            "pay.your-domain.com.",
            options=lambda: PROXY_OPTIONS,
            default=lambda: {"caddy": "caddy", "caddy-alt-port": "caddy", "nginx": "nginx"}.get(
                report.facts.get("proxy_recommendation", "manual"), "manual"
            ),
            before=show_detected,
            **attr("proxy_mode"),
        ),
        Step(
            key="https_port",
            section="Domains and HTTPS",
            label="Public HTTPS port",
            help="The port browsers and Telegram use for both web apps. Keep 443 unless another program serves it.",
            parse=config.https_port,
            default=lambda: "8443" if foreign_https_owner() else "443",
            depends=("proxy_mode",),
            before=https_note,
            after=https_after,
            **attr("https_port"),
        ),
        Step(
            key="admin_host",
            section="Domains and HTTPS",
            label="Admin domain",
            help="For example admin.example.com. Admins open the management app here.",
            parse=config.domain,
            after=domains_after,
            **attr("admin_host"),
        ),
        Step(
            key="payment_host",
            section="Domains and HTTPS",
            label="Payment Mini App domain",
            help="For example pay.example.com; must differ from the Admin domain.",
            parse=validate_payment,
            after=domains_after,
            **attr("payment_host"),
        ),
        *(cert_step(*item) for item in CERT_KEYS),
        *(port_step(service) for service in PORT_LABELS),
        Step(
            key="maintenance_on_start",
            section="Safe start",
            label="Maintenance mode at start",
            kind="confirm",
            help="Customers see a maintenance message while you set up plans, banks and cards in the "
            "Admin; admins are not affected. Open the bot later with `sudo flexvpn bot open`.",
            parse=lambda value: yes_no[value],
            default=lambda: "yes",
            **attr("maintenance_on_start"),
        ),
        Step(
            key="start_bot",
            section="Safe start",
            label="Start the bot after installing",
            kind="confirm",
            help="Telegram delivers a bot's updates to one program only. If another program still uses "
            "this token, answer No, stop it first, then run `sudo flexvpn start bot`.",
            parse=lambda value: yes_no[value],
            default=lambda: "yes",
            **attr("start_bot"),
        ),
        Step(
            key="sms_gateway_planned",
            section="Optional features",
            label="Android SMS gateway planned",
            kind="confirm",
            help="Automatic card-to-card matching uses an Android phone running SMS Gateway for Android "
            "(v1.77.0 verified) that posts bank SMS to <Admin origin>/webhooks/sms/<device-id>. Devices, "
            "keys and bank senders are set up later in the Admin. Without it an admin reviews every "
            "receipt (slower, still safe).",
            parse=lambda value: yes_no[value],
            default=lambda: "no",
            **attr("sms_gateway_planned"),
        ),
        Step(
            key="use_pasarguard",
            section="Optional features",
            label="PasarGuard credentials now",
            kind="confirm",
            help="Stored in this server's private settings. Provider changes (create/renew/delete users) "
            "stay DISABLED until you enable them after testing. In the Admin the connection must use the "
            "same panel URL and the secret reference secret://pasarguard/e2-test.",
            parse=lambda value: yes_no[value],
            default=lambda: "no",
            **attr("use_pasarguard"),
        ),
        Step(
            key="pasarguard_origin",
            section="Optional features",
            label="PasarGuard panel URL",
            help="The panel's HTTPS address, for example https://panel.example.com:8443.",
            parse=config.https_origin,
            when=pasarguard_enabled,
            **attr("pasarguard_origin"),
        ),
        Step(
            key="pasarguard_api_key",
            section="Optional features",
            label="PasarGuard API key",
            kind="secret",
            parse=config.api_key,
            when=pasarguard_enabled,
            **attr("pasarguard_api_key"),
        ),
        Step(
            key="use_backup_bot",
            section="Optional features",
            label="Backup delivery bot now",
            kind="confirm",
            help="Scheduled backup archives can also be sent to a dedicated Telegram bot and chat.",
            parse=lambda value: yes_no[value],
            default=lambda: "no",
            **attr("use_backup_bot"),
        ),
        Step(
            key="backup_bot_token",
            section="Optional features",
            label="Backup bot token",
            kind="secret",
            help="A separate bot from @BotFather, not the customer bot.",
            parse=validate_backup_token,
            when=backup_enabled,
            **attr("backup_bot_token"),
        ),
        Step(
            key="backup_chat_id",
            section="Optional features",
            label="Backup chat ID",
            help="Numeric chat ID, for example 123456789 or -1001234567890.",
            parse=lambda value: str(config.chat_id(value)),
            when=backup_enabled,
            **attr("backup_chat_id"),
        ),
        Step(
            key="brand_name",
            section="Brand",
            label="Commercial brand name",
            help="The name customers and admins see in the bot, the Home image, the Admin and the "
            "payment page, for example 'Azumi VPN' (Persian is fine). Leave empty to show a neutral "
            "label until a brand is saved. "
            "It can be changed later in the Admin (Settings > Brand). The bot's Telegram profile "
            "name is changed there separately, only when you confirm it.",
            parse=config.brand_name,
            optional=True,
            **attr("brand_name"),
        ),
        Step(
            key="telegram_checks",
            section="Checks",
            label="Check the token with Telegram",
            kind="confirm",
            help="Contacts api.telegram.org to confirm the token (getMe) and to see whether a webhook is "
            "set (getWebhookInfo). It never reads updates.",
            parse=lambda value: yes_no[value],
            default=lambda: "yes",
            **attr("telegram_checks"),
        ),
    ]


def _existing_file(value: str) -> str:
    path = Path(value.strip())
    if not path.is_absolute() or not path.is_file():
        raise ValueError(f"{path} is not an existing file.")
    return str(path)


def telegram_checks(ui: UI, answers: Answers) -> bool:
    """Optional authenticated checks. Returns False only for a definite token rejection."""
    ui.section("Telegram checks")
    if not answers.telegram_checks:
        ui.warn("Telegram checks skipped. The token will be verified when the bot starts.")
        return True
    me = telegram.get_me(answers.bot_token)
    if not me.ok:
        message = telegram.explain(me, action="Token check")
        if me.kind == "unauthorized":
            ui.fail(message)
            return False
        ui.warn(message + " Continuing; the bot start will be checked after installation.")
        return True
    answers.bot_username = str(me.data.get("username", ""))
    ui.ok(f"Token is valid for @{answers.bot_username} (bot id {me.data.get('id')}).")
    hook = telegram.webhook_info(answers.bot_token)
    if hook.ok and hook.data.get("url"):
        ui.warn(
            "A webhook is set for this bot, so another program probably receives its updates. "
            "FlexVPN uses polling and will not remove the webhook for you. Stop the other program "
            "and delete the webhook yourself (Bot API deleteWebhook) before starting FlexVPN's bot."
        )
    elif hook.ok:
        ui.ok("No webhook is set.")
    ui.info("Another program may still be polling this token; that cannot be detected safely")
    ui.info("before start. After installation `sudo flexvpn bot check` reports polling conflicts.")
    return True


@dataclass
class FinalCheck:
    """Read-only results shown on the review screen. `ok` is False while Apply must wait."""

    ok: bool = True
    lines: list[tuple[str, str, str]] = field(default_factory=list)
    software: prereqs.PrereqPlan = field(default_factory=prereqs.PrereqPlan)
    problems: list[str] = field(default_factory=list)


def final_check(runner: Runner, answers: Answers, base_software: prereqs.PrereqPlan) -> FinalCheck:
    """The preflight again with the chosen names, paths, ports and domains; nothing changes."""
    plan = preflight.Plan(
        instance=answers.instance,
        base_dir=answers.base_dir,
        ports=dict(answers.ports),
        domains=(answers.admin_host, answers.payment_host),
        proxy_mode=answers.proxy_mode,
        https_port=answers.https_port,
    )
    report = preflight.run(runner, plan, network_checks=False)
    result = FinalCheck()
    # Docker itself is installed on Apply when it is missing; its absence is not a conflict.
    planned = {"docker", "compose"} if not base_software.empty else set()
    for check in report.checks:
        if (
            check.group in ("Ports", "Paths", "Instances", "DNS")
            and check.status in ("FAIL", "WARN", "PASS")
            and not check.id.startswith("port:")
        ):
            result.lines.append((check.status, check.title, check.detail))
    for check in report.failures:
        if check.group in ("Ports", "Paths", "Instances", "Docker") and check.id not in planned:
            result.ok = False
            if check.group == "Docker":
                result.lines.append((check.status, check.title, check.detail))
    need_caddy = answers.proxy_mode == "caddy" and not system.which("caddy")
    answers.install_caddy = need_caddy
    result.software = prereqs.plan(runner, need_caddy=need_caddy) if need_caddy else base_software
    if result.software.blockers:
        result.ok = False
        result.problems += result.software.blockers
    return result


def show_plan(ui: UI, answers: Answers, check: FinalCheck, earlier: dict[str, list[str]]) -> None:
    """Derived values, software, earlier changes and check results under the review."""
    ui.write("")
    ui.write("  " + ui.bold("Derived from your answers"))
    ui.pairs(
        [
            ("Admin origin", answers.admin_origin if answers.admin_host else "-"),
            ("Payment origin", answers.payment_origin if answers.payment_host else "-"),
            ("Compose project", f"flexvpn-{answers.instance}"),
            ("Backups directory", str(BACKUP_PREFIX / answers.instance)),
            ("Bot", f"@{answers.bot_username}" if answers.bot_username else "token not checked"),
            ("Database password", "generated (hidden)"),
            ("Provider mutations", "disabled (enable later after testing)"),
            ("Wallet top-up, bonuses, transfers", "disabled until configured in the Admin"),
        ],
        indent=4,
    )
    ui.write("")
    if check.software.actions:
        ui.write("  " + ui.bold("Software installed when you apply"))
        for action in check.software.actions:
            ui.paragraph(f"- {action.description}", indent=4, hanging=2)
    else:
        ui.write("  " + ui.bold("Software") + ": nothing to install")
    if earlier["packages"] or earlier["files"]:
        ui.write("")
        ui.write("  " + ui.bold("Already on this server from an earlier installer run"))
        ui.paragraph(
            "These are not part of this review and stay installed; going back does not remove them: "
            + ", ".join([*earlier["packages"], *earlier["files"]]),
            indent=4,
        )
    ui.write("")
    ui.write("  " + ui.bold("Server check with your choices"))
    for status, title, detail in check.lines:
        ui.status_line(status, title, detail)
    for problem in check.problems:
        ui.status_line("FAIL", problem)
    if not check.ok:
        ui.paragraph("Apply is not possible yet: change the answer named above (its number), or quit.", indent=4)


# -- execution ------------------------------------------------------------------------------


def _settings_from(answers: Answers) -> dict[str, Any]:
    proxy_settings: dict[str, Any] = {"mode": answers.proxy_mode, "https_port": answers.https_port}
    proxy_settings.update(answers.certs)
    return {
        "admin_host": answers.admin_host,
        "payment_host": answers.payment_host,
        "admin_origin": answers.admin_origin,
        "payment_origin": answers.payment_origin,
        "owner_telegram_id": answers.owner_telegram_id,
        "owner_username": answers.owner_username,
        "brand_name": answers.brand_name,
        "bot_id": config.bot_id_of(answers.bot_token) if answers.bot_token else None,
        "bot_username": answers.bot_username,
        "ports": dict(answers.ports),
        "proxy": proxy_settings,
        "maintenance_on_start": answers.maintenance_on_start,
        "start_bot": answers.start_bot,
        "sms_gateway_planned": answers.sms_gateway_planned,
    }


def _owned_volumes_ok(instance: Instance, runner: Runner) -> None:
    for volume in config.VOLUMES:
        name = f"{instance.project}_{volume}"
        labels = docker.labels_of(runner, "volume", name)
        if labels is None:
            continue
        if labels.get("io.flexvpn.instance-id") != instance.instance_id:
            raise InstallError(
                f"Docker volume {name} already exists and does not belong to this instance. "
                "It is left untouched; choose another instance name or remove it deliberately."
            )


def _check_published_ports(instance: Instance, compose: Compose) -> None:
    expected = {
        ("api", "127.0.0.1", instance.settings["ports"]["api"], 8000),
        ("admin", "127.0.0.1", instance.settings["ports"]["admin"], 3001),
        ("payment", "127.0.0.1", instance.settings["ports"]["payment"], 3002),
    }
    actual = set(compose.published_ports())
    if actual != expected:
        raise InstallError(
            "The effective Compose configuration publishes unexpected host ports: "
            + ", ".join(f"{s} {ip}:{p}->{t}" for s, ip, p, t in sorted(actual - expected))
        )


def images_present(instance: Instance, runner: Runner) -> bool:
    names = config.image_names(instance)
    return all(
        runner.run(["docker", "image", "inspect", f"{name}:{instance.image_tag}"], check=False).returncode == 0
        for name in names.values()
    )


def build_images(instance: Instance, compose: Compose, runner: Runner, ui: UI) -> None:
    tag = instance.image_tag
    names = config.image_names(instance)
    test_bases = os.environ.get("FLEXVPN_OPS_TEST_BASE_IMAGES", "")
    if test_bases:
        # Test hook for sandboxes without package mirrors: derive instance-labelled images from
        # images built elsewhere ("backend=IMAGE,web=IMAGE"). Never used by real installations.
        bases = dict(item.split("=", 1) for item in test_bases.split(","))
        for key, name in names.items():
            runner.run(
                [
                    "docker",
                    "build",
                    "--quiet",
                    "--tag",
                    f"{name}:{tag}",
                    "--label",
                    f"io.flexvpn.instance-id={instance.instance_id}",
                    "--label",
                    f"io.flexvpn.instance={instance.name}",
                    "-",
                ],
                input_text=f"FROM {bases[key]}\n",
                timeout=600,
            )
        ui.warn("TEST HOOK: images were derived from pre-built test images, not built from this source.")
    else:
        ui.info("Building images from the pinned source (5-15 minutes on a small server)...")
        compose.run("build", "--pull", timeout=3600)
    instance.owned["images"] = sorted({*instance.owned.get("images", []), *(f"{n}:{tag}" for n in names.values())})


def bootstrap(compose: Compose, answers: Answers) -> str:
    payload = {
        "bot_token": answers.bot_token,
        "owner_telegram_id": answers.owner_telegram_id,
        "owner_username": answers.owner_username or None,
        "brand_name": answers.brand_name or None,
        "payment_url": answers.payment_origin,
        "admin_url": answers.admin_origin,
    }
    result = compose.run(
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "setup",
        "python",
        "-m",
        "flexvpn.bootstrap",
        "--stdin",
        profiles=("setup",),
        input_text=json.dumps(payload),
        check=False,
        timeout=300,
    )
    if result.returncode != 0:
        raise InstallError(
            "The first-install wizard refused the configuration: "
            + (result.stderr.strip().splitlines() or ["unknown error"])[-1]
            + " (an existing installation with a different owner or domains is never changed)."
        )
    return result.stdout.strip()


def set_bot_availability(compose: Compose, *, open_to_customers: bool) -> bool:
    command = "enable-bot" if open_to_customers else "disable-bot"
    result = compose.run(
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "migrate",
        "python",
        "-m",
        "flexvpn.bot_content",
        command,
        check=False,
        timeout=180,
    )
    return result.returncode == 0


def execute(
    instance: Instance,
    answers: Answers,
    runner: Runner,
    ui: UI,
    *,
    source_commit: str,
) -> None:
    compose = Compose(instance, runner)
    total = len(PHASES)

    def phase(index: int, name: str, title: str) -> bool:
        if instance.phase_done(name):
            ui.step(index, total, f"{title} (already done)")
            return False
        ui.step(index, total, title)
        instance.data["current_phase"] = name
        if instance.manifest_path.parent.exists():
            instance.save()
        return True

    if phase(1, "directories", "Create directories"):
        for path, mode in ((instance.base_dir, 0o750), (instance.state_dir, 0o700), (instance.backup_dir, 0o700)):
            path.mkdir(mode=mode, parents=True, exist_ok=True)
            if path.is_symlink() or not path.is_dir():
                raise InstallError(f"{path} is not a real directory.")
            os.chmod(path, mode)
        instance.mark_phase("directories")
        manifest.register(instance)

    if phase(2, "source", "Place the pinned FlexVPN source"):
        app = instance.app_dir
        if app.exists():
            head = runner.run(
                ["git", "-c", f"safe.directory={app}", "-C", str(app), "rev-parse", "HEAD"], check=False
            ).stdout.strip()
            if head != source_commit:
                raise InstallError(f"{app} exists at another revision; move it away or use `flexvpn repair`.")
        else:
            runner.run(
                [
                    "git",
                    "-c",
                    f"safe.directory={SOURCE_ROOT}",
                    "clone",
                    "--quiet",
                    "--no-hardlinks",
                    str(SOURCE_ROOT),
                    str(app),
                ],
                timeout=600,
            )
            git = ["git", "-c", f"safe.directory={app}", "-C", str(app)]
            runner.run([*git, "checkout", "--quiet", "--detach", source_commit])
            runner.run([*git, "remote", "set-url", "origin", OFFICIAL_REPOSITORY])
            runner.run(["chown", "-R", "root:root", str(app)])
            runner.run(["chmod", "-R", "go-w", str(app)])
        instance.mark_phase("source")

    if phase(3, "manager", "Install the `flexvpn` manager command"):
        install_manager(instance.app_dir, runner, ui)
        instance.owned["manager"] = True
        instance.mark_phase("manager")

    if phase(4, "environment", "Write private settings (instance.env, mode 0600)"):
        values = config.read_env(instance.env_file) if instance.env_file.exists() else {}
        if not values.get("FLEXVPN_DB_PASSWORD"):
            if docker.labels_of(runner, "volume", f"{instance.project}_postgres") is not None:
                raise InstallError(
                    "A database volume exists but its password is unknown; the installer never "
                    "resets a database password. Restore instance.env from a backup."
                )
            values["FLEXVPN_DB_PASSWORD"] = config.generate_password()
        values.setdefault("FLEXVPN_PROVIDER_MUTATIONS_ENABLED", "auto")
        if answers.pasarguard_origin:
            values["PASARGUARD_E2_TEST_PANEL_ORIGIN"] = answers.pasarguard_origin
            values["PASARGUARD_E2_TEST_API_KEY"] = answers.pasarguard_api_key
        if answers.backup_bot_token:
            values["FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN"] = answers.backup_bot_token
            values["FLEXVPN_BACKUP_TELEGRAM_CHAT_ID"] = answers.backup_chat_id
        for secret in values.values():
            ui.redact.add(secret)
        config.write_env(instance.env_file, values, instance)
        instance.mark_phase("environment")

    if phase(5, "compose", "Generate and validate the Compose configuration"):
        write_override(instance)
        compose.run("config", "--quiet", timeout=120)
        _check_published_ports(instance, compose)
        _owned_volumes_ok(instance, runner)
        ensure_proxy_trust(instance, compose, runner)
        instance.mark_phase("compose")

    if phase(6, "images", "Build container images"):
        build_images(instance, compose, runner, ui)
        instance.mark_phase("images")

    if phase(7, "database", "Start PostgreSQL and Redis, apply database migrations"):
        _owned_volumes_ok(instance, runner)
        compose.run("up", "-d", "--wait", "--wait-timeout", "180", "db", "redis", timeout=600)
        compose.run("run", "--rm", "migrate", timeout=900)
        revision = compose.alembic_revision()
        heads = health.code_heads(instance.app_dir)
        if revision not in heads:
            raise InstallError(f"Database revision {revision} is not the code head {heads}.")
        ui.ok(f"Database schema at {revision}.")
        instance.mark_phase("database")

    if phase(8, "bootstrap", "Create the owner and the private bot configuration"):
        if not answers.bot_token:
            raise InstallError("The bot token is needed to finish; rerun with --resume and enter it again.")
        output = bootstrap(compose, answers)
        ui.ok(output or "Bootstrap completed.")
        instance.mark_phase("bootstrap")

    if phase(9, "maintenance", "Apply the safe-start choice"):
        if answers.maintenance_on_start or instance.settings.get("maintenance_on_start"):
            if set_bot_availability(compose, open_to_customers=False):
                ui.ok("Customer bot starts in maintenance mode (admins unaffected).")
            else:
                ui.warn("Could not switch maintenance mode; set it in the Admin before inviting customers.")
        instance.mark_phase("maintenance")

    if phase(10, "services", "Start the API, worker, provider executor, web apps and bot"):
        ensure_proxy_trust(instance, compose, runner)
        services = compose.with_companions(["api", "worker", "admin", "payment"])
        if instance.settings.get("start_bot", True):
            services.append("bot")
        else:
            ui.info("The bot is not started (your choice). Start it later with: sudo flexvpn start bot")
        compose.start(services)
        instance.mark_phase("services")

    if phase(11, "proxy", "Configure HTTPS reverse-proxy routes"):
        try:
            outcome = proxy.apply(instance, runner, ui)
        except (proxy.ProxyError, CommandError) as error:
            outcome = "failed"
            ui.warn(str(error))
            ui.warn("The services are running; fix the proxy and run `sudo flexvpn repair`.")
        instance.settings.setdefault("proxy", {})["state"] = outcome
        instance.mark_phase("proxy")

    ui.step(12, total, "Verify health")
    result = health.wait_ready(instance, compose)
    if instance.settings.get("start_bot", True):
        ok, detail = health.wait_bot(compose)
    else:
        ok, detail = False, "not started (start it with `sudo flexvpn start bot`)"
    final = health.collect(instance, compose, public=True)
    print_health(ui, final)
    if final.core_ok:
        instance.mark_phase("verify")
    degraded = not final.all_ok
    instance.data["status"] = "degraded" if degraded or not result.core_ok else "installed"
    instance.data.pop("current_phase", None)
    instance.data["last_known_good"] = (
        {"commit": instance.commit, "at": manifest.now()} if final.core_ok else instance.data.get("last_known_good")
    )
    instance.add_history("install", instance.status, commit=instance.commit)
    instance.save()
    _watch_timer(instance, runner, ui)
    if not ok:
        ui.warn(f"Bot: {detail}")


def _watch_timer(instance: Instance, runner: Runner, ui: UI) -> None:
    """Issue #102: owner alerts every 5 minutes (`flexvpn watch`); never fails the install."""
    from flexvpn_ops import watch

    try:
        if watch.ensure_timer(instance, runner, ui):
            ui.ok("Health alerts for the owner are on (checked every 5 minutes).")
    except (ValueError, CommandError, OSError) as error:
        ui.warn(f"Health alert timer not installed: {error} Run `sudo flexvpn watch --install-timer`.")


def network_gateways(instance: Instance, runner: Runner) -> list[str] | None:
    result = runner.run(
        [
            "docker",
            "network",
            "inspect",
            "--format",
            "{{range .IPAM.Config}}{{.Gateway}} {{end}}",
            f"{instance.project}_default",
        ],
        check=False,
    )
    if result.returncode != 0:
        return None
    return [item for item in result.stdout.split() if item]


def ensure_proxy_trust(instance: Instance, compose: Compose, runner: Runner) -> None:
    """Record this instance's network gateway as the only non-loopback trusted proxy address."""
    gateways = network_gateways(instance, runner)
    if gateways is None:
        compose.run("up", "--no-start", "db", "redis", timeout=600)
        gateways = network_gateways(instance, runner) or []
    if instance.settings.get("proxy_trust") != gateways:
        instance.settings["proxy_trust"] = gateways
        instance.save()
    write_override(instance)


def write_override(instance: Instance) -> None:
    values = config.read_env(instance.env_file)
    config.write_text_private(instance.override_file, config.render_override(instance, values), 0o600)


def print_health(ui: UI, result: health.Health) -> None:
    ui.section("Health")
    for probe in result.probes:
        ui.status_line(
            probe.label,
            probe.name,
            probe.detail,
        )


def finish_message(ui: UI, instance: Instance) -> None:
    settings = instance.settings
    ui.header("FlexVPN installation " + ("complete" if instance.status == "installed" else "finished with warnings"))
    ui.table(
        [
            ("Admin (open from the bot)", settings["admin_origin"]),
            ("Payment Mini App", settings["payment_origin"]),
            ("Manager", "sudo flexvpn"),
            ("Private settings", str(instance.env_file)),
            ("Log", str(instance.log_path)),
        ]
    )
    ui.write("")
    ui.write("  Next steps:")
    ui.write("   1. In Telegram, send /start to your bot. As the owner you see the Admin entry.")
    ui.write("   2. In the Admin: banks and cards, catalog (categories/plans), guides, wallet settings.")
    ui.write("   3. Create a first backup: sudo flexvpn backup create")
    if settings.get("maintenance_on_start"):
        ui.write("   4. When ready, open the bot to customers: sudo flexvpn bot open")
    if instance.status != "installed":
        ui.write("")
        ui.write("  Some checks did not pass (often DNS/HTTPS that needs time). Re-check with")
        ui.write("  `sudo flexvpn doctor` and fix with `sudo flexvpn repair`.")
    ui.write("")
    ui.write("  Guides: docs/installation/README.md (English), docs/installation/README.fa.md (Persian)")


def offer_test_message(ui: UI, instance: Instance, token: str) -> None:
    """Optional last step: cancelling it never changes the result of the installation."""
    try:
        _offer_test_message(ui, instance, token)
    except (Abort, KeyboardInterrupt):
        ui.write("")
        ui.info("Test message skipped. Send it later with: sudo flexvpn bot test-message")


def _offer_test_message(ui: UI, instance: Instance, token: str) -> None:
    if not token or not ui.interactive:
        return
    ui.section("Owner test message")
    ui.write("  With your permission the installer sends one short test message from the bot to the")
    ui.write("  owner. It succeeds only if the owner has pressed START in this bot.")
    if not ui.confirm("  Send the test message now?", default=True):
        return
    owner = int(instance.settings["owner_telegram_id"])
    result = telegram.send_message(token, owner, INSTALL_TEST_MESSAGE)
    if result.ok:
        ui.ok("Test message delivered. Check Telegram.")
        instance.settings["owner_message_verified"] = manifest.now()
        instance.save()
    else:
        ui.warn(telegram.explain(result, action="Test message"))
        ui.warn("Open the bot with the owner account, press START, then run `sudo flexvpn bot test-message`.")


# -- entry point ----------------------------------------------------------------------------


def load_answers_file(path: Path) -> dict[str, Any]:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, encoding="utf-8") as handle:
        if os.fstat(handle.fileno()).st_mode & 0o077:
            raise InstallError(f"{path} contains secrets and must have mode 0600.")
        data = json.load(handle)
    if not isinstance(data, dict):
        raise InstallError("The answers file must contain a JSON object.")
    return data


def answers_from_file(data: dict[str, Any]) -> Answers:
    allowed = {
        "instance",
        "base_dir",
        "bot_token",
        "owner_telegram_id",
        "owner_username",
        "brand_name",
        "proxy_mode",
        "https_port",
        "admin_domain",
        "payment_domain",
        "certs",
        "ports",
        "maintenance_on_start",
        "sms_gateway_planned",
        "pasarguard_origin",
        "pasarguard_api_key",
        "backup_bot_token",
        "backup_chat_id",
        "telegram_checks",
        "owner_started_bot",
        "start_bot",
    }
    unknown = set(data) - allowed
    if unknown:
        raise InstallError("Unknown keys in the answers file: " + ", ".join(sorted(unknown)))
    if data.get("owner_started_bot") is not True:
        raise InstallError('Set "owner_started_bot": true after the owner pressed START in the bot.')
    answers = Answers()
    try:
        answers.instance = config.instance_name(str(data.get("instance", "main")))
        answers.base_dir = config.base_dir(str(data.get("base_dir", DEFAULT_PREFIX / answers.instance)))
        answers.bot_token = check_bot_unused(config.bot_token(str(data.get("bot_token", ""))))
        answers.owner_telegram_id = config.telegram_id(str(data.get("owner_telegram_id", "")))
        if answers.owner_telegram_id == config.bot_id_of(answers.bot_token):
            raise ValueError("owner_telegram_id is the bot's own ID")
        if data.get("owner_username"):
            answers.owner_username = config.telegram_username(str(data["owner_username"]))
        # Optional and absent from older answers files: the default brand is kept.
        answers.brand_name = config.brand_name(str(data.get("brand_name") or ""))
        answers.proxy_mode = str(data.get("proxy_mode", "manual"))
        if answers.proxy_mode not in proxy.MODES:
            raise ValueError("proxy_mode must be caddy, nginx or manual")
        answers.https_port = config.https_port(data.get("https_port", 443))
        answers.admin_host = config.domain(str(data.get("admin_domain", "")))
        answers.payment_host = config.domain(str(data.get("payment_domain", "")))
        if answers.admin_host == answers.payment_host:
            raise ValueError("admin_domain and payment_domain must differ")
        certs = data.get("certs") or {}
        if answers.proxy_mode == "nginx":
            for key in ("admin_cert", "admin_key", "payment_cert", "payment_key"):
                answers.certs[key] = _existing_file(str(certs.get(key, "")))
        ports = data.get("ports") or {}
        for service in ("api", "admin", "payment"):
            answers.ports[service] = config.port(ports.get(service, config.DEFAULT_PORTS[service]))
        if len(set(answers.ports.values())) != 3:
            raise ValueError("ports must be distinct")
        answers.maintenance_on_start = bool(data.get("maintenance_on_start", True))
        answers.start_bot = bool(data.get("start_bot", True))
        answers.sms_gateway_planned = bool(data.get("sms_gateway_planned", False))
        if data.get("pasarguard_origin") or data.get("pasarguard_api_key"):
            answers.pasarguard_origin = config.https_origin(str(data.get("pasarguard_origin", "")))
            answers.pasarguard_api_key = config.api_key(str(data.get("pasarguard_api_key", "")))
            answers.use_pasarguard = True
        if data.get("backup_bot_token") or data.get("backup_chat_id"):
            answers.backup_bot_token = config.bot_token(str(data.get("backup_bot_token", "")))
            answers.backup_chat_id = str(config.chat_id(str(data.get("backup_chat_id", ""))))
            answers.use_backup_bot = True
            if answers.backup_bot_token == answers.bot_token:
                raise ValueError("backup_bot_token must belong to a separate bot")
        answers.telegram_checks = bool(data.get("telegram_checks", False))
    except ValueError as error:
        raise InstallError(f"Invalid answers file: {error}") from None
    return answers


def _install_signal_handlers() -> None:
    def interrupt(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupt)


def run(args: Any, ui: UI, runner: Runner) -> int:
    _install_signal_handlers()
    if not system.is_root():
        ui.fail("The installer needs root privileges. Run: sudo bash scripts/install.sh")
        return 2
    ui.header("FlexVPN installer")
    ui.paragraph(
        "This guided installer checks the server, asks a few questions, shows everything it will "
        "do on a review screen and changes nothing before you choose Apply there. It never stops, "
        "removes or reconfigures other services. Press Ctrl+C at any prompt to cancel safely."
    )

    answers_data = load_answers_file(Path(args.answers)) if args.answers else None
    if answers_data is not None:
        ui.redact.add(str(answers_data.get("bot_token", "")))
        for key in ("pasarguard_api_key", "backup_bot_token"):
            ui.redact.add(str(answers_data.get(key, "")))

    instance: Instance | None = None
    software_changed: list[str] = []
    try:
        resume_name = args.resume
        if resume_name:
            instance = manifest.load_registered(config.instance_name(resume_name))
            if instance.status == "installed":
                ui.info(f"Instance '{instance.name}' is already installed. Use `sudo flexvpn` to manage it.")
                return 0
            ui.open_log(instance.log_path)
            ui.info(
                f"Resuming instance '{instance.name}' (last phase: {instance.data.get('current_phase', 'unknown')})."
            )
            return _resume(instance, args, ui, runner, answers_data)

        commit, describe, dirty, origin = source_revision(runner)
        ui.info(f"Source: {describe} (commit {commit[:12]})")
        if dirty:
            ui.warn("The checkout has uncommitted changes; only the committed revision is installed.")
        if origin and origin.rstrip("/") not in (OFFICIAL_REPOSITORY, OFFICIAL_REPOSITORY.removesuffix(".git")):
            ui.warn(f"This checkout's origin is {origin}; updates will come from {OFFICIAL_REPOSITORY}.")

        plan = preflight.Plan()
        if answers_data is not None:
            preset = answers_from_file(answers_data)
            plan = preflight.Plan(
                instance=preset.instance,
                base_dir=preset.base_dir,
                ports=dict(preset.ports),
                domains=(preset.admin_host, preset.payment_host),
            )
        ui.header(f"Step 1 of {STEPS}: Read-only server check")
        report = preflight.run(runner, plan, network_checks=not args.offline)
        preflight.print_report(ui, report)
        # Missing software is installed on Apply; name, path and port choices are rechecked on
        # the review once the operator has chosen them.
        fixable = {"docker", "compose", "tool:git", "tool:curl", "ca"}
        chosen_later = ("bind:", "project", "volumes", "instance-name", "target")
        blocking = [
            check for check in report.failures if check.id not in fixable and not check.id.startswith(chosen_later)
        ]
        if blocking:
            ui.fail("The server check found problems that the installer must not work around:")
            for check in blocking:
                ui.write(f"   - {check.title}: {check.detail}. {check.remedy}")
            return 1

        ui.header(f"Step 2 of {STEPS}: Prerequisites")
        base_software = prereqs.plan(runner)
        if base_software.blockers:
            for blocker in base_software.blockers:
                ui.fail(blocker)
            return 1
        if base_software.empty:
            ui.ok("All required software is present (Git, curl, CA certificates, Docker Engine, Compose).")
        else:
            ui.write("  Missing software, installed only after you approve the review:")
            prereqs.describe(ui, base_software)
            if not ui.interactive and not args.accept_prerequisites:
                ui.warn(
                    "Nothing was installed. Install the prerequisites yourself or rerun with --accept-prerequisites."
                )
                return 1
        earlier = prereqs.recorded()
        if earlier["packages"]:
            ui.info("Installed by an earlier run of this installer (kept): " + ", ".join(earlier["packages"]))

        ui.header(f"Step 3 of {STEPS}: Configuration")
        telegram_notice(ui)
        answers = Answers() if answers_data is None else answers_from_file(answers_data)
        wiz = wizard.Wizard(ui, [])
        wiz.steps = wizard_steps(ui, answers, report, wiz)
        if answers_data is None:
            ui.write("")
            if not ui.confirm(
                "  Have you created the bot AND pressed START in it with the owner account?", default=False
            ):
                ui.warn(
                    "Create the bot and press START first, then run the installer again. Nothing was changed by this step."
                )
                return 1
            wiz.run()
        else:
            wiz.mark_answered()
            # The instance-name check of the wizard also applies to answers files.
            check_instance_free(answers.instance)

        checked: tuple[str, bool] | None = None
        ui.header(f"Step 4 of {STEPS}: Checks and review")
        while True:
            if checked != (answers.bot_token, answers.telegram_checks):
                answers.bot_username = ""
                if not telegram_checks(ui, answers):
                    if not ui.interactive or args.accept_plan:
                        return 1
                    ui.warn("Enter the bot token again (< returns to the review).")
                    wiz.forget("bot_token")
                    wiz.fill(wiz.step("bot_token"))
                    continue
                checked = (answers.bot_token, answers.telegram_checks)
            check = final_check(runner, answers, base_software)
            if args.accept_plan or not ui.interactive:
                ui.header("Review: nothing has been changed yet")
                wiz.render(numbered=False)
                show_plan(ui, answers, check, earlier)
                if not check.ok:
                    ui.fail("Resolve the failures above, then rerun.")
                    return 1
                if not args.accept_plan:
                    ui.warn("Aborted. Nothing was changed. Rerun with --accept-plan to apply this plan.")
                    return 1
                break
            decision = wiz.review(extra=lambda check=check: show_plan(ui, answers, check, earlier), can_apply=check.ok)
            if decision == "apply":
                break
            if decision == "quit":
                ui.warn("Cancelled at the review. Nothing was changed by this run.")
                return 1

        answers.drop_disabled()
        ui.header(f"Step 5 of {STEPS}: Installing")
        installed_packages: list[str] = []
        created_files: list[str] = []
        if check.software.actions:
            software_changed = [action.description for action in check.software.actions]
            installed_packages, created_files = prereqs.execute(runner, ui, check.software)
            state = docker.inspect_docker(runner)
            if not state.daemon or not state.compose_ok:
                ui.fail(f"Docker is still not ready: {state.error or 'Compose version ' + state.compose_version}.")
                ui.write("  Start Docker, then rerun this installer.")
                return _record_failure(ui, None, "failed", software_changed)
            ui.ok("Software installed: " + (", ".join(installed_packages) or "none new"))

        instance_id = str(uuid.uuid4())
        instance = manifest.new_instance(
            answers.instance,
            instance_id,
            answers.base_dir,
            BACKUP_PREFIX / answers.instance,
            f"flexvpn-{answers.instance}",
        )
        instance.data["source"] = {
            "repository": OFFICIAL_REPOSITORY,
            "commit": commit,
            "describe": describe,
            "channel": "pinned",
        }
        instance.data["settings"] = _settings_from(answers)
        # Includes software added by earlier, aborted runs of this installer on this server.
        previous = prereqs.recorded()
        instance.owned["packages"] = sorted({*installed_packages, *previous["packages"]})
        instance.owned["files"] = sorted({*created_files, *previous["files"]})
        instance.data["ops_version"] = OPS_VERSION
        instance.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        ui.open_log(instance.log_path)
        instance.save()
        execute(instance, answers, runner, ui, source_commit=commit)
        finish_message(ui, instance)
        offer_test_message(ui, instance, answers.bot_token)
        return 0 if instance.status == "installed" else 3
    except KeyboardInterrupt:
        ui.write("")
        ui.warn("Interrupted.")
        return _record_failure(ui, instance, "interrupted", software_changed)
    except Abort as error:
        ui.warn(str(error) or "Aborted.")
        return _record_failure(ui, instance, "aborted", software_changed)
    except (InstallError, prereqs.PrereqError, manifest.ManifestError, CommandError, OSError) as error:
        ui.fail(str(error))
        if isinstance(error, CommandError) and error.output:
            for line in error.output.strip().splitlines()[-8:]:
                ui.write(f"   | {line}")
        return _record_failure(ui, instance, "failed", software_changed)
    finally:
        ui.close_log()


def _record_failure(ui: UI, instance: Instance | None, status: str, software: list[str] | None = None) -> int:
    if instance is None or not instance.manifest_path.parent.exists():
        if software:
            # Honest: approved software steps may have run; they are recorded and not undone.
            ui.info("No FlexVPN instance was created. Software steps that ran stay installed and are recorded:")
            for item in software:
                ui.info(f" - {item}")
        else:
            ui.info("Nothing was installed.")
        return 1
    instance.data["status"] = "failed"
    instance.add_history("install", status, phase=instance.data.get("current_phase"))
    instance.save()
    ui.info(f"Progress was saved. Resume with: sudo bash scripts/install.sh --resume {instance.name}")
    ui.info(f"Details: {instance.log_path}")
    return 1


def _resume(instance: Instance, args: Any, ui: UI, runner: Runner, answers_data: dict[str, Any] | None) -> int:
    settings = instance.settings
    answers = Answers(
        instance=instance.name,
        base_dir=instance.base_dir,
        owner_telegram_id=int(settings["owner_telegram_id"]),
        owner_username=settings.get("owner_username", ""),
        brand_name=settings.get("brand_name", ""),
        bot_username=settings.get("bot_username", ""),
        proxy_mode=settings["proxy"]["mode"],
        https_port=int(settings["proxy"]["https_port"]),
        admin_host=settings["admin_host"],
        payment_host=settings["payment_host"],
        ports=dict(settings["ports"]),
        maintenance_on_start=bool(settings.get("maintenance_on_start", True)),
        start_bot=bool(settings.get("start_bot", True)),
    )
    if not instance.phase_done("bootstrap"):
        if answers_data is not None:
            answers.bot_token = config.bot_token(str(answers_data.get("bot_token", "")))
        else:
            answers.bot_token = ui.ask_secret(
                "  Bot token (needed to finish the owner setup)", validate=config.bot_token
            )
        if settings.get("bot_id") and config.bot_id_of(answers.bot_token) != settings["bot_id"]:
            ui.fail("This token belongs to a different bot than the one chosen originally.")
            return 1
    state = docker.inspect_docker(runner)
    if not state.daemon or not state.compose_ok:
        ui.fail(f"Docker is not ready: {state.error or 'Compose ' + state.compose_version}. Start it and resume again.")
        return 1
    try:
        execute(instance, answers, runner, ui, source_commit=instance.commit)
    except KeyboardInterrupt:
        ui.warn("Interrupted.")
        return _record_failure(ui, instance, "interrupted")
    except (InstallError, manifest.ManifestError, CommandError, OSError) as error:
        ui.fail(str(error))
        return _record_failure(ui, instance, "failed")
    finish_message(ui, instance)
    offer_test_message(ui, instance, answers.bot_token)
    return 0 if instance.status == "installed" else 3
