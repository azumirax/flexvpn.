"""Issue #84: `flexvpn bot switch-bot` moves an installation to a different bot (fake Telegram, fake Compose)."""

import argparse
import io
import json
import subprocess
from types import SimpleNamespace

import pytest

from conftest import SECOND_TOKEN, SYNTHETIC_TOKEN
from flexvpn_ops import cli, health, telegram
from flexvpn_ops.ui import UI

NEW_ID = 223456789


class FakeCompose:
    """Records compose calls; the backend config holds the token that --switch-bot last wrote."""

    def __init__(self, *, refuse_switch=False, failing_tokens=()):
        self.calls: list[tuple[str, ...]] = []
        self.inputs: list[str] = []
        self.token = SYNTHETIC_TOKEN
        self.refuse_switch = refuse_switch
        self.failing_tokens = set(failing_tokens)

    def run(self, *args, input_text=None, **kwargs):
        self.calls.append(args)
        code = 0
        if "--switch-bot" in args:
            self.inputs.append(input_text)
            if self.refuse_switch:
                code = 1
            else:
                self.token = json.loads(input_text)["bot_token"]
        return subprocess.CompletedProcess(args, code, "", "")


@pytest.fixture
def run(instance, monkeypatch):
    sent = []

    def send(token, chat_id, text):
        sent.append((token, chat_id))
        return state.message

    state = SimpleNamespace(
        me=telegram.Result(True, "ok", "", {"id": NEW_ID, "username": "NewFlexBot"}),
        message=telegram.Result(True, "ok", "", {}),
        sent=sent,
    )
    monkeypatch.setattr(telegram, "get_me", lambda token: state.me)
    monkeypatch.setattr(telegram, "send_message", send)
    monkeypatch.setattr(cli, "bot_token", lambda compose, ui: compose.token)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": SECOND_TOKEN)
    instance.settings["bot_username"] = "OldFlexBot"
    instance.save()

    def go(compose):
        monkeypatch.setattr(
            health,
            "wait_bot",
            lambda c: (c.token not in compose.failing_tokens, "polling"),
        )
        stream = io.StringIO()
        ui = UI(interactive=True, color=False, stream=stream)
        code = cli._switch_bot(argparse.Namespace(yes=True), ui, compose, instance)
        return code, stream.getvalue()

    state.go = go
    return state


def test_switch_updates_only_bot_identity_and_restarts_api_and_bot(run, instance) -> None:
    before = {k: v for k, v in instance.settings.items() if k not in ("bot_id", "bot_username")}
    compose = FakeCompose()
    code, output = run.go(compose)
    assert code == 0, output
    assert compose.token == SECOND_TOKEN
    assert ("restart", "api", "bot") in compose.calls
    assert [c for c in compose.calls if c[0] == "restart"] == [("restart", "api", "bot")]
    assert instance.settings["bot_id"] == NEW_ID and instance.settings["bot_username"] == "NewFlexBot"
    assert run.sent == [(SECOND_TOKEN, 100000001)]
    after = {k: v for k, v in instance.settings.items() if k not in ("bot_id", "bot_username")}
    assert after.pop("owner_message_verified") and after == before
    # The token travels on stdin only, never on a command line or in the output.
    assert all(SECOND_TOKEN not in " ".join(c) for c in compose.calls)
    assert SECOND_TOKEN not in output and "@NewFlexBot" in output


def test_owner_has_not_started_new_bot_changes_nothing(run, instance) -> None:
    run.message = telegram.Result(False, "forbidden", "Forbidden", {})
    compose = FakeCompose()
    code, output = run.go(compose)
    assert code == 1
    assert compose.calls == [] and compose.token == SYNTHETIC_TOKEN
    assert instance.settings["bot_id"] == 123456789
    assert "/start" in output and "@NewFlexBot" in output


@pytest.mark.parametrize(
    "token",
    [SYNTHETIC_TOKEN, "123456789:" + "AAanotherTokenOfTheSameBot_0123456789"],
)
def test_token_of_the_installed_bot_is_refused(run, monkeypatch, token) -> None:
    monkeypatch.setattr("getpass.getpass", lambda prompt="": token)
    compose = FakeCompose()
    code, output = run.go(compose)
    assert code == 1 and compose.calls == [] and run.sent == []
    assert "rotate-token" in output


def test_rejected_token_changes_nothing(run, instance) -> None:
    run.me = telegram.Result(False, "unauthorized", "Unauthorized", {})
    compose = FakeCompose()
    code, _ = run.go(compose)
    assert code == 1 and compose.calls == [] and run.sent == []
    assert instance.settings["bot_id"] == 123456789


def test_refused_config_write_keeps_previous_bot(run, instance) -> None:
    compose = FakeCompose(refuse_switch=True)
    code, _ = run.go(compose)
    assert code == 1
    assert not any(c[0] == "restart" for c in compose.calls)
    assert instance.settings["bot_id"] == 123456789


def test_failed_start_restores_previous_token(run, instance) -> None:
    compose = FakeCompose(failing_tokens={SECOND_TOKEN})
    code, output = run.go(compose)
    assert code == 1
    assert compose.token == SYNTHETIC_TOKEN
    assert [json.loads(i)["bot_token"] for i in compose.inputs] == [SECOND_TOKEN, SYNTHETIC_TOKEN]
    assert instance.settings["bot_id"] == 123456789 and instance.settings["bot_username"] == "OldFlexBot"
    assert "previous bot is restored" in output
    assert SECOND_TOKEN not in output and SYNTHETIC_TOKEN not in output


def test_switch_bot_is_a_bot_action() -> None:
    args = cli.build_parser().parse_args(["bot", "switch-bot"])
    assert args.bot_action == "switch-bot"
