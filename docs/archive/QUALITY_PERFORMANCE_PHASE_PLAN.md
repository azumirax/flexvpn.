# FlexVPN — Priority Quality & Launch Roadmap (4 Phases)

> **NEWER owner decision — 2026-10-15:** The P1–P4 roadmap below is historical and must NOT be renumbered or rewritten. A **new independent P5** documentation-only improvement phase has been approved for planning after the owner's first real Telegram/PasarGuard test. Canonical complete scope/decisions: **[P5_LIVE_BOT_RELIABILITY_MASTER_PLAN.md](P5_LIVE_BOT_RELIABILITY_MASTER_PLAN.md)**. P5 covers 14 owner-reported items + X01–X12 findings, three sequential approval-gated implementation parts, 8-character random provider usernames, true manual status refresh + 2–5 minute background poll, visible branding, correct quota units and full bot-button audit. Owner explicitly DEFERRED mass-user 50/100/200/500/1000 simultaneous load tests; this does **not** retrospectively complete historical P3. **No coding, merge or deployment is authorized by this documentation.**


**Status: P1 MERGED to main (PR #33, `fee6f57`, 2026-10-14; locally verified, not deployed). P2 MERGED to main (PR #34, `cd86419`; locally verified, real-device acceptance pending, not deployed). P3 DEFERRED — NOT STARTED, NOT COMPLETED (owner explicitly approved going directly to P4 on 2026-10-14). P4 IMPLEMENTED on branch `claude/flexvpn-p4-installer-admin-uyno61` (one PR, owner review pending; locally verified, not deployed — §8 P4-E).**
Last owner re-prioritization: **2026-10-14**. Repository: `azumirax/flexvpn.` (the trailing dot is part of its name).
Earlier analysis baseline: main `815594b11473ba7a60790efe4bedf5c38853dec7`; agents MUST check actual current main, merged changes and open PRs before doing any new work.
**This is the single persistent source of truth for the current quality/launch improvement initiative.** It is NOT authorization to implement, deploy, merge or modify production.

## 0. Owner's process rule — no prompts without explicit permission

**Highest-priority instruction for every future assistant and coding handoff:**
- **DO NOT write, draft, prepare, send, or proactively generate an executable Claude/Codex/AI implementation prompt unless the owner EXPLICITLY REQUESTS OR APPROVES writing that prompt in the current conversation.** Approval of a roadmap, selection of a phase, or a request to update documentation is NOT prompt approval.
- Before proposing or authoring any future prompt, **first read the latest version of THIS GitHub document in full**, then confirm the phase/issues and current GitHub implementation/CI status. Only after explicit owner approval may the prompt be produced. If the owner has not approved, discuss findings/plans/questions without drafting prompt text.
- **Do not automatically start Phase 1** merely because this roadmap exists. Each phase requires explicit separate implementation approval and the ordinary reviewed branch/PR workflow. No automatic merge or production deployment.
- This owner's priority order supersedes the *previous* roadmap: **performance/CPU FIRST; Telegram design/beauty SECOND; launch and 200-user validation THIRD; installer/Caddy/Admin polish LAST**. Do not resurrect an installer-first plan or an extra independent baseline phase.
- Keep the initiative in **FOUR major phases maximum**. Existing 15 issue IDs and Claude findings must each have an assigned phase, test and checkable result; do not fragment into many miniature phases. A phase may use internal checkpoints only.
- Upon completing actual code work later, update this roadmap's issue register, exact evidence, branch/PR, tests and benchmarks, and `docs/IMPLEMENTATION_STATUS.md`. Never mark VERIFIED based on intention, a prior conversation, or a passing unrelated test.
- If owner requirements conflict with current platform capabilities, describe the limitation, preserve a safe fallback and seek an explicit product decision. Ask concise Persian questions only about genuine ambiguities.

**Authority hierarchy:** Existing `FLEXVPN_SPEC.md` controls established product/business and safety rules; `AGENTS.md`, `docs/REQUIREMENTS_TRACEABILITY.md` and `docs/IMPLEMENTATION_STATUS.md` govern development and verifiable status. This roadmap records the latest owner priority/UX constraints; preserve financial, authentication, service and confidentiality safeguards.

## 1. Phase sequence — locked

| Phase | Priority / execution order | Scope / user-visible outcome | Issues | State |
|---|---|---|---|---|
| **P1 — Speed, CPU and concurrency** | **FIRST** | Investigate actual CPU use, remove proven event-loop/DB/contention bottlenecks, cache or replace expensive rendering safely, speed up native Telegram callbacks; prepare backend for high concurrency | U12, U13, U14; Claude V1–V15, R1–R12, S1–S12 | MERGED (PR #33, `fee6f57`) — locally verified, not deployed (§5 P1-D) |
| **P2 — Premium Telegram design and functional navigation** | **SECOND — crucial before introducing buyers** | Home-only dashboard image, beautiful legible English digits, professional Persian RTL/blocks, high-coverage Premium emoji and appropriately colored buttons, HTML default / Rich opt-in, channel-membership popup | U04, U05, U07, U08, U09, U10, U11 | MERGED (PR #34, `cd86419`) — locally verified; real-device owner acceptance pending (§6 P2-G) |
| **P3 — Pre-sales verification and 200-active-user readiness** | **THIRD — release gate** | Full cross-feature visual, financial and concurrency regression, reproducible isolated 200-active-user load, real-device verification and owner-approved launch readiness | U15; cross-phase acceptance of P1/P2 | NOT_STARTED — deferred by owner decision (P4 approved first); not completed |
| **P4 — Deferred installer, Caddy and Admin Web polish** | **LAST** | English-only clean installer, Back to every pre-apply question, permanent Caddy permissions fix, missing Admin Web Back/navigation behavior | U01, U02, U03, U06 | IMPLEMENTED — locally verified; PR review, CI and owner acceptance pending (§8 P4-E) |

**Reason for order:** Owner intends to begin promoting the existing bot for actual purchases as soon as performance and its customer-facing Telegram UX are ready. Changes to the installer and replaceable Admin Web navigation are important but should not delay customer-facing work where current deployments are operational. Caddy remains a tracked real defect; if it breaks an existing live Admin/Payment endpoint, handle urgent remediation separately **only with explicit owner approval**, not by silently running P4 early.

**Phase boundaries:** P1 may optimize the cost of image rendering but does NOT implement the final graphic look; P2 owns visual presentation and Home-only media transitions and must reuse performance improvements. P3 verifies both instead of redesigning the system. P4 is last and never becomes a prerequisite for P1–P3 merely because old docs used Q1 numbering. Previously drafted **installer-first** prompt is obsolete and **not approved**.

## 2. Stable owner decisions and business invariants

1. FlexVPN Telegram customer bot `@FlexVP_Bot` remains a native Telegram messaging/inline-button experience. Customer Mini App is **payment-only**; Admin Web is a separate management app.
2. **Main dynamic dashboard PNG appears only on Home**, not as a retained image/caption in unrelated menus. Approved separate service-detail graphics may remain on their own service details; independently configured banners are separate features and must not be removed without checking requirements.
3. Home image contains three accurately populated cards: **wallet RIGHT, active services CENTER, invited people/referrals LEFT**. Graphic numbers **must use clear English digits 0–9**, legible at Telegram phone size. In particular, `0` may not look like a period. London Blue aesthetic, clean alignment, appropriate spacing/contrast.
4. Persian bot paragraphs, text hierarchy, line breaks, punctuation, mixed Persian–English content and RTL treatment must look coherent and professional. Ordinary Telegram HTML does not support arbitrary CSS or true forced alignment; format within actual Bot API behavior.
5. **Premium Telegram look is owner-critical, not optional decorative polish**: use supported formatting, structured text/quotes, meaningful custom Premium emojis in headings, the text/caption ABOVE the dashboard image and throughout appropriate bot screens, with valid IDs and robust fallback. Target the visual quality in the user's 2026-10-14 account/profile reference screenshot (section headers, separators, quote-style statistic/service blocks, premium iconography), but do not claim pixel-identical reproduction controlled by Telegram clients.
6. **Most significant native inline buttons should receive tasteful official supported color styles**, not just a few. Typically primary/blue for purchase/open major action, success/green for positive/confirmed/recheck when semantically appropriate, danger/red for delete/reject; Back/cancel/nonessential stay neutral when color would clutter. No arbitrary hex colors.
7. **Classic Telegram HTML is the DEFAULT** for every user. Rich Messages are **opt-in** (e.g. /rich) with independent **/classic** recovery even when rich content is unsupported. Telegram bot generally cannot detect old client version or client-side rendering failures. Do not depend on Rich for payments, navigation or account recovery. Avoid excessive CPU overhead.
8. **Failed required-channel membership on button press**: native Telegram popup `answerCallbackQuery(show_alert=true)` tells user they must join first; provide join/recheck route. For `/start` and ordinary messages, show the readable membership gate instead (no callback means no callback alert). Guard must remain fail-closed in sensitive flows.
9. **Performance target: 200 concurrently ACTIVE and interacting users**, not 200 merely registered/idle accounts. Must be demonstrated in isolated conditions, with Telegram rate limits separately modeled; never claim guarantee without data.
10. **Payment Worker beat interval stays 30 seconds.** Do not confuse bank SMS deferred processing time with slow Telegram menu navigation.
11. **Installer language chosen definitively: ENGLISH ONLY**, including help, errors, prompts, Back/Next/Review/confirm, summaries, logs and restart/repair messaging relevant to installer; NO bilingual selector. Installer is a **deferred P4** concern.
12. Installer future: clean interactive public-ready wizard and Back through EVERY pre-apply question, safe credentials and dependent fields. Back is NOT a promise to undo previously applied prerequisite packages or irreversible install operations.
13. Fix Caddy `/etc/caddy/flexvpn.d` permission issue permanently through managed install/repair/update logic, not user's manual `sudo chmod 755 /etc/caddy/flexvpn.d`. Never recursively chmod unrelated or private files.
14. Add correct Back behavior in affected Admin Web menus, mobile nested screens and sheets, respecting unsaved changes, RBAC and Telegram BackButton; deferred to P4.
15. Preserve card-to-card/SMS-assisted payments, real bank sender/account/SIM matching, exact rial monetary storage and correct toman representation, receipts, review decisions, wallet/ledger, idempotency, refunds/renewal/subscriptions, PasarGuard lifecycle and locks, owner/admin RBAC, backups and notification outbox. **Admin-created manual services must NEVER deduct customer wallet balance.**
16. No forced public release restrictions invented by an agent, and no unapproved changes to actual live payment/review behavior. Test finance with synthetic data in isolation.
17. Technical improvements must not introduce mandatory paid external services, unbounded cache growth, excess memory, additional expensive polling or performance-hostile animations.

## 3. Owner issue register — NO omission; every item mapped to exactly one phase

| ID | Priority | Exact owner-observed issue or decision and acceptance | Phase | Status |
|---|---|---|---|---|
| **U01** | Deferred | Installation terminal questions/option selection become crowded and disorderly. Build a **clean, professional, minimal, English-only, public-ready installer** with progress, concise help and sensible spacing. | P4 | IMPLEMENTED (local; §8 P4-E) |
| **U02** | Deferred | For **every installation question** the owner wants a **Back** action to change the previous answer. This includes choices, yes/no, conditional inputs and protected secrets before Apply. Revalidate dependent answers and never leak credentials. | P4 | IMPLEMENTED (local; §8 P4-E) |
| **U03** | Deferred but real Caddy defect | Without manual `sudo chmod 755 /etc/caddy/flexvpn.d`, web panels previously failed. Fix managed directory traversal/access in install/repair/update, validate as service identity, preserve existing other Caddy sites. | P4 | IMPLEMENTED (local, real Caddy 2.6.2 as `caddy`; CI step added; §8 P4-E) |
| **U04** | P0 | The main Home dynamic image displaying active services/referrals/wallet stays attached when any other bot button/menu is opened. This should appear **ONLY in Home**, no ghost picture on account, shop, wallet, referrals, guides, support or other ordinary pages. Service detail card exception. | P2 | IMPLEMENTED (local; real-device acceptance pending, §6 P2-G) |
| **U05** | P1 | User who is not a member of required channel should see a Telegram **popup alert** telling them to join, rather than only a regular message when they press a callback; preserve join/recheck and other entry paths. | P2 | IMPLEMENTED (local; real-device acceptance pending, §6 P2-G) |
| **U06** | Deferred | Some menus/pages/sheets of the Admin **Web panel** lack usable **Back** controls; audit actual routes and make safe Back on applicable pages, with unsaved-edit guards. | P4 | IMPLEMENTED (local, browser-emulated; §8 P4-E) |
| **U07** | P0 | Native Telegram Persian text appears garbled/misaligned, with poor bidi/RTL; owner wants polished right-to-left grouping and mixed numbers/labels structured similarly to supplied profile screenshot. | P2 | IMPLEMENTED (local; real-device acceptance pending, §6 P2-G) |
| **U08** | P0 | Owner repeatedly specified rich Premium-account-like text presentation: suitable custom/Premium emoji **in text above Home image and most bot surfaces**, semantic icons, section headings/quote-style grouping and attractive copy. Current bot underuses them. **Very high priority.** | P2 | IMPLEMENTED (local; real-device acceptance pending, §6 P2-G) |
| **U09** | P0 | Too few bot buttons are colored; style **most appropriate major actions**, using supported palette and restrained semantics. Do not color every Back or invent arbitrary button colors. | P2 | IMPLEMENTED (local; real-device acceptance pending, §6 P2-G) |
| **U10** | P0 | Home graphic is visually inconsistent: numbers rendered like tiny dots; improve all three cards, typography, alignment, English digits 0–9, legibility, exact amounts and visual contrast. | P2 | IMPLEMENTED (local; real-device acceptance pending, §6 P2-G) |
| **U11** | P1 | Optional Rich Messages with `is_rtl` where supported; HTML classic default, opt-in and `/classic` recovery for unsupported/old clients, minimize CPU costs. | P2 | IMPLEMENTED (local; real-device acceptance pending, §6 P2-G) |
| **U12** | P0 | Several seconds of delay on **native bot inline buttons/menu opening**, unrelated to web Admin/Mini App; callbacks acknowledged late, extra DB/network queries, expensive renders and serialization. | P1 | MERGED (PR #33; locally verified, not deployed, §5 P1-D) |
| **U13** | P0 performance | Investigate user-suspected excessive CPU, determine **real sustained** per-container CPU vs snapshot; especially payment-web 13.89% at one moment. Eliminate verified idle/active inefficiencies without upgrading hardware blindly. | P1 | MERGED in part (PR #33); production confirmation pending (§5 P1-D) |
| **U14** | P0 reliability | Avoid holding **financial global advisory lock 830009** for everyday read/navigation and synchronous DB calls blocking asyncio; preserve all finance/identity guarantees under concurrent usage. | P1 | MERGED (PR #33; locally verified, not deployed, §5 P1-D) |
| **U15** | P0 launch gate | Before owner introduces sales users broadly, demonstrate UX, security, money safety and **200 active concurrently interacting users** on an isolated benchmark; no invented result. | P3 | NOT_STARTED |

**Priority semantics:** "P0" is an owner priority/urgency, NOT evidence of a current sustained outage. P4 items are deliberately later even when historically severe, because owner currently prioritizes a working customer bot and introduction to buyers. For real operational outage, request explicit escalation permission.

## 4. Source and runtime evidence: keep facts separate from hypotheses

### Verified source-level findings on earlier `815594b`; MUST recheck current code

- `backend/src/flexvpn/telegram_bot/ui.py`: when moving from photo screen to a text screen, `edit_or_send` may use `edit_caption`, retaining Home photo. **Retained image != new rendering on every click**, so distinguish a correctness/UI bug from actual CPU consumed by rendering.
- `backend/src/flexvpn/telegram_bot/routers/common.py`: Home calls `render_png` for dashboard.
- `backend/src/flexvpn/telegram_bot/dashboard.py`: pure-Python pixel rasterizer; zero glyph configured as tiny ellipse. Earlier Claude **scratchpad-only** benchmark `~0.40–0.54 CPU s/render`; concurrent renders GIL-limited; these numbers are NOT measurements on the owner's VPS.
- `backend/src/flexvpn/identity.py`: identity middleware obtains `pipeline_lock(830009)` during updates; `service_labels.ensure_label` also takes global lock in read-side screen paths.
- `backend/src/flexvpn/paid_checkout.py`, service/access-related flows: synchronous SQLAlchemy work in some async call paths. Telegram `answerCallbackQuery` may be delayed until work completes; membership `getChatMember` repeats despite intended bounded caching.
- `backend/src/flexvpn/providers/pasarguard.py`: repeated `httpx.AsyncClient` creation; measure actual RTT before changing.
- `backend/src/flexvpn/worker.py`: `payment-operations` interval `30.0` seconds, which stays unchanged.
- `scripts/installer/flexvpn_ops/ui.py` and `install.py`: sequential English wizard without universal Back. **Some Docker/basic prerequisites can be installed BEFORE main wizard after separate consent**; do not conceal previous system changes or falsely claim Back undoes them.
- `scripts/installer/flexvpn_ops/proxy.py`: `snippet.parent.mkdir(mode=0o755, exist_ok=True)` does not repair existing directory mode. Need confirm actual service user, parents, symlinks, file ownership and whether this alone caused failure.
- `apps/admin/components/layers.tsx` already has BackButton/history/draft preservation; fix missing paths, do not rewrite whole Admin shell blindly.

### Owner's **actual** production read-only sample

| Service | CPU reported | RAM reported |
|---|---:|---:|
| `flexvpn-main-bot-1` | 0.52% | 242.5 MiB |
| `flexvpn-main-api-1` | 0.20% | 270.9 MiB |
| `flexvpn-main-worker-1` | 0.25% | 634.1 MiB |
| `flexvpn-main-payment-1` | **13.89%** | 105.6 MiB |
| `flexvpn-main-admin-1` | 0.00% | 145.1 MiB |
| `flexvpn-main-db-1` | 0.05% | 78.91 MiB |
| `flexvpn-main-redis-1` | 1.01% | 9.266 MiB |

Host RAM `~3.7 GiB total`, `~1.8 GiB available`, `0 swap`; `vmstat` showed `st=0` in **five brief samples**. Owner reports nothing else intentionally installed. Thus **bot high idle CPU is not established**, no observed swap pressure, and no observed CPU steal in those samples; capacity at 200 concurrent users is UNKNOWN. A transient payment-web CPU reading does not establish sustained consumption.

Owner's earlier SMS testing found Android -> server typically `~3–4s` and server -> delayed payment processing often `~9–24s`, attributable to the scheduled financial processing path; this is a DIFFERENT problem from Telegram inline-menu delay. Do not secretly change the 30s payment schedule to solve menu latency.

### Suspected problems from prior investigation — EACH must be verified, ruled out or left explicitly unverified

| ID | Hypothesis to check | Useful non-destructive evidence |
|---|---|---|
| S1 | Other host processes, Xray/provider workload (owner says no additional apps) | `ps`, `top`, container stats |
| S2 | RAM pressure, paging or swap | `free`, `vmstat`, process RSS |
| S3 | CPU steal or VPS host contention | sampled `vmstat st`, host constraints |
| S4 | Telegram DNS, RTT or TLS connection latency | timed HTTPS probe/logs |
| S5 | UI fallback extra send/edit/delete/photo uploads | code branches, logging/instrumentation |
| S6 | Subscription/provider worker task overlap | scheduler runtime, queue depth, locks |
| S7 | Undelivered/outbox event backlog | per-status event counts, DB explain |
| S8 | Container process restarts | Docker restart count, logs |
| S9 | Identity writes producing WAL/autovacuum churn | `pg_stat_user_tables`, dead tuples |
| S10 | Large banner files causing network upload overhead | permitted asset metadata sizes |
| S11 | Backups causing CPU/IO peaks | backup timestamps and CPU correlation |
| S12 | Celery heartbeat/gossip/broker processing overhead | Celery/Redis samples |

## 5. PHASE P1 — First priority: fast menus, lower CPU, safe backend concurrency

**Objective:** Make the native Telegram bot substantially faster **before cosmetic redesign**, while eliminating confirmed excessive work and retaining financial safety. P1 also establishes representative performance baselines; there is NO separate Q0 phase.

### P1-A Measure first, avoid false diagnoses

- Establish idle, 1-user navigation, 10–20 user moderate load and known worker/payment-web samples. Use authorized non-disruptive read-only production observations when allowed; no production flooding or invasive profiling.
- Record per-process/container CPU, RSS, iowait, steal, restart count, Next.js payment spike frequency; p50/p95/p99 callback acknowledgment and finished-menu latency; Telegram network RTT; DB lock wait and SQL counts; event-loop lag; dashboard render CPU; queue depth/cache hits.
- Distinguish confirmed source defects vs measured production causes vs hypothetical code-level micro-optimizations. No unsupported CPU percentages or claims.
- Keep reference benchmark hardware fixed for before/after comparison.

### P1-B Previous Claude findings V1–V15 and solution register R1–R12 (nothing omitted)

| Finding | Prior suggested improvement | P1 implementation / verification contract |
|---|---|---|
| V1 + V9 image CPU/GIL and unnecessary upload | **R1 image+file_id caching** | Benchmark renderer; reduce per-pixel Python work or select justified optimized renderer; pre-render static assets; bounded exact-state cache and cache-stampede control; safely reuse Telegram `file_id`; no stale balances/traffic/expiry. Final graphic style belongs to P2. |
| V4 callback acknowledgment delayed | **R2 early callback ACK** | Only safe ordinary navigation; exactly-once, preserve `show_alert` and sensitive confirmation errors; do not merely hide slow menu rendering. |
| V6 synchronous DB in async | **R3 DB off event loop** | Move blocking Session blocks behind thread-safe boundaries with session created/used in same thread; preserve transaction boundaries, lock order, retries and idempotency; never await remote provider while holding financial transaction. |
| V2 identity global lock on every update | **R4 identity fast path** | Avoid unnecessary `830009` for stable verified reads, retain safe new user/username concurrency and freshness. Prove race safety under parallel users. |
| V3 `ensure_label` read holding global lock | **R5 label read fast path** | Read existing label without financial lock; lock mutation/creation properly with uniqueness checks. |
| V5 membership per-button Telegram calls | **R6 bounded membership cache** | Bypass external calls for safe navigation within config-aware TTL; fresh checks on /start, recheck, purchase and renewal; fail-closed, no caching of unverified membership. |
| V12 high-frequency/heavy healthchecks | **R7 healthcheck tuning** | Measure actual CPU before change; avoid spawning heavy Celery process every 15 seconds if demonstrably expensive; preserve accurate worker health detection and safe start/recovery. |
| V10/V11 worker engine churn, repeated `asyncio.run`, task overlap | **R8 worker internals** | Fork-safe per-process SQLAlchemy engine; bounded subscription evaluation, avoid redundant loop creation, protect overlapped tasks while keeping SMS/notifications correct; **do not touch 30-second payment beat**. |
| V8 repeated dashboard/emoji/offer/service queries | **R9 batch N+1** | Optimize justified hot paths; preserve per-user RBAC/current entitlements and avoid stale reads; verify actual SQL counts. |
| V7 fresh PasarGuard HTTP client per call | **R10 client lifecycle reuse** | Only if RTT shows benefit; respect event-loop lifetime, TLS, timeout, retries and credential safeguards. |
| V14 bot DB lacks appropriate timeouts | **R11 interactive read timeouts** | Add bounded safe timeouts for read paths where needed; do not casually apply to financial mutation. |
| V15 missing monitoring/log rotation | **R12 safe observability** | Sanitized metrics/logs and sensible rotation; DB `pg_stat_statements`/restart require separate approval. |
| V13 3-second outbox poll (low expected cost) | **R7/R8/R12 measure only or justify improvement** | Do not add unnecessary complexity if cheap, preserve durable outbox/delivery semantics. |

**Additional P1 checks:** Slow callback paths, 38 potential membership checks, 60–75 estimated DB queries per Home (estimates only), thread pool saturation, repeated disk banner reads, callback 142 possible alerts (code-derived numbers must be reverified), PostgreSQL isolation/lock contention, nextjs payment-web/Node CPU spike. Verify current aiogram behavior, nested handlers, alerts and JS server healthchecks against latest code. No blanket adding workers or CPU limits.

### P1-C Performance and safety gates

- Tests for user identity collisions, Telegram duplicate callbacks, funds reservation/settlement/reversals, ledger invariants, payment/SMS retry paths, provider timeout and failure, subscription warnings, auth, membership, outbox.
- Measurement must demonstrate improvement in p95 menu latency, removal of unnecessary global serialization and lower measured CPU per rendered Home/interaction; no unverified speed claims.
- Target 200 users architecturally in P1, but full 200-load **acceptance is P3**. Do not postpone clear event-loop or lock fixes until after launch.
- Do not make the bot "feel fast" merely by early ACK if actual next screen still arrives seconds later.
- Do not change dashboard visual design, Premium content, Admin Web or installer during P1 except a tightly scoped defect that directly blocks P1 testing and is separately justified.

**P1 EXIT:** source and runtime issues classified, important unnecessary CPU/locking problems addressed with evidence, baseline and before/after results available, financial/identity regressions green, and 30-second worker interval unchanged.

### P1-D Implementation evidence ledger (2026-10-14)

Branch `feat/p1-performance-concurrency` from main `0f918d1`. No migration, no production
access, nothing deployed or merged. Local environment: 4 vCPU container, PostgreSQL 16, Redis 7,
Python 3.12; numbers below are **local measurements, not production or 200-user evidence**.

**Before/after (same machine, same synthetic data).** Benchmark `backend/tests/bench_p1_navigation.py`
(opt-in, `FLEXVPN_BENCH=1`) drives the real identity → maintenance → membership → Home handler
chain for N distinct users pressing Home together, 5 rounds, fake Telegram with a fixed per-call
delay (RTT), two required channels configured.

| Measurement | main `0f918d1` | P1 branch |
|---|---:|---:|
| Home dashboard PNG render, CPU | 896 ms | 64 ms (byte-identical output) |
| Service card PNG render, CPU | 671 ms | 36 ms (byte-identical output) |
| Home press, 1 user, RTT 0: p50 / CPU per press | 751–891 ms / 748–817 ms | 22–26 ms / 18–19 ms |
| Home press, 20 users at once, RTT 0: p50 / p95 | 9.0–9.5 s / 15.7–16.2 s | 465–487 ms / 561–613 ms |
| Home press, 1 user, RTT 150 ms: p50 | 1466 ms | 177 ms |
| Home press, 20 users, RTT 150 ms: p50 / p95 | 9.6 s / 16.4 s | 601 ms / 677 ms |
| Event-loop lag during 20-user burst: p99 / max | 80 / 136 ms | 50 / 95 ms |
| Telegram calls per Home press | 2 getChatMember + answer + edit (serial) | answer ∥ edit; cached file ID, no upload after first |
| Identity middleware per update | 8 queries, lock 830009, 1 UPDATE | 2 reads, no lock, no write |
| Services page (2 services) / service detail | 39 q, lock 830009 ×2, FOR UPDATE ×2 / 18 q, lock | 23 q, no lock / 12 q, no lock |
| Home emoji read | 19 queries + INSERT attempt | 2 queries |
| Worker+beat steady state (180 s, idle) | 0.42 % of a core | 0.28 % of a core |
| Worker healthcheck | `celery inspect ping`: 1.37–2.26 s CPU every 15 s | heartbeat file check: negligible, every 30 s |
| Admin/Payment Node healthcheck | 0.09–0.14 s CPU every 10 s | same check every 30 s |
| PasarGuard client construction | ~66 ms CPU per request (CA bundle) | ~1.5 ms (shared verified TLS context) |
| Idle outbox poll (3 s) | 2.8 ms CPU, 2 queries (0.09 % core) | unchanged (not a bottleneck) |

**Owner issues.** U12 — root causes reproduced locally (CPU render, global lock, serial Telegram
calls, thread-pool queueing) and removed; real-device latency still to confirm. U13 — worker
healthcheck was the largest sustained measured CPU consumer and is replaced; the one-off 13.89%
payment-web sample is consistent with a Node healthcheck process being sampled (0.09–0.14 s CPU)
but production was not observed, so this stays a plausible explanation, not a proof. U14 —
ordinary navigation no longer takes 830009 or blocks the event loop; financial mutations keep it.

| ID | Result | Evidence / reason |
|---|---|---|
| V1+V9 / R1 | **Fixed** | Static layers drawn once per process, annulus-bounded arcs; 11 golden SHA-256 output hashes unchanged. Bounded PNG LRU (256 items / 4 MB) and Telegram file-ID LRU (2048) keyed by every rendered value; single-flight render lock; rejected file ID → re-upload. Banners: file ID keyed by immutable asset, disk read only on miss, bytes never cached. |
| V2 / R4 | **Fixed** | `identity.current_customer` lock-free read; locked path kept for new users, username changes, inactive users and re-observation every 15 min (gift resolution allows 24 h). 8-thread first-contact test creates exactly one user. |
| V3 / R5 | **Fixed** | `service_labels.active_label` (composite FK makes the user filter an ownership check); allocation still under 830009. |
| V4 / R2 | **Fixed at the cause** | Work before the answer is now ~20 ms instead of ~0.8 s; answer runs concurrently with the edit, exactly once. No blanket early-ACK, so every `show_alert` path is unchanged. |
| V5 / R6 | **Fixed** | 15 navigation handlers reuse the latest still-valid *verified* check within the Admin `cache_seconds` (0–120 s); /start, recheck and the 16 purchase/renewal/funding/claim/delete/rotate/transfer sites stay fresh. Telegram calls awaited on the loop, no thread held, no row written per navigation; errors fail closed. |
| V6 / R3 | **Fixed** | `paid_checkout` (verify, funding, attempts, replacement purchase), `payment_handoff`, `access_link`, auto-renew recovery and the API receipt read run DB work in worker threads; provider I/O has no transaction open. Test: loop keeps ticking (<0.5 s gaps) while checkout waits on 830009; main fails it. Worker-only `asyncio.run` paths have private loops and are unchanged. |
| V7 / R10 | **Partly fixed** | Shared verified `SSLContext` (CERT_REQUIRED, hostname check). Per-request clients kept on purpose (worker loops per item); connection reuse deferred — no panel RTT evidence. |
| V8 / R9 | **Fixed (hot paths)** | Emoji/text batch, one session for Home and service detail, label and referral-invite reads lock-free. Remaining: per-offer test-offer queries on Home (bounded by enabled offers) — deferred, measured cost small. |
| V10/V11 / R8 | **Fixed** | One pooled engine per worker process (reset after fork); `pg_try_advisory_lock(830010, n)` skips a run while the same task still runs, so long subscription/backup runs cannot fill both slots. **Payment beat stays 30 s** (asserted by test). |
| V12 / R7 | **Fixed** | Measured costs above; heartbeat touched on `worker_ready` and every `task_postrun`; stale after 3 min. Verified with a real worker+beat. |
| V13 | **Not a bottleneck** | 0.09 % of a core; unchanged. |
| V14 / R11 | **Fixed** | Bot engine: `connect_timeout` 10 s, `pool_timeout` 10 s, pool (8+16) above the 16-thread executor. Reads no longer wait on locks; no statement timeout added to financial mutations (deliberate). |
| V15 / R12 | **Partly fixed** | json-file log rotation 10 MB × 3 for every service; opt-in benchmark with loop-lag probe. `pg_stat_statements`/DB restart need separate owner approval. |
| S1 | Unverified | No production access; owner reports no other software. |
| S2 | Not indicated | Owner sample: 1.8 GiB available, no swap. Worker RSS 631 MB locally (= production 634 MB): three processes each import the whole app — P3 candidate. |
| S3 | Not observed | Only owner's five `vmstat` samples. |
| S4 | Unverified | Modelled 150 ms RTT; P1 removes two `getChatMember` and one serial round trip per Home. |
| S5 | Verified in code, fixed | Home re-uploaded the PNG every time; file ID now reused. Photo→text retention remains P2 (U04). |
| S6 | Verified possible, guarded | Concurrency 2 with no overlap guard; production occurrence unverified. |
| S7, S8, S11 | Unverified | Need read-only production queries/logs; backup overlap now guarded. |
| S9 | Verified in code, fixed | Every update wrote `username_verified_at`; now ≤1 write per user per 15 min. |
| S10 | Verified in code, fixed | Banner read from disk and uploaded per screen; now cached by file ID. Real sizes unverified. |
| S12 | Measured | Broker/gossip negligible; the healthcheck process was the cost. |

**Additional defects found and fixed.** (1) Emoji reads tried to INSERT the appearance-settings
row on every Home when absent, serializing concurrent presses on the primary key. (2) Checkout DB
work and 830009 waits ran on the bot event loop, freezing all users. (3) Membership verification
held a thread for each Telegram call and wrote a check row per navigation. (4) The default
executor (cpu+4 threads) queued unrelated users behind slow requests. (5) The referral screen
locked the user row on every view. (6) Container logs were unbounded. Pre-existing test-only
issue left as is: running `test_phase4b_bot.py` before `test_phase4a_audit.py` re-attaches an
aiogram router (also on main; CI order passes).

**Tests executed (local, PostgreSQL 16 + Redis).** `ruff check`, `ruff format --check`,
`mypy src`: clean. New `tests/test_p1_performance.py`: 13 passed; the lock-free navigation and
off-loop checkout tests were also run against main's implementations and fail there (timeout /
blocked loop). Focused high-risk regression (29 modules: P1, paid checkout/cycle/fulfillment/
renewal recovery/re-enable/selection, orders and wallet, payments, SMS settlement incl. the worker
task, refunds, gifts, auto-renew, promotions/membership, identity, PasarGuard, live provisioning,
payment sessions, bot suites 4A/4B/6, notifications, content, admin quick ops, admin finance):
**778 passed, 0 failed**. Real Celery worker+beat run: heartbeat healthcheck passes. The full
84-module suite, migration round-trip and web/installer jobs are left to CI.

**Not done in P1 (with reason).** Visual redesign, Home-only image (U04), membership popup (U05):
P2. 200-user acceptance: P3. PasarGuard connection reuse: no RTT evidence. Admin
`refresh_provider_groups` keeps its request session across provider calls (admin-only, rare).
Production CPU/latency confirmation: needs owner-approved deployment and read-only observation.

**Deployment notes (owner approval required).** No migration. Healthcheck and logging changes
take effect when containers are recreated (`docker compose up -d`). Rollback: previous commit.

## 6. PHASE P2 — High-priority premium text and native Telegram UX

**Objective:** Fix EVERY major user-facing visual/navigation complaint before owner invites customers to purchase. **Not secondary decoration; this is launch-critical for owner.**

### P2-A Fix image persistence (U04)

- Enumerate native bot screens; classify **Home dynamic photo**, **allowed service-detail photo**, **explicitly configured separate banner**, and **ordinary text**.
- The Home **dynamic photo only on Home**. When clicking to shop, wallet, account, service list, support, referrals, guides, etc., do not call `edit_caption` on an old Home photo and leave that photo attached.
- Telegram cannot always edit photo into a text message directly; design an official, safe retire/delete + new text message strategy with minimal chat clutter, stable inline navigation, stale callback handling and no duplicate ghost media.
- Back from text to Home displays current dynamic image; preserve home state/cache correctness and approved individual service-detail graphic. Test photo→text→photo, edits unavailable, deleted message, old callback, repeated taps, multiple simultaneous users, rate limits.
- Explicitly differentiate "image retained" from "image re-rendered": correct both separately.

### P2-B Fix custom dashboard typography and graphic (U10)

- Improve current 3-card layout as seen in user screenshot: currently three '0' values resemble small black dots and design looks inconsistent. Change to readable, clean, consistent Latin `0–9` glyphs including zero, appropriate icon size, card alignment and contrast. Keep right wallet / center active services / left referrals, London Blue aesthetic, accurate values.
- Titles/numbers must fit small Telegram screen, large amounts and edge cases, and be accessible alongside readable text/caption. No inaccurate price rounding, data fabrication or mismatched wallet state.
- Build atop P1 renderer optimization. Test image quality snapshots and CPU before/after for typical and edge values.

### P2-C Fix Persian and Premium-message design (U07, U08)

- Owner's 2026-10-14 reference account screen is essential inspiration: clear account heading, section dividers, **quote-style blocks with a visible accent**, service and statistics groups, balanced whitespace, meaningful Premium/custom emojis, tidy lines instead of jumbled mixed RTL/LTR text.
- Priority **PREMIUM EMOJI in headings/caption ABOVE the dashboard image** and around almost all *suitable* native bot areas: Home, user account, services, shop, wallet, referrals, checkout, support, guides, status/error notices, admin quick menus as appropriate. Use current semantic emoji registry/admin customization, valid Telegram custom emoji entity IDs, owner eligibility / Bot API conditions, Unicode fallback. Do not add real emoji asset IDs without validation.
- Supported HTML formatting: bold, italic, underline, strike, spoiler, `<blockquote>` and expandable blockquote, code, custom emoji where supported; no unsupported `dir`, arbitrary CSS or guaranteed pixel-perfect Telegram alignment. Safe escaping and mixed-script bidi isolation; preserve copyable links, numeric account strings, prices, dates and Jalali formatting.
- Professional readable semi-formal Persian; do not overstuff every screen with giant quote boxes or excessive emoji. Validate on actual mobile Telegram clients when available, and at least representative mocked rendering tests.

### P2-D Make MOST meaningful buttons visually distinctive (U09)

- Audit all inline/reply actions, not only Home. Apply **official primary/blue, success/green, danger/red** as supported and meaningful, favor colored major CTAs (Buy, Join/Recheck as appropriate, Confirm, positive actions); leave Back/Cancel and neutral navigation uncolored if color creates clutter.
- Color only within official Bot API constraints; verify pinned aiogram/capability fallback and Premium icon support. Preserve button callback identifiers, user permissions and test older clients.
- User specifically rejects a bot where only a few buttons are colored; report a before/after action-style coverage matrix.

### P2-E Required-channel membership pop-up (U05)

- Upon a callback button press by an unjoined user, call `answerCallbackQuery(show_alert=true)` with short clear Persian text instructing channel membership, then present a join/recheck path.
- Respect exactly-once callback answer; reconcile with P1 early ACK: do NOT consume the answer before deciding membership. For `/start`, present ordinary join gate (no callback pop-up possible).
- Preserve fail-closed policies, membership cache rules, required multiple channels, bot admin permissions and recheck behavior; prevent alert spam.

### P2-F Classic HTML default, optional Rich (U11)

- **Classic HTML default for ALL existing and new users**; it must always support purchase/payments, navigation, backups and recovery.
- Users intentionally opt in to Rich, can switch back via independent `/classic`; `/rich` is an accessible opt-in. Store preference safely and avoid extra DB work on every update.
- Before implementation review **latest official Bot API**, `sendRichMessage`, `InputRichMessage`, `is_rtl`, permitted blocks/edit behavior, and actual installed aiogram support; lightweight adapter only when necessary and well tested.
- API-reported unsupported Rich may fall back to classic. Bot generally cannot know client version or client-side unsupported rendering, so never claim automatic downgrade for all old clients; `/classic` remains independently usable.
- No material increase in CPU, no double generation for every message, no cloned business logic, no Rich dependency for financial actions. Safe compatibility test paths.

**P2 EXIT:** owner-approved bot look and formatting, correctly isolated Home photo, Premium/colored-button semantics where actually supported, membership pop-up, classical fallback, accurate information, no CPU/performance regression from P1.

### P2-G Implementation evidence ledger (2026-10-14)

Branch `feat/p2-premium-telegram-ux` from main `fee6f57` (P1 merged, PR #33). Owner explicitly
authorized P2 implementation. Nothing merged, deployed or run against production. Design and
behaviour reference: [TELEGRAM_PRESENTATION.md](../TELEGRAM_PRESENTATION.md). Local environment:
4 vCPU container, PostgreSQL 16, Redis 7, Python 3.12; numbers are local, not production.
core.telegram.org was unreachable from the sandbox; Bot API contracts (button `style` and
`icon_custom_emoji_id`, `sendRichMessage`/`InputRichMessage`/`is_rtl`, rich blocks,
`editMessageText(rich_message)`, `editMessageMedia` replacing a text message) were taken from
aiogram 3.31's generated Bot API 10.3 schema. No dependency was added or upgraded.

| ID | Result | Evidence |
| --- | --- | --- |
| U04 | **Fixed at the shared helper.** `edit_or_send` never edits a photo's caption for a text screen: it sends the text and retires the photo (delete, else keyboard removed) in the background; text→photo is `editMessageMedia`. Per-chat ordering, superseded-tap drop, deleted/uneditable messages, old typed-message screens disarmed. Service card, banners and QR kept. | `test_p2_telegram_ux.py` transition tests; `bench_p2_navigation.py` on main shows `editMessageCaption` for Account/Services from Home, P2 shows `sendMessage`+`deleteMessage` |
| U05 | **Implemented.** Unjoined button press → one `answerCallbackQuery(show_alert)` before the gate; failed recheck has its own popup; `/start` gate only; cache and fail-closed rules unchanged; error handler cannot answer twice. | membership and exactly-once tests |
| U07 | **Implemented.** Shared screen model (title + rule, sections, field quotes, notes), RLM-anchored lines, isolated dates, escaped values, clean copyable codes, Latin digits, exact toman (fixes `1,250٫5` mixed separators). Channel gate message is now escaped (was sent raw as HTML). | escaping/bidi/money tests; rendered HTML reviewed |
| U08 | **Implemented.** Registry-backed emoji on every customer screen, Home caption above the image, notifications and admin headings; 17 new Admin-mappable keys; 30 s snapshot (Home emoji queries 2 → 0); rejected custom emoji → one Unicode retry and 10 min backoff. | Premium/fallback tests; migration test |
| U09 | **Implemented.** Explicit styles 44 → 101 of ~200 router buttons (+9 state-dependent), icons 10 → 111; Back/Home/cancel neutral; destructive actions red; transfer confirmation blue (irreversible money movement is not shown as green). | static audit table in TELEGRAM_PRESENTATION.md; style tests |
| U10 | **Redesigned.** Latin stroke face (oval zero, tabular digits, unit labels), new card layout and wordmark, value-and-version cache keys, service card now cached by file ID. Images inspected: 0, 1, 10, 100, 1,000, 100,000, 999,999,999.5 and large referral counts; card edge cases. Golden hashes deliberately re-approved. | `docs/assets/telegram/*.png`; `test_p1_performance.py` goldens; digit-legibility test |
| U11 | **Implemented.** Classic default; `/rich`, `/classic` and account toggle; preference table (migration `0025`); Rich for account, wallet, referrals, guides; rejection → classic + 1 h per-chat backoff, unknown method → process-wide off. Not verified on real clients. | Rich tests; migration round trip; DB preference test |

**Performance (same machine, same synthetic data; `bench_p2_navigation.py`, 20 users pressing
together, 5 rounds).** Renderer: Home 35–80 ms warm CPU (P1: 64 ms), service card 33–65 ms.

| Step | main p50 / CPU per press (RTT 0) | P2 p50 / CPU per press (RTT 0) | main p50 (RTT 150 ms) | P2 p50 (RTT 150 ms) |
| --- | ---: | ---: | ---: | ---: |
| Home (photo) | 461 ms / 30.5 ms | 404 ms / 27.5 ms | 602 ms | 565 ms |
| Home → Account | 373 ms / 25.1 ms | 354 ms / 22.8 ms | 504 ms | 516 ms |
| Account → Home | 459 ms / 29.7 ms | 435 ms / 30.0 ms | 601 ms | 580 ms |
| Home → Services | 168 ms / 11.0 ms | 165 ms / 11.9 ms | 320 ms | 325 ms |

One user, RTT 0: Home 19–22 ms, Account 17–19 ms on both. P1's own benchmark on the P2 branch
(20 users): p50 418 ms, p95 484 ms, loop lag p99 31 ms (P1 recorded 465–487 / 561–613 ms).
Photo→text now costs one extra Telegram call (deleteMessage), run after the new screen is
already visible and outside the chat's ordering lock, so completion latency matches main.

**Tests executed (local, PostgreSQL 16 + Redis 7).** `ruff check`, `ruff format --check`,
`mypy src` (143 files): clean; Markdown link check: 0 problems. New
`test_p2_telegram_ux.py` (34) and `test_p2_presentation_migration.py` (1): passed. Full backend
suite (`pytest tests`, 1583 tests, 23 min): **1582 passed, 1 failed** — the P1 test
`test_checkout_waits_for_payment_lock_without_blocking_event_loop` sampled the lock wait after
a fixed number of sleeps that a loaded machine stretched past the release timer; it passed 3/3
alone and under 6 busy CPU processes after sampling at a fixed time instead (checkout code
untouched). CI on PR #34 (`120e095`): backend (full suite), web, containers, installer checks
3.10/3.12 and disposable install all green.

**Unrelated discoveries recorded for later.** (1) Notifications are plain Admin text; Premium
emoji there depend on the bot's snapshot being refreshed by traffic. (2) The Admin quick menu
still reads emoji through its own two-query domain call (admin-only, left as is). (3) Telegram
cannot show a Rich-capable client check; P3 must test old clients manually.

**Deployment notes (owner approval required).** Migration `0025_p2_presentation` is additive
(new table, 17 registry rows, nothing rewritten); apply with the normal update before starting
the new bot. Rollback: previous image plus `alembic downgrade 0024_phase6_customer_wallet`
(drops Rich opt-ins and only the emoji rows 0025 inserted that are still unchanged;
pre-existing or Admin-customised rows are kept).

**Review corrections (2026-10-14, before merge).** Three findings from an independent review
were confirmed and fixed with regression tests that fail on the earlier commit:
(1) the 0025 downgrade deleted any row with a new key, including pre-existing or customised
ones; (2) 142 direct `callback.answer` calls bypassed the exactly-once helper, so an alert or
toast followed by a screen render (stale ticket, confirmed admin actions, revoked gift code)
answered twice; all now go through `ui.answer`, guarded by a source test; (3) any unknown
`TelegramBadRequest` on a message with custom emoji disabled Premium and resent it, and the
resend dropped button icons without a Unicode replacement; now only emoji-specific errors do
this and stripped buttons get their semantic fallback.

## 7. PHASE P3 — 200-user capacity and buyer-facing launch gate

- Use isolated staging (disposable DB/Redis, fake Telegram transport and synthetic provider, 200 fake identities; no actual financial charge/SMS/broadcast) to run reproducible stages `1→20→50→100→200` **actively interacting** concurrent users, with controlled request arrival rates and realistic mixed request traces.
- Include Home dynamic PNG, text-menu browsing, account summaries, service-detail separate graphic, catalogue/orders, membership gate, wallet/payment simulation, slow PasarGuard, expired callbacks, simultaneous menu presses, worker subscription activity, delays in Telegram API, Telegram rate-limit 429/backoff, notification deliveries.
- Report p50/p95/p99 callback ACK, *actual screen completion* latency, resource peaks per container, image cache hits, DB wait/lock time, event-loop lag, Redis/celery queue health, errors, throughput; disclose staging CPU/RAM, isolation and network model.
- Performance targets (aspirational until measured): p95 callback ack under `300ms` on suitable network, straightforward text-menu responsiveness p95 under `1s` under normal load, p99 loop lag under `50ms`, zero duplicate financial settlements, correct idempotency/current balance. Separate Telegram network/rate limits from internal processing; no 200-user SLA claims without proof.
- Full regression: card-to-card payment/SMS, 30-second Worker, review and wallet, ownership/RBAC, renewal, first-connect timing, provider failure/retry, service cards, admin settings pertinent to sales, customer Mini App payment only, rich opt-in/classic, premium emoji fallbacks, channel membership, notifications/outbox, privacy, backup/rollback. Confirm existing Admin Web and Payment Web still operational.
- Owner aims to **start introducing actual customers for purchase** after P1–P3. Provide honest blockers, deployment/test/rollback checklist and explicit owner release gate. No automatic deployment or production load test. If unmet capacity, specify measured bottleneck/minimal tested fix rather than pretending it passed.
- Non-essential installer redesign, general Admin Back polish and Caddy enhancement remain **P4**, unless one is confirmed to block real checkout/admin availability and owner separately authorizes urgent hotfix.

**P3 EXIT:** real reproducible (or explicitly failed) staged capacity measurements, functional/security/financial regressions checked, performance/visual criteria verified, owner decides about live release independently.

## 8. PHASE P4 — LAST: installer, permanent Caddy fix, Admin Back

**Installer is the FINAL phase by explicit owner order.** It must not be generated as the next implementation prompt without a new explicit owner request. This phase is tracked but deferred until customer-bot speed/appearance/readiness work is complete.

### P4-A Professional server installer (U01)

- **ENGLISH ONLY — final owner decision.** Clean, well-spaced, public-ready terminal wizard, one focused question at a time, step/progress, concise help, numbered choices, clear default/validation, no noisy terminal clutter. Preserve limited-color/NO_COLOR, SSH/narrow terminal, no heavy dependency or animation.
- Keep optional SMS Gateway, PasarGuard credentials, backup bot, domains/TLS, instance identity and secure configuration. Group sections and redacted final review. Preserve `--answers`, `--non-interactive`, `--resume`, safe cancellation, installer idempotency, package and Docker coexistence.

### P4-B Back for EVERY pre-apply question (U02)

- Back/forward/review/edit every plain, choice, yes/no, optional, conditional, port, HTTPS and secret field. Preserve valid answers, revalidate proxy/domain/cert/port dependency branches and external prerequisites. On secret revisit offer keep/replace safely without echoing/logging secret values.
- Current installer may install basic prerequisites **before** wizard after separate approval. Prefer moving safe pre-requisite installation behind final Apply if feasible; else honestly disclose already applied changes. Back cannot undo package installs or irreversible system operations; no false "Nothing changed" after package action.
- Synthetic full-wizard test matrix including all branches, abort, EOF, saved resume, help, narrow TTY and private logs.

### P4-C Caddy site directory permissions (U03)

- Owner observed the web Admin/Payment sites fail unless manually running `sudo chmod 755 /etc/caddy/flexvpn.d`. Current `mkdir(mode=0755, exist_ok=True)` does not fix existing restrictive modes. Reproduce pre-existing `0700` Caddy include directory under non-root Caddy and check actual systemd identity, parent traversal, file read, ownership, unexpected symlinks.
- Add secure idempotent *scoped* FlexVPN-owned directory/file access repair to install and appropriate repair/update paths; never broad recursive 755, never leak keys, do not alter other sites, validate in actual service security context then reload safely with rollback on failure. Verify both live HTTPS origins in isolated integration test.
- A root-only `caddy validate` isn't proof the Caddy user can read imported snippet. Tests must prove no manual chmod after clean/repeat/repair/update install and unrelated sites unchanged.

### P4-D Admin Web Back (U06)

- Audit routes, nested details, forms, sheets, dialogs, deep links, WebView, browser back, Android/iOS and Telegram native BackButton; use existing `apps/admin/components/layers.tsx` and `apps/admin/lib/routes.ts` rather than replacing the entire shell.
- Show clear Back on applicable pages (not meaningless root Back), preserve unsaved changes, drafts, permissions, no circular navigation, no accidental commit, mobile viewport correct. Test owner and restricted RBAC, mobile and desktop, direct entry, refresh and overlay stack.

**P4 EXIT:** all U01/U02/U03/U06 tests and installer CI pass, safe repair/update and Admin Back QA, explicitly validated English-only flow and Caddy as non-root. Actual production upgrade/restart still owner-approved separately.

### P4-E Implementation evidence ledger (2026-10-14)

Branch `claude/flexvpn-p4-installer-admin-uyno61` from main `cd86419` (P2 merged as PR #34). The
owner explicitly approved going **directly to P4**; **P3 is deferred, not started and not
completed** (no 200-user benchmark was run). Nothing merged, deployed, restarted or run against
production; the live PasarGuard panel and database were not contacted. No migration, no backend
or financial change. Local environment: 4 vCPU container, Ubuntu 24.04, Python 3.10/3.12/3.13,
Node 22, Chromium 140 (Playwright emulation, not real devices).

**Task checkpoint.** Date 2026-10-14 · main `cd86419` · phase P4, issues U01/U02/U03/U06 ·
traceability I01 (first-install wizard), Q57/Q58 (install on an existing server, HTTPS origins),
Q47/Q48/Q53 (Admin Mini App, exact RBAC, security), Q02/Q04/F09 (Admin RTL/London Blue) ·
initial condition verified from code and, for U03, reproduced at runtime (below).

| ID | Result | Evidence |
| --- | --- | --- |
| U01 | **Implemented.** English-only wizard on a small step engine (`scripts/installer/flexvpn_ops/wizard.py`): five numbered installer steps, parts with "part N of M", `[n/total]` progress per question, one short wrapped help paragraph, defaults in brackets, immediate validation with the existing validators, numbered choices with hanging indents. Width follows the terminal (40–78 columns), headers and help wrap, `NO_COLOR`/non-TTY output has no escape codes. No dependency added. | `test_wizard.py` (narrow 42-column and `NO_COLOR` test; real pseudo-terminal test); regenerated `docs/assets/installation/terminal-{telegram-notice,wizard-1,wizard-2,review}.svg` from a real PTY run of the new wizard |
| U02 | **Implemented.** Every pre-apply question (18–26 depending on HTTPS mode and optional features: plain, choice, yes/no, optional, conditional, ports, certificates, three secrets) supports `<` Back, Enter-to-keep forward, `?` help and `-` to clear optional answers. Numbered review: edit any answer, `<` to the last question, `A` apply, `Q` quit; checks (Telegram token, preflight with the chosen names/ports/paths/domains) re-run after each change and Apply waits for them. Dependencies: an answer depending on a changed one is confirmed again (defaults follow automatically when they were accepted as defaults); every stored answer is re-validated after each change (e.g. owner ID vs new token, backup token vs bot token, payment vs Admin domain, distinct ports). Secrets are never echoed or logged: revisiting shows "Enter keeps the current value"; review shows "set (hidden)". Disabled optional answers are kept for Back but dropped before Apply. **Prerequisite installation moved behind Apply** (listed in step 2 and on the review; unattended still needs `--accept-prerequisites`); software from earlier cancelled runs is named separately and never claimed undone; a failure after software ran no longer prints "Nothing was installed". Unchanged: `--answers`, `--non-interactive`, `--accept-plan`, `--resume`, EOF/Ctrl+C, signal handling, the 12 resumable phases. | `test_wizard.py` (21 tests: quit, apply order, Back across every question incl. hidden ones, conditional Back, review edits with dependent questions, instance/dir defaults, secrets keep/replace/never shown, owner revalidation, disabled answers not applied, distinct ports, rejected token re-asked, EOF and Ctrl+C, honest software failure, help/typos, narrow + `NO_COLOR`, answers-file contract, prerequisite consent, structural guard, real PTY, log redaction) |
| U03 | **Fixed at the cause.** Root cause reproduced: under a restrictive umask (or a later tightening) `/etc/caddy/flexvpn.d` is 0700; `mkdir(exist_ok=True)` never repaired it; a root `caddy validate` passed, but Caddy runs as `caddy`, its `import` glob matched nothing and the reload **silently dropped both FlexVPN sites**. Now install (`proxy.apply`), repair (same path), `config proxy-apply`, restore and **update** (`proxy.ensure_access`) repair only FlexVPN's own root-owned directory (→0755, group/other write removed) and FlexVPN-marked site files (→0644), never recursively and never other files; refuse symlinked or foreign-owned directories; name an untraversable parent (e.g. `/etc/caddy`) instead of changing it; read the service account from systemd (`User=`, root when unset); `caddy adapt` **as that account** (runuser/setpriv) must contain both hosts before any reload, else everything rolls back; after the reload both hosts must be in Caddy's running config (local admin endpoint, skipped when unavailable); the Caddyfile keeps its own mode and owner; update reloads only when something was repaired. `flexvpn doctor` reports "Caddy access to the FlexVPN site file". | `test_caddy_access.py` (11 tests, non-root identity `nobody`, real modes; also run as an unrelated non-root uid like CI); real Caddy 2.6.2 (Ubuntu package, account `caddy`, unit semantics emulated) table below; CI disposable install now pre-creates a 0700 directory with `umask 077` and asserts access as `caddy`, `caddy adapt` as `caddy`, both hosts in the running config, the default site kept, doctor PASS, the defect re-created by `chmod 700` + `systemctl reload`, and fixed by `flexvpn repair` |
| U06 | **Implemented on the existing layer system** (`apps/admin/components/layers.tsx`, `lib/routes.ts`). Audit found: topbar Back (mobile only) and 17 in-page Back links pushed the parent (list→detail→Back→browser Back returned to the detail: a loop); 9 in-page editors (banks ×2, catalog categories ×2, providers, SMS device and mapping, discount codes, test-offer terms) had no history entry, so Back left the page and silently dropped the open edit; 7 detail forms had no unsaved-change guard (product rename/version, inventory, admin roles, wallet adjustment, payment decision, refund rejection, test-offer terms); Back after a deep link could leave the Admin (visit-count heuristic). Now: one Back rule (`backStep`) for topbar, in-page links, browser/Android Back and Telegram BackButton — close the top layer, else the previous Admin entry, else replace with the parent list; every history entry carries its index (stamped on push/replace, so refresh keeps it and the order of `popstate` handlers does not matter); in-page editors are non-modal `Panel` layers (Back closes them first; Escape does not discard them); guards are scoped to their editor or sheet ("close without saving" closes only that editor) and closing a sheet with unsaved edits asks; layers closed without consuming their entry are skipped by Back (no dead presses); desktop Back next to the breadcrumb; Persian RTL, London Blue and existing permissions unchanged (every nested page's parent needs exactly its permissions). | `tests/admin-web.mjs` (Back rule + parent-permission table); `tests/flex-os-visual.mjs` section `back` (25 checks) and the complete suite (1651/1651) |

**U03 runtime reproduction (real Caddy 2.6.2 from the Ubuntu archive, service account `caddy`,
`umask 077`, existing 0700 `/etc/caddy/flexvpn.d`, reload as `caddy` like the packaged unit).**

| Scenario | main `cd86419` | P4 branch |
| --- | --- | --- |
| Install output | "validated and Caddy reloaded" | "Repaired Caddy access: … 0700 -> 0755", "validated as 'caddy'" |
| Directory mode / `caddy` can read site file | 0700 / no | 0755 / yes |
| Running Caddy serves admin and pay hosts | **no / no** | yes / yes |
| Unrelated default `:80` site | kept | kept |
| Tightened to 0700 later → update path | (no repair) | repaired, reloaded, served again; second run: no change, no reload |
| `/etc/caddy` itself 0700 | — | refused with the directory named, rolled back, `/etc/caddy` and Caddyfile unchanged |

**U06 before/after (same fake backend and Chromium emulation; the identical scenario script run
against a `main` build and this branch).**

| Scenario | main `cd86419` | P4 branch |
| --- | --- | --- |
| List → detail → topbar Back → browser Back | returns to the **detail** (loop) | returns to the page before the list |
| Typing in the in-page bank editor, then browser Back | page left, **edit silently lost** | "close without saving?" asked, page kept |
| Deep link to an order → customer → Telegram BackButton twice | **leaves the Admin** (`about:blank`) | parent list `/orders` (replacement) |

**Tests executed (local).** Installer: `ruff check`, `ruff format --check` (installer + docs
tools), `shellcheck` (3 scripts): clean; `pytest scripts/installer/tests`: **149 passed** on
Python 3.13 and **149 passed** on Python 3.10 (117 before; 32 new). New Caddy/wizard tests also
pass as an unrelated non-root uid (the CI situation). Docs: `check_links.py` 51 files, 0
problems. Admin: `eslint apps`, `tsc --noEmit`, `next build`: clean; `tests/admin-web.mjs`:
passed; Playwright (Chromium emulation, Android/iOS-like viewports, simulated Telegram host, both themes,
all 47 routes): **1651/1651 passed** after updating one stale expectation (`owner sidebar groups`
predated the business/settings workspaces and failed identically on `main`). Backend unchanged.
**CI on PR #35 (`7046768`): all green** — installer checks on Python 3.10 and 3.12, disposable
install (real systemd Caddy: "Repaired Caddy access: /etc/caddy/flexvpn.d: mode 0700 -> 0755",
validated as `caddy`, both sites served, defect re-created by `chmod 700` + reload and fixed by
`flexvpn repair`), backend full suite, web (lint, typecheck, build, Admin tests) and containers.

**P4 addendum — complete Admin Web audit (owner request, 2026-10-15).** Report and route
checklist: [ADMIN_WEB_AUDIT_P4.md](ADMIN_WEB_AUDIT_P4.md). Coverage: all 59 Admin pages; all 209
backend `/admin` operations introspected and tested against the BFF allow-list (164 proxied, 10
dedicated relays, 35 deliberately not exposed with reasons); all 137 UI call sites (0 rejected);
all internal links (0 dead); permission gating, confirmations, number handling and XSS/redirect
sinks reviewed. Fixed: **H1** PasarGuard connection create/edit was impossible from the Admin
(setup dead end) — editor with the fixed server-side secret reference (the key never reaches the
browser), HTTPS validation, one-active-connection rule and a setup path; **H2** Back is now shown
on every page except Home (top-level sections fall back to Home; U06); **M1** provider failure
codes relayed safely with Persian guidance; **M2** "uncertain provider operations" signal now
opens a filtered list (new read-only `status` filter on `GET /admin/providers/operations`,
backend-tested); **M3** earlier product versions can be selected again; **M4** per-service
auto-renew state and admin pause; **M5** Telegram IDs above 2^53 refused instead of rounded;
**M6** confirmations for restoring default bot text and archiving images; **L1** create pages
need the manage permission on deep links; **L2** wallet pages gained browser coverage. Not
exposed by decision: raw SMS (privacy), legacy trial/mapping/Group writes, duplicate reads;
candidates for later: gift read view, refund receipts.

**P4 review follow-up (owner request, 2026-10-15): two confirmed defects fixed.**
(1) A PasarGuard connection URL with a path (`https://panel…/dashboard/`, `…/api`) was accepted
by the Admin form and `ConnectionInput`, but the adapter accepts only the bare panel origin, so
the saved connection could never be used. The Admin form (Persian reason naming `/dashboard/` and
`/api`), the backend create/edit model (HTTP 422) and the installer's panel-URL question
(`config.https_origin`, the value the server binds the key to) now refuse any path except `/`.
(2) Caddy: after a validated configuration failed to **reload**, or reloaded without both sites
in the running configuration, the new site file, the import line and the manifest entries were
left in place; Caddy kept the old configuration in memory, so the next Caddy restart or reboot
loaded the broken files. `apply_caddy` now restores the previous Caddyfile (byte-identical, own
mode/owner) and the previous site file (or removes a new one), restores the manifest, and reloads
Caddy with the restored files (only when it is running; a failed restore reload is reported with
the commands to run). Other site files and the operator's sites are never touched. The update
path's access repair (`ensure_access`) deliberately still never rolls back into the restrictive
directory mode. Evidence: real Caddy 2.6.2 as `caddy`, a validated configuration that cannot load
(HTTPS port held by another process):

| Scenario | PR head `81e92cb` | Fix |
| --- | --- | --- |
| First install, reload fails | Caddyfile and `ci.caddy` left changed | Caddyfile byte-identical, no site file, `:80` site served |
| Caddy restarted afterwards | **fails to start ("address already in use"); unrelated `:80` site down** | starts, `:80` site served (200) |
| Update (host renamed, busy port), reload fails | new site file left on disk | previous site file restored byte-identical; both previous hosts served |

Regression tests: `test_caddy_access.py` (first-install and update reload failures, failed restore
reload, stopped Caddy not restarted, running-configuration check now asserts the rollback; 4 fail on `81e92cb`),
`test_config.py` (panel URL with a path), `test_p4_admin_audit.py` (model + create/edit API → 422;
6 fail on `81e92cb`), `admin-web.mjs` (`connectionProblem`), `flex-os-visual.mjs` section `audit`
(refused with the Persian reason; the fixture endpoint is now a bare origin). Executed: installer
`pytest` 156 passed on Python 3.13 and 3.10, `ruff check`/`format --check` clean; backend `ruff`,
`mypy` clean, focused PostgreSQL suite (P4 audit, subscriptions, Admin core, PasarGuard adapter,
provider contract/mutations, E.2 harness) 243 passed; Admin `eslint`, `tsc`, `next build` clean,
`admin-web.mjs` passed, `flex-os-visual.mjs` complete run **1727/1727** (section `audit` 12/12).
Addendum tests (local): `eslint apps`, `tsc`, `next build` clean; `admin-web.mjs` passed (Back to
Home rule, create-page permissions, safe Telegram IDs, new allow-list entries, machine codes);
Playwright `flex-os-visual.mjs` complete run **1726/1726** (now 49 routes incl. wallet pages;
new `audit` section: connection edit posts only the fixed secret reference, non-HTTPS refused,
`auth_configuration` explained, uncertain operations listed, version re-selection, auto-renew
pause, reviewer denied, Back Home from a direct top-level link, none on Home), `b3-visual.mjs`
80 checks and `b2b-visual.mjs` 274/274 passed; backend `ruff`, `ruff format --check`, `mypy src`
(143 files) clean and `test_p4_admin_audit.py`, `test_subscriptions.py`, `test_admin_core.py`,
`test_catalog*.py` **224 passed** (PostgreSQL 16); installer suite 149 passed.

**Not done / limits.** P3 (200 users) not started by owner decision. Real Android/iOS devices and
a real Telegram client were not used for U06 (emulation only). The new wizard was not run by the
owner on the production server; the full interactive install with Docker builds is covered by
CI's non-interactive disposable install plus the PTY harness, not by an interactive real
install. Update-path repair on a real release update was exercised through `ensure_access`
locally, not through a full `flexvpn update` (needs published releases). POSIX ACLs are not
evaluated by the permission-bit check; the service-account `caddy adapt` remains authoritative.
`docs/assets/installation/terminal-install-progress.svg` still shows the earlier progress output
(Step 5 wording changed from "Step 5: Installing" to "Step 5 of 5: Installing").

**Deployment notes (owner approval required).** No migration. Installer/manager changes take
effect after `sudo flexvpn update` (which also repairs Caddy access) or `sudo flexvpn repair`;
Admin changes with the new admin image. Rollback: previous commit; the Caddy permission repair is
deliberately not reverted (0755/0644 on FlexVPN's own files, no secrets there).

## 9. Mandatory handoff, evidence, progress and safety gates

- A given assistant/Claude must read this whole current GitHub file **BEFORE** proposing any future prompt and only issue the implementation prompt after **explicit owner authorization**. This roadmap update, approval of priorities or request to discuss issues is **not** such authorization.
- Every work session begins with latest main SHA, `git status`, PRs, `AGENTS.md`, `FLEXVPN_SPEC.md`, `docs/REQUIREMENTS_TRACEABILITY.md`, `docs/IMPLEMENTATION_STATUS.md`, and active phase sections.
- No unrelated phase work; each phase one coherent branch/PR or at most two tightly related packages, reviewed commits, exact passing test evidence, no fabricated metrics, no auto merge. Version-controlled checkpoint updated after every phase.
- When stage blocked or incomplete: list exact test not run / broken acceptance criterion / resume point, do not mislabel VERIFIED.
- Test fixtures and PRs NEVER contain actual SMS sender number, bank card/account, customer IDs, tokens or real receipt screenshots from owner conversation.
- Always check conflict with existing approved feature: Telegram custom emoji, official colors, rich formatting limits, account and money formatting, identity locks, critical payment outcome alerts, Caddy co-hosting constraints, partial installer prerequisites, notification delivery and first-connection subscription behavior.
- If a feature would require unapproved additional server resources or dependency, explain measured justification and ask permission.
- **Production deployments, migrations, service restarts, real-money trials, live user/customer changes and 200-user production stress are never implicit authorizations.**

### Issue statuses by phase

| Phase | Issues | Status | Test/production evidence | Implementation branch/PR | Remaining gate |
|---|---|---|---|---|---|
| P1 CPU/speed | U12, U13, U14 | **MERGED — locally verified** | §5 P1-D ledger, `test_p1_performance.py`, `bench_p1_navigation.py` | PR #33 merged 2026-10-14 as `fee6f57` | Approved deployment and real-device/production observation |
| P2 Premium UX | U04, U05, U07–U11 | **MERGED — locally verified** | §6 P2-G ledger, `test_p2_telegram_ux.py`, `test_p2_presentation_migration.py`, `bench_p2_navigation.py`, rendered images | PR #34 merged as `cd86419` | Real-device visual acceptance; approved deployment with migration `0025` |
| P3 200-user launch | U15 | **NOT_STARTED — DEFERRED** (owner approved P4 first; P3 is not completed) | No isolated 200-user benchmark | None | Controlled load/release tests |
| P4 Installer/Admin | U01–U03, U06 | **IMPLEMENTED — locally verified** | §8 P4-E ledger, `test_wizard.py`, `test_caddy_access.py`, real-Caddy reproduction, `flex-os-visual.mjs` section `back`, CI disposable-install Caddy step | `claude/flexvpn-p4-installer-admin-uyno61` (one PR) | Owner review/merge; CI green; owner run of the new wizard; approved deployment (no migration) |

### Task checkpoint fields (must be updated by implementing agents)
- Date / current main SHA / current PRs / phase and issue IDs:
- Relevant Q/F traceability entries and approved product boundaries:
- Verified-from-code vs measured-runtime initial condition:
- Changes made (file paths, why, risks), precise commit and PR:
- Unit/integration/visual/browser/security/concurrency tests and actual pass/fail/skipped counts:
- Same-environment performance before/after, sample size, load model, CPU/RAM and latency percentiles:
- Financial/idempotency/identity/RBAC/provider regression:
- Unresolved issues and why, exact next action:
- CI and review outcome, deployment prerequisites/rollback:
- Owner approval explicitly provided for prompt / implementation / merge / production (separate decisions):

**Latest owner corrections at 2026-10-14:**
1. An assistant previously prepared a Q1 installer prompt without explicit permission; owner rejected that process. **Never draft any subsequent prompt without direct approval.**
2. Old order (installer first, then bot design/performance) rejected. **P1 performance/CPU first; P2 Telegram premium text/beauty; P3 200-user verification; P4 installer/Caddy/Admin last.**
3. Keep number of phases small and ensure each detail the owner reported is mapped and tested.
4. Installer English-only decision remains APPROVED but is scheduled last.
5. Current action is DOCUMENTATION ONLY, not permission to implement any phase.

End of canonical four-phase roadmap.

## 10. 2026-10-15 newer independent P5 planning addendum — DOCUMENTATION ONLY

- **Single canonical specification:** [`P5_LIVE_BOT_RELIABILITY_MASTER_PLAN.md`](P5_LIVE_BOT_RELIABILITY_MASTER_PLAN.md) (`P5-U01` through `P5-U14`; `P5-X01` through `P5-X12`). All detailed decisions, source hypotheses, negative-case tests, safety invariants, rollback/cutover rules, approved/declined choices and three-part scope are recorded there; do not substitute this abbreviated link for reading the full spec.
- **Current state:** owner approved P5 requirements/three-part organization but **has NOT authorized implementation or Claude's first implementation prompt yet**. The next action is owner review/confirmation of the committed docs; only then deliver Prompt 1 with a required further design explanation and explicit implementation permission gate.
- **Part 1:** provider-operation speed, safe sole authoritative executor (avoid simultaneous old+new executor), reliable retries, 8-character PasarGuard usernames (local+provider uniqueness before commit), 2–5 minute active polling with strict freshness, manual real refresh groundwork, urgent-vs-bulk notifications, bounded CPU/RAM, targeted correctness tests.
- **Part 2:** full Telegram customer/Admin button/route/FSM regression inventory, responsive feedback and navigation, `/cancel`, Redis FSM, rename/QR/rotation status, message cleanup, text-only per-service detail, last-seen usage and owner-confirmed QR captions; real client acceptance required.
- **Part 3:** PasarGuard-consistent byte-precise new plan quotas (legacy snapshots untouched), true per-installation commercial brand in bot/Admin/payment/installer and safe multilingual Home image/remark integration; cross-part regression evidence.
- **Capacity scope:** no P5 bulk 200/1000-user benchmark; historical P3 U15 remains DEFERRED, NOT VERIFIED. Small duplicate-operation/race tests remain mandatory; 4 vCPU and owner-reported ~4 GB free RAM, direct Telegram connection.
- **Owner approval sequence:** documentation review -> separate request to send Part 1 prompt -> Claude explains/owner explicitly authorizes coding -> reviewed Part 1 -> separate Part 2 explanation/approval -> Part 3 explanation/approval -> separate merge/deployment gates. Never infer approval for one act from another.
