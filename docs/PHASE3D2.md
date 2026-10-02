# Phase 3-D.2 — refunds and financial reversals

Base main: `50ecbe953e917ab13d40809c13e0aa55015b5938`.
Branch: `feat/phase3-d2-refunds-reversals`.
Migration: `0011_refunds_reversals`, following retained revisions 0001–0010.

## Safety checkpoint

Refund policy/case snapshots, cash and per-bucket promotional restoration, manual bank
review/payout, referral reversal/cost reclassification, subscription restrictions and
renewal rollback are implemented. Final phase validation, remaining concurrency/security
regressions and canonical documentation synchronization are still in progress.

Bank test recovery uses the existing payment-review `DecisionInput(action, note,
actual_amount_rial)` contract and resolves internal attempt UUID from the order instead
of assuming the customer AttemptView exposes it. A D.2 autoflush defect was fixed:
reviewer assignment and final decision now persist together. Focused bank recovery:
**11 passed, 30 deselected**. Current refund/migration suite: **43 passed, 0 skipped**,
real PostgreSQL. Lint, formatting and strict mypy pass. The full backend suite has not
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
