"""Scoped reverse-proxy integration. Shared configuration is never replaced.

Caddy: one site file per instance under /etc/caddy/flexvpn.d/ plus one marked `import` line
appended to the main Caddyfile (only if absent). Nginx: one server-block file per instance in
/etc/nginx/conf.d/. Every change is validated before a reload and rolled back on failure.
"""

from __future__ import annotations

import os
import shutil
import socket
import time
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
    instance.proxy_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup = instance.proxy_dir / f"Caddyfile.before-{time.strftime('%Y%m%d%H%M%S')}"
    shutil.copy2(caddyfile, backup)
    os.chmod(backup, 0o600)
    original = caddyfile.read_text(encoding="utf-8")
    previous_snippet = snippet.read_text(encoding="utf-8") if snippet.exists() else None
    snippet.parent.mkdir(mode=0o755, exist_ok=True)
    write_text_private(snippet, render_caddy(instance), 0o644)
    import_line = f"import {snippet.parent}/*.caddy"
    added_import = False
    if import_line not in original.splitlines():
        separator = "" if original.endswith("\n") or not original else "\n"
        write_text_private(caddyfile, f"{original}{separator}\n{IMPORT_MARKER}\n{import_line}\n", 0o644)
        added_import = True
    try:
        runner.run(["caddy", "validate", "--config", str(caddyfile), "--adapter", "caddyfile"], timeout=120)
    except CommandError as error:
        if added_import:
            write_text_private(caddyfile, original, 0o644)
        if previous_snippet is None:
            snippet.unlink(missing_ok=True)
        else:
            write_text_private(snippet, previous_snippet, 0o644)
        raise ProxyError(
            "Caddy rejected the combined configuration; all FlexVPN changes were rolled back. "
            + _first_error(error.output)
        ) from None
    if added_import:
        instance.owned["caddy_import_added"] = True
    instance.owned["proxy_file"] = str(snippet)
    instance.save()
    _reload(runner, "caddy", ["caddy", "reload", "--config", str(caddyfile), "--adapter", "caddyfile"])
    ui.ok(f"Caddy site file {snippet} validated and Caddy reloaded.")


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
        write_text_private(caddyfile, "\n".join(lines).rstrip("\n") + "\n", 0o644)
    validate = (
        ["caddy", "validate", "--config", str(caddyfile), "--adapter", "caddyfile"] if is_caddy else ["nginx", "-t"]
    )
    try:
        runner.run(validate, timeout=120)
    except CommandError as error:
        write_text_private(path, content, 0o644)
        if remove_import:
            write_text_private(caddyfile, original_caddyfile, 0o644)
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
