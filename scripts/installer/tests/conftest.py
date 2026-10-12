import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flexvpn_ops import manifest  # noqa: E402
from flexvpn_ops.manifest import Instance  # noqa: E402
from flexvpn_ops.ui import UI  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
SYNTHETIC_TOKEN = "123456789:" + "AAsyntheticTestTokenNotReal_0123456789"
SECOND_TOKEN = "223456789:" + "AAsecondSyntheticTokenNotReal_987654321"


@pytest.fixture
def ui() -> UI:
    return UI(interactive=False, color=False, stream=io.StringIO())


@pytest.fixture
def instance(tmp_path: Path) -> Instance:
    base = tmp_path / "opt" / "flexvpn" / "demo"
    item = manifest.new_instance(
        "demo", "11111111-2222-3333-4444-555555555555", base, tmp_path / "backups" / "demo", "flexvpn-demo"
    )
    item.data["source"] = {
        "repository": "https://github.com/azumirax/flexvpn..git",
        "commit": "a" * 40,
        "describe": "test",
    }
    item.data["settings"] = {
        "admin_host": "admin.example.test",
        "payment_host": "pay.example.test",
        "admin_origin": "https://admin.example.test",
        "payment_origin": "https://pay.example.test",
        "owner_telegram_id": 100000001,
        "bot_id": 123456789,
        "ports": {"api": 18000, "admin": 13001, "payment": 13002},
        "proxy": {"mode": "caddy", "https_port": 443},
    }
    return item


@pytest.fixture
def registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "registry"
    monkeypatch.setattr(manifest, "REGISTRY_DIR", path)
    return path
