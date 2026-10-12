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
| Welcome + main menu | Existing (Phase 4-A); direct «شارژ کیف پول» entry added when top-up is enabled | `routers/start.py`, `routers/common.py` | verified customer |
| Dashboard image: wallet RIGHT, active services CENTER, referrals LEFT | Implemented (dependency-free PNG, Persian digits, light London Blue) | `telegram_bot/dashboard.py` | — |
| Store: categories → plans → order | Existing; funding choice added | `routers/commerce.py` (`payf:`) | backend quote |
| Funding choice cash / bonus / combined / none | Implemented; only options with balance shown; stale choice refused | `commerce.py`, `domain.payment_handoff` | order owner, pending order only |
| My Services: states, usage bar, remaining time, link, copy, QR, renewal, auto-renew, rotate, delete | Existing actions kept; card image + richer text added | `routers/services.py` | backend service state |
| Connection guides | Admin guides first; built-in Android v2rayNG/HAPP, iOS Streisand/HAPP, Windows NetMod, macOS Streisand/HAPP when the Admin has not configured that platform, on both the main-menu guides and the service link screen. Copy link + http(s) downloads only; **no custom URL schemes, no invented links** | `telegram_bot/guides.py`, `customer.py` (`guide:`), `services.py` (`svc-gd:`) | membership |
| Free trial | Existing test offer; details screen + claim result with «سرویس‌های من» | `routers/customer.py` | existing stale checks |
| Wallet: balances, history (paged), held cash | Implemented | `routers/wallet.py`, `customer_wallet.history` | owner |
| Direct top-up (card-to-card) | Implemented end to end: amount presets / custom → confirm → Mini App → review/SMS → credit; abandoned requests expire after the late-payment window | `customer_wallet.py`, `payment_settlement.settle_topup`, `expire_abandoned_topups` | top-up enabled; max 3 pending |
| Tiered top-up bonus | Implemented, **disabled by default, no built-in values** | `WalletConfiguration.bonus_for` | `wallet_settings.manage` |
| Transfers by numeric Telegram ID | Implemented, cash only, **disabled by default**, per-transfer min/max, rolling 24 h count and optional sum | `customer_wallet.create_transfer` | transfer enabled; recipient must exist and be active |
| Transfer reversal | Implemented, Admin only, only while the recipient still holds the cash | `POST /admin/wallet-transfers/{id}/reverse` | `wallet_admin.adjust` |
| Referrals, account | Existing referrals; account summary (services, purchases, payments, referrals) added | `customer.py` | owner |
| Payment-only Mini App | Implemented: purpose/title, exact amount + copy, card + copy, bank icon, countdown, receipt upload, pending/accepted/cash-credited/rejected (reason)/expired, late payment, refresh, support | `apps/payment/app/page.tsx` | Telegram `initData` session |
| F16 pre-payment acknowledgement | Implemented: 5 s, until 2 successful payments (both Admin-set); timer enforced server-side at receipt ingress | `checkout_experience.py` | `payments.manage` to configure |
| Payment support handoff | Implemented: one-hour opaque token → bot opens a payment ticket linked to the attempt; Admin sees the payment context | `/customer/payment/support`, `/start pay_<token>` | ticket shows payment only with `payment_review.read` |
| Admin settings | `/wallet-settings` (wallet + checkout sections), `/wallet-activity` (top-ups, transfers, reversal) | `apps/admin` | `wallet_settings.manage`, `payments.manage`, `wallet_admin.read/adjust` |

## 3. Owner-approved decisions (final, approved 2026-10-12)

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

All nine were explicitly approved by the owner on 2026-10-12 and are final; the final audit (§9) verified each without changing it.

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
refusal with history, settled order across 0023↔0024), `test_phase6_audit.py` (final-audit
regressions: top-up expiry, races, duplicate SMS, ledger balance). Updated: earlier migration head assertions and bot/API tests that now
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

## 9. Final audit (2026-10-12)

Source of truth: the owner's original 23-section Phase 6 prompt (recovered verbatim from the
implementation session transcript), AGENTS.md, FLEXVPN_SPEC.md, the traceability register and the
owner-approved decisions P6-1…P6-9. Every row below was checked in code (handler → domain →
database), not only by the presence of a button or endpoint.

### 9.1 Defects found and fixed

| # | Severity | Defect | Fix | Regression test |
| --- | --- | --- | --- | --- |
| D1 | High (P6-7, reliability) | An abandoned top-up stayed `pending` forever after its payment window, so three abandoned requests blocked further top-ups until manually cancelled | New terminal status `expired`; `expire_abandoned_topups` (payment maintenance, every 30 s) closes a pending request only when no attempt is live, no review is undecided, every receipt has a decided review and the late-claim window has passed (never-paid requests: after 1 h). Indexes `ix_topup_pending`, `ix_attempt_topup_time` added | `test_phase6_audit.py::test_abandoned_topups_expire_only_when_nothing_can_still_pay`, `test_concurrent_topup_creation_respects_the_open_cap` |
| D2 | Medium (P6-6, reliability) | Two concurrent first loads of the Mini App could both insert the acknowledgement row; one failed with a primary-key error (HTTP 500) | `INSERT … ON CONFLICT DO NOTHING`, then read the single row | `test_concurrent_checkout_loads_start_one_reading_timer` |
| D3 | High (P6-5, confirmation integrity) | An older «تأیید انتقال» button executed the amount most recently typed, not the amount it showed | The confirmation nonce is stored with the amount; any other nonce is refused | `test_stale_transfer_confirm_never_executes_a_newer_amount` |
| D4 | Medium (§4) | No direct «شارژ کیف پول» main-menu action (only inside «کیف پول») | Main-menu entry shown only when top-up is enabled (reuses the `payment` emoji key with fallback) | `test_main_menu_offers_direct_wallet_charge_only_when_enabled` |
| D5 | Medium (P6-9, §8) | The main-menu «آموزش اتصال» screen ignored the built-in fallback (showed "no guide" without Admin guides) | Shared `telegram_bot/guides.py` used by both guide screens; built-in text without links | `test_guides_menu_offers_builtin_apps_when_admin_configured_none` |
| D6 | Low (§7) | An active service with no traffic left was shown only as «فعال» | Presentation-only «حجم تمام شده» state and hint (lifecycle unchanged) | `test_exhausted_and_lapsed_states_are_explained` |
| D7 | Medium (§12, Mini App) | A mid-payment session expiry showed a small error under still-visible payment details with no recovery path; expired text named a bot button that top-ups do not have | Any 401 switches to a full-page "session ended — reopen from the bot" state; generic expired wording | Browser emulation (session, rejected, expired screens); BFF test |
| D8 | High (operations) | Deployment manual: a new `FLEXVPN_DB_PASSWORD` silently fails on an existing volume; payments could change between backup and migration; "app-only rollback" would run old code on the 0024 schema; maintenance was enabled after a restore | Rewritten upgrade (maintenance → stop → backup → migrate) and three explicit rollback paths with the data-loss warning; `ALTER ROLE` step; session-lifetime variable passed in the compose example | Manual review; `docker compose config` |

Earlier in this phase (before the audit) a closed rejected payment still showed the card and
amount; that was fixed before PR #29 was opened and re-verified here.

Migration note: 0024 was edited in place (status `expired`, guard, two indexes) because it has
never been released or installed (PR #29 is unmerged). A database created from the earlier
0024 body must be recreated; CI and fresh installs are unaffected.

### 9.2 Owner-approved decisions — audit result

| ID | Result | Evidence |
| --- | --- | --- |
| P6-1 exact credit | Verified: cash = attempt's frozen `expected_amount_rial` (base + uplift); credit only after SMS auto-match (timely receipt required) or Admin ACCEPT through decide-once review; DB trigger requires a TOPUP payment to credit exactly its quote to cash; one accepted attempt per top-up (unique index); duplicate/repeated SMS and concurrent reviewers credit once | `test_topup_manual_accept_credits_cash_and_frozen_bonus_once`, `test_topup_sms_auto_settlement`, `test_duplicate_and_repeated_sms_never_credit_a_topup_twice`, `test_concurrent_reviewers_credit_topup_once`, `test_database_refuses_topup_credit_without_payment` |
| P6-2 highest tier | Verified: highest reached tier only, integer floor (`amount × bps // 10000`), optional cap, optional expiry, disabled/empty → 0, duplicate thresholds and invalid values rejected, frozen per request (later settings never rewrite it), one grant per top-up (DB unique + coherence trigger); Python ints and BIGINT columns bound the arithmetic | `test_wallet_configuration_defaults_off_and_requires_explicit_values`, manual-accept test (settings change after request) |
| P6-3 promotional only | Verified: bonus is a `PromotionalGrant` (`topup_bonus`) on the promotional wallet; transfers debit cash only; refunds/withdrawals do not exist for promotional credit; the existing source-agnostic expiry batch expires it; ledger entries balance | `test_topup_and_transfer_journals_balance_and_bonus_stays_promotional`, `test_transfer_cash_only_with_limits_and_audit` |
| P6-4 CASH_CREDIT | Verified: requires `payment_review.cash_credit`; closes the top-up as `cash_credited`, credits the verified actual amount, never a bonus (trigger: grant only when `credited`); decide-once; audited; customer notified | `test_topup_cash_credit_closes_without_bonus_and_second_accept_fails` |
| P6-5 transfers / reversal | Verified, plus D3: numeric ID, active unblocked recipient, sender ≠ recipient, cash-only spendable check, one balanced journal, users then wallets locked in sorted order, Admin limits off by default, reversal needs `wallet_admin.adjust` (GLOBAL), once only (DB guard), only while the recipient still holds the cash, audited | `test_concurrent_transfers_never_overspend`, `test_admin_reversal_only_when_recipient_still_holds_cash`, `test_reversal_racing_recipient_spending_never_overdraws`, `test_transfer_reversal_endpoint_requires_adjust_permission` |
| P6-6 acknowledgement | Verified, plus D2: defaults 5 s / 2, both Admin-set; DB time; acknowledge before the delay → 409 and the DB trigger refuses it; normal receipt without acknowledgement → 409; counts only accepted bank payments; never a settlement condition | `test_receipt_requires_server_timed_acknowledgement`, `test_acknowledgement_reading_time_threshold_and_settings`, `test_acknowledgement_disabled_or_threshold_reached` |
| P6-7 three pending | Verified after D1: cap checked under the pipeline lock and user row lock (concurrent requests cannot exceed it); no cancel while a receipt is under review; cancel releases reservations; abandoned requests now expire | D1 tests, `test_topup_cancel_and_open_request_cap` |
| P6-8 rejection reason | Verified: only `REJECT` notes are exposed, only to the attempt's payer (owner-scoped queries), HTML-escaped in the bot, plain text in notifications (`parse_mode=None`), React-escaped in the Mini App; absent note → generic text | `test_topup_reject_keeps_request_and_shows_reason`, bot tests |
| P6-9 guides | Verified after D5: Admin guides first, disabled Admin platform hidden, built-in apps exactly as approved, copy-link only, no invented links or schemes, subscription link only for the caller's own service | `test_service_guide_offers_copy_and_downloads_never_custom_schemes`, `test_builtin_guides_name_approved_apps_without_links_and_respect_admin_choice`, D5 test |

### 9.3 Original 23-section requirement matrix

Status values: **Complete — Verified Locally**, **Incomplete — Implementation Required**,
**Blocked — Specific Technical Issue**, **Pending Owner Live Verification**.

| § | Requirement | Implementation path | Test evidence | Status | Limitation |
| --- | --- | --- | --- | --- | --- |
| 1 | Repository audit, no duplicate backends | Reuse map §1; top-ups ride the existing attempt/review/SMS/settlement pipeline | Code review; full suite | Complete — Verified Locally | — |
| 2 | Architecture preserved; Mini App payment-only; roles distinct | aiogram, FastAPI, PostgreSQL/Alembic, Celery, Next.js unchanged; Mini App has no catalog/wallet/service screens | `bff-security.mjs` | Complete — Verified Locally | — |
| 3 | Light London Blue RTL design, Persian, premium emoji with fallback | `dashboard.py` PNG, `apps/payment/app/globals.css`, emoji registry | PNG tests, browser screenshots | Complete — Verified Locally | Real-device rendering pending owner |
| 4 | First-time welcome, main menu (buy, services, wallet, charge, trial when eligible, referral, account, guides, support), admin-only controls | `start.py`, `common.main_menu_rows` (+D4) | `test_first_start_then_dashboard`, `test_dynamic_main_menu_labels_conditional_test_and_admin_entry`, D4 test | Complete — Verified Locally | — |
| 5 | Dashboard image: wallet right, services centre, referrals left, real data, fallback | `domain.dashboard`, `dashboard.render_png`, text fallback | `test_dashboard_and_service_card_are_deterministic_pngs` | Complete — Verified Locally | — |
| 6 | Store categories → plans → details → confirm → eligibility → funding choice → checkout → status | `commerce.py` (`payf:`/`pay:`), existing catalog/order/quote | `test_catalog_order_status_renewal_auto_renew_and_gift_purchase`, `test_funding_choice_offers_only_usable_sources` | Complete — Verified Locally | Combined funding uses the existing rule (gift credit first) |
| 7 | My Services: states incl. exhausted, usage, expiry, link, copy, QR, guides, renewal rules, rename, history, deletion, gifts, gift renewal, auto-renew off by default, no pause | `services.py` (+D6), existing lifecycle/renewal planner | `test_service_detail_lifecycle_buttons_and_trial`, `test_gift_renewal_code_screens_show_code_once_with_revoke`, renewal tests, D6 test | Complete — Verified Locally | Exhausted is presentation only (no provider change) |
| 8 | Guides: approved apps, link + QR, fallback instructions, Admin-managed, no invented schemes | `guides.py`, `customer.py`, `services.py` (+D5) | guide tests | Complete — Verified Locally | Bots cannot read the client platform, so the customer picks it; no automatic import is claimed |
| 9 | Free trial only when eligible, no duplicates, existing provisioning | existing `test_offers` + Phase 6 claim/result screens | `test_testoffer_conditional_and_stale_disable`, `test_stale_test_offer_and_membership_actions_do_not_mutate` | Complete — Verified Locally | Live provisioning pending owner |
| 10 | Wallet: cash/bonus, history, top-up end to end, transfers, no frontend balances | `wallet.py`, `customer_wallet.py`, `settle_topup` (+D1, D3) | `test_phase6_wallet.py`, `test_phase6_audit.py` | Complete — Verified Locally | Real payment pending owner |
| 11 | Tiered bonus: off by default, Admin tiers, idempotent, cash/bonus separate, history/audit | `WalletConfiguration`, `_grant_topup_bonus` | P6-2/P6-3 rows | Complete — Verified Locally | — |
| 12 | Payment-only Mini App: purpose, amount, card, bank icon, copy, countdown, receipt, states, late payment, refresh, support, errors; invariants | `apps/payment`, `customer_payment_api.py`, `payments.read_checkout` (+D7) | `test_phase6_api.py`, `test_customer_payment_sessions.py`, BFF test, screenshots | Pending Owner Live Verification | Locally complete; real Telegram WebView and real card payment are owner checks |
| 13 | 5 s acknowledgement until 2 successful payments, Admin-set, not a settlement condition | `checkout_experience.py` (+D2) | P6-6 row | Complete — Verified Locally | — |
| 14 | Referrals (one level) and account | existing referrals; `account_summary` | `test_wallet_account_referral_guides_support_and_admin_visibility`, `test_account_summary_counts_history_and_current_state` | Complete — Verified Locally | — |
| 15 | Admin controls in Flex OS: content, guides, apps, emoji, wallet, bonus, acknowledgement, payment presentation, support; RBAC/audit; reseller boundaries | `/wallet-settings`, `/wallet-activity`, existing `/content`, `/guides`, `/emoji`, `/banks`, `/finance-settings`, `/support-settings` | `test_wallet_settings_permissions_validation_and_audit`, `admin-web.mjs` | Complete — Verified Locally | Menu button wording is fixed in code (titles, texts, banners and emoji are editable); wallet settings use last-write-wins versions like other customer settings |
| 16 | Telegram interaction quality: callbacks, back, edits, stale buttons, duplicate taps, escaping | edited screens, nonces, `fallback` router (+D3) | `test_callback_ids_are_bounded_and_malformed_rejected`, `test_order_intents_use_per_render_nonce_and_reject_nonce_free_callbacks`, `test_stale_buttons_free_text_and_errors_get_safe_answers` | Complete — Verified Locally | — |
| 17 | Earlier rules unchanged (manual Admin creation never debits wallet, renewal, refunds, Q-T1/2/3, reseller isolation) | no change to those modules | `test_free_service_self_and_other_without_any_financial_effect`, `test_scoped_manual_creation_service_views_and_zero_wallet`, full suite | Complete — Verified Locally | — |
| 18 | Real implementation, no previews | real handlers and persistence only | code review | Complete — Verified Locally | — |
| 19 | Efficient execution | process requirement | — | Complete — Verified Locally | — |
| 20 | Testing and regression protection | full backend suite, web tests/builds, migrations | §9.4 | Complete — Verified Locally | Live tests pending owner (§8) |
| 21 | GitHub workflow: existing branch, PR, no merge, no force push | PR #29 on `feat/phase6-stage-a-customer-preview` | CI runs | Complete — Verified Locally | Merge is the owner's decision |
| 22 | Definition of done | this matrix | — | Pending Owner Live Verification | Items 14/19/24 of §22 are owner live checks by definition |
| 23 | Final delivery report | PR description, this document, `DEPLOYMENT_MANUAL.md` | — | Complete — Verified Locally | — |

### 9.4 Validation (this audit)

All local, isolated (PostgreSQL 16 test databases, Redis, mocked Telegram/provider/SMS):

| Check | Command | Result |
| --- | --- | --- |
| Backend full suite | `uv run pytest -q` | **1526 passed, 0 failed** (3 warnings from existing code; previous run 1515, main baseline 1478) |
| Phase 6 focused | `pytest tests/test_phase6_*.py` | wallet 18, audit 6, bot 15, API 6, migration 3 — all pass |
| Lint / format / types | `ruff check .`, `ruff format --check .`, `mypy src` | clean (139 source files) |
| Migrations | empty DB: upgrade → `alembic check` → downgrade base → upgrade → check; 0023↔0024 with a settled order; guarded refusal | pass |
| Web | `npm run lint`, `npm run typecheck`, `npm run build`, payment `test:bff`, admin `test` | pass |
| Browser emulation | headless Chromium, 390×844: gate, awaiting, review, expired, rejected (closed), accepted, session-expired | reviewed |
| Concurrency / idempotency | concurrent top-up creation (6 vs cap 3), concurrent reviewers, duplicate and repeated SMS, concurrent transfers, reversal vs spending, concurrent acknowledgement loads | pass |

Known environment-dependent test behaviour: `test_phase4a_audit.py` fails when run after
`test_phase4b_bot.py` in one process (bot routers attached twice); the same failure reproduces on
`main` and does not occur in the suite's normal order. GitHub CI results are recorded in the PR.

### 9.5 Verdict

**Phase 6 Development Complete — Pending Owner Live Verification.** Every applicable
implementation requirement is implemented and verified locally, all defects found by the audit
are fixed with regression tests, and what remains requires the owner's server, Telegram clients,
bank card/SMS and PasarGuard test node (§8). Nothing has been tested live; automated tests do not
prove production behaviour.
