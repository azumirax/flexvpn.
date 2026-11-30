"""Bounded cleanup after a healthy update (Issue #102): old safety backups and old images.

Runs only after `flexvpn update` finished and the new version passed its health check, so the
rollback point of this update always exists while it could still be needed.

- Server backups: the 3 newest `pre-update` and the 3 newest `pre-restore` snapshots of this
  instance stay. Manual and imported snapshots are never removed automatically (`flexvpn backup
  prune` is the manual tool for those), and neither is any snapshot an unfinished or failed
  operation refers to in the instance history (migration, recovery, rollback). The application's
  own scheduled backups (Flex OS) keep their separate policy.
- Images: only images labelled with this instance's id; the current version's and the previous
  healthy version's tags always stay, so a rollback can start the previous version without a
  rebuild. Never a global prune, never another project's image; an image still used by a
  container is refused by Docker and left in place.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from flexvpn_ops import backup
from flexvpn_ops.manifest import Instance

KEEP = {"pre-update": 3, "pre-restore": 3}
# History results that mean the operation completed and needs no recovery snapshot any more.
FINISHED = {"completed", "aborted-build", "aborted-backup"}


@dataclass
class Plan:
    backups: list[backup.Snapshot] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    kept_tags: set[str] = field(default_factory=set)


def protected_backups(instance: Instance) -> set[str]:
    """Snapshots an unfinished or failed operation of this instance still refers to."""
    protected = set()
    for entry in instance.data.get("history", []):
        if entry.get("result") in FINISHED:
            continue
        for name, value in entry.items():
            if name.endswith("backup") and value:  # backup, pre_restore_backup, ...
                protected.add(str(value))
    return protected


def plan(instance: Instance, runner: Any, *, previous_commit: str | None) -> Plan:
    result = Plan()
    protected = protected_backups(instance)
    own = [s for s in backup.snapshots(instance) if s.meta.get("instance_id") == instance.instance_id]
    for kind, keep in KEEP.items():
        ordered = sorted((s for s in own if s.kind == kind), key=lambda s: (s.created_at, s.id))
        result.backups += [s for s in ordered[:-keep] if s.id not in protected]
    result.kept_tags = {instance.image_tag}
    last_good = instance.data.get("last_known_good", {}).get("commit")
    for commit in (previous_commit, last_good):
        if commit:
            result.kept_tags.add(str(commit)[:12])
    listed = runner.run(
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
    for image in listed.stdout.split() if listed.returncode == 0 else []:
        tag = image.rsplit(":", 1)[-1]
        if tag not in result.kept_tags:
            result.images.append(image)
    return result


def after_update(instance: Instance, runner: Any, ui: Any, *, previous_commit: str | None) -> Plan:
    """Remove what `plan` selected; every step is best effort and logged."""
    selected = plan(instance, runner, previous_commit=previous_commit)
    for snapshot in selected.backups:
        try:
            backup._remove_snapshot(instance, snapshot)
            ui.info(f"Removed old {snapshot.kind} backup {snapshot.id}.")
        except (backup.BackupError, OSError) as error:
            ui.warn(f"Backup {snapshot.id} kept: {error}")
    if selected.images:
        runner.run(["docker", "image", "rm", *selected.images], check=False, timeout=300)
        ui.info("Removed old images of this instance: " + ", ".join(selected.images))
    instance.add_history(
        "cleanup",
        "completed",
        backups=[s.id for s in selected.backups],
        images=selected.images,
        kept_tags=sorted(selected.kept_tags),
    )
    instance.save()
    return selected
