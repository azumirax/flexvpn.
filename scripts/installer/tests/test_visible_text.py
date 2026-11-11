"""Issue #93: Telegram messages of the server tools never name the internal project.

Screenshot 2 of the issue: after `bot switch-bot`, the owner received "<internal name> server
manager test message ...". Every message goes through `telegram.send_message`, which refuses
the internal name in any spelling; these tests capture the real request payloads.
"""

import argparse
import io
import json
import subprocess
from types import SimpleNamespace

import pytest

from conftest import REPO, SECOND_TOKEN, SYNTHETIC_TOKEN
from flexvpn_ops import cli, config, health, install, telegram, visible_text
from flexvpn_ops.ui import UI

INTERNAL = "Flex" + "VPN"  # two parts: this file is no example of the leak itself


def test_detector_agrees_with_the_backend_vectors() -> None:
    vectors = json.loads((REPO / "backend/tests/internal_name_vectors.json").read_text(encoding="utf-8"))
    assert len(vectors["vectors"]) > 60
    for vector in vectors["vectors"]:
        text = vector["text"]
        assert visible_text.contains_internal(text) is vector["word"], text
        assert visible_text.contains_internal(text, strict=True) is vector["strict"], text


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    """Every Bot API sendMessage payload; nothing leaves the machine."""
    payloads: list[dict[str, object]] = []

    def call(token: str, method: str, params: dict[str, object] | None = None) -> telegram.Result:
        assert method == "sendMessage"
        payloads.append(dict(params or {}))
        return telegram.Result(True, "ok", "", {})

    monkeypatch.setattr(telegram, "_call", call)
    return payloads


@pytest.mark.parametrize("text", [f"{INTERNAL} test", "flex vpn", "Flex OS", "فلکس"])
def test_send_message_refuses_the_internal_name_before_any_request(sent, text) -> None:
    with pytest.raises(telegram.InternalNameError):
        telegram.send_message(SYNTHETIC_TOKEN, 1, text)
    assert sent == []


def test_regression_bot_test_message_is_neutral(sent, instance, monkeypatch) -> None:
    monkeypatch.setattr(cli, "bot_token", lambda compose, ui: SYNTHETIC_TOKEN)
    ui = UI(interactive=False, color=False, stream=io.StringIO())
    args = argparse.Namespace(bot_action="test-message", yes=True)
    assert cli.cmd_bot(args, ui, runner=SimpleNamespace(), instance=instance) == 0
    assert [p["text"] for p in sent] == [cli.TEST_MESSAGE]
    assert not visible_text.contains_internal(cli.TEST_MESSAGE, strict=True)


class _Compose:
    def __init__(self) -> None:
        self.token = SYNTHETIC_TOKEN

    def run(self, *args, input_text=None, **kwargs):
        if "--switch-bot" in args:
            self.token = json.loads(input_text)["bot_token"]
        return subprocess.CompletedProcess(args, 0, "", "")


def test_regression_switch_bot_test_message_is_neutral(sent, instance, monkeypatch) -> None:
    monkeypatch.setattr(
        telegram, "get_me", lambda token: telegram.Result(True, "ok", "", {"id": 223456789, "username": "new_shop_bot"})
    )
    monkeypatch.setattr(cli, "bot_token", lambda compose, ui: compose.token)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": SECOND_TOKEN)
    monkeypatch.setattr(health, "wait_bot", lambda compose, **kwargs: (True, "polling"))
    stream = io.StringIO()
    ui = UI(interactive=True, color=False, stream=stream)
    assert cli._switch_bot(argparse.Namespace(yes=True), ui, _Compose(), instance) == 0, stream.getvalue()
    assert [p["text"] for p in sent] == [cli.SWITCH_TEST_MESSAGE]
    assert not visible_text.contains_internal(cli.SWITCH_TEST_MESSAGE, strict=True)


def test_installation_test_message_is_neutral(sent, instance, monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    ui = UI(interactive=True, color=False, stream=io.StringIO())
    install._offer_test_message(ui, instance, SYNTHETIC_TOKEN)
    assert [p["text"] for p in sent] == [install.INSTALL_TEST_MESSAGE]
    assert not visible_text.contains_internal(install.INSTALL_TEST_MESSAGE, strict=True)


@pytest.mark.parametrize("name", [INTERNAL, "flex vpn", "Flex OS", "Flexi", "فلکس VPN"])
def test_wizard_refuses_the_internal_name_as_brand(name) -> None:
    with pytest.raises(ValueError, match="internal name"):
        config.brand_name(name)
    assert config.brand_name("Azumi VPN") == "Azumi VPN"
    assert config.brand_name("") == ""


def test_admin_shown_backup_names_map_to_the_stored_archive() -> None:
    shown = "backup-20261110T120000Z-0123abcd.zip"
    stored = "flexvpn-" + shown
    assert cli.stored_archive_name(shown) == stored
    assert cli.stored_archive_name(stored) == stored  # the stored form keeps working
    assert cli.stored_archive_name("other.zip") == "other.zip"
