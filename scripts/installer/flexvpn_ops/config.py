"""Validation of operator input and rendering of the instance's generated files."""

from __future__ import annotations

import ipaddress
import json
import re
import secrets
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from flexvpn_ops import visible_text
from flexvpn_ops.manifest import Instance

INSTANCE_NAME = re.compile(r"^[a-z][a-z0-9-]{0,22}[a-z0-9]$")
BOT_TOKEN = re.compile(r"^([0-9]{1,20}):[A-Za-z0-9_-]{30,}$")
TELEGRAM_USERNAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{4,31}$")
LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
# Reserved names that can never receive a public certificate.
RESERVED_SUFFIXES = (".test", ".example", ".invalid", ".localhost", ".local", ".internal")
RESERVED_DOMAINS = ("example.com", "example.net", "example.org")
FORBIDDEN_BASE_DIRS = {
    "/",
    "/bin",
    "/boot",
    "/dev",
    "/etc",
    "/home",
    "/lib",
    "/lib32",
    "/lib64",
    "/libx32",
    "/media",
    "/mnt",
    "/opt",
    "/proc",
    "/root",
    "/run",
    "/sbin",
    "/srv",
    "/sys",
    "/tmp",
    "/usr",
    "/usr/local",
    "/var",
    "/var/lib",
    "/var/backups",
    "/snap",
}
FORBIDDEN_PREFIXES = ("/proc/", "/sys/", "/dev/", "/run/", "/tmp/", "/boot/", "/etc/", "/usr/")
# Ports the installer never proposes for FlexVPN's loopback services.
WELL_KNOWN_PORTS = {22, 25, 53, 80, 443, 3306, 5432, 6379, 8000, 8080, 8443, 2053, 2083, 2087, 2096, 54321, 62789}
DEFAULT_PORTS = {"api": 18000, "admin": 13001, "payment": 13002}
# One server secret slot per PasarGuard panel (slot -> origin variable, key variable, the
# secret reference an Admin connection names). Slot 1 keeps the original variable names, so
# existing installations keep working unchanged.
PASARGUARD_SLOTS = {
    1: ("PASARGUARD_E2_TEST_PANEL_ORIGIN", "PASARGUARD_E2_TEST_API_KEY", "secret://pasarguard/e2-test"),
    2: ("PASARGUARD_PANEL_2_ORIGIN", "PASARGUARD_PANEL_2_API_KEY", "secret://pasarguard/panel-2"),
    3: ("PASARGUARD_PANEL_3_ORIGIN", "PASARGUARD_PANEL_3_API_KEY", "secret://pasarguard/panel-3"),
}
# One X-UI panel (3x-ui v2.8.11, Issue #101): its full URL (with the panel's base path), the
# panel username and password. The Admin connection names the reference; the password never
# leaves this private file and the containers that talk to the panel.
XUI_SLOT = ("XUI_PANEL_URL", "XUI_USERNAME", "XUI_PASSWORD", "secret://xui/panel-1")
SECRET_KEYS = (
    "FLEXVPN_DB_PASSWORD",
    "FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN",
    *(key for _, key, _ in PASARGUARD_SLOTS.values()),
    "XUI_PASSWORD",
)
# Values the environment file may hold; anything else is rejected when it is read back.
# Retired keys are skipped when read and dropped on the next write (the payment page session
# now ends with the payment deadline, so its separate length setting is gone).
RETIRED_ENV_KEYS = ("FLEXVPN_CUSTOMER_PAYMENT_SESSION_LIFETIME_SECONDS",)
ENV_KEYS = (
    "FLEXVPN_DB_PASSWORD",
    "FLEXVPN_PROVIDER_MUTATIONS_ENABLED",
    "FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN",
    "FLEXVPN_BACKUP_TELEGRAM_CHAT_ID",
    *(name for origin, key, _ in PASARGUARD_SLOTS.values() for name in (origin, key)),
    *XUI_SLOT[:3],
)


def configured_slots(env_values: dict[str, str]) -> list[int]:
    """PasarGuard slots with both a panel origin and an API key."""
    return [
        slot for slot, (origin, key, _) in PASARGUARD_SLOTS.items() if env_values.get(origin) and env_values.get(key)
    ]


def xui_configured(env_values: dict[str, str]) -> bool:
    """The X-UI panel URL, username and password are all set."""
    return all(env_values.get(name) for name in XUI_SLOT[:3])


ENV_VALUE = re.compile(r"^[A-Za-z0-9._~+/=:@%,-]*$")


# -- validators: each returns the normalized value or raises ValueError (never echoing secrets)


def instance_name(value: str) -> str:
    value = value.strip().lower()
    if not INSTANCE_NAME.fullmatch(value) or "--" in value:
        raise ValueError("Use 2-24 characters: lowercase letters, digits and single hyphens; start with a letter.")
    return value


def bot_token(value: str) -> str:
    value = value.strip()
    if not BOT_TOKEN.fullmatch(value):
        raise ValueError(
            "That is not a BotFather token. It looks like 123456789:AA... (digits, a colon, "
            "then at least 30 letters, digits, '_' or '-')."
        )
    return value


def bot_id_of(token: str) -> int:
    match = BOT_TOKEN.fullmatch(token)
    if not match:
        raise ValueError("Invalid bot token")
    return int(match.group(1))


def telegram_id(value: str) -> int:
    value = value.strip()
    if not value.isdigit() or value.startswith("0") or not 1 <= int(value) <= 2**63 - 1:
        raise ValueError("Enter your numeric Telegram user ID (digits only, for example 123456789), not a @username.")
    return int(value)


def telegram_username(value: str) -> str:
    value = value.strip().removeprefix("@")
    if not TELEGRAM_USERNAME.fullmatch(value):
        raise ValueError("Usernames have 5-32 letters, digits or '_' and start with a letter.")
    return value


BRAND_MAX = 32
_BRAND_PUNCTUATION = set(" .-_&+!'")


def brand_name(value: str) -> str:
    """Commercial brand shown to customers (P5-U14); empty shows a neutral label until one is
    saved. The project's internal name is never a brand (Issue #93).

    Same rules as the backend: letters (any script) or digits, a little punctuation, at most
    32 characters, no markup, placeholders or invisible characters except ZWNJ.
    """
    import unicodedata

    name = " ".join(unicodedata.normalize("NFC", value).split())
    if not name:
        return ""
    if len(name) > BRAND_MAX:
        raise ValueError(f"Use at most {BRAND_MAX} characters.")
    for character in name:
        category = unicodedata.category(character)
        if ord(character) == 0x200C or category[0] in "LMN" or character in _BRAND_PUNCTUATION:
            continue
        raise ValueError("Use letters, digits, spaces and . - _ & + ! ' only.")
    if not any(unicodedata.category(c)[0] in "LN" for c in name):
        raise ValueError("The brand needs at least one letter or digit.")
    if visible_text.contains_internal(name, strict=True):
        raise ValueError("Use your own commercial name; the project's internal name is not allowed.")
    return name


def domain(value: str) -> str:
    value = value.strip().lower().rstrip(".")
    if value.startswith(("http://", "https://")):
        raise ValueError("Enter only the domain name, for example admin.example.com.")
    try:
        ipaddress.ip_address(value)
    except ValueError:
        pass
    else:
        raise ValueError("Use a domain name, not an IP address (Telegram needs a valid HTTPS name).")
    labels = value.split(".")
    if (
        len(value) > 253
        or len(labels) < 2
        or not all(LABEL.fullmatch(label) for label in labels)
        or not re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]{1,59}", labels[-1])
    ):
        raise ValueError(
            "Invalid domain name. Use ASCII letters, digits and hyphens (punycode for "
            "international names), for example pay.example.com."
        )
    return value


def is_reserved_domain(value: str) -> bool:
    return value.endswith(RESERVED_SUFFIXES) or any(
        value == reserved or value.endswith("." + reserved) for reserved in RESERVED_DOMAINS
    )


def origin(host: str, https_port: int) -> str:
    return f"https://{host}" if https_port == 443 else f"https://{host}:{https_port}"


def https_origin(value: str) -> str:
    """A provider origin: https, host, optional port; no path/credentials/query/fragment.

    The backend accepts a connection only for exactly this origin, and its adapter adds the API
    paths itself, so a panel page such as /dashboard/ is refused here already.
    """
    value = value.strip()
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        raise ValueError("Invalid port in the URL.") from None
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
        or "@" in value
        or any(c.isspace() for c in value)
        or (port is not None and not 1 <= port <= 65535)
        or not ENV_VALUE.fullmatch(value)
    ):
        raise ValueError(
            "Use the panel's https:// address only, without a path such as /dashboard/ or /api, credentials, "
            "query or fragment, for example https://panel.example.com:8443"
        )
    return value


def xui_url(value: str) -> str:
    """The X-UI panel's full HTTPS address including its base path (`webBasePath`), as the
    official panel prints it; the backend accepts the connection only for exactly this URL."""
    value = value.strip().rstrip("/")
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        raise ValueError("Invalid port in the URL.") from None
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not re.fullmatch(r"(/[A-Za-z0-9._~-]+)*", parsed.path)
        or "%" in value
        or "@" in value
        or any(c.isspace() for c in value)
        or (port is not None and not 1 <= port <= 65535)
        or not ENV_VALUE.fullmatch(value)
    ):
        raise ValueError(
            "Use the panel's full https:// address with its base path, without credentials, query "
            "or fragment, for example https://panel.example.com:2053/abc"
        )
    return value


def xui_username(value: str) -> str:
    value = value.strip()
    if not 1 <= len(value) <= 64 or not ENV_VALUE.fullmatch(value):
        raise ValueError("Use 1-64 characters of letters, digits and ._~+/=:@%,-")
    return value


def xui_password(value: str) -> str:
    """Not echoed. Restricted to characters the private environment file stores safely; a
    password with others is changed in the panel first (never escaped or cut here)."""
    if not 8 <= len(value) <= 128 or not ENV_VALUE.fullmatch(value):
        raise ValueError(
            "The password must be 8-128 characters of letters, digits and ._~+/=:@%,- ; "
            "change it in the X-UI panel first if it uses other characters."
        )
    return value


def api_key(value: str) -> str:
    value = value.strip()
    if not 8 <= len(value) <= 4096 or not ENV_VALUE.fullmatch(value):
        raise ValueError(
            "The key must be 8-4096 characters of letters, digits and ._~+/=:@%,- "
            "(other characters are not supported in the private environment file)."
        )
    return value


def chat_id(value: str) -> int:
    value = value.strip()
    if not re.fullmatch(r"-?[1-9][0-9]{0,18}", value):
        raise ValueError("Enter a numeric chat ID, for example 123456789 or -1001234567890.")
    return int(value)


def port(value: str | int) -> int:
    text = str(value).strip()
    if not text.isdigit() or not 1024 <= int(text) <= 65535:
        raise ValueError("Use a port number between 1024 and 65535.")
    return int(text)


def https_port(value: str | int) -> int:
    text = str(value).strip()
    if not text.isdigit() or not 1 <= int(text) <= 65535:
        raise ValueError("Use a port number between 1 and 65535 (443 is standard).")
    return int(text)


def base_dir(value: str) -> Path:
    text = value.strip()
    path = Path(text)
    if not path.is_absolute() or ".." in path.parts or "\x00" in text or "\n" in text:
        raise ValueError("Use an absolute path without '..', for example /opt/flexvpn/main.")
    normalized = Path("/" + "/".join(part for part in path.parts[1:] if part not in ("", ".")))
    as_text = str(normalized)
    if as_text in FORBIDDEN_BASE_DIRS or as_text.startswith(FORBIDDEN_PREFIXES):
        raise ValueError(f"{as_text} is a system location; choose a dedicated directory.")
    if not re.fullmatch(r"[A-Za-z0-9/._-]+", as_text):
        raise ValueError("Use only letters, digits, '/', '.', '_' and '-' in the path.")
    if len(normalized.parts) < 3:
        raise ValueError("Use a dedicated directory at least two levels deep, e.g. /opt/flexvpn/main.")
    return normalized


def generate_password() -> str:
    # Hex keeps the value safe inside URLs, YAML and env files.
    return secrets.token_hex(24)


# -- private environment file ---------------------------------------------------------------


def render_env(values: dict[str, str], instance: Instance) -> str:
    lines = [
        f"# FlexVPN instance '{instance.name}' private settings. Generated by the FlexVPN",
        "# installer; edit only through `sudo flexvpn config`. Never commit or share this file.",
    ]
    for key in ENV_KEYS:
        value = values.get(key, "")
        if not ENV_VALUE.fullmatch(value):
            raise ValueError(f"Unsupported characters in {key}")
        lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def parse_env(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if separator and key in RETIRED_ENV_KEYS:
            continue
        if not separator or key not in ENV_KEYS or not ENV_VALUE.fullmatch(value):
            raise ValueError(f"Unexpected content on line {number} of the environment file")
        values[key] = value
    return values


def read_env(path: Path) -> dict[str, str]:
    import os

    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, encoding="utf-8") as handle:
        info = os.fstat(handle.fileno())
        if info.st_mode & 0o077:
            raise ValueError(f"{path} must be private (mode 0600)")
        return parse_env(handle.read())


def write_env(path: Path, values: dict[str, str], instance: Instance) -> None:
    import os
    import tempfile

    content = render_env(values, instance)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".env-")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        if path.is_symlink():
            raise ValueError("Refusing to replace a symlinked environment file")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def public_env(path: Path) -> dict[str, str]:
    """The settings a read-only display may hold: every non-secret value, and for a secret only
    whether it is set ("set" or ""). Secret values never enter what is shown."""
    try:
        values = read_env(path)
    except (OSError, ValueError):
        return {}
    return {key: ("set" if values.get(key) else "") if key in SECRET_KEYS else values.get(key, "") for key in ENV_KEYS}


def redacted_env(values: dict[str, str]) -> dict[str, str]:
    shown = {}
    for key in ENV_KEYS:
        value = values.get(key, "")
        if key in SECRET_KEYS:
            shown[key] = "set (hidden)" if value else "not set"
        else:
            shown[key] = value or "not set"
    return shown


# -- generated Compose override ------------------------------------------------------------

BACKEND_SERVICES = ("migrate", "setup", "api", "worker", "ops", "bot")


def compose_defines(app_dir: Path, service: str) -> bool:
    """Whether the checked-out compose.yaml has this service (older releases have no `ops`).

    An override must never introduce a service the base file lacks: Compose would run it
    with the image's default command."""
    try:
        text = (app_dir / "compose.yaml").read_text(encoding="utf-8")
    except OSError:
        return False
    return re.search(rf"(?m)^  {re.escape(service)}:\s*$", text) is not None


WEB_SERVICES = ("admin", "payment")
VOLUMES = ("postgres", "redis", "configuration", "private-files", "backups")


def _q(value: Any) -> str:
    """JSON scalars are valid YAML flow scalars and need no further escaping."""
    return json.dumps(value)


def image_names(instance: Instance) -> dict[str, str]:
    prefix = f"flexvpn-{instance.name}"
    return {"backend": f"{prefix}-backend", "web": f"{prefix}-web"}


def render_override(instance: Instance, env_values: dict[str, str]) -> str:
    settings = instance.settings
    ports = settings["ports"]
    images = image_names(instance)
    tag = instance.image_tag
    labels = {
        "io.flexvpn.instance": instance.name,
        "io.flexvpn.instance-id": instance.instance_id,
    }

    def label_block(indent: int) -> list[str]:
        pad = " " * indent
        return [f"{pad}{_q(key)}: {_q(value)}" for key, value in labels.items()]

    backend_env = {
        "FLEXVPN_DATABASE_URL": (
            "postgresql+psycopg://flexvpn:${FLEXVPN_DB_PASSWORD:?FLEXVPN_DB_PASSWORD missing}@db:5432/flexvpn"
        ),
        "FLEXVPN_REDIS_URL": "redis://redis:6379/0",
        "FLEXVPN_CONFIG_FILE": "/run/flexvpn/bootstrap.json",
        "FLEXVPN_PRIVATE_STORAGE_ROOT": "/var/lib/flexvpn/private",
        "FLEXVPN_BACKUP_ROOT": "/var/lib/flexvpn/backups",
    }
    backup_env: dict[str, str] = {}
    if env_values.get("FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN") and env_values.get("FLEXVPN_BACKUP_TELEGRAM_CHAT_ID"):
        backup_env = {
            "FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN": "${FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN}",
            "FLEXVPN_BACKUP_TELEGRAM_CHAT_ID": "${FLEXVPN_BACKUP_TELEGRAM_CHAT_ID}",
        }
    provider_env: dict[str, str] = {}
    for slot in configured_slots(env_values):
        origin, key, _ = PASARGUARD_SLOTS[slot]
        provider_env |= {origin: "${" + origin + "}", key: "${" + key + "}"}
    if xui_configured(env_values):
        provider_env |= {name: "${" + name + "}" for name in XUI_SLOT[:3]}
    has_ops = compose_defines(instance.app_dir, "ops")
    mutations = {"FLEXVPN_PROVIDER_MUTATIONS_ENABLED": "${FLEXVPN_PROVIDER_MUTATIONS_ENABLED:-auto}"}
    per_service: dict[str, dict[str, str]] = {
        "migrate": {},
        "setup": {},
        "api": {
            # The host reverse proxy reaches the API through this network's gateway; trusting
            # X-Forwarded-Proto from it (and loopback) lets the API see the original HTTPS scheme
            # that the SMS webhook requires. Nothing else can reach the loopback-only port.
            "FORWARDED_ALLOW_IPS": ",".join(["127.0.0.1", "::1", *settings.get("proxy_trust", [])]),
            "FLEXVPN_ADMIN_SESSION_ORIGINS": json.dumps([settings["admin_origin"]]),
            **backup_env,
            **provider_env,
        },
        # Auto-renew availability checks read the panel; writes happen only in `ops` (in the
        # worker for releases that predate it).
        "worker": {**({} if has_ops else mutations), **backup_env, **provider_env},
        "ops": {**mutations, **provider_env},
        "bot": {**provider_env},
    }
    lines = [
        f"# Generated by the FlexVPN installer for instance {_q(instance.name)}.",
        "# Do not edit: `sudo flexvpn config` and `sudo flexvpn repair` regenerate this file.",
        "# Secrets are interpolated from the private instance.env file, never stored here.",
        "services:",
        "  db:",
        "    environment:",
        '      POSTGRES_PASSWORD: "${FLEXVPN_DB_PASSWORD:?FLEXVPN_DB_PASSWORD missing}"',
        "    # PostgreSQL and Redis are reachable only on this instance's internal network.",
        "    ports: !reset []",
        "    restart: unless-stopped",
        "    labels:",
        *label_block(6),
        "  redis:",
        "    ports: !reset []",
        "    restart: unless-stopped",
        "    labels:",
        *label_block(6),
    ]
    for service in BACKEND_SERVICES:
        if service == "ops" and not has_ops:
            continue
        lines += [
            f"  {service}:",
            f"    image: {_q(images['backend'] + ':' + tag)}",
            "    build:",
            "      labels:",
            *label_block(8),
            "    labels:",
            *label_block(6),
            "    environment:",
        ]
        for key, value in {**backend_env, **per_service[service]}.items():
            lines.append(f"      {key}: {_q(value)}")
        if service == "api":
            lines.append(f"    ports: !override [{_q('127.0.0.1:' + str(ports['api']) + ':8000')}]")
        if service in ("api", "worker", "ops", "bot"):
            lines.append("    restart: unless-stopped")
    for service in WEB_SERVICES:
        internal = 3001 if service == "admin" else 3002
        lines += [
            f"  {service}:",
            f"    image: {_q(images['web'] + ':' + tag)}",
            "    build:",
            "      labels:",
            *label_block(8),
            "    labels:",
            *label_block(6),
            f"    ports: !override [{_q(f'127.0.0.1:{ports[service]}:{internal}')}]",
            "    restart: unless-stopped",
        ]
    lines += ["networks:", "  default:", "    labels:", *label_block(6), "volumes:"]
    for volume in VOLUMES:
        lines += [f"  {volume}:", "    labels:", *label_block(6)]
    return "\n".join(lines) + "\n"


def write_text_private(path: Path, content: str, mode: int = 0o600) -> None:
    import os
    import tempfile

    if path.is_symlink():
        raise ValueError(f"Refusing to replace symlink {path}")
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
