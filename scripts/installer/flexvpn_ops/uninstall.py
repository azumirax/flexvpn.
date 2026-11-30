"""Removal of one instance: application only (default) or a guarded full purge."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from flexvpn_ops import backup, config, manifest, proxy
from flexvpn_ops.manifest import Instance
from flexvpn_ops.system import CommandError, Runner
from flexvpn_ops.ui import UI

BASE_CHILDREN = ("app", "proxy", "instance.env", "compose.instance.yaml")


@dataclass
class Item:
    description: str
    action: Callable[[], None] | None  # None = informational / skipped


def _label_filter(instance: Instance) -> str:
    return f"label=io.flexvpn.instance-id={instance.instance_id}"


def _ids(runner: Runner, kind: str, instance: Instance, fmt: str) -> list[str]:
    command = {
        "container": ["docker", "ps", "-a"],
        "volume": ["docker", "volume", "ls"],
        "network": ["docker", "network", "ls"],
        "image": ["docker", "image", "ls"],
    }[kind]
    result = runner.run([*command, "--filter", _label_filter(instance), "--format", fmt], check=False)
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _foreign_project_containers(runner: Runner, instance: Instance) -> list[str]:
    result = runner.run(
        [
            "docker",
            "ps",
            "-a",
            "--filter",
            f"label=com.docker.compose.project={instance.project}",
            "--format",
            "{{.Names}}",
        ],
        check=False,
    )
    project = {line.strip() for line in result.stdout.splitlines() if line.strip()}
    owned = set(_ids(runner, "container", instance, "{{.Names}}"))
    return sorted(project - owned)


def _safe_dir(path: Path, instance: Instance) -> bool:
    text = str(path)
    return (
        path.is_absolute()
        and not path.is_symlink()
        and path.is_dir()
        and path.resolve() == path
        and text not in config.FORBIDDEN_BASE_DIRS
        and len(path.parts) >= 3
    )


def plan(
    instance: Instance, runner: Runner, ui: UI, *, purge: bool, include_backups: bool
) -> tuple[list[Item], list[str]]:
    items: list[Item] = []
    remaining: list[str] = []

    def docker_rm(*args: str, check: bool = True) -> Callable[[], None]:
        def action() -> None:
            runner.run(["docker", *args], check=check, timeout=600)

        return action

    containers = _ids(runner, "container", instance, "{{.Names}}")
    foreign = _foreign_project_containers(runner, instance)
    if foreign:
        items.append(
            Item(
                f"SKIP containers without this instance's ownership label: {', '.join(foreign)} (review manually)", None
            )
        )
    if containers:

        def remove_containers() -> None:
            ids = _ids(runner, "container", instance, "{{.ID}}")
            if ids:
                runner.run(["docker", "stop", "--time", "30", *ids], check=False, timeout=600)
                runner.run(["docker", "rm", *ids], timeout=300)

        items.append(Item("stop and remove containers: " + ", ".join(sorted(containers)), remove_containers))
    networks = _ids(runner, "network", instance, "{{.Name}}")
    if networks:
        items.append(
            Item("remove networks: " + ", ".join(networks), docker_rm("network", "rm", *networks, check=False))
        )
    images = _ids(runner, "image", instance, "{{.Repository}}:{{.Tag}}")
    if images:
        items.append(
            Item(
                "remove this instance's built images: " + ", ".join(images),
                docker_rm("image", "rm", *images, check=False),
            )
        )
    from flexvpn_ops import watch

    service_unit, timer_unit = watch.unit_names(instance)
    ours = [path for path in (timer_unit, service_unit) if path.exists() and watch.owned(path)]
    if ours:
        items.append(
            Item(
                "remove the health alert timer: " + ", ".join(str(p) for p in ours),
                lambda: watch.remove_timer(instance, runner),
            )
        )
    proxy_lines = proxy.remove(instance, runner, ui, dry_run=True)
    for line in proxy_lines:
        if line.startswith("SKIP"):
            items.append(Item(line, None))
    removals = [line for line in proxy_lines if line.startswith("remove ")]
    if removals:

        def remove_proxy() -> None:
            proxy.remove(instance, runner, ui)

        items.append(Item("; ".join(removals) + " (validated, then the proxy is reloaded)", remove_proxy))
    volumes = [v for v in _ids(runner, "volume", instance, "{{.Name}}") if v.startswith(instance.project + "_")]
    if purge:
        if volumes:
            items.append(
                Item(
                    "DELETE data volumes (database, Redis, configuration, receipts, app backups): "
                    + ", ".join(volumes),
                    docker_rm("volume", "rm", *volumes),
                )
            )
        base = instance.base_dir
        if _safe_dir(base, instance):

            def remove_base() -> None:
                for child in BASE_CHILDREN:
                    path = base / child
                    if path.is_symlink() or path.is_file():
                        path.unlink()
                    elif path.is_dir():
                        shutil.rmtree(path)
                manifest.unregister(instance.name)
                state = base / "state"
                if state.is_dir() and not state.is_symlink():
                    shutil.rmtree(state)
                try:
                    base.rmdir()
                except OSError:
                    ui.warn(f"{base} still contains files that FlexVPN did not create; they were left in place.")

            items.append(
                Item(
                    f"DELETE {base} (code, private settings, manifest, logs) and the instance registration", remove_base
                )
            )
        else:
            items.append(Item(f"SKIP {base}: not a plain directory owned by this instance (review manually)", None))
        snapshots = backup.snapshots(instance)
        if include_backups and snapshots:

            def remove_backups() -> None:
                for snapshot in snapshots:
                    backup._remove_snapshot(instance, snapshot)
                try:
                    instance.backup_dir.rmdir()
                except OSError:
                    ui.warn(f"{instance.backup_dir} contains other files; they were left in place.")

            items.append(Item(f"DELETE {len(snapshots)} server backups in {instance.backup_dir}", remove_backups))
        elif snapshots:
            remaining.append(f"{len(snapshots)} server backups in {instance.backup_dir} (kept)")
        others = [name for name in manifest.registered() if name != instance.name]
        if not others and instance.owned.get("manager"):

            def remove_manager() -> None:
                wrapper = manifest.MANAGER_BIN
                if (
                    wrapper.is_file()
                    and not wrapper.is_symlink()
                    and manifest.OWNED_MARKER in wrapper.read_text(errors="replace")
                ):
                    wrapper.unlink()
                lib = manifest.MANAGER_LIB
                if lib.is_dir() and not lib.is_symlink() and (lib / "flexvpn_ops").is_dir():
                    shutil.rmtree(lib)

            items.append(
                Item(
                    f"remove the `flexvpn` command ({manifest.MANAGER_BIN}, {manifest.MANAGER_LIB}); no other instance uses it",
                    remove_manager,
                )
            )
        elif others:
            remaining.append(f"the `flexvpn` command (still used by: {', '.join(others)})")
    else:
        remaining += [
            "data volumes: " + (", ".join(volumes) or "none"),
            f"private settings and code: {instance.base_dir}",
            f"server backups: {instance.backup_dir}",
            "the `flexvpn` command (to reinstall: `sudo flexvpn repair`; to delete data: `sudo flexvpn uninstall --purge`)",
        ]
    packages = instance.owned.get("packages", [])
    if packages:
        remaining.append(
            "software installed for FlexVPN (shared; never removed automatically): "
            + ", ".join(packages)
            + ". Remove it yourself only if nothing else uses it."
        )
    remaining.append("anything published on GitHub or sent to Telegram is not affected by a server uninstall")
    return items, remaining


def show(ui: UI, items: list[Item], remaining: list[str], *, purge: bool) -> None:
    ui.section("Will be removed" if items else "Nothing to remove")
    for item in items:
        prefix = "  - " if item.action else "  ! "
        ui.write(prefix + item.description)
    ui.section("Will remain")
    for line in remaining:
        ui.write("  - " + line)
    ui.write("  - Docker, Git, Caddy/Nginx, other Compose projects, VPN panels, firewall and SSH: untouched")
    if purge:
        ui.write("")
        ui.fail("A purge permanently deletes customers, orders, payments, wallet history, receipts and")
        ui.fail("audit records of this instance. It cannot be undone without a backup kept elsewhere.")


def execute(instance: Instance, ui: UI, items: list[Item], *, purge: bool) -> int:
    failures = 0
    for item in items:
        if item.action is None:
            continue
        try:
            item.action()
            ui.ok(item.description)
        except (CommandError, OSError, proxy.ProxyError, backup.BackupError) as error:
            failures += 1
            ui.fail(f"{item.description}: {error}")
    if not purge:
        instance.data["status"] = "app-removed"
        instance.owned["images"] = []
        instance.add_history("uninstall", "application removed" if not failures else "partial")
        instance.save()
    if failures:
        ui.warn("Some steps failed. Rerun the same command; completed steps are skipped.")
        return 1
    ui.ok("Purge complete." if purge else "Application removed; all data was preserved.")
    return 0
