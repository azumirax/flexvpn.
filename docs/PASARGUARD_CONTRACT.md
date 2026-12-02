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

## Version compatibility (Issue #83, owner revision 2026-11-04)

The panel's reported version is **metadata only**. It never refuses a connection, a read, a
sale, a renewal, a test grant, a manual service or any other write. Compatibility is decided per
connection and per capability, inside the backend only (no GitHub monitoring, release polling
or workflow; the upstream review below is done by hand when the adapter is changed). Policy:
`backend/src/flexvpn/providers/compatibility.py`; state: `backend/src/flexvpn/provider_compatibility.py`
(migration `0042_provider_compatibility`).

### Evidence

| Term | Meaning | Where it comes from | Effect |
| --- | --- | --- | --- |
| **Contract reviewed on source** | The upstream routers/models of an exact tag were compared with the adapter and reproduced as synthetic fixtures. No panel was contacted. | This document, `backend/tests/pasarguard_contract_fixtures.py`, `SOURCE_REVIEWED` | Documentation and tests only; nothing is allowed or refused by it |
| **Read observed** | A READ endpoint of *this* connection returned a response that passed strict schema validation, at a recorded time, with this origin, slot and key. | `provider_capability_results` (Admin «بررسی سازگاری API») | Display; reads are always validated per response anyway |
| **Write outcome** | A real write on *this* connection succeeded, or the panel itself proved it cannot be done: 400/422 (request rejected), 403 (missing scope) or a response that does not match the contract. | `provider_capability_results` (write capabilities) | A real failure restricts **only that capability on that connection**; a create the panel rejected (400/422) only for that plan version, so the group's other plans keep selling |

Timeouts, DNS/TLS/network errors, 5xx, 429, 401 (key/configuration), 404 for a missing account or
group, 409 and lost responses are never evidence of an incompatible API and never restrict.
Nothing creates, edits or deletes a test user on a production panel to find out.

### Capabilities

READ (each probed and stored separately; `GET` only):
`system` `/api/system/resources` (system.read), `groups` `/api/groups`, `group` `/api/group/{id}`
(groups.read), `account` `/api/user/by-id/{id}` (users.read: state, counters, link) and
`account_lookup` `/api/user/by-username/{name}` (users.read: create reconciliation). The sample
group comes from the fresh first page (a group the panel no longer lists is never probed; a 404
there is `not_tested`/`missing_group`, not an incompatible API). The account reads use one
existing account this service created on that connection and check ownership; without one the
result stays `not_tested`.

WRITE (each a distinct request contract): `create` (POST `/api/user`), `modify` (PUT
`/api/user/by-id/{id}`: quota, expiry, renewal state), `next_plan` (PUT `{next_plan}`),
`activate_next`, `disable` (PUT `.../disabled`, both directions), `revoke_sub` (link rotation) and
`delete`. Write states: `allowed` (no evidence yet: sent normally), `working` (last outcome
succeeded) and `restricted` (a current real failure).

READ statuses: `compatible`, `incompatible` (schema/endpoint/identity), `permission_denied`
(401/403), `unavailable` (timeout, network, TLS/DNS, 5xx, 429 — unknown, never incompatible),
`not_tested` and `stale` (older than 6 h, another origin/slot/key, or before a newly reported
version). Results of one connection never apply to another.

### Enforcement and safeguards

- `PasarGuardAdapter.health()` records the version and never refuses a different one; a missing,
  non-string, spaced, control-character or over-64-character version is `malformed_response`.
- No write reads the version first. Each write's outcome is appended to the adapter's
  `write_events`; the executor (and service deletion) stores them after the operation
  (`record_writes`). A new restriction sends one deduplicated admin notice
  (`provider.capability_restricted`, with the plans that stop selling for `create`) and brings the
  read check forward.
- `scope` (part of the key) is, for a create the panel rejected, the plan version it was sent for
  (`version:<product version id>`; a test grant, which has no plan version: exactly its terms,
  `grant:<bytes>:<seconds>`), otherwise empty (panel-wide: missing scope, contract-mismatched
  response, every other capability). Upstream v5.4.1–v5.6.0 answers a missing group with 404
  (`validate_all_groups`) and rejects a create with 400/422 only for the request's own data
  (traffic/expiry/on-hold limits of the admin role, user limit, field validation), so a
  rejection never proves anything about the group's other plans. A group stops selling only on
  proof about the group itself: a complete sync without it (`removed_at`) or the panel reporting it
  disabled at checkout. A success clears the panel-wide entry and, for a create, that plan's entry.
  A new plan version (new terms) is never restricted by an older version's rejection.
- A restriction applies while it is current: same origin, slot, key revision, reported version and
  `ADAPTER_CONTRACT`. It lapses when the panel reports another version, the adapter's write
  contract revision changes, the origin/slot/key changes or a later write succeeds; an admin with
  providers.manage can clear it (audited `provider.capability_restriction_cleared`; nothing is
  sent then, the next real attempt is).
- Checked before any request: the executor before a pending operation starts (it stays `pending`,
  queued with the outbox backoff), paid renewals/re-enables before recording a dispatch, service
  deletion before DELETE, checkout before any money (`ProviderUnavailable` for that plan only,
  with the sale-health incident). An accepted paid order whose delivery is held keeps its payment,
  is reported delayed and reaches manual review after the existing hour; it is never charged again.
- Unchanged safeguards: the stable 8-character identity and ownership marker, row locks, advisory
  mutexes, idempotency, read-back verification after success and uncertain-mutation recovery. A lost
  response is reconciled by reading; only proven absence lets the same frozen identity be sent
  again, which the panel refuses to duplicate (409). A definitive rejection fails the operation as
  before and is never retried automatically.
- Issue #78 rules are unchanged: one `new_services` connection, legacy renewal block, same-panel
  identity, immutable bindings, cutover holds and one secret slot per panel.

### API check and group synchronization are separate

- «بررسی سازگاری API» (providers.manage, audited `provider.compatibility_checked`) and the ops
  service run the read-only check: at most five GETs (first groups page only), serialized per
  connection, a manual check at most every 30 s, automatic checks every hour (+ up to 10 min
  jitter), a short guard (2 min, never sooner than 10 min after the previous check) after a newly
  reported version, a rotated key or a real write failure, exponential backoff after transient
  failures, stopping at the first one. It never changes stored groups or the sync times.
- «همگام‌سازی گروه‌ها» reads every page and validates it (duplicate IDs, page larger than
  requested, total smaller than the items or changing between pages are `schema_incompatible`)
  before anything is committed, in one transaction. It has its own last attempt, last success,
  error and group count. A failed sync leaves the stored groups unchanged and the Admin labels them
  «ذخیره‌شده، تأییدنشده». An empty list is a valid complete result. A missing `system.read` never
  blocks it.
- Group removal: after a complete, successful sync, a group the panel no longer lists gets
  `provider_groups.removed_at` (the row stays for bindings, orders and history) and is hidden from
  selectors and the bot's plan list; only plans mapped to that group on that connection stop
  selling. One admin notice per removal episode (`provider.group_removed`: group, plans, open paid
  orders, existing services) and one when it comes back (`provider.group_restored`); repeated syncs
  notify nothing. A returning group is selectable again with its panel state; an admin's own
  disable of a plan, mapping or profile is never changed. Paid orders frozen to the removed group
  go to the existing manual review; customer money is not touched. While the database is still
  below 0042 (upgrade window) a sync only disables missing groups, and a group first seen in that
  window is stored after the migration (the sync fails closed and changes nothing).
- Key rotation in the same slot: a 48-bit HMAC-SHA256 key revision (keyed by the slot name; not
  reversible, never the key) is stored. The ops sweep compares it locally (no request) and checks a
  connection with a rotated key first; its earlier API results and restrictions are dropped.
- 429: a `Retry-After` (seconds or HTTP-date) up to 5 s is waited inside the read, longer ends it
  and delays the next automatic check; without it, bounded jittered backoff. 401/403 are never
  retried. API/UI codes are sanitized: `missing_scope`, `auth_configuration`,
  `schema_incompatible`, `unexpected_status`, `endpoint_not_found`, `identity_mismatch`,
  `rate_limited`, `panel_unreachable`, `capability_restricted`, `request_rejected`,
  `missing_group`. No key, link, credential or account data.

### Upstream source review (manual, 2026-11-04; no live panel)

Latest release: v5.6.0 (`2b75db1`, 2026-11-03), also the `main` branch head. Compared with v5.4.1
for every endpoint the adapter uses:

| Area | v5.4.1 → v5.5.0/v5.5.1 → v5.6.0 | Adapter change |
| --- | --- | --- |
| Routes, methods, permission names, status codes, response models of system, groups, group, user by id/username, create (201), modify, disabled, revoke_sub, active_next, delete (204) | identical | none |
| `UserResponse` | unchanged for every field read; `proxy_settings` adds `masque` (v5.6.0) | none (extra fields ignored; credential digests still cover vmess/vless/trojan/shadowsocks/hysteria, which `revoke_sub` still regenerates) |
| `UserCreate`/`UserModify` | new input validators only for WireGuard keys (never sent) and `next_plan.expire` 0..2**31-1 (= the adapter's own bound); integer `on_hold_timeout` bounded (the adapter sends `None`/0) | none |
| Partial PUT without `next_plan` | v5.4.1 deleted a staged next plan, v5.5.0+ keeps it (#998) | none: renewals require an observed empty `next_plan` first, and staging is followed directly by activation |
| `active_next` | v5.5.0+ also clears on-hold fields and sets `edit_at`; for a template-less next plan the result (active, new limit, expiry now + duration, usage reset, next plan deleted) is the same | none |
| Scoped admin permissions | v5.6.0 checks the dedicated `activate_next_plan` scope (was `update`) for `active_next` by id, and a custom key's permissions are capped by its admin's role | none: a refusal is a real 403 (`missing_scope`) for that capability only; owner keys with full permissions are unaffected |
| API keys | v5.6.0 optional `max_requests` (default `None`, unlimited) and `delete_on_limit` (default false); an exhausted key gets 401 | none: no sale depends on it; 401 is `auth_configuration` |
| Responses | v5.6.0 gzips when the client accepts it | none: the adapter sends `Accept-Encoding: identity` |

Upstream itself sends no 429 in these tags; one would come from a reverse proxy. When a future
release changes a request or response contract, the adapter is corrected from that source with
fixtures and regression tests, and `ADAPTER_CONTRACT` is bumped so restrictions recorded by the
older adapter lapse.

## Issue #110: adding an account sold outside the bot

Only when a customer adds a service with its subscription link
(`backend/src/flexvpn/service_import.py`; tests `backend/tests/test_service_import.py`):

- Detection: the link must start with one of the connection's «آدرس‌های شناسایی لینک اشتراک»
  (Flex OS); the rest is the token. The URL the customer sent is never requested.
- Validation by the panel itself: `GET {connection origin}{base path}/{token}/info`
  (`app/routers/subscription.py` `user_subscription_info` → `get_validated_sub`: HMAC/JWT/legacy
  signature, `sub_revoked_at`, account age; read-only, no API key). It goes only to the
  connection's verified HTTPS origin with the registered path, without the API key, cookies or
  redirects, one attempt, bounded response; only `id` is read from the response. Decoding the
  token locally is never enough (legacy tokens are forgeable, new ones need the panel secret).
  Limit: the registered path must be the panel's own subscription path, and the panel must answer
  it on its API origin; a reverse proxy that serves subscriptions only on another host or path,
  or random wildcard subscription hosts, are not recognized (the customer gets «پیدا نشد»).
- Then `GET /api/user/by-id/{id}` (API key). Accepted only with exactly one group (synchronized),
  `no_reset`, no staged next plan, a finite quota and expiry (or On Hold without an On Hold
  timeout and without usage), not disabled.
- Identity: account id, username, group and the panel's `created_at` (µs) stored as
  `imported:<µs>` in the binding; `provisioning._owned` requires exactly these for an added
  account (the bot's `note` marker is not required and never written).
- Every later read, write and deletion of an added account uses `/api/user/by-id/{id}`
  (`provisioning.bound_account`), never `/api/user/by-username/`, so any username the panel
  accepts (`app/models/validators.py`: 3–128 of `[A-Za-z0-9-_@.]`) keeps working; bot-created
  accounts keep their own 8-character username lookup.
