# Implementation status

This is implementation evidence, not a production-readiness claim. Phase 1 and the scoped
Phase 2-A.1 identity/access/audit, Phase 2-A.2 admin sessions, Phase 2-B catalog/pricing
and Phase 2-C subscription/provider foundations are implemented and validated natively.
The exact Phase 2-C single full-run result and subsequent assertion repairs are recorded below.
End-to-end container startup remains unverified because the cloud
registry requests return `Forbidden`. No production services or real credentials were used.

## Phase 1 evidence

| Capability | Status | Evidence |
| --- | --- | --- |
| Python dependency lock and package | Verified | `uv sync --frozen`; imports, lint and strict mypy |
| FastAPI liveness/readiness | Verified | Real HTTP requests; readiness compares PostgreSQL revisions with the packaged migration graph and checks Redis; regression exercises a future head |
| Minimal identity/owner migration | Verified | PostgreSQL 17.11; upgrade, metadata drift check, downgrade and re-upgrade on disposable DB |
| First-install wizard (I01/I02) | Verified | Hidden-input prompt path, optional username, owner plus wildcard role grant, repeat/concurrent install, conflict preservation and DB rollback tests; incomplete grants rejected without regranting |
| Private configuration | Verified | 0600 atomic publication, no overwrite, runtime file/symlink checks, redacted CLI errors; DB failure retains complete config for retry |
| Payment/admin web shells | Verified | Both Next.js production builds, TypeScript and ESLint; HTTP health and Persian RTL page requests |
| Worker process | Verified | Celery worker responds to control ping through Redis; no business tasks claimed |
| Bot process shell | In progress | Configuration reader only; polling deliberately disabled until Phase 4 |
| Provider boundary | In progress | Application-side read protocol only; real API and mutation contract still required |
| Local Compose | Blocked | YAML validation passes; image pulls/builds/startup unavailable under current registry access |
| CI | In progress | Native checks and workflow syntax validated; installed-wheel and full container smoke gates configured; remote Actions not run |

Backend result after foundation review: **29 passed, 0 skipped, 0 failed**, including real
PostgreSQL/Redis integration. Four new regression cases failed before the fixes and pass now.
Installed-wheel migration discovery and live API readiness also passed outside the checkout.
`ruff check`, `ruff format --check`, `mypy src`, `alembic check`, web lint/typecheck and both
production builds are required checks. Test data and owner fixtures are synthetic. No real
Telegram or PasarGuard integration was attempted.

ESLint 9.39.5 is pinned because the Next.js React plugin currently fails under ESLint 10;
upgrade the plugin/tool pair together. The installed Starlette test client emits a dependency
deprecation warning for httpx; it does not skip or fail tests.

## Phase 2-A.1 evidence

This authorized slice contributes to **Q42, Q48, Q52, Q53, Q54 and Q64**, plus installation
requirements **I01/I02**. No F## customer/business feature is implemented in this slice;
the coordinated release gate F25 remains outstanding. Full Q/F features remain In progress
where authenticated handlers, management screens or release checks are still missing.

| Capability | Status | Evidence |
| --- | --- | --- |
| User and Telegram identity persistence | Verified | Positive signed-64-bit IDs, unique user links, optional mutable username, active state/timestamps; real DB constraints and rollback tests |
| Trusted Telegram linking helper | Verified | aiogram adapter; bot rejection; concurrent 16-call test creates one user/identity; same username never merges users; linking never unblocks users |
| Owner initialization support | Verified | Reuses existing linked owner; refuses inactive identity; concurrent/repeat install remains safe; first install records one transaction-bound audit event |
| Admin/roles/permission foundation | Verified | Explicit read/manage catalog; role union; default deny; inactive actors denied; fresh revocation across sessions; owner wildcard restricted to installed owner and registered codes |
| Admin audit foundation | Verified | Registered action/target metadata, actor FK, indexes, no raw payload; rollback with action; DB trigger rejects UPDATE/DELETE; referenced actor cannot be deleted |
| Migration `0002_identity_access_audit` | Verified | Upgrade seeded Phase 1 owner without changing IDs/grants; repeat upgrade; downgrade/re-upgrade on guarded disposable DB; Alembic drift checks |
| Authenticated ingress and admin sessions | Verified (Phase 2-A.2 primitives) | Server-side session authentication and protected session routes below; external login transport pending |
| Admin management interfaces / audit viewer | Not started | Models/helpers only; CRUD, section visibility and reports remain later work |

Validation commands from `backend`: `uv run ruff check .`, `uv run ruff format --check .`,
`uv run mypy src`, `TEST_DATABASE_URL=<dedicated *_test URL> uv run pytest -q`, and
`uv run alembic upgrade head` / `uv run alembic check`. All use the frozen dependency lock.
Final backend result: **57 passed, 0 skipped, 0 failed** (29 existing foundation cases plus
28 added cases), against real PostgreSQL 17.11 and Redis 8.0.2. Lint, formatting, strict mypy,
development DB upgrade and Alembic drift check passed. `uv build --wheel` passed; installation
into an isolated temporary package directory and execution outside the checkout verified the
new packaged migration graph, permission catalog, PostgreSQL/Redis readiness and audit trigger.
The existing Starlette/httpx deprecation warning remains; no checks were disabled.
Web files, dependency locks, Docker and CI configuration did not change in this slice;
container startup and remote Actions remain unverified as recorded for Phase 1.

Schema notes: legacy creation timestamps represent migration time. Audit targets are retained
polymorphic UUIDs; actor links are restrictive. Audit immutability applies to ordinary DML,
not privileged schema maintenance/TRUNCATE. Downgrade removes audit/state fields and retains
permission/grant data; it is not a safe production rollback. No business tables, customer UI,
provider calls or payment Mini App changes were added.

## Phase 2-A.2 evidence

This slice contributes backend evidence to **Q47, Q48, Q52, Q53, Q54, Q58 and Q64**;
none of these full product requirements is complete. It starts from merged main
`9f430b3`, reuses Phase 2-A.1 identities, RBAC and audit, and adds no customer flows.

| Capability | Status | Evidence |
| --- | --- | --- |
| Server-side admin sessions | Verified | Dedicated `admin_sessions` table; 256-bit random opaque credentials with admin-only prefix; only SHA-256 digests persisted; UTC creation/expiry/revocation; invalid, expired, revoked, unknown and inactive actors denied |
| Authentication / authorization separation | Verified | Cookie resolves the server-side principal; current permission checks reuse existing access layer; owner wildcard remains scoped; changed role memberships/grants apply immediately to old sessions |
| Protected session API | Verified | `GET /admin/session/current` validates and resolves the principal; `POST /admin/session/logout` revokes current session; `DELETE /admin/session/{session_id}` requires existing `admins.manage`; no issuance or identity-linking HTTP endpoint |
| Browser transport / CSRF foundation | Verified | `__Host-flexvpn_admin_session`, Secure, HttpOnly, SameSite=Strict, Path=/, no Domain; absolute expiry; no-store responses; exact HTTPS Origin plus `X-FlexVPN-CSRF: 1` required for mutations; explicit credentialed CORS allowlist; customer cookies/bearer/ID claims rejected |
| Verified ingress handoff | Verified (internal contract only) | `VerifiedAdminPrincipal` → `create_admin_session` in caller-owned transaction → `set_admin_session_cookie`; raw IDs/type mismatches, non-admin and inactive principals rejected; no external proof-verification claim |
| Session audit integration | Verified | Creation/logout/revocation use existing append-only writer in the action transaction; rollback restores both; eight concurrent revocations record one event; no secrets/payloads in audit |
| Migration `0003_admin_sessions` | Verified | Builds on `0002_identity_access_audit`; digest uniqueness/format, admin FK, required UTC timestamps, expiry/revocation constraints and lookup/expiry indexes; seeded upgrade, downgrade/re-upgrade, retained security audit history and Alembic drift checks |
| External administrative login | Pending | Spec does not define its proof or transport; no invented Telegram login, credential exchange, public issuer, or development bypass |
| Admin dashboard integration | Pending | Existing web shell unchanged; login UI, management screens and audit viewer are later work |

Ingress contract: only trusted server code that has independently verified the external
proof may construct `VerifiedAdminPrincipal` for an existing active admin. The dataclass
does not verify identity. A future Telegram verifier must reuse `identity.py` linking
after source verification; it must never turn a public ID/username/role payload into this
handoff. Issue within a transaction using the configured session lifetime, and publish
only the HttpOnly cookie after transaction success. No session credential belongs in JSON,
JavaScript, URLs, logs or customer transports.

Operator settings: `FLEXVPN_ADMIN_SESSION_ORIGINS` is a JSON list of exact HTTPS origins
(empty by default, denying mutations); `FLEXVPN_ADMIN_SESSION_LIFETIME_SECONDS` defaults to
28,800 and validates 60..86,400 seconds. Cookies are always Secure; local authenticated
browser testing requires HTTPS. SameSite=Strict requires the admin app and API to be
deployed on the same HTTPS site (same origin or sibling subdomains). The CSRF header is
a fixed non-secret request marker, combined with exact Origin checking and CORS preflight;
no reusable session credential is exposed to browser JavaScript. Production domains/TLS
and external login verification are still pending.

Downgrade destroys sessions but retains append-only audit rows. The restored Phase 2-A.1
audit checks use PostgreSQL `NOT VALID` to preserve newer historical event codes while
enforcing old codes for new rows. Re-upgrade validates the expanded catalog. Audit trigger
and actor constraints are never disabled; this is maintenance, not a production rollback.

Focused validation: **70 passed, 0 skipped, 0 failed** across session/security, settings,
migration, existing access and audit tests on native PostgreSQL 17.11 / Redis 8.0.2.
Complete backend suite executed once at the final checkpoint: **112 passed, 0 skipped,
0 failed** (57 existing tests plus 55 session/security/settings/migration regressions).
Frozen `uv sync --frozen` passed. Commands from `backend`: `.venv/bin/pytest -q --tb=short`
(focused run selects `test_admin_sessions.py`, `test_admin_session_settings.py`,
`test_admin_session_migration.py`, `test_access.py`, `test_audit.py` under `tests/`);
`.venv/bin/ruff check .`, `.venv/bin/ruff format --check .`, `.venv/bin/mypy src`;
`.venv/bin/alembic check`, `.venv/bin/alembic downgrade base`,
`.venv/bin/alembic upgrade head`, then `.venv/bin/alembic check` all passed on the
dedicated `flexvpn_test` database. `uv build --wheel` and isolated wheel installation
outside the checkout verified session imports, packaged migration head, protected API
and actual PostgreSQL/Redis readiness. The existing Starlette/httpx warning remains.

Local CI web gates passed: `npm ci`, `npm run lint`, `npm run typecheck`, both production
builds via `npm run build`, and `docker compose config --quiet`. Web source, dependency
locks and CI are unchanged. Container smoke/build remains blocked by the previously
recorded registry `Forbidden`; pulls were not retried. Remote Actions, external login
verification and deployed HTTPS remain unverified.

## Phase 2-B evidence

Starts from merged main `21293e4` (PR #2). Backend evidence contributes to **Q09–Q11, Q48,
Q50, Q52–Q54, Q62/Q64, F08 and F21**; complete Telegram/admin interfaces and financial
reporting remain outstanding. No full Q/F requirement is marked complete.

| Capability | Status | Evidence |
| --- | --- | --- |
| Catalog hierarchy | Verified | `ProductCategory` → `Product` → `ProductVersion`; internal UUIDs, restrictive FKs, category description/order, category/product names/states and UTC timestamps; PostgreSQL creation/constraint tests |
| Versioned base pricing | Verified | Immediate publication with monotonically increasing per-product version number; positive duration days/traffic bytes/selling rials, nonnegative integer cost-per-GB rials; strict API integer validation and storage bounds; no float money or authoritative toman conversion |
| Snapshot immutability | Verified | Published terms, availability, identity and creation time cannot change through ORM or bulk DML; PostgreSQL trigger tests cover every snapshot field; new terms create a new UUID/version; historical authorized reads retain exact terms |
| Current selection | Verified | Product-row locks serialize numbering/selection; partial unique index enforces at most one current snapshot; resolver checks category, product and version availability together; eight concurrent publications preserve history and leave one current version |
| Availability / retention | Verified | Available, disabled and archived category/product states; permanent archival; no DELETE path and DB triggers prohibit ordinary DELETE on all three tables; disabled/archived records do not resolve as purchasable |
| Admin service/API boundary | Verified | `catalog.py` and `/admin/catalog` primitives reuse server-side sessions, live RBAC and existing cookie/Origin/CSRF checks; four granular `catalog.read/manage` and `pricing.read/manage` permissions; denied, granted, revoked and owner access tested |
| Audit integration | Verified | Existing append-only stream records category/product creation/metadata/state changes, publication and version selection/withdrawal; selection events reference the published/reselected snapshot or the product for explicit withdrawal; catalog mutations and events roll back together |
| Migration `0004_catalog_pricing` | Verified | Next revision after `0003_admin_sessions`; constraints/indexes/immutability triggers; seeded upgrade preserves identities, sessions and grants; repeat upgrade, retained audit on downgrade/re-upgrade and Alembic drift checks |
| Provider mapping / operations | Deferred | Existing provider protocol has no persisted catalog reference to reuse. Product-provider/group/node mapping, actual PasarGuard semantics and provisioning belong to Phase 2-C; no provider calls or credentials added |
| Interface and checkout integration | Deferred | No dashboard UI, Telegram flows or payment Mini App changes; backend services are authoritative; future orders/subscriptions must persist the exact selected version UUID |

Publication has no editable draft stage: each inserted version is a published immutable
snapshot, and `created_at` is its publication time. Only `is_current` selection metadata
may change. Publishing an available version supersedes the previous selection; publishing
a disabled/archived version withdraws it. Re-selecting an existing available snapshot or
withdrawing selection is explicit and audited. Historical snapshots need not remain
selectable to be readable. Category/product disablement immediately gates resolution;
archival is permanent. Product identity/category remain stable, with commercial terms
stored exclusively in versions. Cost may explicitly be zero; retail price, duration and
traffic must be positive. Cost/profit calculations and recognition/rounding policy are
not implemented.

API primitives: category list/create/details/state; products within a category
list/create and product details/state; version publish/list, current resolve, exact
historical read and selection/withdrawal. These endpoints require existing authenticated
admin sessions; internal category/product/current resolver helpers are available to
future trusted bot ingress. `catalog.read` covers category/product metadata; `pricing.read`
covers current/historical terms including cost basis; the corresponding manage grants
control mutations. Unavailable metadata is retained and can be listed explicitly by
an authorized reader. There is no public catalog, checkout or version edit/delete endpoint.

Focused validation: **77 passed, 0 skipped, 0 failed** via
`TEST_DATABASE_URL=<dedicated *_test URL> .venv/bin/pytest -q tests/test_catalog.py tests/test_catalog_migration.py --tb=short`.
The complete backend suite ran once at the final checkpoint: **189 passed, 0 skipped,
0 failed**, including all 112 existing Phase 1/2-A tests, against native PostgreSQL 17.11
and Redis 8.0.2. `.venv/bin/ruff check .`, `.venv/bin/ruff format --check .`,
`.venv/bin/mypy src`, `.venv/bin/alembic check`, downgrade to base, upgrade to head and
repeat drift check passed. The existing Starlette/httpx deprecation warning remains.
`npm run lint`, `npm run typecheck`, both builds via `npm run build`, and
`docker compose config --quiet` passed. The build initially hit a sandbox subprocess
output failure; repeating with the execution permission needed by subprocesses passed
without code/dependency changes. Registry pulls/container startup were not retried and
remain blocked by the previously recorded `Forbidden`. Web source, dependency locks,
Compose and CI configuration are unchanged.

Schema maintenance downgrade destroys catalog tables while retaining permission grants
and append-only catalog audit history using `NOT VALID` checks, following previous
migration conventions; this is not a production rollback. Re-upgrade validates the expanded
audit codes. Immutability/retention guards cover ordinary DML, not privileged schema
maintenance or TRUNCATE. At the Phase 2-B checkpoint, subscriptions/trials were still pending. Phase 2-C below
adds those foundations; orders, checkout, payments, wallet, ledger, reseller prices,
discounts, campaigns, refunds, SMS and receipts remain unimplemented.

## Phase 2-C evidence

Base: merged main `12471fc04d1d914f62c291641cc22d3a58d5063c`; fetched origin and
verified `b5ac9e964c9e588eb5af4481997afb1624470cb9` as an ancestor before editing.
Stale Phase 1 workspace changes were preserved in a local Git stash and not reapplied.
This slice contributes backend evidence to **Q12/Q13/Q15, Q17–Q20, Q48/Q50/Q52–Q54,
Q62/Q64 and F22**. Full customer/admin interfaces and provider-backed lifecycle remain pending.

| Capability | Status | Evidence |
| --- | --- | --- |
| Subscription identity/lifecycle | Verified (domain only) | `Subscription`, `SubscriptionEvent`, centralized transition validation and restrictive DB guard; paid/trial kind stays separate from provisioning/on_hold/active/expired/disabled/error; stable UUID/user/provider account/group references, confirmed term and UTC timestamps |
| Immutable entitlement history | Verified | `SubscriptionTerm` holds initial/renewal/trial grant, exact catalog version/mapping where applicable, durable source UUID, granted/carried/resulting bytes, duration, effective time, intended renewal expiry and observation reference; DB rejects ORM/bulk UPDATE and DELETE |
| Active renewal intent | Verified (domain only) | Subscription row lock plus one-unresolved-operation index; 12 decimal GB + 50 decimal GB = 62 GB; new expiry is effective time + 30 elapsed UTC days; remaining days are never added; confirmed term/expiry stay unchanged until a trusted verified success |
| First VPN-use handoff | Verified (internal contract only) | Extends the existing provider boundary with `VerifiedFirstConnection`; matches subscription/connection/account and applicable confirmed term, records immutable evidence event; on_hold activation/expiry remain NULL until this handoff; public claims, URL/config routes and ordinary admin reads cannot activate |
| Usage/history/freshness | Verified (no polling) | `UsageSnapshot` is append-only, records provider observation and local recording time, fresh-until, opaque reference, remaining and optional used bytes; latest confirmed observation resolves by observation/recorded time; errors/staleness preserve last confirmed data; automated observations add no admin audit noise |
| Provider configuration | Verified (metadata only) | `ProviderConnection`, `ProviderGroup`, `ProductProviderMapping`; HTTPS endpoint without credential/query/fragment, logical secret reference only, no secret resolution or live calls; partial unique index permits at most one enabled PasarGuard master; disabled connection/group/mapping gates new work |
| Historical mapping safety | Verified | Exact product-version and stable group target; target IDs cannot be rewritten; disable old mapping and create a new mapping; existing terms/subscriptions retain their old targets; catalog snapshots and earlier migrations remain untouched |
| Provider operations/history | Verified (intent only) | `ProviderOperation` and append-only `ProviderOperationEvent`; provision/renew/disable intents, unique durable business UUID, immutable entitlement reference, pending/running/succeeded/failed/uncertain status and timestamps; event history retains sanitized error codes; terminal operation rows cannot be rewritten |
| Uncertain result protection | Verified (domain only) | Uncertain work cannot restart or admit another additive intent for the subscription; trusted explicit reconciliation is required before success or confirmed non-application/failure; no worker, retry delivery, general idempotency layer or outbox is implemented |
| Trials/allowance | Verified (domain only) | `TrialPolicy` versions configurable enabled/traffic/duration/lifetime-per-user allowance; `TrialGrant` retains version and allowance snapshot; user-row lock across policies plus unique user/issuance number and allowance CHECK prevent concurrent/duplicate oversubscription; trials provision only as local intent and follow the same first-VPN-use rule |
| Admin API/access/audit | Verified | `provider_config.py`, `subscriptions.py`, `subscription_api.py`; existing admin cookies, exact Origin/CSRF, session revalidation, owner wildcard and six subscriptions/trials/providers read/manage permissions; bounded history lists, configuration management, local trial issuance and disable intent; all administrative mutations use the existing transaction-bound append-only audit |
| Migration `0005_subscriptions_provider` | Verified | After `0004_catalog_pricing`; eleven domain/config/history tables, restrictive/composite ownership FKs, uniqueness, value/time checks, indexes and retention guards; seeded main data retains catalog bytes/prices/timestamps, identities, sessions, permissions and audit; repeat upgrade, downgrade/re-upgrade and drift checks |

API primitives are admin-only: provider connection list/create/details (including enabled state),
connection groups list/create and group details; version mapping list/create/enable;
trial policy list/create/details, retained grants list and local issuance; subscription list
and exact read, terms/usage/state history; provider operation and status history inspection;
subscription disable **intent**. No HTTP path accepts first-use/usage/provider-success evidence,
executes provider calls, creates paid subscriptions, renews services, or manually changes
provider-operation outcomes. Internal future fulfillment primitives resolve an available regular
catalog version and preserve its exact immutable UUID. Later order integration must retain its
selected version and supply a durable source identity; no order fulfillment is claimed here.

Trusted observation types are internal handoffs, not proof verifiers. A later integration must
independently verify actual VPN use, account identity and the exact operation intent before
constructing them. URL fetches, bot views, web visits and config imports supply no such evidence.
Initial/trial term effective time records the grant; first-use history records actual activation.
The confirmed term UUID plus activation/event history reconstructs the confirmed entitlement.
Usage `fresh_until` bounds freshness even if the last sync outcome still says fresh; renewal
checks both that timestamp and sync status. Late observations cannot displace a newer confirmed
sync watermark. Provider counters and simultaneous usage changes must be translated/reconciled
by the future adapter, rather than guessing additive counter updates in the domain.

Validation on native **PostgreSQL 17.11 / Redis 8.0.2**, with frozen dependencies:
- Focused Phase 2-C tests: **108 passed, 0 skipped, 0 failed**. Final targeted run including
  the amended existing route-security test: **109 passed, 0 skipped, 0 failed**.
- Complete suite executed **once**: **295 passed, 0 skipped, 2 failed** out of 297.
  Both were test assertions: the old HTTP route inventory omitted the new protected admin
  primitives, and the new duration test subtracted same-zone timestamps as local wall time
  across DST. The route inventory was extended while adding authentication rejection checks
  for every management method, and the duration assertion now compares UTC instants.
  Both corrected cases passed in the 109-test targeted run. The complete suite was not
  repeated, honoring the requested one-run limit; no passing full-run result is claimed.
- Commands: `.venv/bin/pytest -q tests/test_subscriptions.py tests/test_subscription_migration.py
  --tb=short`; final targeted run also selects
  `tests/test_admin_sessions.py::test_customer_cookie_headers_and_payloads_cannot_authenticate`;
  sole full run `.venv/bin/pytest -q --tb=short`, with dedicated `TEST_DATABASE_URL` ending `_test`.
- `.venv/bin/ruff check .`, `.venv/bin/ruff format --check .`, `.venv/bin/mypy src` passed.
- `.venv/bin/alembic check`, downgrade to base, upgrade to head and repeat drift check passed;
  seeded Phase 2-B upgrade/downgrade retention is also covered by the focused migration test.
- `uv build --wheel` and isolated wheel installation/imports outside the checkout passed,
  including packaged migration head, admin OpenAPI registration and actual DB/Redis readiness.
- `npm ci`, `npm run lint`, `npm run typecheck`, both builds via `npm run build`, and
  `docker compose config --quiet` passed. Web source, locks, Compose and CI remain unchanged.
- Existing Starlette/httpx deprecation warning remains. Container startup/build remains blocked
  by the recorded registry `Forbidden`; registry pulls were not retried. Remote Actions was not run.

Downgrade is destructive schema maintenance, not a production rollback: Phase 2-C tables are
removed, while preexisting catalog/user/session/grant data and append-only audit remain.
Restored audit checks use `NOT VALID` to retain newer event codes; re-upgrade validates the
expanded catalog. Immutability guards cover ordinary DML, not privileged DDL/TRUNCATE.

**Explicitly deferred:** live PasarGuard API integration/provisioning/provider renewals;
verified counter semantics; actual first-connection detection; provider-backed on_hold/expired
renewal; counter/usage races during renewal; provider/group migration during renewal;
URL rotation unless verified supported; synchronization worker/polling; general idempotency;
outbox delivery; payment/order fulfillment. Phase 2-D ledger foundation, general
idempotency/outbox and private file storage remain. External admin login proof/transport,
admin/role management handlers, audit viewer and complete interfaces remain separately scoped
work. Customer Mini App stays payment-only and Telegram remains the service UI boundary.

## Per-requirement delivery map

No full Q/F feature is marked Verified just because its shell or design exists. In progress
means Phase 1 supplies part of the foundation; the acceptance gate remains outstanding.

| ID | Component | Phase | Status | Remaining verification gate |
| --- | --- | --- | --- | --- |
| Q01 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| Q02 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q03 | Payment-only Mini App boundary | 3, 4, 6 | In progress | Verified bot order handoff; no customer dashboard or account views |
| Q04 | UI and client integration | 4, 5, 6 | In progress | Persian RTL, responsive views, graphics and verified fallbacks |
| Q05 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q06 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q07 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| Q08 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q09 | Admin catalog and configuration | 2, 5 | In progress | Backend catalog/version snapshots verified in Phase 2-B; admin UI and Telegram selection pending |
| Q10 | Admin catalog and configuration | 2, 5 | In progress | Backend catalog/version snapshots verified in Phase 2-B; admin UI and Telegram selection pending |
| Q11 | Admin catalog and configuration | 2, 5 | In progress | Backend catalog/version snapshots verified in Phase 2-B; admin UI and Telegram selection pending |
| Q12 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | First-VPN-use domain handoff/on_hold NULL timestamps verified; real provider detection and Telegram pending |
| Q13 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | Immutable active-renewal intent carries bytes and resets duration; provider mutation/edge cases and order/bot flow pending |
| Q14 | Subscriptions / PasarGuard | 2, 3, 4, 5 | Not started | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q15 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | Versioned policy/grant snapshots and concurrent allowance verified; provider provisioning and customer trial flow pending |
| Q16 | Subscriptions / PasarGuard | 2, 3, 4, 5 | Not started | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q17 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | Existing provider boundary extended with internal verified observations; live PasarGuard adapter pending |
| Q18 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | Database partial unique index enforces one enabled PasarGuard master; live integration pending |
| Q19 | Admin catalog and configuration | 2, 5 | In progress | Authenticated immutable-target group/version mapping API verified; nodes/templates and dashboard pending |
| Q20 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | Append-only confirmed usage/freshness/history verified; bot rename/display and supported URL rotation pending |
| Q21 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q22 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q23 | Payment-only Mini App boundary | 3, 4, 6 | In progress | Verified bot order handoff; no customer dashboard or account views |
| Q24 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q25 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q26 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q27 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q28 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q29 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q30 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q31 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q32 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q33 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q34 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q35 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q36 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| Q37 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q38 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q39 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q40 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q41 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q42 | Telegram / identity | 2, 4 | In progress | Identity persistence/linking verified; authenticated bot ingress and native account flows remain |
| Q43 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| Q44 | Support / notifications | 4, 5 | Not started | Assigned tickets, media, direct messages and rate-limited segmented broadcasts |
| Q45 | Subscriptions / PasarGuard | 2, 3, 4, 5 | Not started | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q46 | Campaigns / gifts / lotteries | 3, 5 | Not started | Configured eligibility, atomic redemption and auditable grants/draws/cancellation |
| Q47 | Admin / access / reports | 2, 5 | In progress | Admin session boundary verified; external login, dashboard and exports remain |
| Q48 | Admin / access / reports | 2, 5 | In progress | Authenticated session revocation and live RBAC verified; owner role editor and UI visibility remain |
| Q49 | Admin / access / reports | 2, 5 | Not started | Authenticated action/visibility permissions, correct dashboard and exports |
| Q50 | Admin catalog and configuration | 2, 5 | In progress | Catalog/pricing API verified; other configuration, admin UI and bot integration pending |
| Q51 | Support / notifications | 4, 5 | Not started | Assigned tickets, media, direct messages and rate-limited segmented broadcasts |
| Q52 | Admin / access / reports | 2, 5 | In progress | Session actions integrate append-only audit; history search and CSV/XLSX exports remain |
| Q53 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q54 | Operations / release gates | 1, 2, 7 | In progress | Audit retention constraints verified; wider record retention, privacy and backup/restore remain |
| Q55 | Operations / release gates | 1, 2, 7 | Not started | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q56 | Admin catalog and configuration | 2, 5 | Not started | Admin changes drive bot behavior; preserve historical policy/price versions |
| Q57 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q58 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q59 | Operations / release gates | 1, 2, 7 | Not started | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q60 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q61 | Architecture / scope | 1, 2, 7 | Not started | Modular internal services; no unrelated AI or public API; full requirement audit |
| Q62 | Architecture / scope | 1, 2, 7 | In progress | Modular internal services; no unrelated AI or public API; full requirement audit |
| Q63 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q64 | Architecture / scope | 1, 2, 7 | In progress | Modular internal services; no unrelated AI or public API; full requirement audit |
| F01 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F02 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F03 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| F04 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F05 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F06 | Payment-only Mini App boundary | 3, 4, 6 | In progress | Verified bot order handoff; no customer dashboard or account views |
| F07 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| F08 | Admin catalog and configuration | 2, 5 | In progress | Backend catalog/version snapshots verified in Phase 2-B; admin UI and Telegram selection pending |
| F09 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F10 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F11 | Payment-only Mini App boundary | 3, 4, 6 | In progress | Verified bot order handoff; no customer dashboard or account views |
| F12 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F13 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F14 | UI and client integration | 4, 5, 6 | In progress | Persian RTL, responsive views, graphics and verified fallbacks |
| F15 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| F16 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| F17 | Payment-only Mini App boundary | 3, 4, 6 | Not started | Verified bot order handoff; no customer dashboard or account views |
| F18 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| F19 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| F20 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| F21 | Wallet / economics / resellers | 2, 3, 5 | In progress | Immutable cost-per-GB rial snapshot verified; profit recognition and reporting pending |
| F22 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | Pure active-renewal intent: 12+50 GB=62 GB and expiry=effective time+30 days verified; provider integration pending |
| F23 | Refunds | 3, 5 | Not started | Server eligibility, source-card verification, manual payout and accounting reversals |
| F24 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| F25 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |

## Added clarification requirements

- I01/I02: wizard and owner bootstrap verified locally; actual token authenticity, server
  deployment, DNS and TLS remain untested.
- I03: In progress. Catalog/versioned pricing API is verified in Phase 2-B; broader
  configuration, admin screens and Telegram consumption remain Phase 2/4/5 work.
- I04: In progress. Current payment shell has no forbidden customer views; functional
  order handoff, receipt upload and status are Phase 3/4.

## Concrete remaining dependencies

- Registry-enabled host: build images and run the complete Compose startup and wizard.
- PasarGuard: version, authoritative schema and authorized test account; confirm first
  connection, counter semantics, atomic renewal and recovery from uncertain outcomes.
- Payment: forwarding app authentication/message contract, synthetic bank formats and
  destination mapping, late-payment grace; platform compatibility before live Mini App checkout.
- Finance: approve commission base, bonus transfer/refund policy, uplift and cost/profit
  recognition before implementing those rules.
- Production: target resources, domains, securely supplied credentials, backup destination
  and retention. None is needed to continue backend development with local fixtures.

Phase 2-A.1 and Phase 2-A.2 session primitives are complete. External login proof/transport
needs an approved contract; admin/role management handlers, audit viewer and admin UI remain.
Phase 2-B catalog/versioned base pricing and Phase 2-C subscription/trial/provider
foundations are complete within their scoped backend boundaries. The remaining Phase 2
slice is Phase 2-D ledger foundation, idempotency/outbox and private file storage. Broader configuration and admin
interfaces remain later scoped work.
Full financial and lifecycle tests are outstanding because their modules do not exist yet.

Foundation review conclusion: ready for Phase 2 development after the documented corrections.
Container deployment verification is still outstanding; see [PHASE1_REVIEW.md](PHASE1_REVIEW.md).
