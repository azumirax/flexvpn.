# Phase 3-E.1 — PasarGuard v5.4.1 and TestOffer foundation

Base/local HEAD and fetched origin/main verified as
`5fb42f1800589256bf1dc86b4e3ebb25aedfc362` before implementation.
Branch: `feat/phase3-e1-pasarguard-v541-adapter-testoffers`.
Migration: `0014_testoffers_provider`, sole successor to `0013_renew_inventory_alerts`.
Migrations 0001–0013 remain unchanged. No PR, merge, deployment or production provider access.

## IMPLEMENTED

- `providers/base.py` extends the existing boundary with normalized immutable read results
  and safe ProviderError codes. Existing trusted lifecycle evidence types remain distinct.
- `providers/pasarguard.py` implements only verified Panel v5.4.1 reads. Logical secret
  references resolve through an injected runtime resolver, never through the database/API.
  HTTPS panel origin, 3-second connect and 10-second read timeouts, at most three attempts,
  bounded responses, no redirects, no raw response/error propagation. Mutation entry fails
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

[PASARGUARD_CONTRACT.md](PASARGUARD_CONTRACT.md) records exact source evidence, auth permissions,
read/deferred operation tables, traffic/time/link semantics, limitations and E.2 handoff matrix.
Read results never become VerifiedFirstConnection or overwrite immutable domain entitlements.
Before E.2, resolve sub-day test durations against the existing day-based SubscriptionTerm,
optional-profile-group delivery requirements, reliable first-use baseline/time and uncertain
create/write reconciliation. These are explicit integration constraints, not guessed behavior.

Legacy TrialPolicy/TrialGrant tables and lifetime allowances coexist unchanged. No historical
legacy grant is reclassified or used to consume a TestOffer allowance. New trusted callers
use TestOffer claims; the old Admin trial foundation remains historical/explicitly separate.
Any eventual migration requires an owner-approved mapping and retained provenance.

## Validation (in progress)

Initial deterministic adapter run: **47 passed**. Strict mypy: **67 source files passed**.
Local PostgreSQL 17.11 and Redis 8.0.2 health passed. Native 0013 → 0014 upgrade and
`alembic check` passed. Full/regression/runtime/CI validation follows the pushed checkpoint;
no final success or deployment is claimed at this stage.
