"""P5: the `ops` provider executor in generated configuration, health, update and repair."""

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import REPO
from flexvpn_ops import config, docker, health, install, update
from flexvpn_ops.docker import Compose
from flexvpn_ops.update import Target, UpdatePlan

OLD_COMPOSE = "services:\n  db:\n    image: x\n  worker:\n    image: x\n  api:\n    image: x\n"


def release(instance, *, with_ops: bool) -> None:
    instance.app_dir.mkdir(parents=True, exist_ok=True)
    source = (REPO / "compose.yaml").read_text() if with_ops else OLD_COMPOSE
    (instance.app_dir / "compose.yaml").write_text(source)


def block(text: str, service: str) -> str:
    start = text.index(f"\n  {service}:\n")
    following = [text.find(f"\n  {name}:\n", start + 1) for name in ("bot", "admin", "payment")]
    return text[start : min(i for i in following if i > 0)]


def test_override_gives_ops_the_mutation_switch_and_keeps_it_off_the_worker(instance) -> None:
    release(instance, with_ops=True)
    values = {"FLEXVPN_DB_PASSWORD": "b" * 48, "PASARGUARD_E2_TEST_PANEL_ORIGIN": "https://p.example.test"}
    values["PASARGUARD_E2_TEST_API_KEY"] = "key-for-tests-only"
    text = config.render_override(instance, values)
    ops = block(text, "ops")
    assert 'FLEXVPN_PROVIDER_MUTATIONS_ENABLED: "${FLEXVPN_PROVIDER_MUTATIONS_ENABLED:-auto}"' in ops
    assert "PASARGUARD_E2_TEST_API_KEY" in ops and "restart: unless-stopped" in ops
    assert "flexvpn-demo-backend" in ops and "io.flexvpn.instance-id" in ops
    worker = text[text.index("\n  worker:\n") : text.index("\n  ops:\n")]
    assert "FLEXVPN_PROVIDER_MUTATIONS_ENABLED" not in worker
    assert "PASARGUARD_E2_TEST_API_KEY" in worker  # auto-renew availability reads only


def test_override_for_an_older_release_never_introduces_ops(instance) -> None:
    # An override-only service would run the image's default command (the API).
    release(instance, with_ops=False)
    text = config.render_override(instance, {"FLEXVPN_DB_PASSWORD": "b" * 48})
    assert "\n  ops:\n" not in text
    worker = text[text.index("\n  worker:\n") : text.index("\n  bot:\n")]
    assert "FLEXVPN_PROVIDER_MUTATIONS_ENABLED" in worker


def test_writers_health_and_companions_follow_the_checked_out_release(instance) -> None:
    compose = Compose(instance, SimpleNamespace())
    release(instance, with_ops=False)
    assert "ops" not in compose.writers()
    assert compose.with_companions(["api", "worker"]) == ["api", "worker"]
    release(instance, with_ops=True)
    assert compose.writers() == docker.WRITERS
    assert compose.with_companions(["api", "worker", "admin"]) == ["api", "worker", "ops", "admin"]
    assert compose.with_companions(["ops", "worker"]) == ["ops", "worker"]
    assert compose.with_companions(["api"]) == ["api"]


class FakeCompose(Compose):
    def __init__(self, instance, running):
        super().__init__(instance, SimpleNamespace())
        self.calls: list[tuple[str, ...]] = []
        self._running = running

    def run(self, *args, **kwargs):
        self.calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    def running(self, services=None):
        return list(self._running)

    def start(self, services, *, check=True):
        self.calls.append(("start", *services))

    def alembic_revision(self):
        return "head"


def test_first_update_to_the_ops_release_starts_ops_with_the_worker(instance, ui, monkeypatch) -> None:
    """The pre-update state never had `ops`; only previously running services were restarted."""
    release(instance, with_ops=False)
    compose = FakeCompose(instance, ["worker", "api", "admin", "payment", "bot"])

    def switch(inst, runner, commit, describe):
        release(inst, with_ops=commit == "b" * 40)

    healthy = health.Health()
    healthy.add("containers", True, "ok")
    monkeypatch.setattr(update, "_switch_code", switch)
    monkeypatch.setattr(update, "_maintenance_state", lambda c: "maintenance")
    monkeypatch.setattr(update, "activity", lambda c: {})
    monkeypatch.setattr(update.system, "disk_free", lambda path: (10 * 1024**4, 0))
    monkeypatch.setattr(update.health, "collect", lambda *a, **k: healthy)
    monkeypatch.setattr(update.health, "wait_ready", lambda *a, **k: healthy)
    monkeypatch.setattr(update.health, "wait_bot", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(install, "build_images", lambda *a, **k: None)
    monkeypatch.setattr(install, "install_manager", lambda *a, **k: None)
    monkeypatch.setattr(update.proxy, "ensure_access", lambda *a, **k: None)
    monkeypatch.setattr(update.backup, "create", lambda *a, **k: SimpleNamespace(id="pre"))
    monkeypatch.setattr(instance, "save", lambda: None)
    cleanups: list[object] = []  # Issue #102: old safety copies go only after a healthy update
    monkeypatch.setattr(update.cleanup, "after_update", lambda *a, **k: cleanups.append(k["previous_commit"]))
    plan = UpdatePlan("a" * 40, Target("b" * 40, "v9.9.9", "release"), "")
    assert update.apply(instance, compose, SimpleNamespace(), ui, plan, confirmed=True) == 0
    assert cleanups == ["a" * 40]
    stop = next(call for call in compose.calls if call[0] == "stop")
    assert "ops" in stop  # the target release defines it; stopping all writers is complete
    started = next(call for call in compose.calls if call[0] == "start")
    assert started[1:] == ("worker", "ops", "api", "admin", "payment", "bot")


def test_build_failure_restarts_only_the_previous_services(instance, ui, monkeypatch) -> None:
    release(instance, with_ops=False)
    compose = FakeCompose(instance, ["worker", "api"])

    def switch(inst, runner, commit, describe):
        release(inst, with_ops=commit == "b" * 40)

    def broken(*args, **kwargs):
        raise OSError("build failed")

    healthy = health.Health()
    monkeypatch.setattr(update, "_switch_code", switch)
    monkeypatch.setattr(update, "_maintenance_state", lambda c: "maintenance")
    monkeypatch.setattr(update, "activity", lambda c: {})
    monkeypatch.setattr(update.system, "disk_free", lambda path: (10 * 1024**4, 0))
    monkeypatch.setattr(update.health, "collect", lambda *a, **k: healthy)
    monkeypatch.setattr(install, "build_images", broken)
    monkeypatch.setattr(instance, "save", lambda: None)
    plan = UpdatePlan("a" * 40, Target("b" * 40, "v9.9.9", "release"), "")
    assert update.apply(instance, compose, SimpleNamespace(), ui, plan, confirmed=True) == 1
    assert not any(call[0] in ("stop", "start") for call in compose.calls)
    assert not config.compose_defines(instance.app_dir, "ops")  # previous release checked out again


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker CLI not installed")
def test_effective_configuration_runs_one_executor_with_the_instance_secrets(tmp_path: Path, instance) -> None:
    instance.app_dir.parent.mkdir(parents=True, exist_ok=True)
    instance.app_dir.symlink_to(REPO)
    values = {
        "FLEXVPN_DB_PASSWORD": "c" * 48,
        "FLEXVPN_PROVIDER_MUTATIONS_ENABLED": "1",
        "PASARGUARD_E2_TEST_PANEL_ORIGIN": "https://panel.example.test",
        "PASARGUARD_E2_TEST_API_KEY": "key-for-tests-only",
    }
    env = tmp_path / "instance.env"
    config.write_env(env, values, instance)
    base = ["docker", "compose", "--project-name", "flexvpn-demo", "--project-directory", str(REPO)]
    base += ["--env-file", str(env), "-f", str(REPO / "compose.yaml")]

    def effective(*extra: str) -> dict:
        result = subprocess.run(
            [*base, *extra, "config", "--format", "json"], capture_output=True, text=True, check=True
        )
        return json.loads(result.stdout)

    override = tmp_path / "compose.instance.yaml"
    override.write_text(config.render_override(instance, values))
    data = effective("-f", str(override))
    ops = data["services"]["ops"]
    assert ops["command"] == ["python", "-m", "flexvpn.ops"]
    assert ops["environment"]["FLEXVPN_PROVIDER_MUTATIONS_ENABLED"] == "1"
    assert ops["environment"]["FLEXVPN_DATABASE_URL"] == f"postgresql+psycopg://flexvpn:{'c' * 48}@db:5432/flexvpn"
    assert ops["image"] == f"flexvpn-demo-backend:{'a' * 12}" and ops["restart"] == "unless-stopped"
    assert "FLEXVPN_PROVIDER_MUTATIONS_ENABLED" not in data["services"]["worker"]["environment"]
    assert "ops" in data["services"]["worker"]["depends_on"]
    assert not ops.get("ports")
    # A manager that predates `ops` writes no ops block: the base file alone must still give
    # it the instance's database password, provider switch and credentials.
    legacy = effective()["services"]["ops"]["environment"]
    assert legacy["FLEXVPN_DATABASE_URL"] == f"postgresql+psycopg://flexvpn:{'c' * 48}@db:5432/flexvpn"
    assert legacy["FLEXVPN_PROVIDER_MUTATIONS_ENABLED"] == "1"
    assert legacy["PASARGUARD_E2_TEST_API_KEY"] == "key-for-tests-only"


def test_provider_mutation_modes_default_to_automatic() -> None:
    from flexvpn_ops.cli import mutation_mode

    assert mutation_mode(None) == mutation_mode("auto") == "automatic"
    assert mutation_mode("0").startswith("STOPPED") and mutation_mode("1") == "always on"


def _update_fixture(instance, monkeypatch, *, state="enabled", build=None):
    release(instance, with_ops=False)
    compose = FakeCompose(instance, ["worker", "api", "bot"])
    switched: list[str] = []

    def switch(inst, runner, commit, describe):
        switched.append(commit)
        release(inst, with_ops=commit == "b" * 40)

    availability: list[bool] = []
    healthy = health.Health()
    healthy.add("containers", True, "ok")
    monkeypatch.setattr(update, "_switch_code", switch)
    monkeypatch.setattr(update, "_maintenance_state", lambda c: state)
    monkeypatch.setattr(
        install, "set_bot_availability", lambda c, *, open_to_customers: availability.append(open_to_customers) or True
    )
    monkeypatch.setattr(update, "activity", lambda c: {})
    monkeypatch.setattr(update.system, "disk_free", lambda path: (10 * 1024**4, 0))
    monkeypatch.setattr(update.health, "collect", lambda *a, **k: healthy)
    monkeypatch.setattr(update.health, "wait_ready", lambda *a, **k: healthy)
    monkeypatch.setattr(update.health, "wait_bot", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(install, "build_images", build or (lambda *a, **k: None))
    monkeypatch.setattr(install, "install_manager", lambda *a, **k: None)
    monkeypatch.setattr(update.proxy, "ensure_access", lambda *a, **k: None)
    monkeypatch.setattr(update.backup, "create", lambda *a, **k: SimpleNamespace(id="pre"))
    monkeypatch.setattr(update.cleanup, "after_update", lambda *a, **k: None)
    monkeypatch.setattr(instance, "save", lambda: None)
    return compose, switched, availability


PLAN = UpdatePlan("a" * 40, Target("b" * 40, "v9.9.9", "release"), "")


def test_an_interrupted_build_switches_the_code_back_and_reopens(instance, ui, monkeypatch) -> None:
    """Pre-sale review: Ctrl+C or a lost SSH session during the build must not leave the target
    checked out (a retry would say "Already up to date" and later start it unbacked)."""

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    compose, switched, availability = _update_fixture(instance, monkeypatch, build=interrupted)
    with pytest.raises(KeyboardInterrupt):
        update.apply(instance, compose, SimpleNamespace(), ui, PLAN, confirmed=True)
    assert switched == ["b" * 40, "a" * 40]
    assert availability == [False, True]  # closed for the update, reopened as it was


def test_a_failed_stop_restarts_the_previous_version(instance, ui, monkeypatch) -> None:
    compose, switched, availability = _update_fixture(instance, monkeypatch)
    original = compose.run

    def run(*args, **kwargs):
        if args and args[0] == "stop":
            raise update.CommandError(["docker", "compose", "stop"], 1, "timeout")
        return original(*args, **kwargs)

    compose.run = run
    assert update.apply(instance, compose, SimpleNamespace(), ui, PLAN, confirmed=True) == 1
    assert switched == ["b" * 40, "a" * 40]
    assert ("start", "worker", "api", "bot") in compose.calls
    assert availability == [False, True]


def test_an_unknown_bot_state_is_never_reopened_by_an_update(instance, ui, monkeypatch) -> None:
    """Pre-sale review: the owner's maintenance (e.g. after a restore) is kept when its state
    could not be read."""
    compose, _, availability = _update_fixture(instance, monkeypatch, state="unknown")
    assert update.apply(instance, compose, SimpleNamespace(), ui, PLAN, confirmed=True) == 0
    assert availability == [False]  # closed for the update, never reopened


def test_the_pre_restore_copy_is_taken_with_the_writers_stopped(instance, ui, monkeypatch) -> None:
    """Pre-sale review: nothing can be written between the safety copy and the restore; a failed
    copy restarts what was running and restores nothing."""
    from flexvpn_ops import backup

    release(instance, with_ops=True)
    compose = FakeCompose(instance, ["worker", "api"])
    order: list[str] = []
    original = compose.run

    def run(*args, **kwargs):
        if args and args[0] == "stop":
            order.append("stop")
        return original(*args, **kwargs)

    def create(*args, **kwargs):
        order.append(f"copy writers_stopped={kwargs['writers_stopped']}")
        raise backup.BackupError("disk full")

    compose.run = run
    monkeypatch.setattr(backup, "create", create)
    with pytest.raises(backup.BackupError):
        backup.restore(instance, compose, SimpleNamespace(), ui, SimpleNamespace(meta={}))
    assert order == ["stop", "copy writers_stopped=True"]
    assert ("start", "worker", "api") in compose.calls


def test_a_failed_restore_reinstates_the_previous_database_and_files(instance, ui, monkeypatch, tmp_path) -> None:
    """Item 17: a failure after the database was replaced never leaves the instance stopped."""
    from flexvpn_ops import backup

    release(instance, with_ops=True)
    compose = FakeCompose(instance, ["worker", "api"])
    pre = SimpleNamespace(id="pre-restore", path=tmp_path)
    snapshot = SimpleNamespace(id="old", path=tmp_path, meta={})
    sql: list[str] = []
    loaded: list[str] = []

    def load(inst, comp, runner, source):
        loaded.append(source.id)
        if source is snapshot:
            raise backup.CommandError(["docker", "run"], 1, "disk full")

    monkeypatch.setattr(backup, "create", lambda *a, **k: pre)
    monkeypatch.setattr(backup, "_admin_sql", lambda comp, text: sql.append(text))
    monkeypatch.setattr(backup, "_load_files", load)
    monkeypatch.setattr(instance, "save", lambda: None)
    with pytest.raises(backup.BackupError, match="previous database and files are active again"):
        backup.restore(instance, compose, SimpleNamespace(), ui, snapshot)
    assert loaded == ["old", "pre-restore"]
    assert sql[-2] == "DROP DATABASE IF EXISTS flexvpn" and sql[-1].endswith("RENAME TO flexvpn")
    assert ("start", "worker", "api") in compose.calls
    assert instance.data["history"][-1]["result"] == "rolled_back"


def test_the_pre_update_backup_names_the_version_it_holds_and_the_manager_is_recorded(
    instance, ui, monkeypatch
) -> None:
    """Items 19-20: the safety copy is taken after the checkout moved to the target, yet its
    data is version A; the refreshed manager version is recorded after the update."""
    compose, _, _ = _update_fixture(instance, monkeypatch)
    instance.data["source"]["describe"] = "v1.0.0"
    copies: list[dict] = []
    monkeypatch.setattr(update.backup, "create", lambda *a, **k: copies.append(k) or SimpleNamespace(id="pre"))
    monkeypatch.setattr(install, "manager_version", lambda: "9.9.9")
    assert update.apply(instance, compose, SimpleNamespace(), ui, PLAN, confirmed=True) == 0
    assert copies[0]["source"] == {"commit": "a" * 40, "describe": "v1.0.0"}
    assert instance.data["ops_version"] == "9.9.9"


def test_a_backup_with_settings_files_records_the_version_its_data_belongs_to(instance, ui, monkeypatch) -> None:
    """Regression (CI disposable install): copying instance.env must not shadow `source`."""
    from flexvpn_ops import backup

    instance.base_dir.mkdir(parents=True, exist_ok=True)
    instance.env_file.write_text("FLEXVPN_DB_PASSWORD=synthetic-test-only\n")
    compose = FakeCompose(instance, ["db"])
    monkeypatch.setattr(compose, "service_states", lambda: {"db": {"state": "running"}}, raising=False)
    monkeypatch.setattr(compose, "db_scalar", lambda sql: "0", raising=False)
    monkeypatch.setattr(backup.system, "disk_free", lambda path: (10 * 1024**4, 0))
    monkeypatch.setattr(backup, "db_image", lambda comp: "postgres")
    monkeypatch.setattr(backup, "_check_volume_owned", lambda *a: None)
    monkeypatch.setattr(backup, "verify", lambda *a: {})
    runner = SimpleNamespace(run=lambda *a, **k: None)
    plain = backup.create(instance, compose, runner, ui)
    assert plain.meta["commit"] == "a" * 40 and "instance/instance.env" in plain.meta["files"]
    older = backup.create(
        instance, compose, runner, ui, kind="pre-update", source={"commit": "c" * 40, "describe": "v1"}
    )
    assert (older.meta["commit"], older.meta["describe"]) == ("c" * 40, "v1")


def test_versions_are_read_from_the_installed_files(instance, tmp_path, monkeypatch) -> None:
    from flexvpn_ops import OPS_VERSION, manifest

    (instance.app_dir / "backend").mkdir(parents=True)
    (instance.app_dir / "backend" / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "1.4.2"\n')
    assert install.project_version(instance.app_dir) == "1.4.2"
    assert install.project_version(tmp_path / "missing") == "unknown"
    monkeypatch.setattr(manifest, "MANAGER_LIB", tmp_path / "lib")
    assert install.manager_version() == OPS_VERSION
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "VERSION").write_text("2.0.0\n")
    assert install.manager_version() == "2.0.0"
