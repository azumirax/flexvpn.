# Admin settings register

Documentation of every identified changeable setting (FLEXVPN_SPEC §6 "Admin-editable without
code") and its **actual** backend support. This register is not permission to build missing
configuration: an Admin form exists only where the backend already reads, validates, persists
and applies the value. Updated: Phase 5-B2A completion (2026-10-10) — reseller eligibility and
prices were added as an explicit owner-authorized backend exception (decisions R1–R3); no other
missing setting engine was built.

Legend — Backend: **RW** read+write+persisted+effective · **R** read only · **—** absent.
UI: **Editable** · **Read-only** · **Other screen** · **Deferred** · **None**.

Non-editable invariants (never settings): Telegram authentication, backend authorization and
ownership, CSRF/Origin, ledger balancing, immutable posted journals, single-use payment evidence,
unique exact-amount reservations, idempotency, double-spend / duplicate-settlement prevention,
financial and refund finality, safe provider mutation rules, audit.

## B2A settings (financial operations)

| Setting (key · Persian label) | Purpose | Backend | Read path | Mutation path | Source / validation | Permission | Admin page · UI | Versioning · audit · effect | Tests |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `payment_policy.window_seconds` · مهلت پرداخت | Normal payment window | RW | `GET /admin/payments/policy` | `payment_config.publish_policy` via `POST /admin/payments/policy` | `payment_policy_versions`; `PaymentPolicyInput` (>0) | `payments.manage` | تنظیمات مالی · Editable | New version per publish (`is_current`), `payment_policy.published` audit; attempts keep `policy_version_id` | `test_payments.py`, `test_admin_finance.py` (next attempt uses it) |
| `payment_policy.sms_grace_seconds` · مهلت اضافهٔ پیامک | Late SMS with in-window bank time | RW | same | same | 0–86400 | same | Editable | same | `test_sms_settlement.py` grace tests |
| `payment_policy.late_window_seconds` · مهلت رسید دیرهنگام | Manual late claim window | RW | same | same | 1–86400 | same | Editable | same | `test_payments.py` late claim |
| `payment_policy.initial_uplift / step / max_uplift` · افزایش یکتا | Unique amount uplift (upward only) | RW | same | same | whole tomans, max ≥ initial, step > 0 | same | Editable (tomans) | same; never reduces price | `test_payments.py` uplift/exhaustion, `admin-web.mjs` |
| `payment_policy.receipt_max_bytes / receipt_content_types` · رسید | Receipt limits | RW | same | same | types ⊂ {jpeg,png,pdf} | same | Editable | same; untouched exact byte value preserved by UI | `test_payments.py` receipt validation |
| `sms_policy.verification_mode` · روش تأیید (با کمک پیامک / دستی) | Manual vs SMS-assisted review mode | RW | `GET /admin/payments/sms-policy` | `sms_config.publish_sms_policy` via `POST /admin/payments/sms-policy` | `sms_policies`; `SmsPolicyInput` | read `sms.read`, write `sms.manage` | تنظیمات مالی · Editable | New current row, `sms.configured` audit; applied at next matching/health evaluation | `test_admin_finance.py` (MANUAL ⇒ no AUTO) |
| `sms_policy.replay / heartbeat_stale / heartbeat_offline` · ضد تکرار و سلامت گوشی | Anti-replay and device health thresholds | RW | same | same | 30–3600 s; stale < offline | same | Editable | same | `test_sms_settlement.py` health/outage |
| `sms_policy.drift_*` · تعلیق قالب | Parser drift suspension | RW | same | same | bounded ints | same | Editable | same | parser drift test |
| `sms_policy.unmatched_min/max_rial, recent_attempt_seconds` · اعلان واریز نامرتبط | Unmatched credit notifications | RW | same | same | min ≤ max | same | Editable (exact toman) | same | unmatched notification test |
| `bank_parser.parser_key / mode / profile / recover` · قالب و حالت پیامک | OFF/SHADOW/AUTO per bank; structured template | RW | `GET /admin/payments/parsers` | `sms_config.configure_parser` via `POST /admin/payments/banks/{id}/parser` | `bank_parsers`; new/changed parser must be SHADOW first; suspended needs explicit recover; only mellat/tejarat/structured | read `sms.read`, write `parsers.manage` | پیامک بانکی · Editable | `parser.configured` audit; events snapshot parser at ingest | `test_sms_settlement.py`, `test_bank_parsers.py`, `test_admin_finance.py` |
| `sms_sender` · فرستندهٔ مجاز | Allowed sender aliases, test namespace | RW | `GET /admin/payments/senders` | `configure_sender` via `POST /admin/payments/senders` | namespace/bank immutable; disable instead | write `parsers.manage` | پیامک بانکی · Editable | `sms.configured` audit | `test_admin_finance.py` |
| `sms_device` · گوشی پیامک | Device identity, label, enabled, signing key | RW | `GET /admin/payments/devices` | `save_device` (+`store_signing_key`) via `POST /admin/payments/devices[/{id}]` | key 32–512 bytes, private storage; identity immutable | `sms.manage` | پیامک بانکی · Editable (key write-only) | audit; update forces re-authentication | `test_admin_finance.py` |
| `sms_mapping` · اتصال مقصد به گوشی/سیم | Destination ↔ device/SIM/account | RW | devices view | `map_destination` via `POST /admin/payments/mappings` | SIM 1–16, account digits hashed | `sms.manage` | پیامک بانکی · Editable (digits write-only) | audit | `test_sms_settlement.py` mapping ambiguity |
| `bank` · بانک | Bank name/key/active | RW | `GET /admin/payments/banks` | `save_bank` via `POST /admin/payments/banks[/{id}]` | key `^[a-z0-9_-]{1,64}$` | `payments.manage` | بانک‌ها و کارت‌ها · Editable | `bank.saved` audit; attempts snapshot `bank_name` | `test_admin_finance.py` |
| `bank.icon_asset_id` · نماد بانک | Bank icon | R | banks view | none (no icon asset upload/registry) | — | — | Read-only (kept on save) | — | — · **Missing**: asset upload contract; deferred (B3/Phase 6) |
| `destination` · کارت/حساب/شبا | Transfer destinations, replacement | RW | banks view (masked) | `store_transfer_details`+`create_destination`, `set_destination_state` | number write-only; identity immutable → replace by new + archive | `payments.manage` | بانک‌ها و کارت‌ها · Editable | `destination.saved`; attempts keep `destination_id` | `test_payments.py`, `test_admin_finance.py` |
| `refund_policy.enabled / time_seconds / traffic_bytes / policy_text` · سیاست بازپرداخت | Self-service + eligibility limits (defaults OFF, 24 h, 200 MB decimal) | RW | `GET /admin/refunds/policy` | `refunds.publish_policy` via `POST /admin/refunds/policy` | `refund_policies`; `PolicyInput` | read `refunds.read`, write `refunds.policy.manage` | تنظیمات مالی · Editable | New row per publish, `refund.configured`; cases freeze `policy_id` + evidence | `test_refunds.py`, `test_admin_finance.py` |
| `referral_policy.rate_bps` · نرخ پورسانت | Direct one-level commission | RW | `GET /admin/customer-controls/referral-rate`, `/admin/referrals/policies` | `referrals.publish_rate` via `POST …/referral-rate` | 0–10000 bps | read `referral.read`, write `referral.manage` | تنظیمات مالی · Editable; history on معرفی و پورسانت | New row per publish; commission stores `policy_id`; absent policy ⇒ 0 | `test_promotions_controls.py`, `test_admin_finance.py` |
| `discount_code.*` · کد تخفیف | Percentage/fixed, products, purchase/renewal, new buyer, window, limits, enabled | RW | `GET /admin/discount-codes` | `promotions.save_discount` via `POST …/discounts` | `DiscountInput`; bps / rials | read `discounts.read`, write `discounts.manage` | تخفیف‌ها · Editable | New policy + revision per save; orders keep `DiscountSnapshot`; redemption only at settlement | `test_promotions_controls.py` (race, snapshot immutability), `test_admin_finance.py` |
| `reseller` · نماینده | Reseller eligibility of an existing verified customer (owner R1) | RW | `GET /admin/resellers[/resolve]` | `reseller_pricing.set_reseller` via `POST /admin/resellers/{user_id}` (`active`, `expected_revision`) | `resellers` (one row per customer, revision, never deleted) | read `resellers.read`, write `resellers.manage` | نمایندگان · Editable | `reseller.changed` audit; new quotes only; never an Admin grant | `test_resellers.py` |
| `reseller_price` · قیمت نماینده | Separate reseller price per plan, bound to its current immutable version (R1–R3) | RW | `GET /admin/reseller-prices[/{product_id}]`, `GET /admin/resellers/preview` | `reseller_pricing.set_price` via `POST /admin/reseller-prices/{product_id}` (`product_version_id`, `expected_revision`, `price_rial` or null) | `reseller_prices` append-only revisions; integer rials, `0 < price ≤ list price`; stale version/revision refused | read `resellers.read`, write `resellers.manage` | نمایندگان › قیمت ویژه · Editable (toman ≤ 1 decimal = exact rial) | `reseller_price.set` audit; orders freeze the cited revision (`order_reseller_quotes`); new version never inherits; no discount stacking | `test_resellers.py`, `test_reseller_migration.py`, `admin-web.mjs` |
| `promotional_grant` · اعتبار هدیه | Per-customer grant with source and expiry | RW (operation, not a setting) | `GET …/promotional-grants/{user}` | `adjust_wallet(action=promotional_grant)` | amount > 0, future expiry | `promotional.grant` | کیف پول کاربر · Editable | ledger entry + `customer.controlled` audit | `test_promotions_controls.py` |

## Settings belonging to other screens / phases (registered, not implemented in B2A)

| Setting | Backend | Existing API | Intended page / phase | Notes |
| --- | --- | --- | --- | --- |
| Plans, prices, costs, durations, traffic, categories | RW | `/admin/catalog/*` | پلن‌ها و قیمت (B1, done) | Immutable versions |
| Inventory, renewal stock toggle | RW | `/admin/inventory/*` | موجودی (B1, done) | |
| Provider Groups/Profiles, TestOffers | RW | B1 APIs | B1 screens (done) | Credentials stay server-side |
| Service validity / auto-renew settings | RW | `/admin/service-validity/settings`, `/admin/auto-renew/settings` | Later (B3 settings console) | API exists; no B2A UI |
| Notification thresholds (80/90 %, 24 h/6 h) | RW | `/admin/notification-settings` | B2B — done (استودیوی اعلان‌ها › آستانهٔ هشدارها) | Q45/F22 |
| Notification templates | RW | `/admin/customer-controls/notifications`, `…/notification-templates[/{event}]` | B2B — done (استودیوی اعلان‌ها) | |
| Channel membership | RW | `/admin/customer-controls/channels` | B3 | |
| Guides / client imports | RW | `/admin/customer-controls/guides` | B3 | |
| Support configuration | RW | `/admin/customer-controls/support` | B2B — done (تنظیمات پشتیبانی) | |
| Broadcasts | operation | `/admin/customer-controls/broadcasts` | B2B — done (ارسال همگانی) | |
| Bot appearance / premium emoji | RW (bot-side) | Telegram admin panel | B3 | |
| Maintenance switch and message | partial (charging gate) | — | B3 | Native rendering deferred |
| Backup interval / retention | — | — | B3 | Q55 |
| Terms / privacy / site copy / banners | — | — | B3 | Q56 |

## Flex OS TASK 1 (2026-10-11)

No setting was added, removed or made editable. Existing editors on تنظیمات مالی now use the
shared Studio unsaved-change guard (browser unload, in-app links, Telegram close confirmation
when supported). Spotlight lists the existing settings sections above as navigation-only entries
filtered by their read permission. Notification templates, thresholds and support settings
remain TASK 2.

Completion pass: the Admin appearance (Light / Graphite Dark / System) is a **per-device
presentation preference** stored in the browser (`localStorage` key `flexos:theme`), not a
server setting; it is not audited or synced and grants nothing. The orders list gained a
read-only `fulfillment` filter (no setting).

## Missing backend capability (deliberately NOT implemented)

| Setting | Desired management | Missing backend | Spec | Owner clarification | Phase |
| --- | --- | --- | --- | --- | --- |
| Wallet top-up bonus tiers | Tiered % bonus | No top-up flow or tier model | Q34 | Yes (tiers, caps, promo vs cash) | Later |
| Payment/checkout acknowledgment friction (F16) | Initial 5 s disabled acknowledgment; Admin-set count of prior successful visits/payments after which the friction is suppressed | No persisted checkout-UX setting and no per-customer successful visit/payment counter exposed to the Mini App; client timer alone is not security | §Payments, F16 (not a refund rule — earlier B2A text was wrong) | No (values approved, model missing) | Payment-only Mini App / checkout phase |
| Bank icons | Upload/select icon | No icon asset registry/upload | Q27 | No | B3 / Phase 6 |
| Abuse rules | Configurable abuse thresholds | No model | Q63 | Yes | Later |
| Campaigns / lotteries | Configurable campaigns | No model beyond discount codes and grants | Q46 | Yes | Later |

## Telegram Admin Quick Operations (2026-10-11)

No new editable setting. New permission `subscriptions.manual_free` (scopable; Persian label
«ساخت رایگان سرویس از ربات تلگرام») appears in the existing role editor and is granted only
explicitly. The «رو به اتمام» stock hint (≤ 5 units) is presentation-only and not a setting
(owner question Q-T3).

## Phase 5-B2B (2026-10-11)

| Setting (key · Persian label) | Backend | Read path | Mutation path | Validation | Permission | Admin page · UI | Versioning · audit · effect | Tests |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `notifications.templates[event].text / enabled` · متن و فعال‌بودن اعلان | RW | `GET /admin/customer-controls/notification-templates` (+`revision`) | `POST /admin/customer-controls/notification-templates/{event}` (`expected_revision`) — or existing whole-map `POST …/notifications` | per-event variable allow-list, no spec/conversion, ≤1500, non-blank; mandatory events cannot be disabled; restore = remove override | read `notification_settings.read`, write `notification_settings.manage` | استودیوی اعلان‌ها · Editable | new `CustomerConfiguration(kind=notifications)` row per save, `customer.configured` audit, stale 409; `notifications.render` uses it | `test_phase5b2b_communications.py`, `admin-web.mjs` |
| `alerts.usage[] / alerts.time[]` · آستانهٔ هشدار مصرف و زمان | RW | `GET /admin/notification-settings` | `POST /admin/notification-settings` | 1–99 %, 1 s–365 d, ≤10 each, unique | same | استودیوی اعلان‌ها › آستانهٔ هشدارها · Editable | new `RenewalSettings` row, `renewal.configured` audit; `evaluate_alerts` once per cycle, highest/most urgent only | same |
| `support.label / message / contact_url` · تنظیمات پشتیبانی | RW | `GET /admin/customer-controls/configuration/support` | `POST /admin/customer-controls/support` | label 1–200, message ≤4000, http(s) URL | `support.manage` | تنظیمات پشتیبانی · Editable | new `CustomerConfiguration(kind=support)` row + audit; bot `customer_content` | same |

Not settings and not editable: queue semantics, three-open-ticket cap, seven-day customer reopen
window, attachment types/10 MB, broadcast audiences, delivery retry/flood/uncertain rules.
