"""Operator-initiated update from the official GitHub repository (fast-forward only)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from flexvpn_ops import OFFICIAL_REPOSITORY, backup, cleanup, health, install, manifest, proxy, system
from flexvpn_ops.docker import Compose
from flexvpn_ops.manifest import Instance
from flexvpn_ops.system import CommandError, Runner
from flexvpn_ops.ui import UI

RELEASE_TAG = re.compile(r"^v\d+\.\d+\.\d+$")
INFRA_PATHS = ("compose.yaml", "backend/Dockerfile", "apps/Dockerfile", "scripts/installer")
MIN_FREE_BYTES = 4 * 1024**3
ACTIVITY_SQL = {
    "open payment windows": "SELECT count(*) FROM payment_attempts WHERE status IN ('awaiting_evidence','evidence_submitted')",
    "undecided payment reviews": "SELECT count(*) FROM payment_reviews WHERE decision IS NULL",
    "pending wallet top-ups": "SELECT count(*) FROM wallet_topups WHERE status = 'pending'",
    "running provider operations": "SELECT count(*) FROM provider_operations WHERE status IN ('pending','running','uncertain')",
    # Queued outbox work: Telegram notices and background jobs (not only notifications).
    "queued notifications and background jobs": "SELECT count(*) FROM outbox_events WHERE status IN ('pending','processing')",
}


class UpdateError(RuntimeError):
    pass


@dataclass
class Target:
    commit: str
    label: str
    channel: str


@dataclass
class UpdatePlan:
    current: str
    target: Target | None
    message: str
    commits: list[str] = field(default_factory=list)
    migrations: list[str] = field(default_factory=list)
    infra: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _git(instance: Instance) -> list[str]:
    return ["git", "--no-optional-locks", "-c", f"safe.directory={instance.app_dir}", "-C", str(instance.app_dir)]


def fetch(instance: Instance, runner: Runner) -> None:
    git = _git(instance)
    origin = runner.run([*git, "remote", "get-url", "origin"]).stdout.strip()
    expected = instance.data.get("source", {}).get("repository", OFFICIAL_REPOSITORY)
    if origin != expected or origin != OFFICIAL_REPOSITORY:
        raise UpdateError(
            f"The checkout's origin is {origin}, not the official repository {OFFICIAL_REPOSITORY}; "
            "refusing to update from an unverified source."
        )
    result = runner.run(
        [*git, "fetch", "--prune", "--tags", "--force", "origin", "+refs/heads/main:refs/remotes/origin/main"],
        env={"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/true"},
        check=False,
        timeout=600,
    )
    if result.returncode != 0:
        raise UpdateError(
            "Could not reach the GitHub repository (network, or the repository is private and "
            "needs credentials). Nothing was changed."
        )


def _is_ancestor(instance: Instance, runner: Runner, older: str, newer: str) -> bool:
    return runner.run([*_git(instance), "merge-base", "--is-ancestor", older, newer], check=False).returncode == 0


def _rev(instance: Instance, runner: Runner, ref: str) -> str | None:
    result = runner.run([*_git(instance), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], check=False)
    return result.stdout.strip() or None


def resolve_target(instance: Instance, runner: Runner, channel: str, ref: str | None) -> tuple[Target | None, str]:
    current = instance.commit
    main = _rev(instance, runner, "refs/remotes/origin/main")
    if ref:
        commit = _rev(instance, runner, ref)
        if commit is None:
            return None, f"'{ref}' was not found in the official repository."
        is_release = RELEASE_TAG.fullmatch(ref) is not None and _rev(instance, runner, f"refs/tags/{ref}") == commit
        if not is_release and not (main and _is_ancestor(instance, runner, commit, main)):
            return None, f"'{ref}' is neither a release tag nor part of the official main branch."
        target = Target(commit, ref, "release" if is_release else "main")
    elif channel == "main":
        if not main:
            return None, "origin/main is not available."
        target = Target(main, "main (development branch, not a stable release)", "main")
    else:
        tags = runner.run([*_git(instance), "tag", "--list", "v*", "--sort=-v:refname"]).stdout.split()
        releases = [tag for tag in tags if RELEASE_TAG.fullmatch(tag)]
        if not releases:
            return None, (
                "No stable release has been published on GitHub yet. To follow the development "
                "branch instead, use `--channel main` (not a stable release)."
            )
        latest = releases[0]
        commit = _rev(instance, runner, f"refs/tags/{latest}") or ""
        target = Target(commit, latest, "release")
    if target.commit == current:
        return None, f"Already up to date ({target.label})."
    if not _is_ancestor(instance, runner, current, target.commit):
        return None, (
            f"{target.label} is not a newer version of the installed code (downgrades and rewritten "
            "history are refused)."
        )
    return target, ""


def build_plan(instance: Instance, runner: Runner, channel: str, ref: str | None) -> UpdatePlan:
    fetch(instance, runner)
    target, message = resolve_target(instance, runner, channel, ref)
    plan = UpdatePlan(instance.commit, target, message)
    if target is None:
        return plan
    git = _git(instance)
    span = f"{instance.commit}..{target.commit}"
    plan.commits = runner.run([*git, "log", "--oneline", "--no-decorate", "-n", "40", span]).stdout.splitlines()
    changed = runner.run([*git, "diff", "--name-status", span]).stdout.splitlines()
    for line in changed:
        status, _, path = line.partition("\t")
        if path.startswith("backend/src/flexvpn/migrations/versions/") and path.endswith(".py"):
            plan.migrations.append(f"{status} {Path(path).stem}")
        if path.startswith(INFRA_PATHS):
            plan.infra.append(path)
    notes = runner.run([*git, "diff", "--unified=0", span, "--", "CHANGELOG.md"], check=False).stdout
    plan.notes = [line[1:] for line in notes.splitlines() if line.startswith("+") and not line.startswith("+++")][:60]
    return plan


def show_plan(ui: UI, instance: Instance, plan: UpdatePlan) -> None:
    ui.section("Version")
    ui.table(
        [
            ("Installed", f"{instance.data.get('source', {}).get('describe', '')} ({plan.current[:12]})"),
            ("Available", f"{plan.target.label} ({plan.target.commit[:12]})" if plan.target else plan.message),
        ]
    )
    if not plan.target:
        return
    if plan.target.channel == "main":
        ui.warn("You selected the development branch. It is not a stable release and may contain unfinished work.")
    ui.section(f"Changes ({len(plan.commits)} commits)")
    for line in plan.commits[:25]:
        ui.info(line)
    if len(plan.commits) > 25:
        ui.info(f"... and {len(plan.commits) - 25} more")
    ui.section("Release notes")
    for line in plan.notes or ["(no CHANGELOG.md entries in this range)"]:
        ui.info(line)
    ui.section("Compatibility")
    if plan.migrations:
        ui.warn("Database migrations will run: " + ", ".join(plan.migrations))
        ui.info("Migrations may be irreversible. The older version cannot run on the newer schema.")
    else:
        ui.info("No database migrations.")
    if plan.infra:
        ui.info("Deployment files changed: " + ", ".join(sorted(set(plan.infra))[:8]))
    ui.section("Steps that `flexvpn update` performs")
    for number, step in enumerate(
        [
            "Check health, free space and payment/review activity",
            "Put the customer bot in maintenance mode (unless it already is)",
            "Check out the target and build new images (the old version keeps running)",
            "Stop only this instance's API, worker, provider executor, web apps and bot",
            "Create and verify a full pre-update backup",
            "Apply database migrations",
            "Start the new version and wait for health checks",
            "Reopen the bot to customers only if everything is healthy",
        ],
        start=1,
    ):
        ui.info(f"{number}. {step}")


def activity(compose: Compose) -> dict[str, str]:
    return {label: compose.db_scalar(sql) or "unknown" for label, sql in ACTIVITY_SQL.items()}


def _maintenance_state(compose: Compose) -> str:
    """`maintenance`, `enabled` or `unknown`. Read through the one-off migrate container (like
    set_bot_availability), so a stopped or failing API never hides the owner's maintenance."""
    result = compose.run(
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "migrate",
        "python",
        "-m",
        "flexvpn.bot_content",
        "status",
        check=False,
        timeout=180,
    )
    state = result.stdout.strip().splitlines()[-1:] if result.returncode == 0 else []
    return state[0] if state and state[0] in ("maintenance", "enabled") else "unknown"


def _switch_code(instance: Instance, runner: Runner, commit: str, describe: str) -> None:
    runner.run([*_git(instance), "checkout", "--quiet", "--detach", commit])
    instance.data.setdefault("source", {}).update(commit=commit, describe=describe)
    install.write_override(instance)
    instance.save()


def apply(
    instance: Instance,
    compose: Compose,
    runner: Runner,
    ui: UI,
    plan: UpdatePlan,
    *,
    confirmed: bool,
) -> int:
    assert plan.target is not None
    target = plan.target
    ui.section("Pre-update checks")
    current_health = health.collect(instance, compose, public=False)
    if not current_health.core_ok:
        ui.warn("The current installation is not fully healthy:")
        for probe in current_health.probes:
            if not probe.ok:
                ui.info(f"{probe.name}: {probe.detail}")
    free, _ = system.disk_free(Path("/var/lib/docker"))
    backup_free, _ = system.disk_free(instance.backup_dir)
    if free < MIN_FREE_BYTES or backup_free < MIN_FREE_BYTES // 4:
        raise UpdateError("Not enough free disk space (4 GB for images, 1 GB for the backup).")
    busy = activity(compose)
    for label, count in busy.items():
        ui.info(f"{label}: {count}")
    open_work = any(count not in ("0", "unknown") for count in busy.values())
    if open_work:
        ui.warn(
            "Customers may be paying right now or reviews are pending. Payments that arrive while "
            "the API is stopped are not lost (receipts stay in the bot/Mini App), but SMS webhooks "
            "sent during the stop must be redelivered from the SMS gateway app afterwards."
        )
    if not confirmed:
        if not ui.confirm("Proceed with the update now?", default=False):
            ui.warn("Update cancelled. Nothing was changed.")
            return 1
    old_commit = instance.commit
    old_describe = instance.data.get("source", {}).get("describe", old_commit[:12])
    started = manifest.now()
    maintenance_before = _maintenance_state(compose)
    we_closed = False
    if maintenance_before != "maintenance":
        closed = install.set_bot_availability(compose, open_to_customers=False)
        # Reopen afterwards only a bot that was known to be open: an unknown earlier state may be
        # the owner's maintenance (e.g. after a restore) and stays closed.
        we_closed = closed and maintenance_before == "enabled"
        if not closed:
            ui.info("Could not switch maintenance mode (older version); continuing.")
        elif we_closed:
            ui.info("Customer bot switched to maintenance mode.")
        else:
            ui.warn(
                "Customer bot switched to maintenance mode. Its earlier state could not be read, so "
                "it stays in maintenance after the update; reopen it yourself when ready."
            )

    def reopen() -> None:
        if we_closed:
            install.set_bot_availability(compose, open_to_customers=True)

    ui.section("Build")
    try:
        _switch_code(instance, runner, target.commit, target.label)
        install.build_images(instance, compose, runner, ui)
        compose.run("config", "--quiet", timeout=120)
    except BaseException as error:  # also Ctrl+C or a lost SSH session during the long build
        ui.fail(f"Build failed: {error}" if isinstance(error, Exception) else "Update interrupted.")
        _switch_code(instance, runner, old_commit, old_describe)
        reopen()
        instance.add_history("update", "aborted-build", source=old_commit, target=target.commit)
        instance.save()
        if not isinstance(error, Exception):
            raise
        ui.ok("The previous version is still running; nothing else was changed.")
        return 1

    ui.section("Stop and back up")
    stopped_at = manifest.now()
    running = compose.running() or [name for name in compose.writers() if name != "bot"]
    try:
        compose.run("stop", *compose.writers(), timeout=300)
    except (CommandError, OSError) as error:
        ui.fail(f"Stopping the services failed: {error}")
        _switch_code(instance, runner, old_commit, old_describe)
        compose.start(running, check=False)
        reopen()
        instance.add_history("update", "aborted-stop", source=old_commit, target=target.commit)
        instance.save()
        ui.ok("The previous version was restarted; nothing was migrated.")
        return 1
    try:
        snapshot = backup.create(
            instance,
            compose,
            runner,
            ui,
            kind="pre-update",
            writers_stopped=True,
            source={"commit": old_commit, "describe": old_describe},  # version A, not the target
        )
    except backup.BackupError as error:
        ui.fail(str(error))
        _switch_code(instance, runner, old_commit, old_describe)
        compose.start(running, check=False)
        reopen()
        instance.add_history("update", "aborted-backup", source=old_commit, target=target.commit)
        instance.save()
        ui.ok("The previous version was restarted; nothing was migrated.")
        return 1

    ui.section("Migrate")
    old_revision = compose.alembic_revision()
    migration = compose.run("run", "--rm", "migrate", check=False, timeout=3600)
    if migration.returncode != 0:
        revision = compose.alembic_revision()
        if revision == old_revision:
            ui.fail("The migration failed and PostgreSQL rolled it back; the schema is unchanged.")
            _switch_code(instance, runner, old_commit, old_describe)
            compose.start(running, check=False)
            reopen()
            instance.add_history(
                "update", "rolled-back-migration", source=old_commit, target=target.commit, backup=snapshot.id
            )
            instance.save()
            ui.ok(f"Version {old_describe} was restarted. Report the failure; the log is {instance.log_path}.")
            return 1
        instance.data["status"] = "degraded"
        instance.add_history(
            "update",
            "failed-partial-migration",
            source=old_commit,
            target=target.commit,
            backup=snapshot.id,
            revision=revision,
        )
        instance.save()
        ui.fail(
            f"The migration stopped at revision {revision}. The old version must not run on this "
            "schema and services stay stopped. Prefer a forward fix (a newer release); restoring "
            f"`{snapshot.id}` with `sudo flexvpn restore {snapshot.id}` loses nothing because no "
            "customer activity happened since that backup."
        )
        return 2

    ui.section("Start")
    running = compose.with_companions(running)
    compose.start(running, check=False)
    result = health.wait_ready(instance, compose)
    bot_ok, bot_detail = (
        health.wait_bot(compose) if "bot" in running else (True, "not running (left stopped as before)")
    )
    resumed_at = manifest.now()
    if not result.core_ok:
        instance.data["status"] = "degraded"
        instance.add_history("update", "unhealthy", source=old_commit, target=target.commit, backup=snapshot.id)
        instance.save()
        for probe in result.probes:
            ui.status_line(probe.label, probe.name, probe.detail)
        ui.fail(
            "The new version is not healthy. The customer bot stays in maintenance mode. The schema "
            "was migrated, so the old version must not be started. Inspect `sudo flexvpn logs` and "
            "prefer a forward fix."
        )
        return 2
    reopen()
    instance.data["status"] = "installed"
    instance.data.setdefault("source", {})["channel"] = target.channel
    instance.data["last_known_good"] = {"commit": target.commit, "at": resumed_at}
    instance.add_history(
        "update",
        "completed",
        source=old_commit,
        target=target.commit,
        backup=snapshot.id,
        started=started,
        writers_stopped_at=stopped_at,
        resumed_at=resumed_at,
    )
    instance.save()
    try:
        install.install_manager(instance.app_dir, runner, ui)
    except (install.InstallError, OSError) as error:
        ui.warn(f"Manager command not refreshed: {error}")
    instance.data["ops_version"] = install.manager_version()
    instance.save()
    try:
        proxy.ensure_access(instance, runner, ui)
    except (proxy.ProxyError, CommandError, OSError) as error:
        ui.warn(f"Reverse proxy: {error} Run `sudo flexvpn repair`.")
    install._watch_timer(instance, runner, ui)
    # Issue #102: only now (healthy, rollback point kept) are older safety copies removed.
    try:
        cleanup.after_update(instance, runner, ui, previous_commit=old_commit)
    except (CommandError, OSError, ValueError) as error:
        ui.warn(f"Old backups and images were not cleaned up: {error}")
    ui.ok(f"Updated to {target.label} ({target.commit[:12]}).")
    if not bot_ok:
        ui.warn(f"Bot: {bot_detail}")
    ui.warn(
        f"SMS webhooks sent between {stopped_at} and {resumed_at} (UTC) were not received. Open "
        "the SMS gateway app and resend failed or pending messages; receipts submitted in the "
        "Mini App are unaffected."
    )
    return 0
