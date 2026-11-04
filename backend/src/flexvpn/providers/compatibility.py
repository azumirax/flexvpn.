"""PasarGuard compatibility policy, independent of the database (Issue #83).

A panel's reported version is metadata. It never refuses a connection or a read on its own:
a READ is compatible when that endpoint's response passes the adapter's strict schema
validation, and it proves only that read. A WRITE is sent only when the version observed on
the same connection moments earlier is listed below with that exact capability. A listing is
added only by a reviewed code change, from the version's verified source contract plus an
approved isolated (non-production) test - never from a successful read, a similar version
number, or an automatic probe; no FlexVPN path creates test users on a production panel.
See docs/PASARGUARD_CONTRACT.md ("Version compatibility").
"""

import re
from dataclasses import dataclass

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


@dataclass(frozen=True)
class WriteEvidence:
    capabilities: frozenset[str]
    basis: str


# Exact normalized versions only. 5.4.1: official tag source b56ffe369f54 plus the approved
# E.2 isolated test panel. 5.5.x/5.6.0 change the write side (masque credentials, next_plan
# bounds, wireguard input checks, reworked user CRUD) and are deliberately NOT listed: their
# writes wait for an approved isolated test and an owner decision.
WRITE_TRUSTED: dict[str, WriteEvidence] = {
    "5.4.1": WriteEvidence(
        frozenset(WRITE_CAPABILITIES),
        "source contract v5.4.1 (b56ffe3) + approved isolated E.2 test panel",
    ),
}

# Versions whose READ contract (system/groups/group/user) was compared with the upstream source
# (no live panel). Display only: reads are decided by response validation, not by this list.
READ_SOURCE_REVIEWED: dict[str, str] = {
    "5.4.1": "b56ffe369f542152c52c69733205baeaf3f6e4cd",
    "5.5.0": "5eb8628cfe6db233ed2a6bbaf53f0ed497e797f9",
    "5.5.1": "eba70d68eaa5a89e34ffebb47c8fd5ce054d0e43",
    "5.6.0": "2b75db15cb0019a00252c59f9d1c34e6082a121f",
}

_VERSION = re.compile(r"v?(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})")
_PRINTABLE = re.compile(r"[\x21-\x7e]{1,64}")


def valid_version_text(raw: object) -> bool:
    """Reported version metadata FlexVPN will store and display (no spaces or controls)."""
    return isinstance(raw, str) and _PRINTABLE.fullmatch(raw) is not None


def normalize_version(raw: str | None) -> str | None:
    """`5.4.1` or `v5.4.1` -> `5.4.1`; pre-releases, builds and anything else -> None."""
    if raw is None:
        return None
    match = _VERSION.fullmatch(raw)
    return ".".join(match.groups()) if match else None


def write_trusted(raw_version: str | None, capability: str) -> bool:
    if capability not in WRITE_CAPABILITIES:
        return False
    evidence = WRITE_TRUSTED.get(normalize_version(raw_version) or "")
    return evidence is not None and capability in evidence.capabilities


def check_write(raw_version: str | None, *capabilities: str) -> None:
    """Raise WRITE_UNVERIFIED (nothing was sent) unless every capability is trusted."""
    if not capabilities or not all(write_trusted(raw_version, item) for item in capabilities):
        raise ProviderError(
            ProviderErrorCode.WRITE_UNVERIFIED,
            observed_version=raw_version if valid_version_text(raw_version) else None,
        )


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
    ProviderErrorCode.WRITE_UNVERIFIED: "unknown_write_capability",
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
}


def public_code(code: ProviderErrorCode) -> str:
    return _PUBLIC.get(code, "panel_unreachable")


def read_status(code: str) -> str:
    """Result status of a failed READ probe: a transient failure is `unavailable` (unknown),
    never `incompatible`."""
    return _STATUS.get(code, "unavailable")
