# Phase 5 — Flex OS Foundation (TASK 1) checkpoint

Date: 2026-10-11. Branch `feat/phase5-flex-os-foundation`, created from verified `origin/main`
`1361a46d3abb69295fcc30ed8df6af995cf7f6c7` (contains B2A merge `c527983` and
`docs/FLEX_OS_MASTER_PLAN.md`; PR #23 verified merged; main CI "Foundation" run #111 on that SHA
succeeded — https://github.com/azumirax/flexvpn./actions/runs/38096177315). No migration, no financial or provider rule change, no TASK 2
feature. Status words below: **Verified locally** = automated checks executed in this
container; **Browser-emulated** = Playwright Chromium against the production build with a
synthetic fake backend; **Not verified** = not executed. Nothing here is deployed or tested on a
real phone or real Telegram client.

## 0. Completion pass — 2026-10-11 (owner decisions O1–O5)

Owner decisions: **O1** outbox/worker backlog stays owner-only; **O2** username search stays
exact-match (no prefix search, no migration); **O3** fulfillment filtering added where the
existing data supports it; **O4** system fonts kept; **O5** Graphite Dark Theme approved and now
implemented and verified (browser emulation).

| Item | Status | Evidence |
| --- | --- | --- |
| Graphite Dark Theme: Light (default) / Dark / System, saved per device, no flash, Telegram header/background + `theme-color` sync, System = Telegram scheme inside Telegram else OS, live `themeChanged`/OS changes | Verified locally + browser-emulated | `lib/theme.ts`, `components/theme.tsx`, `app/globals.css` (one `:root[data-theme="dark"]` token block); `admin-web.mjs` (resolution, boot script, WCAG token pairs both themes); visual §8 + full matrix in both themes |
| Unsaved edits survive browser Back/Forward, Android Back, Telegram BackButton, in-app links and Spotlight; no history loops | Browser-emulated | `components/layers.tsx` (`useLeaveGuard`, guard layers), `components/studio.tsx`; visual §9 |
| Orders fulfillment filter (`manual_review`, `delayed`, `pending`, `delivered`) + exact Mission Control/Workboard links | Verified locally | `finance_admin_api.py` `GET /admin/orders?fulfillment=`; `test_flex_os_operations.py::test_orders_fulfillment_filter_uses_stored_delivery_state`; visual §10 |
| Pulse wording: PasarGuard group verification shown as a recorded verification, never live health | Verified locally + browser-emulated | `lib/operations.ts` `PROVIDER_LABELS`; `admin-web.mjs`; visual §10 |
| The 23 previously unverified secondary pages | Browser-emulated at all 8 widths, Light + Dark, runtime errors, contrast, UI RBAC | visual §1 (40 routes) and §11 |
| Role editor permission groups (B2A codes showed raw English) | Fixed (presentation only) | `components/role-editor.tsx`; visual §11 |
| Generated `apps/*/AGENTS.md` / `CLAUDE.md` | `.gitignore` rules removed (could hide intentional docs); test harnesses start `next dev` without AI-agent detection variables, so tests no longer write those files | `apps/admin/tests/admin-web.mjs`, `apps/payment/tests/bff-security.mjs` |

Accessibility finding fixed during this pass: the approved secondary `#367FA7` measures 4.42:1 on
white, below 4.5:1 for text. It is kept for icons, focus and decoration (≥3:1), and a `--link`
token (`#2E6F95`, 5.5:1) is used for text links. Light `--muted` moved from `#557385` to `#4F6C7E`
because the rendered audit found 4.47:1 on pale tab backgrounds.

## 1. Scope delivered

| Item | Status | Evidence |
| --- | --- | --- |
| Design tokens + restyled shared components (all legacy classes) | Verified locally, browser-emulated | `app/globals.css`; layout matrix §5 |
| Workspace navigation (sidebar groups, mobile bottom bar خانه/کارتابل/جست‌وجو/بیشتر, launcher sheet) | Verified locally, browser-emulated | `lib/routes.ts`, `components/shell.tsx`; `admin-web.mjs` route/workspace tests; visual §3–4 |
| Cross-platform layer (safe areas, viewport, keyboard, Telegram feature detection) | Browser-emulated (simulated Telegram host) | `components/platform.tsx`, `lib/platform.ts`; visual §6 |
| History-aware layers (Back/Escape/Telegram BackButton close top layer first) | Browser-emulated | `components/layers.tsx`; visual §3, §6 |
| Flex Mission Control (home) | Verified locally (adapter), browser-emulated (UI) | `app/page.tsx`, `operations_api.py`, `test_flex_os_operations.py` |
| Flex Spotlight (Ctrl/Cmd+K, `/`, mobile tab) | Verified locally (adapter + logic), browser-emulated | `components/spotlight.tsx`, `lib/spotlight.ts`, `GET /admin/search` |
| Flex 360 customer workspace | Browser-emulated | `app/customers/[id]/page.tsx` |
| Flex Flowboard (کارتابل, read-only) | Browser-emulated | `app/workboard/page.tsx` |
| Flex Pulse (وضعیت سامانه) | Verified locally (adapter), browser-emulated | `app/pulse/page.tsx` |
| Flex Studio foundations | Verified locally (typecheck/lint), browser-emulated (guard) | `components/studio.tsx`; used by تنظیمات مالی |
| Toasts, StatusChip, CopyValue (clipboard fallback), Ltr/bdi, Kbd, PageHeader, EmptyState, SkeletonCards | Verified locally | `components/ui.tsx`, `components/toast.tsx` |

### Design system
Light London Blue (`#164B69` primary, `#367FA7` accent, `#D7E9F4` pale, `#F5F9FC` background,
pearl `#FBFDFE`), ink text `#12324A`, status pairs with ≥4.5:1 foreground/background, two
shadow levels, three radii, one easing curve. Glass (`backdrop-filter`) only on the top bar and
bottom bar; cards are solid (the previous blur on every card was removed for low-end phones).
Inputs are 16 px (no iOS focus zoom), touch targets 44 px, `prefers-reduced-motion` and
`forced-colors` handled. Graphite Dark (§0): deep graphite surfaces (`#0D1116` background,
`#161D25` cards, `#1A222B` dialogs/sheets) with London Blue accents (`#276A91` filled buttons,
`#A9D1EA` headings, `#8CC6E7` links), the same components driven by the same semantic tokens.
Font stack keeps system fallbacks (no bundled Vazirmatn — no new asset/dependency added).

### Navigation
Workspaces: مرکز عملیات (خانه، کارتابل، وضعیت سامانه), مشتریان, فروش و امور مالی,
پلن‌ها و سرویس‌ها, سیستم و مدیریت. «پشتیبانی و ارتباطات» is declared but hidden because it has no
implemented page yet (TASK 2) — no dead entries. All 22 previously registered sections and their nested pages are preserved; two
routes were added (`/workboard` for any queue permission, `/pulse` for any overview permission). Deep links `/orders?status=`, `/services?state=`,
`/refunds?state=` are accepted only for allow-listed values and then removed from the URL.
Permission-aware visibility is presentation only; every endpoint still authorizes.

### Cross-platform behaviour
- Safe area = `max(env(safe-area-inset-*), --tg-safe-area-inset-*) + --tg-content-safe-area-inset-*`
  (device inset counted once, Telegram overlay added).
- Height: `100vh` → `100dvh`; inside Telegram the stable viewport height is applied only on
  `viewportChanged` with `isStateStable` (no thrash during sheet drags). `interactive-widget=
  resizes-content` is requested for Android Chrome.
- Keyboard: `visualViewport` inset + layout-height shrink while an editable control is focused
  → `html[data-keyboard=open]`, `--kb`; bottom bar hides, sticky action bars become inline,
  sheets/dialogs shrink above the keyboard, focused input scrolled into view.
- Telegram: every optional call gated by `isVersionAtLeast` *and* method presence —
  BackButton (6.1), header/background colour to brand (6.1), HapticFeedback (6.1), closing
  confirmation (6.2), safe-area variables (8.0). Fullscreen, vertical-swipe and other optional
  APIs are **not** used. The app theme is the saved appearance (Light by default); in System mode
  it follows Telegram's `colorScheme`/`themeChanged`, and Telegram's header/background are painted
  with the active theme background. Form controls follow `color-scheme`. `initDataUnsafe` is never
  read; the launch-hash theme parameters are used only for the pre-paint theme, never identity.
- Back: each sheet/dialog/Spotlight owns one history entry; browser Back, Android back gesture
  and Telegram BackButton close the top layer; a busy (mutation in flight) dialog cannot be
  dismissed; nested pages go back to their list. A dirty form (manual service, new admin, role
  editor, open finance-settings editor) owns a non-modal guard entry: Back/Forward, Android Back
  and Telegram BackButton restore it and show an in-app «تغییرات ذخیره نشده» dialog; «خروج بدون
  ذخیره» performs exactly one navigation (one page back, or the parent list when the form was
  opened directly); in-app links and Spotlight ask the same way; browser unload uses the native
  prompt and Telegram close uses closing confirmation (6.2+).

## 2. Backend adapters (read-only, new file `backend/src/flexvpn/operations_api.py`)

Both adapters **fail closed** like every `/admin` route: an admin holding none of their
permissions gets 403 (overview: `payment_review.read`, `refunds.read`, `orders.read`,
`subscriptions.read`, `providers.read`, `sms.read`, or owner; search: `users.read`,
`subscriptions.read`, `orders.read`, `payment_review.read`, `refunds.read`, `catalog.read`). The
UI does not request the overview for such roles, shows an honest empty state and hides Pulse.

`GET /admin/operations/overview` — one bounded snapshot; each section only when the session
holds the permission (re-read per request): pending payment reviews (`payment_review.read`);
refunds pending review / bank payout (`refunds.read`); fulfillment `manual_review` and delayed
(`orders.read`); services in `error` scoped OWN/GLOBAL (`subscriptions.read`); uncertain provider
operations (`providers.read`); unprocessed SMS + SMS device health using the existing
`device_health` rule (`sms.read`); enabled provider connections + latest group verification
time (`providers.read`); outbox pending/failed — **owner only** (no existing permission scopes the
cross-domain worker backlog; owner question O1); the same readiness booleans as public
`/health/ready`. Counts are capped at 100 (`capped: true`) and carry the oldest timestamp.

`GET /admin/search?q=` (1–64 chars) — exact UUID lookups (customer, service, order, payment
review, refund, product), exact Telegram ID (customer, services, latest orders of that purchaser),
exact case-insensitive username (same rule as the customer filter; no prefix enumeration),
bounded `ILIKE` on product/category names with escaped wildcards (`catalog.read`). OWN scope is
enforced in SQL; at most 5 rows per lookup; payment hits expose no amount/evidence.

BFF: both added to the GET allow-list only; `q` has its own Unicode-letter/digit validator;
mutations to these paths are refused. No migration. Tests: `backend/tests/test_flex_os_operations.py`
(7 tests: 401 without session, 403 for unrelated roles, per-permission sections, no audit writes, authoritative pending
count, capped owner-only outbox, OWN-scope service/provider signals, scoped/exact customer search,
wildcard escaping and bounds, input validation).

## 3. Page-by-page matrix

All pages receive the shared shell, breadcrumbs (desktop), mobile top bar title/back, design
tokens and restyled lists, filters, tabs, dialogs, badges and forms. "Browser" = rendered in the
Playwright layout matrix at 320/360/375/390/430/768/1280/1440 px with no horizontal overflow and no
runtime error.

| Route | Change | Browser |
| --- | --- | --- |
| `/` Mission Control | New action-first home (replaces welcome card) | ✓ all widths, Android/iOS emulation, Telegram light/dark |
| `/workboard` | New read-only Flowboard | ✓ |
| `/pulse` | New | ✓ |
| `/customers/[id]` | Rebuilt as Flex 360 (tabs, side panel, mobile action sheet; block/assignment/reset actions preserved) | ✓ |
| `/customers` | Shared retrofit | ✓ |
| `/services` | Retrofit + `?state=` deep link, filter form shows restored filters | ✓ |
| `/services/new` | Retrofit (manual service: unchanged no-wallet-deduction flow) | ✓ (+ keyboard test) |
| `/orders` | Retrofit + `?status=` deep link | ✓ |
| `/orders/[id]` | Retrofit | ✓ |
| `/payments` | Retrofit | ✓ |
| `/payments/[id]` | Retrofit; decision dialog now Back-aware and busy-locked | ✓ |
| `/finance` | Retrofit | ✓ |
| `/wallets`, `/wallets/[id]` | Retrofit | ✓ |
| `/resellers` | Retrofit | ✓ |
| `/refunds` | Retrofit + `?state=` deep link | ✓ |
| `/finance-settings` | Retrofit + Studio unsaved-change guard on open editors | ✓ |
| `/services/[id]`, `/finance/journal/[id]`, `/refunds/[id]`, `/sms`, `/sms/[id]`, `/banks`, `/promotions`, `/referrals`, `/catalog`, `/catalog/products/[id]`, `/inventory`, `/inventory/[id]`, `/providers`, `/test-offers`, `/test-offers/[id]`, `/admins`, `/admins/[id]`, `/roles`, `/roles/[id]`, `/audit` | Shared retrofit | ✓ completion pass: 8 widths × Light/Dark, contrast audit, UI RBAC (§11) |
| `/admins/new`, `/roles/new` | Shared retrofit + unsaved-change guard; role editor Persian group labels | ✓ (+ guard tests) |
| `/profile` | Appearance switcher added | ✓ |

All 40 routes above were rendered in both themes at every required width with zero horizontal
overflow, zero runtime errors and no rendered text below WCAG AA (4.5:1 / 3:1 large) at 390 and
1440 px.

## 4. Security and RBAC

- New endpoints: authenticated session required (401), permission per section, OWN scope in SQL,
  no writes/audit noise, bounded queries; GET-only through an explicit BFF allow-list.
- UI isolation (browser-emulated): a `users.read`(own)-only admin sees one Customer 360 tab, no
  money, no actions, no کارتابل, forbidden state on `/wallets`, no finance settings in Spotlight;
  a reviewer sees only the review lane. Owner sidebar has no support placeholder.
- Spotlight only navigates; destructive/financial operations still run only through their
  original screens, permissions, idempotency keys and audit. Nothing sensitive is cached:
  `sessionStorage` keeps only list filters (existing behaviour).

## 5. Tests executed (this container)

| Command | Result |
| --- | --- |
| `uv run ruff check .` / `ruff format --check .` / `mypy src` | pass / 194 files formatted / no issues (117 files) |
| `pytest tests/test_flex_os_operations.py` | 7 passed |
| `test_admin_core.py::test_every_admin_route_fails_closed…` | caught the first adapter version returning 200 to a roleless admin; fixed (commit `ee8842d`), passes |
| Full backend `pytest -q` (baseline on main before changes) | 1389 passed |
| Full backend `pytest -q` (final branch, PostgreSQL 16 local) | **1396 passed**, 0 failed (998 s) |
| `npm run lint` / `npm run typecheck` | clean |
| `npm run build --workspace=@flexvpn/admin` | success (all routes, incl. `/workboard`, `/pulse`) |
| `npm run test --workspace=@flexvpn/admin` | passed (route/workspace, Spotlight, platform, operations, BFF allow-list incl. new paths and `q`) |
| `npm run test:bff --workspace=@flexvpn/payment` | passed |
| `node tests/flex-os-visual.mjs` (Playwright 1.56 Chromium) | **324/324 checks passed** |

### 5.0 Completion pass results (final build)

| Command | Result |
| --- | --- |
| `ruff check` / `ruff format --check` / `mypy src` | pass / 194 files formatted / no issues (117 files) |
| `pytest tests/test_flex_os_operations.py tests/test_admin_finance.py` | 17 passed (incl. new fulfillment-filter test) |
| Full backend `pytest -q` | **1397 passed**, 0 failed (1171 s). A first attempt had 9 environment-only failures (empty `FLEXVPN_DATABASE_URL` from a shell-expansion mistake); those tests pass with the variable set and the suite was rerun clean |
| `npm run lint` / `npm run typecheck` | clean |
| `npm run build --workspace=@flexvpn/admin` | success |
| `npm run test --workspace=@flexvpn/admin` | passed (adds theme resolution, boot script, WCAG token pairs in both themes, fulfillment, Pulse wording) |
| `npm run test:bff --workspace=@flexvpn/payment` | passed; no AGENTS.md/CLAUDE.md written |
| `node tests/flex-os-visual.mjs` (Light default) | **1402/1402** — 40 routes × 8 widths × Light/Dark layout + rendered contrast, devices, mobile, desktop, RBAC, Telegram, resilience, theme (§8), guard (§9), fulfillment (§10), secondary RBAC (§11) |
| `THEME=dark` interaction sections (devices, mobile, desktop, telegram, resilience, rbac) | **86/86** |

### 5.1 Notes
Local services: PostgreSQL 16 and Redis from the container image (CI uses PostgreSQL 17.11 /
Redis 8.0.2). Node 22.22 locally while the project pins Node 24 (`.node-version`); CI runs Node 24.
Alembic was not run separately because no migration changed.

### 5.2 Browser/device matrix (all Chromium; no WebKit binary is installed here)

| Context | What ran |
| --- | --- |
| Widths 320, 360, 375, 390, 430, 768, 1280, 1440 | 17 key routes each: overflow, runtime errors, bottom-bar targets ≥44 px |
| Android-like: Pixel 7, Galaxy S9+ (UA, DPR, touch), portrait + landscape | 4 routes each |
| iOS-like: iPhone 14 Pro descriptor **on Chromium** (UA/viewport/touch only, not WebKit) | 4 routes, portrait + landscape |
| Mobile flows | launcher sheet + Back, scroll lock, launcher replace-navigation, Spotlight touch → Customer 360 → Back, nested sheet → dialog → Back ×2, keyboard open/close via viewport shrink, 16 px inputs |
| Desktop 1440 | Ctrl+K, typing, Escape, Enter navigation, sidebar groups |
| Simulated Telegram host (stub of the documented WebApp surface; real script blocked) | v8.0 light + dark: header/background colours, stable height, ignored unstable resize, safe areas applied once, BackButton hidden/shown/closes sheet/returns to list, closing confirmation from an open editor; v6.0: no unsupported calls |
| Resilience | reduced motion, 20 px base text on 3 routes, overview 502 → honest error with retry and no counts, slow search spinner, superseded query discarded |

**Not tested:** real Android Chrome, real iOS Safari/WebKit, Android Telegram, iOS Telegram,
Telegram Desktop, real soft keyboards, real notches/gesture bars, real slow networks. The
official Telegram docs and script were unreachable from this sandbox (DNS/proxy refusal), so
the integration follows the Bot API contract as known (versions above) behind feature detection;
re-verify against https://core.telegram.org/bots/webapps before deployment. Manual device
validation on at least one recent Android and one recent iPhone, in browser and in Telegram, is
required before release.

## 6. Limitations and deferrals

- Flowboard shows the real order statuses (pending → reserved → review → paid), fulfillment
  problem counts (linked to the exact `?fulfillment=` queues), provisioning/error services and
  pending refunds. Fulfillment `pending` without a recorded problem is ordinary in-flight delivery.
- Search: username search is exact by owner decision O2; no support tickets (TASK 2), no
  Admin/role search beyond page names.
- Unsaved-change guard: when a confirmation dialog is open above a dirty form and the save closes
  the form, one extra (inert) history entry can remain; pressing Back then stays on the same page
  once. The appearance preference is per device/browser (localStorage), not synced to the server.
- Mission Control has no support-queue counts (no existing safe read contract; TASK 2).
- Pulse is limited to readiness, SMS device heartbeats, provider group verification time and the
  owner-only outbox; no ping, throughput, CPU, uptime, connected users or live panel health.
- React StrictMode in `next dev` can leave one extra history entry when a layer mounts twice
  (development only; production build verified).
- TASK 2 items untouched: Support Inbox, broadcasts, notification-template Studio, thresholds and
  support settings editors. B3/Phase 6/checkout deferrals unchanged (master plan §4).

## 7. Owner decisions (resolved)

- **O1** Outbox/worker backlog: owner-only (unchanged behaviour).
- **O2** Username search: exact match; no prefix search, no migration.
- **O3** Fulfillment filter: implemented on the existing `PaidFulfillment` state (§0).
- **O4** Fonts: system fonts kept.
- **O5** Graphite Dark Theme: approved; implemented and verified in browser emulation (§0).

No new open owner questions from this pass.

## 8. TASK 2 prerequisites

TASK 2 starts only after this branch is reviewed and merged. It should reuse: `WORKSPACES.support`
(becomes visible as soon as a route with `group: "support"` exists), `Sheet`/`useLayer` for
mobile conversation/composer layers, `EditorLayout`/`PreviewPane`/`StickyActions`/
`useUnsavedGuard` for the notification Studio, `useToast`, `StatusChip`, the keyboard-aware
sticky behaviour for the reply composer, and the Spotlight hit model for tickets.
