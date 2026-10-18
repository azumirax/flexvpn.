"""Customer-requested status refresh: the backend of «بروزرسانی وضعیت» (button in Part 2).

A request never relabels cached data as new. It moves the service's poll ahead of the
ordinary schedule so the ops executor reads PasarGuard next through the same verified poll
path (ownership marker, Group, entitlement and first-connection checks), and success is
reported only for an observation taken after the request. Failures and a provider operation
that currently owns the account are reported as such. The last verified observation is
always returned with its real timestamp; it is display data, never fresh evidence.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.models import ProviderObservation, ProviderPoll, Subscription
from flexvpn.service_lifecycle import link_target

COOLDOWN = timedelta(seconds=15)
USER_WINDOW = timedelta(minutes=1)
USER_LIMIT = 6
PENDING_LIMIT = timedelta(minutes=2)

State = Literal["idle", "pending", "succeeded", "failed", "busy"]


class RefreshThrottled(ValueError):
    def __init__(self, retry_after: int) -> None:
        super().__init__("Too many refresh requests")
        self.retry_after = retry_after


@dataclass(frozen=True)
class RefreshStatus:
    state: State
    requested_at: datetime | None
    error_code: str | None
    # Last verified provider observation (possibly older than the request).
    observed_at: datetime | None
    provider_state: str | None
    used_bytes: int | None
    limit_bytes: int | None
    expires_at: datetime | None


def _status(session: Session, poll: ProviderPoll) -> RefreshStatus:
    observation = session.scalar(
        select(ProviderObservation)
        .where(ProviderObservation.subscription_id == poll.subscription_id)
        .order_by(ProviderObservation.observed_at.desc())
        .limit(1)
    )
    requested, error_at = poll.refresh_requested_at, poll.last_error_at
    state: State
    error = None
    if requested is None:
        state = "idle"
    elif poll.last_observed_at is not None and poll.last_observed_at >= requested:
        state = "succeeded"
    elif error_at is not None and error_at >= requested:
        busy = poll.last_error_code == "operation_in_progress"
        state, error = ("busy" if busy else "failed"), poll.last_error_code
    elif datetime.now(UTC) - requested > PENDING_LIMIT:
        state, error = "failed", "refresh_timeout"
    else:
        state = "pending"
    return RefreshStatus(
        state,
        requested,
        error,
        observation.observed_at if observation else None,
        observation.state if observation else None,
        observation.used_bytes if observation else None,
        observation.limit_bytes if observation else None,
        observation.expires_at if observation else None,
    )


def _poll(session: Session, subscription_id: UUID, *, lock: bool) -> ProviderPoll:
    poll = session.get(ProviderPoll, subscription_id, with_for_update=lock)
    if poll is None:
        raise LookupError("Status unavailable")
    return poll


def request_refresh(
    session: Session, actor: VerifiedCustomerPrincipal, subscription_id: UUID
) -> RefreshStatus:
    """Owner-only; repeated presses within the cooldown coalesce into the pending read."""
    target = link_target(session, actor, subscription_id)
    poll = _poll(session, target.subscription_id, lock=True)
    at = datetime.now(UTC)
    if poll.refresh_requested_at is not None and at - poll.refresh_requested_at < COOLDOWN:
        return _status(session, poll)
    recent = session.scalar(
        select(func.count())
        .select_from(ProviderPoll)
        .join(Subscription, Subscription.id == ProviderPoll.subscription_id)
        .where(
            Subscription.user_id == actor.user_id,
            ProviderPoll.refresh_requested_at > at - USER_WINDOW,
        )
    )
    if (recent or 0) >= USER_LIMIT:
        raise RefreshThrottled(int(USER_WINDOW.total_seconds()))
    poll.refresh_requested_at = at
    # Backdating puts this row first in the executor's due-time order (ix_provider_polls_due).
    poll.next_poll_at = min(poll.next_poll_at, at - timedelta(hours=1))
    session.flush()
    session.execute(text("SELECT pg_notify('flexvpn_ops', '')"))  # delivered at commit
    return _status(session, poll)


def refresh_status(
    session: Session, actor: VerifiedCustomerPrincipal, subscription_id: UUID
) -> RefreshStatus:
    target = link_target(session, actor, subscription_id)
    return _status(session, _poll(session, target.subscription_id, lock=False))
