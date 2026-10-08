# Phase 3-E.3 — Current status (synchronized 2026-10-08)

The Phase 3-E.3 work is complete and merged. PR #16 (E.3A) and PR #17 (E.3B)
were merged successfully. E.3A post-merge CI, E.3B PR CI, and E.3B post-merge
CI run `37827474431` succeeded. The current main SHA is
`39497ede1bcfddc21bc3f80aea0897100efd3491`.

E.3B extends the E.3A provider fulfillment pipeline to auto-renew and gift
purchase/renewal while preserving exact Group/Profile and beneficiary ownership,
reconciliation/idempotency/lifecycle/inventory rules, and no-new-migration scope.
The migration head remains `0016_paid_fulfillment`. E.3B implementation commit:
`25a8268c93931111cf6a917c04d9fc17de813299`. Focused validation recorded 2 focused
E.3B tests plus 199 regression tests passed; branch CI `37822136028` and PR #17 CI
`37824870958` succeeded.

This documentation records implementation and CI status only. No production
deployment has occurred. Final Telegram Bot/Admin UI, browser Admin sign-in, x-ui,
and other separately deferred work remain deferred. Phase 4 is next; it has not
started.

The earlier checkpoint below is retained as historical evidence. Statements there
that describe E.3A as awaiting PR/CI or unmerged are superseded by this section.

# Phase 3-E.3 — Task 1 / Part A

Status: **E.3A LIVE VALIDATION PASSED; accounts 2847/2848/2849 are verified deleted by ID and username. Full E.3A completion remains gated on green Draft PR/CI; unmerged and undeployed.**
See [PHASE3E3_CHECKPOINT.md](PHASE3E3_CHECKPOINT.md) for the exact continuation state.
Its final live acceptance and continuity/configuration closure sections supersede historical blocked and WIP statements below.
**E.3A CONTINUITY AUDIT: PASS** (2026-10-08); Draft PR/CI remains required.
Repository: `/workspace/flexvpn.`. Verified base main:
`d36adbea9446f527d32e895ed6e7d7f70e8ac0a1` (fresh fetch and GitHub remote check).
E.2 PR #15 is merged; post-merge main CI run `37246028152` succeeded.
Feature branch: `feat/phase3-e3a-paid-provider-fulfillment`.
Verified base migration head: `0015_live_provisioning`. Draft E.3 migration:
`0016_paid_fulfillment` (local targeted integration validated; remote CI pending).

Scope contributes to Q09/Q10/Q13/Q17–Q20/Q29/Q35/Q48/Q50/Q52–Q54/Q58/Q60/Q62/Q64,
F08/F13/F22/F24/F25. No whole-project requirement is marked complete.

## Approved owner decisions

- Ordinary accepted paid purchases and renewals must automatically use the existing
  `order.fulfillment_requested` outbox path. Payment acceptance and provider success
  remain separate; provider failure never reverses payment, auto-refunds, or requires
  another payment.
- Temporary fulfillment failure retries safely for up to one hour. Reconcile uncertain
  mutations first. Emit one durable Admin alert after approximately two minutes, one
  resolved intent on recovery, and one manual-review intent after one hour. Definitive
  failure retains payment, entitlement, history and evidence for Admin review.
- Before starting payment, validate the immutable product/version/provider mapping,
  enabled ProvisioningProfile, connection and freshly verified active real Group.
  Incomplete disabled/unpublished configuration may be saved; it is not sellable or
  usable for manual service creation. Mapping failures block new sales, alert Admin,
  and leave existing services unchanged. Never infer or select a replacement Group.
- Owner configuration clarification: available publication requires an explicit valid
  Profile and atomically creates its exact mapping. Activation/selection/sellability
  enforce complete configuration; incomplete snapshots remain Disabled/unpublished.
  Rejected fresh pre-sale verification commits a deduplicated durable Admin outage
  intent outside financial rollback, with one resolved intent on verified recovery.
  Existing subscriptions remain untouched; no Telegram delivery is implemented.
- Service validity start is a global operational setting, default
  `START_ON_FIRST_CONNECTION`; no unspecified alternate mode is authorized. New
  subscriptions start On Hold with no fabricated expiry or timeout activation.
  Retain first qualifying traffic evidence and synchronize trustworthy provider expiry.
- Active renewal carries fresh remaining traffic plus purchased traffic and replaces
  the time entitlement with the new duration; time never stacks.
- Never-used On Hold renewal adds traffic only, retains waiting duration, leaves expiry
  unset and requires a warning contract before confirmation.
- Expired renewal defaults to waiting for first qualifying connection again. This is
  globally configurable only within authoritatively defined modes.
- Disabled renewal is allowed and retains purchased entitlement while staying disabled.
  **Renewed validity stays pending/frozen until authorized Admin re-enable, then the
  full newly purchased duration starts. Disabled time never consumes it.** Customer
  wording must explain that the service remains disabled and suggest contacting support.
- Owner clarification: an ordinary renewal plan must resolve to the existing service's
  **same provider Group**. Reject a different Group before any financial action. No
  remapping or cross-Group service migration is authorized in E.3A; migration needs
  separate design and tests.
- Preserve E.2 deterministic account identity, durable operation identity, ownership,
  read-back, append-only evidence, short transactions, bounded leases, idempotency and
  secret redaction. Never hold financial locks across provider HTTP calls.
- Customer Persian text is concise, natural, semi-formal and slightly friendly, with
  no internal provider/error details. Prepare durable notification/presentation contracts;
  do not send Telegram messages. Future non-obvious Admin options require an `i` help
  affordance; preserve typed help metadata where supported.

## Implemented checkpoint: same-Group renewal guard

Ordinary self-renewal checks the selected immutable version at order creation, funding
reservation and new bank-payment-attempt creation. A mapping changed after quotation
cannot authorize another Group at a later financial boundary. The existing subscription
is not changed. Existing live payment attempts retain their historical behavior.

Stable domain error: `renewal_group_unavailable`. Customer message:

> این طرح برای تمدید سرویس فعلی قابل استفاده نیست. لطفاً یکی از طرح‌های سازگار با همین سرویس رو انتخاب کن.

Gift and auto-renew dispatch remain outside this task. Their existing paths are retained.

## Approved disabled-renewal activation strategy

Inspected exact official PasarGuard v5.4.1 commit
`b56ffe369f542152c52c69733205baeaf3f6e4cd`, using read-only GitHub source access:

- `app/db/crud/user.py`, `_resolve_enabled_user_status`: retained On Hold duration
  selects `on_hold` during disabled-account re-enable.
- `app/models/user.py`, `UserWithValidator.validate_timeout`: zero/null duration becomes
  `None`; `modify_user` only assigns a non-null duration. Normal updates cannot clear
  the existing duration through this field.
- `reset_user_by_next` can establish expiry using provider activation time plus seconds.
  It also resets current usage, logs prior usage and consumes the staged next plan.
  The adapter extension and finite-entitlement/read-back calculation contracts are
  implemented and deterministically tested. Durable renewal and pending re-enable
  execution is connected to the provider operation executor; no live invocation has occurred.

The owner explicitly approved next-plan activation **only** for authorized re-enable of
a disabled service with a pending renewal. Capture fresh immutable quota/current usage/
remaining/lifetime/pending-entitlement evidence; preserve exact finite remaining traffic,
retain all historical usage and terms, verify state/counters/expiry by read-back, and
never blindly repeat activation after an uncertain result. Replays must not reset twice,
add traffic twice, start a second duration or append a second term. Live validation must
use only owned accounts; stop for source/live divergence or unprovable traffic preservation.
Ordinary renewals must not be replaced by this operation.

The owner also approved a narrow correction for later re-enables of the durably identified
never-used → disabled → renewed while disabled → next-plan activated → disabled again
lifecycle, with an explicit manual-review fallback if v5.4.1 cannot safely support it.
`reset_user_by_next` does **not** clear retained `on_hold_expire_duration`; normal re-enable
therefore selects On Hold again. A second active-status write would expose an intermediate
On Hold state to the provider activation scheduler, which can replace expiry. Repeating
next-plan activation would reset usage and re-anchor time. Neither is adopted as a correction.

The approved fallback is implemented: immutable initial never-used observations, disabled
renewal rollback evidence, retained On Hold duration at next-plan activation, successful
activation result, and a later successful disable identify affected services. A subsequent
authorized re-enable reads and retains owned provider evidence, performs no provider write,
records a failed operation with `reenable_manual_review`, and emits one deduplicated
`provider.reenable_manual_review` intent per affected subscription. Traffic, expiry and
disabled state remain unchanged. Unaffected subscriptions use ordinary re-enable behavior.
The owner explicitly approved retaining this fallback as the E.3A behavior and deferring
provider correction. This limitation must not block E.3A completion once its deterministic
safety/idempotency criteria pass. No additional workaround is authorized.

## Draft persistence changes

Migration 0016 adds explicit term validity-start metadata, nullable prior-expiry/current
activation rollback evidence, paid fulfillment state, immutable mutation intents,
dispatch markers and verified results. It preserves historical renewal semantics and
restricts new lifecycle changes to retained provider observations/results. The migration
applied to the isolated database; integration, historical preservation and downgrade tests
are still required. This is groundwork, not a completed fulfillment implementation.

## Remaining implementation gates

- Validate the newly wired ordinary paid outbox maintenance in the worker.
- Complete mandatory Profile/Group catalog and pre-payment availability validation and
  creation/consumption of immutable order provider selections.
- Complete renewed first-connection polling for new cycles and reset usage baselines.
- Validate the newly added `OrderView.renewal_warning` and complete delayed/status presentation.
- Validate retry deadlines/notification deduplication, concurrency, RBAC, immutable
  history and migrations across the full paid-order flow.
- Complete full regression, wheel validation, owned live acceptance and cleanup before
  publishing a completion draft PR. The owner separately authorized a WIP checkpoint
  commit and branch push now; this checkpoint does not signify completed implementation.

## Validation and live access

Focused regression ran against an isolated local PostgreSQL 17.11 database
`flexvpn_e3_test` with the pinned backend dependencies. Dedicated cases cover rejection
at quotation, funding and bank-attempt boundaries, zero new financial effects, retained
subscription Group, safe Persian text, and same-Group renewal success.

Executed checkpoint: `pytest -q tests/test_paid_fulfillment.py tests/test_orders_wallet.py
tests/test_payments.py` — **126 passed** (56.62 seconds; existing Starlette/httpx
deprecation warning). Ruff lint and formatting passed for changed Python files;
strict `mypy src` passed for all 70 source files. No full-suite result is claimed.
After moving the Group check before expired-attempt closure, the four dedicated tests
and changed-file lint/format checks passed again. `git diff --check` passed.

Provider adapter/read-back focus: `pytest -q tests/test_paid_provider_contract.py
tests/test_provider_mutations.py tests/test_pasarguard.py` — **104 passed**. Changed-file
Ruff/format and strict mypy (71 source files) passed at that checkpoint. This proves
calculation/request/read-back contracts, not durable worker replay or live behavior.

No full E.3 regression, installed-wheel, or controlled live validation has been completed.
No E.3 provider accounts have been created or mutated. The owner supplied a temporary
credential and authorized ephemeral outbound use, but this execution environment has no
protected channel to move it from chat to an outbound request without recorded tool input.
Automatic approval review rejected the attempted scripted credential transfer before it
executed. No authentication request was sent, so there is no credential-rejection finding.
The credential is not in repository files, documentation, the database or test fixtures.
Live validation remains technically blocked; the key-revocation completion notice is not due.

Live acceptance remains the owner's full isolated E.3 procedure: freshly discover the
unique active Test Group, owned new purchase/replay, owner-assisted first use, active,
On Hold, disabled/frozen/re-enabled and expired renewals, then ownership-checked deletion
and independent absence verification while retaining immutable local evidence. Never
hard-code the historical Group ID or mutate a real customer.

## Deferred

Auto-renew provider dispatch; Gift purchase/renewal fulfillment; actual Telegram delivery
and its consumer; final Bot/Admin UI; browser Admin sign-in; x-ui; production deployment;
E.3B. Cross-Group service migration is separately deferred. Stop after E.3A.

## Latest approved pre-payment verification rule

For **every new funding/payment action**, perform a fresh read-only provider health check
plus exact configured Group verification before opening the financial transaction. Hold
no database/financial lock over that network check. Do not use cached availability to skip
it. The verified handoff is valid for at most **120 seconds**; if older when the action
begins, check the provider and exact Group again. Failure blocks payment/funding before
any new payment attempt. Verify again before the eventual fulfillment mutation. This rule
is approved but not implemented at the checkpoint.

### Bank settlement after a verified attempt

The owner clarified during continuation that the 120-second handoff gates **new funding
and payment initiation**, not recognition of an external transfer. Once a bank attempt
was validly created and presented, valid SMS/manual settlement records PAID and the normal
financial effects exactly once even after 120 seconds or during a provider outage.
Settlement retains the existing durable fulfillment request. Provider failure affects
delivery only: pending reconciliation/retry, one approximately two-minute management
alert, recovery intent, or one-hour/definitive-failure manual review. No repayment,
automatic refund, duplicate attempt or fabricated delivery is permitted.

Deterministic acceptance must cover settlement before/after 120 seconds with an unavailable
provider, settlement after 120 seconds with an available provider, duplicate SMS/manual
settlement, recovery after PAID/pending, and outage through the manual-review threshold.

The latest recorded focused regression passed **294 tests in 118.02 seconds**; the exact
command, subsequent untested edits, structural checks and remaining work are recorded in
[PHASE3E3_CHECKPOINT.md](PHASE3E3_CHECKPOINT.md). No full regression or live acceptance
is claimed. Implementation stopped at the owner's checkpoint request.

## Owner-approved continuation decisions (2026-10-07)

An undispatched active-renewal intent may be superseded using fresh, owned provider
identity/state/expiry/usage evidence and the original paid entitlement. Retain the original
intent and append the revision; commit its dispatch marker before network mutation. A
marker-bearing operation must reconcile first and cannot be replanned merely because a
result is missing. Replanning replaces validity with the full purchased duration according
to the active-renewal contract; it does not stack the previous remaining time. Unprovable
lifecycle/configuration changes require durable manual review without a provider write.

After expired renewal, additional purchases before qualifying new-cycle usage add traffic
only. They preserve the first pending renewal duration and first-connection validity state.
Each purchase retains append-only history; historical usage cannot start that cycle, and
its pending duration activates once using qualifying new usage and provider expiry evidence.

Product-based manual provisioning must use the selected version's exact active mapping,
Profile and Group. The explicit API Profile must match; no custom override workflow is
included. Retain version/mapping on the immutable term, Profile on the immutable manual
record, and Group/connection/origin in subscription/binding evidence. Incomplete or invalid
configuration is rejected. Manual creation has no wallet effects; inventory reservation,
consumption and definitive-failure release retain their existing semantics.
