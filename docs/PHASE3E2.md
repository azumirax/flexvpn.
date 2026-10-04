# Phase 3-E.2 — controlled PasarGuard provisioning

Status: locally and live verified; container validation blocked locally; not merged or deployed.
Base main: `57ddee0bd4367278f9f197cffd19026a856ca370`, verified against GitHub's live
main. The workspace initially had a stale `origin/main` ancestor, `4007011129c2f56f8e88d0c227aab95f0d49dacb`.
Branch: `feat/phase3-e2-pasarguard-live-provisioning`.
Upstream: official Panel v5.4.1, `b56ffe369f542152c52c69733205baeaf3f6e4cd`.

Requirements: Q12/Q13/Q15–Q21/Q42/Q48/Q50/Q52–Q54/Q58/Q62/Q64 and F08/F10/F13/F22,
plus the E.2 owner handoff and explicit clarification replies. This is a scoped
integration; no full-product completion or deployment is claimed.

## Owner decisions

- Persist service-term duration as positive seconds; backfill days × 86400. Keep
  commercial/catalog/order inputs day-based. Admin term responses include canonical
  `duration_seconds`, with exact `duration_days` or null for technical sub-day terms.
- Disable/re-enable preserves provider quota/expiry. Block exhausted-user re-enable.
  Reverse active → On Hold exists only in the controlled harness, never as an Admin
  or customer pause feature.
- Manual Admin services deduct no wallet funds and create no paid order/hold.
  Reserve finite stock at acceptance, consume after verified success, release after
  definitive failure, retain while uncertain.
- First qualifying observed traffic time is observed activation, not an exact
  session-start timestamp. Synchronize provider-confirmed expiry; no live fallback.
- E.2 is API-only. Group selector UI, browser sign-in and final Admin redesign are deferred.
- Ordinary paid purchase/renewal provider dispatch is explicitly deferred by the owner.

## Integration

Provider-specific HTTP remains in `providers/pasarguard.py`. API-key authentication
uses `X-Api-Key`; no username/password authentication is needed. Runtime credentials
may be opaque injected placeholders and are only resolved at the outbound boundary.
Reads have bounded retries; mutations never automatically retry. Lost responses,
malformed write responses and transient write failures require reconciliation.

`provisioning.py` consumes immutable TestGrants through the existing TestGrantOperation,
ProviderOperation and outbox mechanisms. A retained binding freezes the panel, real
Group ID, unique deterministic provider username and ownership marker before any
external create. Recovery first looks up that identity and verifies ownership. All
subsequent account access uses the real positive provider ID. A per-subscription
session advisory mutex prevents overlapping provider work; no financial transaction
lock is held over provider HTTP. Existing short transactions, audit and outbox leases
remain authoritative.

Group refresh reads every bounded page, retains real IDs scoped to the connection,
marks disappeared Groups unavailable, and records origin/time. Old manual Group-write
API routes reject requests. Cached Groups never authorize writes: Group detail is
freshly revalidated immediately before mutations. Profile provisioning fails closed
for missing/unverified/inactive Groups or a changed origin.

Provider observations are append-only and omit subscription URLs, tokens and raw
responses. New-account provisioning confirms zero-use On Hold with no forced timeout.
The poller claims bounded batches at 60-second intervals, orders observations, preserves
first observed traffic evidence and emits one durable activation event. Missing expiry,
identity mismatch, outage or divergence never fabricates activation/success.

Only the explicit E.2 credential reference `secret://pasarguard/e2-test` is runtime-bound.
Worker provider delivery is opt-in via `FLEXVPN_PROVIDER_MUTATIONS_ENABLED=1`; deployment
configuration and additional provider secret mappings are not installed by this phase.
Normal paid-order renewal dispatch and final customer transports remain outside the
controlled TestGrant/manual-service delivery slice; the adapter exposes verified
absolute terms updates for contract tests. Existing renewal financial/domain behavior
is retained.

## Schema

Migration `0015_live_provisioning` replaces SubscriptionTerm's writable day column with
BigInteger seconds, retains a derived compatibility accessor, adds Group verification
metadata, immutable provider bindings/observations, polling state, and manual-service
inventory references. Existing financial/order/catalog snapshots remain day-based.
Historical migrations are untouched. Gift fulfillment, refund rollback, append-only
history, stock totals and authorization protections remain in force. Downgrade refuses
retained E.2 ownership/history or unrepresentable sub-day terms.

Before changes, the local application database was at 0012 with zero subscriptions and
provider connections; provisioning_profiles did not yet exist. The old test database
contained synthetic fixture data. E.2 validation uses separately named test databases;
no production or groupless live records were found in the inspected application DB.

## Validation matrix

| Area | Local validation | Controlled live validation |
| --- | --- | --- |
| Authentication, status/error normalization | Read and mutation contracts; no raw errors | API key read confirmed v5.4.1 |
| Groups, refresh, real ID, disabled/deleted/stale | Contract + integration fail-closed cases | Unique active Test, ID 9 confirmed read-only |
| Create/lookup, ownership, real provider ID | Integration and harness guards | One owned account created; uncertain response reconciled to the same real ID |
| Lost response, local failure, concurrent workers | Reconciliation and one-user tests | Unnecessary destructive fault injection avoided |
| Technical hours / commercial days | 3600-second TestGrant, 30-day manual plan | One-hour TestGrant and 30-day manual-service terms confirmed |
| Disable/re-enable / rejection / exhausted limit | Contract + integration | Activated account disabled/re-enabled with unchanged expiry/quota |
| Reverse On Hold | Harness only | Verified on owned accounts before deletion; cleared expiry |
| First traffic, interval, duplicate event, no-expiry refusal | Provider evidence and poller integration | Owner traffic observed; provider expiry synchronized unchanged; one activation event |
| TestOffer eligibility, reset, repeat/retry | E.1 regressions + actual delivery/reset tests | Original grant delivered; replay reconciled without duplicate create |
| Manual service, inventory and wallet isolation | Success/failure/uncertain reservation tests | One finite unit consumed; zero journals, holds and paid orders |
| RBAC, sessions, CSRF, append-only evidence | Existing and new security tests | No auth weakening |
| Migration fresh path, main upgrade, retention | Disposable migration tests | Local isolated live DB only |
| Cleanup, unknown-user/panel tampering, pending owner | Harness tests | Both owned IDs deleted and each verified 404; audit/history retained |

Recorded focused results: final provider contracts **80 passed**; final provisioning/harness
integration **27 passed**; corrected historical migration **1 passed**; earlier dedicated
migration/security/harness focus **10 passed**. An initial full run had **1049 passed,
1 failed, 0 skipped**: the historical migration snapshot expected a day column on both
sides of the new seconds migration. The corrected test compares equivalent duration and
all other historical fields exactly. The subsequent full run passed **1050 tests, 0 failed,
0 skipped** (2 dependency/reflection warnings). The final URL normalization and six new
contract cases were verified separately in the **80-passed** provider run; final-head CI
will collect 1056 tests. No skipped integration tests are reported as passing.
The harness fixture also passed **7 tests** with CI's shared database configuration:
it creates separate disposable E.2 databases and verifies the runtime rejects the shared
database. Runtime provider code was unchanged by this fixture correction.

Published for review as draft PR [#15](https://github.com/azumirax/flexvpn./pull/15).
CI results are attached to the current PR head; no merge is authorized by this phase.

Ruff lint and format: passed (114 files). Mypy: passed (70 source files). Disposable
empty migration upgrade/check/downgrade-base/upgrade/check: passed. Seeded historical
migration preservation is included in the backend tests. Final wheel build, installed
wheel imports outside the checkout, packaged migration, PostgreSQL/Redis/migration-head
readiness: passed using existing installed dependencies (offline cache lacked dependency
index metadata). Web lint, typecheck and both Next.js production builds: passed. Web
builds required sandbox escalation for TypeScript subprocesses; source/config unchanged.
Compose config: passed. Container build/startup: **blocked by environment**, Docker Hub
base-image requests return Forbidden; application containers were not started. Git CLI
access is also blocked (CONNECT 403); publication uses the connected GitHub app.

## Controlled live outcome

Exactly **two** positively owned users were created in active Test Group **9**, through
API-key authentication (`X-Api-Key`) only. No existing real customer was mutated. The
first create reached the provider, but a root-relative subscription URL was rejected by
the old parser. Verified v5.4.1 source supports this shape with an empty URL prefix. After
correcting and testing normalization, the existing identity was reconciled without a
second create; this exercised actual uncertain-outcome recovery.

The one-hour TestGrant started On Hold with zero usage, no expiry and no forced timeout.
The owner received a private configuration outside git at 23:31 UTC. Two scheduled checks
were made, with provider polling spaced at least 60 seconds; provider/network latency
made completion of the second check later than the nominal two-minute window. It confirmed
owner traffic: observed activation **2026-10-04 23:33:52.471450 UTC**, provider expiry
**2026-10-05 00:33:04.242776 UTC**. The observed timestamp is not an exact session start.
No fallback or local expiry recomputation occurred. Exactly one activation event remains.
No extension was needed.

Disable/re-enable preserved the activated account's quota and expiry. A second, manual
30-day service consumed one finite inventory unit after verified delivery. The isolated
database has zero wallet journal entries, zero wallet holds and zero paid orders.
Harness-only On Hold and deletion were tested on owned IDs **2738** and **2739**;
both deletions were independently confirmed with 404. Four cleanup audit records and
both immutable term histories remain. Private subscription files were removed.

## Reproducible live procedure

Use a dedicated `flexvpn_e2_*_test` database and a private directory outside git.
`python -m flexvpn.e2_live {setup,deliver,observe,transitions,manual,cleanup} --directory DIR`
requires `FLEXVPN_E2_DATABASE_URL` plus the configured E.2 API-key/origin variables.
The harness records ownership before create, enforces the approved origin and freshly
verified active Test Group, and writes the owner's subscription to a mode-0600 private
file rather than stdout. Never include that file or the private run manifest in git.

After delivery, tell the owner to connect; observe at 60 and 120 seconds. If still no
connection, retain the user and ask for more time. No continued polling or cleanup while
waiting for that answer. The harness refuses cleanup while owner connection is pending.
Cleanup may affect only recorded provider IDs with matching local/run ownership.
