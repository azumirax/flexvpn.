# Admin Web CRUD / manageability audit (BUG-011) — 2026-10-20

> **Update 2026-11-01.** The owner directed that every real gap be resolved (spec §6.2). G3, G6,
> G7 and G10 were merged with PR #39 (`main` `0195cca`). G1, G2, G4, G5, G8, G9, G12, G13 and
> G14 are planned in [roadmap stage 5](ROADMAP_20261101.md#stage-5--complete-admin-backend-api-and-bff),
> using the proposed safe actions below; G1, G2 and G5 wait for the owner's confirmation of those
> designs (roadmap OD-4). G11 stays intentional. The roadmap's capability matrix (stage 5A)
> supersedes the open rows of this audit.
>
> **Update 2026-11-02.** The owner approved G1, G2 and G5 and dropped G14 (spec §6.3). The open
> rows are now tracked in [ADMIN_CAPABILITY_MATRIX.md](../ADMIN_CAPABILITY_MATRIX.md).

## 1. Scope, method and legend

**Owner requirement BUG-011.** Configuration and operator-managed records that can reasonably be
changed or removed should have self-service Edit / Delete-or-Archive / Disable / Restore controls in
the Admin Web, **without erasing accounting or financial evidence**. This document lists those
capabilities. The inventory (§2) records the state found by the audit. §3 records which gaps the
same branch then fixed in a separate commit (G3, G6, G7, G10) and which are left as owner
decisions.

**Scope.** It covers every page under `apps/admin/app/**/page.tsx` (59 page files, 47 registry
sections in `apps/admin/lib/routes.ts`) and every backend admin entity behind `/admin/...`. The
backend has 230 route decorators in `backend/src/flexvpn/*.py`. After removing 2 health routes, 8
customer-payment routes, 1 SMS webhook and 1 public-brand route, about 218 admin operations remain.
Branch: `fix/live-payment-auto-approval`.

**Method (read-only).** The following were read:
- `apps/admin/lib/routes.ts`: route table, `canOpen` and `ACTION_PAGES`.
- `apps/admin/lib/proxy.ts`: the BFF allow-list. It has 98 GET, 85 POST and 2 PUT patterns. There
  are **no DELETE patterns**, so the browser cannot issue a DELETE.
- All page and component files, including `components/{role-editor,reset-panel,support-inbox,alert-thresholds}.tsx`.
- The dedicated relays under `apps/admin/app/api/*`: auth, logout, me, audit, assets, receipts,
  support attachments, backup download and report export.
- `docs/ADMIN_WEB_AUDIT_P4.md` and `docs/ADMIN_SETTINGS_REGISTER.md`.
- Every backend router file `*_api.py`, plus the domain modules they call:
  `payment_config.py`, `sms_config.py`, `catalog.py`, `inventory.py`, `test_offers.py`,
  `admin_directory.py`, `customer_controls.py`, `media_assets.py`, `backups.py`, `refunds.py`,
  `promotions.py`, `branding.py` and `renewal_settings.py`.
- DB guard triggers in `backend/src/flexvpn/migrations/versions/0002–0028`.
- For test evidence, `backend/tests/*.py` and `apps/admin/tests/admin-web.mjs`.

Line references are approximate. The working tree was being edited at the same time as this audit:
for example, `finance_admin_api.py` line numbers moved while it was being read. Function and
trigger names are the stable references, so prefer them over line numbers.

**Notation used in the table.**
- Endpoint paths are relative to `/admin/`.
- **UI** means an Admin Web control exists and calls that endpoint through the BFF.
- **API-only** means the backend endpoint exists but no Admin Web control uses it. Where it says
  "not proxied", the BFF also refuses the endpoint.
- **—** means the capability does not exist.

**Classification legend**

| Class | Meaning |
| --- | --- |
| **A** | Mutable configuration or draft. Edit is required where it makes sense. Reset/delete-draft or disable/restore is offered where supported. Version snapshots are kept. |
| **B** | Operational master entity with historical references. It can be deactivated, archived and restored safely. No physical delete while it is referenced. |
| **C** | Immutable evidence or transaction. No generic edit or delete; only status transitions, corrections and reversals. |
| **D** | System-derived or read-only metric, or an immutable security control. |

## 2. Inventory

The rows show the capability found by the audit, before the G3/G6/G7/G10 fixes; §3 gives the
current status of each gap.

| page/route | entity/config type | class | existing read/list | existing create | existing edit/update | existing disable/archive | restore/reactivate | permanent deletion permitted? | relation/dependency constraints | expected business behavior | actual UI/API capability | gap/decision | RBAC | test/evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `/` Mission Control | Operations overview signals | D | UI `GET operations/overview` (`operations_api.py::overview`) | — | — | — | — | n/a (derived) | Fails closed without one of OVERVIEW_PERMISSIONS | Truthful, read-only signals | Read-only | None | any of payment_review.read, refunds.read, orders.read, subscriptions.read, providers.read, sms.read | `test_flex_os_operations.py::test_overview_requires_session_and_includes_only_permitted_sections`; `admin-web.mjs` (Mission Control/Pulse derivation) |
| `/workboard` | Cross-queue view (orders, reviews, services, refunds, tickets) | D | UI GET of `orders`, `payments/reviews`, `services`, `refunds`, `support/tickets` | — | — | — | — | n/a | Decisions are made only on the owning page | Read-only routing view | Read-only, links to owning pages | None | any of WORKBOARD_PERMISSIONS | `admin-web.mjs` (route registry); list tests in the rows below |
| `/pulse` | System status and chat-cleanup diagnostics | D | UI `GET operations/overview`, `GET operations/chat-cleanup` (`operations_api.py::chat_cleanup`, counts only) | — | — | — | — | n/a | No chat IDs or contents exposed | Read-only | Read-only | None | OVERVIEW_PERMISSIONS; chat-cleanup needs owner or audit.read | `test_flex_os_operations.py`; `test_p5_part3_chat.py` |
| Spotlight (shell, every page) | Global search | D | UI `GET search` | — | — | — | — | n/a | Hits filtered by each read permission | Read-only | Read-only | None | per-hit read permission | `test_flex_os_operations.py::test_customer_search_is_exact_scoped_and_permission_gated`; `admin-web.mjs` (Spotlight) |
| `/business` | Business KPIs, sales series, top customers | D | UI `GET business/dashboard`, `business/sales-series`, `business/top-customers` | — | — | — | — | n/a | Settled snapshots minus refunds | Read-only | Read-only | None | business_dashboard.read | `test_phase5b3_reports.py::test_dashboard_kpis_use_settled_snapshots_and_refunds` |
| `/reports` | Report pages and CSV/XLSX exports | D (export trail C) | UI `GET reports`, `GET reports/{key}` | Export through the relay `app/api/reports/[report]/export` to `POST reports/{key}/export`; audited `report_exports` row | — | — | — | No. `protect_report_exports` (0023) | Each report family has its own read permission | Derived data; export trail immutable | Read + export | None | family read permission; reports.export | `test_phase5b3_reports.py::test_report_rows_filters_and_exports`, `::test_export_row_limit_is_explicit` |
| `/customers` | Customers (Telegram users) | B | UI `GET customers` (filters) | — (created by the bot's /start) | — (identity comes from Telegram) | Block on the detail page | Unblock on the detail page | No (no endpoint) | Referenced by orders, ledger, services | Never deleted | Read-only list | None | users.read (own/global scope) | `test_admin_core.py::test_scoped_admin_sees_only_assigned_customers` |
| `/customers/[id]` | Customer block | B (status) | UI `GET customers/{id}`; `GET customer-controls/users/{id}/block` is proxied but unused | — | — | UI `POST customer-controls/users/{id}/block` with `blocked=true`, reason required, Idempotency-Key | UI same endpoint with `blocked=false` | No. Events kept by `retain_customer_control_events` (0010) | Blocks new orders; `invalidate_d4_block` invalidates the auto-renew cycle | Reversible block with a reason | Complete | None | users.block (scoped) | `test_promotions_controls.py::test_silent_block_unblock_across_customer_boundary`; `test_admin_core.py::test_block_and_service_reads_enforce_scope` |
| `/customers/[id]` | Customer-to-admin assignment | A | UI `GET admins` (picker) | UI `POST customers/{id}/assignment` | UI reassign (`expected_admin_id` stale check) | UI unassign (`admin_id=null`). Deletes only the assignment row; audited | Reassign | Assignment row only; no financial data | Assignee must be an active admin | Mutable | Complete | None | users.manage | `test_admin_core.py::test_assignment_security_and_staleness`, `::test_concurrent_assignment_has_one_winner` |
| `/customers/[id]` (tests tab, `ResetPanel`) | Test-offer claim resets | C | Reset history `GET test-offer-resets/{id}` is proxied but has no UI | UI `POST test-offers/{id}/users/{uid}/reset`, `POST test-offers/users/{uid}/reset-all` (reason, Idempotency-Key) | — | — | — | No. `retain_e1_history`, `lock_e1_reset` (0014) | A reset creates a new generation; grants are kept | Append-only correction | Create only; history not shown | **G8 (Low)** | trials.read / trials.manage | `test_test_offers.py::test_once_each_replay_reset_one_all_and_history`, `::test_admin_reads_csrf_and_reset_api`, `::test_immutable_history` |
| `/services` | Services/subscriptions list | B | UI `GET services` (filters) | See `/services/new` | — | See the detail page | See the detail page | No. `protect_phase2c_record` (0005) rejects DELETE | Provider account, terms, usage, orders | Lifecycle changes only through state transitions | Read | None | subscriptions.read (scoped) | `test_admin_services.py`; `test_admin_core.py::test_block_and_service_reads_enforce_scope` |
| `/services/[id]` | Service disable/enable (provider intent) | B | UI `GET services/{id}`, `GET subscriptions/{id}/history` | — | — (expiry/terms change only by a renewal term; trigger 0005) | UI `POST subscriptions/{id}/disable-intent` (confirmed) | UI `POST subscriptions/{id}/enable-intent` | No | Queues a provider operation; state-machine trigger; traffic kept and validity frozen while disabled (spec invariant 7) | Audited disable/re-enable | Complete | None | subscriptions.manage (scoped) | `test_subscriptions.py::test_disable_intent_is_audited_and_preserves_confirmed_state`; `test_live_provisioning.py`; `test_admin_services.py` |
| `/services/[id]` | Per-service auto-renew admin pause | A | UI `GET auto-renew/{id}` | — | — | UI `POST auto-renew/{id}/pause` with `paused=true` | UI `paused=false`; never overrides the customer's opt-out | n/a. `auto_renew_events` kept by `retain_d4_history` (0013) | — | Pause/resume | Complete | None | auto_renew.read / auto_renew.manage | `test_phase5b3_content.py::test_maintenance_save_stale_permissions_and_auto_renew_pause`; `test_renewal_admin.py` |
| `/services/new` | Manual service | C once created | UI `GET manual-service/options`, `POST customers/resolve` | UI `POST subscriptions/manual` (Idempotency-Key) | — | Through the service disable intent | Through the enable intent | No. `guard_e2_manual` (0015) | Consumes inventory; the free path needs a separate permission | Corrected by disable or refund, never edited | Complete | None | subscriptions.manage or subscriptions.manual_free (+`canOpen`) | `test_admin_services.py::test_scoped_manual_creation_service_views_and_zero_wallet`, `::test_unlimited_plan_and_concurrent_same_key_creation` |
| `/orders` | Orders | C | UI `GET orders` (status/fulfillment filters) | — (bot creates) | — | — (unpaid orders expire) | — | No. `protect_service_orders`, `protect_order_funding` (0007) | Funding, attempts, settlements, refunds | Status changes by the backend only | Read-only | None (intentional) | orders.read | `test_admin_finance.py::test_order_list_filters_and_unknown_order`; `test_flex_os_operations.py::test_orders_fulfillment_filter_uses_stored_delivery_state` |
| `/orders/[id]` | Order detail and refund start | C | UI `GET orders/{id}` (attempts, settlement, delivery) | UI `POST refunds` (opens a refund case) | — | — | — | No | One refund case per order; provider/fulfillment fences | Corrections only through refund/reversal | Read + start refund | None | orders.read; creating a refund needs refunds.review | `test_admin_finance.py::test_order_and_review_views_follow_authoritative_settlement`; `test_refunds.py::test_management_api_privacy_csrf_and_server_actor` |
| `/payments` | Payment review queue | C | UI `GET payments/reviews` | — (system creates) | — | — | — | No. `protect_payment_reviews` (0009) | Derived from attempts and evidence | Queue only | Read | None | payment_review.read | `test_admin_finance.py`; `test_phase6_api.py::test_topup_checkout_purpose_and_admin_review_queue` |
| `/payments/[id]` | Review decision, receipts, SMS evidence, reused-receipt exclusions | C | UI `GET payments/reviews/{id}`; receipts through the relay `app/api/receipts` | UI `POST payments/reviews/{id}/decision`: ACCEPT, CASH_CREDIT or REJECT; note; Idempotency-Key. Optional `excluded_receipt_ids` plus a 10–2000-character reason are appended to `payment_receipt_exclusions`; refused on REJECT and refused unless the receipt is actually reused | — (decision is final) | — | — | No. `protect_payment_reviews`; `immutable_payment_receipt_exclusions` (0028); receipts and late claims `protect_payment_history` | One decision per review; competing admins settle once | Status transition only; corrections go through refunds | Complete | None (intentional C) | payment_review.read; separate payment_review.accept, .reject, .cash_credit | `test_payment_decisions.py::test_reused_receipt_is_excluded_only_explicitly_with_a_reason`, `::test_second_decision_is_reported_not_silently_ignored`, `::test_review_decision_api_returns_machine_codes`; `test_admin_finance.py::test_competing_admins_settle_once`; `admin-web.mjs` (`buildDecision`; the exclusion payload is not unit-tested) |
| `/banks` | Banks | B | UI `GET payments/banks` | UI `POST payments/banks` (Idempotency-Key) | UI `POST payments/banks/{id}` (name, active). The key field is disabled in the UI although `BankInput` accepts it | UI `is_active=false` | UI `is_active=true` | No. `protect_payment_history` covers `banks`: "Payment history cannot be deleted" | An inactive bank blocks new attempts (`validate_payment_insert`); attempts keep a snapshot of `bank_name`/icon | Edit name, deactivate, reactivate | Complete | None | payments.manage | `test_admin_finance.py::test_bank_destination_and_policy_adapters_persist_without_exposing_numbers` |
| `/banks` | Destination cards | B | UI `GET payments/banks`: masked `•••• last4`, recipient name, `format_valid` | UI `POST payments/destinations`: card only; the number is write-only and kept in private storage; confirmation shown | Priority and eligibility only, via `POST payments/destinations/{id}/state`. Recipient name and number cannot be changed: the trigger allows only `is_active`, `payment_eligible`, `priority`, `updated_at` | UI `is_active=false` (shown as "archive") or `payment_eligible=false`; confirmed | UI re-activate / re-enable eligibility | No. `protect_payment_history` (0008/0028): "Receiving address identity is immutable" | In-flight attempts keep their destination; SMS mappings reference it | The number is the identity and stays fixed; fixing the recipient name should not require re-entering secrets | Partial | **G1 (High)** | payments.manage | `test_admin_finance.py` (same test); `test_p5_part3_bank_destinations.py::test_api_rejects_phone_as_card_and_flags_legacy_destinations`; `test_payments.py` |
| `/bank-icons` | Bank icon link | A | UI `GET payments/bank-icons`, `GET assets?purpose=bank_icon`, `GET payments/banks` | Upload through the relay `app/api/assets` to `POST assets` | UI `POST payments/banks/{id}/icon` (asset or null) | Unlink (`null`) | Link again | n/a | Archived assets refused; attempts keep a snapshot of the icon | Set/clear | Complete | None | payments.manage | `test_phase5b3_content.py::test_banner_assets_bank_icons_and_permissions` |
| `/content`, `/bank-icons` | Media assets (banner and bank_icon images) | B | UI `GET assets?purpose=` (`include_archived` is supported by the API but not used by the UI) | UI upload (relay) | — (label cannot be edited) | UI `POST assets/{id}/archive` (confirmed; refused while in use) | — (no unarchive endpoint) | No physical delete; soft `archived_at`, file kept | An asset in use cannot be archived | Archive and restore | Archive only | **G9 (Low)** | content.manage (banner) / payments.manage (bank_icon) | `test_phase5b3_content.py::test_banner_assets_bank_icons_and_permissions` |
| `/sms` (events tab), `/sms/[id]` | Bank SMS events and interpretation (evidence) | C | UI `GET payments/sms`, `GET payments/sms/{id}`. `GET payments/sms/{id}/raw` is not proxied (owner privacy decision) | — (signed device webhook) | — | — | — | No. `immutable_sms_events`, `protect_sms_processing` (0009) | Consumed evidence is single-use | Immutable | Read-only | None (intentional) | sms.read | `test_sms_settlement.py`; `test_admin_finance.py::test_sms_configuration_adapters_and_evidence_isolation` |
| `/sms` (devices tab) | SMS gateway devices | B | UI `GET payments/devices` (health, mapped cards) | UI `POST payments/devices` (external id, label, signing key of 32 bytes or more) | UI `POST payments/devices/{id}` (label, enabled). The signing key is optional; leaving it blank keeps the stored key. `external_id` cannot be changed | UI `enabled=false` (health shows DISABLED) | UI `enabled=true` (OFFLINE until the next heartbeat) | No endpoint; referenced by `sms_events` | Edits force re-authentication | Edit without re-entering the key | Complete | None | sms.read / sms.manage | `test_admin_finance.py::test_sms_configuration_adapters_and_evidence_isolation`; `test_sms_settlement.py::test_health_outage_episode_and_recovery` |
| `/sms` (devices tab, `Mappings`) | SMS destination mappings (device + SIM + account hash → card) | B | UI `GET payments/mappings`: every mapping with masked last-4, `enabled`, `destination_active` ("archived card"), `payment_eligible`, `ambiguous`, `effective_mode` | UI `POST payments/mappings`. Account digits are required and stored only as SHA-256 | Identity (device, SIM, card, account hash) cannot be changed; only `enabled` can (`sms_config.set_mapping_state`) | UI `POST payments/mappings/{id}/state` with `expected_enabled` (stale screen returns 409); confirmed | Same endpoint (re-enable) | No endpoint | Two enabled mappings sharing device+SIM+account are flagged ambiguous | Toggle by ID without re-entering digits | Toggle complete | **G2 (High)**: moving a mapping to another device, SIM or card requires re-entering the account digits | sms.read / sms.manage | `test_sms_mappings_admin.py::test_mappings_list_masks_cards_and_toggle_by_id_detects_stale`, `::test_mapping_state_requires_sms_manage`; `test_sms_settlement.py::test_tejarat_pipeline_and_mapping_ambiguity`; `admin-web.mjs` (allow-list `GET payments/mappings`, `POST payments/mappings/{id}/state`) |
| `/sms` (parsers tab) | Allowed SMS senders | B | UI `GET payments/senders` | UI `POST payments/senders` | Bank and test-namespace cannot be changed ("disable it instead", `sms_config.configure_sender`) | UI toggle (same endpoint, `enabled=false`) | UI toggle | No endpoint | Test senders never settle | Disable rather than edit | Complete | **G10 (Low)**: the toggle runs without a confirmation dialog | sms.read / parsers.manage | `test_admin_finance.py`; `test_sms_settlement.py::test_test_sender_cannot_be_promoted_or_consume_production_evidence` |
| `/sms` (parsers tab) | Bank SMS parser (OFF/SHADOW/AUTO, structured template) | A | UI `GET payments/parsers` | UI `POST payments/banks/{id}/parser` (confirmed) | Same endpoint | `mode=OFF` | SHADOW/AUTO. A suspended parser needs explicit `recover` | No endpoint (OFF is used instead) | A new or changed parser must run in SHADOW first; events keep a snapshot of the parser at ingest | Edit with safety gates | Complete | None | sms.read / parsers.manage | `test_sms_settlement.py::test_parser_drift_latches_until_explicit_admin_recovery`; `test_bank_parsers.py`; `test_admin_finance.py` |
| `/finance-settings` | Payment policy (window, grace, late window, uplift, receipts) | A (versioned) | UI `GET payments/policy` | UI `POST payments/policy` publishes a version | Publish a new version | — | Publish the earlier values again | No. `protect_payment_history` (policy versions immutable); `enforce_uplift_cap` (0028) | Attempts keep `policy_version_id` | New version per save | Complete | None | payments.manage | `test_admin_finance.py::test_bank_destination_and_policy_adapters_persist_without_exposing_numbers`; `test_payments.py`; `admin-web.mjs` (`buildPaymentPolicy`) |
| `/finance-settings` | SMS policy (verification mode, health, drift, unmatched alerts) | A (versioned) | UI `GET payments/sms-policy` | UI `POST payments/sms-policy` | Publish | MANUAL verification mode | SMS_ASSISTED | No. `protect_sms_policy` (0009) | Applied at the next evaluation | Versioned | Complete | None | sms.read / sms.manage | `test_admin_finance.py::test_sms_configuration_adapters_and_evidence_isolation`; `test_sms_settlement.py` |
| `/finance-settings` | Refund policy | A (versioned) | UI `GET refunds/policy` | UI `POST refunds/policy` | Publish | `enabled=false` | `enabled=true` | No. `retain_refund_policies` (0011) | Cases freeze their `policy_id` | Versioned | Complete | None | refunds.read / refunds.policy.manage | `test_admin_finance.py::test_discount_referral_and_refund_settings_persist`; `test_refunds.py`; `admin-web.mjs` (`buildRefundPolicy`) |
| `/finance-settings` (history on `/referrals`) | Referral commission rate | A (versioned) | UI `GET customer-controls/referral-rate`, `GET referrals/policies` | UI `POST customer-controls/referral-rate` | Publish | Rate 0 | Publish a rate | No. `retain_referral_policies` (0010) | Commissions keep `policy_id` | Versioned | Complete | None | referral.read / referral.manage | `test_admin_finance.py::test_discount_referral_and_refund_settings_persist`; `test_promotions_controls.py` |
| `/referrals` | Referral relationships and commissions | C | UI `GET referrals/policies`, `GET referrals/commissions` | — | — | — | — | No. `retain_referral_relationships`, `retain_referral_commissions` (0010) | Recovered through the refund flow | Immutable | Read-only | None (intentional) | referral.read | `test_promotions_controls.py::test_referral_assignment_self_cycle_and_immutable`; `test_refunds.py::test_partial_referral_recovery` |
| `/promotions` | Discount codes | A/B (mutable code; policy revisions kept) | UI `GET discount-codes` | UI `POST customer-controls/discounts` | Same endpoint (new policy revision; the code is the identity) | `enabled=false` | `enabled=true` | No. `retain_discount_policies/snapshots/redemptions` (0010) | Orders keep a `DiscountSnapshot`; redemption counted at settlement | Edit, disable, restore | Complete | None | discounts.read / discounts.manage | `test_promotions_controls.py::test_discount_snapshot_immutable_after_config_change`; `test_admin_finance.py`; `admin-web.mjs` (`buildDiscount`) |
| `/wallets` | Wallet balances (list/resolve) | C/D | UI `GET wallets`, `GET wallets/resolve` | — | — | — | — | No. `protect_wallet_accounts` (0007) | Derived from the ledger | Derived | Read | None | wallet_admin.read | `test_admin_finance.py::test_wallet_views_reflect_grants_and_zeroing_preserves_holds` |
| `/wallets/[id]` (and the link on `/promotions`) | Wallet adjustments and promotional grants | C | UI `GET wallets/{id}`, `GET customer-controls/promotional-grants/{id}` | UI `POST customer-controls/wallet-adjustments`: `cash_grant`, `promotional_grant` (optional expiry), `zero_cash`, `zero_promotional`, `zero_all`; reason required; confirmed | — | — | — | No. Journal immutable (`protect_journal_entries/lines`, 0006); `retain_promotional_grants` | Zeroing keeps active holds | Corrections are new balanced ledger entries | Grant, or zero the whole balance | **G5 (Medium)** | wallet_admin.adjust; promotional.grant | `test_promotions_controls.py::test_admin_zero_balances_explicit_ledger_audit_idempotency`, `::test_zero_respects_active_holds_and_spend_race`; `admin-web.mjs` (`buildWalletAdjustment`) |
| `/wallet-activity` | Wallet top-up requests | C | UI `GET wallet-topups` | — (customer) | — | — (abandoned requests expire automatically) | — | No. `protect_wallet_topups` (0024) | Approved only through payment review | Status set by the backend | Read | None | wallet_admin.read | `test_phase6_api.py::test_topup_checkout_purpose_and_admin_review_queue` |
| `/wallet-activity` | Wallet transfers and reversal | C | UI `GET wallet-transfers` | — (customer) | — | — | UI `POST wallet-transfers/{id}/reverse` (reason, Idempotency-Key) posts compensating entries | No. `protect_wallet_transfers` (0024) | Ledger-backed | Reversal, never delete | Complete | None | wallet_admin.read / wallet_admin.adjust | `test_phase6_api.py::test_transfer_reversal_endpoint_requires_adjust_permission`; `test_phase6_wallet.py`; `test_phase6_audit.py` |
| `/wallet-settings` | Wallet top-up, bonus tiers, transfers | A | UI `GET customer-controls/configuration/wallet` | UI `POST customer-controls/wallet` (confirmed) | Saves a new version | `*_enabled=false` (off by default) | Enable | No. `retain_customer_configurations` (0010) | Top-up requests freeze the bonus at request time | Versioned; last write wins | Complete | None | wallet_settings.manage | `test_phase6_api.py::test_wallet_settings_permissions_validation_and_audit`; `admin-web.mjs` (`buildWallet`) |
| `/wallet-settings` | Checkout read-pause before payment | A | UI `GET customer-controls/configuration/checkout` | UI `POST customer-controls/checkout` | Same | 0 means off | Set a value | No. Same retention | Enforced at Mini App receipt ingress | Versioned | Complete | None | payments.manage | `test_phase6_api.py::test_receipt_requires_server_timed_acknowledgement`; `admin-web.mjs` (`buildCheckout`) |
| `/finance` | Accepted payments | C | UI `GET finance/payments` | — | — | — | — | No. `immutable_accepted_payments` (0009) | — | Read-only | Read-only | None | payment_review.read | `test_admin_finance.py::test_finance_views_require_exact_global_permissions` |
| `/finance`, `/finance/journal/[id]` | Journal entries and lines | C | UI `GET finance/journal`, `GET finance/journal/{id}` | — | — | — | — | No. `protect_journal_entries/lines` (0006); corrections only as reversal/adjustment entries (`ck_journal_correction_kind`) | Balanced posting | Immutable | Read-only | None | wallet_admin.read | `test_admin_finance.py`; `test_ledger.py` |
| `/refunds` | Refund cases | C | UI `GET refunds` | Started from `/orders/[id]` | — | — | — | No. `refund_case_guard` (0011) | — | State machine | Read | None | refunds.read | `test_refunds.py` |
| `/refunds/[id]` | Refund review, payout, claimed card | C | UI `GET refunds/{id}`. `GET refunds/{id}/receipts` is not proxied | — | UI `POST refunds/{id}/review` (approve/reject), `POST refunds/{id}/payout-paid`, `POST refunds/{id}/claimed-card` (card read is audited) | Reject is a final decision | — | No. `retain_refund_cards/effects/payouts` (0011) | Provider, wallet and fulfillment fences | Status transitions only | Complete | **G12 (Low)**: refund receipts not shown | refunds.read / refunds.review / refunds.payout | `test_refunds.py::test_concurrent_refund_actions`, `::test_management_api_privacy_csrf_and_server_actor`, `::test_refund_permissions_revoked_session` |
| `/resellers` | Reseller eligibility of a customer | B | UI `GET resellers`, `GET resellers/resolve` | UI `POST resellers/{user_id}` with `active=true` and `expected_revision` | — | `active=false` | `active=true` | No. `protect_resellers` (0021): one row per customer, never deleted | Quotes frozen in `order_reseller_quotes` | Deactivate/reactivate | Complete | None | resellers.read / resellers.manage | `test_resellers.py::test_admin_reseller_workflow_and_preview`, `::test_stale_revision_duplicate_and_database_guards` |
| `/resellers` (special prices) | Reseller price per plan version | A (append-only revisions) | UI `GET reseller-prices`, `GET reseller-prices/{id}`, `GET resellers/preview` | UI `POST reseller-prices/{product_id}` | Same (new revision; stale version/revision refused) | `price_rial=null` clears the price | Set again | No. `protect_reseller_prices` (0021) | Bound to the current version; a new version never inherits it; orders freeze the revision | Versioned | Complete | None | resellers.read / resellers.manage | `test_resellers.py::test_price_change_never_reprices_existing_orders`; `test_reseller_migration.py`; `admin-web.mjs` (`buildResellerPrice`) |
| `/support`, `/support/[id]` | Support tickets, messages, events | B (ticket status) / C (messages, events) | UI `GET support/summary`, `support/tickets`, `support/tickets/{id}`, `.../messages`, `support/assignees`; attachments through the relay | UI `POST support/tickets/{id}/reply`; attachment reply through the relay | UI `POST .../assign`, `.../priority` (`expected_version`) | UI `POST .../close` | UI `POST .../reopen` | No. `retain_support_history` on messages and events (0018) | Max three open tickets per customer; customer can reopen within seven days | Close/reopen, never delete | Complete | None | support_tickets.read / support_tickets.manage | `test_phase5b2b_communications.py::test_assignment_priority_close_reopen_rules`, `::test_full_history_paging_reply_idempotency_and_stale_versions`, `::test_concurrent_admins_on_one_version_apply_once` |
| `/support-settings` | Support button label, message, contact URL | A | UI `GET customer-controls/configuration/support` | UI `POST customer-controls/support` | Save | — (no on/off switch) | — | No. `retain_customer_configurations` | The bot reads the latest version | Edit | Complete | None | support.manage | `test_phase5b2b_communications.py::test_support_settings_persist_and_reach_the_bot` |
| `/broadcasts` | Broadcast jobs | C | UI `GET broadcasts`, `GET broadcasts/audiences` | UI `POST customer-controls/broadcasts` (audience all/buyers, Idempotency-Key) | — | — (no cancel or pause; `BroadcastJob` has only `cursor`/`complete`) | — | No endpoint | Delivered in batches under Telegram rate limits | Undelivered recipients can be stopped | Create only | **G3 (High)** | broadcasts.manage | `test_phase5b2b_communications.py::test_broadcast_audience_creation_history_and_truthful_progress`; `test_promotions_controls.py::test_broadcast_historical_audience_batches_and_retry` |
| `/broadcasts/[id]` | Broadcast progress | D | UI `GET broadcasts/{id}` | — | — | — | — | No | — | Truthful progress | Read | See G3 | broadcasts.manage | `test_phase5b2b_communications.py` |
| `/notifications`, `/notifications/[key]` | Notification templates | A | UI `GET customer-controls/notification-templates` (+revision) | — (fixed event catalog) | UI `POST customer-controls/notification-templates/{event}` (`expected_revision`) | `enabled=false` (refused for mandatory events) | Restore default (text null, enabled; confirmed) / re-enable | No. Configuration versions kept | Placeholder allow-list | Edit, disable, restore | Complete | None | notification_settings.read / notification_settings.manage | `test_phase5b2b_communications.py::test_notification_studio_catalog_override_restore_and_effect`; `admin-web.mjs` (`buildTemplateSave`) |
| `/notifications` (`AlertThresholds`) | Usage and time alert thresholds | A | UI `GET notification-settings` | UI `POST notification-settings` | Save | Remove a threshold from the list | Add it back | No. `renewal_settings` kept by `retain_d4_history` (0013) | Used by `evaluate_alerts` | Edit | Complete | None | notification_settings.read / notification_settings.manage | `test_phase5b2b_communications.py::test_threshold_settings_persist_and_drive_alert_evaluation` |
| `/catalog` | Plan categories | B | UI `GET catalog/categories?include_unavailable=true` | UI `POST catalog/categories` | UI `POST catalog/categories/{id}/details` (name, description, order) | UI state `disabled` (reversible) or `archived` (permanent); confirmed | UI `available` (re-validates products) | No. `protect_catalog_record` (0004) rejects DELETE; archived rows immutable; `catalog.set_category_state` raises "Archival is permanent" | Products belong to a category | Disable is reversible; archive is final | Complete | **G11 (Low, intentional)** | catalog.read / catalog.manage | `test_catalog.py::test_edit_metadata_archival_and_order`, `::test_no_catalog_hard_delete` |
| `/catalog`, `/catalog/products/[id]` | Products (plans) | B | UI `GET catalog/categories/{id}/products`, `GET catalog/products/{id}` | UI `POST catalog/categories/{id}/products` (created disabled) | UI `POST catalog/products/{id}/details` (name). Category cannot be changed (trigger) | UI state `disabled` (`expected_state`) or `archived` (permanent) | UI `available` (needs a current sellable version and a valid profile) | No. Same trigger | Orders and services reference versions | Same as categories | Complete | **G11 (Low, intentional)** | catalog.read / catalog.manage | `test_catalog.py`; `test_catalog_provisioning.py`; `test_p5_part3_commerce.py` |
| `/catalog/products/[id]` | Plan versions (price, traffic, duration, cost, profile) and current selection | A (immutable versions) | UI `GET catalog/products/{id}/versions` | UI `POST catalog/products/{id}/versions` (optional `activate_product`) | Publish a new version; UI `POST catalog/products/{id}/selection` re-selects an earlier available version (confirmed) | Version availability / withdraw | Re-select an earlier version | No. Published versions immutable except `is_current` | Orders keep their version; reseller prices are bound to a version | Versions are never edited | Complete | None | pricing.read / pricing.manage (+providers.manage to set a profile) | `test_catalog.py::test_new_terms_preserve_exact_historical_snapshot`, `::test_database_protects_all_snapshot_fields`, `::test_selection_withdrawal_switching_and_cross_product_rejection`; `admin-web.mjs` (`buildVersion`) |
| `/catalog` | Shop readiness diagnostics | D | UI `GET catalog/readiness` | — | — | — | — | n/a | — | Read-only | Read | None | catalog.read | `test_p5_part3_commerce.py` |
| `/inventory`, `/inventory/[id]` | Plan stock | A/B | UI `GET inventory`, `GET inventory/{id}`, `GET inventory/{id}/history` | Created on the first `POST inventory/{id}` | UI `POST inventory/{id}`: `enabled`, `count_renewals`, `add_units ≥ 0` (Idempotency-Key) | `enabled=false` (history kept) | `enabled=true` | No. `inventory_events` kept by `retain_d4_history`; `guard_d4_reservation` (0013) | Reservations hold units | Counts can be corrected in both directions, with audit | Add only | **G6 (Medium)** | inventory.read / inventory.manage | `test_renewal_admin.py::test_configuration_csrf_versioned_and_stock_replay`; `test_inventory.py::test_stock_management_race`, `::test_history_and_counter_guards` |
| `/providers` | PasarGuard connections | B | UI `GET providers/connections` (secret reference never returned) | UI `POST providers/connections` (fixed `secret_ref`; key never in the browser) | UI `POST providers/connections/{id}/details` (name, HTTPS origin, enabled). `provider_type` cannot be changed | `enabled=false` | `enabled=true` (only one active connection) | No. `protect_phase2c_record` (0005) | Profiles and subscriptions reference it; the API key is set only through the server CLI | Edit/disable | Complete | None (CLI-only key rotation is an intentional D control) | providers.read / providers.manage | `test_p4_admin_audit.py::test_connection_api_refuses_a_dashboard_path_on_create_and_edit`; `test_admin_core.py::test_provider_connection_view_never_exposes_secret_reference` |
| `/providers` | Provider groups | D (from the provider) | UI `GET providers/connections/{id}/groups` | UI `POST providers/connections/{id}/groups/refresh` | — (`POST providers/groups/{id}/details` returns 410) | Mirrors the panel's enabled flag | Through refresh | No. `protect_phase2c_record` | Profiles select only fetched groups | Refresh only | Complete | None | providers.read / providers.manage | `test_live_provisioning.py`; `test_subscriptions.py` |
| `/providers` | Provisioning profiles | B | UI `GET provisioning-profiles` | UI `POST provisioning-profiles` (confirmed) | UI `PUT provisioning-profiles/{id}` (label, connection, group, enabled, order) | `enabled=false` | `enabled=true` (needs an enabled connection) | No. `guard_e1_profile` (0014) | Versions, offers and grants keep a snapshot of the target | Edit/disable | Complete | None | providers.read / providers.manage | `test_test_offers.py::test_disabled_provider_profile_can_be_disabled`, `::test_version_and_target_snapshots_survive_remapping`; `test_subscriptions.py::test_disabled_targets_cannot_be_selected` |
| `/providers` | Provider operations (uncertain list) | C | UI `GET providers/operations?status=uncertain`. `GET providers/operations/{id}/history` is not proxied | — | — | — | — | No. Operation intent is immutable (0005) | The worker reconciles | Read | Read-only | **G12 (Low)** | providers.read | `test_p4_admin_audit.py::test_provider_operations_can_be_filtered_by_status` |
| `/test-offers`, `/test-offers/[id]` | Test offers and term versions | B (offer) / A (immutable versions) | UI `GET test-offers`, `GET test-offers/{id}`, `GET test-offers/{id}/versions` | UI `POST test-offers` (with the first terms) | UI `POST test-offers/{id}/versions` publishes terms; `PUT test-offers/{id}` takes `enabled` and `display_order`, but the UI sends only the existing order | `enabled=false` (confirmed) | `enabled=true` | No. `guard_e1_offer`; versions `retain_e1_history` (0014) | Grants keep a snapshot of version and target | Edit/disable | Complete except display order | **G7 (Low)** | trials.read / trials.manage | `test_test_offers.py::test_admin_reads_csrf_and_reset_api`, `::test_all_new_admin_routes_fail_closed`; `admin-web.mjs` (`buildTerms`) |
| — (no page) | Test grants | C | `GET test-grants` proxied; no UI | — (customer claim) | — | — | Reset (see the customer row) | No. `retain_e1_history` | — | Read-only | API-only | **G8 (Low)** | trials.read | `test_test_offers.py` |
| — (not exposed) | Legacy provider mappings, trial policies and grants | C (superseded) | `GET providers/mappings` proxied but unused; `trials/*` not proxied | API-only (`POST providers/mappings`, `POST trials/*`; not proxied) | — | — | — | No. `protect_phase2c_record` | Replaced by profiles and test offers | Keep read-only | Not exposed | None (intentional, P4 audit §3) | providers.* / trials.* | `test_subscriptions.py::test_mapping_changes_keep_entitlement_target_history` |
| `/settings` | Settings hub | D | Navigation only | — | — | — | — | n/a | — | — | — | None | any of SETTINGS_PERMISSIONS | `admin-web.mjs` (route registry) |
| `/bot-settings` | Maintenance switch and message | A | UI `GET maintenance` | UI `POST maintenance` (`expected_revision`; confirmed) | Save message | `customer_bot_enabled=false` | `true`, or the owner CLI `enable-bot` | No. Configuration versions kept | Bot middleware and auto-renew gate | Toggle | Complete | None | maintenance.manage | `test_phase5b3_content.py::test_maintenance_save_stale_permissions_and_auto_renew_pause`, `::test_emergency_enable_and_bot_availability` |
| `/bot-settings` | Global auto-renew settings | A | UI `GET auto-renew/settings` | UI `POST auto-renew/settings` | Save | `engine_enabled` / `user_bot_enabled=false` | `true` | No. `renewal_settings` kept (0013) | — | Edit/toggle | Complete | None | auto_renew.read / auto_renew.manage | `test_renewal_admin.py` |
| `/bot-settings` | Service-validity rule | D (single approved value) | UI `GET service-validity/settings` | — | `POST service-validity/settings` exists and is allow-listed but is intentionally not in the UI | — | — | n/a | Spec invariant 7 | Fixed rule | Read-only | None (intentional) | subscriptions.read / subscriptions.manage | `test_renewal_admin.py::test_validity_settings_help_replay_and_unsupported_modes` |
| `/channels` | Mandatory channels | A | UI `GET customer-controls/configuration/channels` | UI `POST customer-controls/channels` (whole list) | Edit title, chat id, URL, order | Per channel `enabled=false` or `archived=true`; global `enabled=false` | Clear `archived` / enable | Rows are archived rather than removed; versions kept (`retain_customer_configurations`) | Membership is always checked server-side; the UI blocks enabling with zero active channels | Archive/restore | Complete | None | channels.manage | `test_promotions_controls.py::test_multi_channel_server_recheck_leave_and_config_invalidation`, `::test_membership_expiry_and_disabled_configuration`; `admin-web.mjs` (`channelProblems`/`activeChannels`) |
| `/guides` | Connection guides (platforms, apps) | A | UI `GET customer-controls/configuration/guides` | UI `POST customer-controls/guides` | Edit | Per platform "show in bot" off | On | Removing a platform or app from the current list is allowed (configuration only; earlier versions kept) | — | Edit/remove draft items | Complete | None | guides.manage | `test_promotions_controls.py::test_guides_support_configuration_and_api_session_csrf` |
| `/content` | Bot texts (welcome, terms, privacy, …) | A | UI `GET content` | — (fixed slots) | UI `POST content/texts/{slot}`, preview `POST content/preview` | — | Restore default (`text=null`; confirmed) | No. Versions kept | Only `{{emoji:…}}` and `{{brand}}` allowed | Edit/reset | Complete | None | content.manage | `test_phase5b3_content.py::test_content_texts_render_safely_and_reset` |
| `/content` | Store/guides banners | A | UI `GET content` | — | UI `POST content/banners/{slot}` (asset or null) | "No banner" (`null`) | Choose again | n/a | Active banner assets only | Set/clear | Complete | None | content.manage | `test_phase5b3_content.py::test_banner_assets_bank_icons_and_permissions` |
| `/branding` | Brand (name, wordmark, descriptions) and literal-text fix | A | UI `GET brand` | UI `POST brand` (`expected_revision`); `POST brand/literal-texts` (confirmed replace) | Saves a new version | — | — (no revert-to-default; the values can be retyped) | No. `retain_customer_configurations` (kind=brand) | — | Edit | Complete | None | branding.manage | `test_p5_part3_branding.py::test_default_then_saved_brand_with_cas_idempotency_rbac_and_audit`, `::test_literal_custom_texts_are_reported_and_only_replaced_on_confirmation` |
| `/branding` | Telegram bot profile sync log | C | UI `GET brand/telegram-profile` (remote read-back); `last_sync` in the brand view | UI `POST brand/telegram-profile` (`confirm: true`, owner only) | — | — | — | No. `protect_bot_profile_syncs` (0027) | — | Append-only | Complete | None | branding.manage + owner | `test_p5_part3_branding.py::test_profile_sync_is_owner_only_needs_saved_current_brand_and_survives_flood` |
| `/emoji` | Bot appearance / Premium emoji | A | UI `GET bot-appearance/emoji` | — (new custom IDs come only from the Telegram admin editor) | UI `POST bot-appearance/emoji/{key}` (enabled, message/button availability, `remove_custom`) | Master off via `POST bot-appearance/master` (confirmed); per-emoji `enabled=false` | Master on; `POST bot-appearance/emoji/{key}/reset` | No. `retain_bot_appearance_event` (0017) | — | Toggle/reset | Complete | None | bot_appearance.manage | `test_phase5b3_content.py::test_web_emoji_management_uses_registry` |
| `/backups` | Backup runs and archives | B | UI `GET backups`; download through the relay `app/api/backups/[id]/download` | UI `POST backups` (manual run) | — | UI `POST backups/{id}/delete`: the operator retypes the archive name; removes only the archive file; the row stays as a `deleted` tombstone; the newest valid backup is protected | — | Archive file only; DB row kept. Restore is CLI-only (`POST backups/{id}/restore` refused by the BFF) | Retention policy | Old archives can be deleted safely | Complete; also `POST backups/{id}/verify` | None | backups.read / backups.manage | `test_phase5b3_backups.py::test_backup_api_permissions_download_and_verify`, `::test_retention_interruption_and_emergency`; `admin-web.mjs` (restore not allow-listed) |
| `/backups` | Backup policy (interval, retention, receipts) | A (append-only) | UI `GET backups` | UI `POST backups/policy` (`expected_revision`) | Save | `enabled=false` | `enabled=true` | No. `protect_backup_policies` (0023) | Drives the worker schedule | Versioned | Complete | None | backups.read / backups.manage | `test_phase5b3_backups.py` |
| `/admins`, `/admins/[id]`, `/admins/new` | Admin accounts | B | UI `GET admins`, `GET admins/{id}` | UI `POST admins/resolve`, `POST admins` (page needs admins.manage via `canOpen`) | UI `POST admins/{id}/roles` (`expected_role_ids`) | UI `POST admins/{id}/active` with `false` (also revokes sessions) | UI `active=true` | No endpoint. Owner protected; changing yourself is refused | Audit rows reference the admin | Deactivate/reactivate | Complete | None | admins.read / admins.manage | `test_admin_core.py::test_admin_directory_identity_resolution_and_creation`, `::test_owner_is_protected_from_management`, `::test_admin_roles_assignment_is_stale_checked`; `test_phase5b2b_communications.py::test_revoked_session_and_deactivated_admin_lose_access_immediately` |
| `/roles`, `/roles/[id]`, `/roles/new` | Roles and permission grants | A | UI `GET roles`, `GET roles/{id}`, `GET permissions` | UI `POST roles` (page needs roles.manage via `canOpen`) | UI `POST roles/{id}` (name, grants, `expected_version`) | — | — | No endpoint (no delete, archive or disable) | Owner role protected; no privilege escalation | Archive/disable an unused role | Create/edit only | **G4 (Medium)** | roles.read / roles.manage | `test_admin_core.py::test_role_editing_cannot_escalate`, `::test_concurrent_role_edits_have_one_winner` |
| `/audit` | Admin audit log | D | UI through the relay `app/api/audit` to `GET audit` | System only (`record_admin_action`) | — | — | — | No. `admin_audit_append_only` / `flexvpn_reject_audit_mutation` (0002) | — | Append-only | Read | None | audit.read | `test_admin_console.py::test_audit_viewer_authorization_pagination_and_privacy`; `test_audit.py::test_database_preserves_committed_audit_history` |
| `/profile` | My account and theme | D | Session profile (relay `app/api/me`) | — | Theme saved in this browser only | Logout (relay) | — | n/a | — | — | — | None | any admin | `admin-web.mjs` (theme) |
| — (no page) | Admin sessions | D | — (no list endpoint) | Login (relay `app/api/auth`) | — | Logout. `DELETE session/{id}` exists but is not proxied. Deactivating an admin revokes all of its sessions | — | n/a | — | Revoke | Partly API-only | **G14 (Low)** | own session, or admins.manage for others | `test_admin_sessions.py`; `test_admin_console.py::test_logout_and_live_authorization_changes` |
| — (not exposed) | Gift orders | C | `GET gifts`, `GET gifts/{order_id}` not proxied (gift orders show in Orders) | — | — | — | — | No. `gift_confirmation_immutable` (0012) | — | Read-only | API-only | **G13 (Low)** | gifts.read | `test_gifts.py` |

Rows: 82. All 59 page files appear at least once. Detail and create pages share rows with their
sections: `[id]`/`new` pages are listed in the first column.

## 3. Gaps and decisions

Priority rules:
- **High**: an operator-managed record that can only be changed by re-entering secrets; or one
  with no way to disable or stop it; or a delete that would destroy evidence. **No delete that
  destroys evidence was found.** The BFF has no DELETE method, and every financial table rejects
  DELETE at the database.
- **Medium**: a correction or lifecycle path is missing, but a workaround exists.
- **Low**: a convenience gap, a read-only view that is not shown, or an intentional rule that is
  worth noting.

### High

**G1 — Correcting a destination card's recipient name (`/banks`).**
- **What is missing:** a way to edit the recipient name (or any stored detail other than priority
  and eligibility) without re-entering secrets. This is missing in both the UI and the API. Today
  the only path is:
  1. Create a new destination by re-entering the full card number.
  2. Archive the old destination.
  3. Re-create every SMS mapping for the new card, which means re-entering the bank account digits.
- **Backend endpoint:** none. The trigger `protect_payment_history` lets `bank_destinations` change
  only `is_active`, `payment_eligible`, `priority` and `updated_at`.
- **Proposed safe action:** a server-side **"replace destination"** action. It creates a new
  destination that reuses the number already stored in private storage, so the browser never
  re-sends it. It writes a new details file with the corrected name and the same fingerprint. It
  copies the enabled SMS mappings to the new destination, reusing the stored account hash, then
  archives the old destination and mappings.
- **What it preserves:** no existing row is changed, so in-flight attempts and history stay tied
  to the old destination.
- **Permissions and safeguards:** payments.manage + sms.manage, audited, Idempotency-Key, confirm
  dialog.
- **Status: NOT implemented — owner decision.** Two reasons. (1) Receiving-address identity is
  deliberately immutable (`protect_payment_history`, spec §4.1 configuration rules). (2) The
  matcher needs exactly one enabled destination per device + SIM + account hash. Copying the
  mappings onto the replacement while the old ones stay enabled makes every credit
  `DESTINATION_AMBIGUOUS` (manual). Disabling the old ones sends the old card's open
  15-minute attempts to manual review. The current path now needs less re-typing: create the
  new card, then disable the old mapping by ID (BUG-001), without the account digits; only the
  new mapping needs them. Decide whether the replace flow is wanted, and accept the
  open-attempt trade-off if so.
- **Status update: IMPLEMENTED (Stage 5B, PR-12b, 2026-11-02)** after the owner's approval
  (spec §6.3): a holder-name correction keeps the card (recorded new details file, same
  number); a new number replaces the card and retires the old one; SMS routes move only once the
  old card can no longer be paid. Backend and BFF; the screen comes in stage 6.

**G2 — Moving an SMS mapping to another device, SIM or card (`/sms`, `Mappings`).**
- **What is missing:** a re-target action in both the UI and the API. Enable/disable by ID is now
  done (`POST payments/mappings/{id}/state`). But moving a mapping after a phone replacement or SIM
  swap requires `POST payments/mappings` with the account digits typed again.
- **Backend endpoint:** none. `set_mapping_state` deliberately keeps device, SIM and account
  identity fixed.
- **Proposed safe action:** a **"copy to device/SIM/card"** action. It creates a new mapping row
  that reuses the stored `account_hash` and disables the source row using `expected_enabled`.
  Existing rows are never edited.
- **Safeguards:** sms.manage, audited, and the ambiguity check is run again.
- **Owner decision needed:** whether re-entering the digits is a deliberate proof step. If it is,
  keep the current behaviour and record that as the decision.
- **Status: IMPLEMENTED (Stage 5B, PR-12b, 2026-11-02)** after the owner's approval (spec
  §6.3; re-typing the digits is no longer a proof step). Disabling or re-enabling a mapping by
  ID without the digits was implemented earlier (BUG-001).

**G3 — Stopping a broadcast (`/broadcasts`).**
- **What is missing:** a cancel/stop control in both the UI and the API. Once queued, a broadcast
  cannot be stopped. `BroadcastJob` has only `cursor`/`complete`.
- **Backend endpoint:** none.
- **Proposed safe action:** a migration adding `cancelled_at`/`cancelled_by`, plus
  `POST broadcasts/{id}/cancel`. Cancel stops future batches only and is reported truthfully as
  partial.
- **What it preserves:** already-sent deliveries and outbox history stay unchanged; cancel is a
  status transition, not a delete.
- **Safeguards:** broadcasts.manage, audited, idempotent.
- **Status: IMPLEMENTED (2026-10-20, branch).**
  - Migration `0029_broadcast_stop` adds `stopped_at`/`stopped_by_admin_id` and the
    `broadcast.stopped` audit action; downgrade refuses while a stop is recorded.
  - `POST /admin/customer-controls/broadcasts/{id}/stop` uses Idempotency-Key and replays the
    same key. A different key on a stopped job returns `409 already_stopped`.
  - Expansion stops, and every recipient not yet sent is recorded as skipped. Sent deliveries
    and outbox history are untouched.
  - Admin Web adds a "توقف ارسال" button with confirmation and a stopped phase.
  - Tests: `test_broadcast_stop.py`, `admin-web.mjs`.

### Medium

**G4 — Roles (`/roles`).**
- **What is missing:** archive, disable and delete, in both the UI and the API.
- **Backend endpoint:** none.
- **Workaround:** remove every grant and unassign the role. That is audited and reversible, which
  is why this is Medium rather than High.
- **Proposed safe action:** archive a role only when no admin has it assigned. Archived roles are
  hidden from the assignment picker and can be restored. Never hard-delete: audit rows reference
  roles. Exclude the owner role.
- **Status: IMPLEMENTED (Stage 5C, 2026-11-02)** — backend and BFF; the screen comes in stage 6.
  See [ADMIN_CAPABILITY_MATRIX.md](../ADMIN_CAPABILITY_MATRIX.md) and `docs/IMPLEMENTATION_STATUS.md`.

**G5 — Wallet manual adjustments (`/wallets/[id]`).**
- **What is missing:** a targeted reversal of a mistaken `cash_grant` or `promotional_grant`, in
  both the UI and the API. The only correction available is `zero_cash`/`zero_promotional`/
  `zero_all`, which also removes legitimate balance.
- **Backend endpoint:** none.
- **Proposed safe action:** a **"reverse adjustment"** that references the original
  control event / journal entry. It posts an equal and opposite balanced entry
  (`correction_kind='reversal'`), limited to the available balance and never touching holds.
  Reason and Idempotency-Key required; needs wallet_admin.adjust or promotional.grant.
- **Status: IMPLEMENTED (Stage 5B, PR-12a, 2026-11-02)** after the owner's approval
  (spec §6.3) — backend and BFF; the screen comes in stage 6.

**G6 — Inventory (`/inventory/[id]`).**
- **What is missing:** a downward stock correction, in both the UI and the API.
  `InventoryInput.add_units` is `ge=0`, so an over-count cannot be reduced; tracking can only be
  turned off.
- **Backend endpoint:** none.
- **Proposed safe action:** add `remove_units`, limited to `available` (reserved units are never
  touched), recorded as an audited `inventory_event`.
- **Status: IMPLEMENTED (2026-10-20, branch).**
  - `InventoryInput.remove_units` (add or remove, never both) is recorded as a `configured`
    event with a negative `added`. The deferred stock-history trigger still checks
    available + reserved + consumed = Σ added.
  - Removing more than free stock returns `409 remove_exceeds_available`.
  - Admin Web adds the field with a signed history display.
  - Tests: `test_inventory.py::test_audited_stock_correction_only_removes_free_units`.

### Low

- **G7 — Test-offer display order.** `PUT test-offers/{id}` accepts `display_order`, but the
  UI always sends the existing value and offers no ordering field. The backend endpoint exists, so
  this is a **UI-only** gap. **IMPLEMENTED 2026-10-20:** ordering field on the test-offer
  detail page (enablement unchanged).
- **G8 — Test grants and reset history.** `GET test-grants` and `GET test-offer-resets/{id}` are
  allow-listed but nothing renders them. **UI-only** gap: add read-only lists on the customer
  tests tab.
- **G9 — Media assets.** There is no unarchive and no label rename; archive is the only action.
  The backend endpoints are missing. Re-uploading is a full workaround. Proposed: an audited
  `POST assets/{id}/restore`. **IMPLEMENTED (Stage 5D, 2026-11-02):** restore and label rename
  (backend and BFF); the screen comes in stage 6.
- **G10 — SMS sender toggle.** Enable/disable runs immediately, without a confirmation dialog;
  on the same page, mapping toggles and parser saves ask for confirmation. **UI-only** gap.
  **IMPLEMENTED 2026-10-20:** confirmation dialog with the effect stated.
- **G11 — Catalog archive.** Archiving a category or product is permanent:
  `catalog.set_category_state`/`set_product_state` raise "Archival is permanent", and the trigger
  makes archived rows immutable. A product's category cannot be changed either.
  Decision: **keep**. Disable is the reversible state and the UI warns before archiving. Allowing
  restore would need an owner decision and a trigger change.
- **G12 — Refund receipts and provider-operation history.** `GET refunds/{id}/receipts` and
  `GET providers/operations/{id}/history` exist but are not proxied. This needs **BFF + UI** only.
  Refund receipts were already deferred in the P4 audit. **IMPLEMENTED (Stage 5D, 2026-11-02):**
  both allow-listed, plus a refund receipt file endpoint and relay; the screen comes in stage 6.
- **G13 — Gift orders.** The read view (`GET gifts`) is not proxied. This needs **BFF + UI** only.
  Gift orders already appear in Orders. **IMPLEMENTED (Stage 5D, 2026-11-02):** BFF and query
  keys; the screen comes in stage 6.
- **G14 — Admin sessions.** There is no list endpoint and no per-session revoke in the UI.
  `DELETE session/{id}` exists but the BFF has no DELETE. Deactivating an admin already revokes all
  of that admin's sessions, which covers emergencies.

### Intentionally NOT deletable or editable (class C) — keep as-is

The records below are financial, legal or security evidence. Ledger balancing, single-use
evidence, idempotency and refund finality depend on them. Every one is protected by a database
trigger, so even direct SQL cannot delete it. Corrections are status transitions, reversals,
refunds, or new versions.

- **Orders and payments:** `service_orders` and `order_funding` (`protect_service_orders`/
  `protect_order_funding`); payment attempts, amount reservations, receipts and late claims
  (`protect_payment_history`).
- **SMS evidence:** SMS events and interpretation (`immutable_sms_events`,
  `protect_sms_processing`).
- **Review decisions:** `protect_payment_reviews`; receipt exclusions
  (`immutable_payment_receipt_exclusions`).
- **Settlement:** accepted payments, allocations, receipt/SMS consumptions and order settlements
  (`immutable_*`, 0009).
- **Ledger:** journal entries and lines (corrections only as reversal/adjustment entries).
- **Wallets:** wallet accounts and holds, top-ups and transfers (transfers are reversed, never
  deleted).
- **Promotions:** promotional grants and allocations; discount policies, snapshots and
  redemptions.
- **Referrals:** relationships, policies and commissions.
- **Refunds:** cases, policies, cards, effects and payouts.
- **Catalog:** published product versions (`protect_catalog_record`).
- **Subscriptions:** subscriptions, terms, usage, provider operations and events
  (`protect_phase2c_record`).
- **Manual services and test offers:** manual services (`guard_e2_manual`); test-offer versions,
  grants and resets (`retain_e1_history`).
- **Operational history:** inventory events; auto-renew events; support messages and events;
  broadcast history.
- **Settings history:** every versioned settings row (`retain_customer_configurations`,
  `payment_policy_versions`, `sms_policies`, `refund_policies`, `backup_policies`).
- **Records and logs:** report exports, bot profile syncs, and the admin audit log.

Banks and destination cards are class B, but the database also forbids deleting them. Deactivate
or archive is the correct and only removal.

## 4. Already compliant

Most operator-managed configuration already offers edit plus disable/restore with an audit trail
and no physical delete. For each entity, the record and its control are:

- **Banks:** edit, deactivate, reactivate.
- **Destination cards:** priority/eligibility edit, archive, reactivate.
- **SMS devices:** edit without re-entering the key; disable/enable.
- **SMS mappings:** list, and toggle by ID with a stale check (no digits needed).
- **Senders:** disable/enable.
- **Parsers:** OFF/SHADOW/AUTO with safety gates and explicit recovery.
- **Payment, SMS, refund and referral policies:** versioned publishing.
- **Discount codes:** edit, disable, enable.
- **Resellers and reseller prices:** deactivate, clear, revision checks.
- **Catalog:** categories and products edit and disable; plan versions immutable with re-selection.
- **Provider connections and provisioning profiles:** edit, disable.
- **Test offers:** enable/disable, versioned terms.
- **Customers:** block/unblock with a reason; assignment.
- **Admins:** deactivate/reactivate, role assignment with stale checks.
- **Support tickets:** close/reopen.
- **Support settings:** edit.
- **Notification templates:** edit, disable non-mandatory events, restore default.
- **Alert thresholds:** edit.
- **Maintenance:** toggle.
- **Auto-renew:** engine toggle and per-service pause.
- **Channels:** enable/archive/unarchive.
- **Guides:** show/hide, remove draft items.
- **Bot texts:** edit, restore default.
- **Banners and bank icons:** set/clear.
- **Brand:** edit.
- **Emoji:** master/per-emoji toggles, reset.
- **Wallet and checkout settings:** off by default, versioned.
- **Backup policy:** edit.
- **Backup archives:** typed-confirmation deletion, with a tombstone and the newest backup
  protected.

Financial records (class C) correctly expose only decisions, reversals, refunds and status
transitions:
- payment review with explicit, reasoned exclusion of reused receipts;
- refund review and payout;
- wallet transfer reversal;
- service disable/enable intents.

Every listed mutation is re-authorized by the backend, and the BFF allow-list is exact. Its
behaviour is tested in `admin-web.mjs`: no DELETE, no restore, no raw SMS.
