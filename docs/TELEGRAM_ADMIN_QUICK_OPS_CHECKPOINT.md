# Telegram Admin Quick Operations — checkpoint (2026-10-11)

Branch `feat/telegram-admin-quick-operations`, created from verified `origin/main` `116ac44`
(Flex OS PR #24 merged). No PR, merge, rebase, force-push or deployment. This task replaces the
earlier standalone free-service prompt; free creation is delivered here.

Scope: native Telegram bot quick-management for the owner and authorized Admins. The Admin Web
remains the full management system; customer bot behavior is unchanged except for one
Admin-only button on the plan screen.

## 1. Menu structure (visible items follow current permissions)

«پنل مدیریت» on the main menu (shown when the account holds any quick-panel permission,
including OWN-scoped grants) → **عملیات سریع**:

| Button | Opens | Required permission (re-checked on every action) |
| --- | --- | --- |
| 🎁 ساخت سرویس | recipient (self / other by numeric ID) → category → plan → reason → confirm | `subscriptions.manual_free` (GLOBAL or OWN) |
| 👤 جست‌وجوی مشتری | Customer Quick View | `users.read` (scoped) |
| 🛡️ مدیریت سرویس‌ها | customer's services → service detail | `subscriptions.read` (scoped); enable/disable `subscriptions.manage` (scoped) |
| 🧾 بررسی پرداخت‌ها (n) | pending review queue, oldest first, live pending count | `payment_review.read`; decisions `payment_review.accept` / `.cash_credit` / `.reject` |
| 💰 کیف پول مشتریان | wallet card | `wallet_admin.read`; manual cash credit `wallet_admin.adjust` |
| ⚠️ سفارش‌های مشکل‌دار | Flex OS signals + drill-down | per signal: `orders.read`, `subscriptions.read`, `providers.read`, `payment_review.read`, `refunds.read`, `sms.read` |
| بیشتر … | more tools | — |

**بیشتر**: 📡 وضعیت سامانه · 🧪 مدیریت تست رایگان (`trials.read`, reset `trials.manage`) ·
📦 موجودی پلن‌ها (`inventory.read`) · 🎧 تیکت‌ها (existing Phase 4-B inbox) · 📢 پیام همگانی
(existing broadcast flow) · 🎨 مدیریت ایموجی‌ها (existing) · 🏠 ورود به پنل وب (Mini App).

Customer Quick View (`qc:`) shows Telegram ID, username, block state, membership date, service
count, assigned admin, and — only with the matching permission — cash/promotional balance,
open orders and pending reviews. Contextual buttons: سرویس‌ها، سفارش‌ها، کیف پول، پرداخت‌ها،
تست رایگان، ساخت سرویس رایگان، مسدود/آزادسازی, each shown only when that exact permission
and scope cover this customer. Every sub-screen keeps the customer context and returns to it.

## 2. Workflows delivered

- **Free service creation** (highest priority): from the purchase journey
  (خرید سرویس → خرید برای خودم → دسته → پلن → «🎁 ساخت رایگان سرویس», Admin-only), from the
  panel, or from Customer Quick View. «برای حساب خودم» uses the admin's verified Telegram
  identity; «برای مشتری دیگر» takes an exact numeric ID (or a forwarded message whose origin
  Telegram verified), resolves the registered customer inside scope and requires «تأیید
  گیرنده». The plan is kept throughout. Reason presets or free text; final confirmation lists
  no wallet deduction / no order / stock consumption / first-connection start. Executes
  `provisioning.create_manual_service` (exact mapped Profile/Group, finite stock reservation,
  provider binding + outbox, audit `subscription.manual_created`, `ManualService.reason`).
  Result screen shows queued / ready (On Hold until first connection) / error / uncertain from
  the subscription and its provider operation, with refresh.
- **Service Quick Management**: list and detail with state, origin (خرید/تست/ساخت دستی), plan,
  trusted remaining traffic (or «اطلاعات مصرف تازه در دسترس نیست»), expiry or «پس از اولین
  اتصال», last usage observation time, sync state, restriction, pending operations, last
  provider failure (code mapped to Persian, never credentials). Enable/disable use the existing
  `subscriptions.request_enable/request_disable` intents (unresolved-operation fencing,
  transition rules, worker-side exhaustion/manual-review guards). Refresh re-reads stored state;
  no provider call is made from Telegram.
- **Payment review**: queue + detail (customer, plan, expected amount, bank, deadline, reasons,
  receipts, linked SMS evidence category/amount/time, late claim, decision). Receipt opens in the
  private chat as a **protected** file (no forward/save). Three separate buttons, each shown only
  with its exact permission: «تأیید و تسویهٔ سفارش», «شارژ کیف پول نقدی», «رد پرداخت». Field
  collection mirrors the Web panel: production SMS selection when evidence exists, manually
  typed amount (ACCEPT exact rial via toman with one decimal; CASH_CREDIT whole toman; never
  pre-filled from SMS), mismatch override reason, optional bank reference, required note, final
  confirmation stating the effect. Executes `payment_review.decide_review`.
- **Wallet**: cash and promotional balances shown separately with holds and the last five manual
  events. Manual cash credit only (`customer_controls.adjust_wallet` action `cash_grant`,
  source `manual`): exact whole-toman amount → rial, reason, confirmation stating it is not a
  payment decision. Zeroing, debits and promotional grants are not exposed.
- **Problem orders / status**: `operations_api.build_overview` (refactored out of
  `GET /admin/operations/overview`, unchanged behavior) supplies the same capped signals with data
  timestamps; drill-down to manual-review/delayed fulfillment orders (shared
  `fulfillment_condition` filter), error services (scoped), uncertain provider operations (service
  link only when in scope). Status shows DB/schema/Redis readiness from the API's own probe
  («نامشخص» when unavailable), SMS device health, provider connections with explicit note that
  Group verification is not live health, owner-only outbox backlog.
- **TestOffers**: per-offer claim state and resulting service state, reset count; reset one/all
  via `test_offers.reset` with reason and confirmation.
- **Plan stock**: tracked availability/reserved/consumed, sold-out and presentation-only
  «رو به اتمام» (≤ 5 units) markers, untracked plans labelled.
- **Block/unblock**: `customer_controls.set_block` with reason and confirmation.

## 3. Security design

- **Verified Telegram principal**: new `admin_sessions.TelegramAdmin` (admin ID + the
  middleware-issued `VerifiedCustomerPrincipal`). `require_admin_permission` /
  `require_admin_scope` accept it and re-resolve, in the acting transaction, the same active admin
  on an active, unblocked Telegram account. No Web session is fabricated. Deactivation, role
  revocation or a customer block apply to the next tap. Only the exact domain functions used here
  were widened to `AdminActor`; all others still require a Web session.
- **Dedicated `subscriptions.manual_free`** (migration `0022`, registered with no backfill): not
  implied by `subscriptions.manage` or admin status. Scopable; OWN covers assigned customers plus
  the admin's own account. The Web manual-service endpoint keeps `subscriptions.manage`
  unchanged (see owner question Q-T1).
- **Private chats only**: the existing `TrustedIdentityMiddleware` drops non-private chats and bot
  senders before any handler (tested for group/supergroup/channel).
- **Confirmation intents**: every mutation renders one confirmation whose exact parameters are
  stored server-side (aiogram FSM, per chat+user) with a fresh 6-character nonce and an intent
  UUID. The button carries only `qx:<nonce>`. Stale or forged nonces are rejected; a double tap
  replays the same idempotency key `telegram-quick:<uuid>` (or provider business key = intent
  UUID), so domain `execute_once`/business-key replay prevents duplicates. Draft steps carry a
  per-step nonce and `NavigationStateMiddleware` keeps a quick draft only for its own step
  buttons; any other button cancels it.
- **Protected accounts**: the quick panel refuses to block any admin account (including the
  protected owner); admin accounts are managed in the Web panel.
- Out-of-scope and unknown customers are indistinguishable; numeric IDs only (usernames are never
  used for identification).

## 4. Tests executed (local, real PostgreSQL 16 disposable `_test` database)

- New `backend/tests/test_telegram_admin_quick.py`: 29 passed — self/other free creation with zero
  order/hold/journal/payment effect, audit, outbox, double-tap replay; finite stock and sold-out;
  dedicated permission (manage-only denied, customer denied, owner allowed); OWN scope
  self+assigned only; immediate revocation/deactivation/block; card actions per exact permission
  and scope; admin/owner block protection; manual cash credit balance/ledger/idempotency/no
  payment; review decision isolation, view-only, decide-once, wrong-amount rejection, exact
  ACCEPT settlement; service fencing and scope; full disable→enable through the mock PasarGuard
  panel with audit; overview permission rules; stock/trial permissions; menu visibility;
  purchase-screen button visibility; stale/forged/double-tap intents; FSM draft retention;
  group/bot ingress drop; Persian digits and verified forwards; protected receipt and separate
  decision buttons; end-to-end handler flows (free self creation, cash credit with typed Persian
  amount, ACCEPT with typed amount/bank skip/note); revocation between confirm and tap.
- Updated existing tests: `test_phase4b_bot.py` (panel home moved; plan screen fake), migration
  head assertions (`0022`).
- Focused regression: `test_phase4b_bot.py`, `test_phase4a_bot.py`, `test_flex_os_operations.py`,
  `test_admin_core.py`, `test_live_provisioning.py` — 94 passed.
- Full backend suite, ruff, format, strict mypy, Admin web lint/typecheck/tests: see §6.

## 5. Not implemented / limitations

- No provider usage reset, data-limit change, link rotation or deletion from the quick panel;
  no wallet zeroing/debit/promotional grant; no refund actions (counts only, Web panel).
- Uncertain provider operations are listed read-only; reconciliation stays in the Web panel.
- Status refresh re-reads stored observations; it does not poll PasarGuard live.
- FSM storage is the bot's existing in-memory storage: a bot restart expires pending drafts and
  confirmations (fails safe with «این صفحه منقضی شده است»).
- Low-stock threshold (5) is presentation-only and not configurable.
- Real Telegram clients were not exercised (no bot token/network); handler tests use aiogram
  objects with fake transport. Premium/colored buttons use the existing capability-detected
  `button()` helper and emoji registry with plain fallbacks.

## 6. Final verification and CI

- Full backend suite (local PostgreSQL 16): 1421 passed, 3 failed on the first run. Two were
  `test_health.py` readiness tests failing only because Redis was not running locally (4/4 pass
  with Redis). One was a real snapshot assertion in `test_test_offer_migration.py` that lists
  permission keys added by later migrations; `subscriptions.manual_free` was added there, after
  which all 45 migration tests pass.
- ruff check/format and strict mypy clean; `alembic upgrade head` + `alembic check`, downgrade to
  0021 and re-upgrade verified; downgrade refused while a grant exists.
- Admin web: lint, typecheck, `admin-web.mjs`, payment BFF test and production build pass (local
  Node 22; CI uses Node 24).
- GitHub CI on the pushed SHA: see the final report.

## 7. Owner questions

- **Q-T1**: Should the Web «ساخت سرویس دستی» endpoint also require `subscriptions.manual_free`
  instead of `subscriptions.manage`? Unchanged now to avoid silently removing existing access.
- **Q-T2**: Should the quick panel ever block another (non-owner) admin's customer account? It
  currently refuses all admin accounts.
- **Q-T3**: Should «رو به اتمام» use a configurable stock threshold?
