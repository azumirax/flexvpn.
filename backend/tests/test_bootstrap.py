import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from flexvpn.bootstrap import (
    BootstrapConfig,
    install,
    load_config,
    main,
    rotate_token,
    save_config,
    switch_bot,
)
from flexvpn.models import (
    Admin,
    AdminRole,
    Installation,
    Role,
    RolePermission,
    TelegramIdentity,
    User,
)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("bot_token", "invalid-token"),
        ("owner_telegram_id", 0),
        ("owner_telegram_id", True),
        ("owner_telegram_id", -1),
        ("owner_telegram_id", 2**63),
        ("payment_url", "http://pay.example.test"),
        ("payment_url", "https://user:password@pay.example.test"),
        ("admin_url", "https://admin.example.test/?token=secret"),
        ("admin_url", "https://admin.example.test/dashboard"),
        ("admin_url", "https://invalid domain.test"),
        ("owner_username", "invalid username"),
    ],
)
def test_rejects_invalid_configuration(
    bootstrap_config: BootstrapConfig, field: str, value: object
) -> None:
    data = bootstrap_config.model_dump()
    data[field] = value
    with pytest.raises(ValidationError):
        BootstrapConfig.model_validate(data)


@pytest.mark.integration
def test_installer_creates_owner_and_is_repeatable(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    path = tmp_path / "runtime" / "bootstrap.json"
    assert install(engine, bootstrap_config, path) is True
    original = path.read_bytes()
    assert path.stat().st_mode & 0o777 == 0o600
    assert load_config(path) == bootstrap_config
    assert install(engine, bootstrap_config, path) is False
    assert path.read_bytes() == original
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 1
        identity = session.get(TelegramIdentity, bootstrap_config.owner_telegram_id)
        assert identity is not None
        admin = session.scalar(select(Admin).where(Admin.user_id == identity.user_id))
        assert admin is not None
        role = session.scalar(select(Role).join(AdminRole).where(AdminRole.admin_id == admin.id))
        assert role is not None and role.name == "owner"
        assert session.get(RolePermission, (role.id, "*")) is not None
        installation = session.get(Installation, 1)
        assert installation is not None and installation.owner_admin_id == admin.id


@pytest.mark.integration
def test_concurrent_installers_create_only_one_owner(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    path = tmp_path / "bootstrap.json"
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: install(engine, bootstrap_config, path), range(4)))
    assert results.count(True) == 1
    assert results.count(False) == 3
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Admin)) == 1


@pytest.mark.integration
def test_cannot_reassign_installed_owner(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    path = tmp_path / "bootstrap.json"
    install(engine, bootstrap_config, path)
    original = path.read_bytes()
    changed = bootstrap_config.model_copy(update={"owner_telegram_id": 100000002})
    with pytest.raises(ValueError, match="refusing to change owner"):
        install(engine, changed, path)
    assert path.read_bytes() == original


@pytest.mark.integration
def test_conflicting_file_is_preserved_and_database_untouched(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    path = tmp_path / "bootstrap.json"
    path.write_text("existing user file")
    path.chmod(0o600)
    with pytest.raises(ValidationError):
        install(engine, bootstrap_config, path)
    assert path.read_text() == "existing user file"
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Admin)) == 0


@pytest.mark.integration
def test_database_failure_rolls_back_identity_and_preserves_recoverable_config(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    with Session(engine) as session, session.begin():
        # An orphan owner role is inconsistent state requiring explicit recovery.
        session.add(Role(name="owner"))
    path = tmp_path / "bootstrap.json"
    with pytest.raises(IntegrityError):
        install(engine, bootstrap_config, path)
    assert load_config(path) == bootstrap_config
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 0
        assert session.scalar(select(func.count()).select_from(Admin)) == 0


@pytest.mark.integration
def test_installer_refuses_symlink(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    target = tmp_path / "other-file"
    target.write_text("preserve me")
    path = tmp_path / "bootstrap.json"
    path.symlink_to(target)
    with pytest.raises(ValueError, match="private regular file"):
        install(engine, bootstrap_config, path)
    assert target.read_text() == "preserve me"


@pytest.mark.integration
def test_cli_repeat_install_without_exposing_token(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    path = tmp_path / "bootstrap.json"
    install(engine, bootstrap_config, path)
    environment = {**os.environ, "FLEXVPN_CONFIG_FILE": str(path)}
    result = subprocess.run(
        [sys.executable, "-m", "flexvpn.bootstrap", "--from-file", str(path)],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "unchanged" in result.stdout
    assert bootstrap_config.bot_token.get_secret_value() not in result.stdout + result.stderr


def test_cli_validation_errors_do_not_echo_input(tmp_path: Path) -> None:
    source = tmp_path / "invalid.json"
    source.write_text('{"bot_token": "sensitive-invalid-input"}')
    source.chmod(0o600)
    result = subprocess.run(
        [sys.executable, "-m", "flexvpn.bootstrap", "--from-file", str(source)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "sensitive-invalid-input" not in result.stdout + result.stderr


@pytest.mark.parametrize("unsafe_kind", ["public", "symlink", "directory"])
def test_runtime_config_reader_rejects_unsafe_files(
    bootstrap_config: BootstrapConfig, tmp_path: Path, unsafe_kind: str
) -> None:
    path = tmp_path / "bootstrap.json"
    save_config(bootstrap_config, path)
    if unsafe_kind == "public":
        path.chmod(0o644)
    elif unsafe_kind == "symlink":
        link = tmp_path / "config-link.json"
        link.symlink_to(path)
        path = link
    else:
        path = tmp_path
    with pytest.raises((ValueError, OSError)):
        load_config(path)


@pytest.mark.integration
@pytest.mark.parametrize("missing_grant", ["permission", "membership"])
def test_reinstall_refuses_incomplete_owner_grants(
    engine: Engine,
    bootstrap_config: BootstrapConfig,
    tmp_path: Path,
    missing_grant: str,
) -> None:
    path = tmp_path / "bootstrap.json"
    install(engine, bootstrap_config, path)
    with Session(engine) as session, session.begin():
        if missing_grant == "permission":
            session.execute(delete(RolePermission))
        else:
            session.execute(delete(AdminRole))
    before = path.read_bytes()
    with pytest.raises(ValueError, match="owner role"):
        install(engine, bootstrap_config, path)
    assert path.read_bytes() == before
    # A rerun must not silently regrant privileges removed by an administrator.
    with Session(engine) as session:
        model = RolePermission if missing_grant == "permission" else AdminRole
        assert session.scalar(select(func.count()).select_from(model)) == 0


@pytest.mark.integration
def test_first_install_prompts_without_source_edits(
    engine: Engine,
    bootstrap_config: BootstrapConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "runtime" / "bootstrap.json"
    monkeypatch.setenv("FLEXVPN_CONFIG_FILE", str(path))
    monkeypatch.setattr(sys, "argv", ["flexvpn.bootstrap"])
    responses = iter(
        [
            str(bootstrap_config.owner_telegram_id),
            "",
            "https://pay.example.test",
            "https://admin.example.test",
        ]
    )
    monkeypatch.setattr("builtins.input", lambda _: next(responses))
    monkeypatch.setattr("getpass.getpass", lambda _: bootstrap_config.bot_token.get_secret_value())
    main()
    result = load_config(path)
    assert result.owner_username is None
    assert result.owner_telegram_id == bootstrap_config.owner_telegram_id
    assert "Installation created" in capsys.readouterr().out


def _rotation_token(bot_id: str) -> str:
    return f"{bot_id}:" + "rotated_synthetic_token_" * 2


def test_token_rotation_keeps_owner_and_origins(
    bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    path = tmp_path / "bootstrap.json"
    save_config(bootstrap_config, path)
    bot_id = bootstrap_config.bot_token.get_secret_value().split(":")[0]
    rotate_token(path, SecretStr(_rotation_token(bot_id)))
    rotated = load_config(path)
    assert rotated.bot_token.get_secret_value() == _rotation_token(bot_id)
    assert rotated.model_dump(exclude={"bot_token"}) == bootstrap_config.model_dump(
        exclude={"bot_token"}
    )
    assert path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("case", ["other_bot", "same_token", "malformed", "missing"])
def test_token_rotation_refusals_leave_file_unchanged(
    bootstrap_config: BootstrapConfig, tmp_path: Path, case: str
) -> None:
    path = tmp_path / "bootstrap.json"
    if case == "missing":
        with pytest.raises(OSError):
            rotate_token(path, bootstrap_config.bot_token)
        assert not path.exists()
        return
    save_config(bootstrap_config, path)
    before = path.read_bytes()
    bot_id = bootstrap_config.bot_token.get_secret_value().split(":")[0]
    token = {
        "other_bot": _rotation_token(str(int(bot_id) + 1)),
        "same_token": bootstrap_config.bot_token.get_secret_value(),
        "malformed": "not-a-token",
    }[case]
    with pytest.raises((ValueError, ValidationError)):
        rotate_token(path, SecretStr(token))
    assert path.read_bytes() == before
    assert [entry.name for entry in tmp_path.iterdir()] == ["bootstrap.json"]


def test_rotation_cli_reads_stdin_without_echoing_tokens(
    bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    path = tmp_path / "bootstrap.json"
    save_config(bootstrap_config, path)
    environment = {**os.environ, "FLEXVPN_CONFIG_FILE": str(path)}
    bot_id = bootstrap_config.bot_token.get_secret_value().split(":")[0]
    for token, expected in ((_rotation_token("1"), 1), (_rotation_token(bot_id), 0)):
        result = subprocess.run(
            [sys.executable, "-m", "flexvpn.bootstrap", "--rotate-token", "--stdin"],
            input=json.dumps({"bot_token": token}),
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == expected, result.stderr
        assert token not in result.stdout + result.stderr
    assert load_config(path).bot_token.get_secret_value() == _rotation_token(bot_id)


def test_switch_bot_changes_only_the_token(
    bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    path = tmp_path / "bootstrap.json"
    save_config(bootstrap_config, path)
    switch_bot(path, SecretStr(_rotation_token("987654")))
    switched = load_config(path)
    assert switched.bot_token.get_secret_value() == _rotation_token("987654")
    assert switched.model_dump(exclude={"bot_token"}) == bootstrap_config.model_dump(
        exclude={"bot_token"}
    )
    assert path.stat().st_mode & 0o777 == 0o600
    # Rolling back is the same operation with the previous token.
    switch_bot(path, bootstrap_config.bot_token)
    assert load_config(path) == bootstrap_config


@pytest.mark.parametrize("case", ["same_bot", "malformed"])
def test_switch_bot_refusals_leave_file_unchanged(
    bootstrap_config: BootstrapConfig, tmp_path: Path, case: str
) -> None:
    path = tmp_path / "bootstrap.json"
    save_config(bootstrap_config, path)
    before = path.read_bytes()
    bot_id = bootstrap_config.bot_token.get_secret_value().split(":")[0]
    token = {"same_bot": _rotation_token(bot_id), "malformed": "not-a-token"}[case]
    with pytest.raises((ValueError, ValidationError)):
        switch_bot(path, SecretStr(token))
    assert path.read_bytes() == before
    assert [entry.name for entry in tmp_path.iterdir()] == ["bootstrap.json"]


def test_switch_bot_cli_reads_stdin_without_echoing_tokens(
    bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    path = tmp_path / "bootstrap.json"
    save_config(bootstrap_config, path)
    environment = {**os.environ, "FLEXVPN_CONFIG_FILE": str(path)}
    bot_id = bootstrap_config.bot_token.get_secret_value().split(":")[0]
    for token, expected in ((_rotation_token(bot_id), 1), (_rotation_token("987654"), 0)):
        result = subprocess.run(
            [sys.executable, "-m", "flexvpn.bootstrap", "--switch-bot", "--stdin"],
            input=json.dumps({"bot_token": token}),
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == expected, result.stderr
        assert token not in result.stdout + result.stderr
    assert load_config(path).bot_token.get_secret_value() == _rotation_token("987654")


@pytest.mark.integration
def test_cli_installs_from_stdin_without_echoing_token(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    path = tmp_path / "runtime" / "bootstrap.json"
    payload = bootstrap_config.model_dump(mode="json")
    payload["bot_token"] = bootstrap_config.bot_token.get_secret_value()
    environment = {**os.environ, "FLEXVPN_CONFIG_FILE": str(path)}
    outputs = []
    for _ in range(2):
        result = subprocess.run(
            [sys.executable, "-m", "flexvpn.bootstrap", "--stdin"],
            input=json.dumps(payload),
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        outputs.append(result.stdout)
        assert payload["bot_token"] not in result.stdout + result.stderr
    assert "created" in outputs[0] and "unchanged" in outputs[1]
    assert load_config(path) == bootstrap_config
