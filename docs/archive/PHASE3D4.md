# Phase 3-D.4 — auto-renew, plan inventory and usage/time alerts

Base main: `4007011129c2f56f8e88d0c227aab95f0d49dacb`.
Branch: `feat/phase3-d4-auto-renew-inventory-notifications`.
Safety checkpoint: `e1b6eb597f8c6b663e72be3b25d5092103fa78cc`, pushed and verified against
the remote feature HEAD before final-suite work.
Migration: `0013_renew_inventory_alerts` (normalized to fit Alembic's 32-character revision
column). Migrations 0001–0012 are unchanged. No PR, merge, deployment or 3-E work.

## Domain boundaries

`auto_renew.py` uses the existing verified customer principal as its internal authenticated
action boundary. There is no public customer credential issuer or UUID-as-authentication
endpoint. `set_preference` and `confirm_recovery` require owner identity, customer/channel
gates and caller-owned transactions. Future trusted Bot ingress supplies the principal.
Background evaluation uses the authoritative owner, rechecks block/restriction/lifecycle
state under the common PostgreSQL financial lock and performs no network calls.

Default preference is OFF; desire survives WAITING_BALANCE, WAITING_TOPUP_CONFIRMATION,
PLAN_UNAVAILABLE, SOLD_OUT, ADMIN_PAUSED and SERVICE_UNAVAILABLE. Additional states expose
AWAITING_FULFILLMENT and CYCLE_COMPLETED. One attempt belongs to one immutable confirmed
SubscriptionTerm. Durable cycle/order claims prevent two financial settlements before a
new confirmed term. D.2 final refund permits a distinct subsequent legitimate manual
renewal without erasing original history. Manual settlement invalidates pending automatic
recovery; confirmed-term changes, blocks and restrictions also fence pending attempts.

Automatic orders freeze the last confirmed plan's current selectable version, price,
traffic and duration. Complete eligible promo then cash funding uses existing wallet holds,
ledger, settlement, discount/referral semantics and `order.fulfillment_requested` outbox.
No bank attempt or manual discount is introduced. Financial acceptance notification includes
the actual charged rial amount; it is explicitly not provider-delivery success.

Insufficient balance sends one top-up intent. Later sufficient funds create one recovery
request; only its exact authenticated owner/subscription/term/request confirmation may
charge, after fresh plan/price/wallet/stock validation. Decline completes that cycle without
erasing preference or looping. Old confirmation retries fail closed after invalidation.

The existing lifecycle supports active-service renewal; on-hold/expired provider-specific
renewal behavior remains unavailable pending 3-E. Time-trigger financial acceptance can
occur with stale usage, but future fulfillment must obtain fresh trusted carryover evidence
before `prepare_renewal`. D.4 does not manufacture usage or call PasarGuard.

## Inventory and warnings

`inventory.py`: one operational policy per stable Product; available/reserved/consumed
nonnegative counters reconciled by deferred PostgreSQL constraints with retained reservation
and stock-event history. New versions do not reset policy/stock. Funding reserves, settlement
consumes, cancellation/expiry releases. Existing holds survive disablement. Released orders
must reacquire using current policy before late/manual settlement. Sold out raises a safe
conflict, preserving unresolved financial review; management can restock or use the existing
cash-credit/manual resolution. Rejected and cash-credit payment resolutions release stock.
Payment mutation and stock/settlement use the same lock order. Refund never auto-restocks
consumed capacity. Restocking cannot revive an expired traffic-only charging trigger.

New purchases and new gifts count when finite; renewal counting defaults OFF, independently
per plan. ON includes ordinary, gift and auto-renew. Admin configuration/restock is audited
and idempotent. `inventory_events` retain configuration, reservation, release and consumption.

`renewal_settings.py`: typed immutable versioned settings; engine/bot availability, independent
time/traffic triggers (86,400 seconds / decimal 1 GB), independently enabled usage (80/90%)
and time (24/6h) lists, at most ten unique validated entries each. `subscription_alerts.py`
uses confirmed resulting bytes including carryover, trusted fresh observations, and monotonic
urgency per cycle. It sends at most one usage and one time warning per pass, suppresses lower
crossed warnings and deduplicates retries/configuration changes. Warnings do not require
auto-renew enabled.

`renewal_admin_api.py` provides session/RBAC/CSRF protected settings, stock/history and
operational counts/details/pause APIs. Separate auto-renew, inventory and notification
permissions avoid a single owner-only endpoint. Generic `/admin/*` security tests cover
new namespaces automatically. No provider secrets enter projections/outbox.

`flexvpn.subscription_operations` joins existing payment/customer schedules at 60 seconds.
Each pass selects at most 100 services, oldest evaluation first, then uses short independent
transactions. PostgreSQL is authoritative; Redis only schedules work. Telegram notification
delivery and real provider consumers remain deferred.

## Validation evidence

Cloud startup uses the published `/workspace/flexvpn-cloud/start.sh` database/Redis/schema
steps; ordinary development starts only db/redis. The environment exposes that script but
does not separately register a Cloud Start skill. Final runtime validation uses its complete
startup procedure. Test data is synthetic and database credentials are not committed.

Initial affected order/refund/gift regression: 182 passed, two gift tests exposed old
second-settlement expectations. D.4 now rejects that second financial acceptance earlier;
tests preserve their provider single-renewal check and assert the financial fence too.
First dedicated D.4 functional/concurrency run after notification dedup correction:
**65 passed**. Ruff and strict mypy pass for the first implementation body.

Recovery inspection confirmed the complete persisted implementation and required feature
branch. Immediate recovery validation: **31 passed, 98 deselected**, covering inventory
functional/race tests, balance notification/recovery, concurrent confirmation, gift cycle
fencing and new Admin access checks. Ruff/formatting passed (100 files). A mistaken route
count assertion was removed; generic route discovery and every authorization assertion remain.
The separate migration/security run had 50 passes before that test-only correction.

Every migration test now receives a separate disposable database, including historical
round-trips/backfills. Protected-history refusal tests never weaken immutable guards. The
shared pytest financial database is not downgraded by migration tests.

Expanded affected regression: **290 passed**, with three legacy migration fixtures failing
because they created D.4 stock history before requesting a historical downgrade. Their
corrected, separate **4-test** regression passes: seed revision 0012, omit the then-nonexistent
stock hooks, and retain all real legacy financial assertions. D.4 history refusal remains
tested. This expanded run also covered all inventory/auto-renew races, payment/refund/gift
regressions and the remaining historical migrations.

Checkpoint CI run `37142255685` exposed these three fixture failures, a barrier waiting
inside the financial lock, and a referral fixture accepting two renewals without delivery
between them. The race synchronizes concurrent callers before acquiring the lock; the
referral fixture now confirms each provider operation using synthetic verified evidence
before buying the next cycle. Production guards were not relaxed. No blind CI rerun.
The final focused referral, cycle-reset and Admin/security regression passes **48 tests**
(117 deselected). Ruff, formatting (100 files) and strict mypy (63 source files) pass.

Single final-source complete backend run: **912 passed, 0 failed, 0 skipped**, 501.44 seconds.
No implementation or test source changed afterward. Sole Alembic head and metadata drift
checks pass; tests validate 0012-to-head, empty-to-head and downgrade/re-upgrade in separate
disposable databases, plus retained D.3 history. Migrations 0001–0012 are unchanged.
Final feature push and required backend/web/containers Actions checks are verified against
the exact commit SHA after this local evidence is committed; no CI success is inferred.

Final runtime via the published startup script: API database/schema/Redis readiness,
Admin/Payment health, both Persian RTL pages, Celery ping and payment/customer/subscription
schedule registration pass. Worker/beat logs contain no unexpected errors. Wheel built and
installed under `/tmp/flexvpn-d4-wheel-venv`; outside-checkout import, packaged migration head
and all dependency readiness checks pass. Web lint, typecheck, both production builds and
Compose configuration pass. Existing Starlette/httpx test deprecation warning remains.
API/worker/beat/web processes started for validation were stopped afterward; db/redis remain
healthy. No production integrations were contacted.

## Permanent deferrals

- Positive volume AND duration for every normal plan remain authoritative; 3-E maps frozen
  entitlements to verified provider fields without guessed API semantics/defaults.
- Native Telegram tickets: creation, text/photo/media/files, full conversation history,
  Admin assignment/reply, open/closed states, safe attachments and notifications.
- Broadcast ALL/historical BUYERS; final Telegram clean send/copy and original-message
  forwarding where supported, including safe text/media/files.
- Generic TestOffer/ProvisioningProfile/TestGrant real provisioning/per-offer grants and
  audited resets; raw current-link resolver; real PasarGuard operations/first-use detection.
- Final Bot/Admin UI, Payment UI redesign, Telegram transport, backups/restore and deployment.

No D.2 refund source/finality rules or D.3 purchaser/beneficiary/privacy rules are relaxed.
