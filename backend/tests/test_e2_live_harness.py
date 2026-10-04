import asyncio

import pytest
from sqlalchemy import create_engine
from test_live_provisioning import Panel

from flexvpn.e2_live import ORIGIN, LiveRun
from flexvpn.providers.base import ProviderError


@pytest.fixture
def run(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("PASARGUARD_E2_TEST_PANEL_ORIGIN", ORIGIN)
    panel = Panel()
    harness = LiveRun(engine, tmp_path, panel.factory)
    asyncio.run(harness.setup())
    return harness, panel


def test_run_manifest_precedes_creation_and_link_is_private(run):
    harness, panel = run
    shared = create_engine(harness.engine.url.set(database="flexvpn_test"))
    try:
        with pytest.raises(ValueError, match="Dedicated E.2 test database required"):
            LiveRun(shared, harness.directory, panel.factory)
    finally:
        shared.dispose()
    assert panel.posts == 0
    before = harness.read()
    assert before["status"] == "prepared" and "provider_id" not in before
    result = asyncio.run(harness.deliver())
    assert panel.posts == 1 and result["provider_id"] == "1"
    assert "subscription" not in (harness.directory / "run.json").read_text().replace(
        "subscription_id", ""
    )
    assert (harness.directory / "test-subscription.txt").stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValueError, match="cleanup forbidden"):
        asyncio.run(harness.cleanup())


@pytest.mark.parametrize(
    "field,value",
    [
        ("origin", "https://other.test"),
        ("group_id", "19"),
        ("user_id", "00000000-0000-0000-0000-000000000000"),
        ("provider_id", "999"),
    ],
)
def test_run_ownership_and_panel_guards_reject_tampering(run, field, value):
    harness, panel = run
    asyncio.run(harness.deliver())
    data = harness.read()
    data[field] = value
    harness.write(data)
    writes = panel.writes
    with pytest.raises(ValueError):
        asyncio.run(harness.transitions())
    assert panel.writes == writes


def test_preexisting_unknown_user_never_mutated(run):
    harness, panel = run
    asyncio.run(harness.deliver())
    user = next(iter(panel.users.values()))
    user["note"] = "unrelated"
    with pytest.raises(ProviderError, match="conflict"):
        asyncio.run(harness.transitions())
    assert panel.writes == 0


def test_manual_live_path_stock_and_cleanup_are_owned_and_repeatable(run):
    harness, panel = run
    asyncio.run(harness.deliver())
    result = asyncio.run(harness.manual())
    assert result["inventory"] == "one_consumed" and len(panel.users) == 2
    again = asyncio.run(harness.manual())
    assert again == result and panel.posts == 2
    child = LiveRun(harness.engine, harness.directory / "manual", panel.factory)
    assert asyncio.run(child.cleanup())["cleanup"] == "verified_not_found"
    assert asyncio.run(child.cleanup())["cleanup"] == "already_verified"
    assert len(panel.users) == 1
    with pytest.raises(ValueError, match="cleanup forbidden"):
        asyncio.run(harness.cleanup())
