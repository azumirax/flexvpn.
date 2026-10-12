# Phase 6 checkpoint — customer Telegram experience, wallet and payment-only Mini App

- Starting `main`: `19b0736` (PR #28 merged). Branch: `feat/phase6-stage-a-customer-preview`.
- Migration: `0024_phase6_customer_wallet` (one forward migration; guarded downgrade).
- Nothing was deployed, installed, started or configured on any server; no live payment, Telegram
  or provider call was made. Live checks are listed in §8 for the owner.
- Unchanged by design: Q-T1/Q-T2/Q-T3 answers, refund policy, renewal planner rules, and the rule
  that manual Admin service creation never debits the wallet.

## 1. Reuse map (no second backend)

| Area | Reused unchanged | New / extended in Phase 6 |
| --- | --- | --- |
| Payments | `PaymentAttempt`, exact `AmountReservation`, receipts, `PaymentReview` (decide-once, three decisions), SMS matching, `AcceptedPayment`, settlement, `execute_once` | An attempt targets exactly one of an order **or** a wallet top-up (`ck_attempt_target`); same reservation space, same review, same SMS matching; purpose `TOPUP` |
| Wallet / ledger | cash and promotional wallets, holds, `PromotionalGrant`, balanced journals | top-up credit journal, top-up bonus grant (`wallet.topup_bonus` expense), cash transfers and transfer reversal journals |
| Customer settings | versioned `CustomerConfiguration`, `save_configuration`, `configuration/{kind}` | kinds `wallet` and `checkout` |
| Orders / funding | Phase 3-A cash / promotional / combined funding with exact bank remainder | Telegram funding choice before payment (cash, bonus, both, none) |
| Bot | aiogram routers, edited-screen navigation, membership gate, store/catalog, test offer, renewal, auto-renew, link rotation, deletion, referrals, support tickets | wallet + history + top-up + transfer screens, account summary, service card image, device guides, payment status with reason, payment-support deep link |
| Mini App | Telegram `initData` exchange, session cookie, receipt relay, late claim backend | full redesign, F16 acknowledgement gate, late-receipt UI, support handoff, bank icon |
| Admin (Flex OS) | RBAC, BFF allow-list, review queue/detail, settings hub | `/wallet-settings`, `/wallet-activity`, top-up purpose in review queue/detail |
| Notifications | transactional outbox, templates studio | `topup_credited`, `payment_cash_credited`, `payment_rejected`, `transfer_received` |

## 2. Feature status (truthful, locally verified)

| Feature | Status | Where | Permission / guard |
| --- | --- | --- | --- |
| Welcome + main menu | Existing (Phase 4-A), unchanged contract | `routers/start.py`, `customer.py` | verified customer |
| Dashboard image: wallet RIGHT, active services CENTER, referrals LEFT | Implemented (dependency-free PNG, Persian digits, light London Blue) | `telegram_bot/dashboard.py` | — |
| Store: categories → plans → order | Existing; funding choice added | `routers/commerce.py` (`payf:`) | backend quote |
| Funding choice cash / bonus / combined / none | Implemented; only options with balance shown; stale choice refused | `commerce.py`, `domain.payment_handoff` | order owner, pending order only |
| My Services: states, usage bar, remaining time, link, copy, QR, renewal, auto-renew, rotate, delete | Existing actions kept; card image + richer text added | `routers/services.py` | backend service state |
| Connection guides | Admin guides first; built-in Android v2rayNG/HAPP, iOS Streisand/HAPP, Windows NetMod, macOS Streisand/HAPP when the Admin has not configured that platform. Copy link + http(s) downloads only; **no custom URL schemes, no invented links** | `services.py` (`svc-gd:`) | membership |
| Free trial | Existing test offer; details screen + claim result with «سرویس‌های من» | `routers/customer.py` | existing stale checks |
| Wallet: balances, history (paged), held cash | Implemented | `routers/wallet.py`, `customer_wallet.history` | owner |
| Direct top-up (card-to-card) | Implemented end to end: amount presets / custom → confirm → Mini App → review/SMS → credit | `customer_wallet.py`, `payment_settlement.settle_topup` | top-up enabled; max 3 pending |
| Tiered top-up bonus | Implemented, **disabled by default, no built-in values** | `WalletConfiguration.bonus_for` | `wallet_settings.manage` |
| Transfers by numeric Telegram ID | Implemented, cash only, **disabled by default**, per-transfer min/max, rolling 24 h count and optional sum | `customer_wallet.create_transfer` | transfer enabled; recipient must exist and be active |
| Transfer reversal | Implemented, Admin only, only while the recipient still holds the cash | `POST /admin/wallet-transfers/{id}/reverse` | `wallet_admin.adjust` |
| Referrals, account | Existing referrals; account summary (services, purchases, payments, referrals) added | `customer.py` | owner |
| Payment-only Mini App | Implemented: purpose/title, exact amount + copy, card + copy, bank icon, countdown, receipt upload, pending/accepted/cash-credited/rejected (reason)/expired, late payment, refresh, support | `apps/payment/app/page.tsx` | Telegram `initData` session |
| F16 pre-payment acknowledgement | Implemented: 5 s, until 2 successful payments (both Admin-set); timer enforced server-side at receipt ingress | `checkout_experience.py` | `payments.manage` to configure |
| Payment support handoff | Implemented: one-hour opaque token → bot opens a payment ticket linked to the attempt; Admin sees the payment context | `/customer/payment/support`, `/start pay_<token>` | ticket shows payment only with `payment_review.read` |
| Admin settings | `/wallet-settings` (wallet + checkout sections), `/wallet-activity` (top-ups, transfers, reversal) | `apps/admin` | `wallet_settings.manage`, `payments.manage`, `wallet_admin.read/adjust` |

## 3. Decisions and assumptions (owner may override; each is one setting or one line)

| ID | Decision | Rationale |
| --- | --- | --- |
| P6-1 | A verified top-up credits the **exact amount received**, including the unique-amount uplift, to cash | the customer paid it; no money disappears |
| P6-2 | Bonus = **highest reached tier only** (tiers never stack), rounded down to whole rial, optional per-tier cap, optional expiry days; frozen when the top-up is requested | predictable and auditable; later edits do not change open requests |
| P6-3 | Bonus is a promotional grant (spendable on services only, not transferable/withdrawable) | matches the existing cash/promotional split (Q35) |
| P6-4 | `CASH_CREDIT` review decision on a top-up credits cash **without** bonus | bonus is reserved for verified exact top-ups |
| P6-5 | Transfers move cash only; reversal never creates negative balances or debt | ledger invariants |
| P6-6 | F16 "successful payment" = an accepted bank payment of the customer (receipts, rejections and cancellations do not count) | measurable server-side fact |
| P6-7 | At most 3 pending top-ups per customer; a top-up under receipt review cannot be cancelled | limits reservation hoarding |
| P6-8 | The Admin's rejection note is shown to the customer in the Mini App and bot (labelled as such in Admin) | Q31 "علت نمایان به خریدار" |
| P6-9 | Built-in guide apps are names and generic import steps only; download links appear only when the Admin enters them | no invented URLs or schemes |

No genuinely blocking business question remained; the items above are documented defaults.

## 4. Security and financial invariants (how they are kept)

- One attempt targets one order **or** one top-up (DB CHECK); one accepted attempt per top-up
  (partial unique index); `validate_payment_insert` / `check_payment_settlement` triggers verify
  purpose, amount, buyer and top-up coherence; `protect_wallet_topup` allows a single close.
- Exact amounts come from the existing reservation space, so a top-up and an order can never share
  the same amount on the same card concurrently.
- Receipts alone never credit: crediting only follows SMS auto-match or an Admin `ACCEPT` /
  `CASH_CREDIT` decision through the existing decide-once review (two Admins cannot both decide).
- Transfers lock both users in a fixed order and both wallets, check spendable cash, and post one
  balanced journal; daily limits are checked inside the same transaction.
- F16 is not a client timer: `presented_at` is stored server-side; `/acknowledge` before the delay
  returns 409; a normal receipt without acknowledgement returns 409.
- All new tables have append/close-only guards; the downgrade refuses when Phase 6 history exists.

## 5. API and permission surface added

| Endpoint | Auth |
| --- | --- |
| `POST /customer/payment/acknowledge`, `GET /customer/payment/bank-icon`, `POST /customer/payment/late-claim`, `POST /customer/payment/late-receipt`, `POST /customer/payment/support` | payment Mini App session (`initData`) |
| `POST /admin/customer-controls/wallet` | `wallet_settings.manage` (new) |
| `POST /admin/customer-controls/checkout` | `payments.manage` |
| `GET /admin/customer-controls/configuration/{wallet,checkout}` | same as their writers |
| `GET /admin/wallet-topups`, `GET /admin/wallet-transfers` | `wallet_admin.read` |
| `POST /admin/wallet-transfers/{id}/reverse` | `wallet_admin.adjust` |

## 6. Tests (commands and results recorded in §9 of the PR / final report)

New: `test_phase6_wallet.py` (top-up quote/limits, bonus tiers, settlement, cash-credit, cancel,
review routing, SMS auto-match, transfer limits/concurrency/reversal, history), `test_phase6_api.py`
(acknowledgement gate, late claim/receipt, support handoff, bank icon, Admin RBAC),
`test_phase6_bot.py` (wallet/top-up/transfer flows, funding choice, guides incl. built-in,
payment handoff, support deep link), `test_phase6_migration.py` (upgrade/downgrade round trip,
refusal with history). Updated: earlier migration head assertions and bot/API tests that now
pass through the acknowledgement gate. Web: `apps/payment/tests/bff-security.mjs`,
`apps/admin/tests/admin-web.mjs`.

## 7. Verification matrix

| Requirement | Evidence | Status |
| --- | --- | --- |
| Q03/Q04/Q07, F03/F07 welcome + menu | existing Phase 4-A tests | Verified (local) |
| Q05, F01/F02/F12 dashboard image layout | `render_png` tests + visual check | Verified (local, rendered PNG) |
| Q09–Q11, F08 store: categories → plans → order | existing commerce tests + funding choice tests | Verified (local) |
| Q12/Q16/Q20, F10 My Services, card image, link/QR | `test_phase4b_bot.py`, `test_phase6_bot.py` | Verified (local) |
| Q21/Q22 guides | `test_phase6_bot.py` guide tests | Verified (local) |
| Q33 transfers by numeric ID | `test_phase6_wallet.py` | Verified (local) |
| Q34 tiered top-up bonus | `test_phase6_wallet.py` | Verified (local) |
| Q35 cash/bonus/combined funding | Phase 3-A tests + funding choice | Verified (local) |
| Q36 account view | `test_phase6_wallet.py` (`account_summary`) | Verified (local) |
| Q23/Q29/Q31, F06/F11/F15/F17/F19 Mini App | `test_phase6_api.py`, `test_customer_payment_sessions.py`, BFF test, headless screenshots | Verified (local browser emulation) |
| F16 acknowledgement | `test_phase6_api.py` | Verified (local) |
| Real Telegram client, real bank SMS, real PasarGuard | — | **Pending owner live execution (§8)** |

## 8. Live checks for the owner (not performed)

1. Bot in a real Telegram client: dashboard photo, store, funding choice, services card, guides.
2. Mini App opened from the bot on Android and iOS Telegram: acknowledgement countdown, copy
   buttons, receipt upload, support button returns to the bot.
3. One small real top-up and one small purchase on a test card; confirm SMS matching or manual
   review, wallet credit, notification text.
4. Enable bonus with a test tier; confirm the grant and expiry in the wallet.
5. Enable transfers with small limits; transfer between two test accounts; reverse from Admin.
6. PasarGuard: purchase/renewal on a non-production test node only after explicit approval.
