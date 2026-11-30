# Phase 2 exit audit — 2026-10-01

## Baseline

- Audited freshly fetched `origin/main`: **052d0431ef3c97c5c04aac08e126738f003d0d41**.
  Local main matched it and the working tree was clean before creating
  `chore/phase2-exit-audit`. Main receives no audit changes.
- Repository: `azumirax/flexvpn.` (trailing dot), the attached remote explicitly confirmed
  by the owner after `azumirax/flexvpn` returned 404. Fetch and ff-only pull succeeded.
- All expected implementation commits passed `git merge-base --is-ancestor <sha> origin/main`:

| Phase | Commit | Result |
| --- | --- | --- |
| A.1 | a6becb0dafab1c3a9c027953aad77390a953c365 | PASS |
| A.2 | d854da255ead4339fb94d5d16fd3360ac1cfc46f | PASS |
| B | b5ac9e964c9e588eb5af4481997afb1624470cb9 | PASS |
| C | c6c7bbb4fb0a34eb05235d3d38f33e96ba87d291 | PASS |
| D | 69d5248348c89de33fbd230c51a23cb16f3e01b9 | PASS |

- One linear Alembic chain: `0001_foundation` → `0002_identity_access_audit` →
  `0003_admin_sessions` → `0004_catalog_pricing` → `0005_subscriptions_provider` →
  **0006_core_reliability**, the sole head. No migration/model/code/test changes.

## Integrated findings

Read AGENTS.md, FLEXVPN_SPEC.md and the full traceability register; inspected Phase 2
models/services/APIs, all six migrations, regression tests, settings, packaging and CI.
Paths below are relative to `backend/src/flexvpn`; tests are in `backend/tests`.

| Area | Finding and evidence |
| --- | --- |
| Identity/RBAC | PASS — `identity.py`, `access.py`, `bootstrap.py`: internal user UUID, stable numeric Telegram ID, optional mutable username, serialized linking; fresh server-side grants/active flags; owner wildcard requires installed owner, owner role and known permission. `test_identity.py`, `test_access.py`, `test_bootstrap.py` cover races, revocation and bootstrap audit. |
| Admin auth/session boundary | PASS within internal scope — `admin_sessions.py`, `admin_auth.py`: only trusted internal issuance; no public issuer/linking/login route. Credentials are random, digest-only in DB, expiring/revocable; customer cookies/IDs/bearers cannot authenticate. Secure HttpOnly host cookie, strict SameSite, exact HTTPS Origin/CSRF and explicit CORS; mutations/audit roll back together. `test_admin_sessions.py` also exercises every protected management route. Telegram initData verification is deferred and must precede a public issuer; the handoff dataclass does not verify proof. |
| Catalog/versioned pricing | PASS — `catalog.py`, `catalog_api.py`, migration 0004: category/product/version hierarchy, immutable integer-rial price/cost and byte/duration snapshots, serialized version selection, archival/availability and retained history. Provider mappings belong to Phase 2-C. `test_catalog.py` covers historical immutability, RBAC/audit, races and rollback. |
| Subscriptions/trials | PASS within domain scope — `subscriptions.py`, migration 0005: paid/trial kind separated from state, immutable terms/usage/events, confirmed provider evidence matched to account before activation; no URL-fetch activation endpoint. Active renewal replaces time with effective time + duration and carries confirmed remaining bytes. User-row lock plus unique lifetime issuance numbering protects configured trial allowance across policies. `test_subscriptions.py` covers concurrency, stale usage and 12+50 GB=62 GB with duration reset. Generic allowance permits limits above one; verified customer trial flows remained deferred at this audit; the later approved per-TestOffer claim/reset contract is in FLEXVPN_SPEC.md §2.1. |
| Provider operations | PASS — immutable durable business UUID, one unresolved operation per subscription, pending/running/succeeded/failed/uncertain transitions and append-only events. Running/uncertain operations cannot restart; uncertain results require explicit reconciliation. Trusted observation types are internal contracts. No live endpoint, quota translation or provider call is guessed. |
| Ledger | PASS — migration 0006 PostgreSQL entry trigger independently rejects unbalanced posting/direct posted insertion; every line mutation writes/locks its draft parent via `line_revision`, serializing with posting and aborting stale repeatable-read snapshots. Posted rows/lines are immutable; reversals must exactly offset posted originals, with unique reversal identity; corrections preserve history. `test_ledger.py` includes raw SQL bypass, both isolation levels, opposite race ordering and rollback. No ledger mutation HTTP endpoints or network calls under financial locks. |
| Idempotency | PASS — `idempotency.py`: PostgreSQL scope/key uniqueness, sorted JSON SHA-256 fingerprint, locked durable outcome and nested rollback; concurrent effects execute once locally. Persisted in-progress/failed/uncertain outcomes cannot be stolen/retried blindly. Result UUID/type is a trusted caller's durable reference, not a generic FK. Provider scopes are rejected and lookup reuses Phase 2-C identity. `test_idempotency.py` includes concurrent rollback/retry and ledger+outbox atomicity. |
| Outbox | PASS — `outbox.py`: immutable identity/aggregate/payload/timestamp intent committed with business changes; SKIP LOCKED claims, durable attempts/errors, leases and token-fenced acknowledgement after short claim transactions. `test_outbox.py` covers competing claims, recovery and stale workers. Delivery is explicitly at-least-once; consumers must deduplicate. |
| Private storage | PASS — `storage.py`: process-owned 0700 root outside public paths, opaque UUID file IDs/keys, no-follow directory walking, rejected absolute/traversal keys, atomic/fsynced publication and metadata size/type/SHA-256. Reads verify actual bytes; deletion first commits an unavailable tombstone and is resumable. `test_storage.py` covers collisions, symlink/hardlink/special-file attacks, tampering and failure boundaries. No public download route. Business callers must authorize IDs; retention/orphan cleanup is deferred. |
| Migration chain | PASS — empty DB upgrade, metadata drift check, base downgrade/re-upgrade and repeated drift check executed. All Phase 2 functions/triggers absent at base; six Phase 2-D guards restored at head. Existing seeded migration tests verify identity, grants, audit, catalog and provider-history retention at scoped downgrade checkpoints. Downgrades are destructive disposable maintenance, requiring archives/recovery planning for real data. |
| Cross-module consistency | PASS within Phase 2 scope — shared user/admin identity, UUID references, timezone-aware timestamps, integer rials/bytes; composite FKs bind confirmed term/usage/operation/grant to its subscription/user and mapping to version. No cascade-delete history policy, future business imports or live provider network work. Management mutations reuse sessions/RBAC and transaction-bound append-only audit. Environment runtime settings, bootstrap manifest and DB catalog/provider settings have separate ownership. |
| Requirements/spec sync | CORRECTED — obsolete late auto-settlement, refund AND/OR, encrypted-ZIP requirement, generic admin login and stale health-only/API/session status wording removed. Approved funding/referral/renewal/gift/deletion/timeline/global-switch/settings/backup decisions are mapped to canonical spec sections as PLANNED/DEFERRED, with no full Q/F feature promoted to complete. |

## Corrections, blockers and deferred work

Corrections are documentation only: FLEXVPN_SPEC.md, REQUIREMENTS_TRACEABILITY.md,
IMPLEMENTATION_STATUS.md, README.md and ARCHITECTURE.md. No Phase 2 implementation defect
requiring a localized code fix or new migration was found. **No Phase 2 code/schema blocker.**

Deferred: all orders/payment attempts/settlement, wallet funding/transfers/holds, bank SMS,
receipt review, refunds/referrals/resellers/gifts/promotions/profit reporting, auto-renew,
Telegram customer flows/test-offer verification (later contract: spec §2.1), admin initData verifier/role management/UI,
service labels/deletion/timeline, typed business configuration, live PasarGuard operations/
first-use/counter reconciliation, dispatchers, business file authorization/retention/orphan
cleanup, backup/restore workers and production release/load/deployment gates. Future order
fulfillment must retain its quoted exact version; the current internal catalog-selection
primitive is not an order fulfillment API. No Phase 3 implementation was begun.

## Validation evidence and exit

Native PostgreSQL **17.11**, Redis **8.0.2**, Python **3.12.14**, uv **0.12.19**,
Node **24.19.0**, npm **11.9.0**; frozen backend/web dependencies installed once because
this workspace had neither environment. CI/README commands were used.

- PASS: `ruff check .`, `ruff format --check .` (50 files), `mypy src` (31 source files).
- PASS: `alembic heads`, empty `upgrade head`, `check`, `downgrade base`, function/trigger
  removal inspection, `upgrade head`, `check`, restored guard/head inspection. All DB work
  used the disposable `flexvpn_test` database; migrations 0001–0006 remain untouched.
- PASS: `uv build --wheel`, isolated no-dependency wheel installation, imports and packaged
  sole head plus live DB/schema/Redis readiness outside the checkout. Editable test environment
  was preserved; dependency locks were unchanged.
- PASS: `npm run lint`, `npm run typecheck`, `npm run build` (both apps),
  `docker compose config --quiet` as required by canonical CI.
- Final complete suite command from `backend`:
  `TEST_DATABASE_URL=postgresql+psycopg://flexvpn@127.0.0.1:5432/flexvpn_test .venv/bin/pytest -q --tb=short`.
  It is run once after every file in this report tree is final. Its observed passed/failed/
  skipped counts are recorded in the audit commit message and final task response so this
  report needs no post-suite edits. Acceptance requires zero failures and zero skips.
- Environment limitation: the one attempted `postgres:17.11-alpine` pull returned Docker
  Hub `toomanyrequests` (unauthenticated rate limit), not the previously recorded `Forbidden`.
  No repeated registry attempts; image build/full Compose startup remain unverified.
  Native services were unpacked into temporary storage. Remote Actions, production systems,
  real Telegram credentials and live provider integration were not exercised.

**Code-review exit verdict: the Phase 2 foundation is ready to enter Phase 3**, subject to
the sole final suite passing as recorded in the audit commit. Container boot and later
external/business acceptance remain release gates. No merge, deployment or Phase 3 work
is authorized by this report.
