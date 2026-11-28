# Current synchronization (2026-10-08)

Phase 3-E.3A and Phase 3-E.3B are complete and merged. PR #16 and PR #17 merged
successfully. E.3A post-merge CI and E.3B PR CI succeeded; E.3B post-merge main CI
run `37827474431` succeeded. Current main is
`39497ede1bcfddc21bc3f80aea0897100efd3491`.

E.3B reuses the E.3A provider fulfillment pipeline for auto-renew and gift
purchase/renewal, preserving exact Group/Profile and beneficiary ownership,
reconciliation/idempotency/lifecycle/inventory rules. It adds no migration;
`0016_paid_fulfillment` remains the migration head. Implementation commit:
`25a8268c93931111cf6a917c04d9fc17de813299`. Validation: 2 focused E.3B tests plus
199 regression tests passed; branch CI `37822136028`; PR #17 CI `37824870958`.

No production deployment has occurred. Telegram delivery, final Bot/Admin UI,
browser Admin sign-in, x-ui, and other genuinely deferred work remain deferred.
Phase 4 is next and has not started.

The continuation checkpoint below is historical evidence. Its earlier statements
that E.3A remained gated on Draft PR/CI, that E.3B was not authorized, or that no
merge had occurred are superseded by this section; the historical test/live records
remain unchanged.

# Phase 3-E.3A continuation checkpoint

**E.3A LIVE VALIDATION PASSED. All owned accounts (2847, 2848, 2849) are independently verified absent. Full E.3A completion remains gated on green Draft PR/CI.**
This checkpoint preserves the validated implementation on top of
`3362e071cf5ab7b0e11a9359f1147858db6fe97c`, preserving
`2c6e3fe` in history. The current continuation section below supersedes historical
stop/ambiguity instructions. The final live acceptance section below is authoritative;
earlier sections retain historical progress, not current blockers or instructions.
No E.3B, merge, deployment, further live mutations or Telegram delivery is authorized.

## Continuity/configuration closure — 2026-10-08

**E.3A CONTINUITY AUDIT: PASS.** This closure supersedes the historical decision stop
below, on parent HEAD `6123e3946ba936ab23237dd98b2f135c968dcc7d`.

The owner required complete authoritative provisioning configuration for publication,
activation and sale. Products start Disabled; incomplete disabled snapshots remain
allowed. Available publication requires an explicit valid Profile and atomically creates
its exact mapping. Activation, selection and sellable queries enforce the matching
Profile, enabled Group, connection and verified origin. No replacement is inferred.
Manual/E.2 harnesses and affected catalog, payment, subscription, gift and promotion
fixtures now explicitly supply valid mappings. Historical migration fixtures retain
historical setup and immutable-history assertions without weakening current gates.

Rejected fresh pre-sale verification now commits a durable Admin unavailable intent
outside the rolled-back financial transaction. Product-serialized incident state
suppresses duplicate alerts, rejects older observations and emits one resolved intent
on verified recovery. Existing subscriptions remain untouched; no Telegram delivery was
added. The interrupted later-re-enable fallback remains terminal for running/uncertain
recovery, with one manual-review intent and zero provider writes.

The unreleased `0016_paid_fulfillment` remains the migration head and now includes
`provider_sale_health`. Empty upgrade/downgrade/schema drift and retained incident-history
protection are covered. A fresh disposable test database was used for the expanded draft;
earlier synthetic live evidence was retained. An existing database stamped with the
earlier draft 0016 is not automatically upgraded by this edited draft. No deployment
was performed.

Interruption reconciliation and validation:

- The initial 34 configuration/alert/re-enable cases passed. The subsequent integration
  attempt had 121 passes and 15 fixture failures; those failures were repaired.
- The durable pre-interruption focused log confirms **146 passed, 3 deselected,
  1 existing warning** in 62.89 seconds, including catalog configuration/publication,
  alerts, re-enable recovery, fulfillment, manual provisioning, mocked E.2 harness and
  empty migration roundtrip/drift. It was not rerun for reassurance.
- Resumption completed **19 distinct targeted checks**: 14 passed initially; three
  failures exposed two shadowed payment fixture imports and a historical gift fixture.
  Those three passed after repair, together with current gift funding and the new
  pre-sale incident downgrade guard: **5 passed, 1 existing warning**, 7.34 seconds.
  The 14 covered gifts, refunds, mapping history, immutable order terms, inventory,
  auto-renew pricing/availability, orders migration and promotion backfill.
- Focused mypy passed for the five edited application modules. Ruff checks and formatting
  passed for changed Python files. No full backend or live scenario was rerun. Formatting
  and the final return-type annotation introduce no untested behavioral change.

Focused command completed before interruption:

```text
pytest -q -p no:cacheprovider tests/test_catalog_provisioning.py tests/test_presale_health.py tests/test_paid_reenable.py tests/test_catalog.py tests/test_paid_fulfillment.py tests/test_live_provisioning.py tests/test_promotions_migration.py::test_empty_migration_upgrade_downgrade_and_drift tests/test_e2_live_harness.py -k 'not unknown' --tb=short
```

Final corrective/new checks:

```text
pytest -q -p no:cacheprovider tests/test_payments.py::test_catalog_and_policy_edits_keep_historical_attempt_terms tests/test_payments.py::test_checkout_example_has_two_exact_clean_units tests/test_gift_migration.py::test_gift_history_retained tests/test_gift_migration.py::test_sql_gift_funding_guard tests/test_promotions_migration.py::test_presale_incident_history_blocks_downgrade --tb=short
```

Both configuration gaps are closed and the crash-recovery fix is preserved and covered.
Every identified interrupted workstream is completed or explicitly superseded by the
retained results. No uncovered production drift remains within this closure. It is safe
to proceed to Draft PR/CI, which remains required before full E.3A completion. No Draft
PR, E.3B, merge or deployment was started. Earlier bounded live-coverage limits remain.

## Historical focused continuity audit — 2026-10-07 (superseded)

**ISSUES FOUND; final Draft PR preparation is paused for the owner's configuration
boundary decision.** Audited checkpoint HEAD `6123e3946ba936ab23237dd98b2f135c968dcc7d`.
This audit did not repeat live scenarios or the confirmed broad validation suites.

Interruption closure reviewed:

- `2c6e3fe`: incomplete checkout/selection/worker integration and a fourth unexecuted
  lost-staging test. The later 295-case run included that case; checkout integration,
  worker exclusions, settings and cycle tests subsequently entered the final focus/full run.
- `3362e07`: usage-limit preservation with unknown/incomplete focused summaries and
  fixture failures. The later isolated 18-case checkout, 334-case financial and final
  353/1,143-case runs superseded those incomplete results. Interrupted/deadlocked test
  execution was explicitly abandoned and replaced, not counted as passing evidence.
- Owner pauses: undispatched renewal supersession, additional waiting-cycle renewal and
  exact mapped manual provisioning are reflected in source and targeted tests. The
  retained 0016 migration preserves history and rejects unsafe downgrade; historical
  migration fixture repairs retain snapshot and immutable-history assertions.
- `e3558ba`: final deterministic checkpoint. The late manual harness mapping correction
  had seven mocked tests and the final 1,143-case run; Docker permission repair had
  rebuilt non-root API/worker checks. The only committed changes from there to
  `6123e39` were documentation, so there was no uncovered committed production drift.
- Live/provider pauses: initial blocked traffic acceptance, both owner traffic handoffs,
  delayed renewal and the interrupted approved nonzero reset were traced through the
  retained JSON evidence and harness assertions. The latter had not started and then
  completed exactly once. All three owned accounts have retained independent absence
  evidence; no interrupted live dispatch or cleanup is left unresolved.

One clear crash-recovery omission was reproduced and repaired during this audit:
`provisioning._execute_operation` only made the approved later-re-enable fallback
terminal when the previous status was pending. Recovery from running/uncertain preserved
the no-write rule and one manual-review intent but retried indefinitely. The narrow
fix treats the proven affected lifecycle's manual-review outcome as terminal on recovery
too. Two new synthetic recovery cases failed before the fix; the entire relevant file
then passed: `pytest -q -p no:cacheprovider tests/test_paid_reenable.py --tb=short`
— **6 passed, 1 existing warning, 8.95 seconds**. No real provider calls occurred.
This new production edit is covered by those tests and remains uncommitted pending
audit resolution; the old full-suite count is not presented as validation of this edit.

The configuration workstream is not fully closed:

- `catalog.publish_version`, `select_version`, `set_product_state` and selectable-product
  listing do not require a complete mapped Profile/Group. Checkout and manual creation
  do enforce their provider gates. The earlier owner-decision record says incomplete
  configuration cannot be activated, while the later summary describes sale/manual
  creation gating. Current publication creates/selects a version before its mapping can
  be added. Owner clarification is pending on whether E.3A must also gate catalog
  activation or intentionally keep publication independent of sale eligibility; no new
  publication workflow has been invented during this consistency audit.
- The documented Admin alert for rejected pre-sale mapping/provider verification is
  missing: `paid_checkout.verify` raises without a durable notification, and synchronous
  quote selection failures roll back. Existing post-payment fulfillment notices do not
  satisfy this separate requirement. This omission remains open at the decision stop.

The remaining reviewed financial, selection, same-Group, renewal, cycle, reset, manual
inventory and migration invariants are supported by source/tests and retained bounded
live evidence. Existing limits remain: roughly 15 seconds of live delayed dispatch,
synthetic received-payment/outage evidence, the approved provider manual-review fallback,
and unverified Draft PR/CI. No Draft PR, E.3B, merge or deployment was started.

## Final live acceptance and cleanup — 2026-10-07

Validated application HEAD: `e3558ba90192aeb52826c43e91df067ff6620778`, branch
`feat/phase3-e3a-paid-provider-fulfillment`. This final checkpoint changes documentation
only. On resumption the only working-tree changes were the three retained status
documents; source was unchanged. Credential availability was checked without exposing
its value, injected proxies were preserved, and complete fresh Group discovery confirmed
exactly one active `Test` (discovered ID 9, never a permanent configured constant).

Run `88816538-ebf9-4eee-9bfa-1309d3f420e7` used only owned account **2849**, username
`fx_0e85069b48abef7fb0e23278f77e2`, ownership marker
`flexvpn:15549e63-15a9-45e6-9b7f-4633e2b24a46`, and isolated synthetic financial state.
Frozen Profile `dfedfc08-27ea-45e2-8af0-4e9f0f179a8a`, connection
`a5d59b23-4880-41ed-af81-8227171f16f4`, mapped Group and panel origin were retained and
verified by production orchestration. No real customer, bank/SMS payment, or unrelated
configuration was used. The owner generated both traffic samples and confirmed
disconnection; Codex never acted as a VPN client. No further traffic was required.

| Remaining live scenario | Result and retained evidence |
| --- | --- |
| Used expired-service renewal | PASS: provider-confirmed Expired fixture renewed to On Hold, null expiry, 86,400-second pending duration, retained 10,491,880-byte current/lifetime baseline. Fixture expiry preparation is disclosed in the historical section below. |
| Historical-usage rejection | PASS: pre-traffic production polls rejected unchanged historical counters; no new activation/expiry or first-use event. |
| Additional pending-cycle renewal | PASS: +50,000,000 bytes from a two-day plan raised quota to 250,000,000 while preserving the original 86,400-second pending duration and unset expiry. |
| Renewed first qualifying use | PASS: owner traffic raised current/lifetime usage to 12,405,543, a 1,913,663-byte qualifying delta. Exactly one renewed-cycle activation; repeated polling retained expiry `2026-10-08T13:20:04.241017Z`. |
| Nonzero reset accounting | PASS: the single owner-approved disabled-renewal/re-enable exception completed with exact arithmetic below, one reset, no duplicate renewal or activation, and provider-confirmed full duration. |
| Delayed active renewal | PASS within bounded live scope: 15.015455 seconds of real undispatched delay, one append-only replan and one write; provider confirmed the freshly anchored full 172,800-second entitlement. |

The renewed-cycle provider expiry implies start `2026-10-07T13:20:04.241017Z` for
86,400 seconds. Application observed activation at latest provider traffic timestamp
`2026-10-07T13:22:22.422718Z`; that observation is not an exact first-session timestamp.
Polling did not silently extend provider expiry. Initial and renewed first-use events
totalled two, with no duplicate new-cycle event.

Delayed renewal was already complete before interruption and was not repeated. Order
`e502ec9b-0c90-48f8-9a26-04106b310a2d`, operation
`8eaad987-b0e4-4ee8-acf3-b1026ee1cf99` retained original intent expiry
`2026-10-09T13:26:13.549183Z` and appended a replan with provider-confirmed expiry
`2026-10-09T13:26:29.467247Z`. It added 50,000,000 bytes, yielding quota 300,000,000,
usage/lifetime 12,405,543 and remaining 287,594,457. This preserved the full purchased
duration from the fresh dispatch anchor; time did not stack onto the previous term.

### Interrupted-sequence reconciliation and exact nonzero accounting

Fresh provider read-back at `2026-10-07T20:35:11.511710Z` matched the delayed-renewal
result. Durable operations, intents, dispatches and results showed the initial provision
and three renewals succeeded, no uncertain dispatch, and **no start of the approved
nonzero disable/renew/re-enable sequence**. Therefore exactly that one sequence was
executed, without repeating prior purchase, replay, fallback, configuration or traffic
tests. Synthetic renewal order: `4bf18256-1363-45ce-9bde-d75a4f981046`.

| Provider evidence | Before sequence | After disabled renewal / before reset | After authorized re-enable/reset |
| --- | ---: | ---: | ---: |
| Lifecycle | Active | Disabled | Active |
| Limit, bytes | 300,000,000 | 350,000,000 | 337,594,457 |
| Current usage, bytes | 12,405,543 | 12,405,543 | 0 |
| Lifetime usage, bytes | 12,405,543 | 12,405,543 | 12,405,543 |
| Remaining traffic, bytes | 287,594,457 | 337,594,457 | 337,594,457 |

Purchased entitlement was exactly **50,000,000 bytes and 172,800 seconds**:
`287,594,457 + 50,000,000 = 337,594,457` and
`350,000,000 - 12,405,543 = 337,594,457`. Resetting current usage preserved lifetime
history and exact remaining bytes: no traffic loss or duplicate entitlement. Renewal
stayed Disabled with expiry unset and full duration pending until authorized re-enable.
Provider activation was `2026-10-07T20:37:34.321275Z`, expiry
`2026-10-09T20:37:34.321275Z`: exactly 172,800 seconds. No next plan remained staged.

Durable and instrumented request evidence confirmed one renewal settlement, one renewal
term, one reset dispatch and one provider reset call. The three new operations
(disable, renewal, enable) succeeded. Exactly four scenario writes targeted 2849:
disable, renew, stage, activate-next/reset; no second reset or duplicate activation.
First-connection event count stayed two. The earlier approved later-re-enable fallback
remains PASS with one durable manual-review intent and zero unsafe writes; it was not
rerun or falsely converted into success.

### Final cleanup and targeted regression

Ownership was checked immediately before deletion. Account **2849** / username
`fx_0e85069b48abef7fb0e23278f77e2` was deleted with **HTTP 204**. Independent fresh
queries by **ID returned HTTP 404** and by **username returned HTTP 404**, verified
`2026-10-07T20:37:35.694053Z`. Accounts 2847/2848 remained previously cleaned and were
not reused. All recorded writes were guarded by exact owned ID/username/marker/Group;
there were no unrelated mutation targets. This establishes this validation's scope,
not an assertion that other panel users performed no concurrent activity.

Sanitized durable evidence outside Git: `manifest.json`, `renewed-cycle.json`,
`completion.json`, and `nonzero-reset.json` under `/tmp/flexvpn-e3a-usage-I3cZi7oD/`,
plus normalized application evidence in isolated `flexvpn_e3a_usage_test`. Manifest
status is `live_validation_passed_cleaned`, cleanup pending is false. Runtime files,
credentials, subscriptions and database contents are excluded from this checkpoint;
this document preserves results if the temporary environment is replaced.

Post-live regression on separate `flexvpn_e3a_postlive_test`, using the existing locked
environment (from `backend/`, with `PYTHONDONTWRITEBYTECODE=1`):

```text
pytest -q -p no:cacheprovider tests/test_paid_cycle.py tests/test_paid_reenable.py tests/test_paid_renewal_recovery.py::test_undispatched_recovery_supersedes_once_and_preserves_full_duration tests/test_paid_provider_contract.py::test_disabled_reenable_balances_reset_and_starts_full_duration_after_five_days
```

**13 passed, 1 existing Starlette/httpx deprecation warning, 21.57 seconds.** No
application source changed and no full-suite rerun is claimed. Documentation diff
whitespace and credential-pattern scan passed; only the three status documents enter
Git. The dedicated PostgreSQL container is stopped with synthetic evidence retained.

Remaining limits: live delayed dispatch covered approximately 15 seconds, not multi-hour
delay or concurrent consumption; longer-delay behavior has deterministic coverage.
Payment acceptance used synthetic received-payment evidence and local adapter outage,
not real bank/SMS or a real panel outage. Exact first-session timestamp is not exposed
by the observed usage timestamp. These limits do not reopen the completed bounded live
checks. **Draft PR/CI is not verified green; full E.3A is not marked complete.**
No E.3B, merge or deployment occurred.

## Historical owner-generated usage handoff — 2026-10-07 (superseded)

The following records the earlier pause only; its pending traffic/cleanup instructions
are superseded by final acceptance above and must not be repeated.

HEAD remains `e3558ba90192aeb52826c43e91df067ff6620778` on the requested branch.
The pre-existing three documentation edits are retained; application source is unchanged.
Earlier PASS scenarios were not rerun. Old accounts 2847/2848 were not reused.

One new owned manual fixture, account **2849**, username
`fx_0e85069b48abef7fb0e23278f77e2`, was created for remaining usage-dependent tests.
It used isolated database `flexvpn_e3a_usage_test`, fresh unique active Test Group
discovery (ID 9), exact mapped Profile/connection, 100,000,000 bytes and a one-day
initial term. No initial paid-purchase/payment scenario was rerun.

After the owner explicitly confirmed initial traffic and disconnection, fresh provider
reads showed Active with **10,491,880 bytes current and lifetime usage**, stable across
reads. The original provider expiry was `2026-10-08T13:07:04.240935Z`. To prepare the
expired-service fixture, only that manually seeded, unpaid account's provider expiry
was shortened to `2026-10-07T13:16:56.723837Z`, with quota and counters unchanged.
The production poller consumed real usage/provider expiry; PasarGuard subsequently
reported Expired and the normal domain expiry transition was applied. This was explicit
test-fixture setup, not natural one-day expiration or purchased-duration validation.

Two isolated synthetic paid renewals then used the production checkout/fulfillment
orchestration and frozen target verification:

| Remaining acceptance | Current evidence |
| --- | --- |
| Expired renewal returns to first-connection waiting | PASS for preparation: On Hold, null expiry/timeout, 86,400-second pending duration, quota 200,000,000 bytes; historical counters retained. Actual new-cycle activation still awaits owner. |
| Historical usage rejection | PASS at observed pre-traffic polls: counters remain 10,491,880/10,491,880, `qualifying_cycle_usage` false, local activation/expiry unset, no new activation event. |
| Additional renewal before pending activation | PASS: a distinct 50,000,000-byte/two-day plan added traffic only; confirmed pending term/provider duration remains 86,400 seconds, not 172,800. |
| Nonzero traffic accounting | PASS for renewal carryover: final quota 250,000,000 minus used 10,491,880 equals remaining 239,508,120; current/lifetime usage unchanged. A nonzero reset and its counter lineage have not been exercised. |
| Delayed active-renewal timing | Not yet exercised in this continuation. |

Final pre-owner evidence at `2026-10-07T13:17:38.977634Z`: provider and local state
On Hold, expiry/activation unset, pending duration 86,400 seconds, counters as above.
Only the initial cycle has an activation event. Current confirmed renewed term:
see the private sanitized manifest and baseline in
`/tmp/flexvpn-e3a-usage-I3cZi7oD/manifest.json` and `renewed-cycle.json` in that directory.
They preserve ownership, frozen Profile/Group/connection/mapping, order/term IDs and
observations without credentials or subscription URLs.

**Owner handoff pending:** owner should generate a further 1–2 MB through this owned
subscription, disconnect immediately and explicitly confirm before continuation.
Codex did not act as a VPN client. Account 2849 must remain available for that step;
ownership-checked deletion and independent absence verification are still mandatory
when the remaining validation completes or is aborted. No cleanup success is claimed
for 2849. E.3A/CI completion, E.3B, merge and deployment are not claimed.

## Controlled live validation — 2026-10-07

Historical first-run results below are superseded by final acceptance above where they
describe missing traffic coverage or live blockers. Previously passed tests were retained.

This section supersedes earlier statements that no E.3A live access has occurred.
Validated source HEAD: `e3558ba90192aeb52826c43e91df067ff6620778`, branch
`feat/phase3-e3a-paid-provider-fulfillment`. The workspace initially held older main;
the exact remote checkpoint was fetched and checked out. Branch, HEAD, clean working
tree and API-key availability were verified before mutation. No application source
was changed. The injected proxy environment was preserved and outbound networking
used the approved network permission. Production adapter health confirmed v5.4.1;
complete Group discovery again returned exactly one enabled Group named `Test`, ID
`9`. This is a runtime discovery, not a configured constant.

Run `ddac0a38-2f13-475f-b715-af88869826a6` used isolated PostgreSQL 17.11 database
`flexvpn_e3a_live_test`, synthetic identities/catalog/ledger/payment evidence, and
the production paid-order outbox maintenance/executor. No real bank/SMS payment,
customer account, Telegram delivery, merge or deployment was involved.

| Requested scenario | Live result | Evidence / limitation |
| --- | --- | --- |
| 1. New paid purchase | PASS for delivery and waiting lifecycle | Frozen Profile/Group/connection/origin checked; one provider account, 10,000,000,001 bytes, 2,592,000-second On Hold duration, null expiry/timeout, zero usage. Actual first connection remains untested. |
| 2. Replay/idempotency | PASS | Funding, worker and executor replay added no provider account, journal, settlement or term. |
| 3. Reconciliation before retry | PASS for uncertain create | Locally discarded one successful create response after retaining ownership; worker recorded uncertainty then found the same owned account. Exactly one create request for that order; no provider corruption. |
| 4. Expired renewal / qualifying new-cycle activation | BLOCKED | No safe qualifying VPN traffic source was available; no previously used expired lifecycle or historical-usage activation rejection was tested live. |
| 5. Additional renewal before pending-cycle activation | BLOCKED for renewed expired cycle | Separate never-used On Hold renewal passed: 20,000,000,002 bytes, original 2,592,000-second pending duration, null expiry. This does not substitute for the previously used expired-cycle test. |
| 6. Disabled renewal / authorized re-enable | PASS | Renewal retained Disabled/null expiry and 30,000,000,003 bytes. Approved next-plan activation started the full 2,592,000 seconds; provider expiry matched local evidence. Replayed operation did not activate again. |
| 7. Exact later-re-enable fallback | PASS | Never-used → disabled → renewed → next-plan activation → disabled lifecycle verified. Two new enable attempts plus replays produced one durable `provider.reenable_manual_review` intent, failed operations, zero provider writes, unchanged expiry and Disabled state. |
| 8. Traffic reconciliation | PARTIAL | Finite limits/remaining/current/lifetime counters balanced through renewal and next-plan reset with zero consumption. Nonzero historical usage, reset lineage and renewed-cycle baselines remain untested live. |
| 9. Expiry reconciliation | PARTIAL | Re-enable retained full duration and provider-confirmed expiry; later fallback preserved it. Delayed active-renewal dispatch and expired-cycle first-use timing were not exercised live. |
| 10. Payment settlement | PASS within isolated synthetic scenario | Fresh live verification preceded a synthetic bank attempt/receipt and manual acceptance. A local adapter outage left payment PAID and fulfillment pending; recovery created one provider account. Duplicate acceptance retained one settlement. This was not a real panel outage or real bank transfer; beyond-120-second settlement remains deterministic coverage. |

The runtime had no Xray/sing-box/v2ray client, no configured VPN and no TCP destination
grants. No subscription credentials were exported, provider usage fabricated, or live
expiry shortened to imitate qualifying first use. Remaining acceptance requires a safe
approved source of actual VPN traffic and the corresponding used/expired lifecycle.

### Ownership and mandatory cleanup

| Owned provider ID | Deterministic username | Deletion | Independent ID query | Independent username query |
| --- | --- | --- | --- | --- |
| 2847 | `fx_9caa13ec71c7c2764704b985c4580` | HTTP 204 | HTTP 404 | HTTP 404 |
| 2848 | `fx_5b518f1bc1b6c3908f72c5290eecc` | HTTP 204 | HTTP 404 | HTTP 404 |

Before create, the harness checked absence and retained the committed binding, operation
ownership marker, synthetic order and fresh Test Group. Every later write required an
exact owned ID/username/marker/Group match. All eight scenario mutation requests targeted
these creations or ID 2847; cleanup deleted only 2847/2848 after independent ownership
checks. There were zero unrelated mutation targets. Both accounts are independently
verified absent; no provider cleanup remains pending. This verifies this run's requests,
not a claim that unrelated panel activity elsewhere was frozen.

Sanitized evidence and the execution-only harness remain outside Git at
`/tmp/flexvpn-e3a-live-H2kvnavR/evidence.json` and
`/tmp/flexvpn-e3a-live-H2kvnavR/validate.py`. They contain no API key, subscription URL,
raw provider payload or other live credential. The isolated local database retains
synthetic financial and normalized provider evidence. Runtime artifacts may not survive
environment replacement; this summary preserves the cleanup facts.

Post-live targeted regression used a separate `flexvpn_e3a_postlive_test` database:
`pytest -q -p no:cacheprovider tests/test_paid_reenable.py
tests/test_paid_checkout.py::test_bank_settlement_recognizes_received_money_independent_of_provider
tests/test_paid_provider_contract.py::test_disabled_reenable_balances_reset_and_starts_full_duration_after_five_days`
— **8 passed, 1 existing Starlette/httpx warning**, 9.29 seconds. Application source
remained unchanged; no full-suite rerun is claimed. Diff whitespace and added-content
credential-pattern checks passed; only the three status/checkpoint documents changed.
The dedicated local PostgreSQL container was stopped after checks; its synthetic evidence
was retained, not deleted. Draft PR/CI is not verified green by this run. E.3A remains
incomplete; E.3B, merge and deployment have not started.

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
- Approved test panel origin: `https://panel.example.com` (placeholder; the real test panel origin is kept private), PasarGuard v5.4.1, X-Api-Key.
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
