# P5 — Live Bot Reliability, Latency, PasarGuard Operations & Per-Installation Branding

**Owner-approved requirements and planning record — 2026-10-15. DOCUMENTATION ONLY.**
**Repository:** `azumirax/flexvpn.` (the final period is part of the repository name).
**Planning baseline:** `main` at `f2c5615b92fe5cba1f571e29dea9a2dd655e4dc4` (PR #35 was merged). Recheck the actual HEAD before future work.
**Status:** scope / decisions APPROVED; architecture and implementation NOT APPROVED until the owner reviews each proposed part. No engineering changes, production actions, migration, merge, or deployment authorized by this record.
**Update 2026-10-15:** the owner explicitly authorized implementing **Part 1** on an isolated branch (no merge/deploy). Part 1 implementation record and evidence: §13. Parts 2 and 3 keep their own approval gates.
**Update 2026-10-18:** Part 1 was squash-merged as PR #36 (`main` `e313380`, same tree as the reviewed head). The owner installed it and reports successful real tests (§13.8). On 2026-10-18 the owner explicitly authorized implementing **all of Part 2** plus the post-merge CI repair in one continuous task and **waived the intermediate Part 2 design-approval pause** for that task only; this satisfies §0.2/§10 for Part 2 and implies no approval for Part 3, merging, deployment or production actions. Part 2 record: §14. Part 3 remains NOT STARTED and needs its own explanation and approval.
**Update 2026-10-18 (later):** Part 2 was squash-merged as PR #37 (`main` `8cbee3a`); the owner installed it and reports that all agreed manual tests passed (owner-reported, not independently observed). The owner then explicitly authorized implementing **all of Part 3 plus the owner decisions A–D and the commerce-readiness addendum 8A–8E in one task on one feature branch with one PR**, and **waived the Part 3 design-approval pause for that task only** (this supersedes §0.2/§10/§11's "explain and wait" step for Part 3; no other gate changes). Not authorized: merge, deployment, production migration, live PasarGuard writes, real money, live Telegram profile changes. Part 3 record: §15.
**Language:** user-facing bot and Admin Persian, semi-formal, short and RTL; installer/terminal English only.

> This document captures the owner's detailed post-live test decisions, 14 originally observed problems, Claude Phase-A findings X1–X12, independent technical caveats, acceptance requirements, and the approved three-part implementation organization. It **supersedes older planning language only where an explicit 2026-10-15 decision conflicts**. Existing P1/P2/P4 histories and unfinished P3 remain accurately recorded. In particular, historical P3 200-user load testing is DEFERRED, not done and not silently relabeled verified.

## 0. Non-negotiable approval and scope process

1. **This commit is documentation only. Do not begin coding, install dependencies, migrate data, open/merge a PR, deploy, restart containers, change production configuration, alter real users, or touch real financial operations based on this document.**
2. A separate owner confirmation is required before sending **Prompt 1**. A separately approved implementation prompt is required **before modifying code in Part 1**, and likewise for Parts 2 and 3. Each part's coding agent must FIRST explain proposed architecture, precise changes, risks, rollout/rollback, affected files, and testing in Persian, and WAIT for explicit owner approval for that part. Reading source and non-mutating diagnosis are allowed before that approval. Never treat consent for a design as permission to merge/deploy.
3. Implementation consists of **one independent new P5 improvement phase with exactly three substantial sequential parts/prompts** (`10). Do not split into numerous microtasks/prompts. Individual PRs/review checkpoints may follow the repository workflow; no automatic merge, rebase, force-push, or deployment.
4. The owner **explicitly removed 50/100/200/500/1000 concurrent-user capacity/load campaigns** from P5 scope for now. Do not require an isolated 200-user acceptance benchmark, do not silently run synthetic mass-user tests, and do not claim support for a measured user count. Retain small, targeted concurrency/race/idempotency tests and latency benchmarks necessary for correctness, and design for healthy future growth on 4 vCPUs.
5. **Owner's host context:** 4 CPU cores, approximately 4 GB **free RAM** according to the owner; total installed RAM, container RSS, and swap are **not independently measured here**. No additional production resource-diagnostic request is needed now. Small additional RAM use for substantial speed gain is acceptable, wasteful RAM is not. Existing bot contacts Telegram **directly, without a configured proxy**.
6. No implementation-complete or production-verified claim may come from the initial Claude read-only audit alone. Evidence must distinguish: owner-observed real behavior; source-code-confirmed mechanism; hypotheses requiring timing measurements; mocked/emulated tests; actual iOS/Android/Telegram/PasarGuard verification.
7. Read `AGENTS.md`, `FLEXVPN_SPEC.md`, `docs/QUALITY_PERFORMANCE_PHASE_PLAN.md` (including historical P3/P4), `docs/REQUIREMENTS_TRACEABILITY.md`, `docs/IMPLEMENTATION_STATUS.md`, `docs/PASARGUARD_CONTRACT.md`, payment/provider/first-connection documents and current GitHub ref before future work. Preserve existing approved financial, security, permission and service rules. This P5 addendum is a **new independent phase**, not an attempt to rename or falsely complete historical P4.

## 1. What the owner actually observed

After the owner installed FlexVPN, connected to the PasarGuard panel, successfully fetched Groups, configured a provisioning profile, created a real trial/TestOffer, and tested via the Telegram bot, the owner reported:

- A trial configured as 1 gig appeared as 953.67 MB in a client/panel.
- Default provider/config username was excessively long.
- Real trial provisioning took about 2–3 minutes.
- Changing a subscription link was likewise slow.
- “بررسی وضعیت” during link rotation appeared to do nothing.
- QR generation/delivery felt slow and lacked a visible progress indication.
- Opening a service detail from “سرویس‌های من” took about 10 seconds.
- Confirming a Persian service rename produced no clear success message; another tap said the proposal was no longer valid.
- The per-service traffic/expiry **image card is unwanted**. Only the approved three-part graphic on **Home** should remain (wallet, number of active services, referrals).
- Any remaining image work should be fast and efficient, but a renderer replacement requires measured justification.
- Admin trial customer lookup left the owner feeling trapped after invalid/abandoned input.
- The trial-management view was cluttered.
- The service name was absent beneath the QR.
- Too many redundant and obsolete Telegram messages remained in the chat.
- Hardcoded FlexVPN branding must be configurable for distinct brands/installations throughout all customer/admin-visible surfaces.

Owner-reported durations are **anecdotal real-world observations**, NOT reproducible p95/p99 benchmarks. No changes have been verified yet.

## 2. Approved decisions — authority register

| ID | Binding owner decision | Explicit exclusions / qualifications |
| --- | --- | --- |
| D01 | PasarGuard **username** for every **newly provisioned** account: **exactly 8 random characters**, lowercase ASCII `a-z` and digits `0-9` only. Cryptographically secure random generation. | No `fx_` prefix for NEW accounts, no sequential/public ID system, no added complex numbering scheme; existing provider accounts, usernames, UUIDs and ownership records unchanged. |
| D02 | Before a NEW account create attempt, check candidate uniqueness against **FlexVPN DB** and **PasarGuard**; on known collision generate a new candidate. Persist final chosen username **before first create request**. | After a candidate is persisted/first mutation may have been sent, never blindly regenerate on timeout, lost response, uncertainty or retry. Reconcile/recover with that exact stored name and immutable ownership evidence. |
| D03 | Auto-refresh account state/usage on a sensible **2–5 minute cadence for active services**, while keeping prompt first-connection detection and high-integrity freshness rules. | Stale data must not quietly become trusted evidence for financial/automatic decisions; 2–5 min schedule is not a promise that 120-second-fresh snapshots are always available. |
| D04 | Add a customer-visible **“بروزرسانی وضعیت”** button on service details. On click, perform/queue an actual fresh authorized read from PasarGuard and display the new verified result, last-update timestamp or clear failure. | No fake refresh of cached data; reject/coalesce rapid duplicate presses and rate-limit per user/account/provider; preserve tenant scope. The manual action may be asynchronous if network delay requires it. |
| D05 | For user display, show last **verified** usage/time with `آخرین بروزرسانی: ...` and an explicit stale/outage indicator rather than merely hiding all values. | Old/stale observations MUST NOT authorize payments, renewal, activation, disable, or automatic entitlement changes; never fabricate an expiration/usage value. |
| D06 | **Temporary typed inputs** may be deleted once safely processed: example numeric lookup ID, service label input, transient search/confirmation code. Keep critical payment receipts, transaction acknowledgements, support evidence and other essential records. | Do not delete unprocessed inputs, financial proof, tickets, or permanent notifications. Telegram delete capability/time-window may limit cleanup; disable stale keyboard if deletion unavailable. |
| D07 | All **commercial brand names shown to customers and administrators** must be configurable **per installation**, including bot content, dashboard, notifications, Admin Web and payment-only Mini App; initial installer prompt and post-install edit. | Internal repo/package/CLI/table/env/headers/immutable IDs can remain `FlexVPN`. Do not treat separate installation per seller as an approved architectural mandate. Optional Telegram BotFather/profile changes require separate confirmation. |
| D08 | Owner agrees to a faster separated provider execution mechanism, **provided only one active authoritative executor** handles each operation, not two concurrent paths; RAM should remain reasonable even if modestly higher. | The `ops`/PostgreSQL NOTIFY design is a technical proposal, NOT a pre-approval to add a container or deploy. Preserve durable queue, leases, ownership/reconciliation. |
| D09 | Owner says approximately **4 GB RAM free**, 4 vCPU. No need for requested read-only on-production diagnostics now. | Do not claim this is total memory or a benchmark. Do not run production load tests. |
| D10 | Create **one distinct P5 phase** consisting of **three non-tiny, sequential prompt/work parts**. Explain and get permission before each part. | Historical P3 load test remains pending/deferred; P4 is already used. Never conflate IDs. |
| D11 | Direct Telegram connectivity (no proxy). Investigate application/network RTT when relevant without assuming a proxy. | No speculative proxy installation/change. |
| D12 | Quota units must agree with **PasarGuard's verified actual contract and UI**: purchasing “30 gig” must supply a full, correctly displayed 30 units, not 953.67 MB per intended gig. | PasarGuard's API accepts integer bytes, does not intrinsically convert gigabytes. Confirm actual client/panel display semantics first; use **GiB = 1,073,741,824 bytes** per new “gig” if the intended visible panel unit uses base 1024; 30 GiB = **32,212,254,720 bytes**. Historical plans/orders/services/entitlements, ledger, revenue and cost snapshots are unchanged. |
| D13 | No arbitrary extra sequential, human-facing ID scheme. For QR captions: chosen customer service label if set, otherwise the commercial name of the corresponding service/TestOffer; actual provider/client-side **remark** must be investigated independently from the 8-character provider username. | Do not confuse account username, immutable provider integer ID, UUID, subscription token, Telegram label and client application remark. Do not rename existing accounts or forcibly relabel historic services. |
| D14 | Entire bot and Admin interactions must be responsive, recoverable and well-tested; examine **every meaningful button/flow**, not only reported failures. | No fictional guarantee of zero bugs; back it with inventories, deterministic regressions and real-device owner checks. |
| D15 | No new unrelated features; keep paid Mini App **payment-only**, card-to-card workflow, no Telegram Stars, no unauthorized changes in service activation or payment policy. | Maintain all original product invariants. |

**Distinguish two naming requirements:** (A) durable PasarGuard internal username is the 8-character random name; (B) visible service name in QR/Telegram/client subscription remark is a **separate display concern**. A shortened username alone does not guarantee a short remark in every client; inspect `docs/PASARGUARD_CONTRACT.md`, PasarGuard subscription template/host settings and real app behavior. Do not invent an undocumented mutation endpoint.

## 3. All 14 source issues — do not omit

Each row denotes a full root-cause, implementation, negative-case and regression-test task; evidence from Claude's initial read-only audit is a STARTING hypothesis, not final proof. **P5-U## IDs correspond to the owner's original issue numbers.**

| ID | Required result | Key investigation / tests | Primary part |
| --- | --- | --- | --- |
| **P5-U01** | 1 gig / 30 gigs display and quota exactly consistent with confirmed PasarGuard/client semantics. | `formatting.py`, catalog/commerce/`apps/admin/lib/money.ts`, provider `data_limit`, MB vs MiB, order snapshot, cost basis, historical byte preservation, on-hold/renewals/stock/refunds. No silent bulk upgrade. | 3 |
| **P5-U02** | Dramatically faster creation and actual delivery of trial accounts; immediate honest acceptance feedback. | Trace Telegram→DB→TestGrant→outbox→worker→PasarGuard→readback→notification; two 60s steps, task order, missing/duplicate wakeup, job leases, provider RTT, per-stage timing. Target seconds with healthy provider, never promise remote mutation in milliseconds. | 1 |
| **P5-U03** | Dramatically faster, SAFE link rotation. | Same queue, preflight/group/account reads, HTTPS connection use, baseline and `revoke_sub`, max daily rotations, immutable new credentials, no blind retry, verification and lost response. | 1 |
| **P5-U04** | “بررسی وضعیت” always provides a visible answer even if operation is still pending. | Same-text `message is not modified`, stale keyboard, callback ACK, re-render, timestamp/toast, finished/new-link state, no false claims. | 2 (with backend status in 1) |
| **P5-U05** | QR request acknowledges quickly, shows progress as needed, generates/sends efficiently and cleans temporary state. | Remote subscription read, QR encode, Telegram upload/file_id, copy/link status, no secret leak; user-specific permissions, cache invalidation after rotation/revoke, QR name caption. | 2 |
| **P5-U06** | Service-detail response fast (owner observed ~10 s), text-first no extra media. | Profile DB/financial lock/RPC/media baseline with measurements, remove renderer from path, avoid lock on read, one screen transition where possible. | 2 (investigation 1) |
| **P5-U07** | Persian rename confirms success immediately and handles repeated or stale approval safely. | Prior proposal keyboard, commit-success/UI-failure split, atomic replace, compare-and-set/intent fencing, 2 taps, unrelated newer label, Unicode normalization, no old proposal overwrites. | 2 |
| **P5-U08** | **Remove** traffic/time image/card from **individual service details**. Preserve main dashboard image with **only** wallet/active-services/referrals. | Remove service-card call paths and dead tests/assets safely; keep detailed textual data and functional actions. | 2 |
| **P5-U09** | Remaining Home graphic is efficient but not needlessly rewritten. | Benchmark cold/warm render, zlib/GIL, memory/cache/file_id reuse and Telegram RTT; select alternative renderer/process pool only if measured justified. Correct Persian/English branding rendering. | 2 / 3 |
| **P5-U10** | Admin customer trial lookup never traps user; Back/Home/Cancel, invalid input, hidden forward, FSM cleanup work from any state. | `admin_quick.py`, input errors and stale keyboard, `/cancel`, client behavior; avoid removing permission checks. | 2 |
| **P5-U11** | Admin trial screen concise and found via numeric Telegram ID (or verified forward where retained); no unnecessary lists of inactive offers. | `show_trials`, reset availability, audit/rbac, history available in full Admin Web; never remove needed management actions. | 2 |
| **P5-U12** | Show customer-chosen name in QR caption, else actual corresponding service/TestOffer name. | Safe escaped Persian/Unicode/HTML caption, renamed label, fallback, per-user authorization, test/PasarGuard/client remark separation. | 2 |
| **P5-U13** | Minimal Telegram clutter: one active navigational screen when feasible, obsolete messages/inline keyboards retired, temporary inputs deleted after success only. | Preserve receipts/evidence/transaction/support messages; Telegram deletion failures, 48h limits, typed input, old callbacks, click-during-loading and resend races. | 2 |
| **P5-U14** | All visible commercial `FlexVPN` labels configurable for each install (customer/admin/bot/web/payment/notifications/Home image). | Central settings/version/audit/cache invalidation, wizard Back/answers, permission-guarded Admin editor, templates, layout metadata, fallback for custom text, safe upgrades, no false mandatory BotFather change. | 3 |

All 14 must have explicit final status: FIXED / PARTIAL / PENDING, with exact tests and owner-observed confirmation where relevant.

## 4. Twelve additional Claude Phase-A findings — preserve and verify

These are identified by Claude during a read-only code audit. Their severity/certainty is **not automatically independent live verification**; implement tests to reproduce before declaring fixed.

| ID | Finding, mandatory investigation, expected outcome | Primary part |
| --- | --- | --- |
| **P5-X01** | Gift-renewal code flow may break: `GiftRenewal` omitted from `FLOW_CALLBACKS`, while `NavigationStateMiddleware` clears the selecting state. Reproduce with a failed-on-old-code regression, fix all `giftcode:plans` / `giftcode-plan` / `giftcode-buy` flow transitions without expanding privileges. | 2 |
| **P5-X02** | `provisioning.maintenance` processes up to 20 provider events/polls per run; owner-facing usage stale and first connection may lag. Design adaptive bounded per-state polling, fresh-status requirements, durable fairness, proper index/capacity. | 1 |
| **P5-X03** | Outbox/broadcast notifications sent serially, potentially delaying urgent service/finance notices. Separate transactional priority from bulk with durable fair scheduling, Telegram flood ceilings, no duplicate sends asserted without evidence. | 1 |
| **P5-X04** | `MemoryStorage` FSM reset on bot restart. Evaluate/implement Redis FSM and consistent per-chat routing/storage TTL/restart behavior; do not expose secrets and preserve state ownership/concurrency. | 2 |
| **P5-X05** | Double-tap trial claim uses new source UUID per press, causing misleading “test unavailable” after first success. Persistent idempotency tied to actual one-time entitlement and UI intent; return previous success for duplicate, never create a second account. | 1 (backend), 2 (UI) |
| **P5-X06** | Narrow `except ProviderError, ValueError` in provider maintenance can interrupt batch on unexpected faults. Isolate claims, log safe structured failure, honor lease/backoff/recovery and do not turn uncertain mutation into definitive failure. | 1 |
| **P5-X07** | Superseded screens, expired callbacks, `message is not modified` can be silently ignored. Guarantee user-visible appropriate answer/toast/action for all meaningful handlers without double callback ACK. | 2 |
| **P5-X08** | `subscription_alerts.maintenance` up to 100 subscription sessions and global `830009` lock contention. Measure and reduce lock pressure with strict preservation of monetary and alert invariants. | 1 |
| **P5-X09** | `provider_polls.next_poll_at` lacks a dedicated due-time index in current ORM model. Check actual migrations/explain plan and add safe due-index if beneficial. | 1 |
| **P5-X10** | Payment Mini App refresh after returning from banking app may wait 20s polling. Evaluate `visibilitychange`/resume with cancellation, throttling, verified server status; never mark money paid speculatively. | 2 or 3 |
| **P5-X11** | No universal `/cancel`; input-state handlers swallow other commands. All flows must support robust Back/Home/Cancel; stale input screens cannot resurrect actions. | 2 |
| **P5-X12** | Old rename proposals keep live buttons. Only latest eligible proposal may change state; an old already-confirmed proposal may return historical success but MUST NOT overwrite newer rename. | 2 |

**No “every button is 100% bug-free” assertions.** Produce a machine-checkable button/callback/route/state inventory, happy/negative/double-click/expired/error coverage and honest exceptions.

## 5. Provider execution and refresh architecture contract (Part 1)

### 5.1 Diagnosed baseline — evidence from source as of 2026-10-15
- `worker.py` schedules `subscription_operations` every 60 seconds; it runs alert maintenance before paid/provider maintenance. Overlapping same-category runs use an advisory lock and may skip a round.
- `test_offers.claim` enqueues `test_grant.fulfillment_requested`. `provisioning.maintenance` subsequently turns that into `provider.execute`; the second event often waits for the next beat, explaining owner-observed 2–3 minutes in healthy-panel conditions.
- `link_rotation.request_rotation` queues `provider.execute` with provider-side validations/reconciliation. PasarGuard Adapter currently creates separate `httpx.AsyncClient` contexts for operations; real RTT/handshake cost must be profiled.
- `provisioning.maintenance` currently claims 20 events and polls at most 20 accounts; `_poll_subscription` sets next attempt +60s.
- `subscription_alerts.trusted_usage` demands snapshot `fresh_until`, and provider poll writes a 120-second freshness window. **An active-service auto-poll every 2–5min without a redesigned freshness contract creates gaps.**
- `telegram_delivery.process_batch` serializes deliveries/recipients; `run_forever` idle sleeps 3 s. Urgent notifications can wait behind bulk.
- Existing correctness primitives include PostgreSQL outbox/leases/`SKIP LOCKED`, operation business keys, provider-binding name+ownership marker, verified Group/account reads, per-subscription unresolved-operation uniqueness, provider-side uncertainty reconciliation.

### 5.2 Owner-facing behavior — approved
- For ACTIVE services: **2–5 min background refresh** tuned to load/provider limits, deterministic jitter/fairness and measurable staleness.
- For ON HOLD: prompt enough refresh (e.g. ~60 seconds pending verification) to detect first connection and capture verified provider expiry, without falsely treating first observation as exact session time. No fallback time fabrication.
- For EXPIRED/DISABLED: less frequent only where consistent with lifecycle and pending work.
- On **manual “بروزرسانی وضعیت”**: after user authentication and ownership checks, acquire or enqueue an actual new `PasarGuard.read_account`; coalesce repeated requests (a ~15-second UI debounce is a **suggestion, not fixed security guarantee**). Show immediate “در حال بروزرسانی”, verified data/time on completion, explicit “بروزرسانی ناموفق” if provider fails; pending/running/uncertain operation must not yield a misleading old-link/old-state result.
- Show stale-but-verified history labeled by last successful observed time; **never** treat old data as fresh for auto-renew, monetary operations, activation or provider mutation decisions.
- The owner does NOT authorize user-count stress tests in this phase.

### 5.3 Executor recommendation, selection criteria and safe cutover
Evaluate a dedicated async `ops` runner woken by PostgreSQL `LISTEN/NOTIFY`, with durable DB Outbox as source of truth, immediate commit-safe notifications, persistent per-loop HTTP connection pooling, and short backup sweep (~5–10 s) for lost notifications. Compare against a small safe Celery wakeup refactor and explain why one is preferable **before coding**.

Regardless of implementation, **exactly one authoritative active provider-operation executor for each work class** at a time. Be precise about one-way cutover, flag ownership, start/stop order, maintenance behavior, active leases, recovery, port/container resources, healthchecks and fallback; do NOT simply turn on a second worker that races the first. Preserve cross-process locking/claim fencing because failover and races still happen. DB triggers firing on new outbox rows are optional; consider transactional notify in an outbox-specific path and ensure it covers events inserted directly (e.g. `on_conflict_do_nothing` notices), without prematurely waking before commit. A NOTIFY is advisory, lossy and not a queue.

- Prove no duplicate provider account on POST timeout/202? unknown/409, lease expiry, lost HTTP reply, worker crash after side effect, restart, control-plane flag change, provider outage, duplicate NOTIFY.
- Never blind-retry stateful provider mutations (`revoke_sub`, create, delete, renew) where outcome is uncertain. Re-read and reconcile using durable binding and ownership marker.
- Preserve health, Group authorization, correct Group-by-origin matching, provider-verified account ownership, TLS verification, secret refs, exact API v5.4.1 contract. Do not replace a required fresh group check with an unsafe cached result; safe HTTP connection reuse is welcome. No unverified batch API.
- Limit provider parallelism per panel/API/user, add request timeouts, fair queue, exception isolation, backpressure, resource bounds and sane rate limits.
- Segment urgent transactional notification throughput from bulk broadcasts, respecting per-chat and aggregate Telegram rate ceilings and fairness, and preserving receipt/financial semantics. No false assertion of exactly-once Telegram delivery if Telegram response is lost.
- Keep `payment-operations` 30-second cadence and existing card-to-card settlement rules unless an independently approved change explicitly requires otherwise.
- Provide truthful lifecycle and latency instrumentation (queued, claimed, provider request, verified, notified) with secret-safe logs. Do not report simulated data as live measurements.
- Rollback must distinguish disabling fast wakeup/executor from rolling back database schema/images. Migrations must be forward-safe and not assume downgrade safe over financial transactions.

### 5.4 8-character account username algorithm — APPROVED, not implementation yet
1. Only for a NEW, not-yet-bound `provision` operation, create a random 8-char string from `abcdefghijklmnopqrstuvwxyz0123456789` using a cryptographically secure generator (`36^8 = 2,821,109,907,456` possible values).
2. While **not yet bound / no provider mutation has been sent**, check local DB for any current/reserved username that may collide within the relevant provider connection (and conservatively against global if existing constraints require it). Enforce a real PostgreSQL unique constraint/index appropriate to effective provider namespace; do not rely on check-then-insert alone. Also query PasarGuard `find_account` by exact username. If already used, generate a new candidate; bounded retries / explicit error on exhaustion or panel unavailable (fail-closed rather than assuming free).
3. Persist final `ProviderBinding.username` and immutable `ownership_marker` **in a committed durable transaction before any create API call**, together with unchanged subscription/operation IDs. Check current code for transaction boundaries to ensure durability under crash.
4. From that point forward, reuse **exactly the same stored username** for every retry/reconciliation/readback. HTTP timeouts, lost response, 409, ambiguous server result must not cause random reallocation. If a remote conflicting account is found, compare the immutable ownership marker and other expected fields; do not claim or modify someone else's account. Route unresolved conflict to manual review when safe resolution cannot be proven.
5. Do not alter usernames and bindings for existing trial, manually provisioned or paid accounts. Do not change `ProviderOperation.business_key`, account IDs, UUIDs, subscription tokens, provider ownership verification or global idempotency logic. Examine existing `fx_<29 hex>` username currently in `provisioning.bind_operation` and preserve legacy checks.
6. A user's service **display name**, QR caption, PasarGuard username and emitted client-side node/subscription remark are distinct. Test subscription template behavior; prefer short customer-readable remark where officially supported. Do not build an unnecessary public sequential numbering system, and do not assume 8-character account username alone fixes the app display.

## 6. Telegram interface / every-button contract (Part 2)

### 6.1 Comprehensive audited surface
Customer: `/start`/Home, TestOffer claim, catalog/category/plan/product, checkout/order/receipt, wallet/top-up/transfer, gift purchase/code-claim/renewal, services page/detail/refresh, time/usage, QR/link/copy/import guides, rotation, rename, deletion, renewals/auto-renew, referrals, account, membership gates, support, preferences, alerts and back/home/cancel. Admin native bot: quick menu, customer lookup, trials/reset, manual free service, inventory, customer controls, review/finance, notifications/broadcast, support, preferences, all confirmations. Web Admin: all implemented routes/forms/filter/save/back/permission/confirm; reuse existing `docs/ADMIN_WEB_AUDIT_P4.md` instead of assuming coverage stays true post-changes. Payment-only Mini App: checkout form, upload, return-from-bank, resume, status, slow/failing network.

Generate complete route/handler/callback/FSM/action inventory, with explicit state transitions and what user observes. Simulate click once, double click, obsolete keyboard, aged callback, bad/missing message, failed edit, error/no-op, retry, fast Back, two users, concurrency, worker restart, provider/network failure, successful DB commit + failed Telegram send. No handler may silently trap a user or accidentally replay a financial/provider mutation.

### 6.2 UX details
- **Always-visible action feedback** for significant buttons: immediate callback acknowledgement that does not preempt essential `show_alert` security/membership behavior, progress if long, success/failure when settled. A no-op identical screen gets e.g. “وضعیت هنوز تغییر نکرده است”; a superseded keyboard gets a useful “این صفحه قدیمی است”. Avoid Telegram double answer.
- **Rotation-status button** must query actual operation, show last check, and reflect success/failure. When fast path takes longer, leave the current page responsive and notify when done. Do not promise an automatic edit of a screen that no longer exists or is no longer current.
- **Rename**: keep latest proposed name and expected prior state; confirm idempotently, respond “نام سرویس تغییر کرد” on success, retry returns historical result without reapplying; old proposal cannot overwrite newer choice. Persian ی/ک/diacritics/bidi/ZWNJ/emoji secure handling; no control/invisible abuse.
- **InputFlow/FSM**: Back, Home, Cancel, `/cancel` (possibly typed “لغو”/“انصراف”) in all waiting-text states, persisted Redis storage with sensible TTL, correct state eviction on transition, restart and stale keyboard. Avoid clearing state for legitimate GiftRenewal path. An invalid numeric Telegram ID, hidden forwarded identity, unknown customer and bad input never trap the Admin.
- **QR**: acknowledge early, show transient generation/sending progress, use correct service-owned link, caption “QR اتصال — <customer-set label OR actual service name>”, clean old temporary QR safely, preserve expiry of QR after link rotation; protect private URL and secret in images/media caches. Telegram `file_id` caching may be used only with authorization and invalidation safeguards.
- **Service detail**: remove all per-service image cards, render fast text-only state (quota, time, last updated, stale label) with appropriate actions. The **main Home** dashboard alone has the existing 3-item graphic; no per-service media elsewhere.
- **Home image**: preserve London Blue/RTL and accurate wallet / active service / referrals. Benchmark renderer (cold/warm/cache/GIL); optional improved cache/Redis file_id only if needed; ensure configurable branding and proper Persian fallback instead of fixed “FLEXVPN”.
- **Message cleanup**: favor edit/retire current navigation screen; delete processed temporary typed input if allowed; keep payment receipts, confirmations, balance changes, order/payment/support records, alerts, critical messages. Never delete crucial data for visual cleanliness. When Telegram deletion fails, deactivate stale buttons.
- **Admin trial**: numeric ID lookup; do not dump all users. Summarize one selected customer's eligibility, latest test, reset count and permitted reset; preserve audit/history through Admin Web. Back/Home/Cancel always available.
- **Copy/import app links**: ensure all actions respond, including realistic client limitations; don't advertise unsupported import deep-link schemes or Telegram API capabilities.
- **Payments**: after bank-app return, safe request refresh with server-verified payment state and throttling; do not infer successful bank settlement from client `visibilitychange`.

## 7. Exact quota, financial compatibility and branding contract (Part 3)

### 7.1 Volume semantics and immutable histories
- PasarGuard official API `data_limit` is integer bytes (`docs/PASARGUARD_CONTRACT.md`). It does not accept a semantic “GB” value. Its actual client/admin UI may display in binary units; owner wants **30 bought “gig” to show as 30, not less**.
- At implementation time inspect PasarGuard v5.4.1 official conversion/display code and real panel/client output. For a 1024-based UI, the owner-approved NEW-plan convention is **1 “gig” = 1 GiB = 1,073,741,824 bytes**; 30 such gig = **32,212,254,720 bytes**. Clearly label `GiB` in technical/Admin displays; keep understandable Persian customer “گیگ” only if corresponding unit and calculation are truthful.
- Preserve existing historical 1,000,000,000-byte/GB snapshot entitlements, immutable product versions, prior orders, price/cost profit histories, bonus/cash split, ledger and all previously created provider accounts. Do NOT silently rewrite or top-up old quota.
- Carefully design new plan-version creation, invoice line display, per-GB costs, renewals of old-to-new plans, analytics, refund proportional thresholds (including legacy decimal MB clauses), TestOffer terms, any SQL constraints/triggers, gift/reseller/auto-renew snapshots and inventory. Ask the owner only for truly new business policy conflicts; don't invent a surcharge or historic repricing. Mandatory migration safety and cost accounting tests.
- For exact panel display across multiple VPN clients, validate byte-to-unit conversion and round/precision rather than trusting the visual string blindly.

### 7.2 Per-install brand configuration
- One independent brand setting **per installed instance**, default existing “FlexVPN”; no cross-instance sharing or source-code edits. Initial **English-only installer** prompts for commercial brand (with Back/review/edit and noninteractive/answers-file compatibility), and authorized post-install Admin Web setting. Optional English CLI setter only if supported safely.
- Include effective display names for Persian and English where helpful, and an optional compatible Latin wordmark if renderer needs it, BUT **do not force ASCII if owner chose only Persian**: show Persian commercial brand in Telegram text/caption and avoid rendering stale hardcoded “FLEXVPN” on Home; replace/omit image wordmark safely when Persian fonts are unavailable.
- Apply dynamically and consistently to Telegram customer/Admin headers, configurable text slots (e.g. “داشبورد {brand}”), success/error messages, notification templates, QR caption where appropriate, Admin Web header/title/metadata, payment-only Mini App header/title, admin help, public settings. Security/cookie/API bootstraps remain functional and cannot reveal secrets. Explicit server-side RBAC and Admin audit of changes, cache invalidation/versioning.
- Preserve owner-customized editable text verbatim, with a report of custom text that still literally contains “FlexVPN” and a safe guided replace-with-`{brand}` option rather than unapproved silent rewrites.
- Internal code, package names, Alembic revisions, `flexvpn` operator command, environment variables, DB schema, immutable operation markers `flexvpn:<uuid>`, HTTP headers, source repo and historic snapshots remain stable.
- No automatic BotFather username changes. Optional `setMyName`/`setMyDescription` is a separate explicit owner-controlled action subject to Telegram API, not implicit on every brand update.
- Verify two installations with separate sample brands using isolated simulated environments; no mandate to implement reseller multi-installer distribution.

## 8. Cross-cutting financial, security and reliability invariants

**Never weaken:**
1. Bank card-to-card ONLY, verified real customer receipt, manual and SMS-assisted review with three established outcomes; no Telegram Stars, no unverified “paid” states.
2. Exactly balanced immutable rial ledger, toman rendering only, correct unique payment amounts, no double settlement/double debit, consistent partial wallet/promotional funding and reseller pricing.
3. Admin-created manual free subscriptions **never subtract wallet balance**. No unapproved auto enable after payment; preserve existing owner instructions to contact management for relevant paid scenarios.
4. First-connection activation/expires only on **verified provider evidence**; preserve On Hold behavior and provider-confirmed expiry, never synthesize the actual first session timestamp or reset traffic/expiry on a display refresh.
5. Provider group mapping, verified origin, owning connection and permissions, exact PasarGuard API key secret reference, fail-closed unsafe mutation guards.
6. Durable at-least-once outbox, idempotent DB/business operations, uniqueness and ownership for provider bindings, reconciliation after uncertain writes, immutable past service data and deletion tombstones.
7. Telegram user identity and role-based Admin permissions enforced on server, session/CSRF/Origin validation, private media, audit logs; don't expose secret URLs, API keys, bank data or real user IDs in docs/fixtures/logging/metrics.
8. No unapproved live test/delete/create/rotate/financial transaction, no unattended production deployment, restart, DB migration, GitHub main merge or PR merge.
9. No speculative unsafe credential/connection cache; bound concurrency, cache keys scoped by provider+user/instance, TTL and invalidation for rotations, group changes, role changes and deleted services.
10. Authentication/authorization and mutation safety tested under crash, retry, stale state, duplicate callback, concurrent requests and lost upstream replies.

## 9. Acceptance evidence — real speed, complete buttons, limited correctness concurrency

### 9.1 Performance contract
The whole customer bot must **feel immediate** on the 4-vCPU server; cover *every* major menu and button, not only provisioning/rotation. Use a stable comparable small-scale benchmark with explicit definitions:
- time to callback ACK;
- time to first visible progress/changed screen;
- time to verified backend completion;
- time to Telegram delivery, separating Telegram API RTT, DB lock wait, worker scheduling, provider RTT and render CPU;
- success/error/no-op cases, cached and uncached, cold start, simple one-user and small concurrent requests.
Prior ~2–3 minute and ~10-second owner observations are baselines needing instrumentation. Proposed p95 “under 10 s for provision/rotation with fast PasarGuard”, “under ~3 s for QR”, and subsecond internal/menu responsiveness are **engineering goals**, not guaranteed SLAs or evidence. Do not promise fractional-second completed remote provisioning. Provide actual before/after timings, sample counts and environment; report where external service dominates.

### 9.2 No mass-user stress campaigns now
**Do NOT run tests specifically for 50/100/200/500/1000 simultaneously active Telegram users**, and do not use these as a phase gate. Historical `U15/P3` stays **DEFERRED, NOT VERIFIED**. Small race-condition and duplicate-effect tests (e.g. two requests to same service, two executor replicas during cutover, concurrent payment approvals) **remain mandatory** because they verify correctness, not max throughput. Preserve efficient, bounded resource consumption and paths for future scale but no user-count performance claim.

### 9.3 Mandatory regression inventory
- Every native customer/Admin callback and FSM `StatesGroup`: once/double/stale/error/cancel/Back/Home, input validation, membership/RBAC, request accepted but UI failed, restart, and no “silent” callback.
- GiftRenewal code flow fixed with negative/positive test; manual free no-wallet debit; trial one-time/idempotency; name collisions; QR/rename/remark; first-connection, subscription use and group/provider correctness.
- Backend DB PostgreSQL + Redis, migrations, locks, leases, uncertain mutation recovery, loss of NOTIFY, stale provider cache/refresh invalidation, payment/SMS/ledger/refund/idempotency correctness.
- Admin Web and payment Mini App: existing routes and P4 audit reused, focus areas reassessed after brand/volume/return-to-app changes, mobile responsive and auth/permission states.
- Installer English-only choices, Back, resume/answers-file and existing installation upgrade.
- Actual iOS/Android Telegram where available: owner must confirm visual/live behaviors before **VERIFIED IN PRODUCTION**; clearly distinguish mocks from real PasarGuard/Telegram.
- Tests: lint, formatter, type checker, targeted backend, full affected suites, migration upgrade/downgrade safety, installer/web tests, CI. Report failures, skips and unavailable infrastructure honestly.

## 10. Implementation organization — one P5 phase, THREE sequential approved parts

### Part 1 — Provider engine, refresh and service identity (Prompt 1 only AFTER owner confirmation)
**Primary:** P5-U02/U03, P5-X02/X03/X05/X06/X08/X09; durable real/manual refresh groundwork and **approved 8-char username allocation** D01/D02. Read bottlenecks U05/U06 for instrumentation only.
- First explain concrete architecture tradeoffs (dedicated `ops` with LISTEN/NOTIFY vs Celery alternative), exact cutover without two simultaneous authoritative provider executors, memory/CPU estimate and failure recovery. WAIT FOR OWNER'S APPROVAL before any implementation.
- Then authorized code work: fast durable dispatch, provider safe client connection use, bounded scheduling and separate notifications, fair auto-poll 2–5min where safe, On Hold freshness, manual real refresh endpoint/service and progress contract, 8-char account binding uniqueness and first-send durability, new indices if needed, metrics/tests. Do not roll out user-facing Telegram refresh button until Part 2 UI unless minimal safe test UI separately approved.
- Completion gate: targeted backend/provider/financial regressions, negative recovery tests and before/after isolated timing. No live provider mutation, migration or deployment without separate approval. Detailed next-part handoff.

### Part 2 — Complete Telegram/Admin button reliability, UX and message lifecycle
**Primary:** P5-U04/U05/U06/U07/U08/U09/U10/U11/U12/U13, P5-X01/X04/X07/X10/X11/X12, and customer manual-refresh button from Part 1. Review whole bot with completeness inventory.
- BEFORE coding explain design, FSM/Redis migration, effect on historical UI flows, safe rollback and expected performance; WAIT FOR OWNER'S APPROVAL.
- Implement and test durable navigable input-state flows, input cleanup, progress and no-op feedback, text-only service, QR caption, rename idempotency, rotation status, reduced clutter, payment-mini-app return status, and all user/Admin buttons. Main Home ONLY 3 indicator graphic. Account remark investigation; no unapproved PasarGuard host-template mutation.
- Completion gate: callback matrix, real iOS/Android owner acceptance checklist, no silent button; regressions across finance and provider. Actual client checks still pending until performed.

### Part 3 — Quota correctness, full commercial branding and cross-part acceptance
**Primary:** P5-U01/U14, final U09 image wordmark/branding where needed, service display/remark follow-through, cross-part migrations/tests/docs.
- BEFORE coding explain exact verified PasarGuard unit conversion, implications for future pricing, migration and brand architecture; WAIT FOR OWNER'S APPROVAL.
- Implement truthful new-plan byte quota convention compatible with actual panel, no historic entitlement/pricing rewriting, installer prompt and Admin-controlled brand across Telegram/Web/Payment, per-instance cache/metadata, mixed Persian/English rendering and internationalization, audits/migration checks.
- Completion gate: verify all **P5-U01–U14** and **P5-X01–X12** individually with state/evidence; preserve P1/P2/P4 and historic P3. Same-environment timing comparisons, finite correctness concurrency, real-device checklist and owner sign-off.

**Order is sequential**: finish and review Part 1 before Part 2, Part 2 before Part 3. Use a small number of coherent reviewable PRs/commits, not 14 disconnected tasks. Each part has its OWN explanation + explicit owner approval gate for coding; merge/deploy have separate permission gates. No generic “go ahead” for future parts inferred from current approval.

## 11. Required checklist/report for the future coding agent

Before coding any approved part, provide in **short understandable Persian**:
1. What will change and why, with example user-visible before/after flows.
2. Exact architecture chosen vs alternatives, likely CPU/RAM impact on 4 vCPU / ~4 GB free RAM, and potential failures.
3. Precise data migration, billing/provider safety and rollback/cutover plan (especially 8-char new usernames, no duplicate executor).
4. Which P5-U##/X## items are in the part; excluded/blocked owner decisions, tests and performance targets.
5. Request **explicit approval**, then STOP. Do not implement merely because this document exists.

After explicitly approved implementation, record:
- Current base/main and feature branch, commit and optional PR (only if separately authorized).
- Exact changed files and migrations, current GitHub statuses and any CI evidence.
- Issue-by-issue result FIXED/PARTIAL/PENDING and what was observed live vs tested only with mocks.
- Latency p50/p95/p99 where meaningful, timing source and sample count, resource details, errors and remaining gaps.
- Idempotency, payment, provider, security, notifications, multi-state bot and migration regression checks.
- Real server and mobile manual verification checklist and rollback instructions, with no hidden deployment.

## 12. References, uncertainty and guardrails

- Main source files to inspect: `backend/src/flexvpn/worker.py`, `provisioning.py`, `service_lifecycle.py`, `link_rotation.py`, `subscription_alerts.py`, `outbox.py`, `telegram_delivery.py`, `providers/pasarguard.py`, `test_offers.py`, `service_labels.py`, `subscriptions.py`, `telegram_bot/ui.py`, `telegram_bot/middleware.py`, `telegram_bot/routers/{customer,services,commerce,admin_quick}.py`, `telegram_bot/dashboard.py`, `bot_content.py`, `apps/admin`, `apps/payment`, `scripts/installer/flexvpn_ops`.
- Existing GitHub plans / audit: `AGENTS.md`, `FLEXVPN_SPEC.md`, `docs/QUALITY_PERFORMANCE_PHASE_PLAN.md`, `docs/ADMIN_WEB_AUDIT_P4.md`, `docs/PASARGUARD_CONTRACT.md`, `docs/REQUIREMENTS_TRACEABILITY.md`, `docs/IMPLEMENTATION_STATUS.md`.
- This plan is a **decision record and implementation contract, not proof that any code exists**. Earlier Claude Phase-A audit was read-only. Original issue times were observed on owner's real bot but not instrumented; ~4 GB free RAM and direct Telegram connection are owner-reported; 200-user capacity is unmeasured and intentionally out of this phase.
- Explicitly excluded: new Telegram Stars, customer nonpayment Mini App, a separate reseller installation-distribution requirement, additional public numbering system, wholesale rewrite without evidence, secret disclosure, deletion of existing provider accounts, changing real pricing without agreed policy, unapproved real-money testing, unapproved production rollout, and mass-user load testing.

**Next step:** Owner reviews this GitHub documentation. Only after the owner explicitly confirms it may a separate **Part 1 prompt** be authored and sent. Even that prompt must require Claude to explain Part 1 and WAIT FOR A SECOND EXPLICIT IMPLEMENTATION APPROVAL before coding.

## 13. Part 1 implementation record (2026-10-15) — IMPLEMENTED, PENDING OWNER REVIEW

Branch `claude/flexvpn-p5-part-1-c4yojh` from `main` `f2c5615` (this documentation commit series included). Not merged, not deployed, no live PasarGuard/Telegram/financial action. All evidence below is local: real PostgreSQL 16 + Redis, deterministic v5.4.1 panel mocks, fake Telegram senders.

### 13.1 Architecture as built
- **`ops` service** (`python -m flexvpn.ops`, new Compose service): one asyncio loop, the **only** provider executor. It holds PostgreSQL advisory lock `(830010, 3)` on a dedicated control connection — the key the pre-P5 Celery provider task used, so an old worker image left running skips its provider sweep instead of racing. A second copy stays on standby; failover tested. It LISTENs on `flexvpn_ops`; migration 0026 adds an `AFTER INSERT` outbox trigger that `pg_notify`s at commit (payload-free, deduplicated per transaction). A 5 s sweep recovers lost notifications; the outbox (leases, fencing tokens, `SKIP LOCKED`) stays the only queue.
- **Bounded slots:** 4 provider-work jobs (paid orders first, then trials/admin services/rotations/renewals, then voluntary deletions) and 4 status polls, separately, so polls never delay a trial and vice versa. Per-subscription advisory mutexes and the operation state machine are unchanged. `lock_timeout=15s` keeps a stuck lock wait from freezing the loop.
- **Celery worker** keeps payments, customers, backups and usage/time alerts (now advisory key 5) and no longer calls any provider-write path. No migration switches executors; the deployed services decide.
- **Provider-write switch:** `FLEXVPN_PROVIDER_MUTATIONS_ENABLED=1` is required for every provider-writing class (including trial preparation, as before). Read-only status polls and manual refresh run either way.
- **Control loss:** if the control connection dies, no new work starts; in-flight jobs finish under their own mutexes, then the process exits 1 and Docker restarts it. A database restored to a schema older than 0026 never gets the executor (`to_regprocedure('flexvpn_outbox_wakeup()')` guard).
- **HTTP:** one cookie-less keep-alive `httpx` pool per panel origin (verified TLS, no redirects, idle expiry 4 s < uvicorn's 5 s). Read retries and the "no mutation retry" rule are unchanged; a write on a dead socket is still `uncertain_mutation` reconciled by read-back.
- **Fault isolation (P5-X06):** each claim is handled independently; unexpected exceptions are logged and retried with backoff (busy mutex 3 s; otherwise 15 s doubling to 10 min). Operation state, not the retry, decides whether a write may be sent.

### 13.2 8-character usernames (D01/D02)
New provisions no longer bind at preparation. Inside the executor, while the operation is still `pending`: health + fresh Group read, then up to 5 `secrets`-generated candidates from `a-z0-9`; a candidate used locally (`uq_binding_username`) or found at the panel by exact username is skipped. The binding (username + immutable `flexvpn:<operation>` marker) and `pending→running` commit **in one transaction before the only create request**. Every retry/recovery reuses that stored name; a lost reply is reconciled by find-by-name, never by re-allocation. Exhaustion or an unreachable panel leaves the operation pending with nothing sent. Existing `fx_…` bindings (immutable table) and all their checks are unchanged. QR caption naming and investigation of client-visible subscription remarks remain P5-U12 in Part 2; cross-installation brand configuration remains P5-U14 in Part 3. Shortening the provider username does not solve either display requirement.

### 13.3 Polling and refresh (D03/D04/D05, P5-X02/X09)
- After a verified read: On Hold 60 s (120 s after 3 days), active 150–210 s (deterministic per service), expired/disabled 30 min, other 10 min; failures back off 60 s → 30 min; a held account mutex defers 15 s; an unresolved operation defers 30 s. The fixed "20 sequential polls per minute" cap is gone. Index `ix_provider_polls_due` (0026).
- **Freshness is unchanged** (usage trusted for 120 s). Every active paid poll immediately runs alert + auto-renew evaluation while fresh. Between polls the service screen shows the last verified value labelled `آخرین بروزرسانی` (display only, never evidence).
- **Manual refresh backend** `service_refresh.request_refresh/refresh_status` (+ `BotDomain` wrappers): owner + live-service checks (`link_target`), 15 s per-service coalescing, 6 requests/min per customer, backdated poll so the executor reads next, commit-time NOTIFY. States: `pending`, `succeeded` (only for an observation taken after the request), `failed` (with code; `refresh_timeout` after 2 min), `busy` (a provider operation owns the account). The Telegram button is Part 2.

### 13.4 Notifications, trials and locks (P5-X03/X05/X08)
- Bot delivery runs an **urgent lane** (every transactional notice) and a **bulk lane** (`broadcast.*`, paced 20 msg/s); a Telegram flood wait pauses both; both wake on `flexvpn_delivery` NOTIFY (5 s fallback). Ledger, retry and uncertain-send rules unchanged.
- Trial claim: the domain serializes taps under the existing pipeline lock and returns the customer's current grant for a repeated/concurrent tap (`TestClaim.repeated`); the handler shows «درخواست تست قبلاً ثبت شده» instead of a contradictory "unavailable". Still one grant, one account.
- Alerts sweep evaluates only paid services that are active or have an auto-renew preference (others had no effect but took the global 830009 lock) and skips the auto-renew transaction when no preference exists.

### 13.5 Measured latency and resources (local; panel/Telegram simulated)
| Measurement | Before (`main`) | After (this branch) |
| --- | --- | --- |
| Trial: claim → verified account, panel RTT 0 | p50 99.5 s, p95 115.7 s, min 81.0 s (n=6) | p50 0.17 s, p95 0.20 s (n=20) |
| Trial: claim → `test_ready` handed to Telegram, panel RTT 0 | p50 99.6 s, p95 115.9 s (n=6) | p50 0.21 s, p95 0.24 s (n=20) |
| Same with 80 ms simulated panel RTT per request | (beat-bound, as above) | verified p50 0.65 s / p95 0.74 s; sent p50 0.69 s / p95 0.80 s (n=10) |
| One provisioning's 6 reads over real local TLS | 6 TCP+TLS connections; p50 42 ms, CPU 45 ms | 1 connection for 20 provisionings; p50 13 ms, CPU 14 ms |
| Urgent notice behind 120 queued broadcast intents | not sent in the first batch (single queue) | sent in < 1.5 s while the backlog drains |
| `ops` process | — | ~92 MB RSS active; ~0.4 % of one core idle (5 s sweep) |
| Worker/ops module import RSS (aiogram only as a type hint now) | 204 MB per worker process | 74 MB worker, 79 MB ops |

"Before" ran the pre-P5 `subscription_operations` body on its real 60 s cadence with the same mock panel and the pre-P5 delivery loop, claims at random beat phases. Loopback has no network RTT: each avoided connection additionally saves ≥2 real round trips (TCP + TLS 1.3) per request on the owner's link. Not measured: real PasarGuard/Telegram RTT, production RSS/CPU, any user-count capacity (excluded by the owner).

### 13.6 Deployment, update and rollback
- Installer/manager 1.1.0: `ops` in the generated override (image, labels, env, `restart`), service lists, start/stop/restart, health (`containers` expects `ops` when the checked-out release defines it), repair, config restarts (`provider-mutations` restarts `ops`), update (`ops` starts with the worker even though it was not previously running). The override never introduces `ops` for an older checkout.
- **First update executed by a pre-P5 manager:** `worker` depends on `ops`, and the base `compose.yaml` interpolates the DB password, provider switch and credentials from the instance env file, so `ops` starts correctly; run `sudo flexvpn repair` once afterwards so it gets labels/image like the other services. Verified with `docker compose config` only (no Docker daemon here); the installer CI job builds and starts real images.
- **Rollback:** pause writes with `flexvpn config provider-mutations disable` (polls continue) or `flexvpn stop ops` (all provider work waits in the durable queue). 0026 is additive and the pre-P5 code runs on it; `alembic downgrade 0025_p2_presentation` only drops the trigger, index and poll columns. Never run the old worker and `ops` against different schemas.

### 13.7 Item status after Part 1
FIXED (local evidence, pending owner/live confirmation): P5-U02, P5-U03 (backend latency), P5-X02, P5-X03, P5-X05, P5-X06, P5-X08, P5-X09, D01, D02, D03, D08; D04/D05 backend (button and stale/outage presentation: Part 2). PARTIAL: P5-U04 (status backend only), P5-U06 (aiogram no longer loaded by worker/ops; the service screen itself is Part 2). PENDING (Parts 2/3): P5-U01, U05, U07–U14, X01, X04, X07, X10–X12. Live checks still required: real trial/rotation timing on the owner's panel, first-connection detection on a real client, notification timing on real Telegram.

### 13.8 After merge (2026-10-18)
- PR #36 squash-merged into `main` (`e313380ecb649042231703f53c537315a084ebea`); squash commit and final PR head share tree `f547d76e…`.
- **Owner-reported live acceptance** (not independently observed): new trial, PasarGuard account creation with an 8-character username, duplicate-trial prevention, new link and VPN connection, first-connection behavior, existing services and link rotation work on the owner's installation.
- The post-merge `main` Foundation run 39144011344 failed one test (`test_renewal_costs_only_new_bytes_and_snapshot_survives_catalog_edit`); root cause and fix in §14.1.

## 14. Part 2 implementation record (2026-10-18) — IMPLEMENTED, PENDING OWNER REVIEW

Branch `feat/p5-part2-telegram-reliability` from `main` `e313380`. One PR, not merged, not deployed; no production, live PasarGuard, Telegram or financial action. Evidence below is local: PostgreSQL 16 + Redis, real aiogram Dispatcher/routers/middleware with a fake Bot API session, mocked provider link reads. No schema migration.

### 14.1 Post-merge CI failure — proven test-window defect, production unchanged
`far()` in `test_phase5b3_profit.py` bounded the report window by `now() + 1 s`. Inside one transaction `now()` is the transaction **start**, while `OrderSettlement.created_at` is `clock_timestamp()`. Locally the renewal settled 0.48 s after the transaction began; on the slower runner it settled more than 1 s later and fell outside `[epoch, now()+1 s)`, so only the first order counted (`cogs 150000`, `revenue 500001` — the exact CI values, reproduced by holding the transaction open 1.1 s). `business_reports.py`, the profit policy and ledger are untouched. `far()` now observes `clock_timestamp()` (+1 µs to close the half-open end) and the test keeps the 1.1 s hold as a deterministic regression (fails on the old helper, passes 5/5 runs). Separate commit `b732c1e`.

### 14.2 What changed
- **Persistent conversation state (X04):** aiogram `RedisStorage` on the existing Redis, keys `flexvpn:fsm:v1:<bot>:<chat>:<user>:{state,data}`, 6 h TTL, 2 s socket timeouts. Data holds only flow references (packed UUIDs, Telegram IDs, nonces, Admin draft fields until confirmation) — never links, tokens or receipt files. Redis outage: reads report "no flow" (navigation and the fallback keep working), starting a step raises → the error handler's «خطای موقتی» alert; no financial effect is possible from a lost step. A step that existed only in the pre-upgrade in-memory storage is gone after the restart and is not reconstructed: its next message gets the neutral recovery screen. Memory: a few hundred bytes per open step, expiring.
- **GiftRenewal (X01):** reproduced end to end — the middleware cleared `GiftRenewal:selecting` before its handlers ran, so a valid code ended with «unavailable». `GiftRenewal` now lists its step buttons; a test asserts every `StatesGroup` is declared in `FLOW_CALLBACKS`. Double tap/redelivery of the confirm reuses its nonce (one order); after completion an old plan button cannot reopen the flow.
- **Universal exit (X11, U10):** `/cancel`, «لغو», «انصراف» (and `cancel`) end any step; any other command closes the step instead of being read as its answer; every error reply under typed input (rename, gift, wallet, support, late receipt, Admin lookup/text, ticket reply, broadcast, emoji) carries Back/Home; silent returns were replaced by answers.
- **Callback feedback (X07, U04):** an old screen answers «این صفحه قدیمی است؛ از صفحهٔ جدید ادامه دهید.»; re-checks answer with a toast after the update, or «اطلاعات این صفحه تغییری نکرده است.» on Telegram's "message is not modified"; a failed re-check update leaves the callback to the error alert. «بررسی وضعیت» of a link change re-reads the operation and shows `آخرین بررسی: HH:MM:SS` plus a state toast every time. Known limit: the fast-path acknowledgement of ordinary navigation still runs concurrently with the edit, so a *network* failure of that edit after the ack shows no alert (the screen stays; a retry is idempotent).
- **Service detail (U06, U08, D05):** per-service image renderer and call path removed; text shows state, plan, remaining traffic (an older verified value marked «ممکن است قدیمی باشد»), validity, `آخرین بروزرسانی` (time of the last verified provider read) and an outage note when the latest read failed. Display only — never evidence.
- **Manual refresh (D04):** «بروزرسانی وضعیت» calls Part 1 `service_refresh.request_refresh` (owner + live-service checks, unchanged 15 s coalescing and 6/min customer rule). The press is answered at once («در حال بروزرسانی…»), the screen shows progress, the bot waits up to 10 s for the ops executor's real read and then shows its verified time, a failure/busy/timeout message, or «مشاهدهٔ نتیجه» if still pending. The follow-up edits only if the screen was not re-rendered meanwhile (`ui.screen_version`).
- **QR (U05, U12):** membership check, then an immediate «در حال آماده‌سازی QR…» toast and `upload_photo` chat action before the owner-checked provider link read; the caption name is read in parallel. Caption `QR اتصال — <name>`: the customer's confirmed label, otherwise the plan name or TestOffer name (HTML-escaped, ≤64 chars). Failures send a short message with Back. The previous QR photo of the service is deleted on a new QR or a link-change request (per process). No Telegram `file_id` cache: the image *is* the private link, generation takes a few ms and the provider read dominates — a cache would add leak/invalidation risk for no measurable gain.
- **Rename (U07, X12):** success shows «نام سرویس تغییر کرد.»; re-confirming a confirmed proposal returns that success without writing; a proposal overtaken by a newer one is refused («پیشنهاد جدیدتری …»); an old confirmed button after a later rename reports «قبلاً انجام شده بود» and keeps the newer name. Proposals are ordered by `clock_timestamp()` under the existing pipeline lock. Normalization adds Arabic ي/ى/ك → Persian ی/ک, collapsed/edge ZWNJ, and a comparison key without diacritics, variation selectors or joiners; bidi/control characters stay rejected. Labels stored before this change keep their stored key (a theoretical duplicate between a legacy Arabic-letter label and a new Persian one is not merged).
- **Admin trials (U10, U11):** numeric ID or verified forward; the screen shows only offers claimable now or claimed in the current cycle, the latest test, reset count and permitted resets, «مشتری دیگر», and points to the Admin Web for full history. Invalid text, hidden forwards and unknown customers keep the step open with a Back button. RBAC unchanged (`trials.read`/`trials.manage` global, re-checked in the facade).
- **Message clean-up (U13):** processed temporary inputs — gift code (a one-time secret), gift recipient, service name, top-up/transfer amounts and recipient, typed Admin lookup ID, `/cancel` — are deleted in the background after success. Receipts, tickets, broadcast sources, forwarded customer messages and notifications are never deleted. Telegram refusal (e.g. > 48 h) leaves the input (it has no buttons). Typed-input confirmations now replace the previous screen so older confirmation keyboards are disarmed; server-side nonces/latest-proposal checks still decide.
- **Payment Mini App (X10):** on `visibilitychange`, `focus`, `pageshow` and Telegram `activated` the page re-reads the server's checkout state (≥3 s apart, never two at once, nothing while hidden; the 20 s poll pauses while hidden) and shows `آخرین بررسی`. Returning to the page is never evidence of payment; card-to-card, receipts, review and ledger rules are untouched.
- **Home image (U09, Part 2 performance):** PNG compression level 9 → 6, pixels identical (golden test now hashes decoded pixels against the approved images), file 19.5 → 21.6 KB. Branding/wordmark remains Part 3.
- **Every-button inventory (B.1):** `backend/tests/p5_callback_matrix.py` lists all 159 registered handlers with auth, effect, replay protection and stale handling; `docs/P5_PART2_CALLBACK_MATRIX.md` is generated from it.

### 14.3 Measured latency (local, synthetic; `tests/bench_p5_ui.py`, n=40 per row, one customer, sequential)
Same machine, same benchmark on `main` `e313380` (before) and this branch (after). "visible" = first screen-changing Bot API call completed; RTT is simulated per Bot API call and per provider link read. Real Telegram/PasarGuard RTT, photo upload size effects and the owner's ~10 s observation are **not** reproduced here.

| Step | RTT | Before p50 / p95 | After p50 / p95 | CPU per press before → after |
| --- | --- | --- | --- | --- |
| Service detail, cold (image cache empty) | 0 | 46 / 54 ms | 14 / 18 ms | 42.7 → 10.1 ms |
| Service detail, cold | 80 ms | 132 / 154 ms | 100 / 104 ms | 48.2 → 13.9 ms |
| Home, cold | 0 | 40 / 58 ms | 27 / 33 ms | 37.2 → 21.8 ms |
| Home, cold | 80 ms | 127 / 140 ms | 109 / 120 ms | 41.1 → 24.6 ms |
| QR: callback acknowledged | 80 ms | 174 / 178 ms | 90 / 95 ms | — |
| QR: photo sent | 80 ms | 256 / 259 ms | 259 / 262 ms | 12.9 → 25.0 ms (adds the caption-name read) |

Home renderer alone: CPU p50 30.1 → 11.1 ms (n=30). Before, a cold service detail also uploaded a rendered PNG photo for every distinct traffic/time value (upload cost on a real link not measured here); after, it is one `editMessageText`.

### 14.4 Item status after Part 2
FIXED (local evidence; owner/real-device confirmation pending): P5-U04, U05, U06, U07, U08, U10, U11, U13, X01, X04, X05 (customer UI), X07, X10, X11, X12; D04/D05 customer UI. U12: QR caption FIXED; **client-side subscription/host remark investigated only** — FlexVPN sends no remark; what a VPN client shows comes from the panel's host/subscription templates (if they include the username, clients show the 8-character name). No undocumented write API was invented and no host template was changed; any follow-through is Part 3. PARTIAL: U09 (performance done here; per-installation wordmark/branding is Part 3). PENDING (Part 3): U01, U14. Live/real-device checks remain: §14.6.

### 14.5 Tests run (local)
See `docs/IMPLEMENTATION_STATUS.md` (P5 section) for the exact commands and counts of this branch, including the new end-to-end suites `test_p5_bot_flows.py`, `test_p5_bot_services.py`, `test_p5_admin_trials.py`, `test_p5_callback_matrix.py` (fuzzes every callback with malformed, unknown, foreign and stale data from a non-owner, non-Admin account: one answer per press, no crash, no Admin screen, no link/QR, no service/order/ledger/provider/outbox row written) and `apps/payment/tests/resume.test.mjs`.

### 14.6 Owner acceptance checklist (iPhone and Android Telegram)
1. Service list → a service: text only, `آخرین بروزرسانی` present, no image; Back returns to the list page.
2. «بروزرسانی وضعیت»: toast at once; within a few seconds «وضعیت از سرور به‌روز شد (time)». Press twice quickly: one request. Stop the panel temporarily (if safe on a test install): failure text, old values labelled.
3. Link change → «بررسی وضعیت» several times: each tap shows a toast and a new `آخرین بررسی` time; the completion notification still arrives.
4. QR: toast «در حال آماده‌سازی QR…» immediately; caption `QR اتصال — <plan or your label>`; a second QR removes the first; after a link change the old QR photo disappears; scan works on another device.
5. Rename to «علي»: shown as «علی», success message; tap the confirm button again: same success; send two names and confirm the older one: refused.
6. Gift renewal with a code from another account: code message disappears after acceptance, plan list, confirm → one order; tap confirm again: no second order.
7. In any input step send `/cancel`, «لغو», another command, or tap Home: the step ends, nothing happens with a later message.
8. Restart the bot container during a rename/gift step (test install): the step continues after restart.
9. Admin: «مدیریت تست رایگان» → wrong text, a forwarded message from a hidden account, an unknown ID, `/cancel`: never stuck; a real ID shows the short card.
10. Payment Mini App: send a receipt, switch to the banking app and back: the status is re-read at once (`آخرین بررسی` changes); nothing is marked paid without review.
11. Old buttons from hours ago: an answer appears (no endless spinner).

### 14.7 Rollback
Code-only change; no migration. Roll back by deploying the previous image (`main` `e313380`). Steps open in Redis expire within 6 h and the old code ignores the `flexvpn:fsm:v1:*` keys (it used in-memory storage). Old screens' new callback data (`svc-rf:`, `svc-rf-st:`) fall to the old fallback alert. Not deployed here.

### 14.8 After merge (2026-10-18)
PR #37 squash-merged into `main` (`8cbee3a`). Foundation and Installer post-merge runs green. **Owner-reported live acceptance** (not independently observed): all agreed Part 2 manual tests passed on the owner's installation.

## 15. Part 3 implementation record (2026-10-18) — IMPLEMENTED, PENDING OWNER REVIEW

Branch `feat/p5-part3-quota-branding-chat-commerce` from `main` `8cbee3a`; one PR, not merged, not deployed. No production, live PasarGuard, live Telegram profile, bank or real-money action. Local evidence only: PostgreSQL 16 + Redis, real aiogram dispatcher with a fake Bot API session, fake PasarGuard/Telegram profile clients, production Admin build driven by Playwright Chromium (emulation, not a real phone). Evidence labels used below: **[CODE-CONFIRMED]** (read in source at `8cbee3a`), **[TESTED-LOCAL]**, **[OWNER-REPORTED LIVE]**, **[PENDING OWNER LIVE CHECK]**.

### 15.1 Scope (owner prompt 2026-10-18, takes precedence over older Part 3 wording)
P5-U01, P5-U14, remaining U09 wordmark, cross-part acceptance; decisions **A** (plan/TestOffer-named default labels), **B** (clean chat: real message lifecycle), **C** (compact Home buttons), **D** (Telegram display name via owner-confirmed sync, Home image wordmark); addendum **8A–8E** (first real purchase: catalog activation, bank destination validation, read-only readiness, regression matrix, runbook). **Removed by the owner:** any further VPN-client "remark"/host-template work — PasarGuard usernames, account IDs, UUIDs, subscription tokens and links are unchanged.

### 15.2 Quota (U01) — FIXED (local), panel display PENDING OWNER LIVE CHECK
- **Verified PasarGuard semantics [CODE-CONFIRMED]:** official tree `b56ffe3` (v5.4.1) `dashboard/src/utils/formatByte.ts` formats with `k = 1024` and labels "GB"; its `gbToBytes` multiplies by 1024³; `app/utils/system.py:readable_size` is base 1024. The API takes integer bytes. 10⁹ bytes therefore show as 953.67 MB — the owner's observation [OWNER-REPORTED LIVE].
- **New convention:** every version published from now on stores `traffic_unit_bytes = 2³⁰`; Admin enters "گیگ (GiB)": 1 → 1,073,741,824, 5 → 5,368,709,120, **30 → 32,212,254,720** bytes (exact integers, half-up for fractional input). TestOffer terms use the same entry.
- **History untouched:** migration `0027_p5_part3` adds `traffic_unit_bytes` (default 10⁹) to `product_versions` and `service_orders`; every existing version, order, entitlement, price, ledger line and report keeps its bytes and its decimal unit. Orders copy the unit from their version in a BEFORE INSERT trigger, so an older image overlapping the deploy still snapshots correctly. Both columns are part of the existing immutability guards.
- **No silent republish:** legacy current versions are not forked (that would change business terms). The customer never sees "30 گیگ" for 30×10⁹ bytes: the bot and Admin show binary values everywhere (a legacy 30 GB plan reads **27.94 گیگ**, exactly what PasarGuard and clients show). Admin marks legacy versions ("واحد قدیمی") and offers **«بازانتشار با GiB…»**, which only pre-fills a new version (same nominal gigs, price and cost); the operator reviews and confirms. Reseller prices attach to versions as before and must be set again for the new version.
- **COGS (B3 finance trap) — resolved from approved documents:** B3 defines cost per GB as per the *catalog unit* (§ "decimal GB = 1 000 000 000 bytes, the canonical catalog/display unit"). The canonical unit of a new version is GiB, so COGS = round_half_up(bytes × cost_per_gig / order.traffic_unit_bytes): 30 GiB at 15,000 rial/gig = 450,000 rial, identical to 30 decimal GB at 15,000/GB under the old rule. Historic orders keep the 10⁹ denominator; the five profit-recognition decisions are unchanged. No fee, VAT or repricing invented. **Owner confirmation recommended:** if the upstream cost is quoted per decimal GB, enter cost per GiB (×1.0737) for new versions.
- Renewal carry-over, refunds (MB thresholds stay explicit *decimal MB*), inventory, gifts, resellers, auto-renew and quotes all work on bytes and the frozen order; mixed legacy→GiB renewal carries the exact unused bytes. Tests: `test_p5_part3_quota.py`, updated B3 profit/report tests, `admin-web.mjs`.

### 15.3 Default service names (decision A) — FIXED (local)
`service_labels.ensure_label` uses the first term's plan name, or the TestOffer name for trials (≤24 characters, normalized, generic «سرویس» when unreadable). The existing per-customer unique index and `-2`, `-3` suffixes are reused: two customers both get «تست آلمان», the same customer's second one «تست آلمان-2». Existing labels (including random ones) and customer renames are never changed; release on delete/refund unchanged; no provider identity touched. Tests: `test_p5_part3_labels.py` (two users, suffixes, renames, release, long/unreadable names, 4 concurrent first views).

### 15.4 Clean chat (decision B, U13 completion) — FIXED (local), real-device PENDING OWNER LIVE CHECK
- `chat_retention.py`: central policy. **Deleted after a short window (default 10 min):** «سرویس … به‌طور کامل حذف شد», QR images, input-error replies, Admin step notices. **After a status window (default 12 h):** test ready, service ready, first connection, link changed, Admin "resolved/recovered". **Immediately:** processed inputs (now including `/start`). **When replaced:** navigation screens — a new screen durably retires the previous one. **Never tracked or deleted:** payment confirmations/rejections, cash credits, top-ups, transfers, refunds, support replies/tickets and attachments, receipts and uploads, usage/time warnings, exhausted/expired, failures, renewals and every Admin action-required notice (`test_policy_keeps_…`).
- *Planned change 2026-11-01 ([FLEXVPN_SPEC §4.5](../../FLEXVPN_SPEC.md#45-owner-amendment-2026-11-01-manual-verification-receipt-notice-rial-display-sales-and-chat-hygiene), roadmap stage 4B):*
  - the `payment_rejected` chat copy will be deleted 60 minutes after delivery (#50A);
  - payment-to-delivery status will be one message edited in place (#50B);
  - every new message type gets a defined retention.

  *Not implemented yet.*
- Delivery is unchanged; the chat copy is scheduled in the same transaction that records `sent`. `bot_messages` stores only bot/chat/message IDs, category, deadline and status. The bot process deletes in batches (`deleteMessages`, ≤100 per call) with claims committed before any network call, retry/backoff, flood pauses and bounded attempts; >47.5 h messages are only disarmed (keyboard removed) and recorded as such — never reported deleted. Nothing untracked (older history) is touched: the Bot API cannot list or wipe chat history. Settled rows are pruned after 7 days. Settings: `FLEXVPN_CHAT_SHORT_RETENTION_SECONDS` (60–3600), `FLEXVPN_CHAT_STATUS_RETENTION_SECONDS` (600–165600).
- Owner screenshot reproduced: five `subscription.revoked` notices → five deliveries, five tracked rows, one batch deletion after the window, none deleted earlier, none deleted twice, survives a restart. Also covered: wrong bot, forbidden, already gone, >48 h, flood, transient failures to the bound, two concurrent cleaners, crashed claim, a real dispatcher with two `/start`s (one Home screen remains). Admin Pulse shows counts only (`/admin/operations/chat-cleanup`, owner or `audit.read`). Resource: one indexed query per 15 s when idle.
- **Ordering fix (2026-10-19):** screen registrations run in background threads, so their commits can arrive out of order; previously a late registration of an older screen marked the newer, current screen for deletion and left the older one. Telegram message IDs grow within a chat, so they (not commit order) now decide the current screen; registrations are serialized per chat with a transaction-scoped advisory lock, a late older screen is itself retired, and the in-memory current screen never regresses (`test_late_bookkeeping_of_an_older_screen_never_removes_the_newer_one`, reproduced failing on the previous code).

### 15.5 Compact Home buttons (decision C) — FIXED (local), iPhone PENDING OWNER LIVE CHECK
«سرویس‌ها» and «کیف پول» replace «سرویس‌های من / تمدید» and «کیف پول / شارژ»; `menu:services`/`menu:wallet` and renewal/top-up inside those screens are unchanged; account screen and post-trial shortcut use the same short label. Snapshot and narrow-row tests: `test_p5_part3_menu.py`.

### 15.6 Branding (U14, U09, decision D) — FIXED (local); Telegram profile on the real bot PENDING OWNER ACTION
- One versioned brand per installation (`customer_configurations` kind `brand`, compare-and-set, idempotency, audit `brand.changed`, permission `branding.manage`; the owner holds it via `*`). Default stays **FlexVPN**. Name: Persian or English, ≤32 characters, no markup/placeholders/invisible characters; optional Latin wordmark (A–Z, digits, space, dot, hyphen, ≤16) — derived automatically from an ASCII name, none for a Persian-only brand.
- Surfaces: bot `{{brand}}` text placeholder (Home title default «داشبورد {{brand}}»), `{brand}` in every notification template, Home PNG wordmark (stroke face completed to A–Z; image cache key includes the wordmark, so the old Telegram `file_id` is never reused), Admin shell/home header and page title, Admin `/me`, payment Mini App header and title (per-request server metadata), neutral copy where no brand is known (Admin sign-in notices). A Persian-only brand is shown in the Telegram caption (Telegram shapes it); no font download was added.
- Custom texts that still spell FlexVPN/فلکس are listed on the Brand page and rewritten to the placeholder only after the Admin confirms each one.
- **Telegram profile (the «Flex» title above the chat):** separate owner-only action «اعمال روی پروفایل تلگرام» with an explicit confirmation and field choice (name / short description / description). It verifies the installation's own token with `getMe` (bot ID must match the token), calls `setMyName`/`setMyShortDescription`/`setMyDescription`, reads back with `getMy*`, stores the actual result (`bot_profile_syncs`, append-only, audited) and shows "in sync" only when the read-back matches. Saving a brand never calls Telegram; the photo and `@username` are never touched (no Bot API can change the username). Telegram cannot tell us whether another installation uses the same token; the manager's existing "another process is polling this bot token" check is the evidence for that.
- Installer: optional English question "Commercial brand name" (Back/review/edit; answers-file key `brand_name`; older files keep FlexVPN); bootstrap seeds it as the first audited brand version once. Manager 1.2.0.
- Internal identifiers unchanged: `flexvpn` CLI, packages, env vars, headers, DB, ownership markers, backup file names. Mechanical audit: `docs/P5_PART3_BRAND_AUDIT.md`, enforced by `test_p5_part3_brand_audit.py`. Tests: `test_p5_part3_branding.py` (validation, CAS/idempotency/RBAC/audit, rendering, image pixels, custom texts, profile sync success/partial/flood/non-owner/unsaved, API, installer seed, **two installations with separate databases and brands**), `p5-part3-visual.mjs`.

### 15.7 First real purchase (addendum 8A–8E)
- **C01 [CODE-CONFIRMED → FIXED (local)]:** products start disabled; publishing never enabled them; the catalog page had no product state control; the customer shop then showed no plans — the owner's screenshot. Each product row now has «تغییر وضعیت» (same validated endpoint, audit and confirmation; `expected_state` makes a stale or repeated submit a 409). The publish dialog offers an explicit opt-in «همراه این انتشار برای فروش در دسترس شود» for a disabled product only; publishing alone never re-enables a deliberately disabled plan. Misleading help texts corrected. Archive stays permanent.
- **C02:** `GET /admin/catalog/readiness` (catalog.read; bounded; no endpoints/secrets) explains each missing prerequisite in the selector's own terms (category/product state, no current version, mapping off, Profile off/mismatch, Group off/unverified/origin mismatch, Connection off); `sellable` *is* the shop selector, so they cannot disagree. Sold-out stock and legacy decimal units are notes for their real stage, not reasons for an empty shop. Shown per row in Admin.
- **C03 [CODE-CONFIRMED → FIXED (local)]:** a mobile number could be saved as a "card". **Owner decision (2026-10-19): card only.** New destinations are bank cards: 16 digits + Luhn, Persian/Arabic digits normalized; a mobile number, account number or IBAN is refused (API `kind` accepts only `card`; the Admin form has one «شماره کارت بانکی» field). The shared quote (`payments.quote_attempt`, used by purchases, renewals and top-ups) selects active **card** destinations only and fails with "No active card destination is configured" otherwise. Stored account/IBAN destinations are not deleted, rewritten or disabled: they are labelled history-only, and their pending attempts, receipts, review, settlement and SMS reconciliation are unchanged (`test_new_checkout_and_topup_quote_cards_only_and_legacy_attempts_still_settle`). Legacy destinations with a malformed number are only flagged `format_valid: false`. Luhn validates structure, not issuance or ownership.
- **C04–C08:** see §15.9 and the runbook. `flexvpn payments` now also prints whether a payment policy is published and how many products are on sale. **C08 polling warning [CODE-CONFIRMED]:** `flexvpn status` only searched the last 30 minutes of bot logs for aiogram's one-time "Run polling" line, so any bot running longer than that was reported as "no polling confirmation" while healthy. The bot now logs a heartbeat every 10 minutes and the manager accepts it (a later logged problem still wins). Older images keep the old (false) warning until updated.

### 15.8 Matrices (local evidence; live items marked)
| ID | Status | Evidence |
| --- | --- | --- |
| U01 | FIXED (local); panel shows 30 GB for a new 30-gig plan: PENDING OWNER LIVE CHECK | §15.2, `test_p5_part3_quota.py` |
| U02, U03 | FIXED (Part 1) [OWNER-REPORTED LIVE] | §13 |
| U04–U08, U10, U11 | FIXED (Part 2) [OWNER-REPORTED LIVE] | §14 |
| U09 | FIXED (local): performance (Part 2) + per-install wordmark | `test_p5_part3_branding.py` |
| U12 | FIXED (Part 2, caption); client remark work removed from scope by the owner | §14.4, §15.1 |
| U13 | FIXED (local) completed by durable cleanup; real chat PENDING OWNER LIVE CHECK | §15.4 |
| U14 | FIXED (local); Telegram profile sync PENDING OWNER ACTION | §15.6 |
| X01, X04, X05, X07, X10–X12 | FIXED (Part 2) [OWNER-REPORTED LIVE] | §14 |
| X02, X03, X06, X08, X09 | FIXED (Part 1) | §13 |

| Commerce | Evidence | Status | Owner live action |
| --- | --- | --- | --- |
| C01 product activation | `catalog.py:create_product`/`publish_version`, `catalog/page.tsx` | FIXED (local + browser) | Activate the plan in Admin |
| C02 visibility/mapping | `product_readiness`, per-predicate tests | FIXED (local) | Read the row warnings |
| C03 bank destinations | `payment_config.normalize_destination_number` | FIXED (local) | Check flagged legacy destinations |
| C04 payment policy | `payments.quote_attempt` needs a current policy | Diagnosed; `flexvpn payments` row | Publish policy if missing |
| C05 SMS/real deposit | Device signatures prove the gateway, not the bank; SHADOW/AUTO rules unchanged | Documented only | SMS AUTO checklist |
| C06 provider writes | `FLEXVPN_PROVIDER_MUTATIONS_ENABLED`, single `ops` | Unchanged, off by default | Enable only for the controlled test |
| C07 fulfillment idempotency | duplicate `prepare_paid_subscription` refused; Part 1 tests | Covered (local) | One controlled account |
| C08 live checks/polling warning | heartbeat + manager | FIXED (local) | Run the runbook commands |

### 15.9 Owner runbook, deployment and rollback
- Persian first-sale runbook, Telegram profile clicks, real low-value transfer checklist and SMS AUTO checklist: [P5_PART3_FIRST_SALE_RUNBOOK.fa.md](P5_PART3_FIRST_SALE_RUNBOOK.fa.md).
- **Migration preflight:** `sudo flexvpn backup create`, then `sudo flexvpn update`. `0027` is additive (defaulted columns, one trigger, two tables, one permission, constraint widenings); old code runs on it (orders get the right unit via the trigger; old code's own COGS report would use 10⁹ for GiB orders — reporting only, while rolled back).
- **Rollback:** deploy the previous image; keep the schema. `alembic downgrade 0026_p5_ops_engine` refuses once brand/profile/permission history or any GiB version exists (forward recovery). Chat cleanup stops with the old bot; already scheduled rows simply stay pending.
- After deploying: Admin › تنظیمات › برند فروشگاه → save brand → «اعمال روی پروفایل تلگرام…» → choose "نام بالای چت" → «اعمال در تلگرام»; reopen the chat (Telegram clients cache the title for a while).

### 15.10 Tests run (local, this branch)
See `docs/IMPLEMENTATION_STATUS.md` (P5 section) for exact commands and counts.
