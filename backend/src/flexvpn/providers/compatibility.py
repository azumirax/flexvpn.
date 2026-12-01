"""PasarGuard compatibility policy, independent of the database (Issue #83, owner revision).

A panel's reported version is metadata only. It never refuses a connection, a read, a sale or
a write on its own: a READ is compatible when that endpoint's response passes the adapter's
strict schema validation, and a WRITE is sent normally, with its usual safeguards (stable
identity, ownership, locks, idempotency, read-back and uncertain-mutation recovery). Only real
evidence restricts a write capability, and only that capability on that one connection:

- the panel itself rejected the request (400/422: request contract or semantics),
- the key lacks the scope (403),
- the response of a write did not match the contract (schema).

Timeouts, DNS/network errors, 5xx, 429, 401 (key/configuration) and 404 for a missing account
or group are not evidence of an incompatible API and never restrict a capability. A recorded
restriction lapses when the panel reports another version, when this adapter's write contract
revision changes (ADAPTER_CONTRACT), when the origin, secret slot or key changes, after a later
success, or when an authorized admin clears it. See docs/PASARGUARD_CONTRACT.md.
"""

import re

from flexvpn.providers.base import ProviderError, ProviderErrorCode

# Documented reads (contract table in docs/PASARGUARD_CONTRACT.md); each is probed separately.
READ_CAPABILITIES: tuple[str, ...] = (
    "system",  # GET /api/system/resources (system.read): version metadata only
    "groups",  # GET /api/groups (groups.read)
    "group",  # GET /api/group/{id} (groups.read)
    "account",  # GET /api/user/by-id/{id} (users.read): state, usage counters, link
    "account_lookup",  # GET /api/user/by-username/{name} (users.read): create reconciliation
)

# Every request that can change a panel user, one name per distinct request contract.
WRITE_CAPABILITIES: tuple[str, ...] = (
    "create",  # POST /api/user
    "modify",  # PUT /api/user/by-id/{id}: quota, expiry, renewal state
    "next_plan",  # PUT /api/user/by-id/{id} {next_plan}: disabled-renewal staging
    "activate_next",  # POST /api/user/by-id/{id}/active_next
    "disable",  # PUT /api/user/by-id/{id}/disabled (disable and enable)
    "revoke_sub",  # POST /api/user/by-id/{id}/revoke_sub (link rotation)
    "delete",  # DELETE /api/user/by-id/{id}
)

# Bumped with every change of a write request/response contract in the adapter: a restriction
# recorded by an older adapter no longer applies once the adapter was corrected.
ADAPTER_CONTRACT = "2026-11-04"

# Official tags whose source was compared with the adapter for every endpoint above (reads and
# writes; no live panel). Display only: nothing is allowed or refused by this list.
SOURCE_REVIEWED: dict[str, str] = {
    "5.4.1": "b56ffe369f542152c52c69733205baeaf3f6e4cd",
    "5.5.0": "5eb8628cfe6db233ed2a6bbaf53f0ed497e797f9",
    "5.5.1": "eba70d68eaa5a89e34ffebb47c8fd5ce054d0e43",
    "5.6.0": "2b75db15cb0019a00252c59f9d1c34e6082a121f",
}

_VERSION = re.compile(r"v?(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})")
_PRINTABLE = re.compile(r"[\x21-\x7e]{1,64}")


def valid_version_text(raw: object) -> bool:
    """Reported version metadata that will be stored and displayed (no spaces or controls)."""
    return isinstance(raw, str) and _PRINTABLE.fullmatch(raw) is not None


def normalize_version(raw: str | None) -> str | None:
    """`5.4.1` or `v5.4.1` -> `5.4.1`; pre-releases, builds and anything else -> None."""
    if raw is None:
        return None
    match = _VERSION.fullmatch(raw)
    return ".".join(match.groups()) if match else None


def write_evidence(error: ProviderError | None) -> tuple[str, str | None] | None:
    """(status, sanitized code) a write outcome proves about its capability, or None when it
    proves nothing (transient, configuration, missing account, conflict, lost response)."""
    if error is None:
        return "compatible", None
    if error.code == ProviderErrorCode.INVALID_REQUEST and error.reason == "panel":
        return "incompatible", "request_rejected"
    if error.code == ProviderErrorCode.PERMISSION_DENIED:
        return "permission_denied", "missing_scope"
    if error.code == ProviderErrorCode.UNCERTAIN_MUTATION and error.reason == "response_schema":
        return "incompatible", "schema_incompatible"
    return None


# Sanitized, stable codes for the admin API/UI. Never panel text, keys, links or account data.
_PUBLIC: dict[ProviderErrorCode, str] = {
    ProviderErrorCode.AUTH_CONFIGURATION: "auth_configuration",
    ProviderErrorCode.PERMISSION_DENIED: "missing_scope",
    ProviderErrorCode.MALFORMED_RESPONSE: "schema_incompatible",
    ProviderErrorCode.INVALID_REQUEST: "unexpected_status",
    ProviderErrorCode.NOT_FOUND: "endpoint_not_found",
    ProviderErrorCode.CONFLICT: "identity_mismatch",
    ProviderErrorCode.RATE_LIMITED: "rate_limited",
    ProviderErrorCode.RETRYABLE_READ: "rate_limited",
    ProviderErrorCode.TIMEOUT: "panel_unreachable",
    ProviderErrorCode.NETWORK: "panel_unreachable",
    ProviderErrorCode.PROVIDER_UNAVAILABLE: "panel_unreachable",
    ProviderErrorCode.CAPABILITY_RESTRICTED: "capability_restricted",
}

_STATUS: dict[str, str] = {
    "auth_configuration": "permission_denied",
    "missing_scope": "permission_denied",
    "schema_incompatible": "incompatible",
    "unexpected_status": "incompatible",
    "endpoint_not_found": "incompatible",
    "identity_mismatch": "incompatible",
    "rate_limited": "unavailable",
    "panel_unreachable": "unavailable",
    # X-UI subscription settings (Issue #101): fixed in the panel's own settings.
    "subscription_disabled": "incompatible",
    "subscription_address_invalid": "incompatible",
    "subscription_unreachable": "unavailable",
}


def public_code(code: ProviderErrorCode) -> str:
    return _PUBLIC.get(code, "panel_unreachable")


def read_status(code: str) -> str:
    """Result status of a failed READ probe: a transient failure is `unavailable` (unknown),
    never `incompatible`."""
    return _STATUS.get(code, "unavailable")
