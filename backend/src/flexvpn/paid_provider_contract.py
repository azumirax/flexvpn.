"""Finite absolute provider intents and read-back rules for ordinary paid services."""

from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from flexvpn.providers.base import (
    AccountReading,
    ProviderAccountSnapshot,
    ProviderError,
    ProviderNextPlan,
    account_reading,
)
from flexvpn.providers.base import ProviderErrorCode as Code


class RenewalIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    state: Literal["active", "on_hold", "disabled"]
    validity_start: Literal["renewal", "first_connection", "re_enable"]
    observed_at: datetime
    previous_state: str
    previous_expiry: datetime | None
    previous_on_hold_duration: int | None
    previous_limit: int = Field(strict=True, gt=0, le=2**63 - 1)
    previous_used: int = Field(strict=True, ge=0, le=2**63 - 1)
    previous_lifetime: int = Field(strict=True, ge=0, le=2**63 - 1)
    carried_bytes: int = Field(strict=True, ge=0, le=2**63 - 1)
    purchased_bytes: int = Field(strict=True, gt=0, le=2**63 - 1)
    resulting_bytes: int = Field(strict=True, gt=0, le=2**63 - 1)
    limit_bytes: int = Field(strict=True, gt=0, le=2**63 - 1)
    duration_seconds: int = Field(strict=True, gt=0, le=2**31 - 1)
    expires_at: datetime | None


class ReenableIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    observed_at: datetime
    previous_limit: int = Field(strict=True, gt=0, le=2**63 - 1)
    previous_used: int = Field(strict=True, ge=0, le=2**63 - 1)
    previous_lifetime: int = Field(strict=True, ge=0, le=2**63 - 1)
    remaining_bytes: int = Field(strict=True, gt=0, le=2**63 - 1)
    duration_seconds: int = Field(strict=True, gt=0, le=2**31 - 1)
    retained_on_hold_duration: int | None = Field(default=None, strict=True, gt=0)


def _finite(snapshot: ProviderAccountSnapshot, now: datetime) -> None:
    usage = snapshot.usage
    if (
        snapshot.observed_at.tzinfo is None
        or now.tzinfo is None
        or not snapshot.observed_at <= now <= snapshot.observed_at + timedelta(seconds=120)
        or usage.limit_bytes is None
        or not 0 < usage.limit_bytes <= 2**63 - 1
        or usage.remaining_bytes != max(usage.limit_bytes - usage.used_bytes, 0)
        or not 0 <= usage.used_bytes <= usage.lifetime_used_bytes <= 2**63 - 1
        or usage.reset_strategy != "no_reset"
        or not snapshot.next_plan_observed
    ):
        raise ProviderError(Code.CONFLICT)


def _finite_reading(reading: AccountReading, now: datetime) -> None:
    """The provider-neutral part of `_finite`: a fresh, finite, self-consistent reading."""
    if (
        reading.observed_at.tzinfo is None
        or now.tzinfo is None
        or not reading.observed_at <= now <= reading.observed_at + timedelta(seconds=120)
        or reading.limit_bytes is None
        or not 0 < reading.limit_bytes <= 2**63 - 1
        or reading.remaining_bytes != max(reading.limit_bytes - reading.used_bytes, 0)
        or not 0 <= reading.used_bytes <= reading.lifetime_used_bytes <= 2**63 - 1
    ):
        raise ProviderError(Code.CONFLICT)


def plan_renewal(
    snapshot: ProviderAccountSnapshot,
    *,
    purchased_bytes: int,
    duration_seconds: int,
    waiting_duration_seconds: int,
    now: datetime,
    waiting_usage_baseline: tuple[int, int] | None = None,
) -> RenewalIntent:
    """PasarGuard: its own preconditions (no reset strategy, an observed empty next plan, no
    On Hold timeout), then the shared policy."""
    _finite(snapshot, now)
    if snapshot.next_plan is not None:
        raise ProviderError(Code.CONFLICT)
    if snapshot.state == "on_hold" and snapshot.on_hold_timeout is not None:
        raise ProviderError(Code.CONFLICT)
    return plan_reading(
        account_reading(snapshot),
        purchased_bytes=purchased_bytes,
        duration_seconds=duration_seconds,
        waiting_duration_seconds=waiting_duration_seconds,
        now=now,
        waiting_usage_baseline=waiting_usage_baseline,
    )


def plan_reading(
    reading: AccountReading,
    *,
    purchased_bytes: int,
    duration_seconds: int,
    waiting_duration_seconds: int,
    now: datetime,
    waiting_usage_baseline: tuple[int, int] | None = None,
) -> RenewalIntent:
    """The ONE renewal policy for every panel (spec §2, AGENTS invariant 15): quota = used +
    remaining + purchased; validity = the new plan duration (active restarts now, unused On Hold
    keeps waiting with the new plan duration, expired returns to On Hold, disabled stays
    disabled). `waiting_duration_seconds` is only the expected current panel state."""
    _finite_reading(reading, now)
    if reading.state not in ("active", "limited", "on_hold", "expired", "disabled"):
        raise ProviderError(Code.CONFLICT)
    if (
        type(purchased_bytes) is not int
        or not 0 < purchased_bytes <= 2**63 - 1
        or type(duration_seconds) is not int
        or not 0 < duration_seconds <= 2**31 - 1
    ):
        raise ProviderError(Code.INVALID_REQUEST)
    state: Literal["active", "on_hold", "disabled"] = "active"
    validity: Literal["renewal", "first_connection", "re_enable"] = "renewal"
    expiry: datetime | None = now + timedelta(seconds=duration_seconds)
    if reading.state == "disabled":
        state, validity, expiry = "disabled", "re_enable", None
    elif reading.state in ("on_hold", "expired"):
        state, validity, expiry = "on_hold", "first_connection", None
        if reading.state == "on_hold":
            if (
                (
                    (reading.used_bytes, reading.lifetime_used_bytes) != waiting_usage_baseline
                    if waiting_usage_baseline is not None
                    else reading.used_bytes != 0 or reading.latest_traffic_at is not None
                )
                or reading.expires_at is not None
                or reading.on_hold_duration_seconds != waiting_duration_seconds
                or type(waiting_duration_seconds) is not int
                or not 0 < waiting_duration_seconds <= 2**31 - 1
            ):
                raise ProviderError(Code.CONFLICT)
        elif reading.expires_at is None or reading.expires_at > now:
            raise ProviderError(Code.CONFLICT)
    elif reading.expires_at is None or reading.expires_at <= now:
        raise ProviderError(Code.CONFLICT)
    assert reading.remaining_bytes is not None and reading.limit_bytes is not None
    resulting = reading.remaining_bytes + purchased_bytes
    limit = reading.used_bytes + resulting
    if limit > 2**63 - 1:
        raise ProviderError(Code.INVALID_REQUEST)
    return RenewalIntent(
        state=state,
        validity_start=validity,
        observed_at=reading.observed_at,
        previous_state=reading.state,
        previous_expiry=reading.expires_at,
        previous_on_hold_duration=reading.on_hold_duration_seconds,
        previous_limit=reading.limit_bytes,
        previous_used=reading.used_bytes,
        previous_lifetime=reading.lifetime_used_bytes,
        carried_bytes=reading.remaining_bytes,
        purchased_bytes=purchased_bytes,
        resulting_bytes=resulting,
        limit_bytes=limit,
        duration_seconds=duration_seconds,
        expires_at=expiry,
    )


def verify_renewal(intent: RenewalIntent, snapshot: ProviderAccountSnapshot) -> None:
    _finite(snapshot, datetime.now(UTC))
    usage = snapshot.usage
    if (
        snapshot.observed_at < intent.observed_at
        or snapshot.state != intent.state
        or snapshot.expires_at != intent.expires_at
        or usage.limit_bytes != intent.limit_bytes
        or usage.used_bytes < intent.previous_used
        or usage.lifetime_used_bytes - usage.used_bytes
        != intent.previous_lifetime - intent.previous_used
        or snapshot.next_plan is not None
        or snapshot.on_hold_timeout is not None
        or (
            intent.state == "on_hold"
            and snapshot.on_hold_duration_seconds != intent.duration_seconds
        )
    ):
        raise ProviderError(Code.UNCERTAIN_MUTATION)


def plan_reenable(
    snapshot: ProviderAccountSnapshot, *, duration_seconds: int, now: datetime
) -> ReenableIntent:
    _finite(snapshot, now)
    if (
        snapshot.state != "disabled"
        or snapshot.expires_at is not None
        or snapshot.next_plan is not None
        or snapshot.usage.remaining_bytes is None
        or snapshot.usage.remaining_bytes <= 0
        or type(duration_seconds) is not int
        or not 0 < duration_seconds <= 2**31 - 1
    ):
        raise ProviderError(Code.CONFLICT)
    assert snapshot.usage.limit_bytes is not None
    return ReenableIntent(
        observed_at=snapshot.observed_at,
        previous_limit=snapshot.usage.limit_bytes,
        previous_used=snapshot.usage.used_bytes,
        previous_lifetime=snapshot.usage.lifetime_used_bytes,
        remaining_bytes=snapshot.usage.remaining_bytes,
        duration_seconds=duration_seconds,
        retained_on_hold_duration=snapshot.on_hold_duration_seconds,
    )


def staged_reenable_matches(intent: ReenableIntent, snapshot: ProviderAccountSnapshot) -> bool:
    _finite(snapshot, datetime.now(UTC))
    return (
        snapshot.state == "disabled"
        and snapshot.expires_at is None
        and snapshot.usage.limit_bytes == intent.previous_limit
        and snapshot.usage.used_bytes == intent.previous_used
        and snapshot.usage.lifetime_used_bytes == intent.previous_lifetime
        and snapshot.next_plan
        == ProviderNextPlan(intent.remaining_bytes, intent.duration_seconds, False, None)
    )


def verify_reenable(
    intent: ReenableIntent, snapshot: ProviderAccountSnapshot, *, dispatched_at: datetime
) -> datetime:
    """Provider expiry identifies activation; reset accounting must balance exactly."""
    _finite(snapshot, datetime.now(UTC))
    expiry = snapshot.expires_at
    usage = snapshot.usage
    if (
        expiry is None
        or snapshot.state != "active"
        or snapshot.next_plan is not None
        or usage.limit_bytes != intent.remaining_bytes
        or usage.lifetime_used_bytes != intent.previous_lifetime + usage.used_bytes
        or dispatched_at.tzinfo is None
    ):
        raise ProviderError(Code.UNCERTAIN_MUTATION)
    activated_at = expiry - timedelta(seconds=intent.duration_seconds)
    if not dispatched_at <= activated_at <= snapshot.observed_at:
        raise ProviderError(Code.UNCERTAIN_MUTATION)
    return activated_at
