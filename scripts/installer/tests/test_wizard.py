"""U01/U02: the interactive installer, driven question by question with synthetic values.

Nothing here touches the system: preflight facts, prerequisites, Telegram and the installation
phases are replaced by recorders, so each test proves what would be applied (or that nothing was).
"""

import io
import json
import re
import types
from pathlib import Path

import pytest

from conftest import SECOND_TOKEN, SYNTHETIC_TOKEN
from flexvpn_ops import install, manifest, preflight, prereqs, system, telegram, wizard
from flexvpn_ops import ports as port_tools
from flexvpn_ops.ui import UI

ANSI = re.compile(r"\x1b\[[0-9;]*m")
OWNER = "100000001"
# One answer per question of the default flow (Caddy, no optional features).
DEFAULT_FLOW = [
    "y",  # bot created and started
    "",  # instance name: main
    "",  # install directory
    SYNTHETIC_TOKEN,
    OWNER,
    "",  # owner username (optional)
    "",  # HTTPS integration: Caddy (recommended)
    "",  # HTTPS port 443
    "admin.flexvpn.example",
    "pay.flexvpn.example",
    "",  # API port
    "",  # Admin port
    "",  # payment port
    "",  # maintenance at start
    "",  # start bot
    "",  # SMS gateway
    "",  # PasarGuard now
    "",  # backup bot now
    "",  # commercial brand (optional; empty shows a neutral label)
    "n",  # Telegram check
]


class Driver:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        self.monkeypatch = monkeypatch
        self.tmp_path = tmp_path
        self.applied: list[install.Answers] = []
        self.software: list[list[str]] = []
        self.secret_prompts = 0
        self.need_docker = False
        monkeypatch.setattr(system, "is_root", lambda: True)
        monkeypatch.setattr(
            install, "source_revision", lambda runner: ("a" * 40, "v1.2.3", False, install.OFFICIAL_REPOSITORY)
        )
        report = preflight.Report()
        report.facts.update(proxy_recommendation="caddy", web_port_owners={})
        monkeypatch.setattr(preflight, "run", lambda runner, plan, network_checks=True: report)
        monkeypatch.setattr(preflight, "print_report", lambda ui, report: ui.ok("server check (synthetic)"))
        monkeypatch.setattr(port_tools, "tcp_listeners", lambda: [])
        monkeypatch.setattr(system, "which", lambda name: None if name == "caddy" else f"/usr/bin/{name}")
        monkeypatch.setattr(prereqs, "recorded", lambda: {"packages": [], "files": []})

        def plan(runner: object, need_caddy: bool = False) -> prereqs.PrereqPlan:
            actions = []
            if self.need_docker:
                actions.append(prereqs.Action("Install from Docker's repository: docker-ce", ("docker-ce",)))
            if need_caddy:
                actions.append(prereqs.Action("Install Caddy from the Ubuntu archive", ("caddy",)))
            return prereqs.PrereqPlan(actions=actions)

        def execute_software(runner: object, ui: UI, plan: prereqs.PrereqPlan) -> tuple[list[str], list[str]]:
            self.software.append([action.description for action in plan.actions])
            return [package for action in plan.actions for package in action.packages], []

        monkeypatch.setattr(prereqs, "plan", plan)
        monkeypatch.setattr(prereqs, "execute", execute_software)
        monkeypatch.setattr(
            install.docker,
            "inspect_docker",
            lambda runner: types.SimpleNamespace(daemon=True, compose_ok=True, error="", compose_version="2.30"),
        )
        monkeypatch.setattr(install, "BACKUP_PREFIX", tmp_path / "backups")

        def execute(instance: object, answers: install.Answers, runner: object, ui: UI, *, source_commit: str) -> None:
            self.applied.append(answers)
            instance.data["status"] = "installed"  # type: ignore[attr-defined]

        monkeypatch.setattr(install, "execute", execute)
        monkeypatch.setattr(install, "finish_message", lambda ui, instance: ui.ok("finished"))
        monkeypatch.setattr(install, "offer_test_message", lambda ui, instance, token: None)
        monkeypatch.setattr(install.manifest.Instance, "save", lambda self: None)
        monkeypatch.setattr(install.UI, "open_log", lambda self, path: None)

        def offline(*args: object, **kwargs: object) -> None:
            raise AssertionError("a wizard test reached the real Telegram check; stub it explicitly")

        monkeypatch.setattr(telegram, "get_me", offline)
        monkeypatch.setattr(telegram, "webhook_info", offline)

    def run(self, lines: list[str], *, columns: int = 100, **options: object) -> tuple[int, str]:
        queue = list(lines)
        stream = io.StringIO()

        def read(prompt: str = "") -> str:
            stream.write(prompt)
            if not queue:
                raise EOFError
            answer = queue.pop(0)
            if "(hidden" in prompt:
                self.secret_prompts += 1
                stream.write("\n")
            else:
                stream.write(answer + "\n")
            return answer

        self.monkeypatch.setattr("builtins.input", read)
        self.monkeypatch.setattr("getpass.getpass", read)
        self.monkeypatch.setenv("COLUMNS", str(columns))
        args = types.SimpleNamespace(
            answers=None, resume=None, offline=True, accept_prerequisites=False, accept_plan=False
        )
        for key, value in options.items():
            setattr(args, key, value)
        ui = UI(interactive=options.get("interactive", True), color=False, stream=stream)
        self.monkeypatch.setattr(install.UI, "open_log", lambda self, path: None)
        new_instance = manifest.new_instance

        def fake_new(name: str, instance_id: str, base: Path, backups: Path, project: str) -> object:
            return new_instance(name, instance_id, self.tmp_path / "opt" / name, backups, project)

        self.monkeypatch.setattr(manifest, "new_instance", fake_new)
        code = install.run(args, ui, None)
        self.unconsumed = queue
        return code, stream.getvalue()


@pytest.fixture
def driver(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, registry: Path) -> Driver:
    return Driver(monkeypatch, tmp_path)


def test_quit_at_review_changes_nothing(driver: Driver) -> None:
    code, out = driver.run([*DEFAULT_FLOW, "q"])
    assert code == 1
    assert "Cancelled at the review. Nothing was changed by this run." in out
    assert driver.applied == [] and driver.software == []
    assert not manifest.registered()
    # Software is listed for approval, never installed before Apply.
    assert "Software installed when you apply" in out and "Install Caddy from the Ubuntu archive" in out
    assert driver.unconsumed == []


def test_apply_installs_software_only_after_review(driver: Driver) -> None:
    driver.need_docker = True
    code, out = driver.run([*DEFAULT_FLOW, "a"])
    assert code == 0, out
    assert out.index("Software installed when you apply") < out.index("Step 5 of 5: Installing")
    assert driver.software == [["Install from Docker's repository: docker-ce", "Install Caddy from the Ubuntu archive"]]
    answers = driver.applied[0]
    assert (answers.instance, answers.admin_host, answers.payment_host) == (
        "main",
        "admin.flexvpn.example",
        "pay.flexvpn.example",
    )
    assert answers.ports == {"api": 18000, "admin": 13001, "payment": 13002}
    assert answers.owner_telegram_id == 100000001 and answers.bot_token == SYNTHETIC_TOKEN


def test_back_reaches_every_previous_question_and_keeps_answers(driver: Driver) -> None:
    flow = [*DEFAULT_FLOW[:6]]  # up to the owner username
    flow += ["<", "<", "<", "<", "<", "<"]  # back to the instance name, then once more at the first question
    flow += ["", "", "", "", "@flex_owner"]  # Enter keeps instance, directory, hidden token and owner ID
    flow += DEFAULT_FLOW[6:] + ["a"]
    code, out = driver.run(flow)
    assert code == 0, out
    assert "This is the first question." in out
    answers = driver.applied[0]
    assert answers.owner_telegram_id == 100000001 and answers.bot_token == SYNTHETIC_TOKEN
    assert answers.owner_username == "flex_owner"
    assert "(hidden; Enter keeps the current value)" in out


def test_back_from_conditional_questions_and_the_review(driver: Driver) -> None:
    flow = DEFAULT_FLOW[:16] + ["y", "https://panel.flexvpn.example", "<", "<", "n", "", "", "n"]
    # At the review: < goes back to the last question; Enter keeps every answer to the end.
    flow += ["<", "", "a"]
    code, out = driver.run(flow)
    assert code == 0, out
    answers = driver.applied[0]
    assert not answers.use_pasarguard and answers.pasarguard_origin == ""


def test_edit_from_review_updates_dependent_questions(driver: Driver, tmp_path: Path) -> None:
    cert = tmp_path / "fullchain.pem"
    cert.write_text("synthetic")
    flow = [*DEFAULT_FLOW, "6", "2", ""] + [str(cert)] * 4
    # Changing the Admin domain to the payment domain invalidates the payment domain; the Admin
    # certificate questions are confirmed again with their current value as the default.
    flow += ["8", "pay.flexvpn.example", "shop.flexvpn.example", "", "", "", ""]
    # Back to Caddy: the certificate questions disappear and are not applied.
    flow += ["6", "1", "", "a"]
    code, out = driver.run(flow)
    assert code == 0, out
    assert "Payment Mini App domain needs a new answer: Use a different name than the Admin domain." in out
    assert "Admin certificate: please confirm it again (Admin domain changed)." in out
    assert "Public HTTPS port: please confirm it again (HTTPS integration changed)." in out
    answers = driver.applied[0]
    assert (answers.proxy_mode, answers.certs) == ("caddy", {})
    assert (answers.admin_host, answers.payment_host) == ("pay.flexvpn.example", "shop.flexvpn.example")


def test_changing_the_instance_moves_a_default_directory_but_keeps_a_custom_one(driver: Driver) -> None:
    flow = [*DEFAULT_FLOW, "1", "shop", "", "a"]
    code, out = driver.run(flow)
    assert code == 0, out
    assert driver.applied[0].base_dir == Path("/opt/flexvpn/shop")
    driver.applied.clear()
    flow = DEFAULT_FLOW[:2] + ["/srv/flexvpn/custom"] + DEFAULT_FLOW[3:] + ["1", "shop", "", "a"]
    code, out = driver.run(flow)
    assert code == 0, out
    assert driver.applied[0].base_dir == Path("/srv/flexvpn/custom")


def test_secrets_are_kept_replaced_and_never_shown(driver: Driver, tmp_path: Path) -> None:
    flow = DEFAULT_FLOW[:16] + [
        "y",
        "https://panel.flexvpn.example",
        "panel-secret-key-0001",
        "y",
        SECOND_TOKEN,
        "-1001234567890",
        "",  # commercial brand
        "n",
    ]
    # Keep the PasarGuard key; give the customer bot the backup bot's token: the backup token
    # is then invalid and asked again.
    flow += ["18", "", "3", SECOND_TOKEN, SYNTHETIC_TOKEN, "a"]
    code, out = driver.run(flow)
    assert code == 0, out
    assert "Use a separate bot for backups, not the customer bot." in out
    for secret in (SYNTHETIC_TOKEN, SECOND_TOKEN, "panel-secret-key-0001"):
        assert secret not in out
    answers = driver.applied[0]
    assert answers.pasarguard_api_key == "panel-secret-key-0001"
    assert (answers.bot_token, answers.backup_bot_token) == (SECOND_TOKEN, SYNTHETIC_TOKEN)
    assert answers.brand_name == ""
    assert "set (hidden)" in out


def test_owner_id_is_revalidated_when_the_bot_token_changes(driver: Driver) -> None:
    flow = DEFAULT_FLOW[:4] + ["223456789"] + DEFAULT_FLOW[5:]
    flow += ["3", SECOND_TOKEN, OWNER, "a"]
    code, out = driver.run(flow)
    assert code == 0, out
    assert "Owner Telegram ID needs a new answer: That is the bot's own ID" in out
    assert driver.applied[0].owner_telegram_id == 100000001


def test_disabled_optional_answers_are_kept_for_back_but_not_applied(driver: Driver) -> None:
    flow = DEFAULT_FLOW[:16] + ["y", "https://panel.flexvpn.example", "panel-secret-key-0001", "", "", "n"]
    flow += ["16", "n", "16", "y", "", "", "16", "n", "a"]
    code, out = driver.run(flow)
    assert code == 0, out
    answers = driver.applied[0]
    assert (answers.use_pasarguard, answers.pasarguard_origin, answers.pasarguard_api_key) == (False, "", "")
    assert answers.brand_name == ""


def test_port_answers_stay_distinct_after_edits(driver: Driver) -> None:
    flow = [*DEFAULT_FLOW, "11", "13002", "13003", "a"]
    code, out = driver.run(flow)
    assert code == 0, out
    assert "Each service needs its own port." in out
    assert driver.applied[0].ports == {"api": 18000, "admin": 13003, "payment": 13002}


def test_rejected_token_is_asked_again(driver: Driver, monkeypatch: pytest.MonkeyPatch) -> None:
    def get_me(token: str) -> telegram.Result:
        if token == SECOND_TOKEN:
            return telegram.Result(False, "unauthorized", "Unauthorized", {})
        return telegram.Result(True, "ok", "", {"id": 123456789, "username": "FlexTestBot"})

    monkeypatch.setattr(telegram, "get_me", get_me)
    monkeypatch.setattr(telegram, "webhook_info", lambda token: telegram.Result(True, "ok", "", {"url": ""}))
    flow = DEFAULT_FLOW[:3] + [SECOND_TOKEN] + DEFAULT_FLOW[4:-1] + ["y", SYNTHETIC_TOKEN, "a"]
    code, out = driver.run(flow)
    assert code == 0, out
    assert "Enter the bot token again" in out and "@FlexTestBot" in out
    assert driver.applied[0].bot_username == "FlexTestBot"


@pytest.mark.parametrize("stop", ["eof", "interrupt"])
def test_cancel_and_eof_inside_the_wizard_change_nothing(
    driver: Driver, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    if stop == "interrupt":
        original = install.wizard.Wizard.ask

        def ask(self: wizard.Wizard, item: wizard.Step, number: int, total: int) -> None:
            if item.key == "admin_host":
                raise KeyboardInterrupt
            original(self, item, number, total)

        monkeypatch.setattr(install.wizard.Wizard, "ask", ask)
    code, out = driver.run(DEFAULT_FLOW[:8])
    assert code == 1
    assert ("Input closed." if stop == "eof" else "Interrupted.") in out
    assert "Nothing was installed." in out
    assert driver.software == [] and not manifest.registered()


def test_software_failure_is_reported_honestly(driver: Driver, monkeypatch: pytest.MonkeyPatch) -> None:
    driver.need_docker = True
    monkeypatch.setattr(
        install.docker,
        "inspect_docker",
        lambda runner: types.SimpleNamespace(
            daemon=False, compose_ok=False, error="daemon not running", compose_version=""
        ),
    )
    code, out = driver.run([*DEFAULT_FLOW, "a"])
    assert code == 1
    assert "Nothing was installed." not in out
    assert "Software steps that ran stay installed and are recorded" in out


def test_help_and_invalid_review_input(driver: Driver) -> None:
    flow = [*DEFAULT_FLOW[:2], "?", *DEFAULT_FLOW[2:], "?", "99", "x", "q"]
    code, out = driver.run(flow)
    assert code == 1
    assert out.count("Type < to go back") >= 2
    assert "Enter one of the listed numbers, A or Q." in out
    assert out.count("Review: nothing has been changed yet") == 1  # typos do not redraw the review


def test_narrow_terminal_and_no_color(driver: Driver, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    code, out = driver.run([*DEFAULT_FLOW, "q"], columns=42)
    assert code == 1
    assert not ANSI.search(out)
    for line in out.splitlines():
        if line.lstrip().startswith(("> ", "[WARN]", "[ OK ]", "Have you created")) or "(hidden" in line:
            continue
        # Only a single word longer than the line (a URL or a path) may overflow.
        assert len(line) <= 40 or max(len(word) for word in line.split()) > 30, line
    assert UI(stream=io.StringIO()).color is False


def test_non_interactive_answers_file_keeps_its_contract(driver: Driver, tmp_path: Path) -> None:
    answers = tmp_path / "answers.json"
    answers.write_text(
        json.dumps(
            {
                "bot_token": SYNTHETIC_TOKEN,
                "owner_telegram_id": 100000001,
                "proxy_mode": "caddy",
                "admin_domain": "admin.flexvpn.example",
                "payment_domain": "pay.flexvpn.example",
                "owner_started_bot": True,
                "pasarguard_origin": "https://panel.flexvpn.example",
                "pasarguard_api_key": "panel-secret-key-0001",
            }
        )
    )
    answers.chmod(0o600)
    code, out = driver.run([], interactive=False, answers=str(answers))
    assert code == 1 and "Rerun with --accept-plan" in out
    assert driver.applied == []
    code, out = driver.run([], interactive=False, answers=str(answers), accept_plan=True)
    assert code == 0, out
    applied = driver.applied[0]
    assert applied.pasarguard_api_key == "panel-secret-key-0001" and applied.use_pasarguard
    assert "panel-secret-key-0001" not in out and SYNTHETIC_TOKEN not in out
    assert "> " not in out  # no prompt was shown
    assert applied.brand_name == ""  # an older answers file keeps the default brand


def test_brand_question_answers_file_and_back(driver: Driver, tmp_path: Path) -> None:
    """P5-U14: the commercial brand is asked, editable with Back and set by answers files."""
    flow = [*DEFAULT_FLOW[:-2], "Azumi VPN", "<", "", "n", "a"]  # Back from the brand keeps it
    code, out = driver.run(flow)
    assert code == 0, out
    assert driver.applied[0].brand_name == "Azumi VPN"
    assert "Commercial brand name" in out
    answers = tmp_path / "answers.json"
    answers.write_text(
        json.dumps(
            {
                "bot_token": SYNTHETIC_TOKEN,
                "owner_telegram_id": 100000001,
                "admin_domain": "admin.flexvpn.example",
                "payment_domain": "pay.flexvpn.example",
                "owner_started_bot": True,
                "brand_name": "  آزومی  ",
            }
        )
    )
    answers.chmod(0o600)
    code, out = driver.run([], interactive=False, answers=str(answers), accept_plan=True)
    assert code == 0, out
    assert driver.applied[-1].brand_name == "آزومی"
    answers.write_text(json.dumps({**json.loads(answers.read_text()), "brand_name": "<b>x</b>"}))
    code, out = driver.run([], interactive=False, answers=str(answers), accept_plan=True)
    assert code == 1


def test_brand_name_validation() -> None:
    from flexvpn_ops import config as cfg

    assert cfg.brand_name("  Azumi   VPN ") == "Azumi VPN"
    assert cfg.brand_name("") == ""
    assert cfg.brand_name("آزومی\u200cوی‌پی‌ان").startswith("آزومی")
    for bad in ("{brand}", "<b>", "x" * 33, "...", "a\u202eb"):
        with pytest.raises(ValueError):
            cfg.brand_name(bad)


def test_non_interactive_missing_prerequisites_need_consent(driver: Driver, tmp_path: Path) -> None:
    driver.need_docker = True
    answers = tmp_path / "answers.json"
    answers.write_text(
        json.dumps(
            {
                "bot_token": SYNTHETIC_TOKEN,
                "owner_telegram_id": 100000001,
                "admin_domain": "admin.flexvpn.example",
                "payment_domain": "pay.flexvpn.example",
                "owner_started_bot": True,
            }
        )
    )
    answers.chmod(0o600)
    code, out = driver.run([], interactive=False, answers=str(answers), accept_plan=True)
    assert code == 1 and "--accept-prerequisites" in out and driver.software == []
    code, out = driver.run([], interactive=False, answers=str(answers), accept_plan=True, accept_prerequisites=True)
    assert code == 0, out
    assert driver.software


def test_every_question_supports_back_and_review_editing() -> None:
    """Structural guard: each pre-apply question is a wizard step with a review label."""
    ui = UI(interactive=False, color=False, stream=io.StringIO())
    answers = install.Answers()
    report = preflight.Report()
    wiz = wizard.Wizard(ui, [])
    steps = install.wizard_steps(ui, answers, report, wiz)
    keys = [step.key for step in steps]
    assert len(keys) == len(set(keys))
    for required in (
        "instance",
        "base_dir",
        "bot_token",
        "owner_telegram_id",
        "owner_username",
        "brand_name",
        "proxy_mode",
        "https_port",
        "admin_host",
        "payment_host",
        "cert_admin_cert",
        "cert_admin_key",
        "cert_payment_cert",
        "cert_payment_key",
        "port_api",
        "port_admin",
        "port_payment",
        "maintenance_on_start",
        "start_bot",
        "sms_gateway_planned",
        "use_pasarguard",
        "pasarguard_origin",
        "pasarguard_api_key",
        "use_backup_bot",
        "backup_bot_token",
        "backup_chat_id",
        "telegram_checks",
    ):
        assert required in keys
    assert {step.key for step in steps if step.kind == "secret"} == {
        "bot_token",
        "pasarguard_api_key",
        "backup_bot_token",
    }
    # The only prompts left outside the engine run before it (START gate) or after Apply.
    source = Path(install.__file__).read_text()
    wizard_section = source[source.index("def run(") : source.index("answers.drop_disabled()")]
    assert wizard_section.count("ui.confirm(") == 1 and "ui.ask(" not in wizard_section


def test_real_terminal_hides_secrets_and_supports_back(tmp_path: Path) -> None:
    """Through a pseudo-terminal (as over SSH): real getpass, Back across a hidden answer, quit."""
    import subprocess
    import sys

    e2e = Path(__file__).parent / "e2e"
    steps = [
        ["pressed START", "y"],
        ["[main]: ", ""],
        ["[/opt/flexvpn/main]: ", ""],
        ["(hidden): ", SYNTHETIC_TOKEN],
        ["[4/19] Owner Telegram ID", "<"],
        ["(hidden; Enter keeps the current value): ", ""],
        ["[4/19] Owner Telegram ID", OWNER],
        ["[optional]: ", ""],
        ["Choose 1-3 [1]: ", ""],
        ["[443]: ", ""],
        ["Admin domain", "admin.flexvpn.example"],
        ["Payment Mini App domain", "pay.flexvpn.example"],
        *[[f"[{n}/19]", ""] for n in range(10, 19)],
        ["[19/19]", "n"],
        ["A to apply, Q to quit: ", "3"],
        ["(hidden; Enter keeps the current value): ", ""],
        ["A to apply, Q to quit: ", "q"],
    ]
    transcript = tmp_path / "transcript.txt"
    result = subprocess.run(
        [
            sys.executable,
            str(e2e / "drive.py"),
            str(transcript),
            "--",
            sys.executable,
            str(e2e / "wizard_harness.py"),
            str(tmp_path / "registry"),
        ],
        input=json.dumps(steps),
        text=True,
        capture_output=True,
        timeout=120,
        env={"PATH": "/usr/bin:/bin", "TERM": "xterm", "NO_COLOR": "1"},
    )
    output = transcript.read_text(errors="replace")
    assert result.returncode == 1, output + result.stderr
    assert "unconsumed" not in result.stderr
    assert SYNTHETIC_TOKEN not in output
    assert "Cancelled at the review. Nothing was changed by this run." in output
    assert "\x1b[" not in output


def test_answers_are_logged_without_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ui = UI(interactive=True, color=False, stream=io.StringIO())
    ui.open_log(tmp_path / "ops.log")
    answers = types.SimpleNamespace(token="", name="")
    steps = [
        wizard.Step(
            key="name",
            section="S",
            label="Name",
            load=lambda: answers.name,
            store=lambda v: setattr(answers, "name", v),
        ),
        wizard.Step(
            key="token",
            section="S",
            label="Token",
            kind="secret",
            load=lambda: answers.token,
            store=lambda v: setattr(answers, "token", v),
        ),
    ]
    feed = iter(["demo", SYNTHETIC_TOKEN])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(feed))
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(feed))
    wizard.Wizard(ui, steps).run()
    ui.close_log()
    log = (tmp_path / "ops.log").read_text()
    assert "Name: demo" in log and "Token: [REDACTED]" in log and SYNTHETIC_TOKEN not in log
