# Phase 3-D.2 — refunds and financial reversals

Base main: `50ecbe953e917ab13d40809c13e0aa55015b5938`.
Branch: `feat/phase3-d2-refunds-reversals`.
Migration: `0011_refunds_reversals`, following retained revisions 0001–0010.

## Safety checkpoint

Refund policy/case snapshots, cash and per-bucket promotional restoration, manual bank
review/payout, referral reversal/cost reclassification, subscription restrictions and
renewal rollback were implemented at the safety checkpoint. Final phase validation, remaining
concurrency/security regressions and canonical documentation synchronization were then in progress.

Bank test recovery uses the existing payment-review `DecisionInput(action, note,
actual_amount_rial)` contract and resolves internal attempt UUID from the order instead
of assuming the customer AttemptView exposes it. A D.2 autoflush defect was fixed:
reviewer assignment and final decision now persist together. Focused bank recovery:
**11 passed, 30 deselected**. Current refund/migration suite: **43 passed, 0 skipped**,
real PostgreSQL. Lint, formatting and strict mypy pass. At that checkpoint the full backend suite had not
been run. PostgreSQL 17 and Redis 7 run locally in disposable development containers.

The default policy disables customer self-service, with BOTH 86,400 seconds from settlement
and 200,000,000 consumed bytes required. Funding restoration uses original settled sources,
excluding uplift and discounts. Card verification/payout is manual; full card retrieval
requires audited review permission, ordinary views are masked. Policies, cases, effects,
posted journals and original historical orders are retained. Downgrade refuses D.2 history.

No live Telegram/provider calls are implemented. Restrictions and provider intents express
suspension/revocation/rollback. Old refunded work is fenced at intent, dispatch and verified
result acceptance. Final UI, gifts, auto-renew and future TestOffer implementation are outside
D.2 scope. This checkpoint is not a phase completion or production-readiness claim.

## Implemented contract

Customer services require an existing VerifiedCustomerPrincipal and recheck identity,
blocking and membership. No public customer endpoint accepts a raw Telegram/user ID.
Management uses `/admin/refunds`, existing server sessions/CSRF and separate read, review,
payout and policy permissions. It supports bounded lists, state/user/search filters,
source/eligibility detail, original receipt references under payment-review permission,
masked card views, separately audited full-card retrieval, review and optional payout
reference/note. Sensitive card parameters are excluded from idempotency/audit/outbox data;
API SQL exception parameters are hidden. Cards are restricted financial data in the private
database, never ordinary logs/URLs/messages. No source-card verification API is invented.

The policy is versioned, with configurable enabled flag, integer time/traffic thresholds and
future customer-facing text. Ordinary refund eligibility is inclusive at both limits and
uses the target settlement time. Consumption is confirmed entitlement resulting bytes minus
fresh remaining bytes, so renewals do not mistakenly use lifetime traffic. Missing/stale/
contradictory usage and missing legacy promo/rollback provenance return explicit unverifiable
reasons. Administrative SERVICE_NOT_DELIVERED correction bypasses normal time/traffic limits
only when delivery is not succeeded/running/uncertain. A trial target cannot cash-refund.

Refund case transitions are PENDING_REVIEW -> REJECTED or BANK_PAYOUT_PENDING -> COMPLETED.
Wallet-only takes PENDING_REVIEW -> COMPLETED in the same transaction. Bank/mixed approval
restores all internal sources immediately; the bank service-base liability stays pending
until manually marked paid. Reference/note are optional. A unique case permanently identifies
one refundable event, including a rejected event; reopening requires a future explicit
correction workflow. The model never rewrites a historical paid order into an unpaid order.

Refund effects are new balanced posted journals. Exact settled cash returns as cash;
each promotional bucket returns separately with original source/reason and remaining
validity at consumed hold closure. Expiry and closure are immutable evidence, so no fake
new lifetime is inferred; exhausted lifetime restores as immediately expired value.
Non-expiring grants remain non-expiring. Discounts remain consumed and are excluded from
customer refund; the corresponding discount expense/gross awaiting-fulfillment liability
is corrected separately. Unique payment uplift stays in its historical distinct liability.
A refunded buyer remains a historical buyer and never regains new-customer eligibility.

Referral recovery is bounded by the original commission minus all posted cash debits since
that credit and active holds, capped by available cash. It deliberately under-recovers when
cash provenance is uncertain. Partial recovery is supported; the remainder is reclassified
from referral expense to `refunds.unrecovered_commission` expense, linked to the refund.
There is no negative wallet, debt, future collection or seizure of unrelated later credits.
This supports later GLOBAL reporting without double-counting commission cost. Revenue/cost
recognition and final reporting UI remain later work; per-admin P&L is prohibited.

SubscriptionRestriction explicitly identifies refund-pending suspension, refund termination,
voluntary deletion and rollback. The provider-confirmed lifecycle history remains readable;
future readers must combine it with this operational restriction, not equate an old provider
ACTIVE observation with usable service. All current normal mutation paths enforce the
restriction. Bank rejection removes suspension without changing expiry or restoring money.
Deletion records a retained subscription event and durable revoke intent, and forfeits
ordinary eligibility. The final bot must warn before deletion as specified in §5.

RenewalRollback freezes prior term, expiry, state, remaining bytes and usage reference before
renewal confirmation. Approved refund restores exactly that entitlement; valid prior service
remains usable, exhausted/elapsed service is expired. Multiple renewals roll back only the
latest applicable target; an earlier request must not strand a later settled renewal.
A new legitimate renewal after rollback requires fresh provider usage consistent with the
restored limit. A refund before a renewal intent exists leaves prior entitlement unchanged.
Immutable terms, success history and usage snapshots are never deleted to implement rollback.

## Fences, database guarantees and delivery

The existing short payment pipeline fence precedes order/subscription and wallet locks.
READ COMMITTED is required for refund and fulfillment guards; wallet write fences retain
conservative spend protection. All financial effects, case finality, entitlement restriction
and outbox intents commit atomically. Provider/Telegram HTTP never occurs under these locks.

Creation calls assert_fulfillable before allocating terms/services. Start/dispatch checks it
again, as does verified success/problem acceptance. A running/uncertain mutation prevents
refund until reconciliation, closing the current intent/dispatch race without holding a DB
lock over HTTP. Future live adapters must use the same start boundary and check finality
immediately before mutation. No live adapter or speculative PasarGuard endpoint is added.

PostgreSQL independently guards source totals and original order/customer/subscription
provenance; immutable policies/cards/effects/payouts/rollback evidence; final case transitions;
unique order/effect/payout identities; exact posted reversal/payout accounts and amounts;
promotional restoration provenance/lifetime; complete referral cost correction; permanent
termination; exact rollback entitlement; and term/provider/subscription application fencing.
A finally refunded term cannot be reapplied by direct SQL or a stale provider success.
Pending undispatched work becomes refunded; prior succeeded provider history remains intact.

Durable outbox intents cover submitted, rejected, wallet-completed, bank-pending and
bank-completed customer messages plus provider suspend/revoke/rollback/resume. Card data
never enters these intents. Future delivery retries must re-read current case/subscription
state so an old suspend/resume intent cannot override a newer result. Missing provider
reconciliation remains visible through retained case/restriction/intents; live revocation,
Telegram delivery and actual mobile-banking actions are not claimed.

Migration 0011 retains 0001–0010 unchanged. New settlement timestamps use clock_timestamp
rather than transaction-start time; historical timestamps are not rewritten. Downgrade
refuses retained D.2 cases/policies/rollback/restriction history. Empty disposable base and
0010 round-trips are supported, with metadata drift checks. Never erase history to make a
production downgrade succeed.

## Permanent UI and future Test Offer decisions

Canonical spec §1.1 preserves ordinary Unicode defaults across all bot surfaces, one semantic
Emoji Registry (fallback, optional Premium ID, enabled and message/button flags), admin
master switch/mapping/removal/previews/reset/usage inspection, official button icons/styles,
readable fallbacks, rich formatting and bold key statuses/values. The dynamic real-data
London Blue/petroleum-blue dashboard image remains: wallet RIGHT, ACTIVE services CENTER,
referrals LEFT. Customer web is payment-only; Admin remains a Telegram-authenticated Mini App.
ALL/historical BUYERS are the current broadcast foundation; reseller segmentation is deferred.

Spec §2.1 replaces the obsolete global single-trial assumption with unlimited generic
TestOffer/ProvisioningProfile/TestGrant concepts. Each customer gets each individual offer
once by default. Management can reset a selected offer or all offers for one user through
explicit audited allowance effects, preserving prior grant history. No DIRECT/TUNNEL enum
or infrastructure labels are embedded. Admin UX uses simple Persian with a short explanation,
e.g. «ریست کانفیگ تست کاربر». This is APPROVED / DEFERRED TO TRIAL-PROVIDER IMPLEMENTATION
PHASE. D.2 implements no TestOffer tables, claims or resets; Phase 2's generic global lifetime
allowance remains historical evidence, not an implementation of the new offer model.

## Reproducible validation

Use a dedicated PostgreSQL database ending in `_test`; all fixtures are synthetic. From backend:

```
uv sync --frozen
TEST_DATABASE_URL=<url> .venv/bin/pytest -q tests/test_refund_migration.py tests/test_refunds.py --tb=short
TEST_DATABASE_URL=<url> .venv/bin/pytest -q --tb=short
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/mypy src
FLEXVPN_DATABASE_URL=<url> .venv/bin/alembic heads
FLEXVPN_DATABASE_URL=<url> .venv/bin/alembic upgrade head
FLEXVPN_DATABASE_URL=<url> .venv/bin/alembic check
uv build --wheel
```

Focused integration checkpoint: **355 passed**, covering refunds/migrations, subscriptions,
orders, promotions and SMS settlement. Subsequent focused lifecycle/migration validation:
**173 passed**. Final refund-specific tests and full-suite/package results are recorded below.
There are no SQLite financial-race substitutes. The pre-existing Starlette/httpx dependency
warning is not a skipped or failed test.


Continuation checkpoint: final refund/migration focus **59 passed**. The first full run
reported **748 passed, 1 failed**: the existing management-route inventory omitted
`/admin/refunds`. Adding that prefix also makes its unauthenticated-access loop cover every
new refund route; the focused authentication regression passes (**1 passed**). The corrected
full-suite rerun was still pending at that checkpoint; no application behavior was
changed for the inventory correction.


## Final validation and repository evidence

| Gate | Result |
| --- | --- |
| Bank fixture/integration recovery | 11 passed; existing API unchanged; reviewer/final-state autoflush corrected |
| Initial safety checkpoint | 43 refund/migration tests passed; a86ff5cc7fcf4e84f3f5df030df1f01c629d08fc pushed and remote SHA verified |
| Integrated focused regressions | 355 passed across refund, subscription, order, promotion and settlement modules |
| Additional lifecycle/migration regressions | 173 passed |
| Final refund/migration focus | 59 passed, 0 skipped, 0 failed |
| Management-route authentication regression | 1 passed; every refund route rejects unauthenticated access |
| First full backend run | 748 passed, 1 failed (stale management-route inventory, corrected) |
| Final full backend run | **749 passed, 0 skipped, 0 failed**, 209.14 seconds |
| Ruff lint / formatting | Passed; 84 files formatted |
| Strict mypy | Passed; 54 source files |
| Migration graph | Sole head 0011_refunds_reversals; migrations 0001–0010 unchanged |
| Migration validation | Empty base -> 0010 -> head; head -> 0010 -> head; head -> base -> head; drift checks pass on separate disposable database |
| Retained history / SQL guards | Downgrade refusal, immutable journals/effects/cases, direct refunded-term replay and fabricated rollback-byte rejection tested |
| Wheel | flexvpn-0.1.0-py3-none-any.whl built; frozen runtime dependencies installed into an isolated venv outside checkout |
| Installed wheel smoke | Package imports resolved inside isolated venv; policy/card primitives, packaged head, refund API schema and actual PostgreSQL/schema/Redis readiness passed |
| Continuation checkpoint | 0aaaf14299e71bb4aeb2e12b253b32bb1e0f4da9 pushed and remote SHA verified |

Full suite execution discipline: one complete run exposed the route-inventory test mismatch;
its focused regression passed, then exactly one further complete run validated the corrected
final source/test tree. Only documentation/evidence changed afterward. The existing
Starlette/httpx deprecation warning remains; no checks were disabled or skipped.

Race coverage includes double request/approval, approve-vs-reject, duplicate payout,
refund-vs-wallet-spend, referral spend, promo zero/expiry, deletion, renewal and provider
intent/dispatch. Late success and SQL application cannot resurrect finally refunded work.
Boundary and lifecycle coverage includes inclusive limits, disabled self-service, policy
snapshots, stale/missing usage, non-delivery beyond normal limits, trial exclusion, separate
promo lifetimes/no expiry, spent/partial referral recovery, active/exhausted/expired prior
entitlement, multiple renewals and later legitimate renewal.

Known limitations are explicit product boundaries: no live provider suspension/revocation,
Telegram notification transport, polished bot/Admin/Payment UI, final revenue/cost reporting,
gift/auto-renew engine, TestOffer implementation, backups or deployment. Missing historical
usage/rollback/promo evidence fails conservatively; uncertain cash provenance may under-recover
commission. Card source verification and outward bank transfer remain manual. No external
provider/API fields, production access or automated bank verification were invented.

Canonical synchronization covers FLEXVPN_SPEC.md, REQUIREMENTS_TRACEABILITY.md,
IMPLEMENTATION_STATUS.md, ARCHITECTURE.md and README.md. PHASE2_EXIT_AUDIT.md retains its
historical allowance evidence while pointing to the later approved TestOffer contract.
No Phase 3-D.3 work, main merge or production deployment is part of this branch.
