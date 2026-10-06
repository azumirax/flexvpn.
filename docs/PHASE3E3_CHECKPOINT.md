# Phase 3-E.3A continuation checkpoint

**IMPLEMENTATION READY FOR CONTROLLED LIVE VALIDATION; E.3A is not complete.**
This checkpoint preserves the validated implementation on top of
`3362e071cf5ab7b0e11a9359f1147858db6fe97c`, preserving
`2c6e3fe` in history. The current continuation section below supersedes historical
stop/ambiguity instructions. No E.3B, merge, deployment, live credential reuse or
Telegram delivery is authorized. A new credential is required at the live boundary.

## Current continuation after owner lifecycle decisions (2026-10-07)

This section supersedes earlier stop/ambiguity text below. This checkpoint contains the
validated work on `feat/phase3-e3a-paid-provider-fulfillment`, with parent
`3362e071cf5ab7b0e11a9359f1147858db6fe97c`; no history rewrite, deployment or live access.

- Owner approved append-only supersession for undispatched active renewals. A new
  `paid_renewal_replans` row retains fresh evidence and the full purchased entitlement;
  the revision and dispatch marker commit atomically before network mutation. The
  original intent/term stays immutable. Marker-bearing operations reconcile instead
  of replanning/repeating. Refund rollback uses the superseding evidence.
- Frozen selection changes now route to durable manual review, including a change
  detected inside the executor after provider health/read. Later catalog versions
  cannot change accepted order terms.
- Renewed first-use polling requires usage beyond the confirmed cycle baseline and
  matching current/lifetime counter lineage. Historical traffic and reset lineage do
  not activate the pending cycle. Activation is deduplicated per confirmed term.
- Owner approved additional renewals for previously used services waiting after expired
  renewal: traffic only, preserving the first renewal's pending duration and validity.
  Planning requires retained result evidence and unchanged current/lifetime counters;
  every purchase gets its own immutable renewal history. Tests use a different 90-day
  purchased plan, three additional renewals, replay and concurrent workers, historical
  traffic rejection, then exactly one activation of the original pending duration.
- The Persian renewal warning now describes the pending cycle rather than claiming
  the service has never been used. Settings/RBAC/help coverage passed in the provider/settings focus.

Confirmed validation on isolated `flexvpn_e3a_replan_test` (edited draft migration 0016):

- Recovery plus frozen selection: **21 passed, 1 warning**.
- Initial renewed-cycle focus: **3 passed, 1 warning**.
- Additional waiting renewals plus provider contract: **29 passed, 1 warning**, 13.09s.
- Paid cycle/recovery/selection/contract/re-enable/checkout/fulfillment/refunds combined:
  **131 passed, 1 warning**, 77.31s.
- Provider/subscription/settings focus: **213 passed, 1 warning**, 39.43s.
  Final full/static/package/container results below supersede this intermediate evidence.

Owner resolved manual provisioning: a product-based manual service must use its exact
mapped Profile/Group; no independent override or custom workflow in E.3A. Creation now
resolves the active mapping, checks its Profile/Group/connection/origin, and freezes the
mapping on the immutable term alongside the existing immutable manual Profile and provider
binding. Historical unmapped manual terms are preserved; new mapped history blocks
unsafe downgrade. No wallet effects were introduced; finite inventory behavior is retained.
Initial manual focus: **8 passed, 17 deselected, 1 warning**, 5.15s. Expanded manual and
worker-exclusion focus: **12 passed, 17 deselected, 1 warning**, 7.09s, after correcting
two test setup mistakes. Creation locks mapping/Profile/Group/connection before freezing.
Ruff and full backend format check passed (128 files); mypy passed (75 source files).
Financial focus: **334 passed, 1 warning**, 169.85s. Migration focus: **13 passed,
2 warnings**, 47.06s. Empty database upgrade/check/downgrade-base/upgrade/check passed.
Final combined E.3A focus: **353 passed, 1 warning**, 128.69s. The first full regression
exposed the legacy manual harness creating an unmapped product. The harness now
creates its explicit mapping; isolated mocked harness tests: **7 passed, 1 warning**,
17.77s. First full run: **1142 passed, 1 failed, 2 warnings**, 548.87s; the sole
failure was that corrected manual harness. Final full regression: **1143 passed,
2 warnings, zero failures**, 533.93s. No actual live access occurred.

Installed wheel built and installed into `/tmp/flexvpn-e3a-wheel-install`, then validated
outside the checkout: package location, migration head and PostgreSQL/schema/Redis
readiness all passed. Backend image validation initially exposed source mode 0700 copied
from this workspace, preventing UID 10001 from importing the app. Dockerfile now grants
read/traverse permission to application files; runtime remains non-root. Rebuilt image,
API readiness, worker ping and UID 10001 check passed. Compose config passed. The temporary
validation Dockerfile only adds per-step proxy CA secret mounts; no session CA is copied
into an image/repository. Owned API/worker validation containers were removed afterwards.
No Web files changed or Web build was run. Final live acceptance and Draft PR CI remain
outstanding; this is not E.3A completion.

### Checkpoint preservation and live boundary

The owner authorized checkpoint preservation only: review, secret scan, commit on top of
`3362e071`, push the existing feature branch, verify the remote SHA and clean working tree,
then STOP. No credential request or provider access is part of this checkpoint step.
Deterministic/local implementation is green. A NEW temporary credential through the
approved secure runtime mechanism is required when live validation is resumed. Existing runtime
binding names are `PASARGUARD_E2_TEST_API_KEY` and `PASARGUARD_E2_TEST_PANEL_ORIGIN`;
only the approved test origin is allowed. Do not recover an earlier credential.

Required live work remains: freshly discover the unique active Test Group; synthetic
ordinary paid purchase through the real worker and replay; owner-coordinated first use
and provider-confirmed expiry; active, On Hold, expired and Disabled renewals; renewed
first use; narrow next-plan re-enable; exact finite traffic/current/lifetime reconciliation;
later-re-enable manual-review fallback; cleanup of positively owned current-run accounts
and independent absence verification. No real bank/SMS payment or customer mutation.
The v5.4.1 later-re-enable provider limitation remains the approved non-blocking fallback.
No live accounts have been created, no real customer was mutated, and no provider cleanup
is pending. Draft PR/remote CI and final live acceptance remain outstanding.

The checkpoint commit containing this document directly follows
`3362e071cf5ab7b0e11a9359f1147858db6fe97c`; both previous checkpoints remain in history.
Source migration head is `0016_paid_fulfillment`. The manifest below records the changes
being preserved (its status prefixes describe the pre-commit tree). Complete diff review,
added-content credential scanning and `git diff --check` passed. Only checkpoint
documentation changed after the recorded final validation; no behavioral tests were
repeated for this preservation step. No PR, merge or deployment is part of this step.
Local PostgreSQL/Redis hold only synthetic data. Final test log is
`/tmp/flexvpn-e3a-full-backend-final.log`; focused log is `/tmp/flexvpn-e3a-final-focus.log`.
These `/tmp` artifacts may not survive an environment replacement.

```text
 M backend/Dockerfile
 M backend/src/flexvpn/e2_live.py
 M backend/src/flexvpn/migrations/versions/0016_paid_fulfillment.py
 M backend/src/flexvpn/models.py
 M backend/src/flexvpn/paid_checkout.py
 M backend/src/flexvpn/paid_fulfillment.py
 M backend/src/flexvpn/paid_mutations.py
 M backend/src/flexvpn/paid_provider_contract.py
 M backend/src/flexvpn/payments.py
 M backend/src/flexvpn/providers/base.py
 M backend/src/flexvpn/provisioning.py
 M backend/src/flexvpn/refunds.py
 M backend/src/flexvpn/subscription_alerts.py
 M backend/tests/test_gifts.py
 M backend/tests/test_inventory.py
 M backend/tests/test_live_provisioning.py
 M backend/tests/test_orders_wallet.py
 M backend/tests/test_paid_checkout.py
 M backend/tests/test_paid_fulfillment.py
 M backend/tests/test_paid_reenable.py
 M backend/tests/test_payments.py
 M backend/tests/test_promotions_controls.py
 M backend/tests/test_refund_migration.py
 M backend/tests/test_refunds.py
 M backend/tests/test_renewal_admin.py
 M backend/tests/test_sms_settlement.py
 M docs/IMPLEMENTATION_STATUS.md
 M docs/PHASE3E3.md
 M docs/PHASE3E3_CHECKPOINT.md
 M docs/REQUIREMENTS_TRACEABILITY.md
?? backend/tests/test_paid_cycle.py
?? backend/tests/test_paid_outbox.py
?? backend/tests/test_paid_renewal_recovery.py
?? backend/tests/test_paid_selection.py
```

## 2026-10-06 preservation checkpoint (work after `2c6e3fe`)

### Subsequent resume from `3362e071` — owner decision pending

Verified exact HEAD `3362e071cf5ab7b0e11a9359f1147858db6fe97c`, the required feature
branch, a clean starting tree, preserved `2c6e3fe` ancestry and source migration head
`0016_paid_fulfillment`. The following continuation changes are uncommitted:

- Corrected only the eight known Ruff import-order errors.
- Corrected shared financial fixtures: initialize provider configuration before the
  concurrent same-key order test; reuse the single configured master in the raw order
  constraint test; retain synthetic deferred gift delivery when no ordinary paid selection
  exists. Production same-Group and frozen-selection guards remain enforced.
- Fixed the existing expired-checkout replacement-purchase path, which omitted required
  verification at its new funding/attempt boundaries. `prepare_new_purchase` persists the
  idempotent quote; `paid_checkout.new_bank_purchase` verifies outside the financial
  transaction and passes evidence to both financial boundaries. Offline rejection creates
  no new funding/attempt/ledger effects; successful replay works during an outage. Bank
  settlement of previously transferred money is unchanged.

Completed validation against isolated `flexvpn_e3a_oct6_test`:

- First combined focus stopped on a fixture race: **126 passed, 1 failed, 1 warning**
  in 55.28s. The race fixture was corrected.
- Financial focus (orders/wallet, payments, promotions, SMS settlement, gifts, inventory):
  **315 passed, 19 failed, 1 warning** in 150.20s. Failures were the raw-order fixture's
  second provider master, the two replacement-purchase calls missing verification, and
  sixteen gift/inventory cases sharing the missing-selection fixture assumption.
- Rerun of full paid checkout, paid fulfillment, refunds, gifts, inventory and the four
  affected order/SMS cases: **168 passed, 1 failed, 1 warning** in 90.67s. All previous
  failures in that selection passed; the sole failure was the new replacement-purchase
  test attempting to insert an already-expired attempt, correctly rejected by the DB.
- After advancing the test clock only after valid attempt creation, full
  `tests/test_paid_checkout.py`: **18 passed, 1 warning** in 11.15s.
- Ruff on `src tests`, changed-file format, strict mypy (**75 source files**) and
  `git diff --check` pass. No full backend regression or live validation was run.
- An initial test run against an existing database encountered fixture deadlocks and
  was interrupted without a summary. Its orphaned pytest process was identified and
  terminated; subsequent runs used the new isolated database above.

Unresolved owner decision discovered during safety review: active renewal freezes expiry
as preparation time plus purchased duration (`plan_renewal`). A durable intent may survive
a delay/crash before any dispatch marker. On resume, `renew` compares provider fields but
can dispatch that old expiry if they still match, consuming part of the purchased duration
before delivery. The contract does not specify whether to stop that undispatched stale
intent for manual review or append a superseding intent with a fresh time anchor while
retaining its history. No policy was chosen and no renewal behavior was changed. The three
safety areas, remaining configuration/gating/worker requirements and final validation
remain unfinished. Resume only after the owner's decision.

The continuation started from checkpoint
`2c6e3fe298b104ec51e41437d222324de9a7efe2` on the existing feature branch. The owner
then stopped implementation because the prior run reached its usage limit with substantial
uncommitted work. This section records that work exactly as found. It is an incomplete WIP,
and its presence in the next checkpoint commit is not a claim that the implementation or
tests are complete.

Where this dated section conflicts with older status text later in this document, this
section is authoritative for the work preserved after `2c6e3fe`.

### Confirmed regression repair and decisions

- GitHub Actions run `37312896175` had **13 failed, 1076 passed, 2 warnings** in backend
  pytest. The exact 13 failures were reproduced and repaired: eight upgrade-to-current-head
  assertions now expect `0016_paid_fulfillment`; migration snapshots explicitly preserve
  and validate the new `validity_start` backfill; and the two promotion renewal fixtures
  now use the target subscription's same provider Group. The targeted rerun completed with
  **13 passed, 2 warnings in 30.33 seconds**. Historical downgrade targets, immutable term
  safety, and the production same-Group guard were not weakened.
- The established E.3A focus covering paid re-enable, paid fulfillment, provider contract,
  live provisioning, provider mutations, PasarGuard, subscriptions, and refunds completed
  with **295 passed, 1 warning in 62.76 seconds**. This included the previously unexecuted
  fourth lost-staging paid re-enable case. It predates the uncommitted continuation edits
  described below and therefore does not validate them.
- The owner clarified bank settlement semantics: after a payment attempt was validly
  created using fresh provider health and exact-Group verification, a valid external
  transfer becomes **PAID** exactly once even if settlement occurs after 120 seconds or
  while the provider is unavailable. Accepted-payment ledger effects and the durable
  `fulfillment_requested` event are retained; fulfillment stays pending and follows the
  approved retry/alert/manual-review policy. There is no automatic refund, repayment,
  duplicate attempt, or fabricated fulfillment success. Fresh verification remains
  mandatory when starting a new funding/payment action.
- The deterministic duplicate SMS followed by manual acceptance case completed with
  **1 passed, 1 warning in 1.56 seconds** after its final correction. It verified one
  accepted payment, settlement, journal entry, fulfillment request, subscription,
  provider operation, and provider account across duplicate settlement and replay.

### Uncommitted implementation preserved by this checkpoint

The work freezes the paid product version/mapping/Profile/Group/connection/origin evidence,
adds an out-of-transaction live verification orchestration with a 120-second handoff for
new financial actions, keeps later bank settlement independent from provider availability,
revalidates the frozen selection before fulfillment, carries additional renewal snapshot
evidence, distinguishes definitive fulfillment failure, and begins renewed-cycle usage
baseline handling. Historical financial tests received explicit synthetic provider
configuration/evidence fixtures so the new production guards are exercised rather than
bypassed. The mapping API now carries `profile_id`; migration 0016 and its model include
the added immutable selection fields.

Three safety validation tracks remain in progress and are not proven by this checkpoint:

1. Frozen paid selection versus provider/Profile/connection/origin changes before worker
   dispatch, including exact behavior under concurrent configuration changes.
2. Provider state, expiry and On Hold duration changes between renewal preparation and
   dispatch, including crash recovery around operation/dispatch markers.
3. A trustworthy renewed-cycle usage baseline so historical usage or provider counter
   resets cannot falsely activate an expired renewal, including refund reconciliation.

### Test state at preservation

- `/tmp/flexvpn-e3a-paid-focus.log` is absent. The last intended focused pytest command
  therefore has no completed pytest summary and **must be treated as completion unknown**.
- An intermediate paid-checkout run reached **16 passed, 1 failed**; the remaining failure
  was a test `NameError`, after which the import was corrected and only the duplicate
  SMS/manual case was rerun successfully. The complete paid-checkout file has not been
  confirmed green after that correction.
- An intermediate paid-fulfillment/refund focus had **58 passed, 1 failed** before the
  expected cross-Group rejection fixture was adjusted. No completed post-adjustment summary
  is available.
- An intermediate financial focus had **58 passed, 22 failed** while the new fixture was
  still creating conflicting provider configuration. Fixture changes followed, but no
  completed post-change summary is available.
- Strict mypy completed successfully for **75 source files** during this continuation.
  At preservation, `git diff --check`, Python byte-compilation, Ruff format check for all
  changed Python files, and `alembic heads` passed; the head is
  `0016_paid_fulfillment`. Ruff lint reports **8 import-order errors** in changed tests.
  Those errors are deliberately recorded rather than edited after the owner's stop.
- No full backend regression, final migration round trip/downgrade safety run,
  installed-wheel validation, container validation, GitHub CI rerun, or live provider
  validation has completed for these continuation changes.

### Exact pre-documentation working-tree manifest

Before this section was added, the working tree had **32 modified tracked files** with
**855 insertions and 172 deletions**, plus **3 untracked files** containing 691 lines.
The complete set was:

```text
backend/src/flexvpn/migrations/versions/0016_paid_fulfillment.py
backend/src/flexvpn/models.py
backend/src/flexvpn/orders.py
backend/src/flexvpn/paid_checkout.py (new)
backend/src/flexvpn/paid_fulfillment.py
backend/src/flexvpn/paid_mutations.py
backend/src/flexvpn/paid_provider_contract.py
backend/src/flexvpn/payment_settlement.py
backend/src/flexvpn/payments.py
backend/src/flexvpn/provisioning.py
backend/src/flexvpn/subscription_api.py
backend/tests/conftest.py
backend/tests/paid_fixtures.py (new)
backend/tests/test_gift_migration.py
backend/tests/test_gifts.py
backend/tests/test_inventory.py
backend/tests/test_live_provisioning_migration.py
backend/tests/test_orders_migration.py
backend/tests/test_orders_wallet.py
backend/tests/test_paid_checkout.py (new)
backend/tests/test_paid_fulfillment.py
backend/tests/test_paid_reenable.py
backend/tests/test_payment_migration.py
backend/tests/test_payments.py
backend/tests/test_promotions_controls.py
backend/tests/test_promotions_migration.py
backend/tests/test_refund_migration.py
backend/tests/test_refunds.py
backend/tests/test_reliability_migration.py
backend/tests/test_renewal_migration.py
backend/tests/test_sms_migration.py
backend/tests/test_sms_settlement.py
backend/tests/test_test_offer_migration.py
docs/IMPLEMENTATION_STATUS.md
docs/PHASE3E3.md
```

This checkpoint document is the only additional file changed during the preservation turn.

## Repository and verified baseline

- Repository: `/workspace/flexvpn.`
- Remote: `https://github.com/azumirax/flexvpn..git`
- Feature branch: `feat/phase3-e3a-paid-provider-fulfillment`
- Verified base main: `d36adbea9446f527d32e895ed6e7d7f70e8ac0a1`.
  Fresh fetch/remote comparison was done before implementation. E.2 PR #15 was merged;
  post-merge main CI run `37246028152` succeeded. Do not reinterpret this as new feature CI.
- Checkpoint commit subject: `WIP: checkpoint Phase 3-E.3A paid provider fulfillment`.
  Its SHA is supplied in the checkpoint report; use `git log -1 --format='%H %s'` to
  identify it rather than embedding a self-referential SHA in this commit.
- Base migration: `0015_live_provisioning`.
- Current source head and isolated database revision: **`0016_paid_fulfillment`**.
  `alembic heads` and read-only `alembic current` confirmed this at checkpoint time.
- No E.3A PR existed when checked at checkpoint time. Push this branch only; no new PR
  is needed for the pause. No feature CI success is claimed.
- Read `AGENTS.md`, `FLEXVPN_SPEC.md`, `docs/REQUIREMENTS_TRACEABILITY.md`, and
  `docs/PHASE3E3.md` before resuming. Relevant scope includes
  Q09/Q10/Q13/Q17–Q20/Q29/Q35/Q48/Q50/Q52–Q54/Q58/Q60/Q62/Q64 and F08/F13/F22/F24/F25.

## Authoritative owner decisions — do not ask them again

1. **Cross-Group renewal is blocked before payment or other financial action.** A selected
   renewal plan must resolve to the existing subscription's same provider Group. No
   migration, silent remapping or replacement Group in E.3A. A separate design/test effort
   must precede any future cross-Group service migration.
2. Ordinary accepted paid purchases and renewals automatically use the existing durable
   `order.fulfillment_requested` path. No Admin approval. Provider trouble never reverses
   accepted money, auto-refunds, requires repayment, duplicates an account/renewal/term,
   or fabricates success. Preserve financial and provider histories.
3. Temporary trouble remains pending and safely reconciles/retries for up to one hour.
   One durable Admin alert after approximately two minutes, one resolved intent if it
   recovers, one manual-review intent after one hour or definitive impossibility. Reuse
   Owner/existing service/provider permissions; no broad new permission. No Telegram send.
4. **Every new funding/payment action** requires a fresh read-only health check plus exact
   configured Group verification, **before opening the financial transaction**. No DB or
   financial lock across network access, and no cached availability to skip the check.
   The handoff expires after **120 seconds**; obtain fresh verification again if older
   when the action begins. Failure blocks funding/payment before creating a payment
   attempt. Verify again before actual fulfillment mutations. This latest approval has
   been documented but has **not** been implemented.
5. Sellable ordinary products require an enabled valid ProvisioningProfile, connection
   and freshly verified real active Group. Incomplete disabled/unpublished configurations
   may be saved but cannot be activated/sold or used for manual Admin service creation.
   Disabled/deleted/unavailable/unverifiable mappings block new sales and emit an Admin
   intent; existing subscriptions remain unchanged. Never infer another Group.
6. Global service validity configuration defaults to `START_ON_FIRST_CONNECTION`, for
   new services and expired renewals. It is not per-plan. No alternative mode's semantics
   are approved. New services remain On Hold without local invented expiry; first
   qualifying provider traffic and provider-confirmed expiry establish activation.
7. Active renewal uses fresh trusted usage, carries remaining traffic plus purchased
   traffic and replaces time with the new duration; it never stacks remaining days.
8. Never-used On Hold renewal adds traffic only, preserves waiting duration, leaves
   expiry unset, stays On Hold, and exposes a warning before confirmation.
9. Expired renewal returns to waiting for a new qualifying connection under the default
   global setting. Its new duration does not begin at payment or renewal mutation.
10. **Disabled renewal is allowed. The service stays Disabled. Renewed validity is frozen
    and does not run while Disabled. The full new duration starts only at successful,
    authorized re-enable, with verified provider expiry.** Inform the customer that it
    remains disabled and advise contacting support. Five disabled days must not consume
    five days of a new 30-day entitlement.
11. PasarGuard next-plan activation is approved **only** for the narrowly scoped
    **Disabled + pending-renewal authorized re-enable**. Before mutation retain immutable
    fresh limit/current usage/calculated remaining/lifetime usage where available and
    pending entitlement. Preserve the exact finite remaining traffic despite the current
    counter reset. Treat resettable provider usage separately from append-only FlexVPN
    history. Verify read-back before confirming success. Lost responses require existing
    account reconciliation, never blind activation retry. Replays must not reset twice,
    add twice, start another duration, or duplicate terms. Deterministic and owned live
    validation are required; source/live divergence or unsafe arithmetic requires stopping.
12. **Approved v5.4.1 fallback for the specific affected later re-enable lifecycle:**
    never-used/On Hold → Disabled → renewed while Disabled → approved next-plan
    activation → later Disabled again → authorized re-enable. Use durable FlexVPN
    evidence, not heuristics. When stale On Hold duration cannot safely be cleared:
    **keep Disabled, preserve traffic and current expiry/validity, perform no unsafe
    provider write, emit exactly one durable manual-review intent, do not automatically
    retry the unsafe write, and never fabricate success.** Unaffected subscriptions keep
    normal behavior. The owner explicitly approved retaining this fallback in E.3A;
    **it must not block completion** once safety/idempotency criteria pass. Actual provider
    correction is deferred to a separately approved future change. No extra workaround.
13. E.2 safety remains mandatory: deterministic owned account identity, durable operation
    IDs, read-back, immutable usage/term/audit history, short transactions, reconciliation,
    bounded leases/retries, no financial locks over HTTP, no secret-bearing logs/outbox.
14. Persian text must be concise, natural, semi-formal/slightly friendly, without internal
    provider/error details. Later non-obvious Admin controls need `i` help; typed metadata
    is appropriate now, final UI is not.
15. **Actual Telegram delivery is deferred. Only durable notification/alert intents are
    in E.3A.** Also defer Auto-renew provider dispatch, Gift purchase/renewal fulfillment,
    final Bot/Admin UI, browser Admin sign-in, x-ui, production deployment and all E.3B.
16. After E.3A implementation and full validation eventually finish: review, commit, push
    and create a **draft** PR only; do not merge/deploy/mark Ready. This checkpoint is an
    explicit exception allowing an incomplete WIP commit and branch push now.

## Completed, with bounded evidence

- Same-Group rejection at ordinary self-renewal quotation, wallet funding reservation
  and new bank payment-attempt boundaries. The check precedes expired-attempt closure.
  Reusable existing live payment attempts retain historical behavior. Four dedicated
  tests prove rejection before new financial effects and same-Group success.
- Safe Persian `renewal_group_unavailable` error; no Group migration implemented.
- PasarGuard adapter contracts for absolute renewal, finite next-plan staging and
  single-attempt next-plan activation; normalized next-plan evidence distinguishes a
  missing provider field from an observed empty next plan.
- Finite renewal/re-enable planning and strict read-back calculations: counters,
  lifetime usage, exact finite entitlement, provider activation time and full duration.
  Adapter/calculation tests passed; this is not live proof.
- Durable pending-renewal execution through the provider operation executor, immutable
  intent/dispatch/result retention and read-back confirmation. The three executed new
  integration scenarios covered initial activation, lost activation response recovery,
  finite current-counter reset/lifetime preservation and replay without a second reset.
- The approved later-re-enable fallback was exercised for affected never-used services,
  repeated requests and one manual-review intent; unaffected formerly active services
  retained ordinary repeated disable/re-enable behavior. No provider write in fallback.

## Partially implemented — do not claim the full flow works

- `paid_fulfillment.py`: ordinary paid-order worker, subscription advisory mutex, frozen
  renewal planning, delivery state, delayed/resolved/manual-review notification intents,
  and retry/deadline scaffolding. This has **not** been tested as a complete automatic
  purchase/payment/worker pipeline.
- `outbox.claim_events(..., ordinary_paid_orders=True)` filters self-paid orders and
  excludes AutoRenewAttempt orders, leaving deferred Gift/Auto-renew work unclaimed.
- `worker.subscription_operations` now calls paid maintenance inside the existing
  `FLEXVPN_PROVIDER_MUTATIONS_ENABLED` gate. **This wiring was added after the 294-test
  run; do not enable it against real accounts.**
- `OrderProviderSelection` persistence and consumption exist, but **no order-creation
  path currently writes these selections**. The paid worker currently routes missing
  selections to manual review. This is a critical incomplete integration, not a feature.
- Product mapping `profile_id` is optional groundwork; supplied profiles are checked
  against the Group. Catalog publication/activation and the mapping API have not yet
  been updated to require/expose the complete approved configuration.
- Migration 0016 adds term validity-start metadata, nullable prior expiry plus prior
  activation rollback evidence, fulfillment/selection/intent/dispatch/result tables,
  append-only triggers and provider-evidence subscription guards. It applied locally;
  complete historical migration/constraint/downgrade verification is outstanding.
- Subscription success consumes retained mutation results; refunds restore prior
  activation/expiry and preserve disabled/On Hold rollback states. Focused subscription
  and refund tests passed before the final polling/selection edits.
- Global typed validity settings and Admin GET/POST `/admin/service-validity/settings`
  with Persian help metadata exist; dedicated API/RBAC/integration tests are outstanding.
- `OrderView.renewal_warning` now exposes the On Hold warning for self-renewal, added
  after the last runtime regression. Delayed/disabled notification strings exist, but
  full presentation/confirmation contract coverage remains outstanding.
- Polling now compares the confirmed provider limit after counter resets, gates traffic
  by the current term time, and deduplicates activation per term. These latest changes
  have structural checks only; renewed-cycle traffic baselines still need review/tests.

## Not started / exact next work

1. Implement the approved fresh pre-financial health + exact Group check and 120-second
   handoff. Existing order/funding/payment domain functions use synchronous caller-owned
   transactions; perform network work in an orchestration boundary outside those locks,
   then validate the exact immutable selection/handoff before financial effects. Cover
   wallet-funded acceptance as well as bank attempts, idempotent replay, delayed/stale
   handoff, unavailable provider/Group and no new financial effects on rejection.
2. Complete explicit Profile+Group catalog/mapping configuration and sale/manual-service
   gates. Freeze the selected version, mapping, profile, Group, connection and origin on
   ordinary orders; never infer or silently remap. Keep historical paid evidence intact.
   Update existing fixtures meaningfully rather than bypassing the new guarantees.
3. Validate the paid worker end-to-end: new purchase, lost create response, exactly-once
   delivery, active/On Hold/expired/disabled renewal, replay, refunds, concurrent workers,
   customer status, and no duplicate money/account/term or automatic refund.
4. Prove alert/retry behavior with deterministic time: one two-minute alert, one recovery,
   one definitive/one-hour manual-review intent, bounded dispatch/reconciliation, no
   Telegram delivery. Review crash recovery around dispatch markers and local commits.
5. Finish renewed first-connection polling using a trustworthy current-cycle usage/time
   baseline. Confirm historical current usage cannot activate a new expired-renewal cycle.
6. Test settings/warnings/RBAC, outbox exclusions, append-only evidence, selection and
   mutation foreign-key consistency, historical migration preservation and safe downgrade
   rejection where new history exists. Historical tests using older schemas will need
   careful fixtures, not weakened database guards.
7. Review unresolved safety details already identified: provider state/expiry changes
   between renewal preparation and dispatch (currently quota/reset lineage is checked),
   current profile/connection/origin versus frozen paid selection, definitive-failure
   escalation timing, resumed fallback operations after crashes, and refund/usage
   baselines after a provider counter reset. These are review items, not verified fixes.
8. Run focused tests until stable, then one full backend regression, Ruff/format/mypy,
   migration checks/round trip where supported, installed-wheel validation and relevant
   container checks. No web UI was touched. Do not repeat already-passed broad tests
   without a new change or unresolved concern.
9. Complete controlled live validation and cleanup below, then update phase/status/
   traceability documentation and prepare the final draft PR. Stop after E.3A.

## Tests and exact existing results

Most recent executed runtime command (isolated PostgreSQL, **294 passed**, one existing
Starlette/httpx deprecation warning, **118.02 seconds**):

```text
.venv/bin/pytest -q tests/test_paid_reenable.py tests/test_paid_fulfillment.py \
  tests/test_paid_provider_contract.py tests/test_live_provisioning.py \
  tests/test_provider_mutations.py tests/test_pasarguard.py \
  tests/test_subscriptions.py tests/test_refunds.py --tb=short
```

This command used `TEST_DATABASE_URL` pointing to isolated `flexvpn_e3_test`. It ran the
original **three** `test_paid_reenable.py` parameter cases. After collection, that file
was extended with a fourth lost-staging-response case and stronger retained-state/count
assertions; **those additions have not run**. Later worker wiring, order warning, frozen
mapping consumption and polling edits also have **not** had a runtime regression yet.

Earlier recorded results, not additional coverage counts to sum:

- Same-Group + order/wallet/payment focus: **126 passed**, 56.62 seconds.
- Adapter/contract focus: **104 passed**, 0.59 seconds.
- Dedicated same-Group rerun after boundary ordering change: **4 passed**, 2.98 seconds.
- Broader intermediate run: 186 passed / 1 failed (refund fixture lacked a same-Group
  mapping). Fixture corrected; targeted rerun **1 passed**, 2.08 seconds. The subsequent
  294-test run included the corrected refund tests and passed.
- First pending-renewal/fallback integration run: **3 passed**, 5.51 seconds. A prior
  attempt failed at setup because sandbox network access blocked local PostgreSQL;
  rerunning with authorized network access produced the passing result.
- Checkpoint structural checks: Ruff lint passed; strict mypy passed for **74 source
  files**; format initially found one missing blank line in `provisioning.py`, fixed as
  whitespace only before the hard stop. A subsequent format command used the wrong
  working directory and did not execute. No further checks or tests were run after
  the hard stop; final whole-tree formatting is not newly verified.
- Source migration head and database current revision: `0016_paid_fulfillment`.
  An earlier draft migration upgrade/check and downgrade to 0015 passed; the current
  expanded draft was subsequently upgraded. Do not claim the final draft's full
  upgrade/check/downgrade/history suite has passed.
- **Not run:** full E.3A regression, installed-wheel validation, new CI acceptance,
  complete paid-worker/pre-payment tests or any E.3A live provider test.

New test files: `test_paid_fulfillment.py` (four financial Group guards),
`test_paid_provider_contract.py` (24 planning/read-back/adapter cases),
`test_paid_reenable.py` (now four lifecycle cases, three previously executed).
`test_refunds.py` has one fixture mapping correction. Do not rerun the full suite merely
for this checkpoint; the owner requested only inexpensive structural checks.

## Live provider state, credential boundary and cleanup

- **No E.3A live authentication request was executed. No E.3A provider account was
  created, read, mutated or deleted.** There are no known current-run owned provider IDs
  or subscription/config files to preserve, and no current-run provider cleanup due.
  Do not claim the remote panel has no other accounts; it has not been inspected here.
- Approved test panel origin: `https://panel.example.com`, PasarGuard v5.4.1, X-Api-Key.
  On resumption, freshly discover the unique active Group named **Test**. Never treat a
  historical Group ID (including ID 9 used in synthetic tests) as authorization.
- The owner supplied a real temporary credential and authorized ephemeral direct
  outbound use without requiring an existing environment binding. It was **not absent**.
  However automatic approval review rejected a proposed scripted transfer before it
  executed because embedding the credential in a recorded command violated the required
  secret handling. No protected chat-to-runtime credential channel was available.
  Do not repeat that rejected approach or claim authentication rejected the credential.
- No real temporary credential was written into repository files, documentation,
  fixtures, database, runtime configuration or a temporary credential file. A broad
  scan also found the unchanged baseline `test_pasarguard.py` fixture; the source labels
  it synthetic and uses MockTransport. Its value is intentionally not reproduced here.
- **Live provider access is still required for continuation.** The owner may revoke the
  current temporary key during the pause and supply a new ephemeral credential on resume.
  Never assume the old credential still exists; do not put any credential in this handoff,
  commands/log output, git, DB, audit, reports, screenshots, CI or PR content.
- Required live work: isolated synthetic paid order through the real paid worker;
  owned new account and replay; privately coordinated owner first-use connection and
  verified expiry; active renewal/time replacement; never-used On Hold traffic-only
  renewal; disabled renewal/frozen duration/authorized next-plan re-enable with exact
  remaining and lifetime reconciliation; affected later-re-enable manual-review fallback;
  expired renewal and new qualifying connection; no duplicate entitlements; cleanup only
  after current-run ownership proof, with independent absence verification and immutable
  local evidence retained. No destructive fault injection or real financial transfers.
- If authentication fails, stop and say only that the temporary credential was rejected.
  If live behavior contradicts verified source or exact traffic preservation cannot be
  proven, stop and ask the owner. Never invent another provider workaround.
- Do not emit the live-completion key-revocation notice until required live validation
  and cleanup are fully complete. That condition has **not** been met at this checkpoint.

## Verified source findings / local execution artifacts

Official PasarGuard source inspected at commit
`b56ffe369f542152c52c69733205baeaf3f6e4cd` (v5.4.1). Local non-secret copies may remain in
`/tmp/flexvpn-e3-provider/`: `crud_user.py`, `model_user.py`, `operation_user.py`, `db_models.py`.
These are ephemeral references, not repository artifacts or a patched provider.

- `_resolve_enabled_user_status` checks expired/limited, then selects On Hold when its
  duration is non-null. Normal update validates zero/null duration to null and only
  assigns non-null values, so it cannot clear an existing duration.
- `reset_user_by_next` consumes the staged plan, resets current usage while retaining
  historical usage, uses provider activation time plus plan seconds, and leaves the
  stale On Hold duration. Lifetime usage aggregates retained reset history plus current.
- Ordinary quota changes do not reset current usage. An absolute zero expiry clears it;
  omitted/null expiry does not request the same update. Stage the approved next plan
  with no template, exact finite remaining traffic and no add-remaining option.
- First-traffic scheduling clears On Hold fields and assigns a new expiry, making an
  intermediate On Hold status unsafe for preserving the original later-re-enable expiry.

Local runtime: pinned backend `.venv` installed with `uv sync --frozen`; Python 3.12.
PostgreSQL container `flexvpn-e3-postgres`, image `postgres:17.11-alpine`, was still running
at checkpoint time, bound to local port 5432, database `flexvpn_e3_test`. All database
contents are synthetic test data. No live credential is in it. Reuse it only for isolated
E.3 tests if still present; do not rely on container or `/tmp` survival across sessions.
The synthetic local database setup remains discoverable in session tooling; configure a
new isolated test database using repository conventions if the environment is replaced.
Network permission is needed even for local PostgreSQL in this sandbox. No Redis service
or complete application container stack was started for E.3A. No production deployment.

## Complete changed-file manifest

All paths below are relative to the repository root. The checkpoint retains them together:

```text
backend/src/flexvpn/models.py
backend/src/flexvpn/orders.py
backend/src/flexvpn/outbox.py
backend/src/flexvpn/payments.py
backend/src/flexvpn/provider_config.py
backend/src/flexvpn/providers/base.py
backend/src/flexvpn/providers/pasarguard.py
backend/src/flexvpn/provisioning.py
backend/src/flexvpn/refunds.py
backend/src/flexvpn/renewal_admin_api.py
backend/src/flexvpn/renewal_settings.py
backend/src/flexvpn/subscriptions.py
backend/src/flexvpn/worker.py
backend/src/flexvpn/migrations/versions/0016_paid_fulfillment.py
backend/src/flexvpn/paid_fulfillment.py
backend/src/flexvpn/paid_mutations.py
backend/src/flexvpn/paid_provider_contract.py
backend/tests/test_paid_fulfillment.py
backend/tests/test_paid_provider_contract.py
backend/tests/test_paid_reenable.py
backend/tests/test_refunds.py
docs/IMPLEMENTATION_STATUS.md
docs/REQUIREMENTS_TRACEABILITY.md
docs/PHASE3E3.md
docs/PHASE3E3_CHECKPOINT.md
```

## Pasteable continuation instruction

Continue FlexVPN E.3A from the pushed WIP checkpoint on
`feat/phase3-e3a-paid-provider-fulfillment` in `/workspace/flexvpn.`. Read
`docs/PHASE3E3_CHECKPOINT.md` and `docs/PHASE3E3.md` first, preserve the checkpoint, and
resume the exact remaining work without redoing completed checks. Honor all recorded
approvals, including the non-blocking later-re-enable manual-review fallback and fresh
pre-financial verification with a 120-second handoff. Do not assume the previous temporary
credential is available. Complete E.3A only; no E.3B, merge, deployment or Telegram sends.
