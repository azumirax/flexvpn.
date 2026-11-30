# Implementation history (until 2026-11-30)

The detailed status log, kept unchanged as history. The current status is
[../IMPLEMENTATION_STATUS.md](../IMPLEMENTATION_STATUS.md).

## Issue #102: capacity, bounded growth and operations (2026-11-30) — PR open for review on the audit branch; not merged, not deployed

Evidence: [performance/ISSUE102_RESULTS_2026-11.md](../performance/ISSUE102_RESULTS_2026-11.md),
harness `scripts/loadtest/`. Owner decisions 1–10 of 2026-11-29; spec §2.0 amendment (ended
services). Migrations `0044_data_retention`, `0045_service_end`.
- Multi-process bot (`FLEXVPN_BOT_WORKERS`; `bot_cluster.py`, `bot_queue.py`, `bot_plan.py`;
  `tests/test_bot_workers.py`, `tests/test_bot_workers_checkout.py`): 2 workers on 3 cores serve
  57.5 replies/s where one process saturates near 40/s; `single` keeps the original model.
- SQL per reply −17% (`transaction_memo.py`, `tests/test_transaction_memo.py`); Telegram limits
  shared through Redis with one bounded 429 retry (`telegram_bot/rate_limits.py`,
  `tests/test_telegram_rate_limits.py`).
- Bounded provider history and payment-page sessions (`data_retention.py`,
  `tests/test_data_retention.py`): about 962k observation rows to 1,002 in the 10k-customer
  test; evidence rows are never deleted.
- Q45/F22: ended services get up to three reminders and are removed through the provider after
  7 days, never while disabled by an admin, restricted, pending at the provider or still valid
  there (`service_end.py`, `tests/test_service_end.py`); Flex OS settings under Notifications.
- Q54/Q55: after a healthy update, 3 pre-update and 3 pre-restore backups are kept (manual and
  in-use ones never removed), plus the current and previous healthy images
  (`scripts/installer/tests/test_cleanup.py`); `flexvpn watch` alerts on disk, backups,
  containers, workers and backlog (`scripts/installer/tests/test_watch.py`).
- Review fixes (owner request of 2026-11-30): the receiver stops fetching at 10,000 queued
  updates (Telegram keeps the rest; nothing is dropped); one receiver lease per bot guards
  polling, layout changes and the single-process drain; a worker that cannot refresh its
  shard lease exits before the lease can expire; the bot's connection budget is exactly what
  `max_connections` leaves (20 of PostgreSQL's default 100); `auto` memory is the host's
  available memory minus a quarter of its total; a failed tap whose alert cannot show is
  reported in the chat; a stalled Redis no longer holds a reply (2 s, then in-process limits).
- Open: about 50 ms p95 queue wait with workers; about 30 s to the first reply after the bot
  container is killed (leases); expired services are polled until removal (item 64 replaced by
  automatic removal; items 31/32 cancelled; item 81's hardware limit accepted, owner
  decisions of 2026-11-30); 100k customers and other hardware not tested.

## Resource use and long-term stability review (2026-11-29) — merged (PR #103, `60320f0`); not deployed

Evidence: [performance/LOAD_AND_STABILITY_2026-11.md](../performance/LOAD_AND_STABILITY_2026-11.md),
harness `scripts/loadtest/`. No migration and no change to business, financial or UI behaviour;
no Q/F ID (non-functional work).
- Stack CPU per reply −12% to −26%: pinned aiogram response models
  (`telegram_bot/response_types.py`, `tests/test_bot_response_types.py`).
- brand_guard: pre-check, skeleton fold and linear protected-span scan. The polynomial regex is
  removed; results are pinned equal to the old regex
  (`tests/test_brand_guard_performance.py`).
- Measured on synthetic data with a mock Bot API:
  - 1–1,000 simulated users and a 70-minute soak with no leak trend.
  - 1k/5k/10k customers with no size effect.
  - Crash, freeze and Telegram-outage recovery with no manual restart and a balanced ledger.
- Open, owner decisions: provider poll history grows by about 318 KB per active service per day
  and deletes are blocked by design; the bot's single-process ceiling is about 35–39
  replies/s; there is no low-disk or backup alert (see §8 of the record).

## Public-release security audit (2026-11-28/29) — rewritten history prepared on the audit branch; `main` moves to it in one owner step; not deployed

Evidence: [PUBLIC_RELEASE_CHECKPOINT.md](PUBLIC_RELEASE_CHECKPOINT.md) §7–§8,
[SECRET_SCANNING.md](../SECRET_SCANNING.md), benchmark record
`payment-auto-approval-benchmark/2026-11-29-public-release/`. No migration, no business-logic
change; no Q/F ID (release hygiene). The status headings below were corrected to the merges on
`main` (PRs #85, #87, #88, #91, #92, #94, #97, #99).
- History rewritten: private test-panel hostname, personal author e-mails and development-session
  links removed from every commit (private backup of the original history kept off GitHub);
  the superseded branches are deleted in the same owner step that moves `main`.
- `e2_live` takes the approved test origin from private configuration (dual approval).
- Secret scan (gitleaks), dependency audit (pip-audit, npm audit) and installer lifecycle
  workflows (the lifecycle runs on installer changes to `main` and on demand: interrupted and
  resumed install, maintenance, backup/restore, update, migration, purge on Ubuntu 24.04 and
  22.04); installer CI negative assertions made effective.
- Dependencies and base images updated; no known Python or npm vulnerability.
- First-install guide: [installation/FIRST_INSTALL_UBUNTU_24.04.fa.md](../installation/FIRST_INSTALL_UBUNTU_24.04.fa.md).
- Backend suite: 2,464 passed plus the 11 backup tests that need a PostgreSQL 17 client
  (`pg_dump`/`pg_restore` 17; CI installs it, without it they skip), 0 failed.
- Not verified live: real DNS/ACME, Telegram clients, PasarGuard, bank SMS and payments.

## Issue #98 — success reactions (free test, service ready, purchase, referral reward, ticket) — merged (PR #99, `9641d1c`); not deployed

Evidence: `backend/tests/test_issue98_reactions.py` (mocked Telegram, real PostgreSQL); design
and limits in [TELEGRAM_PRESENTATION.md](../TELEGRAM_PRESENTATION.md#success-reactions-issue-98).
No migration, no new dependency, no business-logic change; no Q/F ID (UX refinement).
- `setMessageReaction` with `is_big=True` once per new event: ❤ test ready, 🎉 service ready,
  ❤ purchase paid, ❤ referral commission credited (all on the existing notice, after it is
  recorded as sent), 👍 on the customer's new-ticket message after the ticket is stored.
- Best effort: refusals, flood, timeouts and deleted messages never affect the operation.
- Not verified live: whether Telegram accepts reactions on the bot's own messages in a private
  chat (four of the five targets), and how iOS/Android render the big animation.

## Issue #95 stage 2 — ready notices, order history, Home title, Rich default, Home image — merged (PR #97, `7dfa4ce`); not deployed

Evidence: `backend/tests/test_issue95_stage2.py`, `test_live_provisioning.py` (manual service).
No migration, no new dependency.
- Ready notices: purchase, renewal, gift (buyer without service details) and test were already
  provider-confirmed outbox notices; an Admin-granted free service now sends
  `customer.manual_ready` (service_ready copy, «مشاهده سرویس») once the panel confirmed it.
- History list: one summary per item with a status mark (موفق / در جریان / نیازمند پرداخت /
  ناموفق) and numbered detail buttons; paging, filters, details and way back unchanged.
- Home title: Admin «عنوان داشبورد», else the one active required channel, else the brand,
  else «داشبورد»; also the image title and cache key. Rich default for new customers on.
- Home image: a Home screen already showing the identical image only edits caption/keyboard.
- Not verified live (real Telegram clients).

## Issue #95 stage 1 — membership, navigation, gifts, renewal codes, admin tests, refresh — merged (PR #96); not deployed

Owner decisions recorded in spec §6.5. Evidence: `backend/tests/test_issue95_bot.py`,
`backend/tests/test_renewal_codes.py`, existing bot suites. No migration, no new dependency.
- One membership path: `require_membership` raises `MembershipRequired`; every customer bot
  action that reaches it runs through `routers/common.member_call`, which re-verifies a lapsed
  check once (Telegram only then) and retries, shows the gate to non-members and a retry notice on
  Telegram failure (`check_telegram_membership`, fail-closed). Covers buy/checkout/pay, gifts,
  renewal codes, refresh, link/QR/guide, auto-renew, rotation, deletion, top-up, transfer, tests.
- «بروزرسانی» works after cache expiry; ownership, throttle and coalescing unchanged.
- Gift recipient: the buyer's membership is no longer reported as "recipient not found"; invalid
  input and self-gift have their own messages; unknown/unavailable stay one generic answer.
- Renewal codes consumed at settlement only; double payment refused (concurrency test).
- Owner/`trials.manage` admins: unlimited independent self-tests (audited allowance records).
- Navigation: rejected-payment notice has «منوی اصلی»; one-tap and reason decisions end with
  «صف بررسی پرداخت‌ها» and «منوی مدیریت»; the reason prompt's «انصراف» works (it used to be
  cleared by the navigation middleware and always said "expired"); stale keyboards without an
  exit get «منوی اصلی»; admin text steps never end silently. IDs: Q01 (channel gate), Q15, Q31, Q43, Q46.
- Not verified live (real Telegram clients, production data).

## Issue #93 — zero internal-name leakage in visible output (spec §1.6) — merged (PR #94, `43acda3`); not deployed

Owner directive of 2026-11-10 (P0). Audit and evidence: [P5_PART3_BRAND_AUDIT.md](P5_PART3_BRAND_AUDIT.md).
- Confirmed leaks fixed at their source: Admin Brand page help/dialog copy; server-manager
  `bot test-message`/`switch-bot` and installation test messages (the only sender,
  `telegram.send_message`, now refuses the name); service labels generated from a TestOffer or
  plan name that spells it («تست FlexVPN» → «تست»), stored labels shown without it.
- Display rule: no saved brand (or an older saved internal name) shows «فروشگاه» / «داشبورد» /
  «پرداخت» / «مدیریت»; the name can no longer be saved as brand, wordmark or description (Admin,
  API, installer); profile sync refuses it; older bootstrap files still load.
- Shared detector `brand_guard.py` (+ Admin, payment and installer copies, 75 shared vectors);
  bot Telegram guard `telegram_bot/visible_guard.py` on every request (also Rich messages);
  scrubbed texts, templates, descriptions, checkout title, Admin lists; neutral Admin help,
  download names and backup captions; owner-run `python -m flexvpn.brand_cleanup`.
- Tests: source audit without visible-copy exemptions (`test_p5_part3_brand_audit.py`), rendered
  crawls of every reachable bot route in Classic and Rich, customer and owner, unconfigured
  (guard off) and legacy data (guard on), every handler's error/fallback states, gates
  (`test_issue93_bot_crawl.py`), guard/regression/legacy/cleanup (`test_issue93_brand_guard.py`),
  `scripts/installer/tests/test_visible_text.py`, Admin and payment web tests. IDs: Q01, F09.
  Open: real Telegram client display check; the owner decides on cleaning stored data.
- Owner clarification (exact Admin names): plan/TestOffer field on service screens (also test
  services), automatic labels follow Admin renames (customer-chosen labels kept, history
  versions unchanged), new Admin names/texts naming the project refused with `internal_name`
  (catalog, TestOffers, bank names, bot texts, templates, support/guides/channels, maintenance,
  broadcasts incl. the bot's copy preview). Tests: `test_issue93_exact_names.py`.

## Bot Home image (Stage 6D) — owner-approved graphite design (spec §1.5) — merged (PR #92, `de2cc27`); not deployed

Owner request of 2026-11-10: implement the attached approved reference as the real Home image,
text about 5–8% larger. Branch `claude/jolly-darwin-ojm3nz`.
- Renderer `backend/src/flexvpn/telegram_bot/dashboard.py` (`DASHBOARD_VERSION` 3): 1280×720
  PNG, geometry in the reference's pixels, text ×1.06. Persian text is shaped with HarfBuzz
  (`uharfbuzz`) and rasterized by Pillow (`pillow`), both new backend dependencies, with the
  bundled Vazirmatn UI Regular/Bold (`telegram_bot/assets/`, OFL, converted from the payment
  Mini App's v33.0.3 files). Latin digits only.
- Data unchanged: wallet (toman, exact), active services and referrals from
  `BotDomain._dashboard`. The reference's weekly referrals, near-renewal count, monthly usage
  and nearest renewal are not read; those rows point to «سرویس‌ها» instead. The image title is
  `DashboardView.brand` (the configured brand name; internal or undrawable names show
  «داشبورد»), part of the Photo cache key. Caption and menu unchanged.
- Docs: spec §1.5, `DESIGN.md` «Bot Home image», reference
  `docs/assets/telegram/dashboard-reference-20261110.png`, samples `dashboard-*.png` and the
  Stage 5.5 Home previews regenerated, `TELEGRAM_PRESENTATION.md`, brand audit.
- Tests: re-approved pixel goldens and CPU bound (`test_p1_performance.py`), Latin digits /
  hollow zero / HarfBuzz shaping / bidi runs (`test_p2_telegram_ux.py`), brand title and
  internal-name fallback (`test_p5_part3_branding.py`), brand audit allowlist. IDs: Q05, F04,
  F12 (Home image part). Stage 6D is complete with this change; open: only the real Telegram
  iOS/Android display check (Stage 7).
- Integration and packaging checks: branch merged with `main` (Admin Stage 6B, #91); the CI
  installed-wheel step now renders a Home image outside the checkout (proves the bundled fonts
  ship). `Dockerfile` needs no change (`uv sync --frozen` installs the new dependencies from
  `uv.lock`; Pillow and uharfbuzz ship manylinux wheels, no system fonts or libraries).
  `docs/phase4a_dashboard_preview.svg` and `render_preview_svg` are the historical London Blue
  Phase 4A artifact: unused at runtime, kept frozen and labelled, not restyled.

## Issue #89 — Stage 6B (Admin redesign and missing Stage 6 controls) — merged (PR #91, `2d2cf4b`); not deployed

Owner: first attempt (a recolour over the old layout) rejected on 2026-11-09; the new console
direction approved at the design gate the same day, then the full rollout requested.
- **Console design on every page (63 pages incl. the new `/gifts`, `/gifts/[id]`):** workspace rail
  + context panel (desktop), compact header + floating dock + navigator sheet (phones),
  mastheads, ledgers, fact strips, segmented views, settings groups with a sticky save bar,
  master–detail desks, one inverted slab per screen (`components/shell.tsx`,
  `components/console.tsx`, `app/console.css`). Bespoke compositions: `/`, `/payments`,
  `/payments/[id]`, `/customers/[id]`, `/banks`, `/wallet-settings`, `/wallets/[id]`, `/gifts*`,
  and after review `/sms`, `/providers`, `/catalog`, `/support`, `/reports`, `/finance-settings`
  (index tabs + panel desks, ledgers, setting groups; requests and permissions unchanged);
  every other page renders its existing structure through the shared primitives and structure
  rules. Old shell CSS removed. Status per route: `apps/admin/tests/coverage-status.json`.
- **Latin digits in data:** `latinDigits()` + a display-only DOM layer (`components/latin-digits.tsx`)
  show Persian/Arabic-Indic digits inside plan names, customer and backend text as 0-9; form
  fields, stored values and backend-checked source strings (`// backend-exact` in
  `lib/permissions.ts`, `backend/tests/test_payment_decisions.py`) are untouched.
- **RTL numbers:** sizes (`formatBytes`, GiB/MiB), dates (`dateTime`) and counters/pairs (`ratio`)
  are wrapped in Unicode isolates; payloads and stored data unchanged. `tests/stage6b-bidi.mjs`
  scans every page at 1440 and 390 px: 0 findings.
- **Missing Stage 6 controls (existing APIs only):** G5 wallet-credit reversal, G8 trial grant and
  reset history, G9 media archive filter / restore / inline rename, G12 refund receipts and
  provider operations by every API status with event history (`/providers`, per service on
  `/services/[id]`), G13 gift orders (route `/gifts`, `gifts.read`), 5E chat retention,
  editable bank key. Dialogs now separate "not ready" from "in progress" (`ConfirmDialog.disabled`).
- **Fixes found by the review round:** reloading the same resource keeps an open dialog mounted
  (`useLoad` `refreshing`; the stale-409 explanation was hidden, also on `main`); Mission Control
  shows a read error instead of crashing on an unexpected support-summary body.
- **Verification (local, Chromium against the production build and a synthetic backend; not a
  real device or Telegram client):** action inventory vs the old `main` build — 61/61 old pages,
  0 baseline actions missing, 13 explained moves (`tests/stage6b-inventory-*.json`);
  `stage6b-workflows` 12/12; `stage6b-regressions` 18/18 (cards, SMS mappings, catalog, roles,
  panels: confirmations, exact payloads, CSRF/Idempotency-Key, stale 409s, read-only roles);
  `stage6b-bidi` 0 findings; `flex-os-visual` 1726/1726; `b2b-visual` 274/274; `b3-visual`,
  `p5-part3-visual` and `stage6b-gate` pass; layout sweep 1134 renders (63 pages ×
  320/360/375/390/430/768/1024/1280/1440 × light/dark) and 756 renders for six restricted roles
  (390/1440), no overflow or console error. `npm run test --workspace=@flexvpn/admin`,
  `test:bff` (payment), lint, typecheck, build and the docs link check pass. Backend unchanged;
  `test_payment_decisions.py` (admin/backend string parity) passes locally and in CI.
  Per-control evidence and what is only present, not exercised: `docs/ADMIN_STAGE6B_COVERAGE.md`.
- **Not verified:** real Android/iOS Telegram clients and physical devices (Stage 7); real
  PasarGuard panels, SMS devices and bank data (never touched; synthetic backend only).

## Issue #89 — design «Signal», Latin digits and the payment Mini App redesign — MERGED (PR #90, `main` `e63e23a`); not deployed

Owner decisions of 2026-11-09 in Issue #89: design B «Signal» approved (D3), Latin digits `0-9`
in both Mini Apps, then D4 and the payment Mini App implementation with a PR (no merge, no
deploy). Branch `claude/flexvpn-ui-redesign-d1-d2-tyu63n`.
- Docs: `PRODUCT.md` (D1), `DESIGN.md` (D4, normative tokens and components),
  `FLEXVPN_SPEC.md` §1.4 (design and digit amendment; §1.2 and §4.6 marked),
  `docs/archive/ROADMAP_20261101.md` (stage order).
- Payment Mini App (`apps/payment/app`): `page.tsx` presentation rewritten to Signal;
  `globals.css` tokens for light/dark following Telegram `colorScheme`/`themeChanged`
  (system scheme outside Telegram); `signal.tsx` icons and dot-matrix glyphs; `layout.tsx`
  self-hosted Vazirmatn UI (OFL, `app/fonts/`) and a pre-paint theme script; `amounts.ts`
  formats with `en-US` (`4,850,370`, toman `50,005.1`), copied values unchanged.
- Warning (Issue #89 §3): modal sheet over a dimmed, blurred page (solid fallback), page behind
  `inert` and scroll-locked, focus moved in and out, four points, «متوجه شدم» `aria-disabled` with
  the server's `remaining_seconds`; a refused acknowledgement re-reads the server timer. The
  amount and card are not rendered until acknowledged.
- Unchanged: APIs and BFF routes, session/`initData`, acknowledgement and receipt eligibility,
  polling and resume refresh, amounts and copy values, payment modes, backend.
- Tests: `apps/payment/tests/amounts.test.mjs` (Latin digits, no `fa-IR`, exact copy values,
  warning semantics); `test:bff`, lint, typecheck and build pass locally. Browser QA with
  synthetic API responses (not committed): every state at 320/360/390/430 px, both themes, no
  horizontal overflow, no Persian digits, copy values `4850370` / `6104338912067745`.
- Review fixes (PR #90): the manual-mode warning no longer implies approval (exact amount,
  receipt, admin review, result in the bot, approval not guaranteed); at the deadline the page
  hides the amount, card, copy and normal-receipt actions and refreshes the server state once
  with bounded retries (`app/deadline.ts`; a file picked after the deadline is not sent); the
  customer never sees the internal project name: a missing, failed, invalid or internal brand
  shows «پرداخت» in the header and title (`app/brand-name.ts`); digits in backend text (bank,
  recipient, title, reason, errors) are shown as Latin. Tests: `tests/brand.test.mjs`,
  `tests/deadline.test.mjs`, `tests/amounts.test.mjs`; `backend/tests/test_p5_part3_brand_audit.py`
  allowlist updated.
- Copy refinement (PR #90, owner wording): payment page «اطلاعات پرداخت آماده‌ست»; warning
  «قبل از واریز، این نکته‌ها رو بخون» with four new points and «خوندم، متوجه شدم»; receipt
  «رسیدت با موفقیت ثبت شد» / «در انتظار بررسی پرداخت» in both modes (spec §1.4); accepted
  «پرداختت تأیید شد!»; rejected «رسیدی که فرستادی تأیید نشد» (resubmission offered only when the
  server allows it, no «pay again» wording); calmer expiry, late-claim, upload and session
  messages. Copy only; tests in `tests/amounts.test.mjs`.
- Requirement IDs touched: Q05, F04, F05, F09, F14 (payment Mini App part), F16 (presentation of
  the existing acknowledgement). Not done: Admin (Stage 6B, keeps its current look and digits),
  dynamic image (6D), real Telegram iOS/Android device checks (Stage 7).

## Issue #84 — switch the installed bot to a different bot from the CLI — merged (PR #88, `cf0965e`); not deployed

Owner decision of 2026-11-09 (implementation + PR; no deploy and no switch on a real server).
- `sudo flexvpn bot switch-bot` (`scripts/installer/flexvpn_ops/cli.py`) and backend
  `bootstrap --switch-bot` (`switch_bot` in `backend/src/flexvpn/bootstrap.py`); the token is read
  hidden, passed on stdin only and redacted. `getMe` and a test message to the owner run before
  any change; on failure the owner is told to press `/start` in the new bot. Only the token in
  `bootstrap.json` and `bot_id`/`bot_username` in the instance manifest change; only `api` and
  `bot` restart; a refused write or a bot that does not start keeps or restores the previous
  token. `rotate-token` keeps refusing a different bot. No schema or data change.
- Start confirmation (PR #88 review): `health.wait_bot(since=, username=)` counts only logs
  written after the restart by the new bot's username, and a stopped bot container is never
  success. A failed manifest save after the restart restores the previous token and manifest
  (memory and file) and restarts only `api` and `bot`; a failed rollback is reported as such.
- Tests: `scripts/installer/tests/test_switch_bot.py` (fake Telegram and Compose),
  `backend/tests/test_bootstrap.py` (switch, refusals, stdin without echo, rollback) and
  `backend/tests/test_customer_payment_sessions.py` (Mini App initData signed by the new bot).
- Not covered: restoring a backup made before the switch brings back the previous bot identity.

## Issue #86 — Stage 5.5 native bot UX refresh and referral notices — merged (PR #87, squash `a682a3a`); not deployed

Owner-approved Issue #86 plus the owner's clarifications of 2026-11-08 (spec §1.3). Q04/Q07/Q08/
Q43/F13 (native RTL screens, few edited messages, official button styles, buy on top), Q15
(free test: never bypassed), Q38/F20 (referral notices), Q42 (numeric ID). No change to sales,
prices, wallet, ledger, commission amounts, refunds, payments, PasarGuard or RBAC.
- Shared layout: no drawn separators in classic HTML or Rich (`presentation.render_html`,
  `render_rich`; the automatic title rule and Rich divider are gone, `Rule` is spacing only).
- Home: buy (primary) · services | wallet · free test (success, always shown) · orders | support ·
  «امکانات بیشتر» (`menu:more`: account, referrals, guides, quick top-up when enabled, admin entries
  only for authorized users). Free-test screen explains «already received» / «none active»
  (`BotDomain.test_offer_status`, display only). Account ID: `<code>` + one `copy_text` button
  labelled with the ID; old `account:copy` still answers.
- Services: link/QR, renewal (legacy: «خرید پلن جدید», never renewal — `ServiceView.renewal_closed`)
  and refresh first; «تنظیمات سرویس» (`svc-set:`) keeps rename, link change, history,
  auto-renew, gift code and delete. Equal-choice lists are neutral. Rich adds services list and
  detail, service history, wallet history and the order/payment history list.
- Referral notices (`referral_notices.py`, migration `0043_stage55_bot_ux`, unreleased):
  `referral.joined` is enqueued once per referee at first onboarding after the membership gate;
  `referral.earned` (unchanged payload, pinned by the settlement trigger) is confirmed against
  the credited `referral_commissions` row via its deduplication key and skipped after a
  finalized refund. Each referrer has one `invite` and one `commission` window (fixed 60
  minutes from the first event); events are counted once in `referral_notice_items` inside the
  delivery start transaction; the window message is edited, replaced once if deleted; claims
  serialize workers; crashes leave totals intact and never resend an uncertain message.
- Rich first login (`first_login_preview`, `richpv:ok` / `richpv:classic`): behind
  `FLEXVPN_TELEGRAM_RICH_DEFAULT_NEW_CUSTOMERS` (default on since Issue #95; `false` disables).
  Durable claim and decision columns on `telegram_presentation_preferences`; sample deleted after the decision;
  rejection → classic at once; existing preferences untouched.
- Evidence (local, loopback PostgreSQL 16, synthetic data): `backend/tests/test_stage55_bot_ux.py`
  plus the updated menu/presentation/service tests (`test_p5_part3_menu.py`,
  `test_p2_telegram_ux.py`, `test_phase4a_bot.py`, `test_phase4b_bot.py`, `test_phase6_bot.py`,
  `test_admin_console.py`, `test_p5_callback_matrix.py`) and the migration head bump;
  `apps/admin/tests/admin-web.mjs` (template labels), `scripts/installer/flexvpn_ops/notification_metrics.py`
  (`referral.joined` in the delivery metrics list).
- Verification supplement: refunds before (never counted) and after (no recount, no resend) the
  commission notice, open/rejected refunds, rejected edits (recorded `failed`, counts kept),
  two concurrent workers, a re-claimed outbox lease, end-to-end Rich preview with and without
  the chat cleaner (`tests/bot_harness.py` answers `sendRichMessage`), every onboarding and
  classic fallback path, and the 0042 → 0043 upgrade with existing preferences
  (`backend/tests/test_stage55_migration.py`). Synthetic previews of 32 screens:
  `docs/assets/telegram/stage55/` (`backend/tests/stage55_previews.py`).
- Open: no real Telegram client was used (iPhone label fit, ID copy, Rich services/history and
  the Rich preview on iOS/Android/Desktop and older clients); the previews are approximations,
  not client screenshots. The Rich default must stay off in production until that check.

## Issue #83 — PasarGuard compatibility without a version lock — merged (PR #85, `2a5f02c`); not deployed

Owner requests of 2026-11-04 (implementation + PR, then the owner revision of the issue that
replaces the version allowlist; no merge, deploy, production setting or production panel action).
Q17/Q18 (provider boundary, several connections), F22 (renewal writes keep every safeguard).
- Root cause fixed: `PasarGuardAdapter.health()` accepted only `5.4.1`, so a panel update made
  «بررسی اتصال و به‌روزرسانی گروه‌ها», checkout verification and every write fail with
  `unsupported`. The version is now metadata only; reads are judged by strict schema validation.
- No version gate (owner revision): the `WRITE_TRUSTED` allowlist, `require_write` and
  `write_unverified` are removed. Writes run normally on any version; only a real outcome on one
  connection (400/422 rejection, 403 scope, contract-mismatched write response) restricts that one
  capability there (a create the panel rejected: only that plan version, the group's other plans
  keep selling;
  `provider_compatibility.restricted`), checked before a pending operation
  starts, before paid dispatch records, before service deletion and in checkout (that plan only).
  It lapses on another reported version, a new `ADAPTER_CONTRACT`, another origin/slot/key or a
  later success; an admin can clear it (audited). One deduplicated admin notice per restriction.
- Group sync is separate from the API check (own attempt/success/error/count). After a complete,
  successful sync a missing group gets `removed_at` (row kept), leaves selectors and the bot's plan
  list, and stops only its own plans; one notice per removal and per return; admin plan/mapping
  disables are never changed; history, services and orders are kept.
- Per-connection status (`0042_provider_compatibility`, unreleased, corrected on this branch):
  version and previous version, attempt vs. last success, sanitized codes, stale/invalidation by
  origin/slot/key revision (48-bit HMAC, never the key)/version; automatic checks hourly with
  jitter, a short guard after a new version/rotated key/real write failure, backoff, one
  connection at a time. 403 → `missing_scope` separate from 401; 429 honors `Retry-After`.
- Upstream review by hand (v5.4.1 → v5.5.0/v5.5.1 → v5.6.0, latest release): no adapter change
  needed for the endpoints used (`docs/PASARGUARD_CONTRACT.md`, "Upstream source review").
- Evidence (local, synthetic transports, loopback PostgreSQL): `backend/tests/test_issue83_compatibility.py`
  (5.4.1, 5.5.0, 5.5.1, 5.6.0 shapes; write success, rejection, uncertain; group removal across two
  panels with the same group ID; key rotation; money paths), `test_pasarguard.py`,
  `test_provider_mutations.py` (403 code), `test_issue78_providers.py`, `test_issue78_migration.py`
  (0042 round trip and guarded downgrade), `apps/admin/tests/admin-web.mjs`,
  `scripts/installer/flexvpn_ops/notification_metrics.py` (new notice types).
- Open: no live panel was tested (by design: no write test on production); the 5.5.x/5.6.0 write
  contract is source-reviewed and fixture-tested, not tested on a real panel of those versions.

## Issue #78 — delete, replace and restore (spec §6.4) — PR 1–4 (R1–R11) MERGED (PRs #79–#82); not deployed

Owner's execution message of 2026-11-03 authorized the four Issue #78 PRs, their merge after green
CI, and closing the issue once every criterion holds; no deployment. Design:
[ISSUE78_DELETE_REPLACE_DESIGN.md](ISSUE78_DELETE_REPLACE_DESIGN.md).

**PR 1 (#79, `main` `c08adef`) — payments and SMS (R1–R5, G1 and G2 screens), migration `0038_payment_sms_removal`.**
- Shared pattern: `flexvpn/removal.py` (plan, `expected_outcome` check, SAVEPOINT delete reported as
  `removal_dependency`, post-commit file cleanup that re-checks references) and
  `apps/admin/components/remove-dialog.tsx` (plan, Persian outcome, reason, stale reload).
- R1 cards: deleted only without attempts, SMS results, accepted payments, reconciliations, route
  changes or a mapping with history (details file deleted after commit); otherwise archived:
  inactive, not payable, mappings untouched so issued attempts keep matching. The trigger keeps an
  archived card inactive and allows DELETE only of an inactive, not payable, never replaced card.
  Restore leaves it inactive; re-registering an archived number returns `destination_archived`.
- R2: «اصلاح نام صاحب کارت» and «جایگزینی با کارت جدید» on the card list (G1 backend unchanged).
- R3 phones: deleted only if never connected (no event, ping, incident or mapping with history),
  with the signing key; otherwise archived (disabled, its enabled mappings disabled, webhook
  refused); re-enrolled only with a different key, mappings staying off.
- R4 parsers: deleted with senders only without SMS events; otherwise OFF and archived; saving again
  restores it in SHADOW or OFF only (`parser_shadow_required`).
- R5 mappings: deleted only without route change or matched SMS; otherwise disabled and archived
  (never matches); saving the same route restores it. «انتقال/کپی نگاشت» (G2) on the mapping list,
  including an archived card as the source once `receiving_open` is false, never as the target.
- Lists exclude archived rows unless `include_archived=true` (filter «فعال | غیرفعال | بایگانی»);
  pickers never offer archived or replaced cards or archived phones.
- `payment_matching.py` and the quote path are unchanged (no benchmark needed).
- Evidence: `backend/tests/test_issue78_payment_sms.py` (12 tests, including the foreign-key
  coverage check and the API contract), `backend/tests/test_issue78_migration.py`; payment/SMS
  regression set (353 passed locally); `apps/admin/tests/admin-web.mjs`. IDs: Q48, Q50, Q52, Q54
  (Admin completeness, audit). Not deployed.

**PR 2 (#80, `main` `055ba89`) — catalog (R6–R8, G11), migration `0039_catalog_removal`.**
- `protect_catalog_record` (full text): categories and products may be deleted (foreign keys refuse
  history), a version only while not current; archived → disabled is the only change of an
  archived category or product (a product only while its category is not archived); a product
  moves category unless it or the target is archived; a non-current version may become
  `archived` and is never selected again. `protect_phase2c_record` allows deleting a provider
  mapping no subscription term names.
- R6: an empty category is deleted, else archived (no cascade); restore → disabled.
- R7: a product without versions, orders, offers, stock or sale health is deleted, else archived;
  restore → disabled, refused (`category_archived`) while its category is archived; «تغییر دسته»
  (`POST catalog/products/{id}/category`, `product.moved`) leaves orders and versions untouched.
- R8: a never-used version (and its mappings) is deleted, else `availability=archived`; removing
  the current version first withdraws it (product disabled until another is selected); no
  version restore, «انتشار نسخهٔ جدید با همین مشخصات» pre-fills the form instead.
- Lists hide archived rows unless `include_archived=true`; «بایگانی دائمی است» is gone from the
  screen. `test_catalog.py::test_no_catalog_hard_delete` now asserts the new rule (rows with
  history are refused by foreign keys; the current version by the trigger).
- Evidence: `backend/tests/test_issue78_catalog.py`, `test_issue78_migration.py` (0039); catalog,
  checkout and selection regression tests; `apps/admin/tests/admin-web.mjs`. IDs: Q48, Q50.
  Not deployed.

**PR 3 (#81, `main` `a95feb5`) — admins and roles (R10, R11, G4 screen), migration `0040_admin_removal`.**
- R10 (`components/role-editor.tsx`, `lib/permissions.ts`): «انتخاب همه» / «لغو همه» for the whole
  list and per group pick only codes the admin holds, `global` when held globally, otherwise
  `own` (scopable codes); a single tick follows the same rule (the old always-`global` bug);
  counter «n مجوز از m انتخاب شده». The backend `_holds` check is unchanged.
- G4: «بایگانی» / «بازیابی» with an archive filter on the roles page; an archived role is
  read-only in the editor and absent from pickers.
- R11: `admins.removed_at` (`ck_admin_removed`). `POST admins/{id}/remove` (owner, self and
  stronger admins blocked) deactivates, revokes sessions, drops roles, releases the admin's
  customers (`customer.assigned` per customer) and open tickets (`unassigned` event), then
  records `admin.removed`. A removed admin is listed only with `state=removed`, cannot be
  reactivated (`admin_removed`), and «افزودن ادمین» with the same Telegram ID reuses the row with
  only the roles chosen then (`admin.restored`).
- Evidence: `backend/tests/test_issue78_admins.py`, `test_issue78_migration.py` (0040); admin,
  access, session and support regression tests; `apps/admin/tests/admin-web.mjs` (select-all,
  own scope). IDs: Q47, Q48, Q53, Q54. Not deployed.

**PR 4 (#82) — PasarGuard (R9), migration `0041_provider_connections`.**
- Schema: `provider_connections.new_services` (backfilled from `enabled`) and `archived_at`;
  `uq_active_pasarguard_master` becomes `uq_pasarguard_new_services`; `uq_provider_secret_slot`;
  append-only `provider_connection_endpoints` and `provider_cutovers`; `cutover_fulfillment_holds`
  (decided once); `product_copies` (one copy per source version and profile);
  `protect_phase2c_record` allows deleting a connection or group (foreign keys guard history).
- Secret slots: `provisioning.SECRET_SLOTS` (slot 1 `secret://pasarguard/e2-test` with the original
  variables, slots 2 and 3 `secret://pasarguard/panel-N`); the key is used only for its slot's origin;
  `GET providers/secret-slots` returns slot numbers, never a key or secret reference (the
  connection view names only its slot number). Installer `config set-pasarguard|clear-pasarguard
  --slot 1|2|3`, `config show`/`provider` list every slot, compose files carry the new variables.
- Operation A: `POST providers/connections/{id}/endpoint` requires the slot to carry the new origin
  and proves the same panel (health, every used group, up to three accounts' username, ownership
  marker and group); the old address is recorded and `provisioning.same_panel` replaces raw
  endpoint equality in provisioning, polling, links, paid fulfillment, paid mutations, deletion and
  the frozen-selection check, so orders, renewals and queued work continue. The unguarded
  details edit of a used connection returns `endpoint_change_requires_verification`.
- Operation B: a new connection starts enabled but not taking new services; `GET …/cutover`
  previews services, unpaid and undelivered orders, auto-renew, renewal plans and test offers and
  blocks a target without a sellable plan or slot; `POST …/primary` switches in one serialized
  transaction with a `provider_cutovers` row. «کپی پلن‌ها به این پنل» creates separate disabled
  products/versions mapped to the new profile (no PasarGuard user, stock or reseller price copied;
  duplicates refused).
- Gates: new purchases (bot plan list, checkout selection, order creation), trials, gifts and admin
  manual services only on the primary; `orders.require_renewal_group` raises `LegacyRenewalClosed`
  («پلن فعلی دیگر قابل تمدید نیست؛ لطفاً از پلن‌های جدید خرید کنید.») for any renewal, gift or code
  renewal and auto-renew of a legacy service; `renewal_codes` issues no gift code for a legacy
  service and an earlier code no longer resolves; the bot shows the message with «خرید سرویس» on
  the renewal, gift-code issue and gift-code payer screens; auto-renew stops before any charge with
  one `auto_renew.legacy_renewal_closed` notice (button «خرید پلن جدید»). Readiness reason
  `connection_not_primary`.
- Cutover review: `paid_fulfillment.hold_for_cutover` holds a paid order frozen on a non-primary
  connection with nothing sent to the panel (separate queue, one critical admin notice, the
  existing "no need to pay again" customer notice); `POST providers/cutover-holds/{order}/deliver`
  creates one manual service on the new panel for the beneficiary (customer confirmation for
  weaker terms or a renewal), `…/release` sends it to the refund path. The original order, payment,
  evidence and frozen selection are never rewritten.
- Connection states follow design §4.2: Off makes no calls and keeps the new-services
  designation, so turning the primary off and on again restores sales and no other connection
  takes over without a recorded cutover.
- Connection removal: the connection holding the designation is blocked, also while Off; an
  unused connection is deleted with its groups; any other is archived with typed confirmation;
  restore brings it back as legacy.
- Admin Web providers page: state and slot badges, slot-origin mismatch notice, «تغییر آدرس پنل»,
  «انتخاب برای سرویس‌های جدید» (preview, typed confirmation), «کپی پلن‌ها به این پنل», «حذف»,
  «بازیابی», slot picker, and «سفارش‌های منتظر تحویل پس از تعویض پنل».
- `tests/test_subscriptions.py::test_one_active_master_database_constraint` asserts the new rule.
  Evidence: `backend/tests/test_issue78_providers.py` (Operation A with a pending order and renewal
  after the move, Operation B copy/switch/legacy renewal/auto-renew/hold/delivery/removal, an
  order paid after the switch held and released, legacy gift codes, the old panel's API down,
  slots, FK coverage, API, a provider reader refused on every new endpoint),
  `test_phase4b_bot.py` and `test_p5_bot_flows.py` (legacy gift-code screens),
  `test_issue78_migration.py` (0041); the AGENTS provider set
  (`test_pasarguard.py`, `test_live_provisioning.py`, `test_paid_provider_contract.py`,
  `test_subscriptions.py`, `test_paid_renewal_recovery.py`); every installer check. IDs: Q17, Q18,
  Q19, Q48, Q50. No real panel was used. Not deployed.

## Roadmap of 2026-11-01 — stages 1–2 MERGED; stage 3: 3A and 3B MERGED, 3D IMPLEMENTED, 3C CANCELLED; stage 4 COMPLETED / MERGED (PRs #63–#67); stage 5 COMPLETED / MERGED (PRs #69–#74); stages 6–7 PLANNED

**Authorization and scope.**
- Owner's message of 2026-11-01 approved the plan and its decisions. It authorized this
  documentation PR only, not feature code or deployment.
- Rules: [FLEXVPN_SPEC §1.2, §4.5, §6.2](../../FLEXVPN_SPEC.md); AGENTS.md rules 7 and 20 clarified.
- Plan: [ROADMAP_20261101.md](ROADMAP_20261101.md); design track:
  [UI_REDESIGN_BRIEF_20261101.md](UI_REDESIGN_BRIEF_20261101.md).
- Baseline: `main` `a19679d` (2026-10-30).

**Issue and PR status verified 2026-11-01.**

| Item | State on GitHub | Real state |
| --- | --- | --- |
| #40–#44 | OPEN | Implemented and merged in PR #47 (`main` `94c4b33`, 2026-10-22). Issue #48 reports production behavior after #47 was installed; this repository keeps no deployment record. Closing the issues awaits the owner. |
| #46 | OPEN | Handoff superseded by the merge of #47; closing awaits the owner. |
| PR #45 | Closed, not merged | Superseded handoff prompt. |
| #48 | OPEN | Implemented in Stage 3B (no Telegram notice for unrelated deposits, spec §4.5/§4.6); not deployed. Closing awaits the owner. |
| #49 | OPEN | Implemented in Stage 2 (see below); not deployed. Closing awaits the owner. |
| #50 | CLOSED | Completed in Stage 4B (PR #65, #66, #67); D was an owner BotFather action. Not deployed. |
| #51 | CLOSED | Completed in Stage 4A (PR #64, `main` `eed87b6`); not deployed. |

**Stages (PLANNED unless the row says otherwise).**

| Stage | Content | Requirement IDs |
| --- | --- | --- |
| 1A | Worker failure logging and batch resilience — MERGED (PR #57, `main` `a6dfadd`) | — |
| 1B | Customer-visible rejection reason separated from the internal note — IMPLEMENTED (see below) | Q31 (partial) |
| 2 | Order and payment history (#49) — IMPLEMENTED (see below) | Q07, Q23, Q31, Q35, F15 |
| 3A | One-tap decisions in both payment modes; JPEG/PNG-only new receipts; prompt manual review on a mode switch — MERGED (PR #60, `main` `3d3b832`) | Q26, Q31, Q32, F15, F24 |
| 3B | Receipt notice with three buttons and toman amounts; #48 — MERGED (PR #61, `main` `0491ba5`) | Q31, Q32, F24 |
| 3C | Sales by purchase and renewal — CANCELLED by the owner (spec §4.6); existing statistics kept | — |
| 3D | Payment page: rial primary with a smaller toman equivalent; manual-mode text — MERGED (PR #62, `main` `5cd0c31`) | F18 |
| 4A | Shorter checkout (#51) — MERGED (PR #64, `main` `eed87b6`) | Q07, Q35, F12 |
| 4B | Chat hygiene (#50 A–C) — #50C MERGED (PR #65, `main` `e023502`); #50A MERGED (PR #66, `main` `bfca43f`); #50B MERGED (PR #67, `main` `848389b`) — Stage 4 COMPLETED | Q43 |
| 5 | Complete Admin backend/API (G1, G2, G4, G5, G9, G12, G13, settings parity; G8 is UI-only; G14 dropped by the owner) — COMPLETED / MERGED: PRs #69 (5A), #70 (G4), #71 (G9, G12, G13), #72 (G5), #73 (G1, G2), #74 (5E); matrix [ADMIN_CAPABILITY_MATRIX.md](../ADMIN_CAPABILITY_MATRIX.md); screens in stage 6 | Q48, Q50, Q52, Q54 (backend; UI in stage 6) |
| D1–D4, 6 | Design track and approved UI implementation | Q02, Q05, F01, F02, F04, F05, F09, F11, F14, F17 |
| 7 | Release validation | — |

**Stage 1A — worker failure logging and batch resilience (2026-11-01, MERGED: PR #57, `main`
`a6dfadd`; CI green on the PR head `4323e26`; not deployed).**
Owner's message of 2026-11-01 authorized Stage 1 implementation, PRs and merge; no deployment.
- Reproduced first: on the previous code an expired claim made `acknowledge` raise
  `Claim is stale or expired` and abort the rest of the payment and customer batches.
- `worker.py` `payment_operations` and `customer_operations` now record results with
  `outbox.settle`; `False` (lost claim ownership) is logged at WARNING and is not a completion:
  the event stays claimable and the next run reclaims it.
- Each handler failure is logged once at ERROR (`flexvpn.worker`) with task, event id, event
  type, aggregate id, attempt count, exception class and a sanitized traceback (exception classes
  and file:line:function only). Exception messages, arguments, source lines and `exc_info` are
  never logged: PostgreSQL error text itself can quote values. The worker engine sets
  `hide_parameters=True`.
- Unchanged: retry 60 s, error codes, leases (5 and 2 min), batch sizes (50 and 20), beat
  schedule, advisory locks and the success path. No attempt cap (owner decision, optional).
- Evidence: `backend/tests/test_worker_failures.py` (6 tests: hidden parameters, sanitized
  trace, safe failure log and retry, lost claim mid-batch with idempotent reclaim — one
  settlement, one evidence consumption, unchanged journal and one fulfilment event — failure with
  a lost claim, customer batch with failure, lost claim and reclaim without duplicate broadcast
  deliveries).

**Stage 1B — customer-visible rejection reason (2026-11-01, IMPLEMENTED in PR-2; not deployed).**
- Migration `0031_review_customer_reason`: nullable `payment_reviews.customer_reason`
  (`String(2000)`) and `ck_review_customer_reason` (only a REJECT carries one, never blank;
  NULL-safe via `coalesce`). No backfill: finalized reviews stay untouched (they are immutable
  by `protect_review_decision`). Downgrade refuses while any customer reason differs from its
  note ("use forward recovery"); one equal to the note loses nothing and does not block.
- `PaymentReview.customer_visible_reason()` is the single source for customer views:
  `payments.read_checkout` (`rejection_reason`), the `payment_rejected` notice
  (`notifications._review_completed`) and the bot payment detail
  (`telegram_bot/wallet_domain.py` `_attempt_detail`). Only REJECT has a visible reason; a
  rejection without `customer_reason` predates 0031 and shows its note exactly as before.
- `DecisionInput.customer_reason` (optional, REJECT only, 1–2,000 characters). Omitted, the
  note is stored as the customer reason too, so the Telegram wizard and Admin Web (which ask
  for «دلیل رد») behave exactly as before. `payment_review.GENERIC_CUSTOMER_REASON` is the
  neutral text Stage 3A's one-tap «رد واریزی» will pass; «رد واریزی با دلیل» will pass the
  admin's reason. The internal note is never shown when a customer reason is given.
- Idempotency: `customer_reason` enters the request fingerprint only when supplied, so stored
  fingerprints of earlier requests are unchanged and their keys replay.
- Unchanged: settlement, ledger, automatic SMS approval, stock rules and all UI flows.
- Evidence: `backend/tests/test_review_customer_reason.py` (existing flows; explicit and generic
  customer reasons in all three views with no internal note; legacy fallback; REJECT-only
  validation; database constraint; immutability; historical fingerprint and replay) and
  `test_review_customer_reason_migration.py` (0030 history across 0031 unchanged, no
  backfill, legacy views after the round trip, guarded downgrade). Every migration test's pinned
  head moved to 0031; the 0012 legacy-schema fixture gets a temporary `customer_reason` column
  like `reason_seen_at`.
- Q31 stays partial until Stage 3A adds one-tap rejection with and without a reason.

**Stage 2 — order and payment history, #49 (2026-11-01, IMPLEMENTED; not deployed).**
Owner's message of 2026-11-01 approved the Stage 2 design with corrections (full attempt
history; OD-2 stays open; authoritative order classification) and authorized implementation,
PR and merge; no deployment.
- Main menu: a permanent full-width «سفارش‌ها و پرداخت‌های من» (`menu:history`, emoji key
  `history`) in `telegram_bot/routers/common.py`. New router `telegram_bot/routers/history.py`:
  `oh:<f>:<page>` list (all / orders / top-ups, 8 per page, newest first by
  `(created_at, id)`, page ≤ 999), `oh-o:`/`oh-t:` detail, `oh-p:` every attempt (4 per page),
  `oh-s:` payment support linked to the customer's own attempt (payer re-checked; ticket creation
  re-checks it again). All callbacks ≤ 64 bytes; history callbacks pass maintenance like
  `pay-status:`.
- Read model `backend/src/flexvpn/customer_history.py` (no writes): orders by purchaser and
  top-ups by owner in one `UNION ALL` on `ix_order_purchaser_time` / `ix_topup_user_time`; a
  foreign or unknown id is a `LookupError` (one generic alert). Kind from `ServiceOrder.kind`,
  purchaser ≠ beneficiary and `GiftConfirmation`: purchase, renewal, gift purchase, gift
  renewal. Gift orders appear only in the purchaser's history, with no recipient details.
- Every attempt of an order or top-up: number, time, amount, bank, state (awaiting, receipt in
  review, late receipt in review, accepted, rejected, cash-credited, expired, cancelled), latest
  receipt type and time, late claim, decision time, customer-visible reason
  (`customer_visible_reason()`, never the note). Delivery `manual_review` has its own state.
- One shared state function (`customer_history.target_state`) now backs `pay-status:`,
  `tu-st:` and history (`wallet_domain.order_detail` / `topup_detail` / `_attempt_detail`).
  New states: `late_review` and `manual_review`. `pay-status` no longer offers «پرداخت جدید»
  while a late receipt is under review.
- Reopen: only the latest attempt that is live, inside its window and without a receipt gets
  «باز کردن صفحه پرداخت» (its existing `public_token`; no callback, no write). Under review:
  no payment button. Expired: «این مبلغ دیگر قابل واریز نیست», the existing late claim while
  its window is open and an explicit «پرداخت جدید (مبلغ تازه)» (`pay:`). The bot never shows
  the exact payable amount (OD-2 open; amounts stay toman as before); past attempts keep theirs.
- `wallet:topups` opens the paginated top-up history (no five-item cap); old `pay-status:`,
  `tu-st:` and `wallet:topups` buttons keep working.
- Root cause of "payment disappeared" (code reading, no live data): navigation loss, not
  deletion — the only way back was a `pay-status:` button in a message the bot retires or
  deletes; `/start` clears state; top-ups beyond the newest five were hidden; an expired Mini App
  session had no way back; after expiry a new attempt replaced the old one on the payment page.
  No application code deletes orders, top-ups, attempts or receipts (searched `src/flexvpn`), and
  the database refuses deleting orders (`test_db_history_cannot_be_deleted`).
- Unchanged: payment matching, quoting, attribution, settlement, the Mini App and the database
  schema (no migration).
- Evidence: `backend/tests/test_customer_history.py` (13 tests: the #49 scenario through
  `/start` and a bot restart with unchanged order/attempt/reservation/hold/receipt/claim/
  idempotency/ticket counts; live attempt reopens its own token with no write and no payment
  session; expired amount never payable; two attempts listed with only the current one
  reopening; customer reason without the internal note; foreign and malformed ids get one alert
  and no state; own-attempt ticket link; gift classification and recipient privacy; bounded,
  complete, newest-first pagination with more than five top-ups; old top-up buttons; a stale
  payment tap on an order under review after its deadline replays the same attempt).
  `tests/p5_callback_matrix.py` and `docs/P5_PART2_CALLBACK_MATRIX.md` list the six new
  handlers; the matrix fuzz test covers them.
- Q07, Q23, Q31, Q35 and F15 gain customer-visible history; they stay in progress for stages
  3–4. OD-2 stays open.

**Stage 3 owner decisions (2026-11-01, recorded in spec §4.6 and roadmap §3.1).** OD-1
approved for both payment modes with mandatory financial safety; OD-2 decided (Telegram admin
review notices in toman only); Mini App amounts in rial with a smaller toman equivalent; OD-3
decided (phone-health notices unchanged); sales statistics unchanged and Stage 3C cancelled.
Authorized: 3A → 3B → 3D through implementation, PR, CI and merge; no deployment.

**Stage 3A — one-tap payment decisions (2026-11-01, MERGED: PR #60, `main` `3d3b832`, CI green
on the PR head; not deployed).**
- Domain `payment_review.quick_decide` (ACCEPT, REJECT, REJECT_WITH_REASON) is a thin layer over
  `decide_review`, in both payment modes and for purchases, renewals and top-ups. It authorizes
  `payment_review.accept` / `payment_review.reject`, takes the payment pipeline lock, returns
  `already_decided` for any decided review (double tap, stale button, other admin, AUTO) before
  writing, and then calls `decide_review` with one idempotency key per review and admin.
- ACCEPT settles the attempt's `expected_amount_rial` with a fixed internal note; quoting is not
  touched. REJECT stores `GENERIC_CUSTOMER_REASON`; REJECT_WITH_REASON stores the admin's text
  (`quick_reason`: 3–500 characters, control and bidi-override characters removed, plain text).
  Internal notes are never customer-visible.
- SMS evidence (`quick_evidence`): no linked exact-amount credit → decided on the admin's bank
  check; exactly one linked, unconsumed credit whose candidates are only this attempt and that no
  other open review shares → spent by the approval (single use, as in the wizard). Several
  credits, a shared credit or a credit already consumed by another payment or reconciliation →
  `quick_evidence_ambiguous` / `quick_evidence_consumed`, nothing written; the «جزئیات» wizard and
  the Admin Web stay the guarded path. Reused receipt bytes, sold-out plans and paid orders keep
  their existing conflicts.
- Telegram: callbacks `qk:<review>:A|R|W[:n]` (`quick_decision`), the reason prompt state
  `AdminQuick.quick_reason` (`quick_reason_text`) and its cancel `qkc:<nonce>`. The review notice
  carries «تأیید واریزی», «رد واریزی», «رد واریزی با دلیل» per the recipient's permissions (plus the
  existing receipt and details buttons until 3B); the review card shows the trio above the guarded
  wizard. Callback matrix updated.
- Mode switch: publishing an SMS policy that changes SMS_ASSISTED → MANUAL queues
  `payment.reevaluate` for every live attempt with a receipt and no decision
  (`sms_config._queue_manual_reviews`, deduplicated per policy and attempt); the worker turns them
  into MANUAL_MODE reviews and notices under the pipeline lock. Switching back changes nothing.
- Receipts: new uploads accept JPEG/PNG only (`payment_config.UPLOAD_RECEIPT_TYPES`, enforced in
  `payments.submit_receipt` for the payment page, late receipts and the bot, whatever an older
  policy version lists); new policy versions may list only these (Admin Web form too). Historical
  policy versions and stored PDF receipts are untouched and still served to reviewers.
- Unchanged: matching, quoting, attribution, settlement, AUTO approval, the database schema (no
  migration) and the review notice's recipients and text (3B).
- Evidence: `backend/tests/test_quick_decisions.py` (MANUAL approval with no phone at all;
  rejections with generic and typed reasons on the payment page, never the note; reason bounds;
  top-up and renewal; per-action permissions; double tap and stale buttons by the same and another
  admin; two admins at once (accept/accept, accept/reject); reused receipt; one linked credit spent
  in MANUAL and in SMS_ASSISTED, with no second effect after switching back; several credits, a
  shared credit and an already reconciled credit fail closed; AUTO racing a tap; SMS_ASSISTED →
  MANUAL prompt review with one notice, then AUTO after switching back and the tap reporting it;
  PDF refused under an older PDF policy while a stored PDF stays readable; handlers, reason
  prompt, a decision by another admin during the prompt and the review card). Shared receipt
  fixtures moved from PDF to PNG bytes; the benchmark harness uploads PNG receipts.

**Stage 3B — receipt notifications (2026-11-02, MERGED: PR #61, `main` `0491ba5`, CI green on the
PR head after one re-run of two wall-clock tests; not deployed).**
- `payment.review_required` now renders per recipient as `notifications.Receipt`: the latest
  receipt from private storage, sent by `AiogramSender` as a protected photo (a legacy PDF, or
  an image Telegram refuses as a photo, as a protected file), uploaded once per process and then
  reused by its Telegram file id. Caption (`notifications.review_caption`, ≤ 1,024 characters):
  customer, operation, service name for a renewal, plan, order or top-up amount and exact
  transfer amount in toman only (`toman`: exact, a rial remainder as one decimal), bank and
  card last four, receipt time and non-manual review reasons.
- Recipients: owner and admins with review read, accept and reject (`AdminNotice.require_all`),
  rechecked at send. Exactly three buttons; when `payment_review.quick_accept_ready` is false
  (ambiguous or spent SMS) the first opens the guarded details (`qpr:`) instead of approving.
- A later receipt: `ensure_review` compares the latest receipt with the notice's
  `receipt_id` and queues `payment.review_notice_refresh` once per receipt; delivery edits every
  sent copy in place (`edit_receipt`, editMessageMedia).
- After a decision `payment.review_notice_closed` edits every copy to the outcome caption with
  the deciding admin (or automatic SMS) and Tehran time, without buttons (`close_notice`;
  pre-upgrade text notices are edited as text); a failed edit falls back to removing the
  buttons; nothing in delivery touches payment state.
- #48: `payment.unresolved_credit` is emitted only for an order-related credit in SMS_ASSISTED;
  delivery skips unrelated or MANUAL-mode credit notices already queued and related ones whose
  candidates all have receipt notices. Admin Web records and reconciliation are unchanged.
  OD-3: `sms.device_*` and connectivity notices unchanged.
- Unchanged: decisions, settlement, matching outcomes, AUTO approval, the database schema (no
  migration), notification ledger and lanes (one more urgent event type).
- Evidence: `backend/tests/test_receipt_notices.py` (MANUAL photo with caption and three
  buttons to permitted admins only, no phone needed; fractional toman and no rial; top-up
  caption; caption bound; second receipt edits every copy once; outcome, admin and time on
  every copy and no repeat; failed edit falls back without touching the payment; decided before
  delivery sends nothing; AUTO approval sends nothing; NO_SMS_ROUTE immediate trio; ambiguous
  SMS shows the guarded details; unrelated deposits and MANUAL SMS never notify, old queued
  ones skipped; sender uploads once, protected, reuses the file id and falls back to a file;
  pre-upgrade text notice closed as text; urgent lane), plus updated
  `test_review_notice_actions.py` and `test_sms_settlement.py` (unrelated credit within the old
  bounds now 0 notices).

**Stage 3D — payment Mini App amounts and manual-mode text (2026-11-01, IMPLEMENTED; not
deployed).**
- New `apps/payment/app/amounts.ts` (logic and copy only; Stage 6 owns the design): from the one
  `payable_amount_rial`, `rialText` (Persian digits, thousands separators), `tomanText` (exact
  safe-integer division, a rial remainder as one decimal) and `rialCopyValue` (ASCII digits, no
  separators or unit). Non-safe or non-positive amounts throw instead of rendering.
- `app/page.tsx`: the large primary amount is rial with «ریال», a smaller subdued «معادل … تومان»
  line directly below (one CSS rule), and «کپی مبلغ» copies only the rial digits. The page no
  longer reads `exact_amount_toman` or `toman_copy_value` (still returned by the backend).
- Manual verification: the exact-amount warning promises no automatic approval; after a receipt
  (normal, or a late receipt sent from the page) the state reads «پرداخت شما ثبت شد» with the
  mode's status line and a «برگشت به ربات» button. Uploads offer JPEG/PNG only.
- Unchanged: backend, quoting, uplift ceiling, reservations, session recovery, BFF security and
  the bot (OD-2 concerns admin notices only).
- Evidence: `apps/payment/tests/amounts.test.mjs` (six uplifted amounts incl. a fractional toman
  and the largest safe integer: displayed rial = copied = expected, toman = rial / 10 exactly;
  invalid amounts refused; manual copy without automatic wording; «پرداخت شما ثبت شد» in both
  modes; image-only accept; the page reads only `payable_amount_rial` and has no PDF option),
  plus `npm run lint`, `typecheck`, `build` and `test:bff`.

**Stage 4A — shorter checkout (#51) (2026-11-02, MERGED: PR #64, `main` `eed87b6`, CI green; not deployed).**
- «خرید سرویس» lists the categories itself (`buy:self` kept for old keyboards). The plan screen
  (`plan:`), the renewal preview (`renew-plan:`) and the screen of an existing unfunded order
  (`payf:`, and right after a gift, gift-code renewal or old `order-new:`/`renew-buy:` order is
  created) carry the payment buttons: «پرداخت کامل کارت‌به‌کارت — مبلغ» first, the cash button
  right below (the full amount, or «موجودی نقدی + کارت‌به‌کارت باقی‌مانده»), then promotional
  and combined with a short explanation; gifts never show promotional sources. With no usable
  balance there is only the card button, and an existing order goes straight to the payment
  page. The `web_app` button appears on the screen right after the tap (Telegram cannot open a
  Mini App from a callback). The «سفارش ساخته شد» intermediate screen is gone.
- Each rendered checkout stores a server-side snapshot (`checkout_offers`, migration
  `0032_checkout_offers`: price, plan version, cash and promotional balances). Spec §4.7: the
  buttons work for 10 minutes of server time; after that, and for keyboards without a session
  (`order-new:`, `renew-buy:`, `pay:<order>:<choice>`), the screen says «نشست شما به پایان رسیده
  است…» with «بازگشت به منوی اصلی» and nothing is created or charged. The gift flows keep their
  10-minute session in the server-side Redis conversation state. Expired snapshots are deleted
  in bounded batches by the periodic payment maintenance (`orders.prune_checkout_offers`) and on
  the customer's next render.
- Exactly one category (purchase and gift) or one renewal duration for the customer skips that
  selection screen; Back goes to the previous real screen. A renewal whose terms changed is shown
  again with fresh buttons. A tap for another method on an order whose funding is frozen shows
  «روش پرداخت قبلاً انتخاب شده است» with «ادامه پرداخت» / «مشاهده وضعیت سفارش». Buttons carry only
  `co:<offer>:<choice>`. One tap creates the order with key `telegram-offer:<offer>` and funds
  it: `orders.create_order(expected=ExpectedQuote)` refuses a changed version or price before
  any row (`QuoteChanged`); `orders.reserve_funding(expected=ExpectedFunding)` compares the
  price, cash, promotional and card parts separately under the wallet locks and refuses before
  any hold (`FundingChanged`; e.g. an expired promotion replaced by cash). A refused tap shows the
  current amounts for a fresh choice. Allocation is one shared rule (`orders.plan_funding`);
  displayed balances use the same spendable/grant rules (`orders.funding_balances`).
- Unchanged: wallet-first allocation order inside combined funding, gift rules, reseller prices,
  cross-Group renewal refusal before any hold (now also at render), presale verification,
  idempotent payment attempts; `payf:` and «پرداخت جدید» (`pay:<order>`, now through the order's
  own screen).
- Taps before → after (to the Mini App, or to a completed wallet purchase): self purchase without
  balance 7 → 5; with enough cash 7 → 4; with partial cash 8 → 5; renewal without balance 6 → 5,
  with enough cash 6 → 4; gift purchase without balance 8 → 7 (plus typing the recipient), with
  enough cash 8 → 7; gift-code renewal without balance 7 → 6. With exactly one category, purchase
  and gift each save one more tap; with one renewal duration, renewal saves one more.
- Evidence: `backend/tests/test_stage4a_checkout.py` (button order and labels, browsing creates
  nothing, one card tap to the payment page, one cash tap completes with exactly one debit,
  partial cash states the remainder, a balance change or a price change after render refuses
  before any hold and re-renders, expired and foreign offers refused, two concurrent taps make
  one order and one debit, promotion replaced by cash refused although the total is equal,
  allocation rule, gift without promotional sources, renewal from the preview and cross-Group
  refused before any order or hold, session-less keyboards expire safely, a 10-minute session
  with a frozen database clock, expired snapshots pruned by payment maintenance, a frozen method
  never replaced, changed renewal terms re-rendered, single renewal duration, gift sessions),
  plus updated
  `test_phase6_bot.py`, `test_phase4b_bot.py`, `test_phase4a_audit.py`,
  `test_telegram_admin_quick.py`, `test_p5_bot_flows.py` and the callback matrix.

**Stage 4B #50B — one status message per order (2026-11-02, MERGED: PR #67, `main` `848389b`, CI green; not deployed).**
- `notifications.ORDER_STAGES` marks the states of an order's status message per recipient:
  payment accepted (`payment_confirmed`, gift `settled`) → follow-up (`fulfillment_delayed`) →
  final success (`service_ready`, `renewal_succeeded`, gift `delivered`). Delivery anchors them in
  `order_status_notices` (migration `0033_order_status_notices`; ids, stage and times only) and
  edits the same message (`AiogramSender.edit_notice`).
- A lower stage never overwrites a higher one (`notification.superseded`); a state waits while
  another is being sent; a message the customer deleted is replaced once, never twice; an
  unconfirmed first send is never resent. Gift buyer and recipient have separate messages;
  auto-renewal results, refunds and rejections stay independent notices.
- Owner decision 2026-11-02 (spec §4.8): the final successful state is scheduled for deletion 3 h
  after it was confirmed (`completed_at`), never earlier; the 48-hour limit counts from the
  message's original send (`chat_retention.track(sent_at=)`). Payment accepted and follow-up
  states are never scheduled.
- New default texts: «✅ سرویس … آماده شد» and «⚠️ پرداخت شما تأیید شده است؛ ساخت سرویس نیازمند
  پیگیری است»; Admin template overrides are kept.
- Evidence: `backend/tests/test_stage4b_order_status.py` (paid → ready is one message edited in
  place and is not sent again on redelivery; ready 30 h after payment is kept 2 h 59 min after
  completion and deleted at 3 h; first send ≥ 47.5 h before the due time is disarmed, not deleted;
  the follow-up state edits the same message, never says the payment failed and is never
  scheduled; an earlier state arriving late is superseded; one replacement for a deleted message
  and none after it; two orders have independent messages; gift buyer and recipient separate;
  senders without in-place edits keep sending messages; `AiogramSender.edit_notice` sends text
  and buttons), plus the notification, delivery, receipt, chat, connectivity, gift, auto-renew
  and release-gate e2e regressions.

**Stage 4B #50A and retention defaults (2026-11-02, MERGED: PR #66, `main` `bfca43f`, CI green; not deployed).**
- Owner decision 2026-11-02 (spec §4.8): `chat_status_retention_seconds` default 10,800 s (3 h,
  was 12 h) for every STATUS message; `chat_retention.Policy` defaults equal the settings, so the
  `deliver()` fallback agrees. `payment_rejected` has its own class (`Retention.REJECTION`) and
  setting (`chat_rejection_retention_seconds`, default 3,600 s), counted from successful delivery;
  delivery stays mandatory and the reason stays in the order history and on the payment page.
- An explicit `FLEXVPN_CHAT_*_RETENTION_SECONDS` wins; rows already in `bot_messages` keep their
  `delete_after`. KEEP classes are unchanged. Message inventory: `docs/TELEGRAM_PRESENTATION.md`.
- Evidence: `backend/tests/test_stage4b_retention.py` (defaults 3 h and 1 h; an explicit 12 h
  still wins and the rejection stays 1 h; rejection kept at 59 min and deleted at 60 min with a
  frozen database clock while the payment page and history keep the reason; a row scheduled
  with the old 12 h keeps its time; a failed delete is never recorded as deleted), plus
  `test_p5_part3_chat.py` (rejection no longer in the KEEP list).

**Stage 4B #50C — short phone notices (2026-11-02, MERGED: PR #65, `main` `e023502`, CI green; not deployed).**
- `sms_connectivity.render` sends two or three lines: «📵 گوشی X — قطع احتمالی» with the recorded
  last contact and the server's detection time («آخرین ارتباط: HH:MM | تشخیص: HH:MM», Tehran,
  Latin digits) and «قطعی‌های این دوره: n»; «✅ گوشی X — متصل» with «وصل مجدد: HH:MM | قطعی‌های
  دوره: n»; the stable and disabled closings in one line plus the count. Technical detail stays in
  Admin.
- Unchanged: inference, episodes, one edited message per admin, the 60-minute stability rule,
  recipients and delivery.
- Evidence: `backend/tests/test_sms_connectivity.py` (exact texts with Tehran times; ten flaps in
  one edited two-line message with the real count; 60-minute close; disabled closing).

**Confirmed open gaps** (code evidence in the roadmap §2.3): the
manual approval needs a multi-step wizard (closed by Stage 3A); PDF receipts
are accepted (closed by Stage 3A); unrelated deposits notify admins one by one (closed by Stage 3B); the payment page shows toman and
automatic-approval wording in manual mode (closed by Stage 3D); sales have no per-kind amounts (no change by owner
decision, Stage 3C cancelled); there is no order
history (closed by Stage 2); card-to-card is listed last at checkout (closed by Stage 4A); rejections are never cleaned from chat (closed by Stage 4B); Admin
gaps G1, G2, G4, G5, G9, G12 and G13 (closed in the backend, API and BFF by Stage 5; the
screens, and G8's, come in stage 6; G14 dropped by the owner on 2026-11-02).

**Stage 5 owner decisions (2026-11-02, spec §6.3).** The owner's message of 2026-11-02 approved
the Stage 5 plan and authorized implementation, commits, pushes, PRs and squash-merge of each PR
after green CI; no deployment or production change. Complete administration of every logical
item is a release requirement; OD-4 (G1, G2, G5) approved with conditions; G14 dropped; 5E
precedence explicit environment value > published panel value > default.

**Stage 5 — COMPLETED / MERGED (2026-11-02): PRs #69 (5A), #70 (G4), #71 (G9, G12, G13), #72 (G5), #73 (G1, G2), #74 (5E); not deployed.** Every
capability matrix row now has a backend, API and BFF control or a documented reason; the
rows marked "6" are the stage 6 screen list. Q48, Q50, Q52 and Q54 stay open until
stage 6 builds the screens (design-only or backend-only work does not satisfy an ID).

**Stage 5A — capability matrix (2026-11-02, MERGED: PR #69).** [ADMIN_CAPABILITY_MATRIX.md](../ADMIN_CAPABILITY_MATRIX.md)
maps every admin entity, setting, bot quick operation and environment value to its class,
backend control, BFF entry and Admin Web screen. It found no backend or BFF gap beyond G1, G2,
G4, G5, G9, G12, G13 and the chat retention settings (5E); rows marked "6" are the stage 6
screen list. The settings register now matches D-06 (new receipts JPEG/PNG only).

**Stage 5C — G4 role archive and restore (2026-11-02, MERGED: PR #70; backend, API and
BFF; screen in stage 6; not deployed).**
- Migration `0034_role_archive`: `roles.archived_at/archived_by_admin_id` (both or neither),
  audit actions `role.archived`/`role.restored`. Triggers refuse archiving the owner role or a
  role any admin holds, and assigning an archived role (the role row is read `FOR SHARE`, so an
  archive and an assignment serialize). Downgrade refuses once an archive is recorded.
- `POST /admin/roles/{id}/archive` and `/restore` with `expected_version` (409 `stale`),
  `roles.manage` and authority over the role's grants (409 `exceeds_authority`); 409
  `role_assigned`, `already_archived`, `not_archived`, `owner_role_protected`. Archived roles are
  hidden from `GET /admin/roles` unless `include_archived=true`, cannot be assigned
  (`role_archived`) or edited, and keep their name and grants on restore. Roles are never deleted.
- BFF: `roles/{id}/archive`, `roles/{id}/restore`; Admin audit viewer knows the two actions.
- Evidence: `test_admin_core.py` (`test_role_archive_and_restore_rules`,
  `test_role_archive_needs_authority_over_the_role`,
  `test_role_archive_and_concurrent_assignment_have_one_winner`), `test_admin_core_migration.py`
  (`test_role_archive_rules_live_in_the_database_and_guard_downgrade`), `admin-web.mjs`.

**Stage 5D — read views and small gaps G9, G12, G13 (2026-11-02, MERGED: PR #71;
backend, API and BFF; screens in stage 6; not deployed).** G8 needed no backend work (API and BFF already existed).
- G9: `POST /admin/assets/{id}/restore` (idempotent) and `POST /admin/assets/{id}/label`
  (`expected_label`, 409 `stale`; 1–200 characters), each with the asset purpose's permission
  (`content.manage` for banners, `payments.manage` for bank icons); the stored file is never
  touched. Migration `0035_asset_restore` adds the audit actions `asset.restored` and
  `asset.updated` (downgrade refuses once recorded).
- G12: `GET /admin/refunds/{id}/receipts/{receipt}` serves one receipt of the refunded order
  only (`refunds.read` + `payment_review.read`, no-store, nosniff); BFF relay
  `app/api/refund-receipts/[refund]/[receipt]` shares the review relay's checks
  (`app/api/_receipt.ts`). `providers/operations/{id}/history` and `refunds/{id}/receipts` are
  allow-listed.
- G13: `gifts` and `gifts/{id}` allow-listed, with the `purchaser_user_id` and
  `beneficiary_user_id` filters.
- Evidence: `test_phase5b3_content.py::test_asset_restore_and_rename_are_audited_and_permission_bound`,
  `test_refunds.py::test_refund_receipts_are_listed_and_served_only_for_the_refunded_order`,
  `admin-web.mjs` (allow-list and refund relay).

**Stage 5B — G5 reversal of a mistaken manual credit (2026-11-02, MERGED: PR #72;
backend, API and BFF; screen in stage 6; not deployed).** Owner approval: spec §6.3.
- `POST /admin/customer-controls/wallet-adjustments/{event}/reverse` (reason, Idempotency-Key)
  reverses one manual `cash_grant` or `promotional_grant` exactly and completely; other credits
  are untouched. It needs the permission of the original grant (`wallet_admin.adjust` or
  `promotional.grant`).
- The original posted entry gets its balanced reversal through `ledger.reverse_entry`
  (`correction_kind='reversal'`; the existing `uq_journal_reversal` index allows one). A
  promotional grant is closed in the same transaction by a `promotional_adjustments` row of its
  full amount (`admin_reversal`), so the database's grant/wallet conservation triggers hold.
- Refused with nothing written (409): `already_reversed`, `grant_expired`, `grant_used` (spent or
  held), `insufficient_balance` (the free balance no longer covers it; holds are never touched),
  `adjustment_unavailable`. Pipeline and wallet locks serialize it with spending and expiry.
- A `grant_reversal` control event and audit row are recorded; the wallet view links each
  reversed grant to its reversal; the customer's wallet history labels it «اصلاح اعتبار توسط
  پشتیبانی». No migration.
- Evidence: `test_wallet_adjustment_reversal.py` (7 tests: exact balanced reversal and replay,
  holds never touched, promotional grant closed alone, used/held/expired refused, permissions
  and targets, concurrent reversals and reversal against spending, API contract).

**Stage 5B — G1 card correction and replacement, G2 SMS mapping copy or move (2026-11-02,
MERGED: PR #73; backend, API and BFF; screens in stage 6; not deployed).** Owner approval: spec §6.3.
- Migration `0036_payment_route_changes`: append-only `payment_route_changes` (corrections,
  replacements, mapping copies and moves, with admin and reason); `bank_destinations.replaced_at`;
  one live card per number (`uq_destination_transfer_live` replaces `uq_destination_transfer`);
  the destination trigger accepts a details change only with a recorded correction, and keeps a
  replaced card inactive and not payable for good. Downgrade refuses once history exists.
- G1 holder-name correction: `POST /admin/payments/destinations/{id}/details`
  (`expected_recipient_name`, reason, Idempotency-Key). The stored number is reused and never
  sent again; the card keeps its identity, attempts and SMS route, so attribution cannot change;
  the previous details file stays readable.
- G1 replacement for a new number: `POST /admin/payments/destinations/{id}/replace` (new number
  validated like a new card, optional holder name and bank, `move_mappings`, reason). The old card
  is retired with its history; its open attempts keep matching on it. Moving its SMS route is
  refused (`destination_receiving`) while any attempt on it is within its deadline plus its SMS
  grace or late window, or waits for a receipt decision, so no current or late payment for the
  old card is attributed to the new one. A mistaken replacement is undone with the earlier
  number. The card list shows `replaces` / `replaced_by`.
- G2: `POST /admin/payments/mappings/{id}/copy` (device, SIM, card, `move`, `expected_enabled`,
  reason) reuses the stored account hash. Another card is reachable only by a move, and only
  after the source card's windows end; a route that would leave two enabled cards for one
  device, SIM and account is refused (`mapping_conflict`); conflicts are checked before
  anything changes.
- Matching and quoting code are unchanged (no benchmark rerun needed); attempt creation already
  refuses inactive cards in the database.
- Evidence: `test_payment_route_changes.py` (9 tests: route move and settlement without
  ambiguity, late old credit unmatched, refusal while receiving, database guards and undo,
  name correction keeps attribution, copy/move rules and conflicts, concurrent replacements and
  quotes, API contract, permissions); existing `test_destination_restore.py`,
  `test_sms_mappings_admin.py`, `test_deposit_attribution.py`, `test_release_gate_matching.py`,
  `test_sms_settlement.py`, `test_admin_finance.py` and every migration test pass.

**Stage 5E — chat retention as a panel setting (2026-11-02, MERGED: PR #74; backend,
API and BFF; screen in stage 6; not deployed).** Owner decision: spec §6.3.
- `GET/POST /admin/customer-controls/chat-retention` (`notification_settings.read` / `.manage`):
  the values in force, the source of each (environment, panel or default) and the published
  values; saves are versioned `customer_configurations(kind=chat_retention)` rows with audit.
  Migration `0037_chat_retention_settings` adds the kind.
- Precedence per value: an explicitly set `FLEXVPN_CHAT_*_RETENTION_SECONDS`, then the panel
  value, then the default (10 min / 3 h / 1 h). The bot refreshes the policy every minute without
  a restart; messages already scheduled keep their time (spec §4.8).
- Evidence: `test_chat_retention_settings.py`; `test_stage4b_retention.py` unchanged and passing.

**Stage 5 supplement — G1/G2 attribution hardening and coverage (2026-11-02; owner's supplementary
requirements; not deployed).**
- Historical SMS: `payment_matching.evaluate` keeps the card an SMS was resolved to when first
  processed; only an SMS that never resolved (unmapped or ambiguous) is resolved again. Before,
  re-evaluation (a receipt, the worker's `payment.reevaluate`, or an admin acceptance through
  `reevaluate_amount`) recomputed the card from the current mappings, so after a mapping move an
  older SMS could be re-attributed to another card. Regression test
  `test_historical_sms_keeps_its_card_after_a_route_move` fails on the previous code.
- `payment_config.receiving_open` also counts an undecided review on the card (a late receipt or
  an SMS candidate on an expired attempt), so a route move waits for that decision
  (`test_an_undecided_review_keeps_the_card_receiving`).
- Coverage: concurrent moves of one mapping (one winner, one `stale`, never two routes) and an
  archived role refused in admin creation (`test_admin_core.py`).
- Payment benchmarks re-run (AGENTS.md rule 11):
  [2026-11-02-stage5](../payment-auto-approval-benchmark/2026-11-02-stage5/README.md) — v1 54/61
  (AUTO 43/43) and v2 38/38 (AUTO 26/26), every scenario unchanged.
- MERGED: PR #76. Documentation: the capability matrix now names the permission and audit
  action of every row and the PR that closed each gap; [ADMIN_STAGE6_CONTROLS.md](ADMIN_STAGE6_CONTROLS.md)
  lists every control left for stage 6 with its API path, permission, behavior, error codes and
  acceptance criteria. **G11** (archived categories and plans cannot be restored) conflicts with
  the archive/restore principle of spec §6.3; a safe restore (archived → disabled only, audited,
  history untouched) is proposed there and waits for the owner's decision.

**Open owner decisions:** OD-5 in the roadmap §8 (OD-1 to OD-4 decided).

## Bank SMS, attribution, cards and phone connectivity (Issues #40–#44) — 2026-10-21 — MERGED (PR #47, `main` `94c4b33`, 2026-10-22)

*Heading updated 2026-11-01 from "IMPLEMENTED on branch, pending owner review" after verifying the
merge in git history. The record below describes the branch work as it was written.*

**Authorization and scope.**
- Owner's Stage 0 approval of 2026-10-21, with four conditions.
- Branch `fix/payment-sms-40-44` from `main` `0195cca`. No merge, deployment, main-server migration, phone setting change or real-money test.
- Rules: [FLEXVPN_SPEC §4.4](../../FLEXVPN_SPEC.md).
- Release checklist: [RELEASE_CHECKLIST_PAYMENT_SMS_20261021.fa.md](RELEASE_CHECKLIST_PAYMENT_SMS_20261021.fa.md).

**Migration `0030_payment_sms_reliability`.**
- Additive.
- New tables: append-only reconciliations and notes, `sms_device_pings`, incidents and per-admin notices.
- `sms_evidence_consumptions` names exactly one effect (payment or reconciliation), with a deferred coherence trigger.
- `payment_attempts` and `sms_devices` are unchanged.
- The downgrade is guarded.
- `test_payment_sms_reliability_migration.py` covers 0029 → 0030 → 0029 → 0030 with history, plus every consumption path spending an SMS exactly once.

| Issue | Fix (FIXED (local) = tested on this branch, not live-verified) | Evidence |
| --- | --- | --- |
| #40 | Telemetry never gates AUTO and never creates reviews. Evidence gates are rechecked: device disabled, sender/bank, mapping, parser, timing, receipt, single use. | `test_sms_eligibility.py`, v2 V01–V13 |
| #41 | Exact-amount, same-card attribution only; the newest-holder policy; «واریزهای بدون سفارش همخوان» with notes and guarded CASH reconciliation (exact rial amount, bank verification, reason, confirmation, permission, idempotency, two-admin race). | `test_deposit_attribution.py` (120 arrival permutations), v2 W/R groups |
| #42 | SMS-ready cards are quoted first; a last-resort manual card shows the manual-review notice; immediate `NO_SMS_ROUTE` review; hourly admin alert; readiness shown on the banks page. | `test_sms_ready_checkout.py`, v2 C group |
| #43 | Mapping and card states are independent; explicit card restore with stale-checked `409`. | `test_destination_restore.py` |
| #44 | Server-inferred connectivity (70/115 s, configurable); one editable message per episode and admin; 60-minute stability rule; snapshot refresh; Ping jobs removed (condition 4). | `test_sms_connectivity.py`, `bench_ping_volume.py`, [analysis](SMS_CONNECTIVITY_AND_PING_COST_20261021.md) |

**Benchmarks.** See [2026-10-21/README](../payment-auto-approval-benchmark/2026-10-21/README.md).
- v2 (the owner's 2026-10-21 policies): 13/38 → 34/38, with 26/26 eligible payments AUTO and 0 cross-amount links. The 4 remaining failures are a documented defect in the pre-committed scorer; every functional check in them passes.
- v1 (2026-10-20 oracle, unchanged): 54/61. All 43 eligible payments are AUTO. The 7 differences are the new owner policies, including 4 wrong-payer attributions (Ali/Reza) that the owner accepted.

**Tests (2026-10-21, PostgreSQL 17 + Redis, local).**
- Full backend suite: `uv run pytest -q tests` → 1,985 passed, 11 skipped. Every skip is a backup test needing `pg_dump` 17; the container has 16.
- `ruff check`, `ruff format --check`, `mypy src`: clean.
- Installer: `pytest -q scripts/installer/tests` → 165 passed.
- Web:
  - `npx eslint apps`: clean.
  - Admin and payment typecheck: clean.
  - `node apps/admin/tests/admin-web.mjs`: passed.
  - Payment `test:bff`: passed.
  - `npm run build --workspaces`: succeeded.

**Open / not verified.**
- Physical phone, live Telegram edits and real low-value payments: they need the owner's separate approval.
- Live latency for the 70/115 s thresholds.
- Reducing Ping evidence storage needs an owner decision.

## Live payment auto-approval recovery and Admin CRUD — 2026-10-20 — MERGED (PR #39, `main` `0195cca`, 2026-10-21)

*Heading updated 2026-11-01 from "IMPLEMENTED on branch, pending owner review" after verifying the
merge in git history. The record below describes the branch work as it was written.*

**Authorization and scope.**
- Owner's final brief: `docs/prompts/CLAUDE_LIVE_PAYMENT_AUTO_APPROVAL_AND_ADMIN_CRUD_EN.txt`, plus the plan and backlog imported from `docs/live-bugfix-backlog-20261020` @ `fc047ad`.
- Branch `fix/live-payment-auto-approval` from `main` `71bbb43`. No PR, merge, deployment, production database or real-money test.
- Spec amendment: [FLEXVPN_SPEC §4.3](../../FLEXVPN_SPEC.md).

**Migrations.**
- `0028_payment_ownership`: reservation coherence rule; insert-only 1,500-toman triggers; `reason_seen_at`; append-only `payment_receipt_exclusions`; bounded-matching indexes.
- `0029_broadcast_stop`.
- Both are additive with guarded downgrades. Up/down/up and `alembic check` are clean.

**Item status (FIXED (local) = tested on this branch, not live-verified):**

| Item | Fix | Evidence |
| --- | --- | --- |
| Uplift ceiling | 1,500-toman ceiling enforced in the API, Admin Web and database; defaults +1/+1/1,500; existing policies unchanged. | `test_payment_ownership.py`, `test_payments.py`, `admin-web.mjs` |
| Fresh-first quotes | Randomized, non-sequential, seeded in tests. | same |
| 15-minute ownership | Exactly `[created_at, deadline)`; released in the quote path; the worker is not required. | same |
| BUG-003 / F1 / F2 / F4 | Bank minute treated as an interval. Candidates limited to overlapping windows plus engaged prior holders within 24 h. Blanket history counts removed; bounded indexed queries. | benchmark H07–H11, H17, T01–T13, S01–S03; `test_sms_settlement.py` |
| BUG-002 / F3 | Reused receipt returns `409 receipt_already_used` (worker and maintenance never fail). Explicit audited exclusion is possible. | `test_payment_decisions.py`, benchmark F01, F02, A01 |
| BUG-004 / F6 | Shared Persian labels, synced Web = Telegram. `RECEIPT_LATE` / `NO_SMS` / `DEVICE_OFFLINE` corrected. Recorded and current facts shown separately. | `test_payment_decisions.py` |
| BUG-007 | Structured `plan_sold_out` in Web, Telegram and API; no financial effect. | `test_inventory.py`, `test_payment_decisions.py`, benchmark A03 / A04 |
| BUG-010 / F5 / F7 | Per-admin notice buttons that open the guarded wizard below the retained notice; best-effort disarm of every copy. | `test_review_notice_actions.py` |
| D1 / D4 / D5 | Honest coded decisions (`already_decided` etc.). Only unspent linked credits force selection; a documented no-SMS path remains. | `test_payment_decisions.py`, benchmark A02 / A06 / A07 |
| BUG-001 | All SMS mappings listed with masked card last-4, effective mode and ambiguity, toggled by ID. | `test_sms_mappings_admin.py` |
| BUG-006 | CLI shows notifications separately from background jobs. | `test_ops_notification_metrics.py`, installer suite |
| BUG-011 | Audit `docs/archive/ADMIN_CRUD_AUDIT_20261020.md` (82 rows). Fixed: G3 stop broadcast, G6 stock correction, G7 test-offer order, G10 sender-toggle confirmation. | `test_broadcast_stop.py`, `test_inventory.py` |

**Still open (owner decision):** G1, G2, G4, G5. BUG-005, BUG-008 and BUG-009 are untouched by owner decision.

**Benchmark.** [docs/payment-auto-approval-benchmark](../payment-auto-approval-benchmark/README.md): same 61 synthetic scenarios and a predeclared oracle, PostgreSQL 17.

| Measure | Baseline | After |
| --- | --- | --- |
| Scenarios passing | 43/61 | 61/61 |
| Eligible AUTO | 35/42 (83.3%) | 43/43 (100%) |
| Wrongful AUTO | 3 | 0 |
| Post-deadline AUTO | 1 | 0 |
| Blocked quotes | 3 | 0 |
| Decision HTTP 500 | 1 | 0 |
| Worker failures | 4 | 0 |
| `sms.process` p95 | 199 ms | 92 ms |

The duplicate, oversell and ledger-imbalance gates were 0 in both runs.

**Tests (2026-10-20, PostgreSQL 17.10 + Redis, local).**
- Full backend suite at `46bb207`: 1757 passed, 29 skipped, 0 failed.
- `ruff check` / `ruff format --check` / `mypy src` clean.
- Installer suite: 165 passed.
- Admin Web `admin-web.mjs`, `typecheck` and `eslint` clean.
- Alembic up/down/up and `check` clean.

**Release-gate pass (2026-10-21).** Verification against `RELEASE_NOW_DEFER_LATER_20261020.fa.md` §A found four defects, fixed in `2f8500d` with regression tests:
- An SMS that arrived before its order now never settles that order (wrong-payer risk when the bank clock runs ahead).
- The quote's 24 h horizon now matches the matcher's.
- REJECT/CASH_CREDIT on an older attempt keeps the stock unit held for the order's live attempt.
- ACCEPT on an order that another attempt already paid returns `409 order_already_paid`.

The last two predate this branch. New tests: `test_release_gate_{quotes,matching,evidence,e2e,upgrade_migration}.py`. These cover:
- 1/4/10 concurrent buyers and equal totals from different prices;
- the 24 h boundary to the second, and creation/deadline minutes;
- disabled or unmapped SMS routes, and sold-out rollback;
- one HTTP-to-Telegram purchase with provider/worker retries, and an offline device;
- a 0027→0029 upgrade with in-flight payments and legacy policies.

The benchmark was rerun at `2f8500d`: 61/61, all scenarios unchanged. Full backend suite at `3873175` (later commits are docs only): 1807 passed, 11 skipped, 0 failed. The 11 skips are backup drills that need `pg_dump` 17, unavailable in this container; CI requires them. The suite includes the 41 Redis FSM bot tests, which skipped in earlier local runs. Runbook: [LIVE_PAYMENT_RELEASE_RUNBOOK_20261021.fa.md](LIVE_PAYMENT_RELEASE_RUNBOOK_20261021.fa.md).

**Known limitation.** When two causally plausible payers share a credit (amount reuse across a minute, or an unpaid prior holder who engaged within 24 h), it stays manual: the bank SMS carries no payer reference.

**Still unverified:** real Telegram clients, the physical SMS phone, and an owner-run real low-value payment.

**Rollback.** Redeploy `71bbb43`, then `alembic downgrade 0027_p5_part3`. The downgrade refuses while receipt exclusions, released-while-open reservations or a recorded broadcast stop exist; use forward recovery in that case.

## P5 — Post-live bot and PasarGuard reliability — PART 1 MERGED (#36), PART 2 MERGED (#37), PART 3 MERGED (#38, `main` `71bbb43`)

**Part 3 (owner-authorized 2026-10-18, design pause waived for this task only)** on branch `feat/p5-part3-quota-branding-chat-commerce` from `main` `8cbee3a`; merged as PR #38 (`main` `71bbb43`, verified from git history 2026-10-20; deployment state not recorded here); migration `0027_p5_part3` (additive). New plans/TestOffers sell 1 gig = 1 GiB (PasarGuard v5.4.1 displays base 1024; 30 → 32,212,254,720 bytes) with per-version/per-order unit snapshots so historic bytes, prices and COGS are unchanged; plan/TestOffer-named service labels with per-customer suffixes; «سرویس‌ها»/«کیف پول» Home buttons; durable removal of routine bot messages (service deleted, ready/activation notices, QR, input errors, replaced screens, processed inputs) while money/support/evidence/warnings stay; per-installation brand across bot, Home image, notifications, Admin and payment Mini App, installer question, owner-confirmed Telegram profile sync with read-back; product state control + catalog readiness reasons (fixes the empty shop: products start disabled and publishing never enabled them); kind-aware bank destination numbers (phone-as-card rejected); bot polling heartbeat (fixes the false "no polling confirmation" warning). Item status: FIXED (local) U01, U09 (wordmark), U13 (completed), U14, decisions A–D, C01–C03, C08; live checks pending: PasarGuard display of a new 30-gig plan, iPhone/Android chat behaviour, Telegram profile sync on the real bot, real low-value purchase. Details: [P5 master plan §15](P5_LIVE_BOT_RELIABILITY_MASTER_PLAN.md#15-part-3-implementation-record-2026-10-18--implemented-pending-owner-review), owner runbook [P5_PART3_FIRST_SALE_RUNBOOK.fa.md](P5_PART3_FIRST_SALE_RUNBOOK.fa.md), brand audit [P5_PART3_BRAND_AUDIT.md](P5_PART3_BRAND_AUDIT.md).

Part 3 tests (local; PostgreSQL 16, Redis): `uv run ruff check . && uv run ruff format --check . && uv run mypy src` clean; `alembic upgrade head && alembic check` clean; full `uv run pytest -q` — see PR description for the final count; new suites `test_p5_part3_{quota,labels,menu,chat,branding,brand_audit,bank_destinations,commerce}.py`; installer `pytest -q scripts/installer/tests`; Admin/payment `npm run typecheck`, `npx eslint apps`, `npm run test --workspace=@flexvpn/admin`, `npm run test:bff --workspace=@flexvpn/payment`, both `next build`s; Playwright `apps/admin/tests/p5-part3-visual.mjs` (Chromium emulation, production build).

**Part 2 (owner-authorized 2026-10-18, intermediate design pause waived by the owner for this task only)** on branch `feat/p5-part2-telegram-reliability` from `main` `e313380`; one PR, not merged or deployed, no migration. Post-merge CI failure fixed first (test window used transaction-start `now()`; production accounting unchanged). Redis-backed FSM, universal `/cancel`/«لغو»/«انصراف», GiftRenewal code flow repaired (X01, reproduced), old/unchanged-screen toasts, text-only service detail with last verified update and real «بروزرسانی وضعیت», QR progress and `QR اتصال — <name>` caption, idempotent rename with superseded-proposal refusal and Persian normalization, concise Admin trial screen with a lookup that never traps, deletion of processed temporary inputs, payment Mini App re-check on return, Home PNG CPU p50 30 → 11 ms (same pixels), 159-handler machine-checked matrix with fuzzing. Item status: FIXED (local) U04–U08, U10–U13 (U12: caption; client remark investigation only), X01, X04, X05 UI, X07, X10–X12; PARTIAL U09 (branding Part 3); PENDING U01, U14 (Part 3). Real Telegram/PasarGuard/iPhone/Android acceptance pending the owner checklist. Details, timings, tests and rollback: [P5 master plan §14](P5_LIVE_BOT_RELIABILITY_MASTER_PLAN.md#14-part-2-implementation-record-2026-10-18--implemented-pending-owner-review).

| Part 2 check (local) | Result |
| --- | --- |
| Backend full suite (`uv run pytest -q`, PostgreSQL 16 + Redis) | first run: 1662 passed, 2 failed (a raw `.answer(` call caught by the P2 guard; stale-usage time lost without a poll row) — both fixed; rerun: FULL2 |
| New Part 2 suites (`test_p5_bot_flows`, `test_p5_bot_services`, `test_p5_admin_trials`, `test_p5_callback_matrix`) | 26 passed (repeated runs) |
| Finance regression (`test_phase5b3_profit` ×5, reports, refunds, renewal admin, ledger, paid cycle) | 113 passed; the repaired test fails on the old helper with the CI values |
| `ruff check`, `ruff format --check`, `mypy src`, `alembic check` (fresh DB at head) | clean; no new migration |
| Web: `npm run lint`, `npm run typecheck`, `npm run build`, payment `test:bff` (+ resume test), admin `test` | all passed (lint, typecheck, build both apps, payment BFF + resume, admin logic + BFF) |
| GitHub CI on the PR | see PR checks |

**Owner-reported after the PR #36 merge (2026-10-18, not independently observed):** new trial, account creation with an 8-character username, duplicate-trial prevention, new link and VPN connection, first-connection behavior, existing services and link rotation work on the owner's installation.

### Part 1 record (2026-10-15)

**Part 1 (owner-authorized 2026-10-15)** on branch `claude/flexvpn-p5-part-1-c4yojh`, not merged or deployed. New `ops` service = single PasarGuard executor (PostgreSQL LISTEN/NOTIFY + durable outbox, advisory executor lock, bounded slots, pooled HTTPS), 8-character usernames bound before the only create, state-aware polling with backoff and due index, manual-refresh backend, urgent/bulk Telegram lanes, idempotent trial taps, fault-isolated provider jobs, lighter alert sweep, migration `0026_p5_ops_engine`, installer/manager 1.1.0 integration. Local evidence: trial claim → verified account p50 0.17 s (was p50 99.5 s, range 81–116 s, on the 60 s beat), full suites in the P5 record. Live PasarGuard/Telegram timing and real-client first connection remain unverified. Details, item status and rollback: [P5 master plan §13](P5_LIVE_BOT_RELIABILITY_MASTER_PLAN.md#13-part-1-implementation-record-2026-10-15--implemented-pending-owner-review). Parts 2 and 3: not started, separate approval.

### Original planning record

The owner approved a new **separate P5 planning scope** based on an actual first PasarGuard-backed trial test, with 14 owner items (`P5-U01`–`P5-U14`) and 12 additional reported findings (`P5-X01`–`P5-X12`). **Canonical complete approved decisions and three-part plan: [P5_LIVE_BOT_RELIABILITY_MASTER_PLAN.md](P5_LIVE_BOT_RELIABILITY_MASTER_PLAN.md)**. The phase is **not implemented, not tested, not deployed**; all original issues remain open pending engineering. Historical P3 200-active-user load testing remains **deferred/unverified** and is out of the new P5 scope; small concurrency/idempotency correctness tests remain required. Next step: **owner reviews saved GitHub documents**, then author Part 1 prompt only after owner confirms, then Claude must explain its proposed Part 1 and get a **second explicit coding approval**. No source-code, migration, PR, merge or production change is authorized by this record.


## Quality roadmap P4 — installer, Caddy permissions, Admin Back (U01, U02, U03, U06) — 2026-10-14

Branch `claude/flexvpn-p4-installer-admin-uyno61` from main `cd86419`. The owner approved going
directly to P4; **P3 (200 active users) is deferred and not completed.** Evidence ledger in
`docs/archive/QUALITY_PERFORMANCE_PHASE_PLAN.md` §8 P4-E. No migration, no backend, payment, wallet,
ledger, PasarGuard or Telegram-bot change. Nothing deployed; local verification only.

| Module | Status | Evidence |
| --- | --- | --- |
| English-only wizard layout: parts, progress, short help, defaults, numbered choices, narrow/SSH/`NO_COLOR` (U01) | Implemented, tested locally | `test_wizard.py`, real PTY test, regenerated terminal images |
| Back to every pre-apply question, numbered review with edit, dependent re-asks, secrets keep/replace, prerequisites installed only after Apply (U02) | Implemented, tested locally | `test_wizard.py` (21 tests) |
| Caddy access repaired on install/update/repair; service-account adapt check; running-config check; Caddyfile mode kept; doctor check (U03) | Implemented; reproduced and verified with real Caddy 2.6.2 as `caddy`; CI step added | `test_caddy_access.py` (11), §8 P4-E table, `installer.yml` |
| One Admin Back rule, history index, in-page editor layers, scoped unsaved guards, desktop Back (U06) | Implemented; browser-emulated | `admin-web.mjs`, `flex-os-visual.mjs` section `back` |
| Admin Web audit addendum: PasarGuard connection setup (server-side secret reference), provider error codes, uncertain-operations list, version re-selection, auto-renew pause, Back on every page but Home, create-page permissions, safe Telegram IDs, confirmations | Implemented; browser-emulated; backend filter tested | `docs/archive/ADMIN_WEB_AUDIT_P4.md`, `test_p4_admin_audit.py`, `admin-web.mjs`, `flex-os-visual.mjs` section `audit` |
| Review follow-up: Caddy rollback after a failed reload or running-config check (previous Caddyfile, site file and manifest restored and reloaded); PasarGuard connection URL with a path refused by the Admin, backend and installer | Implemented; rollback verified with real Caddy 2.6.2 | `test_caddy_access.py`, `test_config.py`, `test_p4_admin_audit.py`, `admin-web.mjs`, §8 P4-E follow-up |
| Owner run of the new wizard; real devices/Telegram for Admin Back; full `flexvpn update` with a release; live PasarGuard connection test | Pending (owner) | — |

## Quality roadmap P2 — premium Telegram UX (U04, U05, U07–U11) — 2026-10-14

Branch `feat/p2-premium-telegram-ux` from main `fee6f57` (P1 merged as PR #33). Evidence ledger
in `docs/archive/QUALITY_PERFORMANCE_PHASE_PLAN.md` §6 P2-G; design in `docs/TELEGRAM_PRESENTATION.md`.
Migration `0025_p2_presentation` (additive). Nothing deployed. Local verification only: real
Telegram clients and the owner's visual acceptance are still required before P2 is VERIFIED.

| Module | Status | Evidence |
| --- | --- | --- |
| Home photo only on Home: photo→text send + background retire, text→photo in-place media edit, ordered per chat, double-tap safe (U04) | Implemented, tested locally | `test_p2_telegram_ux.py` transitions; `bench_p2_navigation.py` vs main |
| Exactly-once callback answers; membership popup before the gate; recheck popup; `/start` gate (U05) | Implemented, tested locally | `test_p2_telegram_ux.py` |
| Shared screen layout, RLM/isolate bidi, escaping, Latin digits, exact toman (U07) | Implemented, tested locally; HTML reviewed | `test_p2_telegram_ux.py` |
| Premium emoji snapshot, 17 new keys, button icons, Unicode retry/backoff, notifications (U08) | Implemented, tested locally; not tried with a real Premium owner account | `test_p2_telegram_ux.py`, `test_p2_presentation_migration.py` |
| Official button styles across customer and admin screens (U09) | Implemented, tested locally | style tests; audit 44 → 101 styled |
| Dashboard and service card redesign, Latin digits, versioned caches (U10) | Implemented; images inspected | `docs/assets/telegram/`, golden hashes, digit test |
| Classic default, `/rich`, `/classic`, account toggle, Rich screens with classic recovery (U11) | Implemented, tested with mocked Telegram; real clients not verified | `test_p2_telegram_ux.py`, DB preference test |
| Real-device visual acceptance, Rich on old clients, 200 active users | Pending (owner devices; P3) | — |

## Quality roadmap P1 — speed, CPU and concurrency (U12, U13, U14) — 2026-10-14

Branch `feat/p1-performance-concurrency`; full evidence ledger (V1–V15, R1–R12, S1–S12,
before/after table) in `docs/archive/QUALITY_PERFORMANCE_PHASE_PLAN.md` §5 P1-D. No migration, no
business-rule change, nothing deployed. Status is local verification only; production latency and
CPU still need an owner-approved deployment and observation.

| Module | Status | Evidence |
| --- | --- | --- |
| Dashboard/service-card renderer (static layers, byte-identical output; 896→64 ms, 671→36 ms CPU) | Verified (local) | `test_p1_performance.py` golden hashes |
| Bounded image + Telegram file-ID cache (Home, banners), single-flight render | Verified (local) | `test_p1_performance.py` |
| Identity ingress without lock 830009 / writes for known users; locked path for new/changed users | Verified (local, concurrency) | `test_p1_performance.py`, `test_phase4a_bot.py`, `test_identity.py` |
| Lock-free service labels, single-session Home and service detail, batched emoji/texts | Verified (local) | `test_p1_performance.py`, bot suites |
| Navigation proceeds while 830009 is held; financial mutations keep the lock | Verified (local) | `test_navigation_proceeds_while_payment_lock_is_held` |
| Checkout/handoff/access-link/recovery DB work off the event loop | Verified (local) | `test_checkout_waits_for_payment_lock_without_blocking_event_loop`, paid suites |
| Membership: cached for navigation within Admin window, fresh at sensitive checkpoints, fail-closed | Verified (local) | `test_membership_cache_policy`, `test_promotions_controls.py` |
| Callback answer concurrent with screen edit (exactly once) | Verified (local) | `test_p1_performance.py`, bot suites |
| Bot executor (16 threads) and DB pool/timeouts | Implemented; benchmarked | `bench_p1_navigation.py` |
| Worker: per-process engine, overlap guard, heartbeat healthcheck; payment beat 30 s unchanged | Verified (local real worker+beat; tests) | `test_p1_performance.py`, `test_sms_settlement.py` |
| PasarGuard shared verified TLS context | Verified (local) | `test_pasarguard.py` |
| Compose: lighter healthchecks, log rotation | Config validated (`docker compose config`) | — |
| Production CPU/latency, real Telegram clients, 200 active users | Pending (owner deployment; P3) | — |

## Public release preparation — installer, server manager and bilingual documentation — 2026-10-12

Branch `feat/public-release-installer-docs`; evidence in `docs/archive/PUBLIC_RELEASE_CHECKPOINT.md`.
No business rule, ledger, authorization or subscription behaviour changed. Nothing deployed.

| Module | Status | Evidence |
| --- | --- | --- |
| Read-only preflight (OS, resources, ports, proxies, panels, Docker projects) | Verified (sandbox, CI) | `test_core.py`, CI "Preflight is read-only" |
| Guided installer, consented prerequisites, resumable phases | Verified (sandbox Ubuntu 22.04/24.04, CI) | `test_core.py`, `test_regressions.py`, CI disposable-install |
| Scoped Caddy / Nginx integration, manual mode | Caddy verified (sandbox, CI); Nginx rendering and routing verified with Nginx 1.27 in a container; host-Nginx installer flow unit-tested | `test_safety.py`, `test_regressions.py` |
| English-only `flexvpn` manager (status, logs, doctor, config, bot, provider, payments) | Verified (sandbox, CI) | `test_server_tools_are_english_only`, CI manager step |
| Backups, verify, export/import, guarded restore, server migration | Verified (sandbox; CI backup/verify/restore) | `test_safety.py`, CI |
| Updates from the official repository with backup and health gate | Verified (sandbox with a local release repository) | `test_safety.py` |
| App-only uninstall, repair, purge of owned resources only | Verified (sandbox, CI) | CI removal and purge steps |
| Proxied SMS webhook scheme (`FORWARDED_ALLOW_IPS` gateway trust) | Verified (sandbox through Caddy and Nginx) | `test_config.py` |
| Bilingual README, installation guides, troubleshooting, FAQ; project files | Complete | `scripts/docs/check_links.py` in CI |
| Real DNS/TLS, Telegram, bank SMS, PasarGuard; arm64; non-Ubuntu | Pending owner live execution | `PUBLIC_RELEASE_CHECKPOINT.md` §3 |
| Licence, visibility, PasarGuard test hostname in history | Owner decision | `PUBLIC_RELEASE_CHECKPOINT.md` §4–5 |

## Phase 6 — Customer Telegram experience, wallet and payment-only Mini App — 2026-10-11

Branch `feat/phase6-stage-a-customer-preview`, migration `0024_phase6_customer_wallet`; evidence in
`docs/archive/PHASE6_CHECKPOINT.md`; owner installation in `docs/DEPLOYMENT_MANUAL.md`. Nothing deployed.

| Module | Status | Evidence |
| --- | --- | --- |
| Dashboard image (wallet right, services center, referrals left) and service card image | Verified (local) | `test_phase6_bot.py`, rendered PNG review |
| Funding choice (cash / bonus / combined / none) before payment | Verified (local) | `test_phase6_bot.py` |
| Wallet history, direct top-up through the existing payment pipeline | Verified (local) | `test_phase6_wallet.py`, `test_phase6_api.py` |
| Tiered top-up bonus (off by default, no built-in values) | Verified (local) | `test_phase6_wallet.py` |
| Cash transfers by numeric Telegram ID, Admin reversal | Verified (local) | `test_phase6_wallet.py`, `test_phase6_api.py` |
| Device guides (Admin-configured or built-in approved apps; no invented links) | Verified (local) | `test_phase6_bot.py` |
| Account summary | Verified (local) | `test_phase6_wallet.py` |
| Payment-only Mini App redesign, late payment, support handoff, bank icon | Verified (local, browser emulation) | `test_phase6_api.py`, `bff-security.mjs`, headless screenshots |
| F16 acknowledgement (5 s until 2 successful payments, Admin-set, server-timed) | Verified (local) | `test_phase6_api.py`, `test_phase6_wallet.py` |
| Admin `/wallet-settings`, `/wallet-activity`, top-up review | Implemented; lint/typecheck/unit tests | `admin-web.mjs`, `test_phase6_api.py` |
| Production compose override + Caddy example | Config validated (`docker compose config`) | `docs/deploy/` |
| Real Telegram clients, real bank SMS/payments, PasarGuard | Pending owner live execution | `PHASE6_CHECKPOINT.md` §8 |

Final audit 2026-10-12 (`PHASE6_CHECKPOINT.md` §9): eight defects fixed with regression tests
(abandoned top-up expiry, acknowledgement insert race, stale transfer confirmation, main-menu
wallet charge, main-menu guide fallback, exhausted service label, Mini App session expiry,
deployment manual upgrade/rollback safety). Verdict: development complete, pending owner live
verification.

## Phase 5-B3 — Advanced administration, BI, backups, content and settings — 2026-10-11

Branch `feat/phase5-b3-advanced-management`, migration `0023_phase5_b3_management`; evidence in
`docs/PHASE5B3_CHECKPOINT.md`.

| Module | Status | Evidence |
| --- | --- | --- |
| Business dashboard (sales, customers, refunds, commissions, chart, top spenders) | Verified (local) | `test_phase5b3_reports.py` |
| Net profit (owner-approved policy 2026-10-11: settlement-time revenue, new-traffic COGS from order snapshot, refunds in decision period, ledger credit expense, no VAT) | Verified (local) | `test_phase5b3_profit.py` (purchase, discount, mixed funding, commission, renewal carryover, refund period, payout no double count, catalog edit, partial GB, Tehran day, permissions) |
| Reports + CSV/XLSX export | Verified (local) | `test_phase5b3_reports.py`, admin BFF test |
| Backups (schedule, retention, verify, download, delete, Telegram via injected sender) | Verified (local) | `test_phase5b3_backups.py` |
| Restore (isolated drill, staged restore after emergency backup) | Verified (local, synthetic) | `test_backup_loss_isolated_restore_and_integrity`, CLI test |
| Maintenance switch, bot middleware, auto-renew pause, emergency CLI | Verified (local, mocked Telegram) | `test_phase5b3_content.py` |
| Bot texts, banners, terms/privacy buttons | Verified (local) | same |
| Media assets, bank icons | Verified (local) | same |
| Web emoji management | Verified (local) | same |
| Admin Web pages (/business, /reports, /backups, /settings, /bot-settings, /channels, /guides, /content, /emoji, /bank-icons) | Implemented; lint/typecheck/unit+BFF tests | `apps/admin/tests/admin-web.mjs` |
| Compose worker with embedded beat, backups volume, PostgreSQL client in image | Implemented; CI container job | `.github/workflows/ci.yml` |

## Cross-phase bug audit — 2026-10-11

Branch `fix/cross-phase-quality-audit` from main `b01331b`; no migration. Fixed: Q-B1 bot ticket
context RBAC (P1), timely receipt shown as expired / offered a late claim (P2), floored catalog
price display (P3). Details and evidence: [CROSS_PHASE_BUG_AUDIT.md](CROSS_PHASE_BUG_AUDIT.md).

## Phase 5-B2B — Support, Communications & Final Integration (TASK 2) — 2026-10-11

Branch `feat/phase5-b2b-communications` from main `3ff1452`; no migration; no new permission
code. Details: [PHASE5B2B_CHECKPOINT.md](PHASE5B2B_CHECKPOINT.md).

| Capability | Status | Evidence |
| --- | --- | --- |
| Support Inbox: real queues, counts, exact search, filters, pagination | Verified locally; browser-emulated | `test_phase5b2b_communications.py`; `b2b-visual.mjs` |
| Conversation: complete keyset history, events, reply, attachments, stale/idempotent handling | Verified locally; browser-emulated | same |
| Assign/priority/close/reopen with RBAC, audit and notification intents | Verified locally | same |
| Web Admin principal on the shared support domain (no fabricated Telegram identity) | Verified locally | revoked/deactivated, Telegram path unchanged tests |
| Private attachment download/upload relays (sniffed, 10 MB, ticket-bound, no-store) | Verified locally | backend tests + `admin-web.mjs` BFF tests |
| Broadcast workspace: approved audiences + counts, text composer, confirmation, history/progress (failed vs uncertain) | Verified locally; browser-emulated | same; no network sends |
| Copy/forward broadcasts | Bot handoff only (verified source) | checkpoint §2 |
| Notification Studio: full catalog, per-template stale-checked save, mandatory protection, preview | Verified locally; browser-emulated | same |
| Alert thresholds editor | Verified locally (persistence + `evaluate_alerts` effect); browser-emulated | same |
| Support settings editor | Verified locally (persistence + bot `customer_content`); browser-emulated | same |
| Mission Control / Workboard / Flex 360 / Spotlight support integration | Verified locally (search); browser-emulated | same |
| Real Android/iOS devices, Telegram clients, WebKit | Not verified | not available in this environment |

## Telegram Admin Quick Operations — 2026-10-11

Branch `feat/telegram-admin-quick-operations` from main `116ac44`; migration `0022` registers
`subscriptions.manual_free` (no grant backfill). Details:
[TELEGRAM_ADMIN_QUICK_OPS_CHECKPOINT.md](TELEGRAM_ADMIN_QUICK_OPS_CHECKPOINT.md).

| Capability | Status | Evidence |
| --- | --- | --- |
| Permission-aware quick menu («عملیات سریع» + «بیشتر») in the native bot | Verified locally | `test_telegram_admin_quick.py` (menu visibility, ingress) |
| Free service creation (self / other / from plan screen / from customer) via `create_manual_service` under dedicated `subscriptions.manual_free` | Verified locally | same: no order/hold/journal/payment, stock, audit, scope, idempotency, end-to-end handlers |
| Verified Telegram admin principal (`TelegramAdmin`), fresh per-action authorization | Verified locally | revocation/deactivation/block tests |
| Customer Quick View with permission/scope-gated actions | Verified locally | scope tests |
| Service Quick Management (state, traffic, expiry, pending ops, failures, enable/disable intents) | Verified locally (mock PasarGuard) | disable→enable lifecycle test; no live provider |
| Payment review queue/detail, protected receipt, three separate decisions via `decide_review` | Verified locally | decision isolation + end-to-end ACCEPT |
| Wallet card + manual CASH credit (`cash_grant`) | Verified locally | ledger/idempotency test |
| Problem orders and system status (reuses Flex OS `build_overview`) | Verified locally | overview permission test; existing `test_flex_os_operations.py` |
| TestOffer view/reset, plan stock, block/unblock | Verified locally | permission tests |
| Existing tickets, broadcasts, emoji management | Unchanged; reached from «بیشتر» | `test_phase4b_bot.py` |
| Real Telegram clients / live PasarGuard | Not verified | no bot token or production access in this environment |

## Phase 5 — Flex OS Foundation (TASK 1) — 2026-10-11

Branch `feat/phase5-flex-os-foundation` from main `1361a46`; no migration, no business-rule
change. Details: [PHASE5_FLEX_OS_CHECKPOINT.md](PHASE5_FLEX_OS_CHECKPOINT.md); contract:
[FLEX_OS_MASTER_PLAN.md](../FLEX_OS_MASTER_PLAN.md).

| Capability | Status | Evidence |
| --- | --- | --- |
| Flex OS design system, workspace shell, mobile bottom bar + launcher | Verified locally; browser-emulated | `admin-web.mjs`; `flex-os-visual.mjs` 324/324 (Chromium) |
| Safe area / viewport / keyboard / Telegram feature-detected integration, history-aware Back | Browser-emulated (simulated Telegram host) | `flex-os-visual.mjs` §3, §6 |
| Mission Control + `GET /admin/operations/overview` | Verified locally | `test_flex_os_operations.py`; browser-emulated UI |
| Spotlight + `GET /admin/search` | Verified locally | `test_flex_os_operations.py`, `admin-web.mjs`; browser-emulated UI |
| Flex 360 customer workspace | Browser-emulated | `flex-os-visual.mjs` |
| Workboard (read-only Flowboard), Pulse | Browser-emulated; limited by available data | checkpoint §6 |
| Studio foundations (editor/preview, sticky actions, unsaved guard) | Verified locally (guard browser-emulated) | used on تنظیمات مالی |
| Existing pages retrofit | All 40 routes browser-verified in Light and Dark | checkpoint §3 |
| Full backend regression | Verified locally | 1396 passed (first pass); completion pass: see checkpoint §5 |
| Graphite Dark Theme (Light default / Dark / System), Telegram + OS sync, no flash | Verified locally + browser-emulated | `admin-web.mjs` (resolution, boot script, WCAG token pairs); `flex-os-visual.mjs` §1, §8 |
| Unsaved-change guard on Back/Forward, Android Back, Telegram BackButton, links, Spotlight | Browser-emulated | `flex-os-visual.mjs` §9 |
| Orders fulfillment filter `GET /admin/orders?fulfillment=` | Verified locally | `test_flex_os_operations.py` |
| 23 secondary Admin pages | Browser-emulated (8 widths, Light + Dark, contrast, UI RBAC) | `flex-os-visual.mjs` §1, §11 |
| Real Android/iOS browsers, Telegram clients, WebKit | Not verified | No device/WebKit access in this environment |
| Support Inbox, broadcasts, notification Studio, thresholds/support settings | Delivered in TASK 2 (see Phase 5-B2B above) | `PHASE5B2B_CHECKPOINT.md` |


## Phase 5-B2A — Admin commerce & financial operations — 2026-10-10

Branch `feat/phase5-b2a-commerce-finance` from main `5257f5a`; the completion commit adds
migration `0021_reseller_orders_read` (owner decisions R1–R3, P1). Details:
[PHASE5B2A_CHECKPOINT.md](PHASE5B2A_CHECKPOINT.md) §8,
settings: [ADMIN_SETTINGS_REGISTER.md](../ADMIN_SETTINGS_REGISTER.md).

| Capability | Status | Evidence |
| --- | --- | --- |
| Orders / attempts / settlement Admin views | Verified locally | `test_admin_finance.py`; stubbed browser run |
| Payment review queue, receipt viewing, A/B/C decisions | Verified locally | `test_admin_finance.py` (retry, stale, concurrent, cash≠settle, reject no effect), existing `test_sms_settlement.py`; BFF receipt relay tests |
| Banks, destinations, payment policy editor | Verified locally | `test_admin_finance.py` (idempotency, masking, next attempt uses policy) |
| SMS devices, mappings, senders, parsers, SMS policy, event list | Verified locally | `test_admin_finance.py`, existing SMS suites |
| Wallet list/detail, grants, zeroing, journal inspection | Verified locally | `test_admin_finance.py` (holds preserved, balanced entry), `test_promotions_controls.py` |
| Refund list/detail, review, payout, policy | Verified locally (UI over existing API) | `test_refunds.py`, `test_admin_finance.py` policy persistence |
| Discount codes, promotional grants, referral rate/records | Verified locally | `test_promotions_controls.py`, `test_admin_finance.py` |
| Reseller eligibility + per-version reseller prices, purchaser-based quotes, no discount stacking, «نمایندگان» UI | Verified locally | `test_resellers.py`, `test_reseller_migration.py`, `admin-web.mjs`; real-API Chromium run |
| Independent `orders.read` (P1); `resellers.read`/`resellers.manage` | Verified locally | `test_resellers.py` role combinations, revocation, private endpoints denied |
| F16 payment/checkout acknowledgment friction (5 s, success threshold) | Deferred | Corrected classification (checkout, not refunds); needs checkout-UX setting + success counter |
| Manual SMS-evidence linking UI, raw SMS view, bank icon upload | Deferred | See checkpoint §6 |
| Support/broadcast/template UIs (B2B); dashboard/reports/exports/backups (B3) | Not started | Out of B2A scope |
| Live Telegram / SMS phone / PasarGuard | Environment-unverified | Not exercised |

## Phase 5-B1 — Admin core operations — 2026-10-10

Branch `feat/phase5-b1-admin-core-operations` from main `e32fd0f`; migration head
`0020_admin_core_scope`. Details: [PHASE5B1_CHECKPOINT.md](PHASE5B1_CHECKPOINT.md).

| Capability | Status | Evidence |
| --- | --- | --- |
| GLOBAL/OWN scope, customer assignment, scoped customers/services/block | Verified locally | `test_admin_core.py`, `test_admin_services.py` (scope in SQL, direct-ID 404, live revocation, assignment races) |
| Admin & Role management, escalation/owner protection | Verified locally | `test_admin_core.py` (identity resolution, authority limits, stale/concurrent edits, session revocation) |
| Manual Admin service (no wallet/order, finite stock −1) | Verified locally | `test_admin_services.py` + `test_live_provisioning.py` matrix with synthetic panel |
| Catalog/plan/pricing, inventory, provider Groups/Profiles, TestOffer UI | Verified locally (UI) | Existing domain suites + web logic/BFF tests + stubbed-API browser run; not live |
| Admin login replay fence | Verified locally | `test_login_proof_is_single_use_and_stores_only_a_digest`, concurrent replay test |
| Admin login throttling | Not implemented | No trustworthy client-IP source; ingress rate limit recommended for release hardening |
| Gift renewal one-time code | Unchanged | See Phase 4-B |
| Orders/payments/support/reports/backups Admin UIs | Not started | Phase 5-B2/B3 |
| Live Telegram / PasarGuard | Environment-unverified | Not exercised |

## Phase 5-A — secure Admin Telegram Mini App foundation — 2026-10-10

Branch `feat/phase5-a-admin-foundation` from main `bd1afd1`; no migration. Details:
[PHASE5A_CHECKPOINT.md](PHASE5A_CHECKPOINT.md).

| Capability | Status | Evidence |
| --- | --- | --- |
| Admin Telegram initData ingress / session issuance | Verified locally | `test_admin_console.py`: valid owner/admin, forged, stale, tampered, missing, malformed, non-admin, unlinked, inactive, CSRF/Origin, generic 401 |
| Current admin, live RBAC, logout | Verified locally | permission/role/activation changes take effect on the existing session; payment/customer credentials rejected |
| Read-only audit viewer | Verified locally | `audit.read`, server pagination, filters, safe fields only |
| Bot entry for admins | Verified locally | web-app button only for current admins with a permission |
| Admin shell, BFF, responsive RTL navigation | Verified locally | `npm test --workspace=@flexvpn/admin` (logic + BFF with fake backend), lint/typecheck/build, browser screenshots (mobile/desktop) |
| Live Telegram Mini App launch | Environment-unverified | Not exercised against Telegram |

## Phase 4-B — notifications, support and service lifecycle — 2026-10-10

Branch `feat/phase4-b-notifications-support-service-lifecycle` from main `ec49ecd`; migration
head `0018_notify_support_lifecycle`. Details: [PHASE4B_CHECKPOINT.md](PHASE4B_CHECKPOINT.md).

| Capability | Status | Evidence |
| --- | --- | --- |
| Telegram delivery consumer | Verified locally | Outbox claim/ack, per-recipient ledger, sent-once/uncertain-never-resent, permanent vs retryable vs flood classification, bounded backoff, blocked-customer skip, admin permission recheck (`test_phase4b_notifications.py`) |
| Notification templates | Verified locally | Defaults, safe variable allowlist, mandatory flags, audited versioned overrides and admin API (`test_phase4b_notifications.py`, `test_phase4b_support.py`) |
| Usage/time warnings | Verified locally | Highest-only, once per cycle, exhaustion suppresses lower warnings, expiry notice once |
| Support tickets | Verified locally | Customer/admin lifecycle, isolation, attachment sniffing/privacy, duplicate updates, open cap, RBAC, stale versions, append-only history, audit (`test_phase4b_support.py`) |
| Broadcasts | Verified locally | ALL/BUYERS (gift purchaser counts, beneficiary-only excluded), own-chat copy/forward source, idempotent creation, no duplicate delivery, progress counts (`test_phase4b_lifecycle.py`) |
| Service link/QR/timeline/deletion | Verified locally with synthetic provider adapter | Owner-only link, purchaser denied, no state change on view, in-memory QR, safe timeline, deletion blockers/tombstone/history preservation, read-back reconciliation, foreign-account refusal (`test_phase4b_lifecycle.py`) |
| Late payment in bot | Verified locally | Window/ownership gating, idempotent claim, late receipt for manual review (`test_phase4b_bot.py`) |
| Link rotation | Verified locally with source-derived synthetic panel | `rotate_link` provider operation, pre-dispatch credential-digest baseline, single `revoke_sub` call, read-back reconciliation (mutated timeout → success, unmutated timeout → failure, mixed → uncertain/manual review), ownership mismatch, owner-only/duplicate/concurrent requests, entitlement unchanged (`test_phase4b_rotation.py`); not live-tested |
| Gift renewal | Verified locally | One-time owner-issued renewal code (digest only, 48h, single use) selects the target; consumed by the paid order's settlement only (Issue #95, spec §6.5; was: bound at order creation); existing order/payment/fulfillment path (`test_renewal_codes.py`); not live-tested |
| Live Telegram / PasarGuard / deployment | Environment-unverified | Not exercised |

Issues found and fixed during Phase 4-B: no consumer delivered any customer/admin outbox
intent; `broadcast.expand` only ran under Celery beat, which the Compose stack does not start
(the bot delivery loop now also consumes it); flood control must defer, not complete, unclaimed
batch items; legacy migration tests asserted the 0017 head; Docker Compose bot lacked the
private-file volume needed for ticket attachments.

Validation (local PostgreSQL 16.15 and Redis; CI uses PostgreSQL 17):

- Backend full suite after the final (link-rotation) changes: **1294 passed** (2 existing
  deprecation warnings). Focused Phase 4-B tests: **67** (notifications 16, support/admin API 10,
  broadcast/service lifecycle 11, Telegram handlers/late payment 14, link rotation 14,
  migration 2).
- `uv sync --frozen`, `uv lock --check`; Ruff check and format check (174 files); strict mypy
  (106 source files) — all passed. New dependency: `segno` 1.6.6 (pure-Python QR, no transitive
  dependencies), pinned in `uv.lock`.
- Alembic: empty disposable database upgrade → check → downgrade base → upgrade → check, head
  `0018_notify_support_lifecycle`, no drift; 0017↔0018 round trip and guarded downgrade tested.
- Installed wheel outside the checkout: readiness probe (database, schema, Redis) true; router
  build and in-memory QR generation from the wheel succeeded.
- `docker compose config --quiet` passed. Image build could not complete in this sandbox:
  pip inside the build container rejects the sandbox's TLS-intercepting proxy certificate.
  Container smoke is left to CI.
- Web: no web files changed; web checks not re-run.

## Phase 4-A quality/UX audit on the Phase 4-B branch — 2026-10-10

| Defect | Fix |
| --- | --- |
| Order, gift, renewal and link-rotation idempotency keys were derived from the Telegram message ID; because Home edits the same dashboard message, a later purchase/renewal/rotation of the same item replayed the earlier intent (an old order, or a rotation that never ran) | Confirmation buttons carry a per-render nonce (`order-new`, `gift-buy`, `renew-buy`, `svc-rot-ok`); double taps still replay one intent, a re-rendered confirmation is a new intent; nonce-free buttons fail closed |
| `/start` did not leave an active text-input flow, so the next message could be consumed by a stale prompt | `/start` clears FSM state |
| Auto-renew showed «در انتظار تأیید شما» with no way to confirm (the backend recovery decision had no Telegram entry) | Confirm/decline buttons call `auto_renew.confirm_recovery_ready` with a deterministic per-request key; provider failures are reported generically |
| Replacing a screen that could not be edited (text → dashboard photo, over-long caption) left the old screen and keyboard live | The old message is deleted best-effort after the replacement is sent |
| Dashboard PNG rendered on the event loop | Rendered in a worker thread; empty service timeline has an explicit message |

## Phase 4-A release-candidate audit — 2026-10-09

Audited from `5e33ab56b549f7e386aeef7ac9688513599ebbaa` against the code, Phase 2/3 invariants and
the owner's settled A–T decision handoff. GitHub CI on that SHA ([run 37908222794](https://github.com/azumirax/flexvpn./actions/runs/37908222794))
had backend and web green and **containers red**: the smoke step started real polling with the
synthetic CI token (`TelegramUnauthorizedError`). The earlier "verified locally" claims below
did not cover that job.

| Defect | Fix |
| --- | --- |
| CI bot smoke polled Telegram with a synthetic token | CI runs the bot image with a command override that loads the read-only installed config, proves the volume is read-only and builds the routers; `python -m flexvpn.bot` is unchanged |
| Payment BFF security test not run in CI | Added `npm run test:bff` to the web job |
| Referral deep link lost when the first `/start` hit the channel gate | Attribution happens before the gate on first entry only; the welcome is not consumed |
| Expired bank window replayed the same idempotency key forever (wallet stayed reserved) | Attempt key advances per closed/lapsed attempt; double taps still replay; an attempt with a submitted receipt is never replaced |
| Back loops: single-service shortcut, plan lists, gift plan list | Services always open the compact list; plan lists return to their category lists |
| Renewal preview claimed "new validity N days" for every state | State-aware wording mirroring the backend planner (active/On Hold/expired/disabled); order screen shows the backend renewal warning |
| Stale buttons, free text and handler errors went unanswered; emoji `PermissionDenied` escaped | Fallback router, global error handler, explicit permission handling and navigation after saving a mapping |
| Stale text-input flows consumed later messages | FSM is left on any callback outside the active flow |
| Premium button icon duplicated the Unicode fallback | Fallback omitted when a custom icon is rendered |
| Dashboard text sat below the image | Caption shown above media |
| Refund termination kept the service label reserved | `REFUNDED` releases the label like voluntary deletion |
| Referral "commission received" ignored refund recovery | Shows commission minus recovered amounts |
| Receipt API returned 500 on lookup/access loss | Mapped to 401 with `no-store` |
| Mini App action errors replaced the whole checkout; unhandled rejections | Inline retryable errors, guarded copy/refresh, expired-window hint, London Blue accents |
| 1-in-64 flaky credential-tampering test | Tampering always changes the final character |

Validation (PostgreSQL 17.11, Redis 8.0.2, Node 22 locally; CI uses Node 24):

- Backend full suite: **1227 passed**, including 15 new audit regressions
  (`test_phase4a_audit.py` and one receipt-API case). Ruff check/format and strict mypy
  (95 source files) passed.
- Alembic on an empty disposable database: upgrade → check → downgrade base → upgrade → check;
  head `0017_telegram_core_commerce`, no drift. Installed-wheel readiness probe passed.
- Web: `npm ci`, ESLint, TypeScript, both Next production builds and the BFF security test passed.
- Compose: `docker compose config --quiet`; images built and `db redis api worker admin payment`
  healthy; CI HTTP/RTL checks, installer and new bot config smoke passed; container probes
  returned 401 for cookie-less checkout and forged initData and 403 for a cross-origin session.

No migration was added or edited. Real Telegram polling, deployed HTTPS/cookies and live
provider/payment operation remain environment-unverified; GitHub CI for the audit commit is
verified separately.

## Phase 4-A stable checkpoint — 2026-10-09

Phase 4-A native Telegram core and customer commerce is implemented on
`feat/phase4-a-telegram-core-commerce`, continuing from WIP checkpoint
`e03bd9295105317df43536d2c9c7100ca8d9ab7c`. This is a source checkpoint, not a
production release: no real bot polling, deployment, PR, merge, or Phase 4-B/5 work was done.

| Capability | Status | Evidence |
| --- | --- | --- |
| Native customer bot | Verified locally | Modular aiogram polling runtime, trusted private-chat identity linking, first/later start, current channel gate, Persian dashboard/menu, shared Back/Home policy, bounded callbacks and stale-action revalidation |
| Customer commerce | Verified locally | Existing catalog/order/payment, compact service/renewal/auto-renew, new-gift purchase, wallet/referral/account/guides/support and TestOffer services reused; no duplicate financial/provider pipeline |
| Service labels | Verified locally | Presentation-only NFKC/case-insensitive labels, unique per customer across non-deleted services, conflict proposal/confirmation and tombstone release; provider username frozen per service (`fx_<hash>` before P5, 8 random characters for new accounts since P5) |
| Payment-only Mini App | Verified locally | Telegram initData HMAC/freshness/replay checks, existing verified identity, purchaser ownership, short-lived order/attempt session, digest-only persistence, payment-only API and Secure HttpOnly BFF cookie; public token alone is not authorization |
| Emoji registry/admin | Verified locally | 25 semantic fallbacks, retained premium mappings/master switch, trusted entity extraction, live `bot_appearance.manage` checks and append-only appearance events |
| Migration | Verified on PostgreSQL 17.11 | `0017_telegram_core_commerce` directly follows `0016_paid_fulfillment`; focused 0016→0017, downgrade/re-upgrade, seed, permission, trigger and Alembic model-drift checks passed |
| Dashboard preview | Verified locally | Deterministic synthetic London Blue artifact at `docs/phase4a_dashboard_preview.svg`; runtime projection uses authoritative wallet, active-service and referral values |

Validation used a disposable PostgreSQL 17.11 database. There were **82 distinct focused
backend/migration/regression tests passed**: 12 payment-session/schema tests, 21 Phase 4-A
bot/domain/aiogram tests, 24 historical migration regressions, and 25 existing
checkout/receipt/membership regressions. Ruff check and format check passed over 37 changed
Python files; strict focused mypy passed 19 source files. The payment web app passed its focused
BFF security integration, TypeScript check, ESLint, and production build. The existing
Starlette/httpx deprecation warning remains non-failing.

Gift renewal is implemented through one-time renewal codes (see PHASE4B_CHECKPOINT.md).
Wallet top-up remains support-assisted only and creates no financial state. Full tickets,
generic Telegram outbox delivery, broadcasts, config/QR rotation/deletion/timeline, Admin web
UI, general customer Mini App, x-ui, deployment and Phase 4-B/5 remain deferred. Real Telegram
API/polling, deployed HTTPS and live provider/payment operation were not performed. The
container CI job was red at this checkpoint; see the audit section above.

## Historical status synchronization — 2026-10-08

Phase 3-E.3A and Phase 3-E.3B are complete and merged. PR #16 and PR #17 merged
successfully. E.3A post-merge CI, E.3B PR CI (`37824870958`), and E.3B post-merge
main CI (`37827474431`) succeeded. Main at that snapshot was
`39497ede1bcfddc21bc3f80aea0897100efd3491`; current main `17a16d3` adds only the PR #18
status sync.

E.3B extends the E.3A provider fulfillment pipeline to auto-renew and gift
purchase/renewal, preserving exact Group/Profile and beneficiary ownership,
reconciliation/idempotency/lifecycle/inventory rules. Implementation commit:
`25a8268c93931111cf6a917c04d9fc17de813299`; branch CI was `37822136028`; focused
validation recorded 2 focused E.3B tests plus 199 regression tests passed. No new
migration was added; migration head remains `0016_paid_fulfillment`.

This was the pre-Phase-4 snapshot. The Phase 4-A section above supersedes its Telegram/customer
UI status; no production deployment has occurred. Earlier phase sections and checkpoint links
retain historical evidence.

This is implementation evidence, not a production-readiness claim. Phase 1 and the scoped
Phase 2-A.1 identity/access/audit, Phase 2-A.2 admin sessions, Phase 2-B catalog/pricing,
Phase 2-C subscription/provider and Phase 2-D core reliability foundations are implemented
and validated natively. Phase 3-A order/wallet funding and Phase 3-B payment-attempt/receipt
foundation and Phase 3-C payment confirmation/settlement evidence are recorded below.
The latest scoped implementation is Phase 3-E.1, documented below and in
[PHASE3E1.md](PHASE3E1.md). Its final validation and exact-SHA CI gate are recorded separately
from historical results. The Phase 3-D.3 implementation commit
`45a37d50817fda7c0cdef03752509420051cbb31` passed backend, web and containers in
[Actions run 37073225154](https://github.com/azumirax/flexvpn./actions/runs/37073225154),
including 814 backend tests and container startup/readiness. Earlier phase results and
[PHASE2_EXIT_AUDIT.md](PHASE2_EXIT_AUDIT.md) retain historical evidence, including the
then-blocked local image pulls; those are not current CI blockers. No production services
or real credentials were used.

## Phase 1 evidence

| Capability | Status | Evidence |
| --- | --- | --- |
| Python dependency lock and package | Verified | `uv sync --frozen`; imports, lint and strict mypy |
| FastAPI liveness/readiness | Verified | Real HTTP requests; readiness compares PostgreSQL revisions with the packaged migration graph and checks Redis; regression exercises a future head |
| Minimal identity/owner migration | Verified | PostgreSQL 17.11; upgrade, metadata drift check, downgrade and re-upgrade on disposable DB |
| First-install wizard (I01/I02) | Verified | Hidden-input prompt path, optional username, owner plus wildcard role grant, repeat/concurrent install, conflict preservation and DB rollback tests; incomplete grants rejected without regranting |
| Private configuration | Verified | 0600 atomic publication, no overwrite, runtime file/symlink checks, redacted CLI errors; DB failure retains complete config for retry |
| Payment/admin web shells | Verified | Both Next.js production builds, TypeScript and ESLint; HTTP health and Persian RTL page requests |
| Worker process | Verified | Celery worker responds to control ping through Redis; no business tasks claimed |
| Bot process shell | Superseded | Phase 1 configuration reader; Phase 4-A replaced it with the aiogram polling runtime |
| Provider boundary | In progress | Application-side read protocol only; real API and mutation contract still required |
| Local Compose | Blocked | YAML validation passes; image pulls/builds/startup unavailable under current registry access |
| CI | In progress | Native checks and workflow syntax validated; installed-wheel and full container smoke gates configured; remote Actions not run |

Backend result after foundation review: **29 passed, 0 skipped, 0 failed**, including real
PostgreSQL/Redis integration. Four new regression cases failed before the fixes and pass now.
Installed-wheel migration discovery and live API readiness also passed outside the checkout.
`ruff check`, `ruff format --check`, `mypy src`, `alembic check`, web lint/typecheck and both
production builds are required checks. Test data and owner fixtures are synthetic. No real
Telegram or PasarGuard integration was attempted.

ESLint 9.39.5 is pinned because the Next.js React plugin currently fails under ESLint 10;
upgrade the plugin/tool pair together. The installed Starlette test client emits a dependency
deprecation warning for httpx; it does not skip or fail tests.

## Phase 2-A.1 evidence

This authorized slice contributes to **Q42, Q48, Q52, Q53, Q54 and Q64**, plus installation
requirements **I01/I02**. No F## customer/business feature is implemented in this slice;
the coordinated release gate F25 remains outstanding. Full Q/F features remain In progress
where authenticated handlers, management screens or release checks are still missing.

| Capability | Status | Evidence |
| --- | --- | --- |
| User and Telegram identity persistence | Verified | Positive signed-64-bit IDs, unique user links, optional mutable username, active state/timestamps; real DB constraints and rollback tests |
| Trusted Telegram linking helper | Verified | aiogram adapter; bot rejection; concurrent 16-call test creates one user/identity; same username never merges users; linking never unblocks users |
| Owner initialization support | Verified | Reuses existing linked owner; refuses inactive identity; concurrent/repeat install remains safe; first install records one transaction-bound audit event |
| Admin/roles/permission foundation | Verified | Explicit read/manage catalog; role union; default deny; inactive actors denied; fresh revocation across sessions; owner wildcard restricted to installed owner and registered codes |
| Admin audit foundation | Verified | Registered action/target metadata, actor FK, indexes, no raw payload; rollback with action; DB trigger rejects UPDATE/DELETE; referenced actor cannot be deleted |
| Migration `0002_identity_access_audit` | Verified | Upgrade seeded Phase 1 owner without changing IDs/grants; repeat upgrade; downgrade/re-upgrade on guarded disposable DB; Alembic drift checks |
| Authenticated ingress and admin sessions | Verified (Phase 2-A.2 primitives) | Server-side session authentication and protected session routes below; external login transport pending |
| Admin management interfaces / audit viewer | Not started | Models/helpers only; CRUD, section visibility and reports remain later work |

Validation commands from `backend`: `uv run ruff check .`, `uv run ruff format --check .`,
`uv run mypy src`, `TEST_DATABASE_URL=<dedicated *_test URL> uv run pytest -q`, and
`uv run alembic upgrade head` / `uv run alembic check`. All use the frozen dependency lock.
Final backend result: **57 passed, 0 skipped, 0 failed** (29 existing foundation cases plus
28 added cases), against real PostgreSQL 17.11 and Redis 8.0.2. Lint, formatting, strict mypy,
development DB upgrade and Alembic drift check passed. `uv build --wheel` passed; installation
into an isolated temporary package directory and execution outside the checkout verified the
new packaged migration graph, permission catalog, PostgreSQL/Redis readiness and audit trigger.
The existing Starlette/httpx deprecation warning remains; no checks were disabled.
Web files, dependency locks, Docker and CI configuration did not change in this slice;
container startup and remote Actions remain unverified as recorded for Phase 1.

Schema notes: legacy creation timestamps represent migration time. Audit targets are retained
polymorphic UUIDs; actor links are restrictive. Audit immutability applies to ordinary DML,
not privileged schema maintenance/TRUNCATE. Downgrade removes audit/state fields and retains
permission/grant data; it is not a safe production rollback. No business tables, customer UI,
provider calls or payment Mini App changes were added.

## Phase 2-A.2 evidence

This slice contributes backend evidence to **Q47, Q48, Q52, Q53, Q54, Q58 and Q64**;
none of these full product requirements is complete. It starts from merged main
`9f430b3`, reuses Phase 2-A.1 identities, RBAC and audit, and adds no customer flows.

| Capability | Status | Evidence |
| --- | --- | --- |
| Server-side admin sessions | Verified | Dedicated `admin_sessions` table; 256-bit random opaque credentials with admin-only prefix; only SHA-256 digests persisted; UTC creation/expiry/revocation; invalid, expired, revoked, unknown and inactive actors denied |
| Authentication / authorization separation | Verified | Cookie resolves the server-side principal; current permission checks reuse existing access layer; owner wildcard remains scoped; changed role memberships/grants apply immediately to old sessions |
| Protected session API | Verified | `GET /admin/session/current` validates and resolves the principal; `POST /admin/session/logout` revokes current session; `DELETE /admin/session/{session_id}` requires existing `admins.manage`; no issuance or identity-linking HTTP endpoint |
| Browser transport / CSRF foundation | Verified | `__Host-flexvpn_admin_session`, Secure, HttpOnly, SameSite=Strict, Path=/, no Domain (framed Telegram Web launches: `SameSite=None; Partitioned`, issued by the BFF only); absolute expiry; no-store responses; exact HTTPS Origin plus `X-FlexVPN-CSRF: 1` required for mutations; explicit credentialed CORS allowlist; customer cookies/bearer/ID claims rejected |
| Verified ingress handoff | Verified (internal contract only) | `VerifiedAdminPrincipal` → `create_admin_session` in caller-owned transaction → `set_admin_session_cookie`; raw IDs/type mismatches, non-admin and inactive principals rejected; no external proof-verification claim |
| Session audit integration | Verified | Creation/logout/revocation use existing append-only writer in the action transaction; rollback restores both; eight concurrent revocations record one event; no secrets/payloads in audit |
| Migration `0003_admin_sessions` | Verified | Builds on `0002_identity_access_audit`; digest uniqueness/format, admin FK, required UTC timestamps, expiry/revocation constraints and lookup/expiry indexes; seeded upgrade, downgrade/re-upgrade, retained security audit history and Alembic drift checks |
| External administrative login | Pending | Exit decision specifies Telegram Mini App initData verification plus active authorized admin identity; verifier/transport remain unimplemented; no public issuer or development bypass |
| Admin dashboard integration | Pending | Existing web shell unchanged; login UI, management screens and audit viewer are later work |

Ingress contract: only trusted server code that has independently verified the external
proof may construct `VerifiedAdminPrincipal` for an existing active admin. The dataclass
does not verify identity. A future Telegram verifier must reuse `identity.py` linking
after source verification; it must never turn a public ID/username/role payload into this
handoff. Issue within a transaction using the configured session lifetime, and publish
only the HttpOnly cookie after transaction success. No session credential belongs in JSON,
JavaScript, URLs, logs or customer transports.

Operator settings: `FLEXVPN_ADMIN_SESSION_ORIGINS` is a JSON list of exact HTTPS origins
(empty by default, denying mutations); `FLEXVPN_ADMIN_SESSION_LIFETIME_SECONDS` defaults to
28,800 and validates 60..86,400 seconds. Cookies are always Secure; local authenticated
browser testing requires HTTPS. SameSite=Strict requires the admin app and API to be
deployed on the same HTTPS site (same origin or sibling subdomains). The CSRF header is
a fixed non-secret request marker, combined with exact Origin checking and CORS preflight;
no reusable session credential is exposed to browser JavaScript. Production domains/TLS
and external login verification are still pending.

Downgrade destroys sessions but retains append-only audit rows. The restored Phase 2-A.1
audit checks use PostgreSQL `NOT VALID` to preserve newer historical event codes while
enforcing old codes for new rows. Re-upgrade validates the expanded catalog. Audit trigger
and actor constraints are never disabled; this is maintenance, not a production rollback.

Focused validation: **70 passed, 0 skipped, 0 failed** across session/security, settings,
migration, existing access and audit tests on native PostgreSQL 17.11 / Redis 8.0.2.
Complete backend suite executed once at the final checkpoint: **112 passed, 0 skipped,
0 failed** (57 existing tests plus 55 session/security/settings/migration regressions).
Frozen `uv sync --frozen` passed. Commands from `backend`: `.venv/bin/pytest -q --tb=short`
(focused run selects `test_admin_sessions.py`, `test_admin_session_settings.py`,
`test_admin_session_migration.py`, `test_access.py`, `test_audit.py` under `tests/`);
`.venv/bin/ruff check .`, `.venv/bin/ruff format --check .`, `.venv/bin/mypy src`;
`.venv/bin/alembic check`, `.venv/bin/alembic downgrade base`,
`.venv/bin/alembic upgrade head`, then `.venv/bin/alembic check` all passed on the
dedicated `flexvpn_test` database. `uv build --wheel` and isolated wheel installation
outside the checkout verified session imports, packaged migration head, protected API
and actual PostgreSQL/Redis readiness. The existing Starlette/httpx warning remains.

Local CI web gates passed: `npm ci`, `npm run lint`, `npm run typecheck`, both production
builds via `npm run build`, and `docker compose config --quiet`. Web source, dependency
locks and CI are unchanged. Container smoke/build remains blocked by the previously
recorded registry `Forbidden`; pulls were not retried. Remote Actions, external login
verification and deployed HTTPS remain unverified.

## Phase 2-B evidence

Starts from merged main `21293e4` (PR #2). Backend evidence contributes to **Q09–Q11, Q48,
Q50, Q52–Q54, Q62/Q64, F08 and F21**; complete Telegram/admin interfaces and financial
reporting remain outstanding. No full Q/F requirement is marked complete.

| Capability | Status | Evidence |
| --- | --- | --- |
| Catalog hierarchy | Verified | `ProductCategory` → `Product` → `ProductVersion`; internal UUIDs, restrictive FKs, category description/order, category/product names/states and UTC timestamps; PostgreSQL creation/constraint tests |
| Versioned base pricing | Verified | Immediate publication with monotonically increasing per-product version number; positive duration days/traffic bytes/selling rials, nonnegative integer cost-per-GB rials; strict API integer validation and storage bounds; no float money or authoritative toman conversion |
| Snapshot immutability | Verified | Published terms, availability, identity and creation time cannot change through ORM or bulk DML; PostgreSQL trigger tests cover every snapshot field; new terms create a new UUID/version; historical authorized reads retain exact terms |
| Current selection | Verified | Product-row locks serialize numbering/selection; partial unique index enforces at most one current snapshot; resolver checks category, product and version availability together; eight concurrent publications preserve history and leave one current version |
| Availability / retention | Verified | Available, disabled and archived category/product states; permanent archival; no DELETE path and DB triggers prohibit ordinary DELETE on all three tables; disabled/archived records do not resolve as purchasable |
| Admin service/API boundary | Verified | `catalog.py` and `/admin/catalog` primitives reuse server-side sessions, live RBAC and existing cookie/Origin/CSRF checks; four granular `catalog.read/manage` and `pricing.read/manage` permissions; denied, granted, revoked and owner access tested |
| Audit integration | Verified | Existing append-only stream records category/product creation/metadata/state changes, publication and version selection/withdrawal; selection events reference the published/reselected snapshot or the product for explicit withdrawal; catalog mutations and events roll back together |
| Migration `0004_catalog_pricing` | Verified | Next revision after `0003_admin_sessions`; constraints/indexes/immutability triggers; seeded upgrade preserves identities, sessions and grants; repeat upgrade, retained audit on downgrade/re-upgrade and Alembic drift checks |
| Provider mapping / operations | Deferred | Existing provider protocol has no persisted catalog reference to reuse. Product-provider/group/node mapping, actual PasarGuard semantics and provisioning belong to Phase 2-C; no provider calls or credentials added |
| Interface and checkout integration | Deferred | No dashboard UI, Telegram flows or payment Mini App changes; backend services are authoritative; future orders/subscriptions must persist the exact selected version UUID |

Publication has no editable draft stage: each inserted version is a published immutable
snapshot, and `created_at` is its publication time. Only `is_current` selection metadata
may change. Publishing an available version supersedes the previous selection; publishing
a disabled/archived version withdraws it. Re-selecting an existing available snapshot or
withdrawing selection is explicit and audited. Historical snapshots need not remain
selectable to be readable. Category/product disablement immediately gates resolution;
archival is permanent. Product identity/category remain stable, with commercial terms
stored exclusively in versions. Cost may explicitly be zero; retail price, duration and
traffic must be positive. Cost/profit calculations and recognition/rounding policy are
not implemented.

API primitives: category list/create/details/state; products within a category
list/create and product details/state; version publish/list, current resolve, exact
historical read and selection/withdrawal. These endpoints require existing authenticated
admin sessions; internal category/product/current resolver helpers are available to
future trusted bot ingress. `catalog.read` covers category/product metadata; `pricing.read`
covers current/historical terms including cost basis; the corresponding manage grants
control mutations. Unavailable metadata is retained and can be listed explicitly by
an authorized reader. There is no public catalog, checkout or version edit/delete endpoint.

Focused validation: **77 passed, 0 skipped, 0 failed** via
`TEST_DATABASE_URL=<dedicated *_test URL> .venv/bin/pytest -q tests/test_catalog.py tests/test_catalog_migration.py --tb=short`.
The complete backend suite ran once at the final checkpoint: **189 passed, 0 skipped,
0 failed**, including all 112 existing Phase 1/2-A tests, against native PostgreSQL 17.11
and Redis 8.0.2. `.venv/bin/ruff check .`, `.venv/bin/ruff format --check .`,
`.venv/bin/mypy src`, `.venv/bin/alembic check`, downgrade to base, upgrade to head and
repeat drift check passed. The existing Starlette/httpx deprecation warning remains.
`npm run lint`, `npm run typecheck`, both builds via `npm run build`, and
`docker compose config --quiet` passed. The build initially hit a sandbox subprocess
output failure; repeating with the execution permission needed by subprocesses passed
without code/dependency changes. Registry pulls/container startup were not retried and
remain blocked by the previously recorded `Forbidden`. Web source, dependency locks,
Compose and CI configuration are unchanged.

Schema maintenance downgrade destroys catalog tables while retaining permission grants
and append-only catalog audit history using `NOT VALID` checks, following previous
migration conventions; this is not a production rollback. Re-upgrade validates the expanded
audit codes. Immutability/retention guards cover ordinary DML, not privileged schema
maintenance or TRUNCATE. At the Phase 2-B checkpoint, subscriptions/trials were still pending. Phase 2-C below
adds those foundations; orders, checkout, payments, wallet, ledger, reseller prices,
discounts, campaigns, refunds, SMS and receipts remain unimplemented.

## Phase 2-C evidence

Base: merged main `12471fc04d1d914f62c291641cc22d3a58d5063c`; fetched origin and
verified `b5ac9e964c9e588eb5af4481997afb1624470cb9` as an ancestor before editing.
Stale Phase 1 workspace changes were preserved in a local Git stash and not reapplied.
This slice contributes backend evidence to **Q12/Q13/Q15, Q17–Q20, Q48/Q50/Q52–Q54,
Q62/Q64 and F22**. Full customer/admin interfaces and provider-backed lifecycle remain pending.

| Capability | Status | Evidence |
| --- | --- | --- |
| Subscription identity/lifecycle | Verified (domain only) | `Subscription`, `SubscriptionEvent`, centralized transition validation and restrictive DB guard; paid/trial kind stays separate from provisioning/on_hold/active/expired/disabled/error; stable UUID/user/provider account/group references, confirmed term and UTC timestamps |
| Immutable entitlement history | Verified | `SubscriptionTerm` holds initial/renewal/trial grant, exact catalog version/mapping where applicable, durable source UUID, granted/carried/resulting bytes, duration, effective time, intended renewal expiry and observation reference; DB rejects ORM/bulk UPDATE and DELETE |
| Active renewal intent | Verified (domain only) | Subscription row lock plus one-unresolved-operation index; 12 decimal GB + 50 decimal GB = 62 GB; new expiry is effective time + 30 elapsed UTC days; remaining days are never added; confirmed term/expiry stay unchanged until a trusted verified success |
| First VPN-use handoff | Verified (internal contract only) | Extends the existing provider boundary with `VerifiedFirstConnection`; matches subscription/connection/account and applicable confirmed term, records immutable evidence event; on_hold activation/expiry remain NULL until this handoff; public claims, URL/config routes and ordinary admin reads cannot activate |
| Usage/history/freshness | Verified (no polling) | `UsageSnapshot` is append-only, records provider observation and local recording time, fresh-until, opaque reference, remaining and optional used bytes; latest confirmed observation resolves by observation/recorded time; errors/staleness preserve last confirmed data; automated observations add no admin audit noise |
| Provider configuration | Verified (metadata only) | `ProviderConnection`, `ProviderGroup`, `ProductProviderMapping`; HTTPS endpoint without credential/query/fragment, logical secret reference only, no secret resolution or live calls; partial unique index permits at most one enabled PasarGuard master; disabled connection/group/mapping gates new work |
| Historical mapping safety | Verified | Exact product-version and stable group target; target IDs cannot be rewritten; disable old mapping and create a new mapping; existing terms/subscriptions retain their old targets; catalog snapshots and earlier migrations remain untouched |
| Provider operations/history | Verified (intent only) | `ProviderOperation` and append-only `ProviderOperationEvent`; provision/renew/disable intents, unique durable business UUID, immutable entitlement reference, pending/running/succeeded/failed/uncertain status and timestamps; event history retains sanitized error codes; terminal operation rows cannot be rewritten |
| Uncertain result protection | Verified (domain only) | Uncertain work cannot restart or admit another additive intent for the subscription; trusted explicit reconciliation is required before success or confirmed non-application/failure; no worker, retry delivery, general idempotency layer or outbox is implemented |
| Trials/allowance | Verified (domain only) | `TrialPolicy` versions configurable enabled/traffic/duration/lifetime-per-user allowance; `TrialGrant` retains version and allowance snapshot; user-row lock across policies plus unique user/issuance number and allowance CHECK prevent concurrent/duplicate oversubscription; trials provision only as local intent and follow the same first-VPN-use rule |
| Admin API/access/audit | Verified | `provider_config.py`, `subscriptions.py`, `subscription_api.py`; existing admin cookies, exact Origin/CSRF, session revalidation, owner wildcard and six subscriptions/trials/providers read/manage permissions; bounded history lists, configuration management, local trial issuance and disable intent; all administrative mutations use the existing transaction-bound append-only audit |
| Migration `0005_subscriptions_provider` | Verified | After `0004_catalog_pricing`; eleven domain/config/history tables, restrictive/composite ownership FKs, uniqueness, value/time checks, indexes and retention guards; seeded main data retains catalog bytes/prices/timestamps, identities, sessions, permissions and audit; repeat upgrade, downgrade/re-upgrade and drift checks |

API primitives are admin-only: provider connection list/create/details (including enabled state),
connection groups list/create and group details; version mapping list/create/enable;
trial policy list/create/details, retained grants list and local issuance; subscription list
and exact read, terms/usage/state history; provider operation and status history inspection;
subscription disable **intent**. No HTTP path accepts first-use/usage/provider-success evidence,
executes provider calls, creates paid subscriptions, renews services, or manually changes
provider-operation outcomes. Internal future fulfillment primitives resolve an available regular
catalog version and preserve its exact immutable UUID. Later order integration must retain its
selected version and supply a durable source identity; no order fulfillment is claimed here.

Trusted observation types are internal handoffs, not proof verifiers. A later integration must
independently verify actual VPN use, account identity and the exact operation intent before
constructing them. URL fetches, bot views, web visits and config imports supply no such evidence.
Initial/trial term effective time records the grant; first-use history records actual activation.
The confirmed term UUID plus activation/event history reconstructs the confirmed entitlement.
Usage `fresh_until` bounds freshness even if the last sync outcome still says fresh; renewal
checks both that timestamp and sync status. Late observations cannot displace a newer confirmed
sync watermark. Provider counters and simultaneous usage changes must be translated/reconciled
by the future adapter, rather than guessing additive counter updates in the domain.

Validation on native **PostgreSQL 17.11 / Redis 8.0.2**, with frozen dependencies:
- Focused Phase 2-C tests: **108 passed, 0 skipped, 0 failed**. Final targeted run including
  the amended existing route-security test: **109 passed, 0 skipped, 0 failed**.
- Complete suite executed **once**: **295 passed, 0 skipped, 2 failed** out of 297.
  Both were test assertions: the old HTTP route inventory omitted the new protected admin
  primitives, and the new duration test subtracted same-zone timestamps as local wall time
  across DST. The route inventory was extended while adding authentication rejection checks
  for every management method, and the duration assertion now compares UTC instants.
  Both corrected cases passed in the 109-test targeted run. The complete suite was not
  repeated, honoring the requested one-run limit; no passing full-run result is claimed.
- Commands: `.venv/bin/pytest -q tests/test_subscriptions.py tests/test_subscription_migration.py
  --tb=short`; final targeted run also selects
  `tests/test_admin_sessions.py::test_customer_cookie_headers_and_payloads_cannot_authenticate`;
  sole full run `.venv/bin/pytest -q --tb=short`, with dedicated `TEST_DATABASE_URL` ending `_test`.
- `.venv/bin/ruff check .`, `.venv/bin/ruff format --check .`, `.venv/bin/mypy src` passed.
- `.venv/bin/alembic check`, downgrade to base, upgrade to head and repeat drift check passed;
  seeded Phase 2-B upgrade/downgrade retention is also covered by the focused migration test.
- `uv build --wheel` and isolated wheel installation/imports outside the checkout passed,
  including packaged migration head, admin OpenAPI registration and actual DB/Redis readiness.
- `npm ci`, `npm run lint`, `npm run typecheck`, both builds via `npm run build`, and
  `docker compose config --quiet` passed. Web source, locks, Compose and CI remain unchanged.
- Existing Starlette/httpx deprecation warning remains. Container startup/build remains blocked
  by the recorded registry `Forbidden`; registry pulls were not retried. Remote Actions was not run.

Downgrade is destructive schema maintenance, not a production rollback: Phase 2-C tables are
removed, while preexisting catalog/user/session/grant data and append-only audit remain.
Restored audit checks use `NOT VALID` to retain newer event codes; re-upgrade validates the
expanded catalog. Immutability guards cover ordinary DML, not privileged DDL/TRUNCATE.

**Explicitly deferred:** live PasarGuard API integration/provisioning/provider renewals;
verified counter semantics; actual first-connection detection; provider-backed on_hold/expired
renewal; counter/usage races during renewal; provider/group migration during renewal;
URL rotation unless verified supported; synchronization worker/polling; outbox delivery;
payment/order fulfillment. General idempotency, ledger/outbox and private storage were
deferred at the Phase 2-C checkpoint and are implemented in Phase 2-D below. External admin
login proof/transport,
admin/role management handlers, audit viewer and complete interfaces remain separately scoped
work. Customer Mini App stays payment-only and Telegram remains the service UI boundary.

## Phase 2-D evidence

Based on freshly fetched merged main `a069b1140443ce4fa087acc8a153f5b4bbc501a9`, with
`c6c7bbb4fb0a34eb05235d3d38f33e96ba87d291` verified as an ancestor and migration
`0005_subscriptions_provider` as the previous head. The clean feature branch is
`feat/phase2-d-ledger-idempotency-outbox-storage`. Earlier Phase 2-C run notes above
are historical; the complete current regression result is recorded here.

This slice extends **Q53/Q54/Q62/Q64** security, retention and internal-module foundations
and **Q60/F25** validation. Ledger infrastructure supports later **Q33–Q35/Q38 and
F20/F21/F23** accounting; private files support later **Q44/F15** attachments. None of
those wallet, referral, profit, refund, support or receipt business features is complete.

| Capability | Status | Evidence |
| --- | --- | --- |
| Ledger primitives | Verified | `ledger.py`; stable account codes/classifications, BIGINT integer rials, explicit debit/credit lines, draft/post/read/reversal and referenced adjustments; no business account seeds |
| Database accounting invariants | Verified | PostgreSQL posting trigger rejects empty/unbalanced or direct-insert posted entries; line trigger writes/locks its draft parent before every mutation; posted entry/line UPDATE/DELETE rejected; direct SQL and READ COMMITTED/REPEATABLE READ races tested |
| Retained accounting identity | Verified | Account codes/classifications immutable; disabled accounts cannot receive new postings, with exact corrective reversals allowed; references and amounts remain immutable; per-account reversal offset and one reversal per original enforced |
| General idempotency | Verified | `idempotency.py`; database unique `(scope,key)`, canonical JSON SHA-256 fingerprint, locked resolution and durable object reference, conflict detection, savepoint rollback and concurrent one-effect outcome; no expiration |
| Provider identity compatibility | Verified | Existing `ProviderOperation.business_key` and history reused through lookup; provider scopes cannot execute through generic local-effect callback; uncertain existing operation cannot restart; Phase 2-C semantics and files unchanged |
| Transactional outbox | Verified | `outbox.py`; immutable event snapshot/reference, same-transaction enqueue, concurrent `FOR UPDATE SKIP LOCKED`, detached post-commit claims, attempt count, caller-chosen lease/retry time and fenced acknowledgement; completed exclusion and abandoned-claim recovery |
| Private storage | Verified | `storage.py`; internal interface and local backend, generated UUID keys, atomic no-overwrite publication, SHA-256/byte-size verification, immutable metadata, controlled resumable tombstones, root/ancestor/object symlink and traversal defenses |
| Deployment configuration | Verified (configuration only) | Validated `FLEXVPN_PRIVATE_STORAGE_ROOT`, process-owned 0700 root and 0600 files; persistent `private-files` volume mounted only by API/worker, never by either Next.js service; Compose configuration passes |
| Migration `0006_core_reliability` | Verified | Six tables, checks, indexes, restrictive FKs, three guard functions; upgrade/down/re-upgrade retains Phase 2-C provider operations and all sampled earlier history; full base round trip and Alembic drift checks pass |
| Admin/API/audit scope | Preserved | No new endpoints or privileged administrative actions, thus no speculative permissions or audit codes; existing authentication/RBAC/audit regression tests remain mandatory |

Service contracts:

- Ledger creation/posting, idempotent effects and `enqueue` share the caller-owned
  SQLAlchemy transaction. Effects must use that session, must not commit independently,
  and must perform **database work only**. Commit state plus required intent before
  external work; there are no new external clients/calls or dispatcher tasks.
- General idempotency is for atomic local effects. Concurrent duplicates wait for the
  winning transaction; completion returns its object reference. Exceptions roll back the
  effect and claim together, allowing a safe same-key retry. A separately persisted
  in-progress record returns `OperationInProgress`; retained failed/uncertain records
  return `RetryNotSafe` and cannot be silently reset. Such terminal history deliberately
  requires future explicit domain resolution. Provider execution continues exclusively
  through the existing Phase 2-C state machine. No cached responses, TTL or second
  provider identity is introduced. Callers normalize logical inputs before fingerprinting.
- Outbox delivery is **at least once**. Claim transactions commit before returning; ack
  opens a separate short transaction. After a lease expires, another worker may redeliver
  the same event; a late original worker cannot acknowledge the new claim. Consumers must
  use the durable event/business identity to deduplicate actual effects. The caller owns
  lease and retry timing. Payloads must be minimal non-sensitive reference snapshots;
  type checks do not authorize storing secrets. Only sanitized error codes are accepted.
- Files are internal backend resources: an opaque key/file UUID is **not authorization**.
  Later business modules must authenticate and authorize access. There is no download or
  manual ledger endpoint. Original filenames and content types are untrusted metadata,
  never paths or evidence of authenticity. Checksums establish stored-byte integrity only.
- Provision the storage root with mode 0700, owned by the backend process (container UID
  10001). Native deployments must provision their configured absolute isolated directory
  before constructing `LocalPrivateStorage(Settings().private_storage_root)`; missing,
  public/static, permissive or symlinked roots fail closed. Web servers must never mount
  or serve it. API/worker Compose mounts use the directory prepared in the image.
- `FileService` writes/fsyncs bytes before its own metadata transaction; do not call it
  inside a financial transaction. Filesystem and database commits are not distributed
  atomicity: interrupted/ambiguous metadata commits can leave complete private orphan
  blobs, retained to avoid deleting bytes whose metadata may have committed. Incomplete
  temporary names cannot be read through the key interface. There is no automatic orphan
  collection or retention policy. Deletion commits `deleting` before filesystem removal
  and finalizes `deleted` afterward; failures remain unavailable and safely resumable.
- Database guards protect ordinary DML, not privileged DDL/TRUNCATE. Downgrade destroys
  the new tables and is only tested as disposable schema maintenance, not a safe financial
  production rollback. Revision ID is shortened to fit Alembic's 32-character version field;
  the migration filename spells out ledger/idempotency/outbox/storage.

Validation on native **PostgreSQL 17.11 / Redis 8.0.2**, frozen Python/web dependencies:

- Focused command: `.venv/bin/pytest -q tests/test_ledger.py tests/test_idempotency.py
  tests/test_outbox.py tests/test_storage.py tests/test_reliability_migration.py --tb=short`
  with `TEST_DATABASE_URL` pointing to the dedicated `flexvpn_test` database.
- **93 passed, 0 failed, 0 skipped**: ledger **35**, idempotency **14**, outbox **13**,
  storage **30**, seeded migration **1**. Includes **14** concurrency/transaction cases
  and additional storage metadata/write/deletion failure cases. Initial focused failure
  was a test-directory permission assumption; explicit chmod fixes the fixture.
- Final complete suite: **390 passed, 0 failed, 0 skipped** via
  `TEST_DATABASE_URL=<dedicated flexvpn_test URL> .venv/bin/pytest -q --tb=short`
  (32.05 seconds). All 297 earlier tests plus 93 Phase 2-D cases passed together.
  No code/test changes followed this passing final run.
- `ruff check .`, `ruff format --check .`, `mypy src` passed; `alembic check`, downgrade
  to base, upgrade to head and repeat check passed.
- `uv build --wheel`, wheel installation, packaged migration head/new-module imports and
  live PostgreSQL/Redis readiness outside the checkout passed; locked editable install restored.
- Web `npm run lint`, `npm run typecheck`, both production builds via `npm run build`,
  and `docker compose config --quiet` passed. Web code, dependency locks and CI unchanged.
- Container image build/startup remains blocked: registry returned `Forbidden` on the one
  attempted pull; no repeated pulls. Native services were unpacked into temporary storage.
  Existing container CI remains enabled. Remote GitHub Actions was not run in this session.
  The existing Starlette/httpx deprecation warning remains; no dependency upgrade was made.

**Deferred after Phase 2-D:** all Phase 3 orders/payment attempts/settlements; wallets,
funding/holds/transfers and business account mappings; bank destinations, exact-amount
reservations, card checkout and receipt review; SMS webhook/parsing/matching and multi-admin
payment decisions; refunds, referral/reseller economics, promotions/campaigns and profit
reporting; functional payment Mini App; Telegram customer screens; full admin UI, admin/role
management, audit viewer and external login transport; support workflows; live PasarGuard
adapter/provisioning/renewal, verified first-use/counter behavior and reconciliation; outbox
business dispatchers/production retry policy; file business authorization/validation/retention
and orphan collection; ZIP backups/restore (no application ZIP encryption requirement) and deployment/release/load checks. No
Phase 3 logic, actual provider mutation or external API call is introduced by this phase.

## Per-requirement delivery map

No full Q/F feature is marked Verified just because its shell or design exists. In progress
means Phase 1 supplies part of the foundation; the acceptance gate remains outstanding.

| ID | Component | Phase | Status | Remaining verification gate |
| --- | --- | --- | --- | --- |
| Q01 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| Q02 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q03 | Payment-only Mini App boundary | 3, 4, 6 | In progress | Verified bot order handoff; no customer dashboard or account views |
| Q04 | UI and client integration | 4, 5, 6 | In progress | Persian RTL, responsive views, graphics and verified fallbacks |
| Q05 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q06 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q07 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| Q08 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q09 | Admin catalog and configuration | 2, 5 | In progress | Backend catalog/version snapshots verified in Phase 2-B; admin UI and Telegram selection pending |
| Q10 | Admin catalog and configuration | 2, 5 | In progress | Backend catalog/version snapshots verified in Phase 2-B; admin UI and Telegram selection pending |
| Q11 | Admin catalog and configuration | 2, 5 | In progress | Backend catalog/version snapshots verified in Phase 2-B; admin UI and Telegram selection pending |
| Q12 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | First-VPN-use domain handoff/on_hold NULL timestamps verified; real provider detection and Telegram pending |
| Q13 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | Immutable active-renewal intent carries bytes and resets duration; provider mutation/edge cases and order/bot flow pending |
| Q14 | Subscriptions / PasarGuard | 2, 3, 4, 5 | Not started | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q15 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | Versioned policy/grant snapshots and concurrent allowance verified; TestOffer/per-offer resets approved and deferred; Phase 2 lifetime allowance is historical only |
| Q16 | Subscriptions / PasarGuard | 2, 3, 4, 5 | Not started | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q17 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | Existing provider boundary extended with internal verified observations; live PasarGuard adapter pending |
| Q18 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | Database partial unique index enforces one enabled PasarGuard master; live integration pending |
| Q19 | Admin catalog and configuration | 2, 5 | In progress | Authenticated immutable-target group/version mapping API verified; nodes/templates and dashboard pending |
| Q20 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | Usage/history, bot rename/display and Phase 4-B `revoke_sub` link rotation verified locally; live panel validation pending |
| Q21 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q22 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q23 | Payment-only Mini App boundary | 3, 4, 6 | In progress | Verified bot order handoff; no customer dashboard or account views |
| Q24 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q25 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q26 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q27 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q28 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q29 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q30 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q31 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q32 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q33 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q34 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q35 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q36 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| Q37 | Payments / refunds | 3, 5 | In progress | D.2 policy/eligibility, source restoration, review/payout and rollback backend; final UI/live provider deferred |
| Q38 | Wallet / economics / resellers | 2, 3, 5 | In progress | D.1 direct commissions; D.2 conservative refund recovery/unrecovered cost; final UI/reporting deferred |
| Q39 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q40 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q41 | Wallet / economics / resellers | 2, 3, 5, 5-B2A | In progress | Reseller eligibility/prices/quotes/anti-stacking verified locally (`test_resellers.py`); live Telegram unverified |
| Q42 | Telegram / identity | 2, 4 | In progress | Identity persistence/linking verified; authenticated bot ingress and native account flows remain |
| Q43 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| Q44 | Support / notifications | 4, 5 | Not started | Assigned tickets, media, direct messages and rate-limited segmented broadcasts |
| Q45 | Subscriptions / PasarGuard | 2, 3, 4, 5 | Not started | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q46 | Campaigns / gifts / lotteries | 3, 5 | In progress | D.1 discounts and D.3 gift purchase/renewal backend verified; gift renewal by one-time code implemented in Phase 4-B; other campaign/lottery features deferred |
| Q47 | Admin / access / reports | 2, 5 | In progress | Admin session boundary verified; external login, dashboard and exports remain |
| Q48 | Admin / access / reports | 2, 5 | In progress | Authenticated session revocation and live RBAC verified; owner role editor and UI visibility remain |
| Q49 | Admin / access / reports | 2, 5 | Not started | Authenticated action/visibility permissions, correct dashboard and exports |
| Q50 | Admin catalog and configuration | 2, 5 | In progress | Catalog/pricing API verified; other configuration, admin UI and bot integration pending |
| Q51 | Support / notifications | 4, 5 | Not started | Assigned tickets, media, direct messages and rate-limited segmented broadcasts |
| Q52 | Admin / access / reports | 2, 5 | In progress | Session actions integrate append-only audit; history search and CSV/XLSX exports remain |
| Q53 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q54 | Operations / release gates | 1, 2, 7 | In progress | Immutable ledger/idempotency/outbox/file metadata and audit retention verified; wider privacy and backup/restore remain |
| Q55 | Operations / release gates | 1, 2, 7 | Not started | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q56 | Admin catalog and configuration | 2, 5 | Not started | Admin changes drive bot behavior; preserve historical policy/price versions |
| Q57 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q58 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q59 | Operations / release gates | 1, 2, 7 | Not started | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q60 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q61 | Architecture / scope | 1, 2, 7 | Not started | Modular internal services; no unrelated AI or public API; full requirement audit |
| Q62 | Architecture / scope | 1, 2, 7 | In progress | Modular internal services; no unrelated AI or public API; full requirement audit |
| Q63 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q64 | Architecture / scope | 1, 2, 7 | In progress | Modular internal services; no unrelated AI or public API; full requirement audit |
| F01 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F02 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F03 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| F04 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F05 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F06 | Payment-only Mini App boundary | 3, 4, 6 | In progress | Verified bot order handoff; no customer dashboard or account views |
| F07 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| F08 | Admin catalog and configuration | 2, 5 | In progress | Backend catalog/version snapshots verified in Phase 2-B; admin UI and Telegram selection pending |
| F09 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F10 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F11 | Payment-only Mini App boundary | 3, 4, 6 | In progress | Verified bot order handoff; no customer dashboard or account views |
| F12 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F13 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F14 | UI and client integration | 4, 5, 6 | In progress | Persian RTL, responsive views, graphics and verified fallbacks |
| F15 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| F16 | Payment-only Mini App boundary | 3, 4, 6 | Not started | Checkout acknowledgment: 5 s initial disabled state, Admin-set prior successful visit/payment threshold, never proof of payment (not a refund rule) |
| F17 | Payment-only Mini App boundary | 3, 4, 6 | Not started | Verified bot order handoff; no customer dashboard or account views |
| F18 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| F19 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| F20 | Wallet / economics / resellers | 2, 3, 5 | In progress | Repeated purchase/renewal commissions and D.2 recovery/correction backend; final UI deferred |
| F21 | Wallet / economics / resellers | 2, 3, 5 | In progress | Immutable cost-per-GB rial snapshot verified; profit recognition and reporting pending |
| F22 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | Pure active-renewal intent: 12+50 GB=62 GB and expiry=effective time+30 days verified; provider integration pending |
| F23 | Refunds | 3, 5 | In progress | D.2 backend eligibility, manual claimed-card review, wallet/bank reversals and rollback; final UI/live provider deferred |
| F24 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| F25 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |

## Added clarification requirements

- I01/I02: wizard and owner bootstrap verified locally; actual token authenticity, server
  deployment, DNS and TLS remain untested.
- I03: In progress. Catalog/versioned pricing API is verified in Phase 2-B; broader
  configuration, admin screens and Telegram consumption remain Phase 2/4/5 work.
- I04: In progress. Current payment shell has no forbidden customer views; functional
  order handoff, receipt upload and status are Phase 3/4.

## Concrete remaining dependencies

- Registry-enabled host: build images and run the complete Compose startup and wizard.
- PasarGuard: version, authoritative schema and authorized test account; confirm first
  connection, counter semantics, atomic renewal and recovery from uncertain outcomes.
- Payment: forwarding app authentication/message contract, synthetic bank formats and
  destination mapping, late-payment grace; platform compatibility before live Mini App checkout.
- Finance: commission real-money base, bonus transfer/refund restrictions and uplift policy
  are approved in FLEXVPN_SPEC.md §3; implement/test them later. Cost/profit recognition
  still requires an approved method.
- Production: target resources, domains, securely supplied credentials, backup destination
  and retention. None is needed to continue backend development with local fixtures.

Phase 2-A.1 and Phase 2-A.2 session primitives are complete. External login must validate
Telegram Mini App initData; verifier/transport, admin/role management, audit viewer and UI remain.
Phase 2-B catalog/versioned base pricing and Phase 2-C subscription/trial/provider
foundations, plus Phase 2-D ledger, general idempotency/outbox and private storage, are
complete within their scoped backend boundaries. Broader configuration and admin interfaces
remain later scoped work. Phase 3-A orders and wallet reservation now have the scoped evidence below; payment,
settlement and the remaining Phase 3 financial business flows are unimplemented.
Business-flow financial and live provider lifecycle tests remain outstanding; core ledger,
idempotency, outbox, storage and local lifecycle invariants have the evidence above.

The scoped Phase 2 backend primitives are implemented; the exit verdict and final-validation
gate are recorded in [PHASE2_EXIT_AUDIT.md](PHASE2_EXIT_AUDIT.md). No Phase 3 work is part
of this audit. Container deployment verification remains outstanding.


## Phase 3-A — orders and wallet funding

Base: freshly fetched `origin/main` **e0b8c057ac6a54944909ff987539613af8426adf**,
with the merged Phase 2 exit audit and sole head `0006_core_reliability` verified.
Branch: `feat/phase3-a-orders-wallet-funding`. This slice contributes backend parts of
**Q09/Q10/Q13/Q33–Q35/Q46/Q52–Q54/Q62/Q64, F21/F22**, preserving funding provenance
for later **Q38/F20**. No whole UI, payment, referral or release requirement is complete.

| Capability | Status | Evidence |
| --- | --- | --- |
| Orders and quotes | Verified | `orders.py`, `ServiceOrder`: one service item per UUID order; purchase/renewal, separate purchaser/beneficiary, composite renewal-owner FK, frozen product/version/bytes/days/selling price/cost/base price and catalog-version policy; DB rejects historical edits/deletes |
| Recipient and privacy boundary | Verified (internal only) | Existing active trusted-linked Telegram identity required; `VerifiedCustomerPrincipal` mirrors the existing verified admin handoff; purchaser-only read/fund/close and explicit DTOs omit provider fields, secrets, cost and unrelated recipient metadata |
| Wallet identity and balance | Verified | `wallet.py`: unique user/source liability accounts; posted ledger credits minus debits minus active holds; separate cash/promotional sources; no balance column, Redis authority or credit-setting endpoint |
| Reservations and funding | Verified | Immutable one-plan-per-order cash/bonus/combined allocation; bonus-first combined policy in application service; cash/promotional/bank-base remainder persisted explicitly; no uplift or revenue posting |
| PostgreSQL financial guards | Verified | Account revision write fences serialize sorted source locks, holds and ledger posting; stale repeatable-read snapshots abort; DB prevents spending held funds and deferred constraints require matching order/plan/hold amounts and lifecycle |
| Unpaid cancellation/invalidation | Verified | Idempotent terminal close releases only that order's active holds, retains allocation/history and restores availability; manual invalidation covers abandoned quotes without introducing a payment timer |
| Idempotency and audit | Verified | Reuses `execute_once` with purchaser-scoped keys and fingerprints; conflicts on changed requests; nested rollback covers allocation/holds/audit; existing append-only audit stream now supports an exclusive customer actor for registered order actions |
| Migration `0007_orders_wallet` | Verified | Four tables; seeded 0006 downgrade/re-upgrade retains prior ledger, identities/catalog and customer/admin audit attribution; constraints, triggers, BIGINT money and metadata drift checked |

Service contract: trusted ingress must independently verify the customer before constructing
`VerifiedCustomerPrincipal`; a numeric ID, UUID or Python dataclass is not authentication.
The existing `identity.py` trusted linking boundary supplies the persisted verified-user
relationship. No public customer issuer, endpoint, session system or Telegram verifier was
added. Gift-link parsing and verified-recipient display/confirmation belong to later UI.
All mutations require a caller-owned transaction and make no external calls. A quote captures
the catalog at creation; later price publication/archive does not reprice or invalidate it.
Funding is finalized once; cancel/invalidate and create a new order to choose a new allocation.
Idempotent replay returns the durable order's **current** status, so replay after cancellation
cannot imply that historical contributions remain reserved. `reserved` never means paid.

Holds have stable source/order identity, positive integer amount, creation/closure times and
a guarded consumed-entry reference for later settlement. Phase 3-A permits active → released
only with unpaid order closure. Consumption requires a future settlement implementation and
migration extending the state guards; it cannot currently free funds without a debit. No
expiration worker or assumed 15-minute bank timer is present. Later cash transfers/refunds
must respect these wallet fences; promotional funds remain service-only in this slice.
Real-money service provenance is cash contribution + bank base remainder; promotional
contribution is separate. This is a quoted base, not evidence of payment or commission earned.

The historical `admin_audit_logs` name is retained to reuse the existing audit system.
Exactly one admin/customer actor is required, and customer actors can only record registered
order actions. Downgrade is **destructive disposable maintenance**, not production rollback:
order/funding/hold/wallet mappings are removed, while ledger postings and audit rows remain.
Customer actor columns/index and nullable admin attribution are retained on downgrade;
`NOT VALID` checks preserve history while rejecting new customer events at the old revision.
Re-upgrade restores/validates the expanded checks without changing attribution. Archive and
recovery planning are required before real-data schema rollback; no older migration changed.

Focused evidence: `tests/test_orders_wallet.py`, `tests/test_orders_migration.py`, plus the
changed head assertion in `tests/test_reliability_migration.py` and existing audit tests.
Coverage includes integer-rial allocation including non-whole-toman prices, catalog edits,
self/gift renewal, authorization, concurrent same-key and mixed-source operations, raw SQL
overspend, both posting/hold race orders at READ COMMITTED and REPEATABLE READ, partial-failure
rollback and retained migration history. The first run passed 60 tests; the expanded run
found one missing test import (78 passed/1 failed), corrected before final validation.
Final test counts and executed canonical checks are recorded in the commit message and task
report, avoiding any source change after the final complete backend suite.

Validation uses frozen backend dependencies and disposable native PostgreSQL 17.11 / Redis
8.0.2. No Docker pull/start, frontend build, provider call, deployment or Phase 3-B work.
Required final commands from `backend`: `TEST_DATABASE_URL=<dedicated *_test URL>
.venv/bin/pytest -q --tb=short` (one complete run after the final tree), `.venv/bin/ruff check .`,
`.venv/bin/ruff format --check .`, `.venv/bin/mypy src`, Alembic heads/upgrade/check/base
round-trip/check, and `uv build --wheel` with isolated installation/readiness outside checkout.

### Canonical money and future presentation contract

- Storage, ledger, wallets, orders, holds and funding use **integer rials**. New technical
  monetary fields end in `_rial`; existing Phase 2 `_rials` fields keep the same unit.
  The backend never accepts a buyer-supplied price or wallet balance. No float money or
  implicit conversion is introduced. Ledger postings remain the accounting source of truth.
- Future bank SMS amounts already in rials enter canonical storage directly: **never
  multiply them by 10 again**. Only a toman-denominated setting/input converts by ×10.
- Future ordinary Telegram bot/admin money display uses tomans (rials ÷10). Never silently
  truncate or round a non-whole-toman value for a display requiring integer tomans.
- Future checkout must always show both units, with rials prominent and tomans visible.
  `3,000,150 ریال` and `300,015 تومان` copy independently as `3000150` and `300015`:
  no separators, currency labels or whitespace. Destination fields also support copy;
  preference may change prominence but cannot hide either amount.
- Future +5/+10/+15 toman matching adjustments are exactly +50/+100/+150 rials. Uplift
  is neither service base price nor wallet/promotional credit. Allocation, SMS parsing,
  checkout copy behavior and all payment/admin/customer UI remain **not implemented**.

Deferred: banks/destinations, payment attempts/exact allocation/checkout, receipt/SMS/manual
review, settlement/revenue, referral commissions, refunds, transfers/bonus grants/reseller
pricing/campaigns, gift-link parsing/UI, auto-renew, live PasarGuard provisioning, Telegram
customer/Admin Mini App UI, backups and deployment. Do not infer full Phase 3 completion.


## Phase 3-B payment-attempt and receipt foundation

Baseline: merged Phase 3-A main `7625ee5edc4bc8750d4165d032effdacceb345f6`;
sole next migration `0008_payment_foundation`. This is an internal application contract,
not a live checkout or complete payment system. The existing independently verified
`VerifiedCustomerPrincipal` boundary remains mandatory; no customer login issuer,
Telegram verifier, bearer-only checkout or public bank-management endpoint is added.

| Capability | Status | Evidence |
| --- | --- | --- |
| Editable banks and multiple receiving destinations | Verified | `payment_config.py`; live admin-session/RBAC checks, private transfer details, opaque icon references, deterministic priority/UUID allocation, archival without rewriting history |
| Versioned payment policy | Verified | Typed toman inputs convert once to integer rials; default window 900 seconds, initial/step/max uplift and receipt limits/types; attempts reference immutable policy versions |
| Attempts and exact reservations | Verified | `payments.py`; Phase 3-A frozen bank remainder only, cryptographic 256-bit public locator plus purchaser authorization, one open attempt per order, savepoint collision retry and clear temporary unavailability |
| Reservation/attempt invariants | Verified | PostgreSQL held-only destination/amount unique index, composite FK, immutable quote/history guards and deferred coherent-reservation check; real two-customer race, rollback and same-key tests |
| Deadlines and expiry | Verified | Server/database clock, explicit idempotent expiry releases reservations without deleting attempts/evidence; normal submission rechecked after staging; order closure also cancels/releases bank attempts atomically |
| Multiple private receipts | Verified | Existing `FileService`, bounded size and MIME/signature checks; append-only uploader/attempt/type/size/checksum/timestamp records; retries register one evidence object; no payment confirmation or ledger effect |
| Late-payment foundation | Verified | Separate claim then late receipt path, permanently `manual_review`; original expired attempt and released reservation retained, including after reassignment; no settlement or automatic review |
| Payment-only checkout DTO | Verified | Required bank/recipient/address only; both exact units and clean independent copy values, public locator/status, server time/deadline, normal/late eligibility; no wallet/service/customer dashboard data |
| Audit and idempotency | Verified | Existing transaction-bound audit and `execute_once`; registered IDs/actions only, no transfer data, checkout tokens, paths or receipt secrets in audit |
| Migration | Verified | Seven new tables; migrations 0001–0007 unchanged; seeded 0007 checkpoint downgrade/re-upgrade preserves order, ledger, storage and admin/customer audit history; metadata drift checked |

Money stays **integer rials** in database, ledger, orders, funding, attempts and
reservations. Incoming bank SMS in a future phase is already rial: never multiply it
by ten again. Ordinary bot/admin price display remains toman. Payment checkout must
show BOTH rial and toman simultaneously, with the whole destination row, rial row and
toman row independently one-tap copyable in future UI. Example exact values are
`3000150` rial and `300015` toman. Phase 3-A permits non-whole-toman prices: the DTO
returns an integer toman when divisible by ten, otherwise `null` plus an exact decimal
string/copy value (e.g. `500051` rial → `50005.1` toman), without float, rounding or
repricing. Prominence preference cannot hide either unit; UI/preferences remain deferred.

The normal payment window is configurable, default **15 minutes**. Expiry disables
normal uploads even before a worker closes the durable row; release is an explicit
transactional operation. The separate future action **«واریز خارج از زمان»** creates
a manual-review claim and accepts multiple late receipts. It never reacquires the old
amount. Future delayed SMS must remain attachable as manual evidence to the original
attempt/claim, whose destination, amount and reservation history expose reassignment
ambiguity. Receipt contents and any claimed amount are evidence, never payment facts.

Receiving-address identity and private details are immutable; replacement requires a
new destination and archival of the old one. Bank display edits are supported and
attempts retain their original bank presentation. Private-file staging runs outside
financial mutations; a crash, deadline crossing or concurrent retry may retain an
unreferenced private file, following Phase 2's deliberate orphan-cleanup boundary.
Sequential successful receipt retries stage no new file. Domain evidence/audit effects
remain exactly once; no file identifier supplied by a customer is accepted.

Downgrade remains destructive disposable maintenance, not production rollback. The
0007 checkpoint removes payment tables but retains private storage, funding/ledger and
success-audit rows; NOT VALID old-revision audit checks retain historical Phase 3-B
actors while denying new Phase 3-B actions until re-upgrade. Archive/recovery planning
is required for real data. Broader earlier-revision rollback is not a payment-history
restoration mechanism.

Focused command from `backend`: `TEST_DATABASE_URL=<dedicated *_test URL>
.venv/bin/pytest -q tests/test_payments.py tests/test_payment_migration.py
 tests/test_orders_wallet.py tests/test_orders_migration.py
 tests/test_reliability_migration.py tests/test_audit.py --tb=short`: **133 passed**.
PostgreSQL 17.11 and Redis 8.0.2 run natively in disposable temporary storage. The
workspace lacked backend dependencies; `uv sync --frozen` installed them once without
changing the lock. Final complete-suite counts and canonical validation results are
recorded in the commit/task report, requiring no post-suite source edits. No frontend
files changed; no web builds, Docker pull/start, real bank data or provider calls.

Deferred intentionally: SMS ingestion/parsing/matching, automatic confirmation,
payment allocations/settlement/revenue recognition, full manual-review decisions and
Admin review UI, polished payment Mini App, referrals/refunds/auto-renew, live PasarGuard
provisioning, Telegram customer/Admin Mini App flows, backups and public deployment.
At the Phase 3-B checkpoint Phase 3-C had not begun; see the subsequent evidence below.


## Phase 3-C — secure SMS, review and settlement

Base `4c7240c7aca52bcf19c39458b54b484972ed6ea7`, feature branch
`feat/phase3-c-sms-review-settlement`, sole new migration `0009_sms_settlement`.
Recovery preserved the interrupted tree and pushed safety checkpoint `7076bee` before
further implementation. Saved pre-interruption runs: 98 focused parser/SMS tests and
209 payment/order/outbox/admin regressions passed. Recovery inspection classified the
core ingress/parsers/matching/review/settlement as COMPLETE with targeted evidence;
latest migration/API tests and final boundary validation as PARTIAL; specification,
traceability and gateway operations documentation as NOT STARTED. Existing correct
work was retained. No main reset, merge, provider call, Docker pull/start or UI build.

| Capability | Status | Evidence |
| --- | --- | --- |
| Gateway ingress/security/evidence | Verified backend | Official stable v1.77.0 source at `3b09cca4e368a125a4cca8baac6edf5543f3f305`; raw-body HMAC/replay/HTTPS/envelope tests, durable private files + outbox, three dedup keys |
| Mellat/Tejarat parser v1 | Verified backend | Sanitized exact formats, aliases, balance exclusion, Persian/Arabic normalization, exact rial and Jalali/Tehran→UTC tests |
| Bank modes/test sender/structured registry | Verified backend | OFF/SHADOW/AUTO, separate immutable TEST namespace, protected WOULD_* results, no test financial effects, explicit parser activation |
| Device health/parser drift | Verified backend | Health threshold/outage/recovery tests, destination failover, durable receipt review, rolling drift latch/audit and explicit recovery |
| Mapping/exact matching | Verified backend | Unique bank/account/device/SIM resolution, receipt-before/SMS-before, wrong amount/account, ambiguity, historical reuse and conservative bank-time tests |
| Receipt grace/late/new purchase | Verified backend | Timely normal receipt retains reservation only through configured grace; no timely receipt never AUTO; one-hour late claim, multiple receipts, immediate independent fresh bank purchase |
| Unmatched notification filtering | Verified backend | In/out-of-range and relevant-candidate tests, durable evidence, alert dedup |
| Review and manual cash credit | Verified backend | One authorized admin, finalized stale actions, no-SMS acceptance, admin TOMAN ×10, conflict override, cash-only credit and unpaid order |
| Atomic settlement/financial invariants | Verified backend | Accepted payment/allocation, receipt/SMS single-use, exact frozen hold debits, separate uplift, paid state/fulfillment intent, real PostgreSQL races and rollback/SQL tests |
| Minimal protected transport | Verified backend | Device health, review/decision, shadow results and private receipt/raw downloads; session/RBAC/CSRF checks; no customer login issuer |
| Fulfillment/notification delivery | Not started (intentional) | Durable outbox records only; Telegram/provider consumers are later phases |
| Payment-support handoff/UI | Not started (intentional) | Approved secure opaque handoff and all required payment-state buttons synchronized into specification §4.2 and traceability |
| Documentation/operational contract | Verified | `PHASE3C_SMS_GATEWAY.md`, specification §4.1–4.2, traceability Phase 3-C matrix |

Recovery run: **136 passed**, covering `test_sms_migration.py`, `test_sms_settlement.py`,
`test_bank_parsers.py`, `test_admin_sessions.py`, with real PostgreSQL 17.11. The first
recovery attempt could not reach localhost under the command sandbox; rerunning with
network access passed. No product change was made for that environment failure.
Subsequent boundary tests cover a wallet-funded customer starting a fresh bank purchase,
receipt-byte reuse, TEST sender promotion, historical amount reuse and private raw access.
Five boundary cases and eleven matching/timing cases passed in separate targeted runs.
Finalized reviews also close late-claim reopening and receipt uploads; review state remains
the authority while immutable claim metadata is retained.
Final full-suite and canonical validation results are recorded in the task's final report
and completion commit; no earlier focused result substitutes for the final suite.

Operational setup, exact official contract, service/API boundaries, canonical validation
commands and limitations are in [PHASE3C_SMS_GATEWAY.md](../PHASE3C_SMS_GATEWAY.md).
Important limits: minute-resolution first-minute transfers and reused amounts are manual;
no real phone/bank/Telegram delivery was tested; raw-file orphan behavior follows the
existing FileService contract. Settings are authenticated backend services awaiting Admin
UI. Downgrade refuses accepted financial history; round-trip uses an empty disposable DB.
The worker handles SMS/reevaluation only; payment state is separate from pending fulfillment.
No Phase 3-D or whole-product launch-readiness claim is made.

## Phase 3-D.1 — promotions, referrals and customer controls

Base main `3fa39882cd5819a9385af9dd0130fa2d6f6ca0bd`; feature branch
`feat/phase3-d1-promotions-referrals-controls`; migration `0010_promotions_controls`.
Approved requirements synchronized in spec §11 and the Phase 3-D.1 traceability matrix.
Implementation contracts and exact validation commands: `PHASE3D1.md`.

| Capability | Status | Evidence / remaining scope |
| --- | --- | --- |
| Discount policies, preview/replacement, settlement-only usage | Verified backend | Percentage/fixed/free prices, eligibility, replacement, purchaser limits, snapshots, PostgreSQL last-use race |
| Promotional grants, expiry, ordered bucket funding | Verified backend | Manual/campaign/care sources, expiry, ordered partial allocations, concurrency and retained journal provenance |
| One-level referral, global rate, immediate cash commission | Verified backend | Repeat purchases/renewals, one-level assignment/cycle guards, base exclusions, concurrent bank-cash wallet settlement and privacy |
| Wallet grants/zeroing, silent blocks, granular management API | Verified backend | Existing authentication/RBAC/CSRF, global neutral customer denial, ledger-backed grants/zeroing, audit and spend/zero race |
| ALL/BUYERS durable broadcasts | Verified foundation | Historical query, bounded worker expansion, individual durable intents and partial-failure retry; transport deferred |
| Required multi-channel membership, guides and support content | Verified foundation | Versioned multi-channel settings, aiogram membership adapter, bounded verification, leaving/reconfiguration/failure tests; guide/support content; live Telegram/UI deferred |
| Migration safety | Verified backend | Empty upgrade, seeded Phase 3-C backfill, guarded downgrade and metadata drift tests; final canonical evidence in completion commit/report |
| Final Bot/Admin UI, payment support handoff, Telegram sends | Not started (intentional) | Hard approved UI/entry requirements retained in spec; no live calls |
| Refund execution, final gift/auto-renew, live provider, backups/deployment | Not started (intentional) | Outside Phase 3-D.1 |

Focused evidence: **129 passed** existing orders/wallet/SMS settlement; **47 passed**
initial promotion and affected migration checks; latest **101 passed, 0 failed, 0 skipped**
promotions, migration, admin-session and audit tests. Expanded boundary tests corrected fixture
imports/receipt reuse and extended the route-authentication inventory for new admin endpoints.
Lint/format and strict mypy pass at this checkpoint. Final complete-suite/canonical results
are recorded in the completion commit/report; no launch-readiness claim follows from this phase.
Migration coverage includes empty base round-trip, seeded Phase 3-C legacy balance/hold
backfill, metadata drift and refusal to downgrade retained D.1 financial history.


## Phase 3-D.2 — verified backend foundation

Base `50ecbe953e917ab13d40809c13e0aa55015b5938`; feature branch
`feat/phase3-d2-refunds-reversals`; safety checkpoint
`a86ff5cc7fcf4e84f3f5df030df1f01c629d08fc` verified on origin.
No main edits or merges. Current detailed evidence and limitations: [PHASE3D2.md](PHASE3D2.md).
Earlier phase statements about absent refunds describe those historical checkpoints.

| Capability | Status | Evidence |
| --- | --- | --- |
| Refund policy, evidence, cash/promo/bank effects and bank review/payout | Verified backend | Refund services, protected API and migration 0011; 749-test final suite and package/migration gates passed |
| Subscription suspension/termination, renewal restoration, retry/result fencing | Verified backend | Explicit restrictions, immutable renewal snapshots, PostgreSQL guards and concurrency regressions |
| Referral recovery and unrecovered cost | Verified backend | Conservative provenance, posted expense reclassification, no debt/future seizure |
| Final bot/Admin refund UI and live provider reconciliation | Deferred | Hard product contract in specification §5; no live provider or Telegram sends claimed |
| Unicode/Premium registry, formatting and dynamic dashboard image | Approved/deferred UI | Specification §1.1; all surfaces and admin configuration retained |
| Generic TestOffer/ProvisioningProfile/TestGrant and management resets | APPROVED / DEFERRED TO TRIAL-PROVIDER IMPLEMENTATION PHASE | §2.1; each user gets each offer once by default; selected/all-offer resets append audited allowance, retain history; simple Persian labels |

The existing Phase 2 TrialPolicy/TrialGrant global lifetime allowance is retained as historical
implementation evidence. It does not implement the new TestOffer model. D.2 introduces no
TestOffer migration or claim/reset behavior. Per-admin P&L remains prohibited; global
management reporting remains approved. Current broadcast foundation is ALL/historical BUYERS.


Final D.2 evidence: **59 refund/migration tests passed**, focused integration runs **355**
and **173 passed**, and the final complete backend suite **749 passed, 0 failed, 0 skipped**.
The first full run had one stale route-inventory test failure (748 passed); its one-test
regression and exactly one complete rerun passed after adding `/admin/refunds` to the existing
unauthenticated-access inventory. Ruff lint, formatting (84 files), strict mypy (54 source
files), sole-head/upgrade/empty round-trip/metadata-drift checks, retained-history downgrade
refusal, wheel build and isolated wheel import/API/PostgreSQL/schema/Redis readiness all pass.
Only the existing Starlette/httpx deprecation warning remains. This is backend review readiness,
not a production launch claim; detailed constraints and deferred work are in PHASE3D2.md.

## Phase 3-D.3 — verified backend foundation

Base `0aa8ce4b3e9101760e8633626813dd3b258e99ac`; feature branch
`feat/phase3-d3-gifts-beneficiaries`; sole new migration `0012_gift_flows`.
See [PHASE3D3.md](PHASE3D3.md) for contracts and exact validation evidence.

| Capability | Status | Evidence |
| --- | --- | --- |
| Exact recipient resolution, confirmation snapshots, gift purchase | Verified backend | `gifts.py`, retained gift history and PostgreSQL guards |
| Gift renewal after trusted target resolution | Verified backend | Target supplied by a one-time renewal code (Phase 4-B); existing renewal and refund rollback |
| Funding, ownership/privacy, purchaser financial attribution | Verified backend | Existing order/settlement/refund integration; safe per-party views |
| Durable notices and safe admin visibility | Verified backend | Deduplicated gift intents; `gifts.read` protected routes |
| Live provider operations | Deferred | Raw-link resolution is intentionally not implemented; gift renewal uses one-time codes |
| D.4 auto-renew and TestOffer provisioning | Deferred | Outside D.3 |

No main merge or deployment. Readiness requires exact final-SHA backend/web/container CI.


Final local D.3 evidence: **65 dedicated gift/migration tests**, **124** gift/refund/migration
focus, **8** corrected migration/admin security regressions, and **814 passed, 0 failed,
0 skipped** in the single final-tree complete backend run (141.95 seconds). Ruff/formatting,
strict mypy, sole migration head, 0011/empty/disposable round-trips, metadata drift and history
retention passed. Final wheel built and installed outside checkout; PostgreSQL/schema/Redis
readiness all passed. Safety checkpoint `17379395d2a3d0dbd95866994f001f7e5008736a` was pushed
and remote-verified. Exact final-SHA CI is checked after push; required jobs are backend,
web and containers. Detailed evidence and corrected checkpoint CI failures: PHASE3D3.md.
The refund race guard now orders later paid renewals by authoritative settlement time,
covering tied transaction-start quote timestamps. No final UI/provider/auto-renew claims.

## Phase 3-D.4 — locally verified backend foundation

Base `4007011129c2f56f8e88d0c227aab95f0d49dacb`; branch
`feat/phase3-d4-auto-renew-inventory-notifications`; migration `0013_renew_inventory_alerts`.
Authoritative approved contract: specification §13. Details/evidence: [PHASE3D4.md](PHASE3D4.md).

| Capability | Status | Evidence / remaining gate |
| --- | --- | --- |
| Per-service preference, triggers, wallet-only renewal, recovery | Implemented | Dedicated functional/race and recovery tests pass |
| Stable-plan stock, reservations, restock, counted renewals | Implemented | Funding/settlement/expiry/review integration; PostgreSQL final-unit races pass |
| Usage/time highest-only cycle warnings and typed settings | Implemented | Resulting-entitlement basis, fresh usage and cycle reset tested |
| Protected Admin APIs and bounded schedule | Implemented | RBAC/CSRF, immutable settings/history and bounded scheduled evaluation |
| Final UI, Telegram/provider consumers, 3-E TestOffers | Deferred | Permanent requirements retained in spec/traceability; no implementation claim |
| Support tickets and final send/copy/forward messaging | Planned/deferred | Native Telegram full text/media/file history, assignment/reply/status; ALL/historical BUYERS preserved |

Safety checkpoint `e1b6eb597f8c6b663e72be3b25d5092103fa78cc` pushed and remote-verified.
Initial D.4 focus: **65 passed**; immediate recovery **31 passed**. Expanded financial,
concurrency and migration regressions: **290 passed**, then **4 passed** for corrected
historical migration fixtures. Ruff, formatting, strict mypy, packaged-wheel readiness,
web gates and full-stack health/RTL/worker/schedules pass. Final focused correction/security
regression: **48 passed**. Single final-source complete backend run: **912 passed, 0 failed,
0 skipped** (501.44 seconds). Exact final-SHA backend/web/containers CI remains a release
gate checked after push; see [PHASE3D4.md](PHASE3D4.md) for evidence and limitations.

## Phase 3-E.1 — locally verified backend foundation

Q12/Q13/Q15–Q21/Q42/Q48/Q50/Q52–Q54/Q58/Q62/Q64 and F08/F10/F13/F22:
read-only exact PasarGuard Panel v5.4.1 adapter and generic TestOffer foundation implemented.
See [PHASE3E1.md](PHASE3E1.md) and [PASARGUARD_CONTRACT.md](../PASARGUARD_CONTRACT.md) for evidence.

| Capability | Status | Evidence / remaining gate |
| --- | --- | --- |
| Exact v5.4.1 contract and bounded, normalized read adapter | Verified | 52 synthetic provider tests; immutable upstream source references |
| Generic profiles, versioned offers and immutable per-offer grants | Verified | PostgreSQL eligibility, replay, retained terms and target checks |
| Selected/all-offer audited resets and claim races | Verified | Same/different offer and selected/all reset concurrency tests |
| Protected Admin primitives; no public storage/ledger exposure | Verified | Resumed 151-test focus including generic unauthenticated/customer/session/RBAC/CSRF checks and public-route regressions |
| Sole migration 0014 and preservation of existing history | Verified | Disposable round trip, 0013 upgrade/all-old-row comparison and retained-history downgrade refusal |
| Latest product decisions | Verified contract | Specification §14 and traceability W1–W7; implementation deferred where stated |
| Complete backend suite | Verified | Single final-source run: 999 passed, 0 failed, 0 skipped in 391.86 seconds |
| Ruff/format, strict mypy, wheel, web and runtime | Verified | 107 formatted files, 67 typed/packaged source files, isolated wheel readiness, web builds and native runtime smoke |
| Exact final-SHA CI | In progress | Final report must record the pushed SHA and successful backend, web and containers jobs before review readiness |

Provider mutations, actual TestOffer delivery, first-use activation and final interfaces
remain DEFERRED TO E.2 or later UI phases. No completed full-product requirement is claimed.

## Phase 3-E.2 — controlled live validation verified

The owner-approved API-only integration implements TestGrant/manual-service delivery,
fetched and revalidated Groups, canonical service seconds, observed activation with
provider expiry, state controls and inventory reservation/reconciliation. See
[PHASE3E2.md](PHASE3E2.md) for the exact decisions, validation matrix, migration 0015,
live evidence and remaining publication checks. Two owned Test Group users were created,
one owner connection was confirmed, and both users were deleted with 404 verification.
No real customer was mutated. Manual delivery consumed one unit with zero wallet journals,
holds or paid orders. Full regression: 1050 passed, 0 failed, 0 skipped; final provider
contracts including URL normalization: 80 passed. Lint, format, mypy, migrations, wheel,
web checks and Compose config passed. Local container build/startup is blocked by Docker
Hub access restrictions. Publication/CI status is reported with the feature commit.

Selector UI, browser sign-in, ordinary paid-order dispatch, final Admin/Telegram UI and
E.3 remain deferred. No merge, deployment or full-product completion is claimed.

## Phase 3-E.3 — Task 1 / Part A, paused WIP checkpoint

The ordinary renewal same-Group guard is implemented at quotation, wallet reservation
and new bank-attempt creation, including a safe Persian error contract. The focused
orders/payment regression passed 126 tests; lint, formatting and strict mypy passed.
The owner approved the pending-renewal next-plan activation strategy. Durable provider
execution and a narrowly evidenced manual-review fallback for affected later re-enables
are implemented; broader paid-order integration remains incomplete. Draft migration
0016 applied to the isolated local database. Live validation is blocked by the lack of
a protected chat-to-runtime credential transfer channel, not by a missing credential.
No E.3 live mutation, publication or completion is claimed.
See [PHASE3E3.md](PHASE3E3.md) for owner decisions, exact boundaries and source findings.

Owner requested a preservation-only WIP commit and feature-branch push. Latest focused
result: **294 passed**; subsequent source edits have structural checks only and are not
fully behaviorally retested. The approved later-re-enable fallback does not block E.3A.
The approved live pre-financial check and 120-second handoff remain unimplemented.
See [PHASE3E3_CHECKPOINT.md](PHASE3E3_CHECKPOINT.md) for the exact handoff and validation
boundary. No additional tests or implementation are authorized during this pause.

Continuation resumed on the exact saved checkpoint `2c6e3fe298b104ec51e41437d222324de9a7efe2`.
Run `37312896175`'s 13 backend failures were reproduced locally, then all 13 passed after
reviewed current-head expectations, explicit validity-start snapshot expectations, and a
same-Group promotion renewal fixture correction. Production guards and historical downgrade
targets were unchanged. Focused paid re-enable/fulfillment/contract, live provisioning,
provider mutations, adapter, subscriptions and refunds: **295 passed**, including the
previously unexecuted lost-staging case. Test-repair Ruff/format and diff whitespace checks
passed. No full regression, live acceptance or E.3A completion is claimed.

The owner clarified that valid incoming bank settlement remains independent of provider
availability after an initially verified payment attempt; see `PHASE3E3.md`.

Resume from `3362e071cf5ab7b0e11a9359f1147858db6fe97c`: the eight import-order errors
and shared financial fixture regressions are repaired. Expired-checkout replacement
purchase now has an external verification orchestration and explicit evidence at both
new financial boundaries. Full paid checkout: **18 passed**; the preceding affected
regression had **168 passed / 1 new test-setup failure**, subsequently corrected in that
18-test run. Ruff/changed-file format/mypy (75 files)/diff checks pass. Full backend and
live acceptance remain unrun. Uncommitted progress and exact intermediate results are in
`PHASE3E3_CHECKPOINT.md`. Work pauses for the owner to decide stale undispatched active
renewal handling: manual review versus a retained superseding intent with a fresh expiry
anchor. No new renewal policy has been implemented.


## E.3A continuation — 2026-10-06 lifecycle safety

Work remains uncommitted atop `3362e071`; E.3A is in progress. Owner-approved
undispatched active-renewal supersession, frozen selection checks, and renewed-cycle
usage baselines have targeted coverage. Additional waiting-cycle renewals preserve the
original pending duration and add each purchased traffic entitlement exactly once;
replayed/concurrent workers and later first-use activation are covered with a different
purchased plan duration. Persian warning refers to the pending cycle.

Confirmed combined paid focus: **131 passed, 1 warning**. Provider/subscription/settings
focus: **213 passed, 1 warning**. Ruff, changed-file formatting and mypy (75 source files)
passed. Full backend regression, final migrations/wheel/container/CI and live acceptance
remain outstanding. See `PHASE3E3_CHECKPOINT.md` for earlier evidence and remaining scope.

Owner resolved manual-service policy: the exact product mapping/Profile/Group is mandatory;
independent overrides are rejected. Implemented mapped creation, retained term mapping and
existing frozen provider binding, with historical term preservation and downgrade rejection.
Expanded manual/outbox-exclusion focus: 12 passed. Final combined E.3A focus: 353 passed.
No live access or credential reuse occurred.


Final local validation progress (2026-10-07): financial focus 334 passed; migration focus
13 passed; empty migration round trip and Alembic drift checks passed; Ruff/format/mypy
passed. Installed wheel verified outside checkout. Backend image/API readiness/worker ping
and non-root UID 10001 passed; Compose config passed. Container source readability was
fixed for restrictive checkout permissions. The first full regression had 1142 passed and
one manual-harness failure; that harness now configures an explicit product mapping and
its seven mocked tests pass. The final full rerun passed: **1143 passed, 2 warnings**, 533.93s. No live
credentials have been requested/reused and no provider account was mutated. Live acceptance
and Draft PR CI remain outstanding; E.3A is not complete.


**IMPLEMENTATION READY FOR CONTROLLED LIVE VALIDATION** (2026-10-07). The checkpoint
on `feat/phase3-e3a-paid-provider-fulfillment` directly follows `3362e071` and preserves
the validated deterministic changes. All final local checks are recorded in
`PHASE3E3_CHECKPOINT.md`. The owner requested checkpoint-only commit/push and a stop;
no provider credential is requested or used during preservation.
E.3A completion, controlled live lifecycle acceptance/cleanup and Draft PR CI are pending.

## E.3A controlled live validation — 2026-10-07

Historical first-run snapshot; superseded by final live acceptance below.

**E.3A LIVE VALIDATION BLOCKED**, with all owned provider accounts cleaned up.
Validated HEAD `e3558ba90192aeb52826c43e91df067ff6620778` on
`feat/phase3-e3a-paid-provider-fulfillment`; clean before mutation. Fresh production-adapter
health and complete Group discovery confirmed v5.4.1 and unique active `Test` (runtime
ID 9, not hard-coded). Only isolated synthetic financial state was used.

Live PASS: new paid delivery/frozen selection/finite On Hold entitlement, replay,
uncertain-create reconciliation before retry, never-used On Hold traffic-only renewal,
Disabled renewal/full-duration next-plan re-enable, exact later-re-enable manual-review
fallback with one durable intent and zero writes, and synthetic received-payment
settlement during a locally injected adapter outage followed by real provider recovery.

Live BLOCKED: used expired-cycle renewal, historical-usage rejection, additional renewal
of that pending cycle, qualifying new-cycle activation. No safe actual VPN traffic source
was available. Traffic/reset checks cover zero consumption only; delayed active-renewal
expiry remains untested live. These gaps prevent full live acceptance.

Owned provider accounts 2847 and 2848 were deleted with HTTP 204; independent GETs by
both ID and username returned HTTP 404 for each. All mutation targets were ownership
checked; no unrelated account was mutated. No live credential or runtime artifact was
added to Git. Detailed matrix and sanitized cleanup evidence:
[PHASE3E3_CHECKPOINT.md](PHASE3E3_CHECKPOINT.md#controlled-live-validation--2026-10-07).
Application source is unchanged; Draft PR/CI remains an unverified completion gate.
No E.3B, merge or deployment.
Targeted post-live re-enable/payment/contract regression: **8 passed, 1 existing warning**
in 9.29 seconds, on a separate disposable test database. Diff/added-content checks passed;
only documentation changed. The dedicated local database container was stopped with
synthetic evidence retained.

### Historical owner traffic handoff — superseded

One newly owned manual fixture, provider ID **2849**, now has owner-generated real
usage of **10,491,880 bytes**. No earlier PASS scenario was rerun. Its unpaid fixture
expiry was explicitly shortened, verified by the provider, and allowed to expire
without altering counters. Production renewal returned it to On Hold with historical
usage retained; pre-traffic polling rejected that history as new-cycle activation.
A further 50 MB/two-day renewal added traffic only and retained the original one-day
pending duration. Final limit/used/lifetime/remaining bytes:
**250,000,000 / 10,491,880 / 10,491,880 / 239,508,120**.

Account 2849 awaits an explicit owner-generated second traffic sample; **cleanup is
pending**, unlike the previous run's deleted accounts 2847/2848. Renewed first-use
activation, nonzero reset-lineage checks and delayed active-renewal timing remain
open. Current evidence and handoff are in `PHASE3E3_CHECKPOINT.md`. Source and HEAD
are unchanged; no actual VPN traffic was generated by Codex.

## E.3A final live acceptance — 2026-10-07

**E.3A LIVE VALIDATION PASSED.** Application source remains at validated checkpoint
`e3558ba90192aeb52826c43e91df067ff6620778`; this final checkpoint is documentation-only.
All earlier live PASS results were retained, not rerun. On resumption, durable operations
and fresh provider read-back established that the owner-approved nonzero sequence had
not started; no uncertain dispatch needed retry. Exactly one bounded disabled-renewal
and authorized re-enable sequence then completed on owned account 2849.

| Remaining acceptance | Final status |
| --- | --- |
| Used expired-service renewed first-use activation | Verified: owner traffic added 1,913,663 bytes beyond the 10,491,880-byte baseline; one renewed activation and unchanged provider-confirmed one-day expiry. |
| Historical-usage rejection / additional pending renewal | Verified: historical counters did not activate; +50,000,000 bytes preserved the original 86,400-second pending duration despite the additional plan's two-day duration. |
| Nonzero reset accounting | Verified: current usage 12,405,543 → 0, lifetime 12,405,543 → 12,405,543; one reset, one renewal, no duplicate activation. |
| Exact remaining entitlement | Verified: 287,594,457 remaining + 50,000,000 purchased = 337,594,457 before and after reset; limit changed from 350,000,000 before reset to 337,594,457 after reset. |
| Expiry / delayed active renewal | Verified within bounded scope: 15.015455-second real undispatched delay, retained superseding intent and fresh provider-confirmed full duration. Final authorized re-enable started exactly 172,800 seconds, expiring `2026-10-09T20:37:34.321275Z`. |
| Cleanup | Verified: account 2849 DELETE 204, independent ID 404 and username 404 at `2026-10-07T20:37:35.694053Z`; 2847/2848 previously cleaned, not reused; zero unrelated mutation targets. |

Codex never acted as a VPN client and did not request repeat owner traffic. No real
bank/SMS payment or unrelated customer resource was used. Earlier later-re-enable
manual-review fallback remains verified (one durable intent, no unsafe write), not rerun.
Exact snapshots, ownership and cleanup evidence are retained in
[PHASE3E3_CHECKPOINT.md](PHASE3E3_CHECKPOINT.md#final-live-acceptance-and-cleanup--2026-10-07).

Targeted post-live cycle/re-enable/delayed-recovery/provider-contract checks: **13 passed,
1 existing warning, 21.57 seconds**, using separate synthetic PostgreSQL state. Source
unchanged; whitespace and diff credential-pattern checks passed. Only the three status
documents enter Git; runtime artifacts and secrets are excluded. The dedicated database
container is stopped with synthetic evidence retained.

Live delay coverage is approximately 15 seconds, not multi-hour/concurrent-consumption
coverage; synthetic payment outage coverage is not a real bank/panel outage. Draft PR/CI
remains an unverified completion gate: **full E.3A is not marked complete**. No E.3B,
merge or deployment.

## Historical E.3A continuity audit — decision pending (superseded)

The focused audit of `6123e39` found a resumed later-re-enable fallback operation could
remain uncertain and retry indefinitely after a crash. A narrow uncommitted fix makes
the proven no-write manual-review fallback terminal on recovery. Two new regressions
failed before the fix; all six focused re-enable cases then passed (one existing warning,
8.95 seconds). No live scenario or broad regression suite was repeated.

Configuration completeness remains open: catalog activation/publication does not enforce
the earlier recorded mapping requirement, although checkout/manual creation do; rejected
pre-sale verification also lacks its required durable Admin alert. Owner clarification
on catalog activation versus independent publication is pending before changing that
workflow. Final Draft PR preparation is paused. Full audit chronology and precise scope
are recorded in `PHASE3E3_CHECKPOINT.md` under "Focused continuity audit".

## E.3A continuity/configuration closure — 2026-10-08

**E.3A CONTINUITY AUDIT: PASS.** The owner decision is implemented: incomplete
configuration remains Disabled/unpublished; publication/activation requires the exact
valid Profile/Group/connection/origin and explicit mapping. Fresh rejected pre-sale
verification records one durable Admin outage intent per incident and a resolved intent
on recovery, without changing existing services or sending Telegram messages. Recovered
later-re-enable manual-review fallback terminates safely with zero provider writes.

Remaining explicit-mapping fixture/harness adaptations and draft 0016 integration are
complete. Retained pre-interruption validation: **146 passed, 3 deselected**. Resumed
validation: **19 distinct targeted checks passed** (14 initial passes plus five corrective/
new checks); existing warning only. Mypy passed for five edited application modules;
changed-file Ruff checks/formatting passed. No broad suite or live scenario was repeated.
Both continuity gaps and the recovery omission are closed. Full chronology and migration
integration limits are in `PHASE3E3_CHECKPOINT.md`. Safe to proceed to Draft PR/CI;
full E.3A completion still requires that gate. No PR, E.3B, merge or deployment started.

## Phase 3-E.3B — automatic-renewal and gift provider fulfillment

E.3B is implemented on top of the existing E.3A paid fulfillment architecture. Automatic
renewal stages an immutable compatible order, performs fresh PasarGuard health and exact
Group verification outside database/financial locks, then revalidates and settles with the
existing promotional-first/cash-second wallet rules. Provider outage or stale evidence
causes no financial effect; an accepted cycle cannot charge again while its existing
fulfillment intent retries or reconciles.

Gift purchases and gift renewals now freeze and revalidate the exact ProductVersion,
ProvisioningProfile, Group and connection selection before new financial work. The same
paid worker provisions or renews the beneficiary's service, preserving On Hold/first-use,
renewal compatibility, lifecycle, dispatch-marker, uncertain-write reconciliation,
inventory and purchaser-versus-beneficiary accounting/history rules. No parallel provider
pipeline was added.

No model/schema change is required; Alembic head remains `0016_paid_fulfillment`. Focused
synthetic PostgreSQL/PasarGuard checks: **2 passed**. Necessary auto-renew/outbox,
gift/inventory and E.3A fulfillment/reconciliation regressions: **199 passed**. Changed-file
Ruff and focused mypy passed. One existing Starlette/httpx deprecation warning was retained.
No full backend suite, container, live provider/bank/SMS test, UI, deployment, PR or later
phase work was performed.
