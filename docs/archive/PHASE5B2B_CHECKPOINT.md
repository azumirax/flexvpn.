# Phase 5-B2B — Support, Communications & Final Integration (TASK 2) checkpoint

Date: 2026-10-11. Branch `feat/phase5-b2b-communications`, created from verified `origin/main`
`3ff1452` (contains Flex OS PR #24 merge `116ac44` and Telegram Admin Quick Operations PR #25
merge `3ff1452`; main CI "Foundation" run #120 on that SHA succeeded —
https://github.com/azumirax/flexvpn./actions/runs/38136680946). No migration. No PR, merge,
rebase, force-push or deployment. No real Telegram broadcast, customer contact or production
action. Status words: **Verified locally** = automated checks executed in this container
(PostgreSQL 16, Redis); **Browser-emulated** = Playwright against the production build with a
synthetic backend; **Not verified** = not executed. Nothing was tested on a real phone or a real
Telegram client.

## 1. Implementation inventory (before coding)

| Capability | Existing backend | Missing before B2B | Action |
| --- | --- | --- | --- |
| Ticket queues, conversation, reply, assign, priority, close/reopen | `support.py` — Telegram principal only (`VerifiedCustomerPrincipal`) | Web Admin principal; list/detail/history/attachment HTTP API | Shared admin operations accept the authenticated Web session too (never a fabricated Telegram identity); new narrow `support_admin_api.py` |
| Private attachments | `support.sniff`/`store_attachment`, `StoredFile`, `FileService` | Authorized HTTP read; Web upload | Ticket-bound download endpoint + BFF relay; JSON/base64 upload adapter + multipart BFF relay, same sniffing/10 MB/single-use rules |
| Broadcast create (text) | `POST /admin/customer-controls/broadcasts` | Audience counts, history, progress over HTTP | `GET /admin/broadcasts/audiences`, `/admin/broadcasts`, `/admin/broadcasts/{id}` over `audience_count`/`broadcast_progress` |
| Copy/forward broadcasts | Telegram admin flow (verified private-chat source) | — (Web cannot originate a verified source) | Bot handoff card; no Web copy/forward |
| Notification templates | `GET …/notification-templates`, `POST …/notifications` (whole map) | Revision token; per-template save without lost concurrent edits | Additive `revision`/`updated_at` on GET; `POST …/notification-templates/{event}` (stale-checked, lock-serialized merge) |
| Alert thresholds | `GET/POST /admin/notification-settings` | — | UI only |
| Support configuration | `GET …/configuration/support`, `POST …/support` | — | UI only |
| Mission Control / Workboard support signals | none | Summary read | `GET /admin/support/summary` (support only; `build_overview` and the Telegram problems view unchanged) |
| Spotlight tickets | none | Ticket hits | Exact ticket number/UUID, customer Telegram ID/@username; no message content |

## 2. Delivered

### Support Inbox («صندوق پشتیبانی», `/support`, `/support/[id]`)
- Queues from real backend semantics: در انتظار پاسخ مدیریت (open + awaiting admin), تیکت‌های من
  (open + assigned to me), بدون مسئول, تیکت‌های باز, بسته‌شده — with server counts, the high
  priority waiting count and oldest waiting age; plus `all` for exact search and Customer 360.
- Bounded server queries: page size ≤ 50, category/priority filters, exact identity search only
  (ticket number with/without «#», Persian digits, Telegram ID, @username, UUID). No free-text scan
  of message bodies. Filters/page persist per tab; `?queue=` deep links from Mission Control.
- Rows: number, customer identity (LTR-isolated), last activity, last-message preview (≤160
  chars, attachment marker), state, priority, category, assignee.
- Conversation: complete chronological history with keyset pagination (`before`), loading older
  messages keeps the reading position, newest page merge plus automatic gap-filling after a long
  absence (no message can be skipped or duplicated — merge by append-only ID), interleaved system
  events (created/assigned/unassigned/priority/closed/reopened), day separators, customer/admin
  sides (Telegram-like), real timestamps, author admin label. No typing/read/online/delivery
  indicators (the backend has none). Manual refresh plus refresh on tab return and `online`.
- Composer: sticky and keyboard-safe (visualViewport inset), 16 px input, Ctrl/⌘+Enter, character
  guard, image/PDF attachment with size/type pre-check, optimistic «در حال ارسال» bubble, inline
  failure with safe retry (same Idempotency-Key only for an ambiguous network failure), per-ticket
  draft preserved in this tab's sessionStorage (text only; cleared on send).
- Stale versions: «این تیکت همین حالا تغییر کرده است…»; the thread and version refresh, the draft
  is kept, and the next send uses the new version.
- Management (only with `support_tickets.manage`): assign/reassign/unassign (assignable admins,
  «سپردن به خودم»), toggle priority, close (confirmation) and reopen (confirmation; existing admin
  rule — no window/cap for admins, unchanged). Read-only admins see «فقط مشاهده» and no controls.
- Context panel (desktop ≥1280 px side panel; phone/tablet sheet): identity, block/active state,
  open-ticket count (cap 3), Flex 360 link only when `users.read` covers the customer, services only
  with `subscriptions.read` scope, recent orders only with `orders.read`, wallet only with
  `wallet_admin.read`. A support role alone sees no finance, service or evidence data.
- Attachments: images inline through the private relay (zoom sheet), PDFs download.

### Broadcast workspace («ارسال همگانی», `/broadcasts`, `/broadcasts/[id]`)
- Audiences exactly as approved: all registered users, historical buyers (settled purchase or
  renewal). Live counts with observation time and recount; explanation that recipients freeze at
  creation and blocked/ineligible users are skipped at send time.
- Plain-text composer (code-point counter = backend 4096 limit), Telegram-like preview (no
  formatting promised), explicit confirmation naming audience and count, single submission
  (in-flight ref + stable Idempotency-Key reused only after an ambiguous failure), unsaved guard.
- Copy/forward: handoff card to the native bot flow (verified private-chat source, protected
  content refused, no silent forward→copy); «بازگشت به چت ربات» inside Telegram (feature-detected
  `WebApp.close`).
- History and detail from persisted rows: phase (preparing/sending/finished), queued, sent,
  failed, **uncertain** (new separate count), skipped, pending, resolved share, grouped failure
  reasons with Persian labels, full text for text jobs. «در صف» is never shown as delivered.

### Notification Studio («استودیوی اعلان‌ها», `/notifications`, `/notifications/[key]`)
- Complete catalog from the backend (every event rendered; unknown future keys fall into «سایر
  اعلان‌ها»), Persian names/explanations, 11 groups (payments, provisioning, usage/expiry,
  renewals/auto-renew, trials, gifts, refunds, referrals, support, link rotation/deletion, other),
  default/custom/disabled/mandatory badges, local filter.
- Editor: default text, current effective text, enable toggle (absent for mandatory events),
  per-event variable picker inserting at the caret, client validation mirroring Python
  `str.format` (no spec/conversion/attribute/unknown variable, `{{`/`}}` literal), simulated
  preview with sample plain-text values (labelled as not a sent message), restore default
  (removes the override), stale-revision conflict handling, unsaved guard, read-only mode.
- «آستانهٔ هشدارها» tab: usage percentages (1–99) and remaining-time thresholds with exact
  unit conversion (minute/hour/day; stored seconds never rounded), enable flags, ≤10 each,
  uniqueness, sorted save, advisory freshness check, explanation of once-per-cycle,
  highest/most-urgent selection and exhaustion/expiry precedence.

### Support settings («تنظیمات پشتیبانی», `/support-settings`)
- Label, message and optional contact URL (http/https only), Persian help, counters, bot preview,
  advisory freshness check, unsaved guard; requires `support.manage`. No SLA/AI/escalation/
  category settings exist or are shown.

### Flex OS integration
- Sidebar/launcher workspace «پشتیبانی و ارتباطات» appears only with at least one of its real pages.
- Mission Control: three support cards (waiting, mine waiting, unassigned) with oldest age, high
  priority count and a display-only «انتظار طولانی» marker after 60 minutes; links to exact queues;
  support-only admins no longer see the "no operational queue" message.
- Workboard: read-only «تیکت‌های در انتظار پاسخ» lane (5 oldest), no drag actions.
- Flex 360: «تیکت‌ها» tab (customer's tickets) and «گفت‌وگوی باز پشتیبانی» action.
- Spotlight: ticket hits and navigation entries (waiting/mine queues, new broadcast, templates,
  thresholds, support settings), permission-filtered.

## 3. New/changed endpoints and permissions

| Endpoint | Permission | Notes |
| --- | --- | --- |
| `GET /admin/support/summary` | `support_tickets.read` | counts + oldest waiting |
| `GET /admin/support/tickets` | `support_tickets.read` | `queue`, `page`, `page_size≤50`, `category`, `priority`, `search` (exact), `user_id` |
| `GET /admin/support/tickets/{id}` | `support_tickets.read` (+ own grants for context) | events ≤200, context per permission/scope |
| `GET /admin/support/tickets/{id}/messages` | `support_tickets.read` | keyset `before`, `limit≤100` |
| `GET /admin/support/tickets/{id}/messages/{mid}/attachment` | `support_tickets.read` | message must belong to ticket; re-sniffed; `private, no-store`, `attachment`, nosniff, sandbox CSP |
| `POST /admin/support/tickets/{id}/reply` | `support_tickets.manage` | Idempotency-Key, `expected_version` |
| `POST /admin/support/tickets/{id}/attachment-reply` | `support_tickets.manage` | authorize → replay check → state check → store → `admin_reply`; ≤ ~14 MB body cap |
| `POST /admin/support/tickets/{id}/assign` · `/priority` · `/close` · `/reopen` | `support_tickets.manage` | idempotent, version-checked, audited by the domain |
| `GET /admin/support/assignees` | `support_tickets.manage` | ≤50 active admins holding `support_tickets.read` |
| `GET /admin/broadcasts/audiences` · `/admin/broadcasts` · `/admin/broadcasts/{id}` | `broadcasts.manage` | persisted counts only |
| `POST /admin/customer-controls/notification-templates/{event}` | `notification_settings.manage` | `expected_revision`, `enabled`, `text|null`; 409 `stale`/`mandatory_template`/`invalid_placeholder` |
| `GET /admin/customer-controls/notification-templates` | `notification_settings.read` | additive `revision`, `updated_at` |
| `GET /admin/search` | + `support_tickets.read` | ticket hits (number/ID/Telegram ID/@username) |

409 codes: `stale`, `ticket_closed`, `assignee_unavailable`, `attachment_rejected`,
`idempotency_conflict`, `in_progress`, `mandatory_template`, `invalid_placeholder`, `unavailable`.
No new permission code; no role changed. BFF: exact (method, path) entries, query keys `queue`,
`category`, `priority`, `before`; two dedicated relays under `/api/support/` (download, multipart
upload) with the receipt relay's protections; Next config adds the sandboxed CSP for the
download path (the global CSP otherwise overrides route headers — caught by the BFF test).

## 4. Reused business logic (no second engine)

`support.admin_reply/assign/priority/close/reopen/assignable_admins/store_attachment/sniff`,
`customer_controls.create_broadcast/audience_count/broadcast_progress/save_configuration/
latest_configuration/customer_content`, `renewal_settings.configure/current`,
`notification_templates.TEMPLATES/NotificationConfiguration/placeholders`,
`notifications.render`, `subscription_alerts.evaluate_alerts`, the durable outbox and the bot's
delivery consumer. Changes to shared code: support admin operations take
`VerifiedCustomerPrincipal | AuthenticatedAdmin` (`require_support_admin` dispatches; the Web path
re-resolves the session with `current_admin_id`); typed `ValueError` subclasses (`TicketClosed`,
`AssigneeUnavailable`, `AttachmentRejected`) so the bot's behavior is unchanged;
`BroadcastProgress.failed` now counts confirmed failures only and the new `uncertain` field the
lease-expired sends (bot progress text shows «❔ نامشخص (تکرار نمی‌شود)» when non-zero);
`save_notification_template` merges one override on the current version under an advisory lock.

## 5. Settings and effects

| Setting | Effect verified |
| --- | --- |
| Template override / disable / restore | `notifications.render` returns the override, `None` when disabled, default after restore (`test_notification_studio_catalog_override_restore_and_effect`) |
| Alert thresholds | `evaluate_alerts` warns at the saved 50 % threshold once per cycle (`test_threshold_settings_persist_and_drive_alert_evaluation`) |
| Support configuration | `customer_content(..., "support")` used by the bot returns the saved values (`test_support_settings_persist_and_reach_the_bot`) |

## 6. Tests

See §8 for commands and counts.

- Backend `tests/test_phase5b2b_communications.py` (15): session/permission/CSRF matrix; queues,
  filters, exact search, pagination without overlap, summary; 35-message history paging complete
  and ordered, cross-ticket anchor rejected, reply idempotent replay (one message, one audit, one
  notification intent), key reuse conflict, stale version; concurrent admins on one version apply
  once; assignment rules (unavailable assignee), priority, close/notification, reply on closed,
  reopen, event history and audit; revoked session and deactivated admin lose access immediately;
  customer context separation incl. OWN scope; attachment download headers, cross-ticket 404,
  forbidden roles, upload by reader refused with nothing stored, upload replay without a second
  file, HTML/GIF/oversized rejected, invalid base64, stale; Telegram principal path unchanged;
  Spotlight ticket hits without content; broadcast audience counts, permission, idempotent
  creation + audit, queued≠sent, synthetic delivery (no network), failed vs uncertain accounting,
  failure reasons, no Web source IDs; bot progress text; notification Studio full catalog,
  override/replay/stale/no lost update/mandatory/invalid placeholders/length/unknown/restore/
  render effect/audit; thresholds persistence/validation/effect; support settings persistence/
  validation/effect.
- Updated: `test_phase4b_support.py` (Admin-only ticket paths now allowed; customers still have
  none).
- Web `tests/admin-web.mjs`: routes/workspace/RBAC, allow-list positives/negatives, query keys,
  ticket search normalization, merge/timeline ordering, reply/attachment validation, sniffing,
  error codes; broadcast validation/phases/segments; template parser vs Python semantics,
  preview, save payloads, catalog grouping, **every backend template key and variable has a
  Persian label** (parses `notification_templates.py`); thresholds units/bounds; support URL
  safety; BFF download relay (types, spoofed content, SVG, traversal, auth, no-store, CSP) and
  upload relay (same-origin, cookie, key, sniffing, size, caption bound, error mapping).
- Browser `tests/b2b-visual.mjs` (new) and `tests/flex-os-visual.mjs` (now includes the 7 B2B
  routes in the full matrix).

## 6a. Acceptance matrix — every visible action

Tests: **B** = `backend/tests/test_phase5b2b_communications.py`, **W** = `apps/admin/tests/admin-web.mjs`,
**V** = `apps/admin/tests/b2b-visual.mjs` (browser-emulated), **F** = `flex-os-visual.mjs`.

| UI action (page) | Backend operation | Permission | State change | Evidence |
| --- | --- | --- | --- | --- |
| Queue tab / filters / exact search / pager (`/support`) | `GET /admin/support/tickets`, `/summary` | `support_tickets.read` | none (read) | B queues test; W `ticketsPath`; V queue counts, deep link |
| Refresh list / conversation | same GETs | read | none | V retry/error/slow |
| Open ticket (`/support/[id]`) | `GET …/tickets/{id}`, `…/messages` | read | none | B history test; V conversation |
| «نمایش پیام‌های قدیمی‌تر» | `GET …/messages?before=` | read | none | B (35 messages complete); V (41 bubbles, position kept) |
| Open image / download PDF | `GET /api/support/attachments/{t}/{m}` → `…/attachment` | read | none | B attachment headers/isolation; W relay; V image + PDF |
| Send reply / Ctrl+Enter | `POST …/reply` | `support_tickets.manage` | message appended, version+1, awaiting=customer, auto-assign, `ticket.replied` audit, `support.admin_replied` intent | B replay/one audit/one intent; V single send, CSRF, key |
| Attach + send | `POST /api/support/tickets/{t}/attachment-reply` → backend | manage | private file stored once + message | B upload/replay/rejections; W relay; V relay + spoofed refusal |
| Retry after stale | same with refreshed version | manage | as above | B stale 409; V stale keeps draft + retry |
| «واگذاری» / «سپردن به خودم» / «برداشتن مسئول» | `POST …/assign` (+ `GET /assignees`) | manage | assignee, version+1, event + `ticket.assigned` audit | B assign rules; V assign to self |
| «علامت فوری» / «اولویت عادی» | `POST …/priority` | manage | priority, event + audit | B |
| «بستن تیکت» (confirm) | `POST …/close` | manage | closed, `support.ticket_closed` intent, audit | B (incl. concurrent once); V double-tap once |
| «باز کردن دوباره» (confirm) | `POST …/reopen` | manage | open, awaiting admin, audit | B |
| Flex 360 link / services / orders / wallet in context | detail context fields | `users.read`/`subscriptions.read` scope / `orders.read` / `wallet_admin.read` | none | B context separation; V agent sees none |
| Audience choice + «شمارش دوباره» (`/broadcasts`) | `GET /admin/broadcasts/audiences` | `broadcasts.manage` | none | B counts; V counts |
| «بررسی و ارسال» → «ثبت ارسال» | `POST /admin/customer-controls/broadcasts` | `broadcasts.manage` | `BroadcastJob` + `broadcast.expand` intent + audit (once per key) | B idempotent + audit; V single submission + payload |
| «بازگشت به چت ربات» | Telegram `WebApp.close` (no API) | — | none | V (simulated host) |
| History / detail / refresh | `GET /admin/broadcasts`, `/{id}` | `broadcasts.manage` | none | B progress/reasons; V detail |
| Template list filter (`/notifications`) | `GET …/notification-templates` | `notification_settings.read` | none | B full catalog; V all rendered |
| Variable chip insert, preview (editor) | none (client) | — | none | W parser/preview; V caret insert |
| Enable toggle / text save | `POST …/notification-templates/{event}` | `notification_settings.manage` | new configuration row + audit; render effect | B override/stale/mandatory/effect; V save payload |
| «بازگردانی به پیش‌فرض» | same (`enabled:true, text:null`) | manage | override removed | B restore |
| Threshold add/remove/toggle/save | `POST /admin/notification-settings` | `notification_settings.manage` | new `RenewalSettings` row + audit; `evaluate_alerts` effect | B persistence + effect; V sorted payload |
| Support settings save | `POST /admin/customer-controls/support` | `support.manage` | new configuration row + audit; bot content | B persistence + effect; V payload, unsafe URL refused |
| Mission Control support cards | `GET /admin/support/summary` | read | none | V card + deep link |
| Workboard support lane | `GET …/tickets?queue=waiting&page_size=5` | read | none | V lane |
| Flex 360 «تیکت‌ها» tab / «گفت‌وگوی باز پشتیبانی» | `GET …/tickets?queue=all&user_id=` | read | none | V tab |
| Spotlight ticket result | `GET /admin/search` | read | none | B hits; V navigation |

No decorative control exists without one of these operations; read-only roles get no mutation
control (V rbac).

## 6b. Completeness audit against master plan §3

| §3 requirement | Status |
| --- | --- |
| 3.1 queues (awaiting-admin/mine/unassigned/open/closed), filters/search/pagination | Done (search is exact identity only — no free-text body search, by design) |
| 3.1 ticket number, category, priority, assignee, last activity, status, customer | Done |
| 3.1 full chronological thread, sender distinctions, message/event history | Done |
| 3.1 text reply + safe photo/file attachments, private relay preview/download | Done |
| 3.1 assign/reassign, priority, close/reopen under existing rules, stale feedback | Done (admin reopen rule unchanged) |
| 3.1 authorized profile/services/orders/wallet/block-state shortcuts | Done (each under its own permission; block state shown, block action stays in Flex 360) |
| 3.1 mobile queue chips, full-screen conversation, sticky reply, keyboard safety | Done (browser-emulated) |
| 3.1 constraints (3-open cap, 7-day reopen, versions, idempotency, audit, isolation, roles, 10 MB sniffed) | Preserved; tested |
| 3.2 audiences all/buyers, authoritative count, composer, preview, confirmation, `broadcasts.manage`, idempotent submit, recent jobs/progress | Done |
| 3.2 copy/forward semantics, verified source, protected content, no silent fallback | Preserved; Web uses bot handoff |
| 3.2 durable outbox/rate limits/retries/uncertain-never-resend; queued ≠ delivered | Preserved; uncertain shown separately |
| 3.3 Studio: catalog from backend, default/effective/override, Persian labels, variables + insertion, safe preview, mandatory protection, restore, versioned save/audit, re-fetch | Done |
| 3.3 thresholds editor only where backed | Done |
| 3.3 SupportConfiguration editor, HelpTips, validation | Done |
| 3.3 narrow adapters, no wildcard proxy, privacy, CSRF, Origin, RBAC, no-store media | Done |
| Cross-platform (§2.1) for the new screens | Browser-emulated in Chromium at 8 widths, Light/Dark/System, Android-like and iOS-like descriptors; WebKit and real devices **not** tested |

## 7. Browser/device matrix

All runs: Playwright 1.56 **Chromium** against the production build and a synthetic backend.
WebKit is not installed in this environment (only Chromium under `/opt/pw-browsers`); the B2B
script probes WebKit and runs every section on it when available — it recorded "not installed".
iOS-like runs use the iPhone 14 Pro descriptor on Chromium (not WebKit, not iOS). No real
Android/iOS device, Telegram Android/iOS/Desktop client or real soft keyboard was used.

| Context | What ran |
| --- | --- |
| Widths 320, 360, 375, 390, 430, 768, 1280, 1440 × Light + Graphite Dark | `flex-os-visual.mjs`: all 40 TASK 1 routes + 7 B2B routes — overflow, runtime errors, 44 px bottom bar, rendered contrast at 390/1440; `b2b-visual.mjs`: 13 B2B/integration views |
| System theme | OS dark + reduced motion → Graphite applied on the conversation |
| Android-like (Pixel 7), iOS-like descriptor (iPhone 14 Pro on Chromium) | conversation, history paging, keyboard-open composer (viewport shrink), reply, stale, attachment, details sheet + Back, broadcast confirm + handoff |
| Desktop 1440 | split inbox, side context panel, Ctrl+Enter, assign to self, Studio guard, thresholds, support settings |
| Simulated Telegram host | `WebApp.close` handoff from broadcasts |
| RBAC | read-only reader (no composer/controls, settings forbidden), broadcaster (no inbox, read-only Studio), support agent (no finance/service context) |
| Resilience | list 502 → error + retry recovers, slow network skeleton, 20 px base text without overflow, network-recovery refresh, overview 502 keeps support counts truthful |

## 8. Verification results (this container: PostgreSQL 16, Redis, Node 22; CI uses PG 17 / Node 24)

| Command | Result |
| --- | --- |
| `uv run ruff check .` / `uv run ruff format --check .` / `uv run mypy src` | clean / 201 files formatted / no issues (122 files) |
| `pytest tests/test_phase5b2b_communications.py` | 15 passed |
| Focused regression (`test_phase4b_support.py`, `test_phase4b_lifecycle.py`, `test_phase4b_bot.py`, `test_phase4b_notifications.py`, `test_flex_os_operations.py`, `test_admin_core.py`, `test_telegram_admin_quick.py`) | 110 passed after updating one Phase 4-B assertion (Admin ticket paths now intentionally exist) |
| Full backend `pytest -q` | **1441 passed**, 0 failed (1294 s) |
| `alembic upgrade head` + `alembic check` | no drift (no migration added) |
| `npm run lint` / `npm run typecheck` / `npm run build` | clean / clean / success (all routes incl. 7 new pages and 2 relays) |
| `npm run test --workspace=@flexvpn/admin` | passed (513 assertions in the file, incl. new B2B logic and BFF relay tests) |
| `npm run test:bff --workspace=@flexvpn/payment` | 1 passed |
| `docker compose config --quiet` | passed (container image build/up is left to CI) |
| `node tests/flex-os-visual.mjs` | **1626/1626** |
| `node tests/b2b-visual.mjs` | **274/274** |

Defects found and fixed by these runs: rendered contrast of muted text on admin bubbles (4.46:1);
double-tap could send twice before re-render (in-flight refs); late-loading images broke
stick-to-bottom; global CSP overrode the attachment relay's sandbox CSP; HelpTip inside a
`<label>` polluted field names; a long unbreakable username overflowed the Workboard lane at
1280 px; broadcast navigation after save fought the unsaved-change guard (now `navigate(force)`).

GitHub CI on the final pushed commit: see the final report.

## 9. Limitations, deferrals and owner questions

- Web copy/forward broadcasts are not possible by design (no verified Web source); bot handoff.
- Support settings and thresholds use an advisory (client) freshness check — the existing POST
  contracts have no revision field; last write wins if two admins save in the same instant.
  Notification templates have a server-side revision check.
- Admin reopen keeps the existing rule (no 7-day window/3-open cap for admins); the customer rule
  is shown as information. Not changed without an owner decision.
- No live push: inbox/conversation/broadcast refresh manually, on tab return and on network
  recovery.
- The Telegram bot ticket context (Phase 4-B) still lists recent orders for ticket readers; the
  Web context is stricter (orders only with `orders.read`). Owner may want the bot aligned (Q-B1).
- Attachment uploads may leave one unreferenced private blob when two identical requests race
  (never a second message) — consistent with the storage module's documented no-orphan-cleanup
  policy.
- Preserved open owner questions: **Q-T1**, **Q-T2**, **Q-T3** (Telegram quick operations) —
  unchanged.
- New owner question **Q-B1**: align the bot's ticket customer context with the Web permission
  separation (hide recent orders without `orders.read`)?
  **Resolved 2026-10-11** in the cross-phase audit (A1): the bot context now requires
  `orders.read`, scoped `subscriptions.read` and `wallet.admin.read` per section, like the Web
  context. See [CROSS_PHASE_BUG_AUDIT.md](CROSS_PHASE_BUG_AUDIT.md).
- Deferred unchanged: B3 (dashboards, reports, backups, content/emoji/banner editors), Phase 6
  customer bot UI, F16 checkout friction, payment-only Mini App support handoff implementation.
