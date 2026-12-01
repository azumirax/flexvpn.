# Admin capability matrix (roadmap stage 5A)

Created 2026-11-02 from `main` `2d03103` for [roadmap stage 5](archive/ROADMAP_20261101.md#stage-5--complete-admin-backend-api-and-bff).
Rules: [FLEXVPN_SPEC §6.2 and §6.3](../FLEXVPN_SPEC.md). This matrix supersedes the open rows of
[ADMIN_CRUD_AUDIT_20261020.md](archive/ADMIN_CRUD_AUDIT_20261020.md); the audit keeps the per-page detail,
trigger names and test evidence of the rows that were already complete.

**Owner requirement (2026-11-02, spec §6.3).** Everything that can logically be changed, removed,
disabled, archived or restored has that control in the Admin panel. Stage 5 delivers the backend,
API and BFF; stage 6 delivers the screens. The project is not complete while a row below has an
open gap without a documented reason.

**Method.** The 235 operations of the FastAPI OpenAPI schema were listed and compared with the BFF
allow-list (`apps/admin/lib/proxy.ts`), the dedicated relays under `apps/admin/app/api/*`, the
Telegram admin quick operations ([checkpoint §1](archive/TELEGRAM_ADMIN_QUICK_OPS_CHECKPOINT.md)) and the
typed `Settings` fields (`backend/src/flexvpn/settings.py`). Paths are relative to `/admin/`.

**Classes.**

| Class | Meaning |
| --- | --- |
| A | Plain configuration or draft without history: edit, and physical delete where it makes sense. |
| B | Record with history or dependants: edit what is safe, disable or archive, restore. No physical delete. |
| C | Financial, payment, evidence or audit record: immutable; corrected only by new, audited, balanced entries or status transitions. |
| D | System, security or infrastructure value: CLI or deployment only, with the reason. |

**Columns.** The class says which controls a row must have (A: edit, delete where it makes sense;
B: edit what is safe, disable or archive, restore; C: no edit or delete, corrections only; D: none
in the panel). *Controls* lists the backend operations. *BFF* is ✓ when every listed operation is
allow-listed (or has a dedicated relay). *Web UI* is ✓ when a current Admin Web screen uses it;
"6" means the screen is built in stage 6 (after D3/D4); each such control is specified in
[ADMIN_STAGE6_CONTROLS.md](archive/ADMIN_STAGE6_CONTROLS.md) (API, permission, behavior, acceptance).
*Gap* names the stage 5 item and PR that closed a missing backend or BFF capability; "—" means
none. *Permission · audit*: R = read, W = write permission, then the audit action recorded for a
change. Validation lives in the backend input models (bounds, formats, `expected_*` stale
checks returning 409); the CRUD audit §2 keeps the per-row detail and test evidence.

## 1. Payments and SMS

| Entity or setting | Class | Controls | BFF | Web UI | Gap | Permission · audit |
| --- | --- | --- | --- | --- | --- | --- |
| Banks (name, key, active) | B | `GET/POST payments/banks`, `POST payments/banks/{id}` (edit, disable, enable) | ✓ | ✓ (the key field is read-only in the UI; edit in 6) | — | W `payments.manage` · `bank.saved` |
| Bank icon link | A | `POST payments/banks/{id}/icon` (set or clear) | ✓ | ✓ | — | W `payments.manage` · `bank.saved` |
| Destination card: priority, eligibility, active | B | `POST payments/destinations`, `POST payments/destinations/{id}/state` | ✓ | ✓ | — | W `payments.manage` (+ Idempotency-Key on create) · `destination.saved` |
| Destination card: delete or archive, restore (Issue #78 R1) | B | `GET payments/destinations/{id}/removal`, `POST …/remove` (`expected_outcome`), `POST …/restore` (stays inactive); `GET payments/banks?include_archived=true` | ✓ | ✓ (filter «بایگانی») | Issue #78 PR 1 (`0038`): delete only without payment history, else archive | W `payments.manage`; reason + Idempotency-Key · `destination.deleted` / `.archived` / `.restored` |
| Destination card: holder name, card number, bank | B (number immutable; recorded correction or replacement) | `POST payments/destinations/{id}/details` (holder name, stored number reused); `POST payments/destinations/{id}/replace` (new validated number, optional bank, optional SMS route move) | ✓ | ✓ (Issue #78 R2) | G1 done (PR-12b): old card and history kept; history in `payment_route_changes` | W `payments.manage`; route move also `sms.manage`; reason + Idempotency-Key · `destination.corrected` / `destination.replaced` + `payment_route_changes` |
| SMS devices (label, enabled, signing key) | B | `POST payments/devices`, `POST payments/devices/{id}` | ✓ | ✓ | — | R `sms.read` · W `sms.manage` · `sms.configured` |
| SMS device: delete or archive, re-enroll (Issue #78 R3) | B | `GET payments/devices/{id}/removal`, `POST …/remove`, `POST …/restore` (new signing key required); `GET payments/devices?include_archived=true` | ✓ | ✓ | Issue #78 PR 1: delete only a phone that never connected | W `sms.manage`; reason + Idempotency-Key · `sms.deleted` / `.archived` / `.restored` |
| SMS senders | B | `POST payments/senders` (create, enable, disable; bank and namespace fixed, replace by disable + create) | ✓ | ✓ | — | R `sms.read` · W `parsers.manage` · `sms.configured` |
| SMS parser per bank | A (versioned) | `POST payments/banks/{id}/parser` (OFF/SHADOW/AUTO, recover; an archived parser comes back only in SHADOW or OFF) | ✓ | ✓ | — | R `sms.read` · W `parsers.manage` · `parser.configured` / `parser.restored` |
| SMS parser: delete or archive (Issue #78 R4) | B | `GET payments/banks/{id}/parser/removal`, `POST …/parser/remove` | ✓ | ✓ | Issue #78 PR 1: delete (with senders) only without SMS events, else OFF and archived | W `parsers.manage`; reason + Idempotency-Key · `parser.deleted` / `.archived` |
| SMS mapping (device + SIM + account → card) | B | `POST payments/mappings`, `POST payments/mappings/{id}/state` (`expected_enabled`), `POST payments/mappings/{id}/copy` (copy or move, stored account hash) | ✓ | ✓ (copy/move: Issue #78) | G2 done (PR-12b) | R `sms.read` · W `sms.manage`; copy/move reason + Idempotency-Key · `sms.configured` + `payment_route_changes` |
| SMS mapping: delete or archive (Issue #78 R5) | B | `GET payments/mappings/{id}/removal`, `POST …/remove`; saving the same route again restores it; `GET payments/mappings?include_archived=true` | ✓ | ✓ | Issue #78 PR 1: delete only without route change or matched SMS | W `sms.manage`; reason + Idempotency-Key · `sms.deleted` / `.archived` / `.restored` |
| Payment policy, SMS policy | A (versioned) | `POST payments/policy`, `POST payments/sms-policy` | ✓ | ✓ | — | W `payments.manage` / `sms.manage` · `payment_policy.published` / `sms.configured` |
| Checkout acknowledgement pause | A (versioned) | `POST customer-controls/checkout` | ✓ | ✓ | — | W `payments.manage` · `customer.configured` |
| Payment reviews and decisions, receipts, late claims | C | `POST payments/reviews/{id}/decision`; receipt relay | ✓ | ✓ | — | R `payment_review.read` · W `payment_review.accept` / `.reject` / `.cash_credit` · `review.decided` |
| Unmatched credits | C | `POST payments/unmatched-credits/{id}/notes`, `/reconcile` | ✓ | ✓ | — | R `sms.read` · W `payment_review.cash_credit` · `sms_credit.reconciled` / `.noted` |
| SMS events and processing | C | read only; `GET payments/sms/{id}/raw` deliberately not proxied (privacy, roadmap §9) | partly, by design | ✓ | — | R `sms.read` · read only |
| Accepted payments, journal entries and lines | C | read only; corrections are reversal or adjustment entries | ✓ | ✓ | — | R `payment_review.read` / `wallet_admin.read` · read only |

## 2. Wallets, promotions, referrals, refunds

| Entity or setting | Class | Controls | BFF | Web UI | Gap | Permission · audit |
| --- | --- | --- | --- | --- | --- | --- |
| Manual wallet adjustment (cash or promotional grant, zeroing) | C | `POST customer-controls/wallet-adjustments`; `POST customer-controls/wallet-adjustments/{event}/reverse` (G5) | ✓ | grant ✓, reversal 6 | G5 done (PR-12a): one grant reversed exactly as a new balanced entry | W `wallet_admin.adjust` / `promotional.grant`; reason + Idempotency-Key · `customer.controlled` |
| Promotional grants | C | `GET customer-controls/promotional-grants/{id}` | ✓ | ✓ | covered by G5 | R `promotional.read` · read only |
| Wallet settings (top-up, bonus, transfer) | A (versioned) | `POST customer-controls/wallet` | ✓ | ✓ | — | W `wallet_settings.manage` · `customer.configured` |
| Wallet transfers | C | `POST wallet-transfers/{id}/reverse` | ✓ | ✓ | — | R `wallet_admin.read` · W `wallet_admin.adjust` · `customer.controlled` |
| Wallet top-up requests | C | read only (expire automatically) | ✓ | ✓ | — | R `wallet_admin.read` · read only |
| Discount codes | A/B (policy revisions kept) | `POST customer-controls/discounts` (create, edit, disable, enable) | ✓ | ✓ | — | R `discounts.read` · W `discounts.manage` · `promotion.*` |
| Referral rate | A (versioned) | `POST customer-controls/referral-rate` | ✓ | ✓ | — | R `referral.read` · W `referral.manage` · audited |
| Referral relationships and commissions | C | read only | ✓ | ✓ | — | R `referral.read` · read only |
| Refund policy | A (versioned) | `POST refunds/policy` | ✓ | ✓ | — | R `refunds.read` · W `refunds.policy.manage` · audited |
| Refund cases (review, payout, claimed card) | C | `POST refunds`, `/{id}/review`, `/payout-paid`, `/claimed-card` | ✓ | ✓ | — | R `refunds.read` · W `refunds.review` / `refunds.payout` · `refund.*` (card read audited) |
| Refund receipts | C | `GET refunds/{id}/receipts`, `GET refunds/{id}/receipts/{receipt}` (relay `app/api/refund-receipts`) | ✓ | 6 | G12 done (PR-14) | R `refunds.read` + `payment_review.read` · read only (no-store relay) |
| Gift orders | C | `GET gifts`, `GET gifts/{id}` (`purchaser_user_id`, `beneficiary_user_id` filters) | ✓ | 6 | G13 done (PR-14) | R `gifts.read` · read only |
| Reseller eligibility and special prices | B / A (revisions) | `POST resellers/{id}`, `POST reseller-prices/{id}` | ✓ | ✓ | — | R `resellers.read` · W `resellers.manage` · `reseller.changed` / `reseller_price.set` |

## 3. Catalog, inventory, providers, services

| Entity or setting | Class | Controls | BFF | Web UI | Gap | Permission · audit |
| --- | --- | --- | --- | --- | --- | --- |
| Categories (name, description, order) | B | create, `/{id}/details`, `/{id}/state` (available, disabled); `GET catalog/categories/{id}/removal`, `POST …/remove`, `POST …/restore` (to disabled); `include_archived` | ✓ | ✓ | G11 decided (spec §6.4) and built in Issue #78 PR 2 (`0039`): delete when empty, else archive; restore to disabled | R `catalog.read` · W `catalog.manage` · `category.*` |
| Products / plans (name, category) | B | create, `/{id}/details`, `/{id}/state` (`expected_state`); `POST catalog/products/{id}/category` (`expected_category_id`); `GET …/removal`, `POST …/remove`, `POST …/restore` (to disabled, after its category); `include_archived` | ✓ | ✓ | G11 built in Issue #78 PR 2: delete only without versions or history, else archive | R `catalog.read` · W `catalog.manage` · `product.*` |
| Plan versions (price, traffic, duration, cost, profile) | A (immutable versions) | `POST catalog/products/{id}/versions`, `/selection`; `GET catalog/versions/{id}/removal`, `POST …/remove` (Issue #78 R8); `versions?include_archived=true` | ✓ | ✓ | Issue #78 PR 2: delete a never-used version, else archive; the current one is withdrawn first; no version restore (pre-filled republish) | R `pricing.read` · W `pricing.manage` (+ `providers.manage` for a profile) · `version.*` |
| Inventory (enable, add, remove free units) | A/B | `POST inventory/{id}` | ✓ | ✓ | — | R `inventory.read` · W `inventory.manage` · inventory event |
| Provider connections | B | create (server secret slot), `/{id}/details` (name, enabled; origin only while unused); `POST …/endpoint` (Operation A, same-panel proof); `GET …/cutover`, `POST …/primary` (Operation B); `GET …/removal`, `POST …/remove`, `POST …/restore`; `GET providers/secret-slots`; key per slot via CLI | ✓ | ✓ | Issue #78 PR 4 (`0041`): one connection for new services, legacy connections without renewal | R `providers.read` · W `providers.manage`; reason + Idempotency-Key · `provider.*` |
| Plan copy to a new panel | A | `GET providers/connections/{id}/plan-copies`, `POST providers/plan-copies` (new disabled products, one per source version and profile) | ✓ | ✓ | Issue #78 PR 4 | W `providers.manage` + `catalog.manage` + `pricing.manage` · `product.copied` |
| Cutover delivery review (paid orders of the previous panel) | C (original order immutable) | `GET providers/cutover-holds`, `POST …/{order}/deliver` (one manual service on the new panel, linked), `POST …/{order}/release` (refund path) | ✓ | ✓ | Issue #78 PR 4 | W `providers.manage` (+ `subscriptions.manage` to deliver) · `fulfillment.*` |
| Provider groups | D | mirrored from the panel, `/groups/refresh` | ✓ | ✓ | — | R `providers.read` · W `providers.manage` (refresh) |
| Provisioning profiles | B | `POST provisioning-profiles`, `PUT provisioning-profiles/{id}` | ✓ | ✓ | — | R `providers.read` · W `providers.manage` · audited |
| Provider operations | C | `GET providers/operations`, `GET providers/operations/{id}/history` | ✓ | list ✓, history 6 | G12 done (PR-14) | R `providers.read` · read only |
| Legacy provider mappings | C (superseded by profiles and test offers) | API only | — by design | — | — (P4 audit §3); the old trial-policy APIs were removed (spec §6.6) | `providers.*` · not exposed |
| Services: disable / enable intent, manual service | B / C | `POST subscriptions/{id}/disable-intent`, `/enable-intent`, `POST subscriptions/manual` | ✓ | ✓ | — | R `subscriptions.read` · W `subscriptions.manage` / `subscriptions.manual_free` (scoped) · `subscription.*` |
| Per-service auto-renew pause; global auto-renew | A | `POST auto-renew/{id}/pause`, `POST auto-renew/settings` | ✓ | ✓ | — | R `auto_renew.read` · W `auto_renew.manage` · audited |
| Service-validity rule | D (single approved value) | `POST service-validity/settings` (allow-listed, no UI by design) | ✓ | — by design | — | R `subscriptions.read` · W `subscriptions.manage` |
| Test offers and term versions, display order | B / A | `POST test-offers`, `PUT test-offers/{id}`, `/versions` | ✓ | ✓ | — | R `trials.read` · W `trials.manage` · audited |
| Test grants and reset history | C | `GET test-grants`, `GET test-offer-resets/{id}`; resets `POST …/reset`, `…/reset-all` | ✓ | resets ✓, history 6 | G8: UI only (stage 6), no backend work | R `trials.read` · W `trials.manage` (reset, reason) · audited |
| Orders | C | read only; corrections by refund | ✓ | ✓ | — | R `orders.read` · read only |

## 4. Customers, support, communications, content

| Entity or setting | Class | Controls | BFF | Web UI | Gap | Permission · audit |
| --- | --- | --- | --- | --- | --- | --- |
| Customers | B | read; block/unblock `POST customer-controls/users/{id}/block`; assignment `POST customers/{id}/assignment` | ✓ | ✓ | — | R `users.read` (scoped) · W `users.block` / `users.manage` · `customer.*` |
| Support tickets | B (status) / C (messages) | reply, attachment reply (relay), assign, priority, close, reopen | ✓ | ✓ | — | R `support_tickets.read` · W `support_tickets.manage` · `ticket.*` |
| Support button settings | A | `POST customer-controls/support` | ✓ | ✓ | — | W `support.manage` · `customer.configured` |
| Broadcasts | C (job) | create, `POST customer-controls/broadcasts/{id}/stop` | ✓ | ✓ | — | W `broadcasts.manage` · `broadcast.*` |
| Notification templates | A | `POST customer-controls/notification-templates/{event}` (edit, disable, restore default) | ✓ | ✓ | — | R `notification_settings.read` · W `notification_settings.manage` · `customer.configured` |
| Usage and time alert thresholds | A | `POST notification-settings` | ✓ | ✓ | — | R `notification_settings.read` · W `notification_settings.manage` · audited |
| Bot texts and banners | A (versioned) | `POST content/texts/{slot}`, `/banners/{slot}`, preview | ✓ | ✓ | — | W `content.manage` · `content.published` |
| Media assets (banner, bank icon) | B | upload (relay), `POST assets/{id}/archive`, `/restore`, `/label` (`expected_label`) | ✓ | archive ✓, restore and rename 6 | G9 done (PR-14) | W `content.manage` (banner) / `payments.manage` (bank icon) · `asset.*` |
| Brand, literal-text fix, Telegram profile sync | A (versioned) / C (sync log) | `POST brand`, `/literal-texts`, `/telegram-profile` | ✓ | ✓ | — | W `branding.manage` (sync: owner) · audited |
| Bot appearance (Premium emoji) | A | `POST bot-appearance/master`, `/emoji/{key}`, `/emoji/{key}/reset` | ✓ | ✓ | — | W `bot_appearance.manage` · audited |
| Maintenance switch and message | A | `POST maintenance`; owner CLI `enable-bot` | ✓ | ✓ | — | W `maintenance.manage` · `maintenance.changed` |
| Mandatory channels, connection guides | A | `POST customer-controls/channels`, `/guides` | ✓ | ✓ | — | W `channels.manage` / `guides.manage` · `customer.configured` |
| Chat retention times (short, status, rejection) | A (versioned) | `GET/POST customer-controls/chat-retention` | ✓ | 6 | 5E done (PR-15): panel > default (spec §6.6) | R `notification_settings.read` · W `notification_settings.manage` · `customer.configured` |
| Whole-document `POST customer-controls/notifications` | A | API only; the panel saves one template at a time with a revision check (`notification-templates/{event}`) | — by design | — | — | W `notification_settings.manage` |

## 5. Access, audit, operations

| Entity or setting | Class | Controls | BFF | Web UI | Gap | Permission · audit |
| --- | --- | --- | --- | --- | --- | --- |
| Admin accounts | B | create (re-adds a removed admin with new roles only), `POST admins/{id}/active`, `POST admins/{id}/roles`; `GET admins/{id}/removal`, `POST admins/{id}/remove` (logical removal, Issue #78 R11); `GET admins?state=removed`; owner, self and stronger admins protected | ✓ | ✓ | Issue #78 PR 3 (`0040`): removal revokes sessions and roles, releases customers and open tickets with audit; no physical delete | R `admins.read` · W `admins.manage`; reason + Idempotency-Key · `admin.*` |
| Roles and permission grants | B | `POST roles`, `POST roles/{id}` (`expected_version`); `POST roles/{id}/archive`, `/restore` (G4); `GET roles?include_archived=true` | ✓ | ✓ (archive/restore and select all: Issue #78 PR 3) | G4 done (PR-13): only unassigned roles, never the owner role, never deleted | R `roles.read` · W `roles.manage` + authority over the grants · `role.*` |
| Admin sessions | D | logout; deactivating an admin revokes its sessions; `DELETE session/{id}` stays unproxied | — by design | — | — (G14 dropped by the owner, spec §6.3) | own session · unchanged |
| Audit log | C | read (relay) | ✓ | ✓ | — | R `audit.read` · append-only |
| Backups and backup policy | B / A | create, verify, delete archive (tombstone), policy; restore CLI only | ✓ | ✓ | — (restore: class D) | R `backups.read` · W `backups.manage` · `backup.*` |
| Reports and exports | D (export trail C) | read, export relay | ✓ | ✓ | — | family read permission; `reports.export` · `report.exported` |
| Overview, workboard, search, business KPIs | D | read only | ✓ | ✓ | — | per-section read permission · read only |

## 6. Environment and CLI only (class D)

| Value | Reason it stays out of the panel |
| --- | --- |
| Database, Redis, private storage, backup root and size, `pg_bin_dir`, config file | Infrastructure; a wrong value stops the service. |
| `FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN`, provider API keys, SMS device signing secrets at rest | Secrets (AGENTS.md rule 1); device keys are set once per device in the panel and never shown. |
| `FLEXVPN_ADMIN_SESSION_ORIGINS`, admin session lifetime, Telegram `initData` maximum age, customer payment session lifetime | Security controls of the authentication model (spec §6, AGENTS.md rule 3). |
| `FLEXVPN_PROVIDER_MUTATIONS_ENABLED` | Emergency stop (`0`) for live provider changes; otherwise automatic once the panel is verified (spec §6.6). |
| `FLEXVPN_REPORT_EXPORT_MAX_ROWS` | Server resource bound. |
| Matching and quoting constants (`PRIOR_PAYER_SECONDS`, `MAX_UPLIFT_TOMAN`); automatic phone and receipt limits, the fixed checkout pause (spec §6.6) | Approved policy (spec §4.3, §4.4); changing them is a policy change, not a setting. |
| Backup restore, bot re-enable fallback, provider key rotation | Recovery operations run on the server by the owner. |

## 7. Telegram admin quick operations

Every quick operation (free service, customer quick view, service enable/disable, payment
decisions, wallet cash credit, problem orders, test-offer resets, inventory, tickets, broadcasts,
emoji) calls the same domain functions and permissions as an Admin Web control listed above. No
capability exists only in the bot.

## 8. Outside this matrix

Q46 campaigns and lotteries, Q51 broadcast segments and Q63 abuse rules are not built in the
backend (spec §6.2, roadmap §9). Raw SMS browsing and manual SMS↔payment linking are excluded
(roadmap §9).

## 9. Stage 5 work derived from this matrix

| PR | Items | Merged |
| --- | --- | --- |
| PR-11 | This matrix; owner decisions in spec §6.3 | #69 |
| PR-13 | G4 | #70 |
| PR-14 | G9, G12, G13 (G8 needs no backend work) | #71 |
| PR-12a | G5 | #72 |
| PR-12b | G1, G2 | #73 |
| PR-15 | 5E chat retention settings | #74 |
| Supplement | G1/G2: a historical SMS keeps its card; undecided reviews block route moves; G2 and G4 coverage | #76 |

The matrix found no other backend or BFF gap. **Status 2026-11-02: every row has its backend,
API and BFF control or a documented reason.** Rows marked "6" are the stage 6 screen list:
card holder-name correction and card replacement (G1), mapping copy or move (G2), role
archive and restore (G4), wallet credit reversal (G5), test-grant and reset history (G8),
media restore and rename (G9), refund receipts and provider-operation history (G12), gift
orders (G13), chat retention (5E), and the bank key field.

## 10. Admin routes outside the generic BFF allow-list (verified 2026-11-02)

A check of all 234 `/admin` operations against `apps/admin/lib/proxy.ts` on the final Stage 5
code found 199 on the generic allow-list. The rest are deliberate:

| Kind | Routes | Reason |
| --- | --- | --- |
| Dedicated relays (`apps/admin/app/api/*`) | `auth/telegram`, `me`, `session/current`, `session/logout`, `audit`, `assets` upload and `assets/{id}/content`, `payments/reviews/{id}/receipts/{id}`, `refunds/{id}/receipts/{id}`, `reports/{key}/export`, `backups/{id}/download`, support attachment and attachment reply | Files, cookies or multipart bodies need their own checks (type, size, no-store) |
| Allow-listed per value | `customer-controls/configuration/{kind}` | Only the kinds the panel reads are listed |
| By design, never proxied | `payments/sms/{id}/raw`; `DELETE session/{id}`; whole-document `customer-controls/notifications`; legacy `providers/mappings*` and `trials/*`; `providers/connections/{id}/groups` (create) and `providers/groups/{id}/details` | Privacy (roadmap §9); G14 dropped (spec §6.3); per-template saves with revision checks; superseded by provisioning profiles and test offers (P4 audit §3); groups mirror the panel and are refreshed, the details route answers 410 |
| Older read APIs with a proxied equivalent | `subscriptions`, `subscriptions/{id}`, `/terms`, `/usage` (→ `services`, `services/{id}`); `customer-controls/discounts` (→ `discount-codes`); `customer-controls/wallets` (→ `wallets`); `catalog/products/{id}/current`, `catalog/versions/{id}` (→ `catalog/products/{id}`, `/versions`); `auto-renew` list (→ `auto-renew/{id}`, `auto-renew/settings`) | Same data through the panel's endpoints; no management capability is missing |

