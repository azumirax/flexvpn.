# FlexVPN | Post-Phase-6 Quality, Premium UX, Installer & Performance Roadmap

**Status: OWNER REQUIREMENTS CAPTURED; IMPLEMENTATION NOT STARTED.** Created: 2026-10-14.
Repository: azumirax/flexvpn. (trailing period is part of repository name).
Last inspected main: 815594b11473ba7a60790efe4bedf5c38853dec7. Every executor must re-check current main/PRs before working.
This is a persistent **phased implementation and verification ledger**, not a claim that fixes have already been deployed.

Source precedence: FLEXVPN_SPEC.md governs approved product/security/financial behavior; AGENTS.md and docs/REQUIREMENTS_TRACEABILITY.md govern implementation, docs/IMPLEMENTATION_STATUS.md records verified completion. This roadmap adds confirmed October 2026 owner priorities; resolve real conflicts with owner, never silently supersede security invariants.

## 1. Usage contract for Claude Code and future assistants

1. At the START of every related task read this entire roadmap, AGENTS.md, relevant FLEXVPN_SPEC.md clauses, docs/REQUIREMENTS_TRACEABILITY.md, current code, branches and open PRs. State active phase and issue IDs explicitly.
2. At the END of each phase, update this file's issue statuses and phase log, record exact affected files, branch/PR/commit, tests and measured metrics, blockers, remaining work and rollback; update docs/IMPLEMENTATION_STATUS.md and traceability as appropriate. Never mark VERIFIED without evidence.
3. States are **NOT_STARTED / IN_PROGRESS / VERIFIED / BLOCKED**. Any partial, blocked, mock-only, CI-not-run or unmeasured work remains unverified. Preserve prior history.
4. Phases are sequential by dependency, but each phase may be a coherent package rather than many tiny tasks. Follow GitHub branch protection, topic PR and review; no automatic merge or live deployment without separate explicit owner approval.
5. No secrets, actual card/account/SMS data, credentials or other personally identifiable information in source, PRs, screenshots, log examples or test fixtures. Owner screenshots from chat are visual references **not assets checked into Git**.
6. Do not change working parts unnecessarily. Ask concise Persian questions only for real blocking ambiguities. No guesswork about Telegram/aiogram/client support.
7. Independent installs and update/repair behavior, financial correctness, existing features, security and recovery always take precedence over speed or aesthetics.
8. No production restarts, modifications or stress tests under this documentation-only task.

## 2. Owner-approved decisions — non-negotiable

- Customer UX is native Telegram. Customer Mini App is **payment-only**; Admin Web separate. Current bot: @FlexVP_Bot.
- **Only HOME** shows the three-indicator dynamic dashboard image (wallet RIGHT, active services CENTER, referrals LEFT). Do not leave its photo above or behind submenus. The approved **separate service-detail graphic card** remains allowed in service details; independently configured banners elsewhere require careful existing-spec review.
- Dashboard digits must be clear and consistent English/Latin 0–9; the current zero looks like a dot. Preserve exact money and actual user state. Keep London Blue palette, elegant minimalist professional visual quality.
- Persian native bot text must be clean, attractive, readable, logically RTL, well grouped and bidi-safe. Avoid claims of forced pixel alignment in Telegram classic HTML.
- **Classic HTML is default** for everyone. Rich Messages are explicit opt-in, with /rich and an always-accessible /classic recovery route. Old-client compatibility must not depend on guessing client version or assuming a successful Bot API call implies client rendering.
- Owner regards Premium presentation as **very high priority**: meaningful Premium/custom emoji in titles, Home image caption, section headings and most appropriate Telegram messages; clean quotations/separators as in the owner's 2026-10-14 reference screenshot. Use approved semantic Emoji Registry, owner entitlement and safe Unicode fallbacks.
- More native Telegram colored buttons across relevant screens, but avoid overwhelming visual noise. Official choices are primary/blue, success/green, danger/red, and client-specific neutral; NO invented hex button colors. Meaningful primary calls to action get colors; secondary/back may stay neutral.
- If a required-channel membership check fails after a callback press, use an appropriate Telegram alert/popup via answerCallbackQuery(show_alert=true) with a short Persian instruction and join/recheck path; for /start show a normal readable gate because it is NOT a callback.
- **Installer language (OWNER CONFIRMED 2026-10-14): English ONLY** for the entire server-side installation wizard: prompts, options, Back/Next/Review/Confirm, help text, warnings, errors, progress, summary, logs and test-facing operator messages. **Do not add a language selector, Persian translations or bilingual prompts.** Preserve English throughout reinstall/update/repair paths relevant to the installation experience; this does not change the Persian customer bot or Admin Web. The server installer should have a clean, public-ready guided terminal UI; every question before Apply supports Back/revision, including choices, yes/no, hidden token fields (secrets always hidden), conditional groups. No pretend rewind after irreversible installation steps.
- Fix /etc/caddy/flexvpn.d site access permanently for install/repair/update; user must NOT need to run manual sudo chmod 755 /etc/caddy/flexvpn.d.
- Correct missing Back actions in applicable Admin Web pages, nested routes, overlays and Telegram WebView, with dirty-form safeguards.
- Aim for **200 actively interacting concurrent Telegram users**, evidenced using isolated repeatable tests; not an unmeasured capacity promise. Maintain low CPU/RAM.
- **Keep payment worker's existing 30-second interval unchanged.**
- Preserve card-to-card/SMS-assisted payments, manual review, immutable financial state, idempotency, ledger, refund rules, PasarGuard, membership policy, RBAC/audits, backups, and NEVER charge customer wallet when Admin manually creates a service.

## 3. Issue registry: ALL current owner problems and previous Claude findings

| ID | Severity | Request / defect | Phase | Status |
|---|---|---|---|---|
| U01 | P1 | Installer options/questions appear cluttered; tidy and professional terminal wizard | Q1 | NOT_STARTED |
| U02 | P1 | Back/edit **every pre-apply installer answer**, preserving correct dependencies and secrets | Q1 | NOT_STARTED |
| U03 | P0 | Caddy flexvpn.d permission issue prevents Admin/Payment web panel until manual chmod | Q1 | NOT_STARTED |
| U04 | P0 | Home dashboard image remains visible after switching to unrelated Telegram submenus | Q2 | NOT_STARTED |
| U05 | P1 | Telegram alert/popup when user presses button without required channel membership | Q2 | NOT_STARTED |
| U06 | P1 | Back button missing or broken on some Admin Web pages | Q2 | NOT_STARTED |
| U07 | P0 | Poorly arranged Persian RTL and mixed-language text | Q3 | NOT_STARTED |
| U08 | P0 | Premium emoji insufficient in captions, texts, headings and general native bot | Q3 | NOT_STARTED |
| U09 | P1 | Too few colored Telegram buttons; broader tasteful official styling | Q3 | NOT_STARTED |
| U10 | P0 | Dashboard graphic/English digits, especially zero, unreadable/misaligned | Q3 | NOT_STARTED |
| U11 | P1 | Optional Rich Message mode, reliable classic HTML default and fallback | Q3 | NOT_STARTED |
| U12 | P0 | Slow native inline button/menu responses | Q4 | NOT_STARTED |
| U13 | P1 | Investigate and reduce CPU waste, including payment Web CPU spike | Q4 | NOT_STARTED |
| U14 | P0 | Global DB financial lock/event-loop blocking under concurrent users | Q4 | NOT_STARTED |
| U15 | P0 | Safe, measured 200-concurrent-user operation and no financial regressions | Q5 | NOT_STARTED |

Priority P0 indicates owner urgency, not a confirmed service outage. Reproduce findings before writing any fix.

Prior Claude review issues tracked here for Q4: **V1** pure-Python image rasterizer / GIL; **V2** advisory lock 830009 on every update; **V3** ensure_label read-side locking; **V4** callback acknowledgment late; **V5** repeat channel getChatMember; **V6** synchronous SQLAlchemy under async; **V7** per-request PasarGuard httpx client; **V8** N+1 DB queries; **V9** reupload of media; **V10** new database engine per periodic worker task; **V11** per-subscription asyncio.run and repeat evaluation; **V12** heavyweight/fast healthchecks; **V13** notification outbox polling; **V14** bot DB timeouts missing; **V15** limited runtime observability. All require measured relevance; do not treat code-derived CPU hypotheses as production measurements.

## 4. Existing evidence and measurement baseline (Q0)

**Source verified at main 815594b:**
- backend/src/flexvpn/telegram_bot/ui.py: edit_or_send uses edit_caption when an existing message has a photo. This **retains** old Home media on text navigation; retaining media is distinct from re-rendering it on each click.
- backend/src/flexvpn/telegram_bot/routers/common.py: show_dashboard generates a new home PNG.
- backend/src/flexvpn/telegram_bot/dashboard.py: manual pixel rasterizer and exceptionally small vector zero; benchmark reported by Claude on an unrelated sandbox ~0.40–0.54 seconds CPU per image, NOT measured on owner VPS.
- backend/src/flexvpn/identity.py: link_telegram_identity requests global pipeline_lock on each verified update; backend/src/flexvpn/service_labels.py: ensure_label takes it even if the label already exists.
- backend/src/flexvpn/paid_checkout.py: synchronous DB work inside async functions; membership verification calls Telegram repeatedly.
- backend/src/flexvpn/worker.py: scheduled payment operations every 30.0 seconds; preserve this interval.
- scripts/installer/flexvpn_ops/ui.py + install.py: sequential wizard (ask/confirm/choose) without general Back state.
- scripts/installer/flexvpn_ops/proxy.py: snippet.parent.mkdir(mode=0o755, exist_ok=True) does NOT fix permissions of an already existing directory. Investigate actual Caddy service user, traversal and existing permissions; avoid prematurely claiming this is the only reason for every failure.
- apps/admin/components/layers.tsx: already has history/Telegram BackButton logic; audit affected missing cases instead of discarding the system.

**Owner's production snapshot, not sustained proof:**
bot 0.52% CPU / 242.5 MiB; API 0.20% / 270.9 MiB; worker 0.25% / 634.1 MiB; payment Web **13.89%** / 105.6 MiB; Admin Web 0% / 145.1 MiB; Postgres 0.05% / 78.91 MiB; Redis 1.01% / 9.266 MiB. RAM total 3.7 GiB, available ~1.8 GiB; swap 0; vmstat steal 0 in short snapshots; owner says no intentionally unrelated programs. The CPU-high complaint has **not** been confirmed as sustained or attributed to the bot.

**Q0 acceptance:** collect permission-safe read-only baselines for idle and normal bot activity: per-container/pid CPU, peak memory, process restarts, callback acknowledgment and complete menu p50/p95/p99, event-loop lag, image CPU cost, PostgreSQL lock waits, DB round trips, Telegram API RTT, queue depth, Caddy diagnose, admin navigation audit. Mark each conclusion CONFIRMED_IN_CODE, CONFIRMED_AT_RUNTIME or UNVERIFIED. Do not run disruptive live profiling or load tests without approval.

## 5. Q1 — Installer UX, universal pre-apply Back, permanent Caddy repair

**Q1.1 Public-ready installer (English ONLY; final owner decision 2026-10-14):** redesign terminal presentation, not installer business logic. ALL operator-visible installer texts and step controls must be English. No locale chooser and no Persian/bilingual installer messages. One question per step; concise heading, progress (step/total), concise help, clear defaults, controlled colors on TTY and NO_COLOR/plain narrow SSH fallback, numbered options, error message without repeating huge history. Group sections (instance, Telegram, domains/proxy/TLS, local ports, startup, SMS, PasarGuard, backup). Clean redacted final review/confirmation. Keep noninteractive --answers, --resume, safe abort, independent instances, port-conflict detection, logging redaction, private files, update/uninstall behavior. Test English prompts and navigational controls throughout fresh wizard and revisit flows.

**IMPORTANT CURRENT INSTALLER BOUNDARY (verified from scripts/installer/flexvpn_ops/install.py near run()):** Initial Docker/basic prerequisite package installation may occur **before** the configuration wizard, after a separate explicit consent prompt. The redesign must audit this entire order. Prefer a clearly separated plan/approval boundary, and safely defer package changes until the final explicit Apply if feasible without breaking preflight; otherwise communicate accurately that prerequisite actions were already applied and Back can revise only unanswered/unapplied configuration choices, not undo packages. Never show "Nothing was changed" after prerequisites were installed. Regression-test abort/back after prerequisite consent, --resume, package ledger and unrelated-site safety.

**Q1.2 Back:** support Back and review/edit any prior pre-apply question, including secret and optional conditional input. Preserve non-secret prior answers; secret values must never be printed in defaults/summary/log. Allow replace/keep/cancel for hidden credentials without accidental reuse; revalidate dependent values when switching proxy mode, HTTPS port, domains, certs, ports, PasarGuard or backup. Never imply Back can undo OS/package/container changes after Apply. Handle invalid input, EOF/Ctrl-C, noninteractive and resumable states. Test backtracking through all branches and dependencies.

**Q1.3 Caddy:** reproduce restrictive pre-existing /etc/caddy/flexvpn.d (including mode 0700) and Caddy running as non-root. Validate parent directory traverse rights, managed snippets, systemd user and imported file access. Use secure idempotent *scoped* ownership/mode reconciliation for FlexVPN-owned directory/files, with protection against symlinks/unrelated paths and secrets. Do not recursively chmod foreign paths or expose keys. Validate as effective Caddy identity as well as config syntax, verify both Admin and Payment HTTPS routing; only reload once safe, with rollback if failure. Ensure install/repair/re-run/update correct existing affected installs. Test existing Caddy sites are untouched and no manual chmod needed.

**Q1 GATE:** clean English-only wizard, re-run/repair and realistic existing-Caddy test succeed, both web endpoints work, every pre-apply question editable via English Back/review controls, no secrets displayed or leaked, installer CI green. No production execution without owner authorization.

## 6. Q2 — Media/navigation correctness, membership alert, Admin Back

**Q2.1 Telegram Home media:** Home alone displays the main 3-indicator PNG. For ordinary buy/wallet/account/referrals/support/guides/etc screens use genuinely text-based messages, NOT edit_caption on Home image. Telegram does not simply convert photo -> text via editMessageText; design controlled retire/delete/send or documented allowed alternative while preserving navigation and minimizing message clutter. Keep approved **separate service card graphic** on individual service detail; do not drop deliberately configured banners without checking spec. Test photo->text, text->Home photo, text->service card, back from nested screens, repeated taps, unavailable/deleted messages, caption limit, failure/retry without duplicated posts.

**Q2.2 Channel enforcement:** when pressed callback is disallowed due to required membership, show concise native answerCallbackQuery(show_alert=true) before/while presenting usable join/recheck menu, with exactly-once answer and no repeat spam. On /start (regular Message) show gate; cannot show bot callback popup without callback. Preserve multiple channels, permission checks, fail-closed errors, cache-validity rules and fresh checks at /start, explicit recheck, purchase and renewal.

**Q2.3 Admin Back:** audit all routes, detail pages, sheets, dialogs, form layers, browser history, refresh/deep link and Telegram BackButton in iPhone/Android embedded web. Reuse existing apps/admin/components/layers.tsx and apps/admin/lib/routes.ts, preserve unsaved-change guards, RBAC, nested modal closure and correct parent paths; provide a clear Back where meaningful, never fake Back on root. Screenshot / browser simulated regression suite for owner and restricted permissions.

**Q2 GATE:** dashboard photo nowhere in unrelated native menus; no duplicate ghost media; membership alert and gate behave correctly; Admin Back works consistently in applicable views.

## 7. Q3 — Premium native design, RTL, legible dashboard and optional Rich

**Q3.1 Persian content system:** centralized semantically styled and HTML-escaped message builders; correct mixed Persian/English identifiers, currency, Latin numerals, dates, punctuation, line grouping, headings, separators and whitespace. For regular HTML use only supported Telegram entities: bold/italic/underline/strike, code/pre, spoiler, blockquote and expandable blockquote, links and approved custom emoji markup; do not use unsupported CSS/HTML dir alignment. The screenshot is a *design reference*, not a guaranteed theme/pixel reproduction. Avoid giant boxed blocks that increase clutter; improve Home caption, account, wallet, services, referrals, shop, instructions, payment state, admin bot menus and error states. Test actual display on supported Telegram clients/light/dark and correct RTL at caption limits.

**Q3.2 Premium/custom emoji:** use existing semantic bot emoji registry and user/admin appearance configuration, not hardcoded IDs in domain logic. Owner especially wants Premium icons near Home dashboard **text above image**, major headings, section callouts and most suitable bot messages/inline buttons. Verify bot-owner Telegram Premium eligibility or other supported entitlement and actual IDs; bot itself is not a Premium user. Keep Unicode/readable text fallback when eligibility, client rendering or custom ID invalid. Audit all screens and include coverage/evidence matrix; do not add emoji where it hurts readability.

**Q3.3 Colored buttons:** audit all meaningful native inline/reply controls. Use ONLY official styles primary/blue (major actions), success/green (confirm, positive action), danger/red (destructive), or neutral (secondary, Back/cancel). Make most major actions visibly colored, but do not indiscriminately color all buttons; ensure accessible text and custom emoji icon only where supported/eligible. No arbitrary color hex promises. Test capabilities of pinned aiogram and Bot API, fallback for old clients.

**Q3.4 Dynamic graphic:** keep London Blue, main three cards ordered RTL (wallet RIGHT, active CENTER, referrals LEFT); switch rasterized digits to professionally proportioned, legible English 0–9 (zero is unmistakably zero), consistent spacing and large-number scaling. Real values only, exact money units and explanatory caption. Benchmark current CPU and try bounded exact-state LRU, approved faster library/renderer when justified, precomputed static layers, reuse Telegram file_id, concurrency stampede prevention. Service-detail card remains separate; its time/usage freshness must be preserved. No stale balances and no excessive cache growth. Include synthetic visual regression outputs + time/CPU comparisons.

**Q3.5 Rich optional:** classic HTML default; user opt-in with /rich and return with independent /classic, secure saved preference. Use official sendRichMessage, supported Rich structures/is_rtl where verified; if aiogram lacks support consider a narrow, tested Bot API adapter, NOT broad unnecessary upgrades. Maintain shared business semantics, ID/URL escaping, security/payment actions and existing buttons; Rich must not be required for navigation. When a server-side capability rejection is detectable, fall back once; cannot reliably detect old-client "message unsupported" so /classic must remain independently usable. Avoid Rich complexity/CPU on simple messages.

**Q3 GATE:** synthetic/real-client visual review confirms clean English digits, professional Persian style, Premium emoji where eligible, more well-chosen colored buttons, classic compatibility and opt-in Rich recovery. Measure no latency/CPU regression.

## 8. Q4 — Bot concurrency, backend CPU and measurable speed

Prior Claude R1–R12 must each be revisited, completed when justified or marked DISMISSED_WITH_EVIDENCE (not silently forgotten):

| R | Objective | Critical safeguards |
|---|---|---|
| R1 | Cache dynamic media and Telegram file_id | exact live state, bounded, invalidation, no stale finance |
| R2 | Early navigation callback answer | never swallow show_alert or critical actions |
| R3 | Move blocking DB work off asyncio event loop | Session created/used in same thread; preserve transaction scope/idempotency |
| R4 | Identity fast read and remove unnecessary global pipeline lock | safe concurrent creation, username freshness, per-user locking |
| R5 | Read existing service labels without financial lock | retain unique label creation/mutation protections |
| R6 | Bounded membership cache for safe navigation | fresh /start/recheck/buy/renew, fail closed, invalidate on config update |
| R7 | Profile and simplify healthchecks | retain reliable failure detection, no third-party service harm |
| R8 | Fork-safe worker engine/repeated subscription work/overlap | alerts, backups, provider semantics; payment schedule 30 seconds |
| R9 | Remove measured N+1 reads: emoji, offers, services | authorization/data correctness, tests |
| R10 | Reuse PasarGuard HTTP clients only with proper loop lifetime | TLS, timeout, retry, secret safety |
| R11 | Bounded read-only interactive DB timeouts | no indiscriminate timeouts on financial mutation |
| R12 | Improve logging/DB diagnostics with approvals | privacy; pg_stat_statements/restarts need separate approval |

Revisit prior suspicious S1–S12 (host processes, swap, steal, Telegram DNS/RTT, media fallback, worker overlap, backlog, restarts, vacuum churn, banner size, backup peaks, Celery broker noise). Mark confirmed/refuted/unverified by measurements. Investigate Payment Web one-time CPU 13.89% (healthcheck/Node/startup/real traffic). Preserve all finance and outbox guards. Prefer low-risk changes before global DB/refund changes; run lock contention/concurrent settlement/idempotency tests. Keep **payment beat 30 seconds**, do not hide latency with extra workers, bypass security checks or CPU caps. Measure before/after on same hardware.

**Q4 GATE:** demonstrated reduced interaction latency and CPU where material, no loss of audit/security, no user waiting behind unrelated financial locks, comprehensive regressions green.

## 9. Q5 — Prove 200 active concurrent users and safe release

- Define 200 concurrently active users as distinct synthetic identities issuing overlapping requests, NOT 200 idle subscribers. Use controlled arrival rates and staged 1/20/50/100/200 load with mocked Telegram Bot API, mocked PasarGuard and disposable finance-only fixtures.
- Mixed scenarios: Home, text navigation, service cards, category browsing, callback spam, required-channel gate, slow provider, concurrent DB lock, payment attempts with synthetic data, notifications and Telegram rate-limiting.
- Measure p50/p95/p99 callback ACK and fully visible menu, CPU per service under sustained load, peak RSS, DB pool/locks, event-loop lag, Redis/Celery queues, errors/timeouts, API rate-limit backoffs, image cache hit ratio. Report exact staging hardware and method; separate internal latency and external Telegram delivery. No fake benchmarks or capacity guarantee.
- Suggested goals: navigation ACK p95 under 300ms on healthy network, simple text menu p95 under 1 second in ordinary load, event-loop lag p99 under 50ms, zero duplicate settlements or stale balances. Telegram API limits can delay a full 200-response simultaneous burst; report capacity envelope candidly.
- Re-run existing unit/integration/e2e, installer Caddy tests, browser admin Back tests, real-client manual QA when available; validate provider/financial/SMS/ledger/role gates, backup/restore/update/rollback.
- Stage rollout only after PR/CI review, explicit owner approval, safe backup, deployment plan and rollback instructions. No unapproved live modifications.

**Q5 GATE:** reproducible 200-user results (or measured, acknowledged limitations), full security regression and owner sign-off.

## 10. Per-phase progress ledger (update every task)

| Phase | Current status | Tests/benchmarks | Commit/PR | Open blockers |
|---|---|---|---|---|
| Q0 Baseline & requirements | NOT_STARTED (roadmap only) | Previous owner CPU sample; previous isolated Claude render bench; no staging capacity result | — | Need runtime representative baseline |
| Q1 Installer/Caddy | NOT_STARTED | English-only installer confirmed by owner on 2026-10-14; no implementation tests yet | — | Caddy service-context reproduction |
| Q2 Navigation/membership/Admin Back | NOT_STARTED | — | — | Audit affected Admin routes |
| Q3 Premium/RTL/Rich | NOT_STARTED | — | — | Confirm usable Premium IDs/entitlement, visual/client tests |
| Q4 CPU/concurrency | NOT_STARTED | — | — | Measure sustained worker/Payment Web CPU and lock waits |
| Q5 200-user/release | NOT_STARTED | — | — | Isolated staging environment and owner deployment permission |

**Checkpoint template (mandatory on every handoff):**
- Date; latest main SHA; branch/PR and CI state.
- Active phase + issue IDs and exact requirement Q/F references.
- Proven baseline, changed file paths and implementation notes.
- Test commands/results, unrun/skipped checks and reason; no "passed" without run.
- Performance before/after hardware and methodology.
- Financial/security/backward compatibility checks.
- Remaining defects, blockers, next exact task, rollback/deploy implications.
- Update this table and docs/IMPLEMENTATION_STATUS.md without deleting unfinished items.

**Clarifications BEFORE implementation only if necessary:**
- Installer language: **RESOLVED, owner selected English ONLY on 2026-10-14.** Do not ask again and do not introduce language-selection UI; preserve English throughout server installer, including Back/review/repair messages.
- Premium custom emoji IDs/pack and owner's bot Premium eligibility must be validated; never request secrets.
- Ask for specific missing Admin Back screenshots if code/browser audit cannot reproduce.
- Reference images from the conversation are not in repository; ask for them again only if essential to exact visual acceptance.

End of roadmap.
