# FlexVPN — Requirements Traceability Register

## Owner decisions of 2026-11-08 — Stage 5.5 (Issue #86) implemented on a branch (not merged)

Rules: `FLEXVPN_SPEC.md` §1.3. Evidence: `docs/IMPLEMENTATION_STATUS.md` (Issue #86).

| Requirement | Change of 2026-11-08 | Stage |
| --- | --- | --- |
| Q04, Q07, Q08, F13 (RTL native screens, few messages, official styles, emoji fallback) | No drawn separators; one primary and one success action on Home; equal choices neutral; Rich for information screens with classic fallback | 5.5 |
| Q43 (buy button on top, functional colours) | Home: buy · services/wallet · free test · orders/support · «امکانات بیشتر» | 5.5 |
| Q15 (one test per offer) | Free test always on Home; its screen explains why none is available; limits unchanged | 5.5 |
| Q42 (numeric ID) | ID as code text and a `copy_text` button labelled with the ID | 5.5 |
| Q38, F20 (referral notices) | Invite and commission notices aggregated per fixed 60-minute window into one edited message | 5.5 |

## Owner decisions of 2026-11-01 — stage 3 implemented (not deployed); stages 4–6 planned

Rules: `FLEXVPN_SPEC.md` §1.2, §4.5, §4.6 (final Stage 3 decisions), §6.2. Plan: [ROADMAP_20261101.md](archive/ROADMAP_20261101.md).
Design-only work does not satisfy any ID below. Stage 3 evidence: `docs/IMPLEMENTATION_STATUS.md`
(Stage 3A, 3B, 3D); merged is not deployed.

| Requirement | Change of 2026-11-01 | Roadmap stage |
| --- | --- | --- |
| Q02, F01, F02, F17 (London Blue, light glassmorphism, light London Blue payment page) | Superseded as the design basis by spec §1.2. The current implementation stays until a new direction is approved. | D1–D4, 6 |
| F11 (no customer theme choice; fixed identity) | Unchanged: no theme picker. Whether the payment page follows Telegram's light/dark scheme is decided at D3. | D3, 6 |
| Q05, F04, F05, F09, F14 (visuals, motion, icons, distinct Admin, responsive) | Redesign of Admin Web, payment Mini App and dynamic image after owner approval. | D1–D4, 6 |
| Q26, Q31, Q32, F15, F24 (manual review, notices, reasons, two-admin safety) | Both payment modes (§4.6): one-tap approve and reject, reject with reason, with mandatory financial safety (ambiguous or consumed SMS fail closed); receipt photo with three buttons and toman amounts; outcome on every copy; JPEG/PNG only for new receipts. | 1B, 3A, 3B — implemented |
| F18 and the payment page | Rial amount large, smaller toman equivalent below (§4.6); copy plain rial digits; no automatic-approval wording in manual mode. | 3D — implemented |
| Q49 (today's sales) | **No change** (§4.6): Stage 3C cancelled by the owner; existing bot and Admin statistics are kept. | — |
| Q07 (short, few messages) | #50A deletion after 60 min; in-place status message; temporary messages cleaned. | 4B |
| Q35, Q43 (wallet funding, buy button) | #51 shorter checkout, card-to-card first, one-tap wallet payment. | 4A |
| Q48, Q50, Q52, Q54 (Admin completeness, audit) | Every manageable item gets an Admin control (spec §6.2, §6.3). Stage 5 (merged 2026-11-02): backend, API and BFF for every row of `docs/ADMIN_CAPABILITY_MATRIX.md`; the screens are stage 6. | 5 (done), 6 |

## Quality roadmap P4 — installer, Caddy, Admin Back — 2026-10-14

Owner issues U01/U02/U03/U06 (`QUALITY_PERFORMANCE_PHASE_PLAN.md` §8 P4-E). P3 deferred by the
owner, not completed.

| Requirement | P4 coverage | Remaining |
| --- | --- | --- |
| I01 (first-install wizard: hidden token, owner ID, optional username, origins) | Same values and validators; Back/review/edit for every question; secrets never shown or logged; answers file and resume unchanged | Owner run on a real server |
| Q57/Q58 (install on an existing server; owner domains, HTTPS required) | Caddy site access repaired and verified as the Caddy account on install/update/repair; unrelated sites and Caddyfile mode preserved; both origins checked in Caddy's running configuration | Real DNS/TLS on the owner's server |
| Q47/Q48/Q53 (Admin Mini App, exact RBAC, security) | Back never targets a page with different permissions than the current one; endpoints untouched; Telegram BackButton follows the same rule | Real Telegram clients |
| Q02/Q04/F09 (Admin London Blue, Persian RTL, distinct Admin) | Back controls use existing tokens and RTL icons; unsaved-change dialogs in Persian | Real-device visual check |
| Q17/Q18/Q19 (PasarGuard only, one connection for new services (§6.4), Group/plan mapping editable in the panel) | Admin audit: connection create/edit from the Admin with a server secret slot per panel; Issue #78: same-panel address change (Operation A), new-panel switch with plan copy, legacy renewal stop and cutover delivery review (Operation B); Group refresh errors explained; setup path to profiles and plans; product versions re-selectable | Live panel test by the owner |
| Q13/Q45 (renewal, per-service auto-renew) | Per-service auto-renew state and admin pause/resume in the Admin (customer's choice still decides) | Real renewals on a test node |

## Phase 5-B3 — Advanced administration, BI, backups, content and settings — 2026-10-11

Branch `feat/phase5-b3-advanced-management`; evidence in `docs/PHASE5B3_CHECKPOINT.md`.

| Requirement | Delivered | Remaining boundary |
| --- | --- | --- |
| Q49 (owner dashboard: active users, net profit, today/month sales, top spenders; no pending/expiring lists) | `/business` from settled, immutable rows; Tehran days, Jalali months; active-customer definition; today/month **net profit** statements under the owner-approved policy; sales/profit chart; top spenders net of approved refunds | Verified locally and in CI; live data not exercised |
| F21 (cost per GB separate from price; real profit after discount and cost) | COGS from each order's immutable cost-per-GB snapshot for newly purchased bytes only (carried renewal bytes excluded), post-discount revenue, commissions, refunds, credit and top-up bonus expense, owner-entered monthly expenses with a per-month choice whether the per-GB cost is also deducted (spec §3.1); not-entered costs listed, never zero; daily profit report/export; automatic daily/weekly/monthly Telegram reports to owner-chosen admins from the same statement (spec §3.2, `test_scheduled_reports.py`) | VAT not modelled (owner assumption) |
| Q52 (reports, CSV/Excel, search, activity log) | 10 permission-scoped report families, filters, pagination, real CSV/XLSX, row cap, formula guard, audited `report_exports`; audit export | — |
| Q54/Q55 (records, backup interval, easy tested restore) | Versioned schedule/retention/receipt count, consistent snapshot ZIP with manifest, verified publication, retention after success, emergency backup, verify/drill/stage CLI; real isolated restore test | Production restore remains an operator procedure by design; real server backup not executed |
| Q50/Q56/Q64 (editable copy, images, banners, rules; global bot switch) | Typed versioned content (7 text slots, 2 banner slots), maintenance switch with bot middleware, charging pause, emergency CLI | Terms/privacy final wording is the owner's/legal; no generic website exists; final bot redesign Phase 6 |
| Q21/Q22 (channels, guides/client apps) | Web editors over the existing contracts with validation and confirmation; server-side membership checks unchanged | Import buttons with custom URL schemes still need the HTTPS redirect design |
| Q27 (bank catalog with icons) | Byte-validated icon registry, bank linking, attempt snapshot | Checkout icon display (Phase 6); actual licensed logos must be supplied by the owner |
| §1.1 semantic emoji | Web master/toggles/remove/reset over the existing registry; Telegram editor keeps ID capture | Client rendering is Telegram's |
| Q46 (campaigns), Q51, Q63 | Not implemented (owner policy) | Listed in the settings register; Q34 and F16 delivered in Phase 6 |

## Phase 5-B2B — Support, Communications & Final Integration — 2026-10-11

Branch `feat/phase5-b2b-communications`; evidence in `docs/archive/PHASE5B2B_CHECKPOINT.md`. Admin Web
screens over the existing Phase 4-B support, broadcast and notification backend.

| Requirement | Delivered | Remaining boundary |
| --- | --- | --- |
| Q44/Q61 (tickets with media, history, admin operations) | Admin Web inbox: real queues, exact search, full keyset history with events, reply, private image/PDF attachments, assign/priority/close/reopen | No live push; real Telegram delivery not exercised |
| Q45, F22 (configurable usage/expiry notices) | Threshold editor over the versioned `AlertConfiguration`; saved values drive `evaluate_alerts` (tested) | — |
| Q07/Q08 (concise, editable bot copy) | Notification Studio over the complete backend catalog with variable allow-lists, mandatory protection, restore default, stale-checked save | Premium/custom emoji editing stays B3/Phase 6 |
| Q46 broadcast part (all users / historical buyers) | Broadcast workspace: approved audiences with counts, text composer, confirmation, persisted progress (failed vs uncertain); copy/forward via bot | No other segmentation (not approved) |
| Q47/Q48/Q53/Q54/Q58/Q62 (RBAC, session, audit, security) | `support_tickets.read/manage`, `broadcasts.manage`, `notification_settings.read/manage`, `support.manage` enforced per endpoint; CSRF/Origin, explicit BFF allow-list, private no-store relays, idempotency, optimistic versions, audit via domain | Login throttling (release hardening) |
| Q49/Q52 | Not in B2B | Phase 5-B3 |

## Telegram Admin Quick Operations — 2026-10-11

Branch `feat/telegram-admin-quick-operations`; evidence in
`docs/archive/TELEGRAM_ADMIN_QUICK_OPS_CHECKPOINT.md`. Admin operations in the native bot reuse the
existing domain services; the Admin Web Mini App stays the full management interface (Q47).

| Requirement | Delivered in the Telegram quick panel | Remaining boundary |
| --- | --- | --- |
| Q47/Q48/Q53 (verified identity, granular RBAC, security) | `TelegramAdmin` principal re-resolved per action; exact permission + OWN/GLOBAL scope; private chats only; nonce-bound confirmation intents; dedicated `subscriptions.manual_free` | Web manual endpoint still `subscriptions.manage` (owner question Q-T1); real Telegram clients not exercised |
| Q12/Q19/Q20 (On Hold, plan/Group mapping, usage view) | Free services use the plan's exact mapped Profile/Group and start On Hold; service view shows trusted usage with observation time | No live poll from Telegram |
| Q15 (TestOffer resets with history) | View + reset one/all with reason (`test_offers.reset`) | — |
| Q26/Q31/Q32, F15/F24 (manual review, single decision, others see result) | Queue/detail, protected receipt, three separate permission-exact decisions, decide-once | Manual SMS evidence linking stays Web/deferred |
| Q35 (wallet) | Separate cash/promotional view; manual CASH credit only | No zeroing/debit/promotional grant in Telegram |
| Q07/Q08/F13 (short messages, edited screens, emoji fallback) | One edited screen per flow; existing emoji registry with fallbacks | — |
| Q42 (numeric ID only) | Lookup by numeric ID or Telegram-verified forward origin; usernames never resolve | — |
| Q54 (audit) | Every mutation goes through the audited domain service with a recorded reason/note | — |

## Current Phase 5-B2A status — 2026-10-10

Phase 5-B2A (Admin commerce & financial operations) on `feat/phase5-b2a-commerce-finance`;
completion adds owner decisions R1–R3 (reseller prices) and P1 (`orders.read`) with migration
head `0021_reseller_orders_read`; evidence in `docs/archive/PHASE5B2A_CHECKPOINT.md` §8.

| Requirement set | Phase 5-B2A evidence | Remaining boundary |
| --- | --- | --- |
| Q25/Q27/Q28, F18 (banks, destinations, parsers, uplift policy) | Admin screens over existing `payment_config`/`sms_config`; SHADOW-first parser rule; numbers write-only | Bank icon upload; live SMS phone |
| Q26/Q29/Q31/Q32, F15/F19/F24 (review, receipts, late claims, single decision) | Review queue/detail, private receipt relay, three distinct decisions, stale/concurrent handling | Manual evidence-linking UI; live Telegram notices unchanged |
| Q35/Q46 (wallet funding, discounts, promo) | Wallet grant/zero UI, discount codes, promotional grants, funding breakdown on orders | Campaigns/lotteries; wallet bonus tiers (Q34) absent |
| Q37, F23 (refunds) | Refund list/detail/review/payout/policy UI over existing API | Customer refund UX (Telegram) |
| F16 (payment/checkout acknowledgment) | Not implemented. Corrected classification: the initial 5 s disabled acknowledgment and the Admin-set successful visit/payment threshold belong to the payment-only Mini App checkout, not to refunds (earlier B2A text was wrong) | Deferred to the checkout phase: needs a persisted checkout-UX setting and a per-customer successful visit/payment count |
| Q38/F20 (referral) | Rate editor + history + commission records | — |
| Q41 (resellers) | R1–R3: Admin-designated reseller eligibility of existing customers; one reseller price per plan bound to its immutable version; single purchaser-based quote for purchase, renewal, gift purchase/renewal, renewal codes and auto-renew; frozen quote revision per order; no discount stacking (API + DB); «نمایندگان» Admin UI with preview | Live Telegram not exercised; reseller broadcast segmentation remains deferred |
| Q47/Q48/Q53 (RBAC, security) | Exact per-endpoint permissions, GLOBAL only, explicit BFF allow-list, CSRF; P1: independent `orders.read` (no implied payment-review/evidence access), `resellers.read`/`resellers.manage` | Login throttling (release hardening) |
| Q49/Q52 (dashboard, reports/exports) | Not in B2A | Phase 5-B3 |

## Current Phase 5-B1 status — 2026-10-10

Phase 5-B1 (Admin core operations) on `feat/phase5-b1-admin-core-operations`; migration head
`0020_admin_core_scope`; evidence in `docs/archive/PHASE5B1_CHECKPOINT.md`.

| Requirement set | Phase 5-B1 evidence | Remaining boundary |
| --- | --- | --- |
| Q47/Q48/Q50/Q53/Q54/Q58/Q60/Q62/Q64 (admin RBAC, object scope, audit) | GLOBAL/OWN permission scope, explicit customer assignment, escalation and owner protection, live revocation, audited management actions, single-use Admin login proofs | Login throttling (release hardening); Phase 5-B2/B3 screens |
| Plan/pricing/inventory/provider/TestOffer/manual-service admin operations | Admin Mini App screens over existing domains; toman→rial exact conversion; manual service with zero wallet effect | Order/payment/finance UIs and reporting are Phase 5-B2/B3; live provider/Telegram unverified |

## Current Phase 5-A status — 2026-10-10

Phase 5-A (secure Admin Telegram Mini App foundation) is implemented on
`feat/phase5-a-admin-foundation`; evidence in `docs/archive/PHASE5A_CHECKPOINT.md`. No migration.

| Requirement set | Phase 5-A evidence | Remaining boundary |
| --- | --- | --- |
| Q47/Q48/Q50/Q53/Q54/Q58/Q60/Q62/Q64 (admin ingress, RBAC, audit) | Admin Telegram initData exchange for existing active admins only, server-side session cookie, live RBAC, read-only paginated audit viewer, permission-aware shell, bot entry for current admins | Phase 5-B management screens; object-level (own-resource) scope primitive |

## Current Phase 4-B status — 2026-10-10

Phase 4-B is implemented and locally validated on
`feat/phase4-b-notifications-support-service-lifecycle` from main `ec49ecd`. Migration head is
`0018_notify_support_lifecycle`. Evidence: `docs/archive/PHASE4B_CHECKPOINT.md`.

| Requirement set | Phase 4-B evidence | Remaining boundary |
| --- | --- | --- |
| Q20/Q21 | Service link fetched live for the beneficiary only, one-tap copy, in-memory QR, confirmed link rotation via durable `revoke_sub` operation with credential read-back reconciliation, timeline, permanent deletion with refund-forfeit/gift warnings, retained tombstone and reconciling provider removal | Live-panel rotation test; OS client import buttons (custom schemes need an HTTPS redirect design) |
| Q31/Q32, F24 | Receipt-review, unresolved-credit, SMS health, fulfillment-delay and membership-error notices delivered to permitted admins; receipt evidence on demand | Approve/reject UI remains Phase 5 Admin Web |
| Q44/Q61 | Native tickets with categories, text/image/PDF private attachments, history, close/reopen, admin queues, assignment, priority, replies and audit | AI chat intentionally absent |
| Q45, F22 | Configurable 80/90 % and 24 h/6 h warnings delivered once per cycle with highest-only selection; exhaustion/expiry notices | Admin Web editor (backend config/API present) |
| Q46/Q38/F20 | Gift purchaser/recipient, refund and referral notices delivered | Gift renewal codes were removed (spec §6.6); `renewal_codes.py` keeps the settlement guard for earlier orders |
| Broadcast (§Telegram) | Durable text/copy/forward broadcasts, ALL/BUYERS semantics unchanged, preview, counts, progress | Reseller segmentation deferred |
| Q47/Q53/Q58/Q62 | `support_tickets.read/manage` permissions, server-side rechecks, optimistic ticket versions, unchanged public API allowlist | Live Telegram/provider validation not performed |

## Current Phase 4-A status — 2026-10-09

Phase 4-A is implemented and locally verified on
`feat/phase4-a-telegram-core-commerce`, continuing from checkpoint
`e03bd9295105317df43536d2c9c7100ca8d9ab7c`. It adds the native Persian customer bot and
payment-only Mini App transport while reusing Phase 2/3 domain services and invariants.

| Requirement set | Phase 4-A evidence | Remaining boundary |
| --- | --- | --- |
| Q03/Q04/Q07/Q08, F01/F03/F07/F10/F12/F13 | Native Persian aiogram runtime, first-only welcome, dynamic light London Blue dashboard, concise edited-message navigation, semantic emoji fallback/management | Real-client visual/polling validation and later polish |
| Q09–Q13/Q15/Q20/Q23/Q33/Q35/Q36/Q38/Q42–Q46, F06/F08/F11/F15/F17/F20/F22 | Catalog→plan→order, wallet-first payment handoff with fresh attempt after an expired window, explicit «بررسی وضعیت پرداخت», compact services, presentation label, state-aware renewal preview/auto-renew, stale TestOffer checks, verified-recipient new gift, wallet/referral/account/guides/support | Gift renewal link lifecycle, direct wallet-funding backend, Phase 4-B proactive notifications/tickets/config lifecycle |
| Q47/Q48/Q50/Q53/Q54/Q58/Q60/Q62/Q64 | Trusted Telegram ingress, current membership/ownership/permission checks, `bot_appearance.manage`, append-only appearance audit, bounded callbacks, payment initData/freshness/replay checks and order-scoped Secure HttpOnly session | Admin Web management remains Phase 5; production TLS/deployment not exercised |

Migration head is `0017_telegram_core_commerce` after `0016_paid_fulfillment`. PostgreSQL
upgrade/downgrade/model agreement and focused security/regression tests are recorded in
`docs/IMPLEMENTATION_STATUS.md` and `docs/archive/PHASE4A_CHECKPOINT.md`. This is not a production
release claim. Phase 4-B/5 and the coordinated F25 release gate remain incomplete.

The older row-level entries below are retained as historical source-to-spec snapshots; where
they say Telegram/customer UI is pending, this Phase 4-A section is the current status.

## Historical Phase 3-E.3 status — 2026-10-08

Phase 3-E.3A and E.3B are complete and merged (PR #16 and PR #17). Main at that snapshot was
`39497ede1bcfddc21bc3f80aea0897100efd3491` (current main `17a16d3` adds only the PR #18 status sync); E.3B post-merge CI run `37827474431`
succeeded. E.3B reuses the E.3A provider fulfillment pipeline for auto-renew and
gift purchase/renewal, preserving exact Group/Profile and beneficiary ownership,
reconciliation/idempotency/lifecycle/inventory rules. No new migration was added;
the migration head remains `0016_paid_fulfillment`. Evidence includes implementation
commit `25a8268c93931111cf6a917c04d9fc17de813299`, 2 focused E.3B tests plus 199
regression tests passed, branch CI `37822136028`, and PR #17 CI `37824870958`.

This updates phase evidence only; it does not mark unrelated Q/F requirements
complete. Production deployment remains NOT DONE. Telegram delivery, final Bot/Admin
UI, browser Admin sign-in, x-ui, and other deferred work were deferred at that checkpoint.
Historical status notes elsewhere in this register are
retained and should be read as historical where they predate this synchronization.

This is a **source-to-spec audit** of the user's 64 primary answers and 25 follow-up answers in the project discussion on 2026-09-30. This register is not a claim that any code exists. **All implementation statuses start as `Specified, not implemented`**. Agents must update `docs/IMPLEMENTATION_STATUS.md` separately with verified code/tests; do not falsify this audit.

The latest Phase 1 clarification supersedes the earlier independent-website decision: the bot owns customer interactions and creates orders; a payment-only Telegram Mini App displays the destination/amount, collects a receipt and shows status; management remains in a separate admin dashboard. The backend alone confirms settlement. No Telegram Stars implementation was requested. Platform rules still apply to Telegram digital-service sales.
The 2026-10-01 exit decisions further require Telegram Mini App-only administration;
see the approved decision map below. Later customer/business behavior remains PLANNED/DEFERRED.

Reference screenshots from the discussion: (a) example Telegram home image with three statistics, (b) example account/summary screen, (c)-(d) example timed card payment and receipt upload views. **Use as non-copy inspiration only**; the screenshots themselves have not been deposited into this repo.

## Original questionnaire — 64 decisions

| ID | Confirmed intent or corrected clarification | Canonical spec | Implementation status |
|---|---|---|---|
| Q01 | برند ربات و کانال FlexVPN؛ نام کاربری ربات @FlexVP_Bot. | `FLEXVPN_SPEC.md` | Specified, not implemented P5 Part 3: the commercial brand is now per installation (Admin Brand page, installer `brand_name`); the bot display name changes only through the owner-confirmed Telegram profile sync — the @username is BotFather-only. Issue #93 (spec §1.6): the internal project name is never shown or saved as a brand; neutral «فروشگاه» without a brand; bot Telegram guard. Tested locally (`test_p5_part3_branding.py`, `test_issue93_*.py`, `test_p5_part3_brand_audit.py`). |
| Q02 | تم رابط روشن؛ پالت دقیق در پاسخ‌های تکمیلی London Blue شده است. | `FLEXVPN_SPEC.md` | In progress — Admin: Flex OS light London Blue tokens implemented and browser-emulated (`docs/archive/PHASE5_FLEX_OS_CHECKPOINT.md`); customer bot/Mini App polish Phase 6. **Superseded as design basis 2026-11-01 (spec §1.2); redesign planned.** |
| Q03 | طرح اولیه hybrid؛ بعداً روشن شد بخش‌های عادی در پیام‌های بومی تلگرام هستند و وب کاربر فقط مینی‌اپ پرداخت برای سفارش ساخته‌شده در ربات است (اصلاح پیش از فاز ۱). | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q04 | زبان فارسی و چینش راست‌به‌چپ. | `FLEXVPN_SPEC.md` | In progress — P2 shared Persian RTL screen layout (RLM-anchored lines, isolated dates, escaped values) implemented and tested locally; real-device check pending |
| Q05 | جلوه‌های بصری پیشرفته، بدون شلوغی. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q06 | عکس پروفایل را مالک قرار می‌دهد؛ تیم توسعه آیکون‌های هماهنگ و اختصاصی بسازد. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q07 | پیام‌ها کوتاه و کم‌تعداد؛ ویرایش پیام‌های قبلی در صورت امکان و برگشت واضح. | `FLEXVPN_SPEC.md` | In progress — P2: one live screen per chat (in-place edits, photo screens replaced and retired, old keyboards disarmed), neutral Back/Home; tested locally P5 Part 3: routine messages are removed durably after delivery (`chat_retention.py`; replaced screens, processed inputs, service-deleted/ready notices, QR, input errors) while evidence/money/support/warnings stay; tested locally (`test_p5_part3_chat.py`); real-device check pending. |
| Q08 | الهام از متن و تجربه نمونه ضمیمه بدون کپی؛ رنگ‌های مجاز دکمه تلگرام و ایموجی پرمیوم قابل تنظیم. | `FLEXVPN_SPEC.md` | In progress — P2: official button styles across the bot, Admin-mappable Premium emoji on messages and buttons with Unicode fallback, optional Rich Messages; tested locally, owner visual acceptance pending |
| Q09 | پلن ترکیبی مدت+حجم و تمامی پارامترها قابل تعیین توسط مدیریت. | `FLEXVPN_SPEC.md` | In progress — backend category/product/version and selectable catalog verified; admin UI/Telegram pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-B P5 Part 3: new versions sell GiB (`traffic_unit_bytes` snapshot, migration 0027), products need an explicit activation with per-row readiness reasons (`test_p5_part3_{quota,commerce}.py`). |
| Q10 | تعرفه قدیمی مبنا نیست؛ قیمت همه بسته‌ها از پنل وب قابل تغییر. | `FLEXVPN_SPEC.md` | In progress — backend category/product/version and selectable catalog verified; admin UI/Telegram pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-B |
| Q11 | دسته/کلاس جدید مانند اقتصادی و ویژه قابل افزودن توسط مدیر. | `FLEXVPN_SPEC.md` | In progress — backend category/product/version and selectable catalog verified; admin UI/Telegram pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-B |
| Q12 | اعتبار سرویس تازه On Hold تا اولین اتصال معتبر. | `FLEXVPN_SPEC.md` | In progress — on_hold timestamps and trusted actual-VPN-use domain handoff verified; provider detection pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-C |
| Q13 | تمدید فقط از بسته‌های اصلی؛ زمان پلن جدید جایگزین، حجم مصرف‌نشده افزوده شود. | `FLEXVPN_SPEC.md` | In progress — immutable regular-version renewal intent, byte carryover/duration reset verified; live mutation and edge cases pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-C P5 Part 3: mixed legacy-decimal → GiB renewal carries the exact unused bytes (`test_p5_part3_quota.py`). |
| Q14 | هیچ محدودیت تعداد دستگاه اعمال نشود. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q15 | یک دریافت برای هر پلن تست مجزا به‌ازای هر کاربر تأییدشده؛ پلن‌های نامحدود، ریست مدیریتی با حفظ سوابق. | `FLEXVPN_SPEC.md` §2 | In progress — generic policy/grant snapshots and concurrency-safe allowance verified; E.1 TestOffer/ProvisioningProfile/TestGrant and per-offer audited reset implemented; VPN delivery deferred to E.2; `docs/IMPLEMENTATION_STATUS.md` Phase 2-C |
| Q16 | کشورها معمولاً همه در یک لینک Subscription قرار می‌گیرند. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q17 | فعلاً فقط PasarGuard؛ طراحی قابل اتصال x-ui در آینده. | `FLEXVPN_SPEC.md` | In progress — existing provider boundary/configuration foundation reused; E.1 exact v5.4.1 read adapter implemented; mutations pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-C; X-UI (Issue #101): stage A adapter and lab-verified contract; stage B integration (two panels selling at once, inbound destinations, renewal, links, per-product tests) in `docs/XUI_CONTRACT.md`, `backend/tests/test_xui_integration.py`; real-panel stage B lab and owner validation pending |
| Q18 | فقط یک PasarGuard مستر در نسخه اول. | `FLEXVPN_SPEC.md` | In progress — amended by spec §6.4 (Issue #78 R9): one connection takes new services (`uq_pasarguard_new_services`), earlier ones stay legacy without renewal, one enabled connection per server secret slot; integration pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-C |
| Q19 | نقشه گروه‌ها/نودها/پلن‌ها در پنل مدیریت قابل ویرایش. | `FLEXVPN_SPEC.md` | In progress — authenticated group/product-version mapping management verified; nodes/templates/admin UI pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-C |
| Q20 | مشاهده مصرف، تغییرنام، بازنشانی امن لینک در صورت پشتیبانی؛ عدم امکان توقف کاربر. | `FLEXVPN_SPEC.md` | Implemented — usage, `revoke_sub` link rotation (live panel test pending) and automatic names (plan/TestOffer name, `test_p5_part3_labels.py`). Customer renaming removed by owner decision 2026-11-30 (spec §6.6); names chosen earlier stay. |
| Q21 | تحویل QR گرافیکی، لینک اشتراک و دکمه ایمپورت یک یا دو برنامه مناسب سیستم‌عامل. | `FLEXVPN_SPEC.md` | In progress — live link, copy and in-memory QR verified locally (Phase 4-B); OS import buttons pending HTTPS redirect design |
| Q22 | برنامه‌های پیش‌فرض و افزونه‌های کلاینت سفارشی برای هر دستگاه از مدیریت قابل تغییر. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q23 | اصلاح پیش از فاز ۱: ربات سفارش می‌سازد، مینی‌اپ فقط پرداخت را نمایش می‌دهد و نتیجه از بک‌اند به ربات بازمی‌گردد؛ سازگاری با قواعد پلتفرم پیش از فعال‌سازی بررسی شود. | `FLEXVPN_SPEC.md` | In progress — Phase 3-C backend payment confirmation and fulfillment intent verified; Telegram handoff/payment UI deferred |
| Q24 | گوشی دریافت‌کننده SMS اندروید است. | `FLEXVPN_SPEC.md` | In progress — Android SMS Gateway v1.77.0 source contract and secure backend ingress verified; physical phone integration deferred 2026-10-21 (branch, pending review): connectivity inferred server-side from authenticated contact only (70/115 s, configurable), one editable Telegram message per outage episode, Ping jobs removed (`test_sms_connectivity.py`, `docs/archive/SMS_CONNECTIVITY_AND_PING_COST_20261021.md`); physical phone still unverified. |
| Q25 | امکان چند کارت و مقصد واریز. | `FLEXVPN_SPEC.md` | In progress — multiple destinations plus device/SIM/account aliases verified; Admin UI implemented in Phase 5-B2A (live SMS phone unverified) P5 Part 3: new destinations validated by kind (card Luhn, IBAN mod-97, account not a mobile number); legacy ones flagged only (`test_p5_part3_bank_destinations.py`). 2026-10-20 (branch, pending review): every SMS mapping listed with masked card last-4/archived/ambiguous flags and toggled by ID with stale-state 409, no account re-entry (`test_sms_mappings_admin.py`). 2026-10-21 (branch, pending review): SMS-ready cards quoted first with a last-resort manual card (#42, `test_sms_ready_checkout.py`); archived-card restore independent of mappings with stale 409 (#43, `test_destination_restore.py`). |
| Q26 | پرداخت مبهم/پرریسک به بررسی انسانی ارسال شود. | `FLEXVPN_SPEC.md` | In progress — durable reason-coded review, one-admin decisions and conservative matching verified; Admin review UI implemented in Phase 5-B2A 2026-10-20 (branch, pending review): bank minute as interval, candidates bounded to overlapping windows plus engaged prior holders (24 h), blanket history counts removed; coded honest decisions (`test_payment_ownership.py`, `test_payment_decisions.py`, benchmark `docs/payment-auto-approval-benchmark/`). |
| Q27 | مدیر تمام بانک‌های ایران را با آیکون و تنظیمات قابل تغییر داشته باشد؛ واریز فقط از SMS، بدون بانک API. | `FLEXVPN_SPEC.md` | In progress — bank/destination configuration and SMS-only verification backend implemented; accurate catalog assets and Admin UI deferred |
| Q28 | پارسر بانک تجارت و دیگر بانک‌ها: فقط واریز؛ برداشت، خرید، رمز پویا و موجودی اعتبار نباشند؛ اطلاعات واقعی در ریپو نیاید. | `FLEXVPN_SPEC.md` | In progress — verified Mellat/Tejarat CREDIT v1, normalization/Jalali/UTC and conservative noncredit rejection; additional bank formats deferred |
| Q29 | مبلغ رزروشده باید هنگام سفارش هم‌زمان و در پنجره تطبیق یکتا باشد و ازدحام تاب بیاورد. | `FLEXVPN_SPEC.md` | In progress — unique exact reservations, bounded timely-receipt grace and conservative historical reuse matching verified; UI deferred 2026-10-20 (branch, pending review): exclusive ownership exactly [created_at, deadline) released in the quote path, fresh-first randomized non-sequential quotes, exhaustion alert (`test_payment_ownership.py`). |
| Q30 | اختلاف قیمت بسیار اندک و فقط رو به بالا، مقدار افزایش و سقف قابل مدیریت. | `FLEXVPN_SPEC.md` | In progress — typed upward-only policy and separately posted matching uplift verified; Admin UI deferred 2026-10-20 (branch, pending review): 1,500-toman hard ceiling (API, Admin Web, insert-only DB trigger), defaults +1/+1/1,500, never clamped (`test_payment_ownership.py`, `test_payments.py`, admin-web tests). |
| Q31 | موارد اختلاف/ابهام با اعلان و رسید به مدیر، تأیید/رد و علت نمایان به خریدار. | `FLEXVPN_SPEC.md` | In progress — review evidence/reasons, accept/cash-credit/reject and notification intents verified; Telegram delivery/customer reason UI deferred 2026-10-20 (branch, pending review): shared Persian reason labels (Web = Telegram, sync test), recorded-vs-current facts in review detail, reused-receipt exclusion with written reason (`test_payment_decisions.py`). 2026-10-21 (branch, pending review): only exact-amount same-card credits are review evidence; other credits are listed under «واریزهای بدون سفارش همخوان» and reconciled once into a verified customer's CASH wallet (`test_deposit_attribution.py`, `test_payment_sms_reliability_migration.py`). |
| Q32 | بعد از ۱۵ دقیقه عدم تأیید رسید، فوراً مدیران مطلع شوند؛ حالت دستی بدون انتظار SMS؛ کار سایر مدیران به‌روزرسانی و قفل شود. | `FLEXVPN_SPEC.md` | In progress — deadline alert, immediate manual mode, health failover and multi-admin finalization verified; Telegram notification editing/UI deferred 2026-10-20 (branch, pending review): notice Approve/Reject open the guarded wizard per admin permission, sent copies disarmed best-effort after a decision (`test_review_notice_actions.py`). 2026-10-21 (branch, pending review): telemetry never creates reviews or blocks AUTO (#40, `test_sms_eligibility.py`); a receipt on a card without an SMS route is reviewed at once (`NO_SMS_ROUTE`). |
| Q33 | انتقال کیف پول با شناسه عددی تلگرام؛ نمایش و کپی آسان شناسه خود کاربر. | `FLEXVPN_SPEC.md` | Closed by owner decision 2026-11-30 (spec §6.6): customer transfers removed; earlier transfers stay in history and remain reversible by an admin (`test_phase6_wallet.py`); the numeric ID stays copyable on the account screen. |
| Q34 | شارژ مبلغ دلخواه با پاداش درصدی پلکانی قابل تنظیم. | `FLEXVPN_SPEC.md` | Implemented (Phase 6, local) — top-up through the exact-amount pipeline; tiered bonus off by default; live payment pending owner |
| Q35 | پرداخت ترکیبی کیف پول و باقی‌مانده قابل پرداخت با رقم یکتا. | `FLEXVPN_SPEC.md` | In progress — frozen cash/promotional funding consumed atomically with exact bank remainder settlement; customer UI deferred |
| Q36 | نمای حساب شامل سرویس‌ها، مبلغ خریدها، تراکنش‌ها و زیرمجموعه‌ها با ارائه خلوت. | `FLEXVPN_SPEC.md` | Implemented (Phase 6, local) — account summary and paged wallet history |
| Q37 | بازپرداخت فقط با دلیل موجه و بازبینی؛ مبلغ دقیق و هشدار، تأخیر ۵ثانیه، تعداد دفعات نمایش هشدار قابل تنظیم؛ طرح پرداخت مستقل از نمونه. | `FLEXVPN_SPEC.md` | In progress — D.2 backend refund foundation; exact validation in PHASE3D2.md; final Telegram/Admin UI and live provider deferred |
| Q38 | کمیسیون مستقیم قابل تنظیم برای همه خریدها و تمدیدهای معرفی‌شدگان. | `FLEXVPN_SPEC.md` | In progress — D.1 settlement commission and D.2 refund recovery/correction backend; final Telegram UI deferred |
| Q39 | پاداش اضافیِ جدا از برنامه کمیسیون درصدی لازم نیست؛ پاسخ ۲۰ تکمیلی مبنا است. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q40 | محدودیت الزام معرف برای کارت‌به‌کارت حذف شود. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q41 | سقف معرفی و ساختار چندسطحی لازم نیست؛ نماینده/عمده‌فروش منتخب با قیمت ویژه بله. | `FLEXVPN_SPEC.md` | In progress — Phase 5-B2A completion: reseller eligibility, per-version reseller prices, purchaser-based quotes on all order routes, no discount stacking, Admin UI (`test_resellers.py`); live Telegram unverified |
| Q42 | فقط شناسه عددی تلگرام و نام کاربری احتمالی؛ شماره تلفن لازم نیست. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q43 | دکمه خرید سرویس جدا در بالا، دکمه‌های دیگر با رنگ کارکردی و ایموجی مناسب در صورت پشتیبانی. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q44 | پشتیبانی تیکتی و پیام مستقیم، شامل عکس، فایل و رسانه. | `FLEXVPN_SPEC.md` | Verified locally (Phase 4-B bot; Phase 5-B2B Admin Web inbox) — native tickets with private image/PDF attachments, history, close/reopen and admin operations; `docs/archive/PHASE4B_CHECKPOINT.md`, `docs/archive/PHASE5B2B_CHECKPOINT.md` |
| Q45 | آستانه اعلان حجم و انقضا کاملاً قابل تنظیم در پنل. | `FLEXVPN_SPEC.md` | Verified locally — typed configurable thresholds, Phase 4-B Telegram delivery and Phase 5-B2B Admin Web editor (persistence and effect tested); live Telegram not exercised |
| Q46 | کد تخفیف، هدیه، جشنواره، قرعه‌کشی و لغو توسط مدیر. | `FLEXVPN_SPEC.md` | In progress — D.1 discounts and gift purchase implemented; gift renewal codes removed by owner decision 2026-11-30 (spec §6.6; earlier code orders still settle, `test_renewal_codes.py`); campaigns and lotteries not built |
| Q47 | مدیریت فقط در مینی‌اپ تلگرام با اعتبارسنجی initData در سرور؛ شناسه عددی مجوز است، نه احراز هویت؛ بدون نام کاربری/رمز عبور. | `FLEXVPN_SPEC.md` §6 | In progress — separate admin session API foundation; Telegram initData verifier and management UI deferred; `docs/IMPLEMENTATION_STATUS.md` Phase 2-A.2 |
| Q48 | مجوزهای ریزدانه نمایش/عملیات برای هر مدیر قابل مدیریت مالک. | `FLEXVPN_SPEC.md` | In progress — authenticated principal, existing owner/granular RBAC, live grant revocation; editor/UI pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-A.2 |
| Q49 | داشبورد اول مدیر: کاربر فعال، سود خالص، فروش امروز/ماه و پرفروش‌ترین مشتریان به ترتیب؛ نه سفارش معلق/انقضا. | `FLEXVPN_SPEC.md` | Implemented — Phase 5-B3 `/business` with owner-approved net profit (`docs/PHASE5B3_CHECKPOINT.md` §3–§4) |
| Q50 | ویرایش محصولات، متن، عکس، دکمه، بنر، پلن، قیمت و قوانین بدون تغییر کد. | `FLEXVPN_SPEC.md` | In progress — authenticated catalog/pricing management API verified; other editable content/rules and UI pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-B P5 Part 3: `{{brand}}` placeholder; product state control on each catalog row. |
| Q51 | پیام انبوه بخش‌بندی‌شده برای خریداران، غیرخریداران و نمایندگان. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q52 | گزارش و خروجی CSV/Excel با جست‌وجو و ثبت فعالیت‌ها. | `FLEXVPN_SPEC.md` | In progress — session actions use append-only audit; viewer/search/exports pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-A.2 |
| Q53 | استانداردهای ضروری امنیت و تضمین‌های غیرقابل‌تنظیم احراز هویت/مجوز/حسابداری لازم‌اند. | `FLEXVPN_SPEC.md` §7 | In progress — sessions/CSRF, DB ledger guards, idempotency, outbox fencing and private storage verified; external ingress/release gates deferred; `docs/archive/PHASE2_EXIT_AUDIT.md` |
| Q54 | سوابق در دیتابیس نگهداری شوند با محدودیت‌های قانونی حریم خصوصی و بکاپ. | `FLEXVPN_SPEC.md` | In progress — immutable audit, terms/usage, posted ledger and retained reliability records verified; wider retention/backup deferred; `docs/archive/PHASE2_EXIT_AUDIT.md` |
| Q55 | فواصل چندساعته بکاپ قابل تغییر و ریستور آسان و تست‌شده. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q56 | قوانین، حریم خصوصی، بازپرداخت و متن‌های فروش از پنل قابل تغییر. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q57 | روی یکی از سرورهای موجود نصب شود و به پنل VPN از راه API وصل شود. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q58 | دامنه اختصاصی را مالک تأمین می‌کند؛ HTTPS الزامی. | `FLEXVPN_SPEC.md` | In progress — HTTPS-only admin origin validation and Secure cookies; deployed TLS pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-A.2 |
| Q59 | بیش از حدود ۱۵۰۰ کاربر محتمل است، اما رشد و موج تبلیغاتی نامعلوم. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q60 | فقط تست‌های ضروری برای صحت و انتشار، نه نمونه‌های نمایشی اضافی. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q61 | چت‌بات هوش مصنوعی پشتیبانی لازم نیست. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q62 | API محصول عمومی برای دیگران لازم نیست؛ API داخلی سرویس‌ها و PasarGuard بله. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q63 | تشخیص الگوهای غیرعادی سفارش و سوءاستفاده از تخفیف؛ سامانه تشخیص پیچیده خارج از این محدوده نباشد. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| Q64 | معماری افزونه‌ای/ماژولار برای توسعه آینده. | `FLEXVPN_SPEC.md` | In progress — session/verified-ingress handoff reuses identity/access/audit; wider modules pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-A.2 |

## Follow-up questionnaire — 25 decisions

| ID | Confirmed intent | Canonical spec | Implementation status |
|---|---|---|---|
| F01 | رنگ London Blue؛ پالت مورد تأیید. | `FLEXVPN_SPEC.md` | In progress — Admin palette implemented (Flex OS TASK 1, browser-emulated); not deployed. **Superseded as design basis 2026-11-01 (spec §1.2).** |
| F02 | سبک Glassmorphism روشن. | `FLEXVPN_SPEC.md` | In progress — Admin: restrained glass bars + pearl surfaces (Flex OS TASK 1); real-device performance unverified. **Superseded as design basis 2026-11-01 (spec §1.2).** |
| F03 | خوشامدگویی فقط نخستین شروع ربات؛ دفعات بعد داشبورد. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| F04 | انیمیشن‌های پیشرفته اما سریع و قابل کاهش برای دستگاه کند. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| F05 | آیکون ترکیبی اختصاصی/خطی. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| F06 | گزینه پایین صفحه انتخاب شده؛ چون وب مشتری فقط پرداخت است، اقدام چسبنده پایین به‌جای ناوبری مینی‌اپ بی‌ربط. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| F07 | لحن کوتاه و نیمه‌رسمی/نیمه‌صمیمی. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| F08 | فروشگاه مبتنی بر دسته‌بندی سپس پلن. | `FLEXVPN_SPEC.md` | In progress — backend category/product/version and selectable catalog verified; admin UI/Telegram pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-B |
| F09 | پنل مدیریت ظاهری مجزا، مرتبط با برند. | `FLEXVPN_SPEC.md` | In progress — Flex OS branded Admin shell, workspaces, Mission Control, Spotlight, Flex 360 (TASK 1, browser-emulated); TASK 2 communications pending |
| F10 | فقط یک کارت تصویری ساده حجم و زمان با دکمه برگشت در بخش سرویس‌ها. | `FLEXVPN_SPEC.md` | Superseded by the owner's P5-U08 decision (2026-10-15): the per-service image card is removed (P5 Part 2); service detail is text only with traffic, validity and last verified update; Home keeps the only graphic. Tested locally (`test_p5_bot_services.py`) |
| F11 | تنها وب مشتری، پرداخت است؛ تم انتخابی برای کاربر نداریم؛ هویت ثابت. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| F12 | تصویر در چت فقط ضروری. | `FLEXVPN_SPEC.md` | In progress — P2/P5: dashboard image only on Home; other images only Admin banners and QR (per-service card removed in P5 Part 2); tested locally |
| F13 | ایموجی‌های پیش‌فرض توسط توسعه‌دهنده انتخاب و از مدیریت قابل تغییر؛ منطبق با API/کلاینت و fallback. | `FLEXVPN_SPEC.md` | In progress — P2: 42 semantic keys (17 new, migration 0025) used on all native screens, Premium where mapped, Unicode fallback and automatic retry when Telegram rejects custom emoji; tested locally |
| F14 | ریسپانسیو کامل موبایل و دسکتاپ. | `FLEXVPN_SPEC.md` | Specified, not implemented |
| F15 | ارسال رسید پرداخت اجباری. | `FLEXVPN_SPEC.md` | In progress — receipt mandatory for bank acceptance, timely receipt mandatory for AUTO, private retained multiple receipts verified; UI deferred 2026-10-20: reused receipt bytes give `409 receipt_already_used`, never a raw 500 or AUTO (`test_payment_decisions.py`). |
| F16 | شمار دفعات نمایش هشدار/انتظار پنج‌ثانیه‌ای از پنل مدیر قابل تنظیم. | `FLEXVPN_SPEC.md` | Implemented (Phase 6, local) — server-timed 5 s acknowledgement until 2 successful payments, both Admin-set; not a refund rule |
| F17 | ظاهر صفحه پرداخت روشن و هماهنگ با لندن بلو، ولی متفاوت از تصویر نمونه. | `FLEXVPN_SPEC.md` | Specified, not implemented. **Superseded 2026-11-01 (spec §1.2): new identity after owner approval; amounts in rial (§4.5).** |
| F18 | گام افزایش مبلغ و سقف افزایشی توسط مدیر قابل تنظیم؛ رزرو دقیق اتمیک. | `FLEXVPN_SPEC.md` | In progress — Phase 3-B typed/versioned toman policy, integer-rial conversion and atomic exact reservations verified; Admin UI deferred |
| F19 | بعد از انقضا مسیر جداگانه رسید دیرهنگام و بررسی دستی؛ SMS دیرهنگام تسویه خودکار نکند؛ شواهد حفظ شوند. | `FLEXVPN_SPEC.md` §4 | In progress — §4.1 timely-receipt SMS grace exception, manual-only one-hour late claim, retained evidence and immediate new purchase verified; a timely receipt past the deadline reports pending review, never expired/late (audit A2); UI deferred 2026-10-20: post-deadline transfers manual only; SMS grace measured from SMS arrival for in-window transfers (`test_sms_settlement.py`). |
| F20 | کمیسیون مستقیم برای تمام خریدها و تمدیدها. | `FLEXVPN_SPEC.md` | In progress — D.1 settlement commission and D.2 refund recovery/correction backend; final Telegram UI deferred |
| F21 | مدیر هزینه تمام‌شده هر گیگ را جدا از قیمت فروش وارد کند؛ سود واقعی پس از تخفیف و هزینه گزارش شود. | `FLEXVPN_SPEC.md` | Implemented — immutable cost-per-GB snapshot drives new-traffic COGS in the owner-approved net-profit statement (Phase 5-B3) |
| F22 | تمدید، زمان جدید را بدون جمع روزهای قبلی تنظیم کند؛ حجم باقیمانده جمع شود. | `FLEXVPN_SPEC.md` | In progress — domain regression 12+50 GB=62 GB and new expiry=effective time+30 days verified; provider-backed renewal pending; `docs/IMPLEMENTATION_STATUS.md` Phase 2-C |
| F23 | درخواست بازپرداخت با کارت مبدأ ادعایی و دلیل؛ شروط زمان/مصرف تنظیمی و بررسی دستی. | `FLEXVPN_SPEC.md` | In progress — D.2 backend refund foundation; exact validation in PHASE3D2.md; final Telegram/Admin UI and live provider deferred |
| F24 | سایر مدیران وضعیت بررسی‌شده ببینند و دکمه‌های تأیید/رد حذف یا غیرفعال و اعتبارسنجی سرور اجرا شود. | `FLEXVPN_SPEC.md` | In progress — immutable final review and stale-action prevention verified; cross-admin Telegram/UI refresh deferred |
| F25 | تحویل انتشار عمومی یکجای همه امکانات، با توسعه داخلی مرحله‌ای و تست. | `FLEXVPN_SPEC.md` | Specified, not implemented |

## Cross-cutting delivery gates
- [ ] Current Telegram Bot API limitations checked for colored/emoji buttons and direct client import deep links. (P2: button styles, icons and Rich Messages checked against aiogram 3.31's Bot API 10.3 schema; core.telegram.org and real clients still to confirm; import deep links open.)
- [ ] PasarGuard actual API documentation reviewed; On Hold and subscription lifecycle confirmed using an authorized test account before production deployment.
- [ ] Test bank SMS credit, withdrawal, purchase, OTP, late arrival, repeated alerts, malformed sender and wrong account using **synthetic redacted fixtures**.
- [ ] Test price uniqueness under concurrent orders and card rotation, explicit 15-minute active window and delayed credit collision handling.
- [ ] Test reviewer locking and idempotent acceptance even when two admins click at the same instant.
- [ ] Validate annual/daily/volume net-profit recognition policy rather than equating gross receipts with net profits.
- [ ] Test device-specific imports and Telegram-native RTL UI on mobile/desktop; avoid general-purpose buyer Mini App.
- [ ] Test service renewal with unused traffic rollover but no day accumulation, and test On Hold first connection.
- [ ] Test wallets, refunds, direct referral payout on repeat purchases/renewals, reseller restrictions and promotional bonus.
- [ ] Test scheduled restorable ZIP backups, configurable recent receipt count/retention, emergency pre-restore backup, integrity/compatibility checks and isolated restore; application ZIP password/encryption is not required.
- [ ] Test accessibility and lighter motion/fallback for weak phones and clients without special emoji support.
- [ ] Do not release to end users until all agreed functions are integrated and verified.

## Explicit exclusions and unresolved external dependencies
- Exclude Telegram Stars development. The requested payment Mini App handoff supersedes independent-storefront scope; platform compatibility is still required before live checkout.
- Exclude the user-facing general Mini App, unlimited custom themes, device restriction, pause control, multilevel referrals, general AI customer support, arbitrary public product APIs and mandatory referral for card payment.
- Production bank details, real SMS raw data, bot token, hosting secrets and PasarGuard API credentials are **not** part of these files.
- Real provider API schema, bank origin-card verification and final approved domains still require evidence at integration time; never guess.

## Added installation requirements (Phase 1 clarification)
- I01: First-install wizard collects hidden bot token, owner numeric ID, optional username and payment/admin HTTPS origins.
- I02: Automatically create private bot configuration, owner admin and highest-permission role without source edits; repeat safely and prevent ownership reassignment.
- I03: Product/rule configuration belongs to the full admin dashboard; Telegram consumes it.
- I04: Payment Mini App exposes no service, traffic, expiry, subscription, wallet, account or VPN configuration views.
- These additions do not mark any Q/F requirement implemented; see IMPLEMENTATION_STATUS.md for evidence.

## Approved exit decision map — 2026-10-01

Canonical details live in the referenced spec sections, not duplicated here. All business/UI
acceptance below is **PLANNED/DEFERRED**; Phase 2 evidence covers only the named primitives.

| Decision | Existing requirement linkage | Canonical spec | Status / remaining acceptance |
| --- | --- | --- | --- |
| Native customer bot; payment-only customer Mini App | Q03/Q23/Q36, F06/F11, I04 | §1/§4 | PLANNED/DEFERRED — functional bot/payment handoff |
| Destination and amount copying | Q23/Q37, F15/F17 | §4 | PLANNED/DEFERRED — clean values, mobile targets, unobtrusive feedback |
| Configurable payment window, late evidence and multiple receipts | Q26/Q29/Q31/Q32, F15/F18/F19 | §4/§8.2 | PLANNED/DEFERRED — timely-receipt grace plus manual-only late claims; evidence retention (§4.1) |
| Cash/bonus/combined funding and bank remainder | Q33–Q35, F18 | §3 | In progress — Phase 3-A cash/bonus/combined funding and source-separated holds verified; Phase 3-C exact uplift and settlement verified; transfers and bonus grants deferred |
| Per-service auto-renew, OR trigger and explicit top-up follow-up | Q13/Q45/Q50 | §2/§13 | D.4 backend in progress — desired preference preserved, wallet-only funding, cycle-bound recovery; final UI/provider deferred |
| Compact renewal preview | Q13, F22 | §2 | Phase 4-A — state-aware bot preview (active/On Hold/expired/disabled) mirrors the E.3 renewal planner; fulfillment remains E.3 |
| Personal label, deletion tombstone and customer timeline | Q20/Q54, F10 | §1 | PLANNED/DEFERRED — no provider rename; secret/internal history filtering and retained deletion metadata |
| Verified-recipient gift purchase | Q46 | §2 | Implemented — exact recipient/confirmation, ownership and funding; gift renewal removed (spec §6.6) |
| Real-money referral base and refund treatment | Q38/Q39, F20 | §3 | D.1 commission base excludes bonus/discount/uplift; D.2 conservative recovery and explicit unrecovered cost, never debt |
| Full refund with BOTH eligibility conditions | Q37, F23 | §5/§8.3 | D.2 backend — BOTH 24h from settlement / 200 MB, disabled-by-default toggle, manual claimed-card check, automatic wallet restoration, manual bank/mixed payout; UI/live provider deferred |
| Each TestOffer once per verified customer by default | Q15/Q42 | §2.1 | E.1 backend implemented — unlimited generic offers/profiles, audited per-offer or all-offer resets retain history; actual VPN delivery deferred to E.2; Phase 2 lifetime allowance remains separate historical evidence |
| Telegram Mini App-only admin and authorized membership | Q47/Q48/Q53, I01/I02 | §6 | PLANNED/DEFERRED — internal session/RBAC boundary exists; initData verification/admin editor/menu/UI do not |
| Global bot switch with retained admin/infrastructure access | Q50/Q56/Q64 | §6 | PLANNED/DEFERRED — editable maintenance response and auto-renew pause |
| Typed/versioned business settings; fixed integrity invariants | Q50/Q55/Q56 | §6 | PLANNED/DEFERRED — broader configuration; Phase 2 catalog/policy snapshots and integrity guards exist |
| ZIP backup and safe restore | Q54/Q55 | §6/§8.4 | PLANNED/DEFERRED — configurable interval/retention/recent images, optional dedicated bot, emergency backup/preflight; no ZIP encryption requirement |
| Verified installed PasarGuard contract | Q17–Q19/Q57/Q62 | §8.4 | PLANNED/DEFERRED — adapter boundary exists; installed version/OpenAPI/source inspection and authorized tests remain |

No new product decision here is marked implemented. See [PHASE2_EXIT_AUDIT.md](archive/PHASE2_EXIT_AUDIT.md)
for the integrated foundation audit and [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md)
for historical phase evidence.

## Phase 2-B backend evidence

`catalog.py`, `catalog_api.py`, the three catalog models and migration
`0004_catalog_pricing` implement the backend part of Q09–Q11, Q50, F08 and F21.
`test_catalog.py` and `test_catalog_migration.py` verify immutable historical rial/byte
terms, authoritative availability, concurrent publication, retention, RBAC, audit and
transaction rollback. Catalog/pricing operations extend the existing Q48/Q52/Q53/Q54
and Q62/Q64 foundations; those complete requirements remain In progress. Admin UI,
Telegram selection and profit reporting remain pending. Provider mapping and subscription
foundations now have the Phase 2-C evidence below.
See `docs/IMPLEMENTATION_STATUS.md` Phase 2-B for executed validation and deferred scope.

## Phase 2-C backend evidence

`provider_config.py`, `subscriptions.py`, `subscription_api.py`, the eleven new models
and migration `0005_subscriptions_provider` implement backend parts of **Q12/Q13/Q15,
Q17–Q20 and F22**, extending the existing **Q48/Q50/Q52–Q54 and Q62/Q64** foundations.
`test_subscriptions.py` and `test_subscription_migration.py` verify immutable entitlement/
usage/operation/grant history, trusted first-use handoff, carryover with duration reset,
concurrent trials/renewal intents, provider availability/master uniqueness, existing
session/RBAC/audit, transaction rollback and seeded catalog-retaining migration.
The existing session route-security test now covers every protected management method.
No full Q/F requirement or real provider integration is marked complete.

Actual validation and the two repaired assertions from the sole full-suite run are recorded
in `IMPLEMENTATION_STATUS.md` Phase 2-C. Pending: live PasarGuard integration and counter
semantics, actual first-VPN-use detection, on_hold/expired provider renewal, concurrent
usage/counter reconciliation, verified URL rotation, polling/sync worker, payment/order
fulfillment and complete Telegram/admin interfaces. General idempotency/outbox was pending
at that checkpoint and is implemented by Phase 2-D below.
The provider-backed release gate above remains unchecked.

## Phase 2-D backend evidence

`ledger.py`, `idempotency.py`, `outbox.py`, `storage.py`, six persisted models and migration
`0006_core_reliability` extend **Q53/Q54/Q62/Q64** infrastructure and **Q60/F25** verification.
The PostgreSQL ledger supports later **Q33–Q35/Q38 and F20/F21/F23** accounting; private
storage supports later **Q44/F15** attachments. These business requirements remain pending:
no wallets, referral/profit/refund rules, receipt review or support workflow is implemented.

`test_ledger.py`, `test_idempotency.py`, `test_outbox.py`, `test_storage.py` and
`test_reliability_migration.py` provide 93 focused cases covering database-enforced balances,
immutable posted history, referenced corrections, same-key races/rollback, existing uncertain
provider identity, atomic outbox intent/claim recovery and private-path/integrity defenses.
`IMPLEMENTATION_STATUS.md` Phase 2-D records exact validation and service contracts, including
at-least-once delivery, safe local-effect retries, file/metadata crash boundaries and deferred
business authorization. No full Q/F requirement or release gate is marked complete.


## Phase 3-A backend evidence

`orders.py`, `wallet.py` and migration `0007_orders_wallet` implement the internal
order/immutable-quote and ledger-backed wallet-reservation parts of **Q09/Q10/Q13,
Q33–Q35/Q46, F21/F22**, extending **Q52–Q54/Q62/Q64** and validation **Q60/F25**.
Separate cash/promotional/bank-base provenance supports later **Q38/F20** commission rules;
no commission, revenue, transfer, bonus grant or refund is implemented. Complete Q/F
requirements remain In progress or deferred, including all customer/admin/payment UI.

`test_orders_wallet.py` and `test_orders_migration.py` cover self/gift orders and renewals,
verified recipients, ownership/privacy, frozen catalog history, integer-rial allocation,
idempotent funding/release, real PostgreSQL concurrency and posting/hold fences, atomic
rollback and retained ledger/audit migration history. `IMPLEMENTATION_STATUS.md` Phase 3-A
records contracts, money-unit presentation/copy requirements and final-validation procedure.
Those future UI/SMS rules are documentation only: canonical bank rials are never multiplied
by 10; bot/admin presentation is tomans, and checkout must display/copy both units separately.


## Phase 3-B backend evidence

`payment_config.py`, `payments.py`, seven payment foundation models and migration
`0008_payment_foundation` implement backend parts of **Q23/Q25–Q27/Q29/Q30/Q35,
F11/F15/F18/F19 and I04**, extending **Q48/Q50/Q52–Q54/Q62/Q64** foundations.
`test_payments.py` and `test_payment_migration.py` cover multiple/inactive destinations,
historical archival, frozen order/policy quotes, exact uplift/exhaustion, real PostgreSQL
two-customer races, same-key retries, server deadlines, release/reuse, multiple private
receipts, late manual-review claims without reacquisition, purchaser authorization,
zero settlement effects, and seeded migration preservation. Affected regression evidence
and execution counts are in `IMPLEMENTATION_STATUS.md` Phase 3-B.

Internal money and future incoming SMS amounts are **integer rials**. Only configured
toman input converts ×10; normalized SMS must not be converted again. Ordinary bot/admin
prices display tomans. Checkout exposes BOTH exact units, independent clean copy values,
and a destination copy value; each practical row must be one-tap copyable in future UI.
Integer toman is returned when exact; non-whole-toman Phase 3-A values retain an exact
string, never a rounded/float price. UI prominence may change but neither unit may disappear.

Normal uploads stop at the server deadline (configurable, default 15 minutes). A separate
«واریز خارج از زمان» claim/receipt path always requires manual review and retains the
original expired attempt and released reservation. Future delayed SMS must remain usable
as manual evidence for that historical case, including after exact-amount reuse. SMS,
matching, confirmation/settlement, complete review decisions, Admin/customer UI and the
full Q/F product requirements remain incomplete. This is historical Phase 3-B evidence;
current Phase 3-C behavior is recorded below.

## Phase 3-C backend evidence and approved future UX

Migration `0009_sms_settlement`, `bank_parsers.py`, `sms_config.py`, `sms_gateway.py`,
`payment_matching.py`, `payment_review.py`, `payment_settlement.py`, `payment_api.py`,
and the existing payments/worker/outbox modules implement backend portions of
**Q23–Q32/Q35/Q48/Q50/Q52–Q54/Q58/Q60/Q62/Q64, F11/F15/F18/F19/F24 and I04**.
**Q44** gains the approved payment-support requirement; it is not claimed implemented.
`FLEXVPN_SPEC.md` §4.1–4.2 and [PHASE3C_SMS_GATEWAY.md](PHASE3C_SMS_GATEWAY.md)
are the authoritative synchronized contract. Whole-product requirements remain In progress.

| Approved requirement | Executable evidence / remaining boundary |
| --- | --- |
| Secure Android gateway, durable raw evidence, sender allowlists, dedup | HMAC raw+timestamp, replay/HTTPS/bounds/device tests; evidence+outbox transaction; private raw route and referenced-file guards |
| Mellat v1 implicit rial, configurable two aliases, short Jalali year | `test_verified_mellat`, Unicode/invalid-format tests; 1405/07/08 19:23 Tehran → 2026-09-30 15:53 UTC |
| Tejarat v1 explicit rial, configurable TejaratBank, channels/date | `test_verified_tejarat`, pipeline/mapping test; bank header/account/date required, balance ignored |
| OFF/SHADOW/AUTO and personal TEST senders | Shadow result API; test snapshots immutable; no production review/ledger/wallet/claim/reservation effects; safe structured templates |
| Device health and failover | Superseded 2026-10-21 (§4.4): connectivity is reported only (SUSPECT/INFERRED_OFFLINE, one editable incident message), never a payment gate; manual fallback comes from configuration readiness (`test_sms_connectivity.py`, `test_sms_eligibility.py`, `test_sms_ready_checkout.py`) |
| Parser drift | Configurable rolling UNKNOWN threshold, latched suspension, audit/alert, explicit recovery test |
| Exact mapping and matching | Device/SIM/bank/account mapping, exact rial amount, one candidate, mandatory receipt, original-window bank time; ambiguity/reuse/manual tests |
| Timely receipt + delayed SMS | Default normal 900s + delivery grace 900s, reservation retained only through bounded grace; grace/outside-window tests |
| No timely receipt | No AUTO after original deadline, no late normal upload, late claim remains manual even for earlier bank time |
| One-hour late claim | Default 3600s from original deadline; one claim, multiple files, idempotent taps, no old reservation ownership; boundary tests |
| Immediate new purchase | New current-price order and fresh bank amount immediately after normal expiry, old late claim coexists; wallet funds and old evidence remain separate |
| Unmatched-credit noise control | Retain all; relevant cases bypass amount range; unrelated in-range one alert, out-of-range quiet; dedup tests |
| One-admin manual review | ACCEPT FOR ORDER / CASH CREDIT / REJECT; independent manual verification without SMS; races and stale actions tested |
| Cash-wallet credit in TOMANS | Required positive integer entered by admin, exact ×10, SMS context only, mandatory conflict override; cash-only ledger, order unpaid |
| Accepted payments, allocation and atomic settlement | One financial evidence use, posted balanced journal, frozen cash/promo consumption, service base/uplift split, paid state and fulfillment intent; rollback/concurrency/SQL tests |
| Payment versus fulfillment | Paid survives later provider failures; only durable intent implemented here, fulfillment consumer deferred |
| Future payment-support button | **مشکل در پرداخت؟ ارتباط با پشتیبانی** in active/expired/late/manual/rejected/problem/after-late states; opaque context, verified Telegram identity and ownership, support conversation stays in bot; implementation deferred |
| Future payment-only UX | Active destination/rial+toman/copy/countdown/receipt/support; after deadline upload closes and late/new/support appear; after one hour late disappears, new/support stay; pending review has explicit state/support; polished UI deferred |

No claim of referral commissions, refunds, transfers, bonus grants, reseller rules,
auto-renew, live PasarGuard fulfillment, full support, backups or deployment is made.
F19's previous blanket delayed-SMS wording is superseded only by the precise timely-receipt
grace in §4.1; it never allows a late receipt or unsafe/reused amount to auto-settle.

## Phase 3-D.1 requirement map

Authoritative approved choices: `FLEXVPN_SPEC.md` §11. This phase contributes backend
parts of **Q13/Q22/Q33–Q35/Q38–Q41/Q44/Q46/Q48/Q50–Q54/Q60/Q62–Q64,
F20/F21/F22/F25**, preserving refund design **Q37/F23** without executing refunds.
Hard future UI requirements extend **Q03–Q08/Q21/Q43/Q44/Q47/Q50, F01/F05/F07/F13/I04**.
No whole product/UI requirement is marked complete by backend work.

| Requirement | Implementation / remaining boundary |
| --- | --- |
| Percentage/fixed discount, plan/type/time eligibility, purchaser limits, new paid buyer definition | `promotions.py`; immutable policies/snapshots and settlement-only redemptions; PostgreSQL guards; final code-entry UI deferred |
| Discount → promo → cash → bank → separate uplift | `orders.py`, `payment_settlement.py`; floor-to-rial integer basis-point calculations; funding provenance retained |
| Manual code never carried into auto-renew | §11 hard future rule; engine intentionally deferred |
| Manual/campaign/care promotional grant, optional expiry, earliest expiry then age | `promotions.py`, grant/allocation/adjustment models and ledger; legacy provenance explicitly limited |
| One-level immutable referral, no self/cycle/reassignment; one global rate | `referrals.py`, opaque invitation and retained policy/relationship guards |
| Each eligible purchase/renewal, real-money-only cash commission immediately at settlement | Atomic settlement integration; conservative bank cash provenance; no discount/promo/uplift base |
| Private referral message | Durable rate/amount/template intent, referrer recipient only; no referred identity; Telegram delivery deferred |
| Future refunds, commission reversal only when available, no negative cash | Provenance preserved by D.1; D.2 implements recoverable reversal and explicit unrecovered cost (see PHASE3D2.md) |
| Wallet non-zero list/search, cash/promo grants, zero each/both | `customer_controls.py`, protected management API, retained adjustments/audit; final destructive-action confirmation UI required |
| Silent global block/unblock | Shared `require_customer`; new customer handlers must use it and silently ignore denied bot actions; admin access retained |
| ALL and historical BUYERS broadcasts | Durable bounded expansion/per-recipient outbox, cursor/retry state; final Telegram consumer/rate-limit transport deferred |
| Multiple configurable mandatory channels | Versioned channel settings, out-of-transaction verifier, short checks and invalidation; gate joins + «عضو شدم» are hard later UI |
| Recheck after leaving, /start and purchase/renewal checkpoints, conservative failures | Persisted bounded verification, fail-closed policy, deduplicated operational intents; `channel_membership.py` aiogram adapter with mocked SDK/real DB tests |
| Android/iOS/Windows/macOS configurable guides/downloads/imports/alternatives | Typed versioned content and management API; final rendering deferred; menu **آموزش اتصال و دانلود برنامه** required |
| Easy **ارتباط با پشتیبانی** and all payment-state support | Versioned support content; §4.2/§11 opaque verified bot handoff and active/expired/late/manual/rejected/after-late entry points remain required |
| Colored native buttons/custom premium emoji, distinctive minimal-click Persian RTL | §1/§8.1/§11 hard future acceptance, Telegram capability limits preserved; not optional plain-keyboard downgrade |
| Main management only; no per-admin accounting/P&L | **Explicitly dropped and prohibited** in §11, including salesperson attribution and per-admin sales/commissions |

Existing older “deferred” phase entries above are historical checkpoints, not the current
D.1 status. Current verification, limitations and remaining release gates are tracked in
`IMPLEMENTATION_STATUS.md`; exact commands and implementation semantics in `PHASE3D1.md`.


## Phase 3-D.2 and continuation decisions

Scope: Q13/Q20/Q33–Q39/Q48/Q52–Q54/Q56/Q62/Q64 and F20/F21/F22/F23/F24;
future UI contracts Q01–Q08/Q43/Q47 and F01/F13 remain preserved. Refund implementation
and evidence are in PHASE3D2.md. Earlier phase “not implemented” entries are historical.

- Refunds: immutable version/evidence, default disabled self-service, BOTH settlement-time
  24h and decimal 200 MB, conservative unavailable traffic; trusted customer identity,
  membership/block checks; admin correction for non-delivery; trials not cash refundable.
- Finance: automatic cash/promo restoration; bank/mixed review and manual liability/payout;
  optional reference; uplift excluded; discount uses and paid-buyer history retained;
  per-bucket remaining lifetime; referral recovery/unrecovered cost with no debt.
- Lifecycle: pending suspension, rejection without time compensation, purchase termination,
  exact target-renewal rollback, usable prior entitlement retained, permanently fenced retries
  and late results, new legitimate future renewal, voluntary-deletion warning/forfeiture.
- Security: granular session/RBAC/CSRF, masked claimed cards/private retrieval, manual source
  check only, append-only audit, durable notification/provider intents and PostgreSQL guards.
- Unicode emoji defaults and semantic registry cover ALL native-bot surfaces; future admin
  master Premium switch/mappings/preview/reset/message-button controls, official button icons
  and styles, rich formatting and bold important values. Dynamic RTL dashboard image retained.
- TestOffer/ProvisioningProfile/TestGrant: generic unlimited offers, no DIRECT/TUNNEL enum;
  per-user per-offer once by default; audited reset selected/all offers preserving history;
  simple Persian admin label/explanation. APPROVED / DEFERRED TO TRIAL-PROVIDER IMPLEMENTATION
  PHASE. No D.2 TestOffer tables or implementation claim.
- ALL/historical BUYERS are the current broadcast foundation. Reseller segmentation is
  deferred. Global reporting remains approved; per-admin P&L remains prohibited.

## Phase 3-D.3 gift foundation

Scope: **Q13/Q20/Q35/Q36/Q37/Q38/Q42/Q46/Q48/Q51/Q52/Q53/Q54/Q63/Q64** and
**F20/F22/F23/F24**. Backend implementation/evidence: `PHASE3D3.md`.

- Exact recipient and immutable confirmation: Q42/Q46/Q53/Q54.
- Beneficiary ownership, safe per-party projections and session-protected management:
  Q20/Q36/Q48/Q52/Q53; final configuration/QR/UI remains deferred.
- Cash/bank-only gifts, purchaser pricing/discount/history/referral attribution:
  Q35/Q38/Q46/Q51/Q63 and F20.
- Purchaser-source refund, deletion forfeiture, exact renewal rollback and fences:
  Q13/Q20/Q37/Q53 and F22/F23/F24.
- Gift-renewal target only via a one-time renewal code: Q13/Q46/Q64. Subscription/config links
  are never accepted or resolved; the code grants no service access.

At the D.3 checkpoint, whole product/UI requirements remained In progress; D.4 was next
and TestOffer provisioning remained deferred. Current D.4 evidence follows below.

## Phase 3-D.4 requirement map

§13 supersedes earlier auto-renew disablement wording. Backend work covers
**Q09/Q10/Q13/Q20/Q29/Q33–Q35/Q37/Q38/Q45/Q46/Q48/Q50/Q52–Q54/Q59/Q60/Q62/Q64**,
**F18/F19/F20/F22/F23/F24/F25**. Earlier phase deferrals above describe historical checkpoints.

- Q09/Q10/Q50: immutable positive volume AND duration, current price/version per new sale;
  stable Product inventory and audited restock, optional renewal consumption.
- Q13/Q33–Q35: default-off preference separate from operations; promo-first complete wallet
  renewal, no bank/manual discount, insufficient-balance and exact owner/cycle recovery.
- Q20/Q45: trusted resulting-entitlement percentage and authoritative time; highest/most
  urgent only, immutable cycle history, editable bounded independent thresholds.
- Q29/F18/F19: funding-time stock reservation, settlement consumption, expiry/cancel release,
  reject/cash-credit release and late acceptance reacquisition without weakening payment
  amount/evidence safety; PostgreSQL reservation/settlement races tested.
- Q37/Q38/Q46/F20/F22/F23: ordinary financial orders reuse D.2 refund and D.3 gift rules;
  beneficiary is future payer, no auto-restock on refund, no provider success claim.
- Q48/Q52/Q53/Q54/Q59/Q60/Q62/Q64: session/RBAC/CSRF APIs, PostgreSQL concurrency, retained
  state/events, outbox intents, bounded scheduler and disposable migration validation.
- Q44: **PLANNED/DEFERRED** native Telegram ticket creation, text/photo/media/files, full
  history, Admin assignment/reply, open/closed states, attachments and notifications.
- Q51: ALL and historical BUYERS foundation retained; final safe text/media/file clean
  send/copy and original Telegram forward (where supported) **PLANNED/DEFERRED**.
- Q15/Q17/Q19: TestOffer/TestGrant/ProvisioningProfile and actual PasarGuard traffic/time
  mapping remain **DEFERRED TO 3-E**, without provider-default replacement of plan terms.

Implementation and executed evidence: `PHASE3D4.md`. Final UI, Telegram transport, raw-link
resolution, provider mutations, backups and deployment are not marked implemented.


## Phase 3-E.1 owner decisions and scoped implementation

| Requirement | IDs | Current contract / evidence |
| --- | --- | --- |
| Generic profiles, immutable offer versions/grants, once-per-offer allowance and audited selected/all reset | Q15/Q19/Q42/Q48/Q52–Q54/Q64 | IMPLEMENTED backend; `PHASE3E1.md`; VPN provisioning DEFERRED TO E.2 |
| Exact Panel v5.4.1 ID-based reads, normalized traffic/time, API-key safety | Q12/Q13/Q17–Q20/Q53/Q58/Q62/F22 | VERIFIED CONTRACT and read adapter; `PASARGUARD_CONTRACT.md`; real first-use workflow and mutations E.2 |
| Personal name, supported link rotation, QR, remaining bytes and Jalali expiry | Q20/Q21/F10 | APPROVED final My Services contract; UI/rotation deferred |
| Separate add-traffic and add-days purchases | Q13/F22 | CANCELLED; neither remains planned; renewal-only purchased extension |
| Duration-first renewal selection, then ordinary plans | Q09–Q11/Q13/F08/F22 | APPROVED; native Telegram UI deferred |
| Admin-editable display names and optionally hidden finite fair-use bytes | Q09/Q10/Q50/F21 | APPROVED; internal immutable bytes govern provider/enforcement/cost/lifecycle; display never implies unlimited |
| Admin-created service for confirmed verified Telegram identity via normal pipeline | Q19/Q42/Q48/Q52/Q53 | APPROVED; finite inventory consumes one, unlimited inventory no decrement; actual creation E.2 |
| GLOBAL MANUAL_REVIEW / SMS_ASSISTED | Q24–Q32/Q53/F15/F19 | APPROVED; manual disables matcher financial effects, retains mappings and optional evidence ingestion; switching back needs no phone remap |
| Ticket direct customer/profile/services/orders/wallet/status shortcuts | Q44/Q48 | APPROVED; reply/assign/close/reopen plus text/media/files/history/safe attachments/notifications; final UI deferred |
| Editable expired/exhausted/TestOffer-expired-or-removed/renewed/link-replaced templates | Q45/Q50/F13 | APPROVED; safe variables, confirmed lifecycle facts; final transport Phase 4 |
| Logical Back and Main menu in long flows | Q07/F08/F10 | APPROVED; Back from plans goes to durations; not every Back returns to root |

`FLEXVPN_SPEC.md` §14 supersedes older conflicting product wording. Historical D.1–D.4
phase evidence remains historical; E.1 backend implementation does not claim final UI,
real VPN delivery or full-project completion (F25).

## Phase 3-E.2 scoped implementation

Q12/Q13/Q15–Q21/Q42/Q48/Q50/Q52–Q54/Q58/Q62/Q64 and F08/F10/F13/F22:
canonical service seconds with day-based commercial inputs, fetched/revalidated Groups,
TestGrant/manual-service delivery, durable provider reconciliation, observed activation,
preserved expiry, disable/re-enable and manual inventory accounting are implemented in
the backend. Executed checks and controlled live outcomes are tracked in `PHASE3E2.md`;
both owned live accounts were validated and cleaned up. This does not complete the
broader requirements.

Owner explicitly deferred selector UI, browser sign-in and ordinary paid-order provider
dispatch. Reverse On Hold is harness-only, exhausted re-enable is blocked, and missing
provider expiry has no fallback. Final Admin/Telegram UX, E.3 and deployment remain outside
this slice.

## Phase 3-E.3 — Task 1 / Part A, in progress

Q13/Q35/Q53/Q64 and F22: ordinary cross-Group renewal is rejected before quotation,
wallet reservation or a new payment attempt. The selected immutable version is checked
again at financial entry points; no service remapping is performed. Four dedicated
regressions plus existing order/payment coverage passed (126 tests). Cross-Group service
migration requires separate design and testing and remains deferred. Remaining E.3A
fulfillment integration remains incomplete. Durable disabled-renewal activation and the
approved narrow manual-review fallback are implemented with deterministic lifecycle
tests; no live acceptance is claimed. See [PHASE3E3.md](archive/PHASE3E3.md).

E.3A continuation (2026-10-07), still awaiting complete acceptance: Q09/Q10/Q13/Q17–Q20,
Q29/Q35/Q48/Q50/Q52–Q54/Q58/Q60/Q62/Q64 and F08/F13/F22/F24/F25 have additional
backend evidence for fresh pre-financial verification, external-payment recognition during
outage, frozen provider selection, append-only undispatched renewal supersession, retained
pending-cycle duration across traffic-only renewals, product-mapped manual provisioning,
and durable retry/notification intents. Final focused regression: 353 passed; financial
focus: 334 passed; migration focus: 13 passed. These are bounded local results, not full
feature or live-acceptance completion. Final full regression: 1143 passed, zero failures. Static, migration, installed-wheel and
backend-container validation passed; details are in PHASE3E3_CHECKPOINT.md. Gift/automatic renewal fulfillment and Telegram
management delivery remain outside E.3A.

## Phase 3-E.3 — Task 1 / Part B

Backend scope: **Q09/Q10/Q12/Q13/Q17–Q20/Q29/Q35/Q42/Q46/Q48/Q50/Q52–Q54/
Q58/Q60/Q62/Q64** and **F18/F20/F22/F24/F25**. E.3B reuses the E.3A paid-order
provider selection, fulfillment, mutation-dispatch and reconciliation pipeline for
automatic renewals, gifted purchases and gifted renewals.

- Automatic renewal freezes the current compatible ProductVersion mapping, verifies
  provider health and the exact enabled Group outside financial locks, then atomically
  applies the existing promotional-first/cash-second wallet settlement. Failed readiness
  creates no hold, debit, settlement or bank attempt; accepted settlement is never repeated
  while provider delivery retries or reconciles independently.
- Gift purchase and renewal financial entry points require the same fresh provider evidence.
  Delivery uses the frozen exact Profile/Group and the beneficiary-owned subscription;
  purchaser funding, settlement, referral, refund and history attribution remain unchanged.
- Existing inventory reservation/consumption rules remain authoritative: purchases count
  when finite, while ordinary/gift/automatic renewals count only when the Product's existing
  `count_renewals` setting is enabled.
- No new provider contract, parallel worker, schema migration, Admin/Telegram UI, live
  PasarGuard mutation, x-ui integration or deployment is introduced. Migration head remains
  `0016_paid_fulfillment`; focused evidence is recorded in `IMPLEMENTATION_STATUS.md`.

## Phase 5 Flex OS — TASK 1 requirement map (2026-10-11)

Covered (Admin presentation and read-only operations, no business-rule change): **Q02, F01, F02,
F09** (visual identity), **Q47** (Admin stays a Telegram Mini App on the existing server-verified
session; Telegram features feature-detected), **Q52** (partial: bounded permission-aware search;
CSV/Excel exports remain B3), **Q26/F24** (presentation only: review queue surfaced in Mission
Control/Workboard; decisions unchanged). Not covered and unchanged: Q44/Q45 Admin editors and
broadcasts (TASK 2), F16 (checkout phase), Q55/Q56 (B3). Evidence and limits:
[PHASE5_FLEX_OS_CHECKPOINT.md](archive/PHASE5_FLEX_OS_CHECKPOINT.md) — browser emulation only; no real
Android/iOS/Telegram device test.

Completion pass (2026-10-11): Graphite Dark Theme approved (O5) and implemented for the Admin
(Light remains the default per Q02/F01); unsaved-change protection on every Back path; exact
fulfillment queues (O3); all 40 Admin routes browser-emulated in both themes. Real-device and
real-Telegram validation remains required before release.

## Phase 6 requirement map (2026-10-11)

Covered (local evidence in [PHASE6_CHECKPOINT.md](archive/PHASE6_CHECKPOINT.md) §7): **Q03–Q05, Q07, Q09–Q12,
Q16, Q20–Q23, Q29, Q31, Q33–Q36; F01–F03, F06–F08, F10–F12, F15–F17, F19.** Unchanged: Q-T1/Q-T2/Q-T3,
refund policy (Q37/F23), renewal rules (Q13/F22), manual Admin creation never debits the wallet.
Pending owner live execution: real Telegram clients (Android/iOS/desktop), real bank SMS and card
payments, PasarGuard on a test node.

Final audit (2026-10-12): all 23 sections of the original Phase 6 prompt and decisions P6-1…P6-9
re-verified in code with eight fixes; requirement-by-requirement matrix and verdict in
[PHASE6_CHECKPOINT.md](archive/PHASE6_CHECKPOINT.md) §9.
