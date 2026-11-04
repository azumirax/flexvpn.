# PasarGuard Panel v5.4.1 contract

VERIFIED CONTRACT: official tag `v5.4.1`, commit
`b56ffe369f542152c52c69733205baeaf3f6e4cd` (not a Node version).
Source: [exact official tree](https://github.com/PasarGuard/panel/tree/b56ffe369f542152c52c69733205baeaf3f6e4cd).
All source paths below are relative to that immutable tree. No production panel was used.

## Evidence and schema

Inspected routers, Pydantic models, operations, database models/CRUD, authentication,
traffic jobs, subscription token code and relevant upstream tests. `scripts/export_openapi.py`
forces ALL_IN_ONE, constructs `app.app_factory.create_app()` and calls `app.openapi()`
without entering lifespan. The factory mounts `app.routers.api_router`; `/openapi.json`
is exposed only when docs are enabled. Schema generation was inspected; no running panel
or exported runtime schema is claimed. Source models and router declarations are authoritative.
Upstream tests include `tests/api/test_api_key.py`, `test_user_routes_by_id_and_by_username`,
`test_subscription_url_new_token_and_legacy_compatibility`, reset/on-hold tests in
`tests/api/test_user.py`, `tests/test_record_usages.py` and `tests/test_review_users_unit.py`.

## Authentication and permissions

`app/routers/authentication.py`: `X-Api-Key` or `Authorization: ApiKey <key>` authenticates
a `pg_key_` UUIDv4 credential. Bearer JWT is a separate supported mechanism; this adapter
uses only X-Api-Key. Invalid credentials yield 401; disabled admins/permission denial 403.
`app/db/crud/api_key.py`, `app/models/api_key.py`, `app/operation/api_key.py` prove hashed
storage, optional expiry, active/disabled state and admin ownership. Default
`inherit_permissions=True` inherits the admin role. Explicit custom permissions replace
the role permissions and clear owner status; creation/update checks requested scope against
actor and target. This is not evidence that custom snapshots automatically shrink after
every subsequent admin role edit. Avoid inherited owner credentials; use a dedicated
non-owner admin, explicit least privilege and expiry, and test effective access after changes.

Reads need `users.read` with OWN scope for owned accounts, `groups.read` for available groups,
and optionally `system.read` for resource diagnostics. Group access restrictions still apply.
E.2 additionally needs only chosen operations' `users.create/update/reset_usage/revoke_sub/delete`;
do not give FlexVPN API-key-management, role-management or unrelated node privileges.
`POST /api/api_key`, `GET /api/api_keys`, `GET/PATCH/DELETE /api/api_key/{key_id}` manage keys.
Crucially `POST /api/api_key/{key_id}/revoke` ROTATES the secret and returns a new active key;
disable or delete is the way to remove access. Raw keys appear in create/rotation responses.
FlexVPN stores logical secret references only and never invokes these key-management APIs.

## Operation classification

| Operation | Exact endpoint | Classification / permission |
| --- | --- | --- |
| API resource health | GET `/api/system/resources` | READ_VERIFIED; system.read; API reachability/version, not proof nodes work |
| Groups page | GET `/api/groups?offset=N&limit=N` | READ_VERIFIED; groups.read |
| Group detail | GET `/api/group/{group_id}` | READ_VERIFIED; groups.read |
| Stable account, counters, state, link metadata | GET `/api/user/by-id/{user_id}` | READ_VERIFIED; users.read |
| Usage history | GET `/api/user/by-id/{user_id}/usage` | READ_VERIFIED; users.read; not implemented in E.1 |
| Create | POST `/api/user` | MUTATION_VERIFIED_DEFERRED; users.create |
| Change quota/expiry/groups | PUT `/api/user/by-id/{user_id}` | MUTATION_VERIFIED_DEFERRED; users.update |
| Disable/enable | PUT `/api/user/by-id/{user_id}/disabled` | MUTATION_VERIFIED_DEFERRED; users.update; `{disabled: bool}` |
| Delete | DELETE `/api/user/by-id/{user_id}` | MUTATION_VERIFIED_DEFERRED; users.delete |
| Reset usage | POST `/api/user/by-id/{user_id}/reset` | MUTATION_VERIFIED_DEFERRED; users.reset_usage |
| Activate next plan | POST `/api/user/by-id/{user_id}/active_next` | MUTATION_VERIFIED_DEFERRED; users.activate_next_plan |
| Rotate link/proxy credentials | POST `/api/user/by-id/{user_id}/revoke_sub` | MUTATION_IMPLEMENTED (Phase 4-B); users.revoke_sub; read-back by credential digests |
| Native FlexVPN idempotency/reconciliation | No proven server idempotency key | UNKNOWN |
| Exact historical first VPN session timestamp | No dedicated field proven | UNSUPPORTED by these reads |

Legacy `/{username}` and by-username account routes are not used. The authoritative identity
is a positive integer account ID, represented as a canonical decimal string at the FlexVPN
boundary and always scoped to ProviderConnection. Deleted accounts return 404, not a
synthetic deleted snapshot. Unknown status is rejected, not converted to active/disabled.

## Request/response contract

`app/routers/{user,group,system}.py`, `app/models/{user,group,system}.py`:

- Resource response: required `version: str`, `uptime_seconds: int`, optional resource metrics.
- Groups response: `groups: list[GroupResponse]`, `total: int`; offset/limit pagination.
  Each group has integer `id`, string `name`, `inbound_tags`, boolean `is_disabled`,
  integer `total_users`. A page is not a complete inventory; access scope filters results.
- UserResponse: integer `id`, `username`, status `active/disabled/limited/expired/on_hold`,
  integer `used_traffic`, `lifetime_used_traffic`, nullable integer `data_limit`,
  `data_limit_reset_strategy` (`no_reset/day/week/month/year`), `expire`, `created_at`,
  optional `edit_at`, `online_at`, `on_hold_timeout`, integer `on_hold_expire_duration`,
  `group_ids` and `subscription_url`. Proxy settings, notes and admin detail are discarded.
- UserCreate: username plus User fields (proxy_settings, expire, data_limit, reset strategy,
  groups, on-hold duration/timeout, next_plan, hwid_limit, note, auto_delete_in_days).
  Creation permits active/on_hold. UserModify makes fields optional; explicit zero and
  omitted/null are not interchangeable. No requests are emitted in E.1.
- Read success is 200, create 201, deletion 204; 401/403 auth/scope, 404 missing,
  409 conflicts and 422 validation. Operations can also raise 400. No raw error bodies
  become domain messages. Transient timeout/network/429/5xx reads get bounded retries.

## Traffic and time

`app/db/models.py:User`, `app/jobs/record_usages.py:calculate_users_usage` and
`_record_user_usages_impl`: upload/download node deltas are aggregated per user with
`int(value * node_coefficient)`. `used_traffic` is the current resettable charged-byte
counter; `lifetime_used_traffic = used_traffic + sum(used_traffic_at_reset)`.
They are not necessarily unweighted physical wire bytes. Node history is a separate
time series. No node-specific counter is substituted for account totals.
`data_limit` zero/null means provider-unlimited; finite remaining is
`max(data_limit - used_traffic, 0)`. Unlimited remaining is None, never an invented integer.
No GB conversion occurs in reads. FlexVPN stores integer bytes (decimal GB = 1,000,000,000;
GiB = 1,073,741,824); frozen entitlement remains authoritative regardless of display name.

`app/db/crud/user.py:modify_user/reset_user_data_usage/reset_user_by_next`:
setting data_limit does not reset used_traffic. Reset logs old usage then sets it to zero.
Reset strategy may do this periodically. E.2 must enforce no_reset for fixed entitlements
and reconcile external changes; lifetime counters are evidence, not a replacement entitlement.
Next-plan activation can add remaining traffic and replaces expiry with now + seconds,
but its edge cases (negative remaining/unlimited/template behavior) require controlled tests.

`expire` is an absolute UTC-aware datetime at the DB/response boundary; input schemas
also accept numeric epoch seconds. Null means no expiry, update zero clears expiry.
On-hold duration and next-plan duration are seconds. UTC is normalized internally;
Jalali is a later display concern. No timezone-naive or malformed timestamp is trusted.

## Actual use and subscription links

`record_usages.py` updates `online_at` only for positive valid user usage. It establishes
observed traffic activity at collection time, not the earliest session time. `User.become_online`
also permits on_hold_timeout expiry without traffic; status=active or expire becoming set
therefore cannot prove first use. `start_users_expire` starts duration from scheduler time.
E.1 returns latest traffic activity separately and never constructs VerifiedFirstConnection.
E.2 needs a persisted new-account baseline, fresh ordered polling, identity/clock checks,
no forced on-hold timeout, controlled node tests and a documented polling-delay strategy.
Subscription fetch, QR, import, API lookup and bot activity are never activation evidence.

`app/operation/user.py:generate_subscription_url` uses configured admin/global prefix,
optional random wildcard hostname, configured subscription path and an ID-based token.
URLs need not be byte-for-byte stable across reads. Treat them as secrets, not identity.
`app/utils/jwt.py` and subscription operations verify tokens; legacy token compatibility
exists. `revoke_user_sub` records sub_revoked_at and regenerates proxy credentials too.
E.1 holds the returned URL only in a redacted normalized descriptor, never follows it,
persists it, or returns it through an Admin diagnostic. Empty/malformed/insecure links fail
closed for use. Phase 4-B source verification: `revoke_user_sub` sets `sub_revoked_at` and
regenerates proxy credentials (`build_revoked_proxy_settings` + fresh random defaults); limit,
expiry, groups and status are unchanged. Subscription lookup rejects a token when
`sub_revoked_at > created_at`, and token `created_at` is `ceil(time.time())`, so a token minted
in the same second just before the revoke remains valid. `UserResponse` includes
`proxy_settings` (credentials) but not `sub_revoked_at`; FlexVPN therefore reconciles a lost
response by comparing SHA-256 digests of the regenerated credentials and never stores them raw.
A controlled live rotation test (old-link rejection on the real panel) is still pending.
Groups select enabled inbound sets; nodes and their coefficients are separate infrastructure.
No DIRECT/TUNNEL taxonomy or node provisioning semantics are inferred.

E.2 live correction: `generate_subscription_url` returns a root-relative path when the
configured prefix is empty. The approved test panel returned this documented shape.
The adapter resolves a single-leading-slash path against its verified HTTPS panel origin;
scheme-relative, backslash, whitespace/control-character and insecure URLs remain invalid.
The resolved link remains a redacted secret and is never used as account identity.

## E.2 handoff

| Capability | Readiness | Prerequisites |
| --- | --- | --- |
| Fetch subscription URL, usage polling | VERIFIED_SAFE_FOR_E2 | Scoped test key, exact installed version, identity binding, freshness, secret storage/transport |
| Create account, set entitlement, change traffic/expiry | VERIFIED_NEEDS_CONTROLLED_TEST | Dedicated non-production account, no_reset, durable operation key, read-back reconciliation |
| Renew | VERIFIED_NEEDS_CONTROLLED_TEST | Fresh carryover; replace time from effective renewal; controlled active/on-hold/expired and uncertain-write tests |
| Disable/delete | VERIFIED_NEEDS_CONTROLLED_TEST | Node propagation verification, retained FlexVPN tombstone/financial history |
| Rotate/reset URL | VERIFIED_NEEDS_CONTROLLED_TEST | Old URL rejection, new URL delivery, proxy-key effects, uncertain-result recovery |
| First-connection detection | VERIFIED_NEEDS_CONTROLLED_TEST | Traffic baseline/polling; no timeout-only activation; exact earliest timestamp UNSUPPORTED |
| TestOffer provisioning | VERIFIED_NEEDS_CONTROLLED_TEST | Consume immutable grant via existing ProviderOperation, preserve per-offer allowance/history |
| Uncertain-operation reconciliation | UNKNOWN | Design lookup/create identity, no automatic mutation replay; controlled lost-response scenarios |

No real mutation, final first-use workflow or E.2 provisioning is implemented here.

## Several connections (Issue #78, spec §6.4)

No new PasarGuard endpoint or field is used. Every connection talks to its own panel through the
same v5.4.1 contract above, with its own server secret slot (`provisioning.SECRET_SLOTS`). The
same-panel proof for an address change (Operation A) uses only documented reads: system health,
the groups list and `GET /api/user/by-id/{id}` of up to three existing accounts, compared with the
stored username, ownership marker (the `note` written at creation) and group. Copying plans to a
new panel creates bot catalog rows only; it never creates, moves or edits a panel user.

## Version compatibility (Issue #83)

The panel's reported version is **metadata, never a reason to refuse a connection or a read**.
Compatibility is decided per connection and per capability, inside FlexVPN only (no GitHub
monitoring, release polling or workflow). Policy: `backend/src/flexvpn/providers/compatibility.py`;
status: `backend/src/flexvpn/provider_compatibility.py` (migration `0042_provider_compatibility`).

### Three different kinds of evidence

| Term | Meaning | Where it comes from | What it authorizes |
| --- | --- | --- | --- |
| **Contract verified on fixture/source** | The upstream source models/routers of an exact tag were read and reproduced as synthetic fixtures. No panel was contacted. | This document, `backend/tests/pasarguard_contract_fixtures.py`, `READ_SOURCE_REVIEWED` | Nothing by itself; documentation and tests only |
| **Read live observed** | A READ endpoint of *this* connection returned a response that passed the adapter's strict schema validation, at a recorded time, with this origin and secret slot. | `provider_capability_results` (Admin «سازگاری پنل») | That READ only (groups refresh, usage/link reads), until stale |
| **Write trusted** | The exact normalized version is listed in `WRITE_TRUSTED` for that write capability, by a reviewed code change backed by the version's source contract **and** an approved isolated (non-production) test. | `providers/compatibility.py:WRITE_TRUSTED` | Sending that write, after the version is re-observed on the same connection (≤ 30 s) |

A successful read, a similar version number or an automatic probe never makes a write trusted.
FlexVPN never creates, edits or deletes a test user on a production panel to find out.

### Capabilities

READ (each probed and stored separately; `GET` only):
`system` `/api/system/resources` (system.read), `groups` `/api/groups`, `group` `/api/group/{id}`
(groups.read), `account` `/api/user/by-id/{id}` (users.read: state, counters, link) and
`account_lookup` `/api/user/by-username/{name}` (users.read: create reconciliation). The account
reads use one existing FlexVPN-owned account of that connection and check ownership (username,
marker, group); with no such account the result stays `not_tested`, never green.

WRITE (each a distinct request contract): `create` (POST `/api/user`), `modify` (PUT
`/api/user/by-id/{id}`: quota, expiry, renewal state), `next_plan` (PUT `{next_plan}`), `activate_next`,
`disable` (PUT `.../disabled`, both directions), `revoke_sub` (link rotation) and `delete`.

Statuses: `compatible`, `incompatible` (schema/endpoint/identity), `permission_denied` (401/403),
`unavailable` (timeout, network, TLS/DNS, 5xx, 429 — *unknown*, never incompatible), `not_tested`
and `stale` (older than 24 h, observed with another origin/secret slot, or before a newly reported
version). Results of one connection never apply to another.

### Enforcement

- `PasarGuardAdapter.health()` records the version; it no longer raises `unsupported` for a
  different version. A missing, non-string, spaced, control-character or over-64-character
  version is still `malformed_response`.
- Every write method of the adapter first calls `require_write(capability)`: the version observed
  by the same adapter (one origin + secret slot) within 30 s, otherwise read again, must be trusted.
  Failure — untrusted version, or `system.read` missing/unreachable — is `write_unverified`, raised
  **before** any write request exists.
- The executor checks this before a pending operation starts (it stays `pending`, queued with the
  outbox backoff; nothing sent). Recovery of `running/uncertain` work still reconciles by reading
  (an already created account is found and verified without resending) and is never resent
  unverified. Paid renewals/re-enables check before recording a dispatch. Checkout verifies before
  any money moves (`ProviderUnavailable`, sale-health incident for admins). An accepted paid order
  whose delivery is blocked keeps its payment, is reported delayed and reaches manual review after
  the existing hour; voluntary deletions stay pending. Idempotency, ownership and read-back are
  unchanged.
- Issue #78 rules are unchanged: one `new_services` connection, legacy renewal block, same-panel
  identity, cutover holds and one secret slot per panel.

### Discovery and errors

- «به‌روزرسانی گروه‌ها» reads `system` and `groups` independently: a missing `system.read` never
  blocks `groups.read`; all pages must validate (duplicate IDs, page larger than requested, total
  smaller than the items or changing between pages are `schema_incompatible`) before anything is
  committed. A failed refresh records its cause and leaves the stored groups unchanged; the Admin
  labels them «ذخیره‌شده، تأییدنشده».
- «بررسی سازگاری» (providers.manage, audited `provider.compatibility_checked`) and the ops service
  run the same read-only check: at most five GETs, serialized per connection, a manual check at
  most every 30 s, automatic checks every 6 h (+ jitter), promptly after a newly reported version
  (at most once per 10 min), with exponential backoff after transient failures, stopping at the
  first one. 429: a `Retry-After` (seconds or HTTP-date) up to 5 s is waited inside the read,
  longer ends it and delays the next automatic check; without it, bounded jittered backoff.
  401/403 are never retried.
- API/UI codes are sanitized: `missing_scope`, `auth_configuration`, `schema_incompatible`,
  `unexpected_status`, `endpoint_not_found`, `identity_mismatch`, `rate_limited`,
  `panel_unreachable`, `unknown_write_capability`. No key, link, credential or account data.

### Upstream source review (no live panel)

| Tag (commit) | Read contract used by FlexVPN | Write side |
| --- | --- | --- |
| v5.4.1 (`b56ffe3`) | verified (above) | trusted: source + approved isolated E.2 test panel |
| v5.5.0 (`5eb8628`), v5.5.1 (`eba70d6`) | `SystemResourceStats`, groups routes/models and the `UserResponse` fields read are unchanged | **not trusted**: `ProxyTable` gains `masque` credentials, input validation of WireGuard keys and of `next_plan.expire`, reworked user CRUD/operations |
| v5.6.0 (`2b75db1`) | unchanged from v5.5.1 (system model adds no required field) | **not trusted**: further user CRUD/operation changes; API keys gain an optional lifetime `max_requests` limit that can delete the key at the limit (`delete_on_limit`) — keep FlexVPN's key unlimited or generous |

Upstream itself sends no 429 in these tags; one would come from a reverse proxy. Adding a version
to `WRITE_TRUSTED` needs an approved isolated test of every listed write on a non-production
panel of that exact version, then an owner-approved PR updating this table and its tests.
