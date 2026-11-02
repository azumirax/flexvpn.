# Admin capability matrix (roadmap stage 5A)

Created 2026-11-02 from `main` `2d03103` for [roadmap stage 5](ROADMAP_20261101.md#stage-5--complete-admin-backend-api-and-bff).
Rules: [FLEXVPN_SPEC §6.2 and §6.3](../FLEXVPN_SPEC.md). This matrix supersedes the open rows of
[ADMIN_CRUD_AUDIT_20261020.md](ADMIN_CRUD_AUDIT_20261020.md); the audit keeps the per-page detail,
trigger names and test evidence of the rows that were already complete.

**Owner requirement (2026-11-02, spec §6.3).** Everything that can logically be changed, removed,
disabled, archived or restored has that control in the Admin panel. Stage 5 delivers the backend,
API and BFF; stage 6 delivers the screens. The project is not complete while a row below has an
open gap without a documented reason.

**Method.** The 235 operations of the FastAPI OpenAPI schema were listed and compared with the BFF
allow-list (`apps/admin/lib/proxy.ts`), the dedicated relays under `apps/admin/app/api/*`, the
Telegram admin quick operations ([checkpoint §1](TELEGRAM_ADMIN_QUICK_OPS_CHECKPOINT.md)) and the
typed `Settings` fields (`backend/src/flexvpn/settings.py`). Paths are relative to `/admin/`.

**Classes.**

| Class | Meaning |
| --- | --- |
| A | Plain configuration or draft without history: edit, and physical delete where it makes sense. |
| B | Record with history or dependants: edit what is safe, disable or archive, restore. No physical delete. |
| C | Financial, payment, evidence or audit record: immutable; corrected only by new, audited, balanced entries or status transitions. |
| D | System, security or infrastructure value: CLI or deployment only, with the reason. |

**Columns.** *Controls* lists the backend operations. *BFF* is ✓ when every listed operation is
allow-listed (or has a dedicated relay). *Web UI* is ✓ when a current Admin Web screen uses it;
"6" means the screen is built in stage 6 (after D3/D4). *Gap* names the stage 5 item that closes a
missing backend or BFF capability; "—" means none.

## 1. Payments and SMS

| Entity or setting | Class | Controls | BFF | Web UI | Gap |
| --- | --- | --- | --- | --- | --- |
| Banks (name, key, active) | B | `GET/POST payments/banks`, `POST payments/banks/{id}` (edit, disable, enable) | ✓ | ✓ (the key field is read-only in the UI; edit in 6) | — |
| Bank icon link | A | `POST payments/banks/{id}/icon` (set or clear) | ✓ | ✓ | — |
| Destination card: priority, eligibility, active | B | `POST payments/destinations`, `POST payments/destinations/{id}/state` | ✓ | ✓ | — |
| Destination card: holder name, card number, bank | B (number immutable; recorded correction or replacement) | `POST payments/destinations/{id}/details` (holder name, stored number reused); `POST payments/destinations/{id}/replace` (new validated number, optional bank, optional SMS route move) | ✓ | 6 | G1 done (PR-12b): old card and history kept; history in `payment_route_changes` |
| SMS devices (label, enabled, signing key) | B | `POST payments/devices`, `POST payments/devices/{id}` | ✓ | ✓ | — |
| SMS senders | B | `POST payments/senders` (create, enable, disable; bank and namespace fixed, replace by disable + create) | ✓ | ✓ | — |
| SMS parser per bank | A (versioned) | `POST payments/banks/{id}/parser` (OFF/SHADOW/AUTO, recover) | ✓ | ✓ | — |
| SMS mapping (device + SIM + account → card) | B | `POST payments/mappings`, `POST payments/mappings/{id}/state` (`expected_enabled`), `POST payments/mappings/{id}/copy` (copy or move, stored account hash) | ✓ | create and toggle ✓, copy 6 | G2 done (PR-12b) |
| Payment policy, SMS policy | A (versioned) | `POST payments/policy`, `POST payments/sms-policy` | ✓ | ✓ | — |
| Checkout acknowledgement pause | A (versioned) | `POST customer-controls/checkout` | ✓ | ✓ | — |
| Payment reviews and decisions, receipts, late claims | C | `POST payments/reviews/{id}/decision`; receipt relay | ✓ | ✓ | — |
| Unmatched credits | C | `POST payments/unmatched-credits/{id}/notes`, `/reconcile` | ✓ | ✓ | — |
| SMS events and processing | C | read only; `GET payments/sms/{id}/raw` deliberately not proxied (privacy, roadmap §9) | partly, by design | ✓ | — |
| Accepted payments, journal entries and lines | C | read only; corrections are reversal or adjustment entries | ✓ | ✓ | — |

## 2. Wallets, promotions, referrals, refunds

| Entity or setting | Class | Controls | BFF | Web UI | Gap |
| --- | --- | --- | --- | --- | --- |
| Manual wallet adjustment (cash or promotional grant, zeroing) | C | `POST customer-controls/wallet-adjustments`; `POST customer-controls/wallet-adjustments/{event}/reverse` (G5) | ✓ | grant ✓, reversal 6 | G5 done (PR-12a): one grant reversed exactly as a new balanced entry |
| Promotional grants | C | `GET customer-controls/promotional-grants/{id}` | ✓ | ✓ | covered by G5 |
| Wallet settings (top-up, bonus, transfer) | A (versioned) | `POST customer-controls/wallet` | ✓ | ✓ | — |
| Wallet transfers | C | `POST wallet-transfers/{id}/reverse` | ✓ | ✓ | — |
| Wallet top-up requests | C | read only (expire automatically) | ✓ | ✓ | — |
| Discount codes | A/B (policy revisions kept) | `POST customer-controls/discounts` (create, edit, disable, enable) | ✓ | ✓ | — |
| Referral rate | A (versioned) | `POST customer-controls/referral-rate` | ✓ | ✓ | — |
| Referral relationships and commissions | C | read only | ✓ | ✓ | — |
| Refund policy | A (versioned) | `POST refunds/policy` | ✓ | ✓ | — |
| Refund cases (review, payout, claimed card) | C | `POST refunds`, `/{id}/review`, `/payout-paid`, `/claimed-card` | ✓ | ✓ | — |
| Refund receipts | C | `GET refunds/{id}/receipts`, `GET refunds/{id}/receipts/{receipt}` (relay `app/api/refund-receipts`) | ✓ | 6 | G12 done (PR-14) |
| Gift orders | C | `GET gifts`, `GET gifts/{id}` (`purchaser_user_id`, `beneficiary_user_id` filters) | ✓ | 6 | G13 done (PR-14) |
| Reseller eligibility and special prices | B / A (revisions) | `POST resellers/{id}`, `POST reseller-prices/{id}` | ✓ | ✓ | — |

## 3. Catalog, inventory, providers, services

| Entity or setting | Class | Controls | BFF | Web UI | Gap |
| --- | --- | --- | --- | --- | --- |
| Categories (name, description, order) | B | create, `/{id}/details`, `/{id}/state` (available, disabled, archived) | ✓ | ✓ | — (archive is a final retire state, roadmap §9 G11; disable is the reversible state) |
| Products / plans (name; category fixed) | B | create, `/{id}/details`, `/{id}/state` (`expected_state`) | ✓ | ✓ | — (same G11 reason) |
| Plan versions (price, traffic, duration, cost, profile) | A (immutable versions) | `POST catalog/products/{id}/versions`, `/selection` | ✓ | ✓ | — |
| Inventory (enable, add, remove free units) | A/B | `POST inventory/{id}` | ✓ | ✓ | — |
| Provider connections | B | create, `/{id}/details` (name, origin, enabled); key rotation CLI | ✓ | ✓ | — (key: class D) |
| Provider groups | D | mirrored from the panel, `/groups/refresh` | ✓ | ✓ | — |
| Provisioning profiles | B | `POST provisioning-profiles`, `PUT provisioning-profiles/{id}` | ✓ | ✓ | — |
| Provider operations | C | `GET providers/operations`, `GET providers/operations/{id}/history` | ✓ | list ✓, history 6 | G12 done (PR-14) |
| Legacy provider mappings, trial policies and grants | C (superseded by profiles and test offers) | API only | — by design | — | — (P4 audit §3) |
| Services: disable / enable intent, manual service | B / C | `POST subscriptions/{id}/disable-intent`, `/enable-intent`, `POST subscriptions/manual` | ✓ | ✓ | — |
| Per-service auto-renew pause; global auto-renew | A | `POST auto-renew/{id}/pause`, `POST auto-renew/settings` | ✓ | ✓ | — |
| Service-validity rule | D (single approved value) | `POST service-validity/settings` (allow-listed, no UI by design) | ✓ | — by design | — |
| Test offers and term versions, display order | B / A | `POST test-offers`, `PUT test-offers/{id}`, `/versions` | ✓ | ✓ | — |
| Test grants and reset history | C | `GET test-grants`, `GET test-offer-resets/{id}`; resets `POST …/reset`, `…/reset-all` | ✓ | resets ✓, history 6 | G8: UI only (stage 6), no backend work |
| Orders | C | read only; corrections by refund | ✓ | ✓ | — |

## 4. Customers, support, communications, content

| Entity or setting | Class | Controls | BFF | Web UI | Gap |
| --- | --- | --- | --- | --- | --- |
| Customers | B | read; block/unblock `POST customer-controls/users/{id}/block`; assignment `POST customers/{id}/assignment` | ✓ | ✓ | — |
| Support tickets | B (status) / C (messages) | reply, attachment reply (relay), assign, priority, close, reopen | ✓ | ✓ | — |
| Support button settings | A | `POST customer-controls/support` | ✓ | ✓ | — |
| Broadcasts | C (job) | create, `POST customer-controls/broadcasts/{id}/stop` | ✓ | ✓ | — |
| Notification templates | A | `POST customer-controls/notification-templates/{event}` (edit, disable, restore default) | ✓ | ✓ | — |
| Usage and time alert thresholds | A | `POST notification-settings` | ✓ | ✓ | — |
| Bot texts and banners | A (versioned) | `POST content/texts/{slot}`, `/banners/{slot}`, preview | ✓ | ✓ | — |
| Media assets (banner, bank icon) | B | upload (relay), `POST assets/{id}/archive`, `/restore`, `/label` (`expected_label`) | ✓ | archive ✓, restore and rename 6 | G9 done (PR-14) |
| Brand, literal-text fix, Telegram profile sync | A (versioned) / C (sync log) | `POST brand`, `/literal-texts`, `/telegram-profile` | ✓ | ✓ | — |
| Bot appearance (Premium emoji) | A | `POST bot-appearance/master`, `/emoji/{key}`, `/emoji/{key}/reset` | ✓ | ✓ | — |
| Maintenance switch and message | A | `POST maintenance`; owner CLI `enable-bot` | ✓ | ✓ | — |
| Mandatory channels, connection guides | A | `POST customer-controls/channels`, `/guides` | ✓ | ✓ | — |
| Chat retention times (short, status, rejection) | A (versioned) | `GET/POST customer-controls/chat-retention` (sources shown); environment `FLEXVPN_CHAT_*_RETENTION_SECONDS` | ✓ | 6 | 5E done (PR-15): explicit env > panel > default |
| Whole-document `POST customer-controls/notifications` | A | API only; the panel saves one template at a time with a revision check (`notification-templates/{event}`) | — by design | — | — |

## 5. Access, audit, operations

| Entity or setting | Class | Controls | BFF | Web UI | Gap |
| --- | --- | --- | --- | --- | --- |
| Admin accounts | B | create, `POST admins/{id}/active`, `POST admins/{id}/roles`; owner protected | ✓ | ✓ | — |
| Roles and permission grants | B | `POST roles`, `POST roles/{id}` (`expected_version`); `POST roles/{id}/archive`, `/restore` (G4); `GET roles?include_archived=true` | ✓ | edit ✓, archive 6 | G4 done (PR-13): only unassigned roles, never the owner role, never deleted |
| Admin sessions | D | logout; deactivating an admin revokes its sessions; `DELETE session/{id}` stays unproxied | — by design | — | — (G14 dropped by the owner, spec §6.3) |
| Audit log | C | read (relay) | ✓ | ✓ | — |
| Backups and backup policy | B / A | create, verify, delete archive (tombstone), policy; restore CLI only | ✓ | ✓ | — (restore: class D) |
| Reports and exports | D (export trail C) | read, export relay | ✓ | ✓ | — |
| Overview, workboard, search, business KPIs | D | read only | ✓ | ✓ | — |

## 6. Environment and CLI only (class D)

| Value | Reason it stays out of the panel |
| --- | --- |
| Database, Redis, private storage, backup root and size, `pg_bin_dir`, config file | Infrastructure; a wrong value stops the service. |
| `FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN`, provider API keys, SMS device signing secrets at rest | Secrets (AGENTS.md rule 1); device keys are set once per device in the panel and never shown. |
| `FLEXVPN_ADMIN_SESSION_ORIGINS`, admin session lifetime, Telegram `initData` maximum age, customer payment session lifetime | Security controls of the authentication model (spec §6, AGENTS.md rule 3). |
| `FLEXVPN_PROVIDER_MUTATIONS_ENABLED` | Safety switch for live provider changes (AGENTS.md rule 18). |
| `FLEXVPN_REPORT_EXPORT_MAX_ROWS` | Server resource bound. |
| Matching and quoting constants (`PRIOR_PAYER_SECONDS`, `MAX_UPLIFT_TOMAN`, heartbeat thresholds) | Approved policy (spec §4.3, §4.4); changing them is a policy change, not a setting. |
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

