# Phase 5-B2A checkpoint — Admin commerce & financial operations

Branch `feat/phase5-b2a-commerce-finance` from main `5257f5a` (PR #22 merge). Migration head
unchanged: `0020_admin_core_scope` (**no migration, no new model, no new setting, no new
permission**). Settings detail: [ADMIN_SETTINGS_REGISTER.md](ADMIN_SETTINGS_REGISTER.md).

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
| Reseller special pricing | **absent** — `ck_order_price_policy` allows only `catalog_version`; no reseller identity, price list or quote selection | — | — | **D** | Not built; owner question Q-R1 |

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
- Orders reuse `payment_review.read` (no `orders.read` permission exists; adding one needs a
  permission migration — owner question Q-P1).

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
- Deferred: reseller pricing (Q-R1), wallet bonus tiers (Q34), refund warning repetitions/5 s
  delay (F16), bank icon upload, manual SMS-evidence linking UI, raw SMS viewing, login throttling.
- Live Telegram, live SMS gateway phone and PasarGuard not exercised.

## 7. Owner questions

- **Q-R1 (blocks resellers)**: How should reseller prices be defined — a separate price per plan
  version, or a percentage off the list price? Can discount codes stack with reseller prices?
  Do reseller prices apply to renewals and gifts? Until decided, no reseller UI is built.
- **Q-P1 (non-blocking)**: Orders are visible to `payment_review.read`. Should there be a
  separate `orders.read` permission (requires a small permission migration)?
