"""Scoped reverse-proxy integration. Shared configuration is never replaced.

Caddy: one site file per instance under /etc/caddy/flexvpn.d/ plus one marked `import` line
appended to the main Caddyfile (only if absent). Nginx: one server-block file per instance in
/etc/nginx/conf.d/. Every change is validated before a reload and rolled back on failure.

Caddy runs as its own account (`caddy` with the Debian/Ubuntu package). A site directory created
under a restrictive umask (or tightened later) is invisible to that account: the `import` glob
then matches nothing and Caddy reloads *without* the FlexVPN sites and without an error, while a
root-run `caddy validate` still passes. So the FlexVPN directory and site files are repaired to
0755/0644 (no secrets live there), and the combined configuration is adapted as the service
account before every reload.
"""

from __future__ import annotations

import grp
import json
import os
import pwd
import shutil
import socket
import stat
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from flexvpn_ops import system
from flexvpn_ops.config import write_text_private
from flexvpn_ops.manifest import Instance
from flexvpn_ops.system import CommandError, Runner
from flexvpn_ops.ui import UI

CADDY_DIR = Path(os.environ.get("FLEXVPN_OPS_CADDY_DIR", "/etc/caddy"))
NGINX_DIR = Path(os.environ.get("FLEXVPN_OPS_NGINX_DIR", "/etc/nginx"))
IMPORT_MARKER = "# FlexVPN: site files of FlexVPN instances (line added by the FlexVPN installer)"
MODES = ("caddy", "nginx", "manual")
SITE_MARKER = "# FlexVPN instance "
CADDY_ADMIN = os.environ.get("FLEXVPN_OPS_CADDY_ADMIN", "http://localhost:2019")


class ProxyError(RuntimeError):
    pass


def _marker(instance: Instance) -> str:
    return (
        f"# FlexVPN instance {instance.name} ({instance.instance_id}). "
        "Managed by the FlexVPN installer; removed by `flexvpn uninstall`."
    )


def hosts(instance: Instance) -> tuple[str, str]:
    settings = instance.settings
    return settings["admin_host"], settings["payment_host"]


def render_caddy(instance: Instance) -> str:
    admin, payment = hosts(instance)
    ports = instance.settings["ports"]
    https_port = int(instance.settings.get("proxy", {}).get("https_port", 443))
    suffix = "" if https_port == 443 else f":{https_port}"
    return "\n".join(
        [
            _marker(instance),
            "# Only the two web apps and the SMS gateway webhook are public; the API, PostgreSQL",
            "# and Redis stay private.",
            f"{admin}{suffix} {{",
            "\tencode zstd gzip",
            "\thandle /webhooks/sms/* {",
            f"\t\treverse_proxy 127.0.0.1:{ports['api']}",
            "\t}",
            f"\treverse_proxy 127.0.0.1:{ports['admin']}",
            "}",
            "",
            f"{payment}{suffix} {{",
            "\tencode zstd gzip",
            f"\treverse_proxy 127.0.0.1:{ports['payment']}",
            "}",
            "",
        ]
    )


def ipv6_available() -> bool:
    # Nginx refuses the whole configuration when an IPv6 listener cannot be created.
    if not socket.has_ipv6:
        return False
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM):
            return True
    except OSError:
        return False


def render_nginx(instance: Instance, *, ipv6: bool | None = None) -> str:
    if ipv6 is None:
        ipv6 = ipv6_available()
    admin, payment = hosts(instance)
    ports = instance.settings["ports"]
    proxy = instance.settings.get("proxy", {})
    https_port = int(proxy.get("https_port", 443))
    headers = [
        "        proxy_set_header Host $host;",
        "        proxy_set_header X-Real-IP $remote_addr;",
        "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
        "        proxy_set_header X-Forwarded-Proto $scheme;",
        "        proxy_http_version 1.1;",
    ]

    def server(host: str, cert: str, key: str, locations: list[tuple[str, int]]) -> list[str]:
        block = [
            "server {",
            f"    listen {https_port} ssl;",
            *([f"    listen [::]:{https_port} ssl;"] if ipv6 else []),
            f"    server_name {host};",
            f"    ssl_certificate {cert};",
            f"    ssl_certificate_key {key};",
            "    # Receipts and support attachments are uploaded through these apps.",
            "    client_max_body_size 20m;",
        ]
        for path, upstream in locations:
            block += [f"    location {path} {{", f"        proxy_pass http://127.0.0.1:{upstream};", *headers, "    }"]
        return block + ["}", ""]

    lines = [_marker(instance)]
    lines += server(
        admin,
        proxy["admin_cert"],
        proxy["admin_key"],
        [("/webhooks/sms/", ports["api"]), ("/", ports["admin"])],
    )
    lines += server(payment, proxy["payment_cert"], proxy["payment_key"], [("/", ports["payment"])])
    return "\n".join(lines)


def write_manual_snippets(instance: Instance) -> list[Path]:
    instance.proxy_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    written = []
    caddy = instance.proxy_dir / "Caddyfile.snippet"
    write_text_private(caddy, render_caddy(instance), 0o600)
    written.append(caddy)
    proxy = instance.settings.get("proxy", {})
    if all(proxy.get(key) for key in ("admin_cert", "admin_key", "payment_cert", "payment_key")):
        nginx = instance.proxy_dir / "nginx.conf.snippet"
        write_text_private(nginx, render_nginx(instance), 0o600)
        written.append(nginx)
    else:
        template = dict(instance.settings)
        template["proxy"] = {
            **proxy,
            "admin_cert": "/path/to/admin/fullchain.pem",
            "admin_key": "/path/to/admin/privkey.pem",
            "payment_cert": "/path/to/payment/fullchain.pem",
            "payment_key": "/path/to/payment/privkey.pem",
        }
        nginx = instance.proxy_dir / "nginx.conf.snippet"
        write_text_private(nginx, render_nginx(Instance({**instance.data, "settings": template})), 0o600)
        written.append(nginx)
    return written


def _reload(runner: Runner, service: str, fallback: list[str]) -> None:
    try:
        _reload_or_start(runner, service, fallback)
    except CommandError as error:
        raise ProxyError(
            f"The validated FlexVPN routes are in place, but {service} could not be reloaded "
            f"({_first_error(error.output) or 'not running'}). Start or reload {service} yourself, "
            "then run `sudo flexvpn config proxy-apply`."
        ) from None


def _reload_or_start(runner: Runner, service: str, fallback: list[str]) -> None:
    if system.systemd_running() and system.which("systemctl"):
        active = runner.run(["systemctl", "is-active", "--quiet", service], check=False)
        if active.returncode == 0:
            runner.run(["systemctl", "reload", service], timeout=60)
        else:
            runner.run(["systemctl", "enable", "--now", service], timeout=120)
        return
    runner.run(fallback, timeout=60)


def caddy_snippet_path(instance: Instance) -> Path:
    return CADDY_DIR / "flexvpn.d" / f"{instance.name}.caddy"


# -- Caddy service account access --------------------------------------------------------------


@dataclass
class Identity:
    user: str
    uid: int
    gids: set[int] = field(default_factory=set)

    @property
    def root(self) -> bool:
        return self.uid == 0


def caddy_identity(runner: Runner) -> Identity:
    """The account the Caddy service reads its configuration as."""
    user = os.environ.get("FLEXVPN_OPS_CADDY_USER", "")
    if not user and system.systemd_running() and system.which("systemctl"):
        result = runner.run(
            ["systemctl", "show", "--property=LoadState", "--property=User", "caddy.service"], check=False
        )
        fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        if fields.get("LoadState") == "loaded":
            user = fields.get("User", "").strip() or "root"
    if not user:
        try:
            pwd.getpwnam("caddy")
            user = "caddy"
        except KeyError:
            user = "root"
    try:
        entry = pwd.getpwnam(user)
    except KeyError:
        raise ProxyError(f"The Caddy service account '{user}' does not exist on this server.") from None
    try:
        groups = set(os.getgrouplist(user, entry.pw_gid))
    except OSError:
        groups = {entry.pw_gid} | {group.gr_gid for group in grp.getgrall() if user in group.gr_mem}
    return Identity(user, entry.pw_uid, groups)


def allowed(info: os.stat_result, identity: Identity, want: int) -> bool:
    """Classic permission bits only; the service-account check below is authoritative."""
    if identity.root:
        return True
    if info.st_uid == identity.uid:
        bits = info.st_mode >> 6
    elif info.st_gid in identity.gids:
        bits = info.st_mode >> 3
    else:
        bits = info.st_mode
    return bits & want == want


def _flexvpn_site(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8") as handle:
            return handle.readline().startswith(SITE_MARKER)
    except (OSError, UnicodeDecodeError):
        return False


def repair_site_access(site_dir: Path, identity: Identity) -> list[str]:
    """Make the FlexVPN site directory and FlexVPN site files readable by Caddy. Idempotent.

    Scoped: only the FlexVPN-owned directory and files carrying the FlexVPN marker; never
    recursive, never another file, and never looser than 0755/0644 (write bits for group and
    others are removed). Returns the changes made.
    """
    changes: list[str] = []
    info = site_dir.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise ProxyError(
            f"{site_dir} is not a real directory; FlexVPN does not follow links there. Review it manually."
        )
    if info.st_uid != 0 and os.geteuid() == 0:
        raise ProxyError(
            f"{site_dir} is owned by uid {info.st_uid}, not root. FlexVPN only repairs its own root-owned "
            "directory; restore its ownership (sudo chown root:root) and run `sudo flexvpn repair`."
        )
    wanted = (stat.S_IMODE(info.st_mode) | 0o755) & ~0o022
    if stat.S_IMODE(info.st_mode) != wanted:
        os.chmod(site_dir, wanted)
        changes.append(f"{site_dir}: mode {stat.S_IMODE(info.st_mode):04o} -> {wanted:04o}")
    for path in sorted(site_dir.glob("*.caddy")):
        entry = path.lstat()
        if not stat.S_ISREG(entry.st_mode) or (entry.st_uid != 0 and os.geteuid() == 0) or not _flexvpn_site(path):
            continue
        mode = stat.S_IMODE(entry.st_mode)
        wanted = (mode | 0o644) & ~0o133
        if mode != wanted:
            os.chmod(path, wanted)
            changes.append(f"{path}: mode {mode:04o} -> {wanted:04o}")
    return changes


def access_problems(snippet: Path, identity: Identity) -> list[str]:
    """Why the Caddy account cannot read `snippet` (empty when it can), from permission bits."""
    if identity.root:
        return []
    problems = []
    for parent in reversed(snippet.parents):
        try:
            info = parent.stat()
        except OSError as error:
            return [f"{parent}: {error.strerror}"]
        want = 0o5 if parent == snippet.parent else 0o1
        if not allowed(info, identity, want):
            action = "list and enter" if want == 0o5 else "enter"
            problems.append(
                f"{identity.user} cannot {action} {parent} (mode {stat.S_IMODE(info.st_mode):04o}, "
                f"owner uid {info.st_uid}, group gid {info.st_gid})"
            )
    try:
        info = snippet.stat()
        if not allowed(info, identity, 0o4):
            problems.append(f"{identity.user} cannot read {snippet} (mode {stat.S_IMODE(info.st_mode):04o})")
    except OSError as error:
        problems.append(f"{snippet}: {error.strerror}")
    return problems


def _as_service(runner: Runner, identity: Identity, command: list[str]) -> list[str] | None:
    """`command` run as the service account, or None when this process cannot switch users."""
    if os.geteuid() != 0:
        return None
    if system.which("runuser"):
        return ["runuser", "-u", identity.user, "--", *command]
    if system.which("setpriv"):
        return ["setpriv", f"--reuid={identity.uid}", f"--regid={identity.uid}", "--init-groups", *command]
    return None


def verify_as_service(runner: Runner, identity: Identity, caddyfile: Path, hosts_: tuple[str, ...]) -> None:
    """Adapt the configuration exactly as the Caddy account will; both sites must be in it."""
    if identity.root:
        return
    command = _as_service(runner, identity, ["caddy", "adapt", "--config", str(caddyfile), "--adapter", "caddyfile"])
    if command is None:
        return
    result = runner.run(command, check=False, timeout=120, cwd=Path("/"))
    missing = [host for host in hosts_ if json.dumps(host) not in result.stdout]
    if result.returncode != 0 or missing:
        detail = _first_error(result.stderr or result.stdout) if result.returncode != 0 else ""
        raise ProxyError(
            f"Caddy's service account '{identity.user}' cannot load the FlexVPN sites"
            + (f" ({', '.join(missing)} missing)" if missing else "")
            + (f": {detail}" if detail else ".")
        )


def loaded_hosts(timeout: float = 3) -> str | None:
    """The running Caddy configuration from its local admin endpoint, or None when unavailable."""
    try:
        with urllib.request.urlopen(f"{CADDY_ADMIN}/config/", timeout=timeout) as response:  # noqa: S310
            return response.read(4_000_000).decode("utf-8", "replace")
    except (OSError, ValueError):
        return None


def _check_loaded(instance: Instance, ui: UI) -> None:
    config_text = loaded_hosts()
    if config_text is None:
        ui.info("Caddy's admin endpoint is not reachable here; the HTTPS health check confirms the sites.")
        return
    missing = [host for host in hosts(instance) if json.dumps(host) not in config_text]
    if missing:
        raise ProxyError(
            "Caddy reloaded but is not serving " + ", ".join(missing) + ". Check `journalctl -u caddy` "
            "and run `sudo flexvpn repair`."
        )


def _rewrite_preserving(path: Path, content: str) -> None:
    """Replace a shared file atomically, keeping its mode and ownership."""
    info = path.stat()
    write_text_private(path, content, stat.S_IMODE(info.st_mode))
    if (info.st_uid, info.st_gid) != (os.geteuid(), os.getegid()):
        try:
            os.chown(path, info.st_uid, info.st_gid)
        except PermissionError:
            pass


def ensure_access(instance: Instance, runner: Runner, ui: UI) -> list[str]:
    """Update/repair: re-establish Caddy's access to this instance's site file.

    Reloads only when something was repaired; a failed service-account check after a repair
    is reported, never rolled back into the restrictive state.
    """
    if instance.settings.get("proxy", {}).get("mode") != "caddy" or not instance.owned.get("proxy_file"):
        return []
    snippet = Path(instance.owned["proxy_file"])
    if not _owned_file(snippet, instance):
        return []
    identity = caddy_identity(runner)
    changes = repair_site_access(snippet.parent, identity)
    problems = access_problems(snippet, identity)
    if problems:
        raise ProxyError(_problem_text(problems))
    caddyfile = CADDY_DIR / "Caddyfile"
    verify_as_service(runner, identity, caddyfile, hosts(instance))
    if changes:
        for change in changes:
            ui.info(f"Repaired Caddy access: {change}")
        runner.run(["caddy", "validate", "--config", str(caddyfile), "--adapter", "caddyfile"], timeout=120)
        _reload(runner, "caddy", ["caddy", "reload", "--config", str(caddyfile), "--adapter", "caddyfile"])
        _check_loaded(instance, ui)
        ui.ok("Caddy can read the FlexVPN site file again and was reloaded.")
    return changes


def access_report(instance: Instance, runner: Runner) -> tuple[str, str] | None:
    """Read-only doctor check: (status, detail), or None when Caddy is not managed here."""
    if instance.settings.get("proxy", {}).get("mode") != "caddy" or not instance.owned.get("proxy_file"):
        return None
    snippet = Path(instance.owned["proxy_file"])
    if not snippet.exists():
        return "FAIL", f"{snippet} is missing"
    try:
        identity = caddy_identity(runner)
    except ProxyError as error:
        return "WARN", str(error)
    problems = access_problems(snippet, identity)
    if problems:
        return "FAIL", "; ".join(problems)
    return "PASS", f"readable by the Caddy service account '{identity.user}'"


def _problem_text(problems: list[str]) -> str:
    return (
        "Caddy's service account cannot read the FlexVPN site file: "
        + "; ".join(problems)
        + ". FlexVPN changes only its own /etc/caddy/flexvpn.d; allow traversal of the directory "
        "named above (for example `sudo chmod o+x <directory>`), then run `sudo flexvpn repair`."
    )


def nginx_conf_path(instance: Instance) -> Path:
    return NGINX_DIR / "conf.d" / f"flexvpn-{instance.name}.conf"


def _owned_file(path: Path, instance: Instance) -> bool:
    try:
        return (
            path.is_file()
            and not path.is_symlink()
            and f"({instance.instance_id})" in path.read_text(encoding="utf-8").splitlines()[0]
        )
    except (OSError, IndexError):
        return False


def apply_caddy(instance: Instance, runner: Runner, ui: UI) -> None:
    caddyfile = CADDY_DIR / "Caddyfile"
    if not system.which("caddy") or not caddyfile.is_file() or caddyfile.is_symlink():
        raise ProxyError("Host Caddy with /etc/caddy/Caddyfile was not found.")
    snippet = caddy_snippet_path(instance)
    if snippet.exists() and not _owned_file(snippet, instance):
        raise ProxyError(f"{snippet} exists and does not belong to this instance.")
    identity = caddy_identity(runner)
    instance.proxy_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup = instance.proxy_dir / f"Caddyfile.before-{time.strftime('%Y%m%d%H%M%S')}"
    shutil.copy2(caddyfile, backup)
    os.chmod(backup, 0o600)
    original = caddyfile.read_text(encoding="utf-8")
    previous_snippet = snippet.read_text(encoding="utf-8") if snippet.exists() else None
    # mkdir's mode is filtered by the umask and ignored for an existing directory, so the
    # access is set explicitly (also repairing an earlier restrictive directory).
    snippet.parent.mkdir(mode=0o755, exist_ok=True)
    for change in repair_site_access(snippet.parent, identity):
        ui.info(f"Repaired Caddy access: {change}")
    write_text_private(snippet, render_caddy(instance), 0o644)
    problems = access_problems(snippet, identity)
    import_line = f"import {snippet.parent}/*.caddy"
    added_import = False
    if import_line not in original.splitlines():
        separator = "" if original.endswith("\n") or not original else "\n"
        _rewrite_preserving(caddyfile, f"{original}{separator}\n{IMPORT_MARKER}\n{import_line}\n")
        added_import = True

    def rollback() -> None:
        if added_import:
            _rewrite_preserving(caddyfile, original)
        if previous_snippet is None:
            snippet.unlink(missing_ok=True)
        else:
            write_text_private(snippet, previous_snippet, 0o644)

    try:
        if problems:
            raise ProxyError(_problem_text(problems))
        runner.run(["caddy", "validate", "--config", str(caddyfile), "--adapter", "caddyfile"], timeout=120)
        verify_as_service(runner, identity, caddyfile, hosts(instance))
    except CommandError as error:
        rollback()
        raise ProxyError(
            "Caddy rejected the combined configuration; all FlexVPN changes were rolled back. "
            + _first_error(error.output)
        ) from None
    except ProxyError as error:
        rollback()
        raise ProxyError(f"{error} All FlexVPN changes were rolled back.") from None
    previous_owned = {key: instance.owned.get(key) for key in ("caddy_import_added", "proxy_file")}
    if added_import:
        instance.owned["caddy_import_added"] = True
    instance.owned["proxy_file"] = str(snippet)
    instance.save()
    reload_command = ["caddy", "reload", "--config", str(caddyfile), "--adapter", "caddyfile"]
    try:
        try:
            _reload_or_start(runner, "caddy", reload_command)
        except CommandError as error:
            raise ProxyError(f"Caddy could not be reloaded ({_first_error(error.output) or 'not running'}).") from None
        _check_loaded(instance, ui)
    except ProxyError as error:
        # A validated file can still fail to load (or load without the sites). Restore exactly the
        # previous Caddyfile and site file, so other sites keep being served as before.
        rollback()
        for key, value in previous_owned.items():
            if value is None:
                instance.owned.pop(key, None)
            else:
                instance.owned[key] = value
        instance.save()
        restored = _reload_restored(runner, reload_command)
        raise ProxyError(f"{error} The previous Caddy configuration was restored; {restored}") from None
    ui.ok(f"Caddy site file {snippet} validated as '{identity.user}' and Caddy reloaded.")


def _reload_restored(runner: Runner, fallback: list[str]) -> str:
    """Reload Caddy with the restored files; the outcome as text for the error message."""
    try:
        if system.systemd_running() and system.which("systemctl"):
            if runner.run(["systemctl", "is-active", "--quiet", "caddy"], check=False).returncode != 0:
                return (
                    "Caddy is not running and will load the restored files when it starts. Start Caddy, "
                    "then run `sudo flexvpn config proxy-apply`."
                )
            runner.run(["systemctl", "reload", "caddy"], timeout=60)
        else:
            runner.run(fallback, timeout=60)
    except CommandError as error:
        return (
            f"reloading it also failed ({_first_error(error.output) or 'not running'}): run "
            "`sudo systemctl reload caddy`, check `journalctl -u caddy`, then `sudo flexvpn config proxy-apply`."
        )
    return "Caddy reloaded it. Check `journalctl -u caddy`, then run `sudo flexvpn config proxy-apply`."


def apply_nginx(instance: Instance, runner: Runner, ui: UI) -> None:
    if not system.which("nginx"):
        raise ProxyError("Host Nginx was not found.")
    proxy = instance.settings.get("proxy", {})
    for key in ("admin_cert", "admin_key", "payment_cert", "payment_key"):
        path = Path(proxy.get(key, ""))
        if not path.is_absolute() or not path.is_file():
            raise ProxyError(f"Certificate file for {key.replace('_', ' ')} not found: {path}")
    conf = nginx_conf_path(instance)
    if not conf.parent.is_dir():
        raise ProxyError(f"{conf.parent} does not exist; use manual mode.")
    if conf.exists() and not _owned_file(conf, instance):
        raise ProxyError(f"{conf} exists and does not belong to this instance.")
    previous = conf.read_text(encoding="utf-8") if conf.exists() else None
    write_text_private(conf, render_nginx(instance), 0o644)

    def rollback() -> None:
        if previous is None:
            conf.unlink(missing_ok=True)
        else:
            write_text_private(conf, previous, 0o644)

    try:
        runner.run(["nginx", "-t"], timeout=60)
        dump = runner.run(["nginx", "-T"], timeout=60).stdout
    except CommandError as error:
        rollback()
        raise ProxyError(
            "Nginx rejected the configuration; the FlexVPN file was removed. " + _first_error(error.output)
        ) from None
    if f"# configuration file {conf}:" not in dump:
        rollback()
        raise ProxyError(f"Nginx does not include {conf.parent}/*.conf; use manual mode.")
    instance.owned["proxy_file"] = str(conf)
    instance.save()
    _reload(runner, "nginx", ["nginx", "-s", "reload"])
    ui.ok(f"Nginx server blocks {conf} validated and Nginx reloaded.")


def apply(instance: Instance, runner: Runner, ui: UI) -> str:
    """Returns 'applied' or 'manual'. Raises ProxyError after rolling back on failure."""
    mode = instance.settings.get("proxy", {}).get("mode", "manual")
    written = write_manual_snippets(instance)
    if mode == "caddy":
        apply_caddy(instance, runner, ui)
        return "applied"
    if mode == "nginx":
        apply_nginx(instance, runner, ui)
        return "applied"
    ui.warn("Reverse proxy is in manual mode. Add these routes to your existing proxy:")
    for path in written:
        ui.info(str(path))
    describe_routes(instance, ui)
    return "manual"


def describe_routes(instance: Instance, ui: UI) -> None:
    admin, payment = hosts(instance)
    ports = instance.settings["ports"]
    https_port = int(instance.settings.get("proxy", {}).get("https_port", 443))
    ui.table(
        [
            ("Public HTTPS name", "Path", "Forward to"),
            (f"{admin}:{https_port}", "/webhooks/sms/*", f"http://127.0.0.1:{ports['api']}"),
            (f"{admin}:{https_port}", "/ (everything else)", f"http://127.0.0.1:{ports['admin']}"),
            (f"{payment}:{https_port}", "/", f"http://127.0.0.1:{ports['payment']}"),
        ]
    )
    ui.info("Never publish 127.0.0.1 ports directly; keep the API private except /webhooks/sms/.")


def remove(instance: Instance, runner: Runner, ui: UI, *, dry_run: bool = False) -> list[str]:
    """Remove only this instance's proxy file (and the shared import line if it is unused)."""
    actions: list[str] = []
    recorded = instance.owned.get("proxy_file")
    if not recorded:
        return actions
    path = Path(recorded)
    if not _owned_file(path, instance):
        if path.exists():
            actions.append(f"SKIP {path}: ownership marker missing; review it manually")
        return actions
    is_caddy = path.suffix == ".caddy"
    actions.append(f"remove {path}")
    caddyfile = CADDY_DIR / "Caddyfile"
    remove_import = False
    if is_caddy and instance.owned.get("caddy_import_added"):
        others = [p for p in path.parent.glob("*.caddy") if p != path]
        if not others:
            remove_import = True
            actions.append(f"remove the FlexVPN import line from {caddyfile}")
    actions.append("validate and reload " + ("Caddy" if is_caddy else "Nginx"))
    if dry_run:
        return actions
    content = path.read_text(encoding="utf-8")
    path.unlink()
    original_caddyfile = caddyfile.read_text(encoding="utf-8") if remove_import else ""
    if remove_import:
        import_line = f"import {path.parent}/*.caddy"
        lines = [line for line in original_caddyfile.splitlines() if line not in (IMPORT_MARKER, import_line)]
        _rewrite_preserving(caddyfile, "\n".join(lines).rstrip("\n") + "\n")
    validate = (
        ["caddy", "validate", "--config", str(caddyfile), "--adapter", "caddyfile"] if is_caddy else ["nginx", "-t"]
    )
    try:
        runner.run(validate, timeout=120)
    except CommandError as error:
        write_text_private(path, content, 0o644)
        if remove_import:
            _rewrite_preserving(caddyfile, original_caddyfile)
        raise ProxyError(
            "Proxy validation failed after removal; the file was restored. " + _first_error(error.output)
        ) from None
    reload_warning = ""
    try:
        if is_caddy:
            _reload(runner, "caddy", ["caddy", "reload", "--config", str(caddyfile), "--adapter", "caddyfile"])
        else:
            _reload(runner, "nginx", ["nginx", "-s", "reload"])
    except ProxyError:
        reload_warning = "caddy" if is_caddy else "nginx"
    if remove_import:
        try:
            path.parent.rmdir()
        except OSError:
            pass
        instance.owned["caddy_import_added"] = False
    instance.owned.pop("proxy_file", None)
    instance.save()
    if reload_warning:
        ui.warn(
            f"Removed this instance's proxy file, but {reload_warning} is not running; reload it when you start it."
        )
    else:
        ui.ok("Removed this instance's reverse-proxy file and reloaded the proxy.")
    return actions


def _first_error(output: str) -> str:
    for line in output.splitlines():
        if "error" in line.lower() or "emerg" in line.lower():
            return line.strip()[:300]
    return (output.strip().splitlines() or [""])[-1][:300]
