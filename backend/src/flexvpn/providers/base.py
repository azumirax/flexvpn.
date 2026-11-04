from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from pydantic import SecretStr


@dataclass(frozen=True)
class SubscriptionSnapshot:
    """Application vocabulary, not a claimed PasarGuard response schema."""

    external_id: str
    remaining_bytes: int
    activated_at: datetime | None
    expires_at: datetime | None


class SubscriptionReader(Protocol):
    async def read_subscription(self, external_id: str) -> SubscriptionSnapshot: ...


# Mutation contracts await verified provider semantics for idempotency and quota resets.


@dataclass(frozen=True)
class VerifiedFirstConnection:
    """Trusted integration handoff AFTER verification of actual VPN use.

    This type performs no external verification. Never construct it from a customer
    claim, URL fetch, page visit or config import. No HTTP endpoint accepts it.
    """

    subscription_id: UUID
    provider_connection_id: UUID
    external_id: str
    connected_at: datetime
    evidence_ref: str
    provider_expires_at: datetime | None = None


@dataclass(frozen=True)
class VerifiedUsageObservation:
    """Provider-independent confirmed values; adapter counter translation is pending."""

    subscription_id: UUID
    provider_connection_id: UUID
    external_id: str
    remaining_bytes: int
    observed_at: datetime
    fresh_until: datetime
    evidence_ref: str
    used_bytes: int | None = None


@dataclass(frozen=True)
class VerifiedOperationSuccess:
    """Trusted boundary verified the exact operation intent against provider state.

    For renewals this includes the recorded domain traffic and expiry, not an
    assumed cumulative-counter translation. Uncertain results require reconciliation.
    """

    operation_id: UUID
    provider_connection_id: UUID
    external_id: str
    observed_at: datetime
    evidence_ref: str
    reconciled: bool = False


class ProviderErrorCode(StrEnum):
    AUTH_CONFIGURATION = "auth_configuration"
    TIMEOUT = "timeout"
    NETWORK = "network"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    NOT_FOUND = "not_found"
    INVALID_REQUEST = "invalid_request"
    CONFLICT = "conflict"
    MALFORMED_RESPONSE = "malformed_response"
    RETRYABLE_READ = "retryable_read"
    UNSUPPORTED = "unsupported"
    UNCERTAIN_MUTATION = "uncertain_mutation"
    REENABLE_MANUAL_REVIEW = "reenable_manual_review"
    RENEWAL_MANUAL_REVIEW = "renewal_manual_review"
    ROTATION_NOT_APPLIED = "rotation_not_applied"
    # Issue #83: 403 (missing API-key scope) is distinct from 401/configuration, 429 from other
    # transient failures, and a write whose contract is not verified for the observed panel
    # version is refused before any request is sent.
    PERMISSION_DENIED = "permission_denied"
    RATE_LIMITED = "rate_limited"
    WRITE_UNVERIFIED = "write_unverified"


class ProviderError(Exception):
    """`retry_after` (seconds) is a hint from a 429; `reason` is the underlying read failure of a
    refused write precondition and `observed_version` the reported version metadata it was
    refused for. None of them carries panel text, keys or account data."""

    def __init__(
        self,
        code: ProviderErrorCode,
        *,
        retry_after: float | None = None,
        reason: "ProviderErrorCode | None" = None,
        observed_version: str | None = None,
    ) -> None:
        self.code = code
        self.retry_after = retry_after
        self.reason = reason
        self.observed_version = observed_version
        super().__init__(code.value)


@dataclass(frozen=True)
class ProviderHealth:
    version: str
    uptime_seconds: int


@dataclass(frozen=True)
class ProviderGroupDescriptor:
    external_id: str
    label: str
    enabled: bool


@dataclass(frozen=True)
class ProviderGroupPage:
    groups: tuple[ProviderGroupDescriptor, ...]
    total: int
    offset: int


@dataclass(frozen=True)
class ProviderUsageObservation:
    limit_bytes: int | None
    used_bytes: int
    lifetime_used_bytes: int
    remaining_bytes: int | None
    reset_strategy: str


@dataclass(frozen=True)
class ProviderConnectionObservation:
    latest_traffic_at: datetime | None
    # Collection time proves activity, not the first session's exact start.
    first_connected_at: datetime | None = None


@dataclass(frozen=True)
class ProviderSubscriptionDescriptor:
    url: SecretStr = field(repr=False)


@dataclass(frozen=True)
class ProviderNextPlan:
    limit_bytes: int | None
    duration_seconds: int | None
    add_remaining_traffic: bool
    template_id: int | None


@dataclass(frozen=True)
class ProviderAccountSnapshot:
    external_id: str
    state: str
    usage: ProviderUsageObservation
    connection: ProviderConnectionObservation
    subscription: ProviderSubscriptionDescriptor
    expires_at: datetime | None
    created_at: datetime
    on_hold_duration_seconds: int | None
    on_hold_timeout: datetime | None
    observed_at: datetime
    username: str = field(default="", repr=False)
    group_ids: tuple[str, ...] = ()
    ownership_marker: str | None = field(default=None, repr=False)
    next_plan: ProviderNextPlan | None = None
    next_plan_observed: bool = False
    # (protocol, sha256 digest) of proxy credentials; raw credentials never leave the adapter.
    credentials: tuple[tuple[str, str], ...] = field(default=(), repr=False)


class VPNProviderAdapter(Protocol):
    async def health(self) -> ProviderHealth: ...
    async def list_groups(self, *, offset: int = 0, limit: int = 100) -> ProviderGroupPage: ...
    async def read_account(self, external_id: str) -> ProviderAccountSnapshot: ...
    async def mutate(self, operation: str) -> None: ...
