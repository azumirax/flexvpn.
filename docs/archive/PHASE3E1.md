# Phase 3-E.1 — PasarGuard v5.4.1 and TestOffer foundation

Base/local HEAD and fetched origin/main verified as
`5fb42f1800589256bf1dc86b4e3ebb25aedfc362` before implementation.
Branch: `feat/phase3-e1-pasarguard-v541-adapter-testoffers`.
Migration: `0014_testoffers_provider`, sole successor to `0013_renew_inventory_alerts`.
Checkpoint `a79cec3f2fc5da433e9be54bec17c3bd3ab7246f` was pushed and remote HEAD verified
before expensive final validation.
Migrations 0001–0013 remain unchanged. No PR, merge, deployment or production provider access.

## IMPLEMENTED

- `providers/base.py` extends the existing boundary with normalized immutable read results
  and safe ProviderError codes. Existing trusted lifecycle evidence types remain distinct.
- `providers/pasarguard.py` implements only verified Panel v5.4.1 reads. Logical secret
  references resolve through an injected runtime resolver, never through the database/API.
  HTTPS panel origin, 3-second connect and 10-second read timeouts, at most three attempts,
  bounded responses and a 40-second total read deadline, no redirects, no raw response/error
  propagation. Loopback/link-local/metadata IP literals are rejected; the origin comes only
  from authorized Admin configuration. Deployment egress/DNS controls remain required. Mutation entry fails
  explicitly. No scheduled provider poller or production credentials are configured.
- ProvisioningProfile: UUID, Admin label, enabled/order, connection and optional same-connection
  group. Generic target, no closed infrastructure enum. Grants freeze the target at issuance.
- TestOffer: stable UUID and enabled/order. Published versions freeze display name, description,
  semantic emoji, profile, positive integer bytes/seconds, policy and publishing Admin/time.
  Policy defaults once-per-offer and supports a minimum account age; customer/membership
  gates are mandatory. Publishing never replenishes an allowance.
- TestGrant: immutable user/offer/version/profile/provider target, traffic, duration, policy,
  durable source UUID, issuance time and reset generation. Unique source replay returns the
  same grant; mismatched user/offer fails. One safe outbox intent commits with each grant.
  No subscription, provider operation or successful-delivery state is fabricated.
- Resets append Admin/user/optional-offer/reason/time, use durable request idempotency and
  append-only audit. Selected reset replenishes only that offer; reset-all affects future
  eligibility for all offers. Repeated resets do not accumulate bankable claim credits.
- Claims/reset reuse PostgreSQL's existing pipeline transaction lock under READ COMMITTED,
  serializing block and financial/customer gates. Unique (user, offer, reset generation)
  plus insert guards protect grants; immutable triggers retain versions/grants/resets.
  Same-customer different-offer claims each succeed. The global lock trades throughput for
  the existing proven lock order; no external I/O occurs within it.
- Protected `/admin/provisioning-profiles`, `/admin/test-offers`, `/admin/test-grants`,
  `/admin/test-offer-resets` primitives use current sessions, CSRF, provider/trial read/manage
  RBAC and append-only audit. There is no customer HTTP issuer or final UI.
- `TestGrantOperation` is an append-only, validated future link to existing ProviderOperation;
  E.1 creates no such link or provider work. This keeps grant history immutable in E.2.

## VERIFIED CONTRACT / DEFERRED TO E.2 / UNKNOWN

[PASARGUARD_CONTRACT.md](../PASARGUARD_CONTRACT.md) records exact source evidence, auth permissions,
read/deferred operation tables, traffic/time/link semantics, limitations and E.2 handoff matrix.
Read results never become VerifiedFirstConnection or overwrite immutable domain entitlements.
Before E.2, resolve sub-day test durations against the existing day-based SubscriptionTerm,
optional-profile-group delivery requirements, reliable first-use baseline/time and uncertain
create/write reconciliation. These are explicit integration constraints, not guessed behavior.

Legacy TrialPolicy/TrialGrant tables and lifetime allowances coexist unchanged. No historical
legacy grant is reclassified or used to consume a TestOffer allowance. New trusted callers
use TestOffer claims; the old Admin trial foundation remains historical/explicitly separate.
Any eventual migration requires an owner-approved mapping and retained provenance.

## Final local validation evidence

Single final-source complete backend suite: **999 passed, 0 failed, 0 skipped** in
**391.86 seconds**. Resumed focused run: **151 passed** in **27.48 seconds**, covering
storage/public-route guards, Admin sessions, provider reads, offer/reset races and migrations.

Final pre-resume focused E.1 run: **82 passed** (52 provider tests, 27 claim/reset/Admin tests,
3 migration tests), including real PostgreSQL same/different offer and selected/all-reset
races. Native 0013 → 0014, disposable empty → head → base → head, legacy trial/all-row
preservation, retained-history downgrade refusal, sole head and `alembic check` passed.
The ordinary pytest/financial database was never downgraded.

Affected subscription/admin/renewal migration regression: **150 passed**, with one new
migration-test fixture keyword corrected and reverified in the final 82-test run.
Payment/settlement/refund/gift/inventory/auto-renew/alerts regression: **319 passed**.
Ruff, format check (**107 files**) and strict mypy (**67 source files**) pass.
Existing migration tests' expected sole head was advanced; migrations 0001–0013 were not edited.

Wheel built, installed into `/tmp/flexvpn-e1-wheel`, and imported outside the checkout;
provider/domain imports, packaged 0014 head and PostgreSQL/schema/Redis readiness passed.
On resume, all **67 packaged Python files** matched the current backend source byte-for-byte.
Web lint, typecheck, both production builds and `docker compose config --quiet` pass.
Native runtime API readiness, PostgreSQL 17.11/Redis 8.0.2, Admin/Payment health and Persian
RTL pages, Celery ping and all three scheduler registrations pass. No unexpected startup
errors in API/worker/beat/web logs. Validation processes were stopped; db/redis remain healthy.
No production PasarGuard call occurred. Existing Starlette/httpx deprecation warning remains.

Checkpoint Actions run `37192453008`: web succeeded; backend **983 passed, 1 failed**;
containers skipped. Actual job logs and local reproduction identify the legacy storage
route test's substring `file` matching `/admin/provisioning-profiles` and its detail route.
The corrected guard explicitly allowlists the existing public health/SMS surfaces, rejects
new public data routes (including versioned paths and arbitrary names), and is paired with
generic unauthenticated/customer/Admin-session/RBAC/CSRF checks. No API security was relaxed.

The usage-limit interruption prevented the local full-suite command from starting: no
`e1-full.log` or pytest process existed on resume. Existing uncommitted changes were retained.
Only the remaining finalization and focused security-test repair were resumed.
Web and runtime validation were retained because no relevant source changed after those
successful runs. The final report records the final pushed SHA, remote match and exact-SHA
Actions result; readiness requires success for backend, web and containers on that SHA.

Commands: `TEST_DATABASE_URL=<dedicated *_test URL> .venv/bin/pytest -q` with the focused
files above; `.venv/bin/ruff check .`; `.venv/bin/ruff format --check .`; `.venv/bin/mypy src`;
`.venv/bin/alembic check`; `uv build --wheel`; `npm run lint`, `npm run typecheck`,
`npm run build`, `docker compose config --quiet`. Exact-final-SHA CI remains a release gate.
