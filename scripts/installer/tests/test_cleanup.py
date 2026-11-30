"""Issue #102: after a healthy update only old safety copies of this instance are removed."""

import json
from types import SimpleNamespace

from flexvpn_ops import cleanup


def snapshot(instance, number: int, kind: str, instance_id: str | None = None) -> str:
    name = f"202611{number:02d}T000000Z-{kind}"
    path = instance.backup_dir / name
    path.mkdir(parents=True)
    meta = {"kind": kind, "created_at": f"2026-11-{number:02d}T00:00:00Z"}
    meta["instance_id"] = instance_id or instance.instance_id
    (path / "metadata.json").write_text(json.dumps(meta))
    return name


class Docker:
    def __init__(self, images: list[str]) -> None:
        self.images, self.calls = images, []

    def run(self, args, **_):
        self.calls.append(args)
        if args[:3] == ["docker", "image", "ls"]:
            assert "label=io.flexvpn.instance-id=11111111-2222-3333-4444-555555555555" in args
            return SimpleNamespace(returncode=0, stdout="\n".join(self.images))
        return SimpleNamespace(returncode=0, stdout="")


def test_keeps_three_of_each_safety_kind_manual_imported_and_failed_operations(instance) -> None:
    monkey_ids = {}
    for number in range(1, 6):
        monkey_ids[f"u{number}"] = snapshot(instance, number, "pre-update")
    for number in range(6, 11):
        monkey_ids[f"r{number}"] = snapshot(instance, number, "pre-restore")
    manual = [snapshot(instance, n, "manual") for n in (11, 12, 13, 14)]
    imported = snapshot(instance, 15, "imported")
    foreign = snapshot(instance, 16, "pre-update", instance_id="someone-else")
    # one more finished update whose backup is old: removable like any other
    # an update that ended unhealthy still needs its pre-update backup for recovery
    instance.add_history("update", "unhealthy", backup=monkey_ids["u1"])
    plan = cleanup.plan(instance, Docker([]), previous_commit=None)
    removed = {s.id for s in plan.backups}
    assert removed == {monkey_ids["u2"], monkey_ids["r6"], monkey_ids["r7"]}
    assert not removed & {*manual, imported, foreign}


def test_images_of_the_current_and_previous_version_stay(instance) -> None:
    current, previous = instance.image_tag, "b" * 12
    docker = Docker(
        [
            f"flexvpn-demo-backend:{current}",
            f"flexvpn-demo-web:{current}",
            f"flexvpn-demo-backend:{previous}",
            "flexvpn-demo-backend:cccccccccccc",
            "flexvpn-demo-web:cccccccccccc",
        ]
    )
    plan = cleanup.plan(instance, docker, previous_commit="b" * 40)
    assert plan.images == ["flexvpn-demo-backend:cccccccccccc", "flexvpn-demo-web:cccccccccccc"]
    assert plan.kept_tags == {current, previous}
    ui = SimpleNamespace(info=lambda text: None, warn=lambda text: None)
    instance.state_dir.mkdir(parents=True, exist_ok=True)
    cleanup.after_update(instance, docker, ui, previous_commit="b" * 40)
    removals = [call for call in docker.calls if call[:3] == ["docker", "image", "rm"]]
    assert removals == [["docker", "image", "rm", *plan.images]]
    assert all("prune" not in call for call in docker.calls)  # never a global prune
    assert instance.data["history"][-1]["action"] == "cleanup"
