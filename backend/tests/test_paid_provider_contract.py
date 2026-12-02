import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from test_pasarguard import USER, adapter, read

from flexvpn.paid_provider_contract import (
    plan_reenable,
    plan_renewal,
    staged_reenable_matches,
    verify_reenable,
    verify_renewal,
)
from flexvpn.providers.base import ProviderError, ProviderNextPlan

DAY = 86400


def snapshot(**kwargs):
    return read({**USER, "status": "disabled", "next_plan": None, **kwargs})


def test_unused_on_hold_renewal_adds_traffic_and_takes_the_new_plan_duration():
    """The owner's example: an unused 50 GB / 30 day service renewed with 100 GB / 90 days
    becomes 150 GB, waiting On Hold for its first connection with 90 days."""
    gib = 2**30
    before = snapshot(
        status="on_hold", used_traffic=0, data_limit=50 * gib, on_hold_expire_duration=30 * DAY
    )
    intent = plan_renewal(
        before,
        purchased_bytes=100 * gib,
        duration_seconds=90 * DAY,
        waiting_duration_seconds=30 * DAY,
        now=datetime.now(UTC),
    )
    assert intent.state == "on_hold" and intent.validity_start == "first_connection"
    assert intent.resulting_bytes == intent.limit_bytes == 150 * gib
    assert intent.duration_seconds == 90 * DAY and intent.expires_at is None


@pytest.mark.parametrize("state", ["active", "on_hold", "expired", "disabled"])
def test_absolute_renewal_preserves_traffic_and_respects_lifecycle(state):
    now = datetime.now(UTC)
    before = snapshot(
        status=state,
        used_traffic=0 if state == "on_hold" else 300,
        expire=(
            (now + timedelta(days=5 if state == "active" else -5)).isoformat()
            if state in ("active", "expired")
            else None
        ),
    )
    intent = plan_renewal(
        before,
        purchased_bytes=500,
        duration_seconds=30 * DAY,
        waiting_duration_seconds=DAY,
        now=datetime.now(UTC),
    )
    assert intent.limit_bytes == 1500
    assert intent.resulting_bytes == (1500 if state == "on_hold" else 1200)
    # Owner decision 2026-12-02: validity is always the new plan duration, On Hold included.
    assert intent.duration_seconds == 30 * DAY
    if state == "active":
        assert intent.expires_at - timedelta(seconds=30 * DAY) >= now
        assert intent.expires_at < now + timedelta(days=31)
    else:
        assert intent.expires_at is None
    after = replace(
        before,
        state=intent.state,
        expires_at=intent.expires_at,
        on_hold_duration_seconds=intent.duration_seconds,
        usage=replace(
            before.usage, limit_bytes=intent.limit_bytes, remaining_bytes=intent.resulting_bytes
        ),
        observed_at=datetime.now(UTC),
    )
    verify_renewal(intent, after)
    verify_renewal(intent, after)
    assert intent.limit_bytes == 1500


@pytest.mark.parametrize("problem", ["unlimited", "stale", "unknown_plan", "external_reset"])
def test_untrusted_renewal_evidence_fails_closed(problem):
    before = snapshot()
    if problem == "unlimited":
        before = replace(
            before, usage=replace(before.usage, limit_bytes=None, remaining_bytes=None)
        )
    elif problem == "stale":
        before = replace(before, observed_at=datetime.now(UTC) - timedelta(minutes=3))
    elif problem == "unknown_plan":
        before = replace(before, next_plan_observed=False)
    else:
        before = replace(before, usage=replace(before.usage, reset_strategy="day"))
    with pytest.raises(ProviderError):
        plan_renewal(
            before,
            purchased_bytes=500,
            duration_seconds=30 * DAY,
            waiting_duration_seconds=DAY,
            now=datetime.now(UTC),
        )


def test_disabled_reenable_balances_reset_and_starts_full_duration_after_five_days():
    before = snapshot()
    intent = plan_reenable(before, duration_seconds=30 * DAY, now=datetime.now(UTC))
    assert intent.remaining_bytes == 700
    staged = replace(before, next_plan=ProviderNextPlan(700, 30 * DAY, False, None))
    assert staged_reenable_matches(intent, staged)
    dispatched = datetime.now(UTC)
    activated = datetime.now(UTC)
    after = replace(
        before,
        state="active",
        expires_at=activated + timedelta(days=30),
        observed_at=datetime.now(UTC),
        usage=replace(before.usage, limit_bytes=700, used_bytes=0, remaining_bytes=700),
    )
    assert verify_reenable(intent, after, dispatched_at=dispatched) == activated
    assert verify_reenable(intent, after, dispatched_at=dispatched) == activated
    # The renewal may have been paid five days earlier; only provider activation anchors time.
    paid_at = activated - timedelta(days=5)
    assert after.expires_at - activated == timedelta(days=30)
    assert after.expires_at - paid_at == timedelta(days=35)
    assert before.usage.used_bytes == 300
    assert before.usage.lifetime_used_bytes == after.usage.lifetime_used_bytes == 500
    assert intent.previous_used == 300 and intent.previous_lifetime == 500


@pytest.mark.parametrize("problem", ["limit", "lifetime", "pending_plan", "time", "disabled"])
def test_reenable_divergence_never_confirms_success(problem):
    before = snapshot()
    intent = plan_reenable(before, duration_seconds=30 * DAY, now=datetime.now(UTC))
    dispatched = datetime.now(UTC)
    activated = datetime.now(UTC)
    after = replace(
        before,
        state="active",
        expires_at=activated + timedelta(days=30),
        observed_at=datetime.now(UTC),
        usage=replace(before.usage, limit_bytes=700, used_bytes=0, remaining_bytes=700),
    )
    if problem == "limit":
        after = replace(after, usage=replace(after.usage, limit_bytes=701, remaining_bytes=701))
    elif problem == "lifetime":
        after = replace(after, usage=replace(after.usage, lifetime_used_bytes=501))
    elif problem == "pending_plan":
        after = replace(after, next_plan=ProviderNextPlan(700, 30 * DAY, False, None))
    elif problem == "time":
        after = replace(after, expires_at=after.expires_at - timedelta(days=5))
    else:
        after = replace(after, state="disabled")
    with pytest.raises(ProviderError):
        verify_reenable(intent, after, dispatched_at=dispatched)


def test_exact_next_plan_staging_has_no_enable_or_absolute_expiry():
    def handler(request):
        assert request.method == "PUT" and request.url.path == "/api/user/by-id/12"
        assert json.loads(request.content) == {
            "next_plan": {
                "user_template_id": None,
                "data_limit": 700,
                "expire": 30 * DAY,
                "add_remaining_traffic": False,
            }
        }
        return httpx.Response(200, json=USER)

    asyncio.run(
        adapter(handler).stage_disabled_renewal_activation(
            "12", remaining_bytes=700, duration_seconds=30 * DAY
        )
    )


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_next_plan_activation_never_retries_or_leaks_raw_error(status):
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(status, text="private upstream response")

    with pytest.raises(ProviderError) as error:
        asyncio.run(adapter(handler).activate_disabled_renewal("12"))
    assert calls == [("POST", "/api/user/by-id/12/active_next")]
    assert "private" not in str(error.value)


@pytest.mark.parametrize("amount", [None, 0, -1, True, 2**63])
def test_no_unlimited_or_invalid_next_plan(amount):
    def handler(request):
        pytest.fail("Invalid entitlement must never reach provider")

    with pytest.raises(ProviderError):
        asyncio.run(
            adapter(handler).stage_disabled_renewal_activation(
                "12", remaining_bytes=amount, duration_seconds=30 * DAY
            )
        )
