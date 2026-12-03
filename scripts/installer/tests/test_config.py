import json
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import REPO, SYNTHETIC_TOKEN
from flexvpn_ops import config


@pytest.mark.parametrize("value", ["main", "shop-2", "a1"])
def test_instance_names_accepted(value: str) -> None:
    assert config.instance_name(value) == value


@pytest.mark.parametrize("value", ["", "-main", "main-", "Main;rm -rf /", "a--b", "x" * 25, "../etc", "ma in"])
def test_instance_names_rejected(value: str) -> None:
    with pytest.raises(ValueError):
        config.instance_name(value)


def test_bot_token_shape_and_id() -> None:
    assert config.bot_token(f"  {SYNTHETIC_TOKEN} ") == SYNTHETIC_TOKEN
    assert config.bot_id_of(SYNTHETIC_TOKEN) == 123456789


@pytest.mark.parametrize("value", ["123:short", "abc:" + "A" * 35, "123456789:" + "A" * 29, "123 456:" + "A" * 35, ""])
def test_bot_token_rejected_without_echo(value: str) -> None:
    with pytest.raises(ValueError) as error:
        config.bot_token(value)
    assert value.strip() == "" or value not in str(error.value)


@pytest.mark.parametrize("value", ["@owner", "0123", "-5", "12a", "", str(2**63)])
def test_telegram_id_rejected(value: str) -> None:
    with pytest.raises(ValueError):
        config.telegram_id(value)


@pytest.mark.parametrize(
    "value",
    [
        "https://admin.example.com",
        "admin.example.com/path",
        "admin..example.com",
        "-admin.example.com",
        "192.0.2.10",
        "localhost",
        "admin.example.com;reboot",
        "admin.exa mple.com",
        "a.b$(id)",
        "пример.рф",
    ],
)
def test_domains_rejected(value: str) -> None:
    with pytest.raises(ValueError):
        config.domain(value)


def test_domains_normalized_and_reserved_names_flagged() -> None:
    assert config.domain("Admin.Example.COM.") == "admin.example.com"
    assert config.domain("xn--mgbh0fb.xn--kgbechtv") == "xn--mgbh0fb.xn--kgbechtv"
    assert config.is_reserved_domain("pay.example.test")
    assert config.is_reserved_domain("admin.example.com")
    assert not config.is_reserved_domain("admin.flexvpn-owner.ir")
    assert config.origin("admin.example.com", 443) == "https://admin.example.com"
    assert config.origin("admin.example.com", 8443) == "https://admin.example.com:8443"


@pytest.mark.parametrize(
    "value",
    [
        "http://panel.example.com",
        "https://user:pw@panel.example.com",
        "https://panel.example.com/?q=1",
        "https://p.example.com/#x",
        "https://p.example.com/$(id)",
        "https://p.example.com:99999",
        "https://panel.example.com/dashboard/",
        "https://panel.example.com:8443/api",
    ],
)
def test_provider_origin_rejected(value: str) -> None:
    with pytest.raises(ValueError):
        config.https_origin(value)


def test_provider_origin_is_the_bare_panel_address() -> None:
    assert config.https_origin(" https://panel.example.com:8443 ") == "https://panel.example.com:8443"
    assert config.https_origin("https://panel.example.com/") == "https://panel.example.com/"
    with pytest.raises(ValueError, match="without a path such as /dashboard/"):
        config.https_origin("https://panel.example.com/dashboard/")


@pytest.mark.parametrize("value", ["short", "has space here", "quote'inside", "dollar$value", "new\nline12345"])
def test_api_key_rejected(value: str) -> None:
    with pytest.raises(ValueError):
        config.api_key(value)


@pytest.mark.parametrize(
    "value",
    [
        "relative/path",
        "/",
        "/etc",
        "/etc/flexvpn",
        "/opt",
        "/tmp/x",
        "/opt/../etc/x",
        "/opt/flex vpn/x",
        "/var/lib",
        "/proc/1/x",
    ],
)
def test_base_dir_rejected(value: str) -> None:
    with pytest.raises(ValueError):
        config.base_dir(value)


def test_base_dir_normalized() -> None:
    assert config.base_dir("/opt//flexvpn/./main/") == Path("/opt/flexvpn/main")
    assert config.base_dir("/srv/apps/flexvpn") == Path("/srv/apps/flexvpn")


def test_ports() -> None:
    assert config.port("18000") == 18000
    for bad in ("80", "1023", "70000", "x"):
        with pytest.raises(ValueError):
            config.port(bad)


def test_retired_payment_session_length_is_dropped_from_an_older_environment_file() -> None:
    values = config.parse_env("FLEXVPN_DB_PASSWORD=abc\nFLEXVPN_CUSTOMER_PAYMENT_SESSION_LIFETIME_SECONDS=600\n")
    assert values == {"FLEXVPN_DB_PASSWORD": "abc"}


def test_generated_passwords_are_strong_and_unique() -> None:
    values = {config.generate_password() for _ in range(50)}
    assert len(values) == 50
    assert all(len(v) == 48 and all(c in "0123456789abcdef" for c in v) for v in values)


def test_env_round_trip_and_redaction(instance) -> None:
    values = {
        "FLEXVPN_DB_PASSWORD": "f" * 48,
        "FLEXVPN_PROVIDER_MUTATIONS_ENABLED": "0",
        "PASARGUARD_E2_TEST_PANEL_ORIGIN": "https://panel.example.test:8443",
        "PASARGUARD_E2_TEST_API_KEY": "secret-key-value",
    }
    text = config.render_env(values, instance)
    parsed = config.parse_env(text)
    assert parsed["FLEXVPN_DB_PASSWORD"] == "f" * 48
    assert parsed["FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN"] == ""
    shown = config.redacted_env(parsed)
    assert shown["FLEXVPN_DB_PASSWORD"] == "set (hidden)"
    assert shown["PASARGUARD_E2_TEST_API_KEY"] == "set (hidden)"
    assert "f" * 48 not in json.dumps(shown)


def test_read_only_displays_get_no_secret_values(instance) -> None:
    """CodeQL py/clear-text-logging: `flexvpn provider` and `config show` read this view, where
    a secret is only set/not set; its value never reaches what is printed."""
    secrets = {"FLEXVPN_DB_PASSWORD": "f" * 48, "XUI_PASSWORD": "x" * 16, "PASARGUARD_E2_TEST_API_KEY": "k" * 32}
    values = {**secrets, "XUI_PANEL_URL": "https://xui.example.test/base", "XUI_USERNAME": "operator"}
    instance.base_dir.mkdir(parents=True, exist_ok=True)
    config.write_env(instance.env_file, values, instance)
    view = config.public_env(instance.env_file)
    assert {key: view[key] for key in secrets} == dict.fromkeys(secrets, "set")
    assert view["FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN"] == ""
    assert view["XUI_PANEL_URL"] == values["XUI_PANEL_URL"] and view["XUI_USERNAME"] == "operator"
    assert not any(secret in json.dumps(view) for secret in secrets.values())
    assert config.redacted_env(view)["XUI_PASSWORD"] == "set (hidden)"
    assert config.public_env(instance.base_dir / "missing.env") == {}


@pytest.mark.parametrize("line", ["UNKNOWN=1", "FLEXVPN_DB_PASSWORD=$(id)", "FLEXVPN_DB_PASSWORD='quoted'", "garbage"])
def test_env_parser_rejects_unexpected_content(line: str) -> None:
    with pytest.raises(ValueError):
        config.parse_env(line + "\n")


def test_env_file_must_be_private(tmp_path: Path, instance) -> None:
    path = tmp_path / "instance.env"
    config.write_env(path, {"FLEXVPN_DB_PASSWORD": "a" * 48}, instance)
    assert path.stat().st_mode & 0o777 == 0o600
    assert config.read_env(path)["FLEXVPN_DB_PASSWORD"] == "a" * 48
    path.chmod(0o644)
    with pytest.raises(ValueError):
        config.read_env(path)


def test_override_contains_no_secrets_and_scopes_ports(instance) -> None:
    values = {
        "FLEXVPN_DB_PASSWORD": "b" * 48,
        "FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN": "",
        "PASARGUARD_E2_TEST_API_KEY": "",
    }
    text = config.render_override(instance, values)
    assert "b" * 48 not in text
    assert "${FLEXVPN_DB_PASSWORD:?" in text
    assert "ports: !reset []" in text
    assert '"127.0.0.1:18000:8000"' in text
    assert "11111111-2222-3333-4444-555555555555" in text
    assert "PASARGUARD_E2_TEST_API_KEY" not in text  # optional credentials only when configured


def test_pasarguard_slots_keep_slot_one_names_and_pass_only_configured_slots(instance) -> None:
    # Issue #78: one secret slot per panel; slot 1 keeps the original variable names.
    assert config.PASARGUARD_SLOTS[1][:2] == ("PASARGUARD_E2_TEST_PANEL_ORIGIN", "PASARGUARD_E2_TEST_API_KEY")
    for origin, key, _ in config.PASARGUARD_SLOTS.values():
        assert origin in config.ENV_KEYS and key in config.ENV_KEYS and key in config.SECRET_KEYS
        assert origin not in config.SECRET_KEYS
    values = {
        "FLEXVPN_DB_PASSWORD": "b" * 48,
        "PASARGUARD_E2_TEST_PANEL_ORIGIN": "https://one.example.test",
        "PASARGUARD_E2_TEST_API_KEY": "key-one-for-tests",
        "PASARGUARD_PANEL_2_ORIGIN": "https://two.example.test",
        "PASARGUARD_PANEL_2_API_KEY": "key-two-for-tests",
        "PASARGUARD_PANEL_3_ORIGIN": "https://three.example.test",
    }
    assert config.configured_slots(values) == [1, 2]
    text = config.render_override(instance, values)
    assert "${PASARGUARD_PANEL_2_API_KEY}" in text and "${PASARGUARD_E2_TEST_API_KEY}" in text
    assert "PASARGUARD_PANEL_3" not in text  # an incomplete slot is not passed
    assert "key-two-for-tests" not in text and "key-one-for-tests" not in text
    shown = config.redacted_env(config.parse_env(config.render_env(values, instance)))
    assert shown["PASARGUARD_PANEL_2_API_KEY"] == "set (hidden)"
    assert shown["PASARGUARD_PANEL_2_ORIGIN"] == "https://two.example.test"


def test_xui_slot_is_private_passed_only_when_complete_and_never_rendered(instance) -> None:
    # Issue #101: one X-UI panel next to PasarGuard; the password stays in instance.env only.
    url, user, password, reference = config.XUI_SLOT
    assert reference == "secret://xui/panel-1"
    assert {url, user, password} <= set(config.ENV_KEYS) and password in config.SECRET_KEYS
    assert url not in config.SECRET_KEYS
    values = {"FLEXVPN_DB_PASSWORD": "b" * 48, url: "https://x.example.test:2053/abc", user: "admin"}
    assert not config.xui_configured(values)
    assert "XUI_" not in config.render_override(instance, values)  # incomplete: not passed
    values[password] = "synthetic-xui-pass"
    assert config.xui_configured(values)
    text = config.render_override(instance, values)
    assert "${XUI_PASSWORD}" in text and "${XUI_PANEL_URL}" in text
    assert "synthetic-xui-pass" not in text
    shown = config.redacted_env(config.parse_env(config.render_env(values, instance)))
    assert shown[password] == "set (hidden)" and shown[url] == "https://x.example.test:2053/abc"


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("https://x.example.test:2053/abc/", True),
        ("https://x.example.test", True),
        ("http://x.example.test/abc", False),
        ("https://u@x.example.test/abc", False),
        ("https://x.example.test/a%2e/", False),
        ("https://x.example.test/abc?x=1", False),
    ],
)
def test_xui_url_keeps_the_base_path_and_refuses_unsafe_addresses(value: str, ok: bool) -> None:
    if ok:
        assert config.xui_url(value) == value.rstrip("/")
    else:
        with pytest.raises(ValueError):
            config.xui_url(value)


def test_xui_password_is_never_altered() -> None:
    assert config.xui_password("Pass.word-123") == "Pass.word-123"
    for bad in ("short", "has space in it", "dollar$sign1", "x" * 129):
        with pytest.raises(ValueError) as error:
            config.xui_password(bad)
        assert bad not in str(error.value)


def test_override_trusts_forwarded_headers_only_from_loopback_and_the_instance_gateway(instance) -> None:
    # Proxied SMS webhooks need their HTTPS scheme; trusting any other address would let a
    # container on another network forge it.
    values = {"FLEXVPN_DB_PASSWORD": "b" * 48}
    assert 'FORWARDED_ALLOW_IPS: "127.0.0.1,::1"' in config.render_override(instance, values)
    instance.settings["proxy_trust"] = ["172.21.0.1"]
    text = config.render_override(instance, values)
    assert 'FORWARDED_ALLOW_IPS: "127.0.0.1,::1,172.21.0.1"' in text


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker CLI not installed")
def test_effective_compose_configuration_publishes_only_loopback(tmp_path: Path, instance) -> None:
    values = {
        "FLEXVPN_DB_PASSWORD": "c" * 48,
        "FLEXVPN_PROVIDER_MUTATIONS_ENABLED": "0",
        "FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN": SYNTHETIC_TOKEN.replace("1234", "9876"),
        "FLEXVPN_BACKUP_TELEGRAM_CHAT_ID": "-1001234567890",
        "PASARGUARD_E2_TEST_PANEL_ORIGIN": "https://panel.example.test",
        "PASARGUARD_E2_TEST_API_KEY": "key-for-tests-only",
    }
    env = tmp_path / "instance.env"
    config.write_env(env, values, instance)
    override = tmp_path / "compose.instance.yaml"
    override.write_text(config.render_override(instance, values))
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--project-name",
            "flexvpn-demo",
            "--project-directory",
            str(REPO),
            "--env-file",
            str(env),
            "-f",
            str(REPO / "compose.yaml"),
            "-f",
            str(override),
            "--profile",
            "bot",
            "config",
            "--format",
            "json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(result.stdout)
    published = sorted(
        (name, port.get("host_ip"), int(port["published"]))
        for name, service in data["services"].items()
        for port in service.get("ports", []) or []
    )
    assert published == [("admin", "127.0.0.1", 13001), ("api", "127.0.0.1", 18000), ("payment", "127.0.0.1", 13002)]
    api_env = data["services"]["api"]["environment"]
    assert api_env["FLEXVPN_ADMIN_SESSION_ORIGINS"] == '["https://admin.example.test"]'
    assert api_env["FLEXVPN_DATABASE_URL"].endswith("@db:5432/flexvpn")
    # Without a checked-out release defining `ops` the worker keeps the switch (older releases).
    assert data["services"]["worker"]["environment"]["FLEXVPN_PROVIDER_MUTATIONS_ENABLED"] == "0"
    assert data["services"]["api"]["image"] == f"flexvpn-demo-backend:{'a' * 12}"
    assert data["volumes"]["postgres"]["labels"]["io.flexvpn.instance-id"] == instance.instance_id
    assert data["services"]["db"]["labels"]["io.flexvpn.instance"] == "demo"
    assert data["name"] == "flexvpn-demo"
