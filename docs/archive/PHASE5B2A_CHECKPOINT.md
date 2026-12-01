# Phase 5-B2A checkpoint — Admin commerce & financial operations

Branch `feat/phase5-b2a-commerce-finance` from main `5257f5a` (PR #22 merge). The first B2A
commit (`3e1c4ec`) added no migration, model, setting or permission. The completion commit
(§8) applies the owner-approved decisions R1–R3 and P1 with migration `0021_reseller_orders_read`
(new head). Settings detail: [ADMIN_SETTINGS_REGISTER.md](../ADMIN_SETTINGS_REGISTER.md).

## 1. Backend-first capability audit (performed before any UI work)

| Capability | Domain | Admin read API | Admin mutation API | Type | Action taken |
| --- | --- | --- | --- | --- | --- |
| Orders / attempts / funding / settlement | `orders.py`, `payments.py`, `payment_settlement.py` | none (customer-only `read_order`) | n/a (no admin order lifecycle) | B (read) | New read-only list/detail adapter |
| Payment review detail + decision | `payment_review.read_review/decide_review` | `GET /admin/payments/reviews/{id}` | `POST …/{id}/decision` | A | UI only; new pending/decided **list** adapter |
| Receipt file | `FileService` + review check | `GET …/reviews/{id}/receipts/{rid}` (binary) | — | A | Dedicated BFF relay (`/api/receipts/{review}/{receipt}`) |
| Link extra SMS evidence to review | `payment_review.link_review_evidence` | — | none | B | **Not exposed** (no audit record in domain; matching already links evidence) — deferred |
| Banks | `payment_config.save_bank` | none | none | B | Adapter (create idempotent, update) |
| Destinations + replacement | `store_transfer_details`, `create_destination`, `set_destination_state` | none | none | B | Adapter; number write-only, masked last 4 on read |
| Payment policy (window, grace, late, uplift, receipts) | `payment_config.publish_policy` (versioned) | none | none | B | Adapter + editor |
| SMS devices / health | `sms_config.save_device`, `payment_matching.device_health` | `GET /admin/payments/devices` | none | A/B | Create/update adapter; key write-only |
| SMS policy (SMS_ASSISTED/MANUAL, heartbeat, drift, replay) | `sms_config.publish_sms_policy` | none | none | B | Adapter + editor |
| Parser OFF/SHADOW/AUTO, recovery | `sms_config.configure_parser` | none | none | B | Adapter (SHADOW-first + explicit recovery rules unchanged) |
| Senders (test/production) | `sms_config.configure_sender` | none | none | B | Adapter + list |
| Destination↔device/SIM/account mapping | `sms_config.map_destination` | via devices view | none | B | Adapter; account digits write-only (hash only) |
| SMS event inspection | `SmsEvent`/`SmsProcessing` | `GET …/sms/{id}` (+ raw) | — | A/B | New list adapter; **raw body not proxied** |
| Wallet balances / grants / zeroing | `customer_controls.list_balances/adjust_wallet` | `GET /admin/customer-controls/wallets` | `POST …/wallet-adjustments` | A | UI; enriched list + detail/resolve adapter |
| Promotional grants | `promotions` | `GET …/promotional-grants/{user}` | via wallet-adjustments | A | UI |
| Ledger / accepted payments | `ledger.py` | none | (immutable) | B (read) | Read-only journal list/entry + accepted payments |
| Refunds + policy | `refunds.py` | `refund_api.py` | review / payout / claimed card / policy | A | UI only |
| Discount codes | `promotions.save_discount` | policy history only | `POST …/discounts` | A | UI; per-code latest + redemption count adapter |
| Referral rate + records | `referrals.publish_rate`, `commission_at_settlement` | rate only | `POST …/referral-rate` | A | UI; policy history + commissions read adapter |
| Reseller special pricing | was absent (`ck_order_price_policy` allowed only `catalog_version`) | — | — | **D → built** | Owner decisions R1–R3 approved; implemented in the completion commit (§8) |

## 2. New minimal adapters (`backend/src/flexvpn/finance_admin_api.py`)

All routes use the existing cookie session (`CurrentAdmin`, CSRF on mutations), re-check the
exact permission per call, and map errors through the B1 `management_database` mapper.

- Reads (GLOBAL only; OWN never applies — none are `SCOPABLE`): `GET /admin/orders`,
  `/admin/orders/{id}`, `/admin/payments/reviews` (`payment_review.read`);
  `/admin/payments/banks`, `/admin/payments/policy` (`payments.manage`);
  `/admin/payments/parsers`, `/admin/payments/senders`, `/admin/payments/sms`,
  `/admin/payments/sms-policy` (`sms.read`); `/admin/wallets`, `/admin/wallets/resolve`,
  `/admin/wallets/{id}`, `/admin/finance/journal`, `/admin/finance/journal/{id}`
  (`wallet_admin.read`); `/admin/finance/payments` (`payment_review.read`);
  `/admin/discount-codes` (`discounts.read`); `/admin/referrals/policies`,
  `/admin/referrals/commissions` (`referral.read`).
- Mutations, each delegating to the existing function (which performs its own authorization,
  pipeline lock and audit): `POST /admin/payments/banks[/{id}]` → `save_bank`;
  `/payments/destinations` → `store_transfer_details` + `create_destination`;
  `/payments/destinations/{id}/state` → `set_destination_state`; `/payments/policy` →
  `publish_policy`; `/payments/sms-policy` → `publish_sms_policy`; `/payments/devices[/{id}]` →
  `store_signing_key` + `save_device`; `/payments/senders` → `configure_sender`;
  `/payments/banks/{id}/parser` → `configure_parser`; `/payments/mappings` → `map_destination`.
  Creates/publishes are wrapped in the existing `execute_once` registry (Idempotency-Key);
  request fingerprints contain a digest of the transfer number, never the number or key.
- Orders originally reused `payment_review.read`; the completion commit replaces this with the
  independent `orders.read` (owner decision P1, §8).

## 3. Admin screens (Persian RTL, London Blue glass, mobile drawer / desktop sidebar)

Routes added to `lib/routes.ts` (mobile primary bar unchanged: dashboard, customers, services,
profile): سفارش‌ها `/orders[/id]`, بررسی پرداخت‌ها `/payments[/id]`, بانک‌ها و کارت‌ها `/banks`,
پیامک بانکی `/sms[/id]`, کیف پول کاربران `/wallets[/id]`, امور مالی `/finance` +
`/finance/journal/[id]`, بازپرداخت‌ها `/refunds[/id]`, تخفیف‌ها و اعتبار هدیه `/promotions`,
معرفی و پورسانت `/referrals`, تنظیمات مالی `/finance-settings`. No reseller page (Type D). No
dashboard widgets (B3).

- Review decision: three separate choices (A تأیید برای سفارش, B واریز دستی به کیف پول نقدی,
  C رد / نامرتبط), each shown only with its permission. A requires the admin to type the exact
  bank amount (toman with one decimal = exact rial) which must equal the attempt amount; B
  requires a typed whole-toman amount (backend multiplies ×10 once); SMS amounts are never
  pre-filled; override reason appears when linked CREDIT evidence differs; linked production SMS
  must be selected (single use); confirmation dialog states the exact effect. After submit the
  page reloads authoritative state and reports when another admin had already decided.
- Wallet: only grant / promotional grant (+expiry) / zero cash / zero promo / zero both, with
  reason and confirmation; no balance overwrite; held amounts shown and preserved.
- Refund: eligibility snapshot, source breakdown, approve/reject (reason), manual bank payout
  confirmation (reference/note), audited claimed-card reveal, effects with journal links.
- All lists: server pagination, persisted filters/page per tab, loading/empty/error states;
  one in-flight mutation per form with stable Idempotency-Key reuse (B1 `useAction`).

## 4. Security

- BFF allow-list extended with exact (method, path) entries only; query keys `status`,
  `search`, `after`, `outcome` added (value regex unchanged). Raw SMS (`…/sms/{id}/raw`),
  broadcasts, channels, notification templates and receipt paths remain blocked in the generic
  proxy.
- Receipt relay: accepts two UUIDs only (no query, no path), forwards the cookie server-side,
  backend checks permission and receipt∈review; only `image/jpeg|png`, `application/pdf`,
  ≤16 MiB; `Cache-Control: private, no-store`, `nosniff`, sandbox CSP, CORP same-origin; no
  backend headers relayed. Not passed through `next/image`.
- Transfer numbers, signing keys and SMS account digits are write-only inputs.

## 5. Tests and validation

- `backend/tests/test_admin_finance.py` (9 integration tests): order/review views follow
  authoritative settlement; idempotent retry + stale competing decision = one effect; concurrent
  admins settle once; cash credit ≠ settlement and toman→rial ×10; reject has no journal
  effect; exact GLOBAL permission per view, OWN refused, CSRF required, deactivated admin
  rejected; bank/destination idempotency and number never exposed (API, idempotency
  fingerprints); payment policy persisted and **used by the next attempt**; SMS policy
  MANUAL persisted and reflected in effective device mode; parser AUTO-before-SHADOW refused,
  sender namespace immutable, device key write-only, mapping digits hidden, test SMS isolated
  and never settles; wallet grant/zero preserves active holds; discount revision/redemptions,
  referral rate + history, refund policy persistence; filter/bounds validation.
- Pre-existing suites still cover settlement races, SMS classification (DEBIT/PURCHASE/OTP/
  balance/UNKNOWN never settle), discount last-use race, referral exclusions, refund finality.
- Web: `npm test --workspace=@flexvpn/admin` — allow-list positives/negatives, exact toman
  formatting/parsing, bps conversion, decision/policy/refund/discount/wallet payload builders,
  receipt relay against a fake backend (types, size, traversal, auth, no-store, no leaks).
- Throw-away Chromium run (not committed) against a stub backend at 390 px and 1280 px: all 13
  new screens render without runtime errors or horizontal overflow; decision and policy POST
  bodies verified (a fix from this run: untouched non-whole-MB receipt limit is preserved).

Commands and results are in the final report of this phase.

## 6. Remaining / not in B2A

- **B2B**: support ticket UI, broadcast UI, notification templates UI.
- **B3**: business dashboard, net profit/charts, top spenders, CSV/XLSX, backups, content/
  maintenance/emoji/banner editors, central settings console.
- Deferred: wallet bonus tiers (Q34); **F16 payment/checkout acknowledgment friction** (initial
  5-second disabled acknowledgment and the Admin-configurable count of prior successful
  visits/payments after which it is suppressed — a customer payment Mini App/checkout setting,
  not a refund rule; see §8.6); bank icon upload, manual SMS-evidence linking UI, raw SMS
  viewing, login throttling.
- Live Telegram, live SMS gateway phone and PasarGuard not exercised.

## 7. Owner questions (resolved)

- **Q-R1 → R1/R2/R3**: separate management-controlled reseller price per plan; no discount-code
  stacking; applies to purchases, renewals, gift purchases, gift renewals and auto-renewal, by
  the authenticated purchaser's eligibility. Implemented in §8.
- **Q-P1 → P1**: independent `orders.read`. Implemented in §8.

## 8. Completion — reseller pricing (R1–R3) and `orders.read` (P1)

Owner-authorized backend exceptions only for these two items; no other setting engine,
reseller dashboard/bot/login, commission or bonus system was added.

### 8.1 Reseller pricing contract

- **Eligibility** — `resellers` (one row per existing verified customer: `active`, `revision`,
  `changed_by_admin_id`, timestamps). Grant/revoke flips `active` with an optimistic `revision`;
  rows are never deleted (DB trigger), so orders, payments and history are untouched. Eligibility
  is not an Admin grant.
- **Prices** — `reseller_prices`: append-only revisions per **immutable product version**
  (`price_rial` positive integer rials or NULL = explicit "no reseller price", `list_price_rial`
  snapshot, `revision`, single `is_current` per version via partial unique index). DB checks:
  `0 < price_rial ≤ list_price_rial`; insert must match the version's catalog price; only the
  `is_current true→false` flip is an allowed update; no delete. One schedule per plan (no
  personalized contracts).
- **Selection** — `reseller_pricing.quote(session, purchaser, version)` is the single policy,
  used by `orders.create_order` (purchase, renewal, gift purchase, gift renewal, renewal codes,
  new-purchase replacement, auto-renew) and by every Telegram price display and the auto-renew
  balance check. Active reseller **purchaser** + current non-NULL price for that exact version →
  reseller price; anything else → ordinary catalog price. Beneficiary status is never consulted.
  A new product version has no reseller price until one is set (never inherited); a missing
  price never falls back to an older version.
- **Freeze** — the order stores the quoted price as its `selling_price_rial`/`service_amount_rial`,
  `price_policy='reseller_price'`, and an immutable `order_reseller_quotes` row citing the exact
  revision. DB guards: the order insert requires an active reseller purchaser and a price ≤ the
  version's list price; the quote row must match a **current** revision of the same version with
  the same amount for a pending reseller-priced order; a deferred constraint trigger refuses a
  reseller-priced order without its quote row. Quote and eligibility rows are read `FOR SHARE`
  during order creation, so a concurrent price change or revocation serializes cleanly.
  Idempotent retries replay the same order and quote.
- **Unchanged** — catalog prices, costs (`cost_per_gb_rial`), inventory, provider mapping and
  Group checks, funding order (promo → cash → bank), payment uplift, settlement journals,
  refunds and the referral commission formula. A reseller order is ordinary money: settlement
  credits exactly the frozen order price; no wholesale payment engine.
- **Existing orders** are never repriced: pending/reserved/paid/refunded orders keep their
  quote after any price change or revocation (tested). An unfunded reseller-priced order created
  before revocation keeps its quote (same rule as catalog-priced pending orders); see backlog.

### 8.2 Anti-stacking

`promotions.apply_discount` refuses a code on any `reseller_price` order
(`reseller_discount_unavailable`) — including after revocation — and the order check constraint
`ck_order_price_policy` forbids a discount amount or snapshot on reseller-priced orders, so no
alternate API, retry or race can stack them. Ordinary orders keep the existing discount rules.
Auto-renew never applies codes.

### 8.3 Permissions

- New codes: `orders.read` (order list/detail), `resellers.read` (resellers, price schedules,
  history, quote preview), `resellers.manage` (grant/revoke, set/clear prices). The owner
  wildcard covers them; no existing role is changed and nothing is backfilled (the order views
  never shipped on a released build, so no role loses access).
- `/admin/orders[/{id}]` now require `orders.read` only. `payment_review.read` alone no longer
  opens orders; `orders.read` alone opens no review, receipt, SMS, wallet, bank, refund or
  journal endpoint, and grants no decision/adjustment (server-side tests). UI cross-links to
  orders are gated on `orders.read`; the payment-review page loads order context only with
  `orders.read` and otherwise shows the IDs.
- Reseller changes and price revisions are audited (`reseller.changed`, `reseller_price.set`).

### 8.4 Migration `0021_reseller_orders_read`

Adds the three permission keys, audit action/target values, `resellers`, `reseller_prices`,
`order_reseller_quotes` with guard triggers, the new `ck_order_price_policy` and the order insert
guard. No existing row is rewritten (all existing orders are `catalog_version`). Downgrade refuses
(forward recovery) when any reseller row, price, reseller-priced order, new-permission grant or
new audit action exists. Tested: empty round trip + `alembic check`; existing orders preserved
across downgrade/upgrade; refusal with history; all historical migration suites.

### 8.5 Admin UI — «نمایندگان» (`/resellers`, `resellers.read`)

Tabs: **نمایندگان** (exact Telegram ID/@username lookup of existing customers, status, active/
revoked lists, enable/revoke with explicit confirmation stating the effect and "no Admin access"),
**قیمت ویژهٔ پلن‌ها** (per plan: current version, traffic/duration, standard vs reseller price
in toman and exact rial, saving %, "not set → standard price" notice, set/edit/clear with
confirmation, per-product revision history; notice that a new plan version does not inherit and
that codes do not stack), **پیش‌نمایش قیمت** (purchaser + plan → applied price/policy and
explanation; read-only, creates nothing). Price input: tomans with ≤ 1 decimal (exact rial),
capped at the list price client- and server-side; stale revision/version → "refresh" message;
one in-flight mutation with stable Idempotency-Key. Orders list/detail show a «قیمت نماینده»
badge.

### 8.6 F16 correction

F16 is the payment/checkout acknowledgment friction (spec §Payments): acknowledgment button
initially disabled 5 seconds, Admin sets after how many prior successful visits/payments the
friction stops, and the button is never proof of payment. Earlier B2A docs wrongly filed it under
refunds. It remains **deferred** (no backend setting/model yet), owned by the payment-only Mini
App/checkout phase, depending on a persisted per-customer successful-visit/payment counter and a
versioned checkout UX setting. Not implemented here.

### 8.7 Focused quality fixes (B2A scope)

- `/finance` accepted-payment rows linked to orders without a permission check → gated.
- Payment-review page required order data (now `orders.read`) for customer/order context →
  degrades to IDs / customer link instead of failing.
- New audit actions labelled in the audit viewer (contract test).

### 8.8 Tests (completion)

- `backend/tests/test_resellers.py` (20): purchaser-only eligibility incl. gifts both ways and
  revocation; DB refusal of reseller quotes for ordinary purchasers / missing / mismatched quote;
  independent plans, unconfigured plan, new version never inherits, stale version, clear; invalid
  money/above-list; stale revisions and immutable rows; no repricing of paid/reserved/pending
  orders (settlement journal = frozen price) and idempotent retry; concurrent price change vs
  quote; discount anti-stacking (API + constraint); renewal, gift renewal both directions,
  auto-renew (balance covers reseller price only); Admin API workflow, idempotent replay,
  CSRF, preview writes nothing, reseller ≠ Admin; RBAC for resellers; `orders.read` vs
  `payment_review.read`, private endpoints denied, revocation, owner.
- `backend/tests/test_reseller_migration.py` (3); historical migration head assertions → 0021.
- Web: route/permission menus, BFF allow-list positives/negatives, price payload builder (exact
  toman→rial, Persian digits, cap, clear), saving %, labels.
- Throw-away Chromium run (not committed) against the **real** API on a disposable local
  database (harness proxy only rewrote `Origin` to the configured HTTPS admin origin): at 390 px
  and 1280 px `/resellers` and `/orders` render without horizontal overflow; grant (double-click
  safe), above-list rejection, exact rial hint, save, history, reseller and ordinary previews;
  `orders.read`-only admin sees only the Orders section and gets 403 from the review API. Only
  console noise: external `telegram.org` script blocked by the sandbox network.

### 8.9 Gate results (local, PostgreSQL 16 + Redis 8)

- `ruff check .`, `ruff format --check .`, `mypy src` (strict): clean.
- `alembic upgrade head` / `check` / `downgrade 0020_admin_core_scope` / `upgrade head` /
  `check`: clean; migration suites (disposable databases) pass.
- Full `pytest -q`: 1388 passed, 1 failed (`test_test_offer_migration` snapshot listed the
  permission keys added by later migrations; updated for the three new keys) → that module
  re-run: passed. An earlier interrupted run surfaced `test_admin_finance` asserting the old
  `payment_review.read` order rule; updated to P1 before the final run.
- Web: `npm run lint`, admin `typecheck`, `npm run build`, admin unit tests, payment BFF test,
  `docker compose config --quiet`: pass. Container build/up smoke was not run locally (CI job).
- Live Telegram, SMS gateway phone and PasarGuard were not exercised.

