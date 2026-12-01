# FlexVPN — Flex OS & Phase 5-B2B Master Plan

Status: OWNER-APPROVED DESIGN AND IMPLEMENTATION CONTRACT — v1.0, 2026-10-11.

> **Update 2026-11-01.** The visual-identity clauses of §1–§2 (light London Blue, palette, glass
> surfaces) are superseded by
> [FLEXVPN_SPEC §1.2](../FLEXVPN_SPEC.md#12-owner-amendment-2026-11-01-visual-identity-redesign).
> The redesign follows [UI_REDESIGN_BRIEF_20261101.md](archive/UI_REDESIGN_BRIEF_20261101.md) and, after
> the owner approves a direction, `DESIGN.md`. Until then the current implementation stays. The
> product, authority, security, mobile and verification rules in this plan are unchanged.

This is the persistent cross-task contract for EXACTLY TWO implementation prompts. It records the approved requirements for the Admin UI transformation, Phase 5-B2B communications, non-negotiable prior FlexVPN decisions, deferred work, and verification. It does not override actual authoritative backend contracts or grant permission to invent product policy. Every Claude Code task MUST read this entire file BEFORE editing any code; cross-check it with AGENTS.md, FLEXVPN_SPEC.md, docs/ARCHITECTURE.md, docs/IMPLEMENTATION_STATUS.md, docs/REQUIREMENTS_TRACEABILITY.md, docs/archive/PHASE4B_CHECKPOINT.md, docs/archive/PHASE5B1_CHECKPOINT.md, docs/archive/PHASE5B2A_CHECKPOINT.md and docs/ADMIN_SETTINGS_REGISTER.md. On conflicts or missing hard business decisions, preserve current behavior and report the question; do not guess.

## 0. Repository baseline, stages and handoff

- Repository: azumirax/flexvpn. (the trailing dot in the repository name is intentional).
- Phase 5-B2A PR #23 is MERGED into main. Merge commit c527983113eafaaeec0f2b9cfbe7ac26f62bd94a. B2A PR CI #106 passed; main push CI #107 was still running at this plan's creation. Both prompts must verify CURRENT refs, tests and status rather than trusting old snapshots.
- The two tasks are sequential, not parallel. Each task has its own branch, scoped diff, tests, documentation, commit, push, CI and PR/review gate. Never automatically merge/rebase/force-push/deploy.
- TASK 1: Flex OS Core + Mobile-First Admin Experience. Start from verified latest origin/main (containing B2A). Recommended branch feat/phase5-flex-os-foundation. Deliver the entire shared design system, responsive shell/navigation, mobile workflows, Mission Control, permission-aware Spotlight, useful Customer 360 integration, conservative read-only Flowboard/Pulse based on real data, and consistent usable UI treatment for existing Admin pages. No B2B feature implementation, new ticket engines, broadcasts or notification settings in Task 1.
- TASK 2: Phase 5-B2B Support + Communications + Final Integration QA. ONLY start after TASK 1 is committed, verified and merged to main with owner approval. Start from the then-current verified origin/main, recommended branch feat/phase5-b2b-communications. Deliver the real Support Inbox, broadcast workspace, notification-template Studio, threshold and support settings, missing narrow secure Admin API adapters, end-to-end integration and final mobile/security regression tests. Do NOT rebuild or replace the Task 1 shell.
- Both tasks must re-read THIS file and update its progress section at their own checkpoint, preserving history and uncompleted requirements. A task may fix directly blocking regressions but should not silently implement the other's entire scope.
- If user asks to run a task while a prerequisite is not merged, stop safely and report the dependency; do not create a stacked or diverging implementation branch on your own.
- Do not create/merge a PR without the owner's explicit workflow instruction; commit/push feature branches is allowed. No production actions or real customer-changing test calls.

## 1. Product and authority boundaries — not optional

FlexVPN is a Telegram VPN commerce and lifecycle product with a SEPARATE full Admin Web/Mini App. Ordinary customer service, account, wallet, referral, purchases, renewal, test offers, gifts, guides and support live in NATIVE TELEGRAM BOT messages/buttons. The CUSTOMER Mini App is strictly PAYMENT-ONLY for card-to-card checkout, never a general account or support dashboard. The Admin UI is Persian RTL, semi-formal, light London Blue, glassmorphism with restraint, polished visuals/animations where suitable, accurate terminology and short user-friendly text. Client app choices and regular user menu are independent from this Admin redesign.

Backend reality is authority: existing FastAPI/aiogram/PostgreSQL/Alembic/Redis/worker design, PasarGuard v5.4.1 verified API contract and provider guards must be reused. Do not guess provider endpoints or create another purchase, wallet, payment, subscription, customer identity, ticket, message or notification engine. No new Telegram Stars, generic customer Mini App, AI support bot, speculative social features or independent reseller portal. A hypothetical separate-install-per-reseller distribution mode was discussed, NOT approved as an architecture mandate.

Non-negotiable money and service invariants: card-to-card payment; customer receipt required; SMS and manual review evidence; three distinct review outcomes (settle order, credit cash wallet only, reject); server-enforced idempotency and audit; rial accounting versus toman display with 1 toman = 10 rials; immutable price/order snapshots; cash versus promotional funding provenance; no arbitrary ledger mutation; no automatic outward bank transfers or payout; refunds follow established policy and default-off guard, not invented UI settings; provider fulfillment and enabled/disabled guards remain unchanged; Admin-created manual services NEVER deduct user wallet funds. Never expose financial decisions just through moving a Flowboard card.

B2A-specific approved reseller contract: existing verified customers may have reseller eligibility; one independently set price per immutable plan version; purchaser (not beneficiary) determines eligibility in purchases, renewals, gift purchases/renewals and auto-renewal; no discount-code stacking with reseller pricing; immutable quotation history; no separate reseller bot/login/portal; isolated orders.read independent of payment_review.read. Preserve these exact rules.

Authorization: verified Telegram Admin identity, session, secure HttpOnly cookies, CSRF, exact Origin, allowed Admin backend routes, server-side RBAC, protected owner, append-only Admin audit, operation idempotency, private files, no client secrets. Hiding menu buttons is never enough authorization. Support access cannot imply wallet, payments, provider or finance access. Permission revocation takes effect on future requests.

## 2. Flex OS — approved distinct design

The objective is NOT a reskinned x-ui/Marzban dashboard, not a generic admin template and not a static concept/mockup. Implement premium interaction patterns influenced by Linear (fast workflows), Stripe (trustworthy financial clarity), Intercom (conversation operations), Raycast (command navigation) and Vercel (truthful operational status), without copying layouts.

Visual identity: light default theme, London Blue #164B69, support #367FA7, pale #D7E9F4, background #F5F9FC and pearl white; subtle glass surfaces, clean modern icons, careful contrast/shadow/typography/spacing, professional Persian RTL. No excess gradients, heavy blur, giant empty cards, excessive emoji, unreadable text, decorative meaningless graphs or heavy animations. Reusable tokens, primitives, accessible actions, skeleton/loading/empty/error/confirmation states; dark Graphite optional ONLY if properly implemented and not displacing core work. Premium/custom Telegram emoji and colored buttons are strictly subject to actual Bot API support; graceful fallback is required.

Mobile is PRIMARY across BOTH Android and iOS; the owner requested an outstanding experience on phones generally, NOT iPhone-exclusive or iPhone-prioritized design. Use custom mobile interactions, not desktop shrinkage. Test at 320/360/375/390/430 px, tablet ~768 px, desktop 1280/1440 px. Support Android/iOS browser and Telegram WebView viewports, device-specific safe areas, display cutouts/notches and bottom gesture/navigation regions, keyboard/viewport resizing, sticky composers/actions, ergonomic ~44 px touch targets, thumb-friendly bottom navigation, bottom sheets or full-screen details, no clipped modals, no horizontal overflow, proper text/RTL/number wrapping, poor-network performance, no hover-only affordances, accessible contrast/focus/reduced motion and predictable Back behavior. Desktop uses coherent sidebar, columns, context panels and shortcuts. UI state must not become a new authorization model.

Shared workspace navigation: concise high-level groups Operations (مرکز عملیات), Customers (مشتریان), Commerce/Finance (فروش و امور مالی), Support/Communications (پشتیبانی و ارتباطات), Catalog/Services (پلن‌ها و سرویس‌ها), System/Admin (سیستم و مدیریت). Preferred mobile bottom tabs: خانه، کارتابل، جست‌وجو، بیشتر. Only show authorized destinations and preserve existing deep links/routes; do not leave dead menu entries. Appropriate role-aware default landing, based on ACTUAL permissions.

Six approved ideas, with firm scope:
1. Flex Mission Control: action-first home with actual pending receipt reviews, support queues, failure/operational alerts, permission-aware counts and one-tap task links; clear stale/unavailable data. NOT fake data or B3 revenue/analytics.
2. Flex 360 Workspace: cohesive customer detail with authorized customer profile, services, orders, payments, wallet, tickets, status and existing actions. Permission-specific tabs/actions. Desktop contextual side panel; mobile concise cards/full screen.
3. Flex Spotlight: permission-aware Ctrl/Cmd+K and mobile search across supported customers/services/orders/tickets/products/settings/routes; bounded debounced requests, safe results and cancellation. For missing search infrastructure use narrow verified read-only adapters or defer, never unbounded scans or sensitive leaks. Search may navigate to destructive actions but NEVER execute them directly.
4. Flex Flowboard: OPTIONAL useful READ-ONLY visualization of actual order/payment/review/fulfillment lifecycle. No invented status machine, no drag-to-settle-money, no new commerce pipeline.
5. Flex Studio: real editable setting/template interface with safe-variable live preview, defaults/effective values, validations, versioned save and reload. Full notification Studio belongs to TASK 2; TASK 1 may create reusable preview/editor primitives only.
6. Flex Pulse: OPTIONAL compact truthful status for supported readiness/provider/worker/delivery observations; show timestamps/stale/unavailable. Never fabricate country maps, ping, node status, bandwidth or uptime; not a new monitoring platform.

All existing Admin pages (customers, services, orders, payments, finance, wallets, refunds, promotions, referrals, resellers, catalog, inventory, providers, test offers, SMS, bank accounts, Admins, roles, audit) should visually fit Flex OS through safe shared-shell/component/mobile-layout improvements. Keep working backend forms, behavior and authorized actions. Do not rewrite finance engines or claim every page migrated without actual coverage. Prioritize high-traffic mobile workflows, preserve previous routes and special states. New communications pages are added in TASK 2 using the Task 1 design system.

### 2.1 Android, iOS, Telegram WebView and accessibility compatibility (cross-platform acceptance)

The owner's priority is excellent performance and usability on ALL smartphones, equally Android and iOS, not an iPhone-specific design. Implement feature detection/progressive enhancement rather than UA-based assumptions. Keep the default FlexVPN light London Blue aesthetic without forcing Telegram to a contradictory unreadable color scheme.

- Supported runtime contexts to validate separately: recent Android Chrome and Android Telegram in-app WebView, recent iOS Safari and iOS Telegram in-app WebView, as well as desktop Chromium/WebKit and Telegram desktop where available. Record actual devices vs browser emulations, OS/browser/Telegram versions and unsupported native tests; never claim real native testing from Playwright-only device emulation. Use modern browsers supported by the actual project, not speculative legacy compatibility.
- Web viewport and Mini App sizing: use robust `dvh`/`svh`/`vh` progressive fallback where appropriate, avoid rigid `100vh` app shells or fixed heights that fail in resized WebViews. Respond to available Telegram viewport and viewport-stability events, normal/maximized/expanded modes and app appearance changes; avoid layout thrashing during unstable sheet drags. Safe area must consider both CSS `env(safe-area-inset-*)` and Telegram safe-area/content-safe-area insets when supported, without double-counting. Content and primary actions cannot be hidden by system status bar, notch/cutout, navigation gestures, home indicator, Telegram header or bottom sheets.
- Keyboard and focus: Android and iOS soft keyboards can resize the VISUAL viewport differently. Prefer accessible native input/focus behavior and use `window.visualViewport` where supported, with safe fallbacks. Keep currently focused input, autocomplete/menu items, search results and future support reply composer reachable; handle viewport resize, zoom, orientation and scroll anchoring without jumping or trapping focus. Do NOT depend on the experimental VirtualKeyboard API without feature detection and fallback. Avoid iOS focus auto-zoom caused by excessively small text inputs.
- Navigation, gestures and dismissal: browser-history Back, Telegram BackButton where actually supported, Android system/back gesture and UI Back must behave predictably with nested sheets, dialogs, searches and detail views. Do not hijack global Back or intercept gestures unnecessarily; protect unsaved edits and pending safe confirmations. Telegram vertical swipe/close protection/fullscreen methods should only be used if current client/API capability and actual UX justify them; do not trap users in the Mini App. Buttons must never overlap system gesture regions.
- Telegram Mini App integration: check platform/API version and method support before using viewport/fullscreen/back/theme/haptic or other optional methods. Subscribe/unsubscribe to supported theme and viewport changes without leaks. Handle light/dark Telegram themes while preserving a readable app-owned brand style; contrast and form inputs must remain visible in either host theme. Use official Telegram WebApp integration and existing server-verified authentication/session flow; never trust client-side initDataUnsafe, platform query parameters or spoofable user agents for authorization.
- Interactions and accessibility: touch targets ~44 CSS pixels wherever practical, no hover-only menus, proper focus/ARIA, visible keyboard navigation, readable Persian/RTL with mixed English identifiers, long Telegram IDs/numbers/links, large-text/zoom resilience, reduced motion, sufficient contrast and efficient touch scrolling. Respect scroll containment; prevent background scrolling for genuine modal states without breaking underlying iOS scroll. Provide selection/copy fallbacks only when justified; do not rely on unsupported Web Share, clipboard or haptic APIs.
- Performance and reliability: support low-memory/budget Android devices as well as iOS; no giant blur layers, gratuitous effects, excessive rerenders or heavy external dependencies. Handle slow/reconnecting networks, request cancellation, duplicate taps and retryable errors, and preserve secure sessions. Do not store sensitive admin/financial/private-file data in unsafe local caches or service workers.
- Verification matrix: layout widths 320/360/375/390/430/768/1280/1440 px; Android-like Chromium mobile emulation AND iOS-like WebKit mobile emulation, portrait/landscape, keyboard-open/closed, compact/expanded Telegram viewport where testable, dark/light host theme, reduced motion, scrolling and touch back/gesture, large text, RTL/mixed scripts, critical finance and permissions routes. Run actual Android Telegram/iOS Telegram checks if environment/device access exists, otherwise report explicit limitation and the manual device validation required before deployment. Do not assert real-device compatibility solely from screenshots or green CI.
- The same cross-platform requirements apply to TASK 2's Support Inbox, broadcast composer and notification Studio; TASK 2 is responsible for additional regression testing, not reconstructing this foundation.

Official technical references to verify against latest supported versions: https://core.telegram.org/bots/webapps ; https://developer.mozilla.org/en-US/docs/Web/API/VisualViewport ; https://developer.mozilla.org/en-US/docs/Web/CSS/Reference/Values/env ; https://developer.mozilla.org/en-US/docs/Web/API/VirtualKeyboard_API .

## 3. Phase 5-B2B — authorized functionality for TASK 2

### 3.1 Support Inbox and customer conversations

Use existing Phase 4-B support domain, database and Telegram flows (not a second system). Full Persian responsive Admin experience: awaiting-admin/mine/unassigned/open/closed queues where backend supports them; correct filters/search/pagination; ticket number, category, priority, assigned Admin, last activity, status, customer; full chronological thread; sender distinctions; message/event history; text reply and existing supported safe photo/file attachments; file preview/download through PRIVATE authorized relay only; assign/reassign, priority change if supported, close/reopen under existing rules; version/stale conflict feedback; authorized profile/services/orders/wallet/block-state shortcuts from ticket. Mobile needs excellent queue chips, full-screen conversation, sticky reply and keyboard safety.

Preserve existing three-open-ticket customer cap, seven-day reopen policy, optimistic versions, duplicate-update idempotency, append-only audit/history, assignment constraints, customer isolation and correct roles support_tickets.read vs support_tickets.manage. Existing private attachments are content-sniffed JPEG/PNG/WebP/PDF with 10 MB bound (verify exact current contract); no public file links, arbitrary filesystem paths, path traversal, uncontrolled sizes or cross-ticket access. Preserve notification intents. Real send state must not be fabricated.

### 3.2 Broadcasts / ارسال همگانی

Existing Phase 4-B foundation only: ALL registered users and historical BUYERS defined by successful purchase/renewal, not merely active subscription. No reseller/non-buyer/geographic arbitrary audience segmentation without explicit approval. UI includes authorized audience selection, authoritative count, message composer, preview, clear audience confirmation, server-side broadcasts.manage permission, idempotent submission, recent jobs and delivery progress with actual queued/sent/failed/skipped counts, accessible mobile composition and errors. Existing text/copy/forward must preserve Telegram semantics: copy or original forward only from verified authorizing Admin's private-chat source where required, protected content denied, no fabricated Telegram source ID, no silent forward->copy fallback. Use bot-native source handoff if Web cannot originate a legitimate source; clearly state unsupported actions.

Delivery via existing durable outbox/batch/consumer, respect Telegram rate limits/consent/blocked customers, retries, flood backoff and uncertain-never-resend. Never send actual test broadcasts or bulk sends inside web requests. Queued never means delivered.

### 3.3 Notification Studio, templates, thresholds and support configuration

Reuse backend/src/flexvpn/notification_templates.py catalog, versioned CustomerConfiguration and existing permissions. Verify endpoints GET /admin/customer-controls/notification-templates and POST /admin/customer-controls/notifications. Complete catalog derived from backend, not partial hardcoded list; default/effective/override states, Persian labels, variables allowlist and quick insertion, safe simulated preview, optional enablement and mandatory-template protection, restore defaults only by actual contract, validated versioned save/audit and re-fetch. Include real payment, fulfillment, service ready/expiry, traffic, TestOffer, renewals, auto-renew, gifts, refunds, referrals, ticket, link rotation/deletion templates as backend provides. Do not invent new event types or imply preview equals delivered Telegram message.

Expose existing notification thresholds (examples 80/90 percent traffic, 24/6 hours remaining) only if authoritative read/write backend support exists. Preserve once-per-cycle, highest-urgent notice, expiry/exhaustion semantics, no duplicate delivery and mandatory notices. No fake editable settings or new scheduler.

Expose actual SupportConfiguration fields through GET /admin/customer-controls/configuration/support and POST /admin/customer-controls/support after verifying current schemas and permissions. No invented SLA, AI, escalation engine or unsupported new ticket categories/statuses. Support config/templates should have Persian HelpTips and precise validation.

For all B2B endpoints use: existing backend/API directly where present; otherwise narrowly scoped secure API/BFF adapter over verified domain operations; missing business logic -> safely defer and record owner question, NOT invent it. Maintain per-field privacy, CSRF, session, exact Origin, RBAC, no-store private media, audit and idempotency. No wildcard API proxy.

### 3.4 Additional preserved user decisions from earlier FlexVPN work

These decisions remain binding project context even where execution is explicitly deferred to B3, Phase 6, checkout or deployment. Neither TASK 1 nor TASK 2 should quietly redesign them, declare them finished, or treat an exploratory question as an approved architecture requirement.

- Payment Mini App must remain PAYMENT-ONLY, but approved checkout/payment states include «مشکل در پرداخت؟ ارتباط با پشتیبانی» and an opaque, ownership-verified handoff to the NATIVE Telegram purchase-support conversation. It must remain accessible in active, normal-expired, late, pending-review, rejected/problem and late-ended checkout states as specified in FLEXVPN_SPEC.md §4.2. Do not expose raw order/customer UUIDs, private financial evidence or another buyer's data. Implement only in its separately scheduled payment checkout scope; TASK 2 may link authorized existing backend support records without expanding the customer Mini App.
- The seller-facing Admin panel must allow nontechnical authorized management of editable options with concise Persian explanations/HelpTips. Existing real settings may be edited; unavailable settings must be clearly deferred, not represented as working controls. Financial audit, RBAC and immutable ledger rules can never become cosmetic or editable toggles.
- The user has specifically requested manually adjustable Telegram **premium/custom emoji**. If Telegram premium emoji IDs/custom rendering cannot be reliably edited in the Web Admin, preserve a secure alternative: an **Admin-only** button in the native Telegram bot's MAIN menu, visible only to currently authorized owner/admin identities with the correct permissions; authorized changes must persist, validate IDs/capabilities and have ordinary emoji fallback. Never show this button to ordinary customers. This is tracked for a later authorized Admin/bot appearance implementation (B3/Phase 6), not TASK 1 or TASK 2. Do not fake unsupported Telegram button colors/emoji capabilities.
- Regular customer bot menu decisions are preserved for later work: prominent buy-service entry with dynamically configurable text and a distinct illustrative/banner area (inspired by, not a copy of, supplied examples); My Services/renew, Wallet plus explicit «شارژ» entry, account, guides/downloads, referrals, and support; TestOffer/free trial visibility respects current membership/eligibility and status; first-only greeting; premium/custom emoji with readable fallback; client-specific application recommendations and accurate instructions. The Admin redesign must NOT overwrite customer-menu UI or treat these deferred customer-facing design details as B2B.
- Installer/bootstrap wizard remains an existing project requirement: obtain bot token, verified owner numeric Telegram ID, optional username and domains, create private server configuration and full-permission owner; retain existing migration, safe initialization and deployment behavior. Do not build a new deployment/distribution product during these two UI tasks. Independently hosted multi-seller copies were discussed only as a possibility and were NOT approved as mandatory architecture.
- Existing Admin/owner management requirements remain: granular roles, separation of duties, backend-enforced authorization, protected owner, persistent audit and no ability for an ordinary Admin to expose privileged menu/actions simply by manipulating the client. Never treat the Web UI as authority for sensitive state.
- Human review remains the GitHub release gate. Do not enable unattended CI auto-fix/auto-merge workflows. Claude may fix defects within its explicitly approved feature branch, test, commit and push, but must not automatically merge or deploy; owner reviews the CI, PR and eventual merge.

## 4. Hard deferrals — retain in tracker, do not quietly drop or implement

- Phase 5-B3: advanced business dashboard, net-profit and charts, top customers, CSV/XLSX reports, backups/restore, general content/maintenance/central settings, bot-banner, bot-message and custom emoji editors where not already supported.
- Phase 6: final broader customer Telegram bot UI polish and supported premium/custom emoji + native button options (including Admin-only Telegram management shortcut if Web cannot handle premium emoji IDs), animation/image/banner, device-specific imports, accessible fallbacks and content consistency. Preserve previously approved first-only greeting and Telegram bot menu/customer behaviors; Admin changes may not rewrite them.
- F16 is an initial five-second disabled acknowledgment during payment/checkout, controlled by Admin-set successful visit/payment count threshold; it is NOT a refund warning and belongs to payment-only Mini App checkout.
- Other B2A known limits: wallet bonus tiers, bank icon upload, manual SMS-evidence linking UI, raw SMS viewing, login throttling as appropriate; keep actual phase status accurate.
- Actual Telegram/production SMS/PasarGuard live actions require separate approved controlled integration/deployment testing.
- No hypothetical mandatory independent multi-seller deployment architecture, no general-purpose AI support, no new order/finance/refund rules, no unauthorized API or SMS evidence browsing.

## 5. Validation and completion standard

Every task: inspect current source and specs; write clear before/after scope inventory and acceptance matrix; implement working functionality not mockups; focused tests during work; validate strict RBAC, CSRF/Origin, session revocation, owner protections, private attachments, concurrency/idempotency, financial and provider non-regression. Test all changed Admin workflows. Use disposable fixtures/mock Telegram; never live send or mutate production data. Run appropriate Ruff/format, strict mypy, focused+one final full backend pytest, Admin web tests, ESLint, TS type checks, production web build, Alembic only if modified, container smoke where available. Verify GitHub CI on the pushed SHA; never claim a check passed unless observed. Avoid wasteful repeated full suites.

Browser-based visual check at least 320/360/375/390/430/768/1280/1440 where available. Real Chromium/Playwright screenshots/interactions, not only TypeScript build; if browser not available, explicitly report it. At minimum test home, search, customer, order/payment/finance/wallet/reseller screens in TASK 1; Support Inbox/ticket, broadcasts, notification Studio and affected existing screens in TASK 2. No horizontal scroll, safe areas and keyboard correctness, no dead controls, clear handling of unauthorised/stale/error/loading/empty states. Prefer mobile as acceptance gate.

Per-task checkpoint documents: docs/archive/PHASE5_FLEX_OS_CHECKPOINT.md (TASK 1) and docs/archive/PHASE5B2B_CHECKPOINT.md (TASK 2). Update current implementation status, traceability, architecture and ADMIN_SETTINGS_REGISTER where materially changed. Change this master plan progress ONLY for completed verified features; note source, real tests, missing pieces and deferrals. Preserve historic checkpoints and future-owner questions. Do not confuse verified-local with deployed/live tested.

### Progress matrix (initial state)

| Requirement | Task owner | Status at plan creation |
| --- | --- | --- |
| Flex OS design tokens, shell, mobile bottom tabs, responsive primitives, existing Admin retrofit | TASK 1 | Implemented on `feat/phase5-flex-os-foundation`; all 40 Admin routes browser-emulated at 8 widths in Light and Dark (incl. the 23 secondary pages, completion pass); real devices not tested |
| Graphite Dark Theme (Light default / Dark / System, Telegram + OS sync) | TASK 1 | Owner-approved (O5) 2026-10-11; implemented and verified locally + browser-emulated; real devices not tested |
| Unsaved-change protection on Back/Forward, Android Back, Telegram BackButton | TASK 1 | Implemented, browser-emulated (completion pass) |
| Permission-aware Mission Control and real action queue links | TASK 1 | Implemented + verified locally (adapter tests, browser-emulated UI); support counts left to TASK 2 |
| Customer 360 navigation/context | TASK 1 | Implemented, browser-emulated |
| Spotlight across verified read-only indexes/routes | TASK 1 | Implemented + verified locally; exact-match identity search (owner decision O2) |
| Accurate read-only Flowboard/Pulse where supported | TASK 1 | Implemented in limited, truthful form; fulfillment queues exact via `GET /admin/orders?fulfillment=` (O3); Pulse never presents group verification as live health |
| Support Inbox, threads, assignments, protected attachments | TASK 2 | Implemented on `feat/phase5-b2b-communications`; verified locally + browser-emulated (Chromium); real devices not tested |
| Broadcast composer, audience count, safe Telegram source flow, progress | TASK 2 | Implemented (text from Web; copy/forward by verified bot handoff); failed vs uncertain separated; verified locally + browser-emulated |
| Notification template Studio and mandatory protection | TASK 2 | Implemented (complete backend catalog, per-template stale-checked save); verified locally + browser-emulated |
| Notification threshold/support config existing settings editor | TASK 2 | Implemented over the existing contracts; persistence and effect verified locally |
| Cross-task mobile regression/security checks | TASK 2 | All 40 TASK 1 routes + 7 B2B routes at 8 widths × Light/Dark (Chromium); WebKit and real devices not available |
| B3 advanced BI/backup/content and Phase 6 customer UI polish | Later phases | Deferred, explicitly retained |

### TASK 1 progress — 2026-10-11 (`docs/archive/PHASE5_FLEX_OS_CHECKPOINT.md`)

- Base `origin/main` 1361a46; branch `feat/phase5-flex-os-foundation`; no PR/merge/deploy.
- Implemented: Flex OS tokens and shared components; workspace navigation (support workspace
  hidden until TASK 2 adds a page); cross-platform layer (safe areas once, dvh + Telegram stable
  height, keyboard via visualViewport, version-gated Telegram BackButton/colours/haptics/closing
  confirmation); history-aware sheets/dialogs; Mission Control, Spotlight, Flex 360, read-only
  Workboard (Flowboard) and Pulse; Studio foundations (editor/preview, sticky actions, unsaved guard).
- Backend: read-only `GET /admin/operations/overview` and `GET /admin/search` (fail closed for
  unrelated roles, permission- and scope-gated, capped/bounded); no migration; no financial/provider/RBAC policy change.
- Verification: backend ruff/format/mypy, 7 new adapter tests, full backend suite; web lint,
  typecheck, build, admin + payment tests; Playwright Chromium 324/324 (8 widths, Android-like and
  iOS-like emulation on Chromium, simulated Telegram host). Not tested: WebKit, real Android/iOS,
  real Telegram clients; Telegram docs unreachable from the sandbox — re-verify before deployment.
- Open owner questions O1–O5 (outbox visibility role, username prefix index, fulfillment filter,
  bundled Persian font, Graphite theme). TASK 2 rows above are unchanged.

### TASK 1 completion pass — 2026-10-11 (checkpoint §0)

- Owner decisions: O1 outbox owner-only; O2 exact username search; O3 fulfillment filter where
  safe; O4 system fonts; O5 Graphite Dark Theme approved — now implemented and verified (this
  supersedes "dark Graphite optional" in §2 for TASK 1; Light stays the default).
- Implemented: Graphite theme over the same semantic tokens with Light/Dark/System, per-device
  preference, pre-paint boot script, Telegram header/background + theme-color sync; Back-safe
  unsaved-change guard; read-only orders fulfillment filter (no migration); corrected Pulse
  wording; the 23 secondary pages browser-verified in both themes; role-editor labels; generated
  agent files no longer hidden by `.gitignore` nor produced by tests.
- Verification and limits are recorded in the checkpoint (Chromium emulation only; WebKit, real
  Android/iOS and real Telegram clients not tested). TASK 2 scope and all deferrals unchanged.

### Telegram Admin Quick Operations — 2026-10-11 (`docs/archive/TELEGRAM_ADMIN_QUICK_OPS_CHECKPOINT.md`)

- Separate owner-requested task after TASK 1 (PR #24 merged), branch
  `feat/telegram-admin-quick-operations` from `116ac44`; replaces the standalone free-service
  prompt. Not TASK 2: Support Inbox, broadcast workspace and notification Studio rows above are
  unchanged; the bot reuses the existing Phase 4-B ticket/broadcast/emoji flows.
- Delivered in the native bot: permission-aware quick menu, free service creation under the new
  dedicated `subscriptions.manual_free` (migration `0022`, no backfill), Customer Quick View,
  service quick management (existing enable/disable intents), payment review with three separate
  decisions, wallet view + manual CASH credit, problem orders/status via the shared
  `build_overview` (Mission Control logic unchanged), TestOffer resets, plan stock, block/unblock.
- Verified locally with real PostgreSQL and fake Telegram transport; real Telegram clients and live
  PasarGuard not exercised. Owner questions Q-T1–Q-T3 recorded in the checkpoint.

### TASK 2 progress — 2026-10-11 (`docs/archive/PHASE5B2B_CHECKPOINT.md`)

- Base `origin/main` 3ff1452 (PR #24 + PR #25 merged, CI #120 green); branch
  `feat/phase5-b2b-communications`; no migration, no new permission code; no PR/merge/deploy.
- Delivered §3.1–§3.3: Support Inbox (real queues, exact search, keyset history, events, reply,
  private attachments, assign/priority/close/reopen, stale/idempotent handling, permission-scoped
  customer context), broadcast workspace (approved audiences, counts, text composer, confirmation,
  persisted progress, bot handoff for copy/forward), notification Studio (complete catalog,
  variables, preview, mandatory protection, restore, stale-checked per-template save), threshold
  and support settings editors; Mission Control, Workboard, Flex 360 and Spotlight integration.
- Shared support admin operations accept the authenticated Web session as well as the verified
  Telegram principal; neither is fabricated from the other.
- Open owner questions: Q-T1–Q-T3 unchanged; new Q-B1 (bot ticket context vs Web separation).
- Not tested: WebKit, real Android/iOS devices, real Telegram clients.

### Phase 5-B3 progress — 2026-10-11 (`docs/PHASE5B3_CHECKPOINT.md`)

- Base `origin/main` e132881 (PR #27); branch `feat/phase5-b3-advanced-management`; migration 0023;
  seven new permission codes (owner-only by default); no PR/merge/deploy.
- New Flex OS workspaces «کسب‌وکار و گزارش‌ها» (داشبورد کسب‌وکار, گزارش‌ها و خروجی‌ها) and «تنظیمات»
  (hub, تنظیمات ربات, کانال‌ها, راهنمای اتصال, متن‌ها و بنرها, ایموجی‌ها, آیکون بانک‌ها); «پشتیبان‌گیری و
  بازیابی» under سیستم. Mission Control stays the operational home; Spotlight lists the new pages and
  settings by server permission.
- Net profit implemented under the owner-approved recognition policy (2026-10-11); restore is an
  operator procedure (no HTTP restore).

## 6. Required acceptance and reporting discipline

A task's completion report must include: base/head SHA, branch, implemented and NOT implemented items, changed Admin pages/routes, backend API changes and migrations if any, permissions, mobile tested viewports, actual focused/full test counts, CI run URL/result or pending state, remaining owner questions and explicit confirmation no PR/merge/deploy. The current task may update its own matrix rows; do not mark future task rows complete. Owner decides PR creation/merging between TASK 1 and TASK 2. Do not let broad design work hide missing B2B functionality or vice versa.

This master document is binding for BOTH approved prompts. Any unapproved new business policy requires an explicit owner decision rather than an implementation guess.
