"""Guided, resumable installation of one isolated FlexVPN instance."""

from __future__ import annotations

import json
import os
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
)
from flexvpn_ops.docker import Compose
from flexvpn_ops.manifest import Instance
from flexvpn_ops.system import CommandError, Runner
from flexvpn_ops.ui import UI, Abort

SOURCE_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PREFIX = Path("/opt/flexvpn")
BACKUP_PREFIX = Path(os.environ.get("FLEXVPN_OPS_BACKUP_PREFIX", "/var/backups/flexvpn"))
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
    telegram_checks: bool = False
    install_caddy: bool = False

    @property
    def admin_origin(self) -> str:
        return config.origin(self.admin_host, self.https_port)

    @property
    def payment_origin(self) -> str:
        return config.origin(self.payment_host, self.https_port)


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
    ui.write("  1. In Telegram, open @BotFather, send /newbot (or /mybots for an existing bot)")
    ui.write("     and copy the bot token. Keep it private: anyone with it controls the bot.")
    ui.write("  2. Open YOUR new bot in Telegram with the account that will own FlexVPN and")
    ui.write("     press START (or send /start).")
    ui.write("     Telegram bots cannot start a private chat with someone who never started")
    ui.write("     them, so without this step the bot cannot message you.")
    ui.write("  3. Find your numeric Telegram user ID (digits only, e.g. 123456789). A @username")
    ui.write("     is not an ID and never proves ownership.")
    ui.write("")
    ui.write("  Pressing START does not configure anything by itself: the bot answers only after")
    ui.write("  this installation finishes and its services are running.")
    ui.write("  Do not run this token in another bot program at the same time: Telegram delivers")
    ui.write("  updates to only one consumer, and two would conflict.")


def _ask_ports(ui: UI, answers: Answers, listeners: list[Any]) -> None:
    from flexvpn_ops import ports as port_tools

    taken: set[int] = set()
    for service, label in (("api", "API (private)"), ("admin", "Admin web app"), ("payment", "Payment Mini App")):
        default = preflight.free_port_suggestion(listeners, answers.ports[service], taken)

        def validate(value: str, service: str = service) -> str:
            number = config.port(value)
            if number in taken:
                raise ValueError("Each service needs its own port.")
            clash = port_tools.conflicts(listeners, number)
            if clash:
                raise ValueError(f"127.0.0.1:{number} is in use by {clash[0].process_label}.")
            return str(number)

        number = int(ui.ask(f"  Loopback port for the {label}", default=str(default), validate=validate))
        answers.ports[service] = number
        taken.add(number)


def wizard(ui: UI, runner: Runner, answers: Answers, report: preflight.Report) -> None:
    ui.header("FlexVPN configuration")
    ui.write("  Required values are marked [required]; press Enter to accept a [default].")

    ui.section("Instance")
    ui.write("  [required] Instance name: identifies this installation (Compose project, data")
    ui.write("  volumes, directories). Use another name for a second independent installation.")
    existing = set(manifest.registered())

    def validate_name(value: str) -> str:
        name = config.instance_name(value)
        if name in existing:
            raise ValueError(f"An instance named '{name}' is already installed.")
        return name

    answers.instance = ui.ask("  Instance name", default=answers.instance, validate=validate_name)
    ui.write("  [required] Install directory: code, private settings and state of this instance.")
    answers.base_dir = Path(
        ui.ask(
            "  Install directory",
            default=str(DEFAULT_PREFIX / answers.instance),
            validate=lambda value: str(config.base_dir(value)),
        )
    )

    ui.section("Telegram bot")
    ui.write("  [required] Bot token from @BotFather. Shape: 123456789:AA... It is hidden while you")
    ui.write("  type and stored only in the instance's private configuration volume.")
    answers.bot_token = ui.ask_secret("  Bot token", validate=lambda value: check_bot_unused(config.bot_token(value)))
    bot_id = config.bot_id_of(answers.bot_token)
    ui.write("  [required] Main owner's numeric Telegram user ID (the account that pressed START).")

    def validate_owner(value: str) -> str:
        number = config.telegram_id(value)
        if number == bot_id:
            raise ValueError("That is the bot's own ID; enter your personal account's ID.")
        return str(number)

    answers.owner_telegram_id = int(ui.ask("  Owner Telegram ID", validate=validate_owner))
    ui.write("  [optional] Owner @username, descriptive only (never used to prove ownership).")
    answers.owner_username = ui.ask("  Owner username", default="", allow_empty=True, validate=config.telegram_username)

    ui.section("Domains and HTTPS")
    recommendation = report.facts.get("proxy_recommendation", "manual")
    ui.write("  Telegram opens the Admin and the payment Mini App only over valid HTTPS.")
    ui.write("  You need two DNS names (A/AAAA records) pointing to this server, for example")
    ui.write("  admin.your-domain.com and pay.your-domain.com.")
    options = [
        (
            "caddy",
            "Caddy on this server: automatic HTTPS (installs Caddy if missing, or adds a site file to your Caddy)",
        ),
        ("nginx", "Existing Nginx: add FlexVPN server blocks (you provide existing certificate files)"),
        ("manual", "Manual: generate route snippets for your existing proxy/tunnel; configure it yourself"),
    ]
    default_mode = {"caddy": "caddy", "caddy-alt-port": "caddy", "nginx": "nginx"}.get(recommendation, "manual")
    for check in report.checks:
        if check.id == "proxy":
            ui.write(f"  Detected: {check.detail}")
    answers.proxy_mode = ui.choose("  How should HTTPS reach FlexVPN?", options, default_mode)
    owners = report.facts.get("web_port_owners", {})
    # Never propose the HTTPS port of another program: FlexVPN does not displace it.
    proxy_name = {"caddy": "caddy", "nginx": "nginx"}.get(answers.proxy_mode)
    foreign_443 = set(owners.get(443, [])) - {proxy_name} if proxy_name else set()
    default_https = 8443 if foreign_443 else 443
    if answers.proxy_mode == "caddy" and foreign_443:
        ui.warn(
            "Port 443 is used by another program; Caddy will use a different HTTPS port. FlexVPN never displaces it."
        )
    answers.https_port = int(
        ui.ask("  Public HTTPS port", default=str(default_https), validate=lambda v: str(config.https_port(v)))
    )
    if answers.proxy_mode == "caddy" and answers.https_port != 443 and set(owners.get(80, [])) - {"caddy"}:
        ui.warn("Port 80 is busy: Caddy needs port 80 (or 443) to obtain certificates. Consider manual mode.")
    answers.admin_host = ui.ask("  [required] Admin domain (e.g. admin.example.com)", validate=config.domain)

    def validate_payment(value: str) -> str:
        host = config.domain(value)
        if host == answers.admin_host:
            raise ValueError("Use a different name than the Admin domain.")
        return host

    answers.payment_host = ui.ask(
        "  [required] Payment Mini App domain (e.g. pay.example.com)", validate=validate_payment
    )
    for host in (answers.admin_host, answers.payment_host):
        if config.is_reserved_domain(host):
            ui.warn(f"{host} is a reserved example name and can never receive a public certificate.")
    ui.info(f"Admin origin:   {answers.admin_origin}")
    ui.info(f"Payment origin: {answers.payment_origin}")
    ui.info("These origins are fixed after installation (the bootstrap refuses later changes).")
    if answers.proxy_mode == "nginx":
        ui.write("  [required for Nginx] Existing certificate files, e.g. /etc/letsencrypt/live/<name>/fullchain.pem")
        for host, prefix in ((answers.admin_host, "admin"), (answers.payment_host, "payment")):
            for kind, example in (("cert", "fullchain.pem"), ("key", "privkey.pem")):
                answers.certs[f"{prefix}_{kind}"] = ui.ask(
                    f"  {host} {('certificate' if kind == 'cert' else 'private key')} ({example})",
                    validate=_existing_file,
                )

    ui.section("Local ports")
    ui.write("  FlexVPN publishes three services on 127.0.0.1 only, for the reverse proxy.")
    ui.write("  Its database and Redis are never published on the host.")
    from flexvpn_ops import ports as port_tools

    _ask_ports(ui, answers, port_tools.tcp_listeners())

    ui.section("Safe start")
    ui.write("  Maintenance mode shows customers a maintenance message while you set up plans,")
    ui.write("  banks and cards in the Admin. Admins are not affected. You open the bot later with")
    ui.write("  `sudo flexvpn bot open` (or the Admin's bot settings).")
    answers.maintenance_on_start = ui.confirm("  Start the customer bot in maintenance mode?", default=True)
    ui.write("  Telegram delivers a bot's updates to one program only. If another program still uses")
    ui.write("  this token, answer No, stop that program first, then run `sudo flexvpn start bot`.")
    answers.start_bot = ui.confirm("  Start the Telegram bot at the end of the installation?", default=True)

    ui.section("Optional: Android SMS gateway")
    ui.write("  Automatic card-to-card matching uses an Android phone running SMS Gateway for")
    ui.write("  Android (v1.77.0 was verified) that posts bank SMS to")
    ui.write(f"  {answers.admin_origin}/webhooks/sms/<device-id> over HTTPS. Devices, signing keys")
    ui.write("  and bank senders are configured later in the Admin; nothing is needed now.")
    ui.write("  Without it every receipt is reviewed manually by an admin (slower, still safe).")
    answers.sms_gateway_planned = ui.confirm("  Do you plan to use the SMS gateway?", default=False)

    ui.section("Optional: PasarGuard panel")
    ui.write("  FlexVPN reads the PasarGuard credentials from this server's private settings. Provider")
    ui.write("  changes (create/renew/delete users) stay DISABLED until you enable them after testing.")
    ui.write("  In the Admin, the provider connection must use the same panel URL and the secret")
    ui.write("  reference secret://pasarguard/e2-test.")
    if ui.confirm("  Configure PasarGuard credentials now?", default=False):
        answers.pasarguard_origin = ui.ask("  Panel URL (https://...)", validate=config.https_origin)
        answers.pasarguard_api_key = ui.ask_secret("  Panel API key", validate=config.api_key)

    ui.section("Optional: backup delivery bot")
    ui.write("  Scheduled backup archives can also be sent to a dedicated Telegram bot/chat.")
    if ui.confirm("  Configure a dedicated backup bot now?", default=False):

        def validate_backup_token(value: str) -> str:
            token = config.bot_token(value)
            if token == answers.bot_token:
                raise ValueError("Use a separate bot for backups, not the customer bot.")
            return token

        answers.backup_bot_token = ui.ask_secret("  Backup bot token", validate=validate_backup_token)
        answers.backup_chat_id = str(ui.ask("  Backup chat ID", validate=lambda v: str(config.chat_id(v))))


def _existing_file(value: str) -> str:
    path = Path(value.strip())
    if not path.is_absolute() or not path.is_file():
        raise ValueError(f"{path} is not an existing file.")
    return str(path)


def telegram_checks(ui: UI, answers: Answers, *, allowed: bool | None) -> bool:
    """Optional authenticated checks. Returns False only for a definite token rejection."""
    ui.section("Telegram checks")
    if allowed is None:
        ui.write("  With your permission the installer contacts api.telegram.org to confirm the token")
        ui.write("  (getMe) and to see whether a webhook is set (getWebhookInfo). It never reads updates.")
        allowed = ui.confirm("  Contact Telegram now?", default=True)
    answers.telegram_checks = allowed
    if not allowed:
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


def summary(ui: UI, answers: Answers, prereq_actions: list[str]) -> None:
    ui.header("Review: nothing has been changed yet")
    rows = [
        ("Instance", answers.instance),
        ("Compose project", f"flexvpn-{answers.instance}"),
        ("Install directory", str(answers.base_dir)),
        ("Backups directory", str(BACKUP_PREFIX / answers.instance)),
        ("Bot token", "set (hidden)" + (f", @{answers.bot_username}" if answers.bot_username else "")),
        ("Owner Telegram ID", str(answers.owner_telegram_id)),
        ("Owner username", answers.owner_username or "-"),
        ("Admin origin", answers.admin_origin),
        ("Payment origin", answers.payment_origin),
        ("HTTPS integration", answers.proxy_mode + (" (installs Caddy)" if answers.install_caddy else "")),
        ("Loopback ports", ", ".join(f"{k} 127.0.0.1:{v}" for k, v in answers.ports.items())),
        ("Database password", "generated (hidden)"),
        ("Maintenance mode at start", "yes" if answers.maintenance_on_start else "no"),
        ("Start the bot now", "yes" if answers.start_bot else "no (start later with `sudo flexvpn start bot`)"),
        (
            "SMS gateway",
            "planned (configure in Admin)" if answers.sms_gateway_planned else "not planned (manual review)",
        ),
        ("PasarGuard credentials", "set (hidden)" if answers.pasarguard_api_key else "not set"),
        ("Provider mutations", "disabled (enable later after testing)"),
        ("Backup bot", "set (hidden)" if answers.backup_bot_token else "not set"),
        ("Wallet top-up, bonuses, transfers", "disabled until configured in the Admin"),
    ]
    ui.table(rows)
    if prereq_actions:
        ui.write("")
        ui.write("  Software to install:")
        for action in prereq_actions:
            ui.write(f"   - {action}")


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
        values.setdefault("FLEXVPN_PROVIDER_MUTATIONS_ENABLED", "0")
        values.setdefault("FLEXVPN_CUSTOMER_PAYMENT_SESSION_LIFETIME_SECONDS", "600")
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

    if phase(10, "services", "Start the API, worker, web apps and bot"):
        ensure_proxy_trust(instance, compose, runner)
        services = ["api", "worker", "admin", "payment"]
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
    if not ok:
        ui.warn(f"Bot: {detail}")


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
    result = telegram.send_message(
        token, owner, "FlexVPN installation test: this bot can message you. Send /start to open the menu."
    )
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
        if data.get("backup_bot_token") or data.get("backup_chat_id"):
            answers.backup_bot_token = config.bot_token(str(data.get("backup_bot_token", "")))
            answers.backup_chat_id = str(config.chat_id(str(data.get("backup_chat_id", ""))))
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
    ui.write("  This guided installer checks the server, shows every change it proposes and asks")
    ui.write("  before changing anything. It never stops, removes or reconfigures other services.")
    ui.write("  Press Ctrl+C at any prompt to abort safely.")

    answers_data = load_answers_file(Path(args.answers)) if args.answers else None
    if answers_data is not None:
        ui.redact.add(str(answers_data.get("bot_token", "")))
        for key in ("pasarguard_api_key", "backup_bot_token"):
            ui.redact.add(str(answers_data.get(key, "")))

    instance: Instance | None = None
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
        ui.header("Step 1: Read-only server check")
        report = preflight.run(runner, plan, network_checks=not args.offline)
        preflight.print_report(ui, report)
        # Missing software is offered in step 2; name, path and port choices are rechecked in
        # step 4 once the operator has chosen them.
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

        ui.header("Step 2: Prerequisites")
        prereq_plan = prereqs.plan(runner)
        installed_packages: list[str] = []
        created_files: list[str] = []
        if prereq_plan.blockers:
            for blocker in prereq_plan.blockers:
                ui.fail(blocker)
            return 1
        if prereq_plan.empty:
            ui.ok("All required software is present (Git, curl, CA certificates, Docker Engine, Compose).")
        else:
            ui.write("  The installer proposes these changes:")
            prereqs.describe(ui, prereq_plan)
            if not (args.accept_prerequisites or (ui.interactive and ui.confirm("  Install them now?", default=False))):
                ui.warn("Nothing was installed. Install the prerequisites yourself or rerun and accept.")
                return 1
            installed_packages, created_files = prereqs.execute(runner, ui, prereq_plan)
            state = docker.inspect_docker(runner)
            if not state.daemon or not state.compose_ok:
                ui.fail(f"Docker is still not ready: {state.error or 'Compose version ' + state.compose_version}.")
                ui.write("  Start Docker, then rerun this installer.")
                return 1
            ui.ok("Prerequisites installed: " + (", ".join(installed_packages) or "none new"))

        ui.header("Step 3: Telegram bot")
        telegram_notice(ui)
        if answers_data is None:
            if not ui.confirm(
                "  Have you created the bot AND pressed START in it with the owner account?", default=False
            ):
                ui.warn(
                    "Create the bot and press START first, then run the installer again. Nothing was changed by this step."
                )
                return 1
            answers = Answers()
            wizard(ui, runner, answers, report)
            if not telegram_checks(ui, answers, allowed=None):
                return 1
        else:
            answers = answers_from_file(answers_data)
            if not telegram_checks(ui, answers, allowed=answers.telegram_checks):
                return 1

        ui.header("Step 4: Final server check with your choices")
        plan = preflight.Plan(
            instance=answers.instance,
            base_dir=answers.base_dir,
            ports=dict(answers.ports),
            domains=(answers.admin_host, answers.payment_host),
            proxy_mode=answers.proxy_mode,
            https_port=answers.https_port,
        )
        report = preflight.run(runner, plan, network_checks=False)
        specific = [c for c in report.failures if c.group in ("Ports", "Paths", "Instances", "Docker")]
        for check in report.checks:
            if (
                check.group in ("Ports", "Paths", "Instances", "DNS")
                and check.status in ("FAIL", "WARN", "PASS")
                and not check.id.startswith("port:")
            ):
                ui.status_line(check.status, check.title, check.detail)
        if specific:
            ui.fail("Resolve the failures above, then rerun.")
            return 1

        need_caddy = answers.proxy_mode == "caddy" and not system.which("caddy")
        caddy_plan = prereqs.plan(runner, need_caddy=need_caddy) if need_caddy else prereqs.PrereqPlan()
        if caddy_plan.blockers:
            for blocker in caddy_plan.blockers:
                ui.fail(blocker)
            return 1
        answers.install_caddy = need_caddy
        summary(ui, answers, [a.description for a in caddy_plan.actions])
        if not (args.accept_plan or (ui.interactive and ui.confirm("  Apply this configuration now?", default=False))):
            ui.warn("Aborted. Nothing was changed.")
            return 1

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
        if caddy_plan.actions:
            packages, files = prereqs.execute(runner, ui, caddy_plan)
            instance.owned["packages"] = sorted({*instance.owned["packages"], *packages})
            instance.owned["files"] = sorted({*instance.owned.get("files", []), *files})
            instance.save()
        ui.header("Step 5: Installing")
        execute(instance, answers, runner, ui, source_commit=commit)
        finish_message(ui, instance)
        offer_test_message(ui, instance, answers.bot_token)
        return 0 if instance.status == "installed" else 3
    except KeyboardInterrupt:
        ui.write("")
        ui.warn("Interrupted.")
        return _record_failure(ui, instance, "interrupted")
    except Abort as error:
        ui.warn(str(error) or "Aborted.")
        return _record_failure(ui, instance, "aborted")
    except (InstallError, prereqs.PrereqError, manifest.ManifestError, CommandError, OSError) as error:
        ui.fail(str(error))
        if isinstance(error, CommandError) and error.output:
            for line in error.output.strip().splitlines()[-8:]:
                ui.write(f"   | {line}")
        return _record_failure(ui, instance, "failed")
    finally:
        ui.close_log()


def _record_failure(ui: UI, instance: Instance | None, status: str) -> int:
    if instance is None or not instance.manifest_path.parent.exists():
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
