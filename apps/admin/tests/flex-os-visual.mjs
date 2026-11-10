// Flex OS browser verification (optional, local). Runs the production Admin build behind a
// synthetic fake backend and drives it with Playwright Chromium: layout at the required widths,
// Android-like and iOS-like *emulation* (Chromium only; not WebKit, not a real device), Back and
// layer behaviour, Spotlight, simulated Telegram WebApp host and keyboard resize.
//
// Usage (after `npm run build --workspace=@flexvpn/admin`):
//   PLAYWRIGHT_MODULE=/path/to/node_modules/playwright SHOTS=/tmp/shots node tests/flex-os-visual.mjs
// Playwright is intentionally not a project dependency. All data below is synthetic.

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdirSync } from "node:fs";
import http from "node:http";
import { createRequire } from "node:module";

import { B2B_PERMISSIONS, b2bRoute, b2bState, BROADCAST_ID, PNG, TICKET_ID } from "./b2b-fixtures.mjs";

const require = createRequire(import.meta.url);
const { chromium, devices } = require(process.env.PLAYWRIGHT_MODULE ?? "playwright");
const SHOTS = process.env.SHOTS ?? "/tmp/flex-os-shots";
mkdirSync(SHOTS, { recursive: true });

const UUID = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const now = Date.now();
const iso = (minutesAgo) => new Date(now - minutesAgo * 60_000).toISOString();
const ALL = [
  "users.read", "users.manage", "users.block", "subscriptions.read", "subscriptions.manage", "catalog.read", "catalog.manage",
  "pricing.read", "pricing.manage", "inventory.read", "inventory.manage", "providers.read", "providers.manage", "trials.read",
  "trials.manage", "admins.read", "admins.manage", "roles.read", "roles.manage", "audit.read", "orders.read", "resellers.read",
  "resellers.manage", "payment_review.read", "payment_review.accept", "payment_review.reject", "payment_review.cash_credit",
  "sms.read", "sms.manage", "parsers.manage", "payments.manage", "wallet_admin.read", "wallet_admin.adjust", "refunds.read",
  "refunds.review", "refunds.payout", "refunds.policy.manage", "discounts.read", "discounts.manage", "promotional.read",
  "promotional.grant", "referral.read", "referral.manage", "auto_renew.read", "auto_renew.manage", ...B2B_PERMISSIONS,
];
const PROFILES = {
  owner: { username: "flex_owner_with_a_long_name", is_owner: true, permissions: ALL, scopes: {}, session_expires_at: iso(-600) },
  support: { username: "support_agent", is_owner: false, permissions: ["users.read"], scopes: { "users.read": "own" }, session_expires_at: iso(-600) },
  reviewer: { username: null, is_owner: false, permissions: ["payment_review.read", "payment_review.accept"], scopes: {}, session_expires_at: iso(-600) },
};
const credentialFor = (role) => `fvas_${`${role}-`.padEnd(43, "0")}`;
const roleOf = (cookie) => {
  const match = /__Host-flexvpn_admin_session=fvas_([a-z]+)-/.exec(cookie ?? "");
  return match?.[1] ?? null;
};

const customer = (n, username) => ({ user_id: UUID(n), telegram_id: 7_000_000_000 + n, username });
const page = (items, total = items.length) => ({ items, page: 1, page_size: 25, total });
const overview = (role) => {
  const p = PROFILES[role].permissions;
  const signals = [];
  if (p.includes("payment_review.read")) signals.push({ key: "payment_reviews_pending", count: 3, capped: false, oldest_at: iso(95) });
  if (p.includes("refunds.read")) signals.push({ key: "refunds_pending_review", count: 1, capped: false, oldest_at: iso(20) }, { key: "refunds_payout_pending", count: 0, capped: false, oldest_at: null });
  if (p.includes("orders.read")) signals.push({ key: "fulfillment_manual_review", count: 1, capped: false, oldest_at: iso(40) }, { key: "fulfillment_delayed", count: 0, capped: false, oldest_at: null });
  if (p.includes("subscriptions.read")) signals.push({ key: "services_error", count: 2, capped: false, oldest_at: iso(300) });
  if (p.includes("providers.read")) signals.push({ key: "provider_operations_uncertain", count: 0, capped: false, oldest_at: null });
  if (p.includes("sms.read")) signals.push({ key: "sms_unprocessed", count: 100, capped: true, oldest_at: iso(3) });
  return {
    observed_at: new Date().toISOString(),
    signals,
    readiness: { database: true, schema: true, redis: true },
    sms_devices: p.includes("sms.read") ? { total: 2, health: { ONLINE: 1, STALE: 1, OFFLINE: 0, DISABLED: 0 }, last_heartbeat_at: iso(2) } : null,
    providers: p.includes("providers.read") ? { enabled_connections: 1, latest_group_verified_at: iso(60) } : null,
    outbox: PROFILES[role].is_owner ? { pending: { key: "outbox_pending", count: 4, capped: false, oldest_at: iso(1) }, failed: { key: "outbox_failed", count: 0, capped: false, oldest_at: null } } : null,
  };
};
const CUSTOMER = { ...customer(1, "Ali_Rezaei_Very_Long_Username_32"), created_at: iso(9000), blocked: false, service_count: 2, assigned_admin_id: UUID(900), assigned_admin_username: "support_agent" };
const ORDERS = [
  { id: UUID(11), kind: "purchase", gift: false, status: "reserved", purchaser: customer(1, "Ali_Rezaei_Very_Long_Username_32"), product_name: "پلن طلایی ۳۰ روزه — ۱۰۰ گیگابایت (ویژهٔ تست طولانی نام)", selling_price_rial: 2_500_000, price_policy: "list_price", discount_amount_rial: 0, service_amount_rial: 2_500_000, created_at: iso(30), latest_attempt_status: "evidence_submitted", settled: false, fulfillment_state: null, fulfillment_problem_at: null },
  { id: UUID(12), kind: "renewal", gift: true, status: "paid", purchaser: customer(2, null), product_name: "Silver 60d", selling_price_rial: 1_200_000, price_policy: "reseller_price", discount_amount_rial: 0, service_amount_rial: 1_100_000, created_at: iso(300), latest_attempt_status: "accepted", settled: true, fulfillment_state: "manual_review", fulfillment_problem_at: iso(40) },
  { id: UUID(13), kind: "purchase", gift: false, status: "paid", purchaser: customer(3, "late_delivery"), product_name: "Bronze 7d", selling_price_rial: 500_000, price_policy: "list_price", discount_amount_rial: 0, service_amount_rial: 500_000, created_at: iso(90), latest_attempt_status: "accepted", settled: true, fulfillment_state: "pending", fulfillment_problem_at: iso(20) },
];
const SERVICES = [
  { id: UUID(21), user_id: UUID(1), telegram_id: 7_000_000_001, username: "Ali_Rezaei_Very_Long_Username_32", label: "سرویس شخصی علی", kind: "paid", state: "active", plan_name: "پلن طلایی", traffic_bytes: 100e9, activation_at: iso(1000), expiry_at: iso(-20000), created_at: iso(1000), pending_operation: null, suspended_reason: null },
  { id: UUID(22), user_id: UUID(1), telegram_id: 7_000_000_001, username: null, label: null, kind: "trial", state: "error", plan_name: "Trial 1h", traffic_bytes: 1e9, activation_at: null, expiry_at: null, created_at: iso(500), pending_operation: "provision", suspended_reason: null },
];
const REVIEW_LIST = [{ id: UUID(31), attempt_id: UUID(32), order_id: UUID(11), customer: customer(1, "Ali_Rezaei_Very_Long_Username_32"), expected_amount_rial: 2_500_070, bank_name: "ملت", reasons: ["AMOUNT_MISMATCH", "NO_SMS"], created_at: iso(95), decision: null, decided_at: null, receipt_count: 1, sms_count: 0 }];
const REVIEW = { id: UUID(31), order_id: UUID(11), customer_id: UUID(1), expected_amount_rial: 2_500_070, deadline: iso(-30), receipt_ids: [], receipt_times: [], sms: [], late_claim_at: null, reasons: ["AMOUNT_MISMATCH"], decision: null, actor_admin_id: null, note: null, actual_amount_rial: null, decided_at: null };
const ORDER_DETAIL = { ...ORDERS[0], beneficiary: ORDERS[0].purchaser, product_version_id: UUID(41), traffic_bytes: 100e9, duration_days: 30, discount_code: null, target_subscription_id: null, subscription_id: null, closed_at: null, funding: { mode: "cash", cash_rial: 0, promotional_rial: 0, bank_base_rial: 2_500_000 }, holds: [], attempts: [], settlement: null, fulfillment: null, refunds: [], product_id: UUID(40), reseller_price_id: null };

const B2B = b2bState(now);
const routes = (role, url) => {
  const path = url.pathname.replace(/^\/admin\//, "");
  const q = url.searchParams;
  const b2b = b2bRoute(B2B, path, q, PROFILES[role].permissions);
  if (b2b) return b2b.status ? { __status: b2b.status } : b2b.body;
  if (path === "me") return PROFILES[role];
  if (path === "operations/overview") return overview(role);
  if (path === "search") {
    const text = q.get("q") ?? "";
    const hits = [];
    if (/^\d+$/.test(text) && PROFILES[role].permissions.includes("users.read")) hits.push({ kind: "customer", id: UUID(1), title: "@Ali_Rezaei_Very_Long_Username_32", subtitle: text, status: null, parent_id: null });
    if (/پلن/.test(text) && PROFILES[role].permissions.includes("catalog.read")) hits.push({ kind: "product", id: UUID(40), title: "پلن طلایی ۳۰ روزه", subtitle: "ویژه", status: "available", parent_id: UUID(39) });
    return { query: text, interpreted_as: /^\d+$/.test(text) ? "telegram_id" : "text", hits };
  }
  if (path === "customers") return page([CUSTOMER, { ...CUSTOMER, ...customer(2, null), blocked: true, assigned_admin_id: null, assigned_admin_username: null }]);
  if (path.startsWith("customers/")) return CUSTOMER;
  if (path === "orders") {
    observedQueries.push(url.search);
    const f = q.get("fulfillment");
    return page(ORDERS.filter((o) => (!q.get("status") || o.status === q.get("status")) && (!f || (f === "delayed" ? o.fulfillment_state === "pending" && o.fulfillment_problem_at : o.fulfillment_state === f))));
  }
  if (path.startsWith("orders/")) return ORDER_DETAIL;
  if (path === "services") return page(q.get("state") ? SERVICES.filter((s) => s.state === q.get("state")) : SERVICES);
  if (path.startsWith("services/")) return { ...SERVICES[0], provider_name: "PasarGuard-DE", group_name: "Germany — Frankfurt (پیش‌فرض)", duration_days: 30, duration_seconds: 2_592_000, sync_status: "fresh", last_synced_at: iso(5), remaining_bytes: 40e9, usage_observed_at: iso(5), can_disable: true, can_enable: false };
  if (path === "payments/reviews") return page(q.get("state") === "decided" ? [] : REVIEW_LIST);
  if (path.startsWith("payments/reviews/")) return REVIEW;
  if (path.startsWith("wallets/") && path !== "wallets/resolve") return { customer: customer(1, "Ali_Rezaei_Very_Long_Username_32"), cash: { posted_rial: 5_000_000, held_rial: 0, available_rial: 5_000_000 }, promotional: { posted_rial: 120_000, held_rial: 20_000, available_rial: 100_000 }, holds: [], events: [] };
  if (path === "wallets") return [{ user_id: UUID(1), cash_rial: 5_000_000, promotional_rial: 120_000, cash_held_rial: 0, promotional_held_rial: 20_000, customer: customer(1, "Ali_Rezaei_Very_Long_Username_32") }];
  if (path === "refunds") return [{ id: UUID(51), order_id: UUID(12), state: "PENDING_REVIEW", category: "ORDINARY", cash_rial: 1_100_000, promo_rial: 0, bank_rial: 0, created_at: iso(20), claimed_card_masked: null }];
  if (path === "resellers/resolve") return { user_id: UUID(1), telegram_id: 7_000_000_001, username: "Ali", customer_active: true, reseller_active: true, revision: 2, updated_at: iso(100) };
  if (path === "resellers") return page([{ user_id: UUID(1), telegram_id: 7_000_000_001, username: "Ali_Rezaei_Very_Long_Username_32", customer_active: true, reseller_active: true, revision: 2, updated_at: iso(100) }]);
  if (path === "reseller-prices") return page([{ product_id: UUID(40), product_name: "پلن طلایی ۳۰ روزه", category_name: "ویژه", selectable: true, version_id: UUID(41), version_number: 3, traffic_bytes: 100e9, duration_days: 30, list_price_rial: 2_500_000, reseller: { id: UUID(42), revision: 1, price_rial: 2_000_000, list_price_rial: 2_500_000, is_current: true, created_at: iso(100) } }]);
  if (path === "finance/payments") return page([{ id: UUID(61), customer: customer(2, null), amount_rial: 1_100_000, purpose: "ORDER", provenance: "MANUAL", review_id: UUID(31), order_id: UUID(12), journal_entry_id: UUID(62), created_at: iso(290) }]);
  if (path === "finance/journal") return page([{ id: UUID(62), description: "تسویهٔ سفارش", business_reference: "order:12", correction_kind: null, posted_at: iso(290), amount_rial: 1_100_000 }]);
  if (path === "admins") return page([{ id: UUID(900), username: "support_agent", telegram_id: 123456789, is_active: true, is_owner: false, roles: [{ id: UUID(950), name: "پشتیبانی" }] }, { id: UUID(901), username: "flex_owner_with_a_long_name", telegram_id: 100000001, is_active: true, is_owner: true, roles: [{ id: UUID(951), name: "owner" }] }]);
  if (path === "payments/policy") return { id: UUID(70), created_at: iso(5000), window_seconds: 1800, sms_grace_seconds: 300, late_window_seconds: 3600, initial_uplift_toman: 1, step_toman: 1, max_uplift_toman: 999, receipt_max_bytes: 5_000_000, receipt_content_types: ["image/jpeg", "image/png"] };
  if (path === "refunds/policy") return { id: UUID(71), enabled: false, time_seconds: 86400, traffic_bytes: 200_000_000, policy_text: "" };
  if (path === "customer-controls/referral-rate") return { id: null, rate_bps: 500 };
  if (path === "payments/sms-policy") return { id: null, verification_mode: "MANUAL", replay_seconds: 600, heartbeat_stale_seconds: 300, heartbeat_offline_seconds: 900, drift_min_samples: 20, drift_unknown_percent: 30, drift_window_seconds: 3600, unmatched_min_rial: 100000, unmatched_max_rial: 100000000, recent_attempt_seconds: 3600 };
  if (path === "manual-service/options") return [{ product_id: UUID(40), plan_name: "پلن طلایی", category_name: "ویژه", traffic_bytes: 100e9, duration_days: 30, profile_id: UUID(80), profile_label: "Default", group_name: "DE-1", group_verified_at: iso(60), stock_limited: false, stock_available: 0 }];
  if (path === "customer-controls/users/" + UUID(1) + "/block") return { blocked: false };
  if (path === "test-grants" || path.startsWith("test-offer-resets") || path.startsWith("customer-controls/promotional-grants/")) return [];
  // Secondary pages (synthetic shapes matching the page interfaces).
  if (/^subscriptions\/[^/]+\/history$/.test(path)) return [{ id: UUID(201), state: "on_hold", effective_at: iso(1000) }, { id: UUID(202), state: "active", effective_at: iso(900) }];
  if (path.startsWith("finance/journal/")) return { id: UUID(62), description: "تسویهٔ سفارش پلن طلایی", business_reference: `order:${UUID(12)}`, status: "posted", correction_kind: null, posted_at: iso(290), lines: [{ side: "debit", amount_rial: 1_100_000, account_code: "1100", account_name: "بانک — کارت مقصد", classification: "asset" }, { side: "credit", amount_rial: 1_100_000, account_code: "4100", account_name: "درآمد فروش سرویس", classification: "revenue" }] };
  if (path.startsWith("refunds/") && path !== "refunds/policy") return { id: UUID(51), order_id: UUID(12), user_id: UUID(2), subscription_id: UUID(21), state: "PENDING_REVIEW", category: "ORDINARY", cash_rial: 1_100_000, promo_rial: 0, bank_rial: 0, created_at: iso(20), decided_at: null, rejection_reason: null, claimed_card_masked: null, eligibility: { eligible: true, reason: "ELIGIBLE", evaluated_at: iso(20), settled_at: iso(290), time_seconds: 86400, traffic_limit_bytes: 200_000_000, consumed_bytes: 1_000_000, subscription_state: "active" }, list_price_rial: 1_200_000, discount_rial: 0, effects: [{ kind: "cash", amount_rial: 1_100_000, journal_entry_id: null }], audit: [{ action: "refund.requested", created_at: iso(20) }], payout: null };
  if (path === "payments/sms") return page([{ id: UUID(301), device_label: "گوشی پیامک ۱", sender: "+98-BANK-MELLAT", is_test: false, mode: "SMS_ASSISTED", device_received_at: iso(3), ingested_at: iso(3), category: "CREDIT", amount_rial: 2_500_070, outcome: "REVIEW", reasons: ["AMOUNT_MISMATCH"] }]);
  if (path.startsWith("payments/sms/")) return { event_id: UUID(301), is_test: false, mode: "SMS_ASSISTED", sender: "+98-BANK-MELLAT", device_received_at: iso(3), ingested_at: iso(3), signature_at: iso(3), parser: { parser_key: "mellat", parser_version: 2, category: "CREDIT", amount_rial: 2_500_070 }, candidates: [UUID(32)], outcome: "REVIEW", reasons: ["AMOUNT_MISMATCH"] };
  if (path === "payments/devices") return [{ id: UUID(310), label: "گوشی پیامک ۱", external_id: "android-device-001", health: "ONLINE", last_heartbeat: iso(1), last_sms: iso(3), last_app_start: iso(600), destinations: [{ destination_id: UUID(321), sim_number: 1, bank_id: UUID(320), effective_mode: "MANUAL" }] }];
  if (path === "payments/parsers") return [{ id: UUID(320), name: "ملت", is_active: true, parser: { parser_key: "mellat", mode: "SHADOW", suspended: false, profile: null, activated_at: iso(5000) }, destinations: [{ id: UUID(321), kind: "card", is_active: true, created_at: iso(6000) }] }];
  if (path === "payments/senders") return [{ id: UUID(330), identity: "+98-BANK-MELLAT", bank_id: UUID(320), is_test: false, enabled: true }];
  if (path === "payments/banks") return [{ id: UUID(320), key: "mellat", name: "ملت", icon_asset_id: null, is_active: true, parser: { parser_key: "mellat", mode: "SHADOW", suspended: false }, destinations: [{ id: UUID(321), kind: "card", is_active: true, payment_eligible: true, priority: 1, created_at: iso(6000), recipient_name: "نام گیرندهٔ نمونه", number_masked: "•••• 0000", sms_ready: true, sms_reasons: [], sms_mappings: 1 }] }];
  if (path === "catalog/categories") return [{ id: UUID(39), name: "ویژه", description: "پلن‌های پرسرعت با پشتیبانی اولویت‌دار", display_order: 1, state: "available" }, { id: UUID(38), name: "اقتصادی", description: null, display_order: 2, state: "disabled" }];
  if (/^catalog\/categories\/[^/]+\/products$/.test(path)) return [{ id: UUID(40), name: "پلن طلایی ۳۰ روزه — ۱۰۰ گیگابایت", state: "available" }];
  if (path === "customer-controls/configuration/wallet") return { topup_enabled: true, topup_min_rial: 100_000, topup_max_rial: 50_000_000, topup_presets_rial: [1_000_000, 5_000_000], bonus_enabled: false, bonus_tiers: [], bonus_expiry_days: null, transfer_enabled: false, transfer_min_rial: null, transfer_max_rial: null, transfer_daily_count: null, transfer_daily_max_rial: null };
  if (path === "customer-controls/configuration/checkout") return { acknowledgement_seconds: 5, acknowledgement_success_threshold: 3 };
  if (path === "wallet-topups") return [{ id: UUID(97), customer: customer(1, "Ali_Rezaei_Very_Long_Username_32"), amount_rial: 1_000_000, bonus_rate_bps: 0, bonus_rial: 0, status: "pending", payment_state: "awaiting_evidence", created_at: iso(15) }];
  if (path === "wallet-transfers") return [{ id: UUID(98), sender: customer(1, "Ali_Rezaei_Very_Long_Username_32"), recipient: customer(2, null), amount_rial: 500_000, created_at: iso(60), reversed_at: null, reversal_reason: null }];
  if (path === "providers/operations") return q.get("status") === "uncertain" ? [{ id: UUID(87), subscription_id: UUID(21), business_key: UUID(88), term_id: UUID(89), operation_type: "renew", status: "uncertain", created_at: iso(40), started_at: iso(40), completed_at: null, evidence_ref: null, error_code: "provider.timeout" }] : [];
  if (path.startsWith("auto-renew/")) return { subscription_id: UUID(21), user_id: UUID(1), desired_enabled: true, admin_paused: false, operational_state: "ACTIVE", reason: null, last_evaluated_at: iso(30), attempts: [], history: [] };
  if (/^catalog\/products\/[^/]+\/versions$/.test(path)) return [{ id: UUID(43), version_number: 2, duration_days: 30, traffic_bytes: 80e9, selling_price_rials: 2_000_000, cost_per_gb_rials: 15_000, availability: "available", is_current: false, created_at: iso(9000) }, { id: UUID(41), version_number: 3, duration_days: 30, traffic_bytes: 100e9, selling_price_rials: 2_500_000, cost_per_gb_rials: 15_000, availability: "available", is_current: true, created_at: iso(5000) }];
  if (path.startsWith("catalog/products/")) return { id: UUID(40), name: "پلن طلایی ۳۰ روزه — ۱۰۰ گیگابایت", state: "available" };
  if (path === "provisioning-profiles") return [{ id: UUID(80), label: "Default — DE", enabled: true, provider_connection_id: UUID(81), provider_group_id: UUID(82), display_order: 1 }];
  if (path === "discount-codes") return [{ id: UUID(90), code: "NOWRUZ1405", enabled: true, revision: 2, updated_at: iso(800), redemptions: 7, settings: { code: "NOWRUZ1405", kind: "percentage", value: 1500, product_ids: [], order_kind: "both", new_user_only: false, starts_at: null, ends_at: null, max_total_uses: 100, max_uses_per_user: 1, enabled: true } }];
  if (path === "referrals/policies") return [{ id: UUID(95), rate_bps: 500, created_at: iso(9000) }];
  if (path === "referrals/commissions") return page([{ order_id: UUID(12), referrer: customer(1, "Ali_Rezaei_Very_Long_Username_32"), buyer: customer(2, null), rate_bps: 500, base_rial: 1_100_000, amount_rial: 55_000, journal_entry_id: UUID(63), created_at: iso(290) }]);
  if (path === "inventory") return page([{ product_id: UUID(40), plan_name: "پلن طلایی ۳۰ روزه", category_name: "ویژه", product_state: "available", limited: true, count_renewals: false, available: 12, reserved: 1, consumed: 30 }]);
  if (/^inventory\/[^/]+\/history$/.test(path)) return [{ id: UUID(401), kind: "added", added: 20, available: 20, reserved: 0, consumed: 0, created_at: iso(9000) }];
  if (path.startsWith("inventory/")) return { enabled: true, count_renewals: false, available: 12, reserved: 1, consumed: 30, sold_out: false };
  // Issue #78/#83 shapes (this fixture predated them).
  if (path === "providers/compatibility" || path === "providers/secret-slots" || path === "providers/cutover-holds") return [];
  if (path === "providers/connections") return [{ id: UUID(81), name: "PasarGuard اصلی", endpoint: "https://panel.example.test:8443", enabled: true }];
  if (/^providers\/connections\/[^/]+\/groups$/.test(path)) return [{ id: UUID(82), provider_connection_id: UUID(81), external_id: "12", name: "Germany — Frankfurt", enabled: true, verified_at: iso(60) }];
  if (path === "test-offers") return [{ id: UUID(85), enabled: true, display_order: 1 }];
  if (/^test-offers\/[^/]+\/versions$/.test(path)) return [{ id: UUID(86), version_number: 1, display_name: "تست یک‌ساعته", description: "برای آشنایی با کیفیت سرویس", traffic_bytes: 500e6, duration_seconds: 3600, profile_id: UUID(80), created_at: iso(5000) }];
  if (path.startsWith("test-offers/")) return { offer: { id: UUID(85), enabled: true, display_order: 1 }, terms: { id: UUID(86), version_number: 1, display_name: "تست یک‌ساعته", description: "برای آشنایی با کیفیت سرویس", traffic_bytes: 500e6, duration_seconds: 3600, profile_id: UUID(80), created_at: iso(5000) } };
  if (path.startsWith("admins/")) return { id: UUID(900), telegram_id: 123456789, username: "support_agent", is_active: true, is_owner: false, roles: [{ id: UUID(950), name: "پشتیبانی" }], permissions: [{ code: "users.read", scope: "own" }], assigned_customers: 1 };
  if (path === "roles") return [{ id: UUID(950), name: "پشتیبانی", version: 3, is_system: false, permission_count: 1, admin_count: 1 }, { id: UUID(951), name: "owner", version: 1, is_system: true, permission_count: 1, admin_count: 1 }];
  if (path.startsWith("roles/")) return { id: UUID(950), name: "پشتیبانی", version: 3, is_system: false, permissions: [{ code: "users.read", scope: "own" }] };
  if (path === "permissions") return ALL.map((code) => ({ code, scopable: ["users.read", "users.block", "subscriptions.read", "subscriptions.manage"].includes(code) }));
  if (path === "audit") return { items: [{ id: UUID(501), created_at: iso(5), action: "payment_review.decided", actor_kind: "admin", actor_username: "flex_owner_with_a_long_name", target_type: "payment_review", target_ref: UUID(31) }], page: 1, page_size: 25, has_more: false };
  return page([]);
};

const observedForbidden = [];
const posted = [];
let failRefresh = false;
const observedQueries = [];
const backend = http.createServer((request, response) => {
  const url = new URL(request.url, "http://backend");
  const role = roleOf(request.headers.cookie);
  if (!role || !PROFILES[role]) {
    response.writeHead(401, { "content-type": "application/json" }).end('{"detail":"unauthenticated"}');
    return;
  }
  const overviewCodes = ["payment_review.read", "refunds.read", "orders.read", "subscriptions.read", "providers.read", "sms.read"];
  if (url.pathname === "/admin/operations/overview" && !PROFILES[role].is_owner && !PROFILES[role].permissions.some((c) => overviewCodes.includes(c))) {
    observedForbidden.push(role);
    response.writeHead(403, { "content-type": "application/json" }).end('{"detail":"forbidden"}');
    return;
  }
  if (request.method !== "GET") {
    // Mutations are recorded (P4 audit checks exact payloads) and acknowledged.
    let body = "";
    request.on("data", (chunk) => { body += chunk; });
    request.on("end", () => {
      posted.push({ path: url.pathname, body: body ? JSON.parse(body) : null });
      if (url.pathname.endsWith("/groups/refresh") && failRefresh) {
        response.writeHead(503, { "content-type": "application/json" }).end('{"detail":"auth_configuration"}');
        return;
      }
      response.writeHead(204).end();
    });
    return;
  }
  if (url.pathname.endsWith("/attachment")) {
    response.writeHead(200, { "content-type": "image/png", "content-length": String(PNG.length) }).end(PNG);
    return;
  }
  const delay = url.pathname.endsWith("/search") ? 120 : 30;
  const body = routes(role, url);
  if (body && body.__status) {
    setTimeout(() => response.writeHead(body.__status, { "content-type": "application/json" }).end('{"detail":"forbidden"}'), delay);
    return;
  }
  setTimeout(() => response.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify(body)), delay);
});
await new Promise((resolve) => backend.listen(0, "127.0.0.1", resolve));

const port = 3200 + Math.floor(Math.random() * 500);
const server = spawn(process.execPath, ["../../node_modules/next/dist/bin/next", "start", "--hostname", "127.0.0.1", "--port", String(port)], {
  cwd: process.cwd(),
  env: { ...process.env, FLEXVPN_API_INTERNAL_URL: `http://127.0.0.1:${backend.address().port}`, NEXT_TELEMETRY_DISABLED: "1" },
  stdio: ["ignore", "pipe", "pipe"],
});
const origin = `http://localhost:${port}`;
for (let i = 0; i < 100; i += 1) {
  try {
    if ((await fetch(`${origin}/health`)).ok) break;
  } catch {
    // starting
  }
  await new Promise((resolve) => setTimeout(resolve, 300));
}

process.on("exit", () => server.kill("SIGTERM"));
const browser = await chromium.launch(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {});
const results = [];
const record = (name, ok, detail = "") => {
  results.push({ name, ok, detail });
  if (!ok) console.error(`FAIL ${name} ${detail}`);
};

// Telegram host stub (script from telegram.org is blocked here). Mirrors the documented
// WebApp surface the app feature-detects; calls are recorded for assertions.
const telegramStub = ({ version = "8.0", colorScheme = "light", stable = 0 } = {}) => `
  window.__tg = { calls: [], handlers: {}, back: null };
  window.Telegram = { WebApp: {
    initData: "synthetic", version: ${JSON.stringify(version)}, platform: "android", colorScheme: ${JSON.stringify(colorScheme)},
    viewportStableHeight: ${stable},
    isVersionAtLeast(v) { const a = this.version.split('.').map(Number), b = v.split('.').map(Number); for (let i = 0; i < 2; i++) { if ((a[i]||0) !== (b[i]||0)) return (a[i]||0) > (b[i]||0); } return true; },
    ready() { __tg.calls.push('ready'); }, expand() { __tg.calls.push('expand'); },
    onEvent(e, h) { (__tg.handlers[e] ||= []).push(h); }, offEvent(e, h) { __tg.handlers[e] = (__tg.handlers[e]||[]).filter(x => x !== h); },
    setHeaderColor(c) { __tg.calls.push('header:' + c); }, setBackgroundColor(c) { __tg.calls.push('bg:' + c); },
    enableClosingConfirmation() { __tg.calls.push('guard:on'); }, disableClosingConfirmation() { __tg.calls.push('guard:off'); },
    HapticFeedback: { notificationOccurred(t) { __tg.calls.push('haptic:' + t); }, selectionChanged() {} },
    BackButton: { show() { __tg.calls.push('back:show'); __tg.backVisible = true; }, hide() { __tg.backVisible = false; }, onClick(cb) { __tg.back = cb; }, offClick(cb) { if (__tg.back === cb) __tg.back = null; } },
  } };`;

async function context(role, options = {}, theme = process.env.THEME ?? null) {
  const ctx = await browser.newContext({ locale: "fa-IR", ...options });
  if (theme) await ctx.addInitScript((mode) => { try { localStorage.setItem("flexos:theme", mode); } catch {} }, theme);
  await ctx.addCookies([{ name: "__Host-flexvpn_admin_session", value: credentialFor(role), domain: "localhost", path: "/", secure: true, httpOnly: true, sameSite: "Strict" }]);
  await ctx.route(/telegram\.org/, (route) => route.abort());
  return ctx;
}

async function open(ctx, path, errors) {
  const tab = await ctx.newPage();
  tab.on("pageerror", (error) => errors.push(`${path}: ${error.message}`));
  tab.on("console", (message) => {
    // "Event" is the error event of the telegram.org script, blocked in this sandbox.
    if (message.type() === "error" && !/telegram\.org|ERR_FAILED|net::|^Event$/.test(message.text())) errors.push(`${path}: ${message.text()}`);
  });
  await tab.goto(`${origin}${path}`, { waitUntil: "load" });
  await tab.waitForSelector("main#main", { timeout: 15_000 });
  await settle(tab);
  return tab;
}

// Wait until skeletons are gone (all bounded fixture requests answered).
async function settle(tab) {
  await tab.waitForFunction(() => !document.querySelector('[aria-busy="true"], .skeleton, .ghostrows'), null, { timeout: 10_000 }).catch(() => undefined);
  await tab.waitForTimeout(200);
}

async function overflow(tab) {
  return tab.evaluate(() => {
    const doc = document.documentElement;
    const offenders = [];
    if (doc.scrollWidth > doc.clientWidth + 1) {
      for (const el of document.querySelectorAll("main *")) {
        const box = el.getBoundingClientRect();
        const outside = box.right > doc.clientWidth + 1 || box.left < -1;
        const childOutside = [...el.children].some((c) => { const b = c.getBoundingClientRect(); return b.right > doc.clientWidth + 1 || b.left < -1; });
        if (outside && !childOutside) offenders.push(`${el.tagName}.${typeof el.className === "string" ? el.className : ""}:${(el.textContent ?? "").trim().slice(0, 30)}`);
        if (offenders.length > 6) break;
      }
    }
    return { overflow: doc.scrollWidth - doc.clientWidth, offenders };
  });
}

const run = (name) => !process.env.ONLY || process.env.ONLY.split(",").includes(name);

const PAGES = ["/", "/workboard", "/pulse", `/customers/${UUID(1)}`, "/customers", "/orders", `/orders/${UUID(11)}`, "/payments", `/payments/${UUID(31)}`, "/finance", "/wallets", `/wallets/${UUID(1)}`, "/resellers", "/services", "/services/new", "/refunds", "/finance-settings"];
// The 23 routes that were only shared-retrofit before this pass.
const SECONDARY = [`/services/${UUID(21)}`, `/finance/journal/${UUID(62)}`, `/refunds/${UUID(51)}`, "/sms", `/sms/${UUID(301)}`, "/banks", "/promotions", "/referrals", "/catalog", `/catalog/products/${UUID(40)}`, "/inventory", `/inventory/${UUID(40)}`, "/providers", "/test-offers", `/test-offers/${UUID(85)}`, "/admins", "/admins/new", `/admins/${UUID(900)}`, "/roles", "/roles/new", `/roles/${UUID(950)}`, "/audit", "/profile", "/wallet-activity", "/wallet-settings"];
// Phase 5-B2B pages (support inbox, conversation, broadcasts, Studio, settings).
const B2B_PAGES = ["/support", `/support/${TICKET_ID}`, "/broadcasts", `/broadcasts/${BROADCAST_ID}`, "/notifications", "/notifications/traffic_warning", "/support-settings"];
const ALL_PAGES = [...PAGES, ...SECONDARY, ...B2B_PAGES];
const THEMES = (process.env.THEMES ?? "light,dark").split(",");

// WCAG contrast of rendered text against its effective (composited) background. Disabled
// controls and visually hidden text are exempt (WCAG 1.4.3).
async function contrastAudit(tab) {
  return tab.evaluate(() => {
    const parse = (value) => {
      const m = /rgba?\(([^)]+)\)/.exec(value);
      if (!m) return null;
      const parts = m[1].split(/[ ,/]+/).filter(Boolean).map(Number);
      return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 };
    };
    const lum = ({ r, g, b }) => {
      const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
      return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
    };
    const blend = (top, under) => ({ r: top.r * top.a + under.r * (1 - top.a), g: top.g * top.a + under.g * (1 - top.a), b: top.b * top.a + under.b * (1 - top.a), a: 1 });
    const background = (el) => {
      const layers = [];
      for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
        const c = parse(getComputedStyle(node).backgroundColor);
        if (c && c.a > 0) { layers.push(c); if (c.a >= 1) break; }
      }
      let result = parse(getComputedStyle(document.body).backgroundColor) ?? { r: 255, g: 255, b: 255, a: 1 };
      for (const layer of layers.reverse()) result = blend(layer, result);
      return result;
    };
    const failures = [];
    let checked = 0;
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const seen = new Set();
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const el = node.parentElement;
      if (!el || seen.has(el) || !node.textContent.trim()) continue;
      seen.add(el);
      if (el.closest(".visually-hidden, [disabled], [aria-disabled='true'], option, script, style, svg")) continue;
      const box = el.getBoundingClientRect();
      if (!box.width || !box.height) continue;
      let hidden = false;
      for (let n = el; n; n = n.parentElement) { const st = getComputedStyle(n); if (st.visibility === "hidden" || st.display === "none" || Number(st.opacity) < 1) { hidden = true; break; } }
      if (hidden) continue;
      const style = getComputedStyle(el);
      const fg = parse(style.color);
      if (!fg) continue;
      const bg = background(el);
      const color = fg.a < 1 ? blend(fg, bg) : fg;
      const a = lum(color), b = lum(bg);
      const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      const size = Number.parseFloat(style.fontSize);
      const large = size >= 24 || (size >= 18.66 && Number(style.fontWeight) >= 700);
      checked += 1;
      if (ratio < (large ? 3 : 4.5)) failures.push(`${el.tagName.toLowerCase()}.${(typeof el.className === "string" ? el.className : "").split(" ")[0]} "${node.textContent.trim().slice(0, 18)}" ${ratio.toFixed(2)}`);
    }
    return { checked, failures: failures.slice(0, 6) };
  });
}
const WIDTHS = (process.env.WIDTHS ?? "320,360,375,390,430,768,1280,1440").split(",").map(Number);

// 1. Layout matrix: every width × every route × Light/Dark as owner (most content): no
// horizontal overflow, no runtime error, 44 px bottom-bar targets; contrast audit at 390/1440.
if (run("layout")) {
  for (const theme of THEMES) {
    for (const width of WIDTHS) {
      const mobile = width < 900;
      const ctx = await context("owner", { viewport: { width, height: mobile ? 780 : 900 }, isMobile: mobile && width < 700, hasTouch: mobile, deviceScaleFactor: mobile ? 2 : 1 }, theme);
      for (const path of ALL_PAGES) {
        const errors = [];
        const tab = await open(ctx, path, errors);
        const result = await overflow(tab);
        const applied = await tab.evaluate(() => document.documentElement.dataset.theme);
        record(`layout ${theme} ${width}px ${path}`, result.overflow <= 1 && errors.length === 0 && applied === theme, `${applied} ${result.overflow}px ${result.offenders.join(",")} ${errors.join(" | ")}`);
        if (width === 390 || width === 1440) {
          const audit = await contrastAudit(tab);
          record(`contrast ${theme} ${width}px ${path}`, audit.checked > 0 && audit.failures.length === 0, `${audit.checked} checked; ${audit.failures.join("; ")}`);
        }
        const shoot = (width === 390 && (SECONDARY.includes(path) || ["/", `/customers/${UUID(1)}`, "/orders", "/payments", "/pulse", "/workboard"].includes(path))) || (width === 1440 && ["/", `/customers/${UUID(1)}`, "/orders", "/sms", "/catalog", "/roles/new"].includes(path));
        if (shoot) await tab.screenshot({ path: `${SHOTS}/${theme}-w${width}${path.replace(/[/]/g, "_").replace(/_0{8}-[0-9a-f-]+/g, "_id") || "_home"}.png`, fullPage: width === 390 });
        if (mobile) {
          const nav = await tab.evaluate(() => [...document.querySelectorAll(".dock .dock-item")].map((el) => el.getBoundingClientRect().height));
          record(`bottom nav targets ${theme} ${width}px ${path}`, nav.length >= 3 && nav.every((h) => h >= 44), nav.join(","));
        }
        await tab.close();
      }
      await ctx.close();
    }
  }
}

// 2. Android-like and iOS-like emulation (Chromium engine for both), portrait and landscape.
if (run("devices")) for (const [label, device] of [["android", devices["Pixel 7"]], ["ios-emulated", devices["iPhone 14 Pro"]], ["android-small", devices["Galaxy S9+"]]]) {
  for (const landscape of [false, true]) {
    const viewport = landscape ? { width: device.viewport.height, height: device.viewport.width } : device.viewport;
    const ctx = await context("owner", { ...device, viewport });
    for (const path of ["/", `/customers/${UUID(1)}`, "/payments", "/orders"]) {
      const errors = [];
      const tab = await open(ctx, path, errors);
      const result = await overflow(tab);
      record(`${label} ${landscape ? "landscape" : "portrait"} ${path}`, result.overflow <= 1 && errors.length === 0, `${result.overflow}px ${errors.join("|")}`);
      if (path === "/" || path.startsWith("/customers/")) await tab.screenshot({ path: `${SHOTS}/${label}-${landscape ? "land" : "port"}${path === "/" ? "-home" : "-c360"}.png` });
      await tab.close();
    }
    await ctx.close();
  }
}

// 3. Mobile interactions: launcher sheet + Back, Spotlight by touch, Customer 360 action sheet.
if (run("mobile")) {
  const ctx = await context("owner", { ...devices["Pixel 7"] });
  const errors = [];
  const tab = await open(ctx, "/orders", errors);
  await tab.getByRole("button", { name: "منو" }).tap();
  await tab.waitForSelector(".sheet .navigator");
  record("more sheet opens", await tab.isVisible(".sheet .navigator"));
  record("background scroll locked", await tab.evaluate(() => document.documentElement.classList.contains("scroll-locked")));
  await tab.screenshot({ path: `${SHOTS}/android-more-sheet.png` });
  await tab.goBack();
  await tab.waitForTimeout(250);
  record("browser Back closes sheet first", !(await tab.isVisible(".sheet")) && new URL(tab.url()).pathname === "/orders", tab.url());
  record("scroll unlocked after Back", !(await tab.evaluate(() => document.documentElement.classList.contains("scroll-locked"))));
  // Launcher navigation replaces the sheet entry: Back returns to the opener page.
  await tab.getByRole("button", { name: "منو" }).tap();
  await tab.locator(".navigator-link", { hasText: "نمایندگان" }).tap();
  await tab.waitForURL(/\/resellers$/);
  await tab.waitForTimeout(250);
  record("launcher navigates and closes", !(await tab.isVisible(".sheet")));
  await tab.goBack();
  await tab.waitForURL(/\/orders$/);
  record("Back after launcher returns to opener", new URL(tab.url()).pathname === "/orders", tab.url());
  // Spotlight via the search tab; Telegram ID → customer → Customer 360.
  await tab.getByRole("button", { name: "جست‌وجو" }).tap();
  const input = tab.locator(".spotlight-input input");
  await input.fill("۷۰۰۰۰۰۰۰۰۱");
  await tab.waitForSelector(".spotlight-item >> text=@Ali_Rezaei");
  await tab.screenshot({ path: `${SHOTS}/android-spotlight.png` });
  await tab.locator(".spotlight-item", { hasText: "@Ali_Rezaei" }).tap();
  await tab.waitForURL(/\/customers\//);
  await tab.waitForSelector(".idband");
  record("spotlight touch navigation", !(await tab.isVisible(".spotlight")));
  await tab.goBack();
  await tab.waitForURL(/\/orders$/);
  record("Back after spotlight returns to origin (no stale layer)", new URL(tab.url()).pathname === "/orders", tab.url());
  await tab.goForward();
  await tab.waitForSelector(".idband");
  // Stage 6B: customer actions are an inline strip (no action sheet); the dialog is the layer.
  await tab.locator(".actionstrip").getByRole("button", { name: "مسدودسازی کاربر" }).tap();
  await tab.waitForSelector(".dialog");
  await tab.screenshot({ path: `${SHOTS}/android-c360-confirm.png` });
  await tab.goBack();
  await tab.waitForTimeout(250);
  record("Back closes nested dialog only", !(await tab.isVisible(".dialog")) && /\/customers\//.test(tab.url()));
  // Keyboard: shrinking the viewport while an input is focused (Android resizes-content).
  await tab.goto(`${origin}/services/new`, { waitUntil: "load" });
  await tab.waitForSelector("main input");
  await tab.locator("main input").first().focus();
  await tab.setViewportSize({ width: 412, height: 500 });
  await tab.waitForTimeout(600);
  const keyboard = await tab.evaluate(() => ({ open: document.documentElement.dataset.keyboard, nav: getComputedStyle(document.querySelector(".dock")).display === "none" ? "hidden" : "visible", focused: (() => { const r = document.activeElement.getBoundingClientRect(); return r.top >= 0 && r.bottom <= window.innerHeight; })() }));
  record("keyboard open hides bottom nav and keeps input visible", keyboard.open === "open" && keyboard.nav === "hidden" && keyboard.focused, JSON.stringify(keyboard));
  await tab.screenshot({ path: `${SHOTS}/android-keyboard.png` });
  await tab.locator("main input").first().blur();
  await tab.setViewportSize({ width: 412, height: 839 });
  await tab.waitForTimeout(600);
  record("keyboard closed restores nav", (await tab.evaluate(() => document.documentElement.dataset.keyboard)) === undefined);
  const fontSize = await tab.evaluate(() => getComputedStyle(document.querySelector("main input")).fontSize);
  record("inputs ≥16px (no iOS zoom)", Number.parseFloat(fontSize) >= 16, fontSize);
  record("no runtime errors in mobile flows", errors.length === 0, errors.join(" | "));
  await ctx.close();
}

// 4. Desktop: Ctrl+K Spotlight with keyboard, Escape, permission-aware sidebar.
if (run("desktop")) {
  const ctx = await context("owner", { viewport: { width: 1440, height: 900 } });
  const errors = [];
  const tab = await open(ctx, "/", errors);
  await tab.keyboard.press("Control+k");
  await tab.waitForSelector(".spotlight");
  await tab.keyboard.type("پلن");
  await tab.waitForSelector(".spotlight-item >> text=پلن طلایی 30 روزه");
  await tab.screenshot({ path: `${SHOTS}/desktop-spotlight.png` });
  await tab.keyboard.press("Escape");
  await tab.waitForTimeout(200);
  record("Escape closes spotlight", !(await tab.isVisible(".spotlight")) && new URL(tab.url()).pathname === "/");
  await tab.keyboard.press("Control+k");
  await tab.keyboard.type("نماینده");
  await tab.waitForTimeout(100);
  await tab.keyboard.press("Enter");
  await tab.waitForURL(/\/resellers$/);
  record("keyboard Enter opens page result", true);
  // Stage 6B shell: the rail lists the workspaces; the context panel lists the selected one.
  const groups = await tab.$$eval(".rail-item", (els) => els.map((el) => el.getAttribute("title")));
  record("owner sidebar groups", JSON.stringify(groups) === JSON.stringify(["کسب‌وکار و گزارش‌ها", "مرکز عملیات", "مشتریان", "فروش و امور مالی", "پشتیبانی و ارتباطات", "پلن‌ها و سرویس‌ها", "تنظیمات", "سیستم و مدیریت"]), JSON.stringify(groups));
  await tab.locator('.rail-item[title="پشتیبانی و ارتباطات"]').click();
  const supportLinks = await tab.$$eval(".navpanel .navlink", (els) => els.map((el) => el.getAttribute("href")));
  record("support workspace lists only implemented pages", JSON.stringify(supportLinks) === JSON.stringify(["/support", "/broadcasts", "/notifications", "/support-settings"]), JSON.stringify(supportLinks));
  record("desktop no runtime errors", errors.length === 0, errors.join(" | "));
  await ctx.close();
}

// 5. Permission isolation in the UI (backend enforcement is tested separately).
if (run("rbac")) {
  const ctx = await context("support", { ...devices["Pixel 7"] });
  const errors = [];
  const tab = await open(ctx, `/customers/${UUID(1)}`, errors);
  const tabs = await tab.$$eval('[role="tablist"] [role="tab"]', (els) => els.map((el) => el.textContent));
  record("support-only sees no wallet/order/refund tabs", JSON.stringify(tabs) === JSON.stringify(["نمای کلی"]), JSON.stringify(tabs));
  record("support-only sees no money", !(await tab.locator(".money").count()));
  record("support-only has no action button", !(await tab.getByRole("button", { name: "اقدامات مشتری" }).count()));
  await tab.goto(`${origin}/wallets`, { waitUntil: "load" });
  await tab.waitForSelector("main#main");
  record("unauthorized route shows forbidden state", await tab.isVisible("text=اجازهٔ دسترسی ندارید"));
  await tab.goto(`${origin}/`, { waitUntil: "load" });
  await tab.waitForSelector(".mc-head");
  await settle(tab);
  record("support-only home has no finance cards", !(await tab.locator("a.lrow-link", { hasText: "رسید" }).count()));
  const emptyState = await tab.locator("main", { hasText: "صف عملیاتی تعریف نشده" }).count();
  record("support-only home: no overview request, honest empty state", observedForbidden.length === 0 && emptyState > 0, `forbidden=${observedForbidden.join(",")} empty=${emptyState}`);
  const bottom = await tab.$$eval(".dock .dock-item", (els) => els.map((el) => el.textContent?.trim()));
  record("support-only bottom bar has no کارتابل", !bottom.some((t) => t?.includes("کارتابل")), JSON.stringify(bottom));
  await tab.screenshot({ path: `${SHOTS}/support-home.png` });
  await tab.getByRole("button", { name: "جست‌وجو" }).tap();
  await tab.locator(".spotlight-input input").fill("تنظیمات مالی");
  await tab.waitForTimeout(400);
  record("support-only spotlight hides finance settings", !(await tab.locator(".spotlight-item", { hasText: "تنظیمات مالی" }).count()));
  record("support no runtime errors", errors.length === 0, errors.join(" | "));
  await ctx.close();
  const ctx2 = await context("reviewer", { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  const tab2 = await open(ctx2, "/", []);
  record("reviewer sees pending review card", await tab2.locator("a.lrow-link", { hasText: "رسیدهای در انتظار بررسی" }).isVisible());
  record("reviewer has کارتابل", await tab2.locator(".dock .dock-item", { hasText: "کارتابل" }).isVisible());
  await tab2.goto(`${origin}/workboard`, { waitUntil: "load" });
  await tab2.waitForSelector(".flow-lane");
  const lanes = await tab2.$$eval(".flow-lane > header strong", (els) => els.map((el) => el.textContent));
  record("reviewer workboard shows only review lane", lanes.length === 1, JSON.stringify(lanes));
  await ctx2.close();
}

// 6. Simulated Telegram WebApp host: version-gated calls, BackButton, safe areas, stable height.
if (run("telegram")) {
  for (const scheme of ["light", "dark"]) {
    const ctx = await context("owner", { ...devices["Pixel 7"], colorScheme: scheme });
    await ctx.addInitScript(telegramStub({ colorScheme: scheme, stable: 620 }));
    await ctx.addInitScript(() => {
      document.addEventListener("DOMContentLoaded", () => {
        document.documentElement.style.setProperty("--tg-safe-area-inset-bottom", "24px");
        document.documentElement.style.setProperty("--tg-content-safe-area-inset-top", "46px");
      });
    });
    const errors = [];
    const tab = await open(ctx, "/", errors);
    const tg = await tab.evaluate(() => ({ calls: window.__tg.calls, height: document.documentElement.style.getPropertyValue("--app-height"), host: document.documentElement.dataset.hostTheme }));
    // Header/background follow the app theme (saved preference; Light when none).
    const expectedBg = process.env.THEME === "dark" ? "#151515" : "#FAF9F6";
    record(`telegram ${scheme}: header colour follows app theme`, tg.calls.includes(`header:${expectedBg}`) && tg.calls.includes(`bg:${expectedBg}`), JSON.stringify(tg.calls));
    record(`telegram ${scheme}: stable viewport height applied`, tg.height === "620px", tg.height);
    const expectedBody = process.env.THEME === "dark" ? "rgb(21, 21, 21)" : "rgb(250, 249, 246)";
    record(`telegram ${scheme}: host theme recorded, explicit app theme kept`, tg.host === scheme && (await tab.evaluate(() => getComputedStyle(document.body).backgroundColor)) === expectedBody);
    // Stage 6B shell: header padding = 8px + top inset; the floating dock sits 10px above the bottom inset.
    const pads = await tab.evaluate(() => ({ top: getComputedStyle(document.querySelector(".mhead")).paddingTop, bottom: getComputedStyle(document.querySelector(".dock")).bottom }));
    record(`telegram ${scheme}: safe areas applied once`, pads.top === "54px" && pads.bottom === "34px", JSON.stringify(pads));
    // Unstable viewport changes are ignored; stable ones applied.
    await tab.evaluate(() => { window.Telegram.WebApp.viewportStableHeight = 400; window.__tg.handlers.viewportChanged.forEach((h) => h({ isStateStable: false })); });
    const during = await tab.evaluate(() => document.documentElement.style.getPropertyValue("--app-height"));
    await tab.evaluate(() => window.__tg.handlers.viewportChanged.forEach((h) => h({ isStateStable: true })));
    const after = await tab.evaluate(() => document.documentElement.style.getPropertyValue("--app-height"));
    record(`telegram ${scheme}: no resize during unstable drag`, during === "620px" && after === "400px", `${during}→${after}`);
    await tab.screenshot({ path: `${SHOTS}/telegram-${scheme}-home.png` });
    // BackButton: hidden on home, visible on detail, closes sheet first.
    record(`telegram ${scheme}: back hidden on home`, !(await tab.evaluate(() => window.__tg.backVisible)));
    await tab.locator("a.lrow-link", { hasText: "رسیدهای در انتظار بررسی" }).tap();
    await tab.waitForURL(/\/payments$/);
    await tab.locator("main a.lrow-link").first().tap();
    await tab.waitForURL(/\/payments\/.+/);
    await tab.waitForTimeout(300);
    record(`telegram ${scheme}: back visible on detail`, await tab.evaluate(() => window.__tg.backVisible === true));
    await tab.getByRole("button", { name: "منو" }).tap();
    await tab.waitForSelector(".sheet");
    await tab.evaluate(() => window.__tg.back());
    await tab.waitForTimeout(300);
    record(`telegram ${scheme}: BackButton closes sheet first`, !(await tab.isVisible(".sheet")) && /\/payments\/.+/.test(tab.url()));
    await tab.evaluate(() => window.__tg.back());
    await tab.waitForURL(/\/payments$/);
    record(`telegram ${scheme}: BackButton returns to list`, true);
    // Studio unsaved guard: an open settings editor enables Telegram close confirmation.
    await tab.goto(`${origin}/finance-settings`, { waitUntil: "load" });
    await tab.waitForSelector("main >> text=ویرایش");
    await settle(tab);
    await tab.getByRole("button", { name: "ویرایش" }).first().tap();
    await tab.waitForTimeout(200);
    record(`telegram ${scheme}: editor enables close confirmation`, await tab.evaluate(() => window.__tg.calls.includes("guard:on")));
    record(`telegram ${scheme}: no runtime errors`, errors.length === 0, errors.join(" | "));
    await ctx.close();
  }
  // Old client (6.0): optional methods are not called; navigation still works.
  const ctx = await context("owner", { ...devices["Pixel 7"] });
  await ctx.addInitScript(telegramStub({ version: "6.0" }));
  const tab = await open(ctx, `/orders/${UUID(11)}`, []);
  const calls = await tab.evaluate(() => window.__tg.calls);
  record("telegram 6.0: no unsupported calls", !calls.some((c) => c.startsWith("header:") || c === "back:show"), JSON.stringify(calls));
  record("telegram 6.0: UI back link present", await tab.isVisible(".mhead a[aria-label^='بازگشت']"));
  await ctx.close();
}

// 7. Reduced motion, large text, slow network/error states.
if (run("resilience")) {
  const ctx = await context("owner", { viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true, reducedMotion: "reduce" });
  const tab = await open(ctx, "/", []);
  await tab.getByRole("button", { name: "منو" }).tap();
  const duration = await tab.evaluate(() => getComputedStyle(document.querySelector(".sheet")).animationDuration);
  record("reduced motion shortens animations", duration === "0.001s" || duration === "1e-03s", duration);
  await tab.goBack();
  await tab.addStyleTag({ content: "body { font-size: 20px !important; } .btn, .dock-item { font-size: 1.15em !important; }" });
  for (const path of ["/", `/customers/${UUID(1)}`, "/orders"]) {
    await tab.goto(`${origin}${path}`, { waitUntil: "load" });
    await tab.addStyleTag({ content: "body { font-size: 20px !important; }" });
    await tab.waitForTimeout(150);
    const result = await overflow(tab);
    if (process.env.DEBUG) console.log(path, await tab.evaluate(() => [".console", "main", ".mhead", ".dock", "main > *"].map((sel) => [...document.querySelectorAll(sel)].slice(0, 6).map((el) => `${sel}:${Math.round(el.getBoundingClientRect().left)}..${Math.round(el.getBoundingClientRect().right)} sw${el.scrollWidth}`).join(" ")).join("\n")));
    record(`large text no overflow ${path}`, result.overflow <= 1, `${result.overflow}px ${result.offenders.join(",")}`);
  }
  await tab.screenshot({ path: `${SHOTS}/large-text-orders.png`, fullPage: true });
  // Overview failure keeps an honest error state (no fabricated numbers).
  await ctx.route(/operations\/overview/, (route) => route.fulfill({ status: 502, body: '{"error":"unavailable"}', contentType: "application/json" }));
  await tab.goto(`${origin}/`, { waitUntil: "load" });
  await tab.waitForTimeout(300);
  // Support cards come from their own endpoint and stay truthful; overview signal cards must vanish.
  // Workspace page counts in the side column are not overview figures.
  const overviewCounts = await tab.locator('.mc-main a.lrow-link:not([href^="/support"]) .row-figure').count();
  record("overview error shows retry and no counts", (await tab.isVisible("text=دریافت وضعیت انجام نشد")) && overviewCounts === 0, `overview counts ${overviewCounts}`);
  await tab.screenshot({ path: `${SHOTS}/error-home.png` });
  // Slow search: loading indicator visible, stale results not shown.
  await ctx.unroute(/operations\/overview/);
  await ctx.route(/api\/admin\/search/, async (route) => { await new Promise((r) => setTimeout(r, 1500)); await route.continue(); });
  await tab.goto(`${origin}/`, { waitUntil: "load" });
  await tab.getByRole("button", { name: "جست‌وجو" }).tap();
  await tab.locator(".spotlight-input input").fill("7000000001");
  await tab.waitForTimeout(500);
  record("slow search shows loading", await tab.isVisible(".spotlight-input .spinner"));
  await tab.locator(".spotlight-input input").fill("پلن");
  await tab.waitForSelector(".spotlight-item >> text=پلن طلایی", { timeout: 5000 });
  record("superseded query result discarded", !(await tab.locator(".spotlight-item", { hasText: "@Ali_Rezaei" }).count()));
  await ctx.close();
}

// 8. Appearance: Light default, persistence, System (OS and Telegram), live changes, no flash,
// Telegram header colours, switcher UI.
if (run("theme")) {
  const at = async (tab) => tab.evaluate(() => ({ theme: document.documentElement.dataset.theme, mode: document.documentElement.dataset.themeMode, bg: getComputedStyle(document.body).backgroundColor, meta: document.querySelector('meta[name="theme-color"]')?.getAttribute("content") }));
  // No preference → Light, even when the OS prefers dark.
  {
    const ctx = await context("owner", { ...devices["Pixel 7"], colorScheme: "dark" }, null);
    const tab = await open(ctx, "/", []);
    const state = await at(tab);
    record("theme: default is Light without preference", state.theme === "light" && state.mode === "light" && state.bg === "rgb(250, 249, 246)", JSON.stringify(state));
    // Switcher in the «بیشتر» sheet applies and persists.
    await tab.getByRole("button", { name: "منو" }).tap();
    await tab.locator(".sheet .segment", { hasText: "تیره" }).tap();
    const dark = await at(tab);
    const stored = await tab.evaluate(() => localStorage.getItem("flexos:theme"));
    record("theme: switcher applies Graphite and saves it", dark.theme === "dark" && stored === "dark" && dark.bg === "rgb(21, 21, 21)" && dark.meta === "#151515", JSON.stringify({ ...dark, stored }));
    await tab.screenshot({ path: `${SHOTS}/theme-switcher-dark.png` });
    await tab.goBack();
    await tab.reload({ waitUntil: "load" });
    await tab.waitForSelector("main#main");
    record("theme: preference survives reload", (await at(tab)).theme === "dark");
    await ctx.close();
  }
  // No flash: the theme is already applied when the first DOM content is parsed.
  {
    const ctx = await context("owner", { viewport: { width: 390, height: 844 } }, "dark");
    await ctx.addInitScript(() => {
      document.addEventListener("DOMContentLoaded", () => {
        window.__firstTheme = document.documentElement.dataset.theme;
        window.__firstBg = getComputedStyle(document.body).backgroundColor;
      });
    });
    const tab = await open(ctx, "/orders", []);
    const first = await tab.evaluate(() => ({ theme: window.__firstTheme, bg: window.__firstBg }));
    record("theme: no light flash before hydration", first.theme === "dark" && first.bg === "rgb(21, 21, 21)", JSON.stringify(first));
    await ctx.close();
  }
  // System follows the OS outside Telegram, live.
  {
    const ctx = await context("owner", { viewport: { width: 1280, height: 900 }, colorScheme: "dark" }, "system");
    const tab = await open(ctx, "/", []);
    const before = await at(tab);
    await tab.emulateMedia({ colorScheme: "light" });
    await tab.waitForTimeout(200);
    const after = await at(tab);
    record("theme: System follows OS and its live change", before.theme === "dark" && before.mode === "system" && after.theme === "light", `${before.theme}→${after.theme}`);
    await tab.getByRole("button", { name: "ظاهر برنامه" }).click();
    await tab.waitForSelector(".sheet .theme-switch");
    record("theme: desktop top-bar switcher opens", await tab.isVisible(".sheet .segment[data-checked='true'] >> text=خودکار"));
    await tab.screenshot({ path: `${SHOTS}/theme-desktop-switcher.png` });
    await ctx.close();
  }
  // Inside Telegram, System follows the host scheme (not the OS) and themeChanged; header follows.
  {
    const ctx = await context("owner", { ...devices["Pixel 7"], colorScheme: "light" }, "system");
    await ctx.addInitScript(telegramStub({ colorScheme: "dark" }));
    const tab = await open(ctx, "/", []);
    const dark = await at(tab);
    const calls = await tab.evaluate(() => window.__tg.calls);
    record("theme: Telegram dark host → Graphite in System mode", dark.theme === "dark" && calls.includes("header:#151515") && calls.includes("bg:#151515"), JSON.stringify({ dark, calls: calls.filter((c) => c.startsWith("header") || c.startsWith("bg")) }));
    await tab.screenshot({ path: `${SHOTS}/telegram-system-dark.png` });
    await tab.evaluate(() => { window.Telegram.WebApp.colorScheme = "light"; (window.__tg.handlers.themeChanged || []).forEach((h) => h()); });
    await tab.waitForTimeout(150);
    const light = await at(tab);
    const later = await tab.evaluate(() => window.__tg.calls);
    record("theme: Telegram themeChanged → Light + header repainted", light.theme === "light" && later.includes("header:#FAF9F6"), JSON.stringify(light));
    await ctx.close();
    // Explicit Light wins over a dark Telegram host.
    const ctx2 = await context("owner", { ...devices["Pixel 7"] }, "light");
    await ctx2.addInitScript(telegramStub({ colorScheme: "dark" }));
    const tab2 = await open(ctx2, "/", []);
    record("theme: explicit Light kept inside a dark Telegram host", (await at(tab2)).theme === "light");
    await ctx2.close();
  }
  // Reduced motion in dark mode and a dark sheet/dialog contrast check.
  {
    const ctx = await context("owner", { ...devices["iPhone 14 Pro"], reducedMotion: "reduce" }, "dark");
    const tab = await open(ctx, `/customers/${UUID(1)}`, []);
    await tab.locator(".actionstrip").getByRole("button", { name: "مسدودسازی کاربر" }).tap();
    await tab.waitForSelector(".dialog");
    const audit = await contrastAudit(tab);
    const duration = await tab.evaluate(() => getComputedStyle(document.querySelector(".dialog")).animationDuration);
    record("theme: dark dialog over sheet readable, reduced motion honoured", audit.failures.length === 0 && (duration === "0.001s" || duration === "1e-03s"), `${audit.failures.join("; ")} ${duration}`);
    await tab.screenshot({ path: `${SHOTS}/dark-ios-emulated-dialog.png` });
    await ctx.close();
  }
}

// 9. Unsaved edits survive Back/Forward, Telegram BackButton, in-app links and Spotlight.
if (run("guard")) {
  const ctx = await context("owner", { ...devices["Pixel 7"] });
  const errors = [];
  const tab = await open(ctx, "/services", errors);
  const field = () => tab.locator("main input").first();
  await tab.goto(`${origin}/services/new`, { waitUntil: "load" });
  await tab.waitForSelector("main input");
  await field().fill("7000000001");
  const depth = await tab.evaluate(() => history.length);
  await tab.goBack();
  await tab.waitForSelector("[role='alertdialog']");
  record("guard: Back on a dirty form asks and keeps the page", new URL(tab.url()).pathname === "/services/new" && (await field().inputValue()) === "7000000001");
  await tab.screenshot({ path: `${SHOTS}/guard-back-dialog.png` });
  await tab.getByRole("button", { name: "ماندن و ادامهٔ ویرایش" }).tap();
  await tab.goBack();
  await tab.waitForSelector("[role='alertdialog']");
  await tab.getByRole("button", { name: "ماندن و ادامهٔ ویرایش" }).tap();
  const stable = await tab.evaluate(() => history.length);
  record("guard: repeated Back never loops or grows history", stable === depth && (await field().inputValue()) === "7000000001", `${depth}→${stable}`);
  // In-app link (bottom bar) asks too.
  await tab.getByRole("link", { name: "خانه" }).tap();
  await tab.waitForSelector("[role='alertdialog']");
  record("guard: in-app link asks first", new URL(tab.url()).pathname === "/services/new");
  await tab.getByRole("button", { name: "ماندن و ادامهٔ ویرایش" }).tap();
  // Spotlight navigation asks too.
  await tab.getByRole("button", { name: "جست‌وجو" }).tap();
  await tab.locator(".spotlight-input input").fill("نماینده");
  await tab.waitForTimeout(150);
  await tab.keyboard.press("Enter");
  await tab.waitForSelector("[role='alertdialog']");
  record("guard: Spotlight navigation asks first", new URL(tab.url()).pathname === "/services/new");
  await tab.getByRole("button", { name: "ماندن و ادامهٔ ویرایش" }).tap();
  await tab.waitForTimeout(200);
  // Leaving goes back exactly once to the previous page; Forward reopens a clean form.
  await tab.goBack();
  await tab.waitForSelector("[role='alertdialog']");
  await tab.getByRole("button", { name: "خروج بدون ذخیره" }).tap();
  await tab.waitForURL(/\/services$/);
  await tab.waitForTimeout(250);
  record("guard: leave returns to the previous page once", new URL(tab.url()).pathname === "/services" && !(await tab.isVisible("[role='alertdialog']")));
  await tab.goForward();
  await tab.waitForTimeout(400);
  record("guard: Forward after leaving shows no stale prompt", !(await tab.isVisible("[role='alertdialog']")));
  // Clean form: Back is not intercepted.
  await tab.goto(`${origin}/services`, { waitUntil: "load" });
  await tab.waitForSelector("main#main");
  await tab.goto(`${origin}/services/new`, { waitUntil: "load" });
  await tab.waitForSelector("main input");
  await tab.goBack();
  await tab.waitForURL(/\/services$/);
  record("guard: clean form navigates back normally", !(await tab.isVisible("[role='alertdialog']")));
  record("guard: no runtime errors", errors.length === 0, errors.join(" | "));
  await ctx.close();
  // Telegram BackButton on a directly opened dirty form → ask, leave → parent list.
  const tctx = await context("owner", { ...devices["Pixel 7"] });
  await tctx.addInitScript(telegramStub({}));
  const ttab = await open(tctx, "/roles/new", []);
  await ttab.locator("main input").first().fill("نقش آزمایشی");
  await ttab.waitForTimeout(200);
  record("guard: Telegram BackButton visible while dirty", await ttab.evaluate(() => window.__tg.backVisible === true));
  await ttab.evaluate(() => window.__tg.back());
  await ttab.waitForSelector("[role='alertdialog']");
  record("guard: Telegram BackButton asks first", new URL(ttab.url()).pathname === "/roles/new" && (await ttab.evaluate(() => window.__tg.calls.includes("guard:on"))));
  await ttab.getByRole("button", { name: "خروج بدون ذخیره" }).tap();
  await ttab.waitForURL(/\/roles$/);
  record("guard: leaving a directly opened form goes to its parent list", new URL(ttab.url()).pathname === "/roles");
  await tctx.close();
}

// P4 (U06). One Back rule everywhere: no loops, deep links and refresh stay inside the Admin,
// in-page editors close before the page is left, unsaved edits ask, RBAC-safe parents.
if (run("back")) {
  const ctx = await context("owner", { ...devices["Pixel 7"] });
  const errors = [];
  const where = (tab) => tab.evaluate(() => ({ path: location.pathname, index: history.state?.flexIndex, length: history.length }));
  const topBack = (tab) => tab.locator(".mhead a[data-back]");

  // A: list → detail → topbar Back and in-page Back never push (Forward still reaches the detail).
  let tab = await open(ctx, "/orders", errors);
  await tab.locator(".item-link").first().tap();
  await tab.waitForURL(/\/orders\/.+/);
  await settle(tab);
  const atDetail = await where(tab);
  record("back: detail entry is index 1", atDetail.index === 1, JSON.stringify(atDetail));
  await topBack(tab).tap();
  await tab.waitForURL(/\/orders$/);
  let now = await where(tab);
  record("back: topbar Back returns without a new entry", now.index === 0 && now.length === atDetail.length, JSON.stringify(now));
  await tab.goForward();
  await tab.waitForURL(/\/orders\/.+/);
  await settle(tab);
  // The in-page Back link moved into the shell header in Stage 6B; the same rule applies.
  await tab.locator(".mhead a[data-back]").first().tap();
  await tab.waitForURL(/\/orders$/);
  now = await where(tab);
  record("back: in-page Back link returns without a new entry (no loop)", now.index === 0 && now.length === atDetail.length, JSON.stringify(now));
  await tab.close();

  // B: refresh on a detail keeps the history position; Back still goes to the real previous page.
  tab = await open(ctx, "/orders", errors);
  await tab.locator(".item-link").first().tap();
  await tab.waitForURL(/\/orders\/.+/);
  await tab.reload({ waitUntil: "load" });
  await settle(tab);
  record("back: index survives refresh", (await where(tab)).index === 1);
  await topBack(tab).tap();
  await tab.waitForURL(/\/orders$/);
  await tab.goForward();
  await tab.waitForURL(/\/orders\/.+/);
  record("back: after refresh Back used history (Forward works)", /\/orders\/.+/.test(tab.url()));
  await tab.close();

  // C: deep link, then a related page, then Back twice: never leaves the Admin.
  tab = await open(ctx, `/orders/${UUID(11)}`, errors);
  const start = await where(tab);
  await tab.locator("main a[href^='/customers/']").first().tap();
  await tab.waitForURL(/\/customers\/.+/);
  await settle(tab);
  await topBack(tab).tap();
  await tab.waitForURL(/\/orders\/.+/);
  await settle(tab);
  await topBack(tab).tap();
  await tab.waitForURL(/\/orders$/);
  now = await where(tab);
  record("back: deep link falls back to the parent list by replacement", now.index === 0 && now.length === start.length + 1, `${JSON.stringify(start)} ${JSON.stringify(now)}`);
  await tab.close();

  // D: in-page editor (banks): Back closes it first; dirty edits ask; leaving closes only the editor.
  tab = await open(ctx, "/banks", errors);
  const editor = () => tab.locator("main form.formcard, main form.card");
  record("back: top-level section shows Back (to Home when opened directly)", await topBack(tab).isVisible());
  await tab.getByRole("button", { name: "افزودن بانک" }).tap();
  await editor().waitFor();
  record("back: editor shows a Back control", await topBack(tab).isVisible());
  record("back: editor is not modal (no scroll lock)", !(await tab.evaluate(() => document.documentElement.classList.contains("scroll-locked"))));
  await tab.goBack();
  await tab.waitForTimeout(250);
  record("back: browser Back closes the editor and stays on the page", !(await editor().isVisible()) && new URL(tab.url()).pathname === "/banks" && (await where(tab)).index === 0);
  await tab.getByRole("button", { name: "افزودن بانک" }).tap();
  await editor().locator("input").first().fill("بانک آزمایشی");
  await topBack(tab).tap();
  await tab.waitForSelector("[role='alertdialog']");
  record("back: dirty editor asks before closing", (await editor().locator("input").first().inputValue()) === "بانک آزمایشی" && (await tab.isVisible("[role='alertdialog'] >> text=فرم بدون ذخیره بسته شود")));
  await tab.screenshot({ path: `${SHOTS}/p4-editor-guard.png` });
  await tab.getByRole("button", { name: "ماندن و ادامهٔ ویرایش" }).tap();
  await tab.goBack();
  await tab.waitForSelector("[role='alertdialog']");
  await tab.getByRole("button", { name: "بستن بدون ذخیره" }).tap();
  await tab.waitForTimeout(400);
  now = await where(tab);
  record("back: leaving discards only the editor", !(await editor().isVisible()) && now.path === "/banks" && now.index === 0, JSON.stringify(now));
  // Cancel button on a dirty editor: closes it; no dead history entries remain.
  await tab.getByRole("button", { name: "افزودن بانک" }).tap();
  await editor().locator("input").first().fill("بانک دوم");
  await tab.keyboard.press("Escape");
  record("back: Escape does not discard an in-page editor", await editor().isVisible());
  await editor().getByRole("button", { name: "انصراف" }).tap();
  await tab.waitForTimeout(500);
  now = await where(tab);
  record("back: cancel consumes the editor's history entries", !(await editor().isVisible()) && now.index === 0 && !(await tab.isVisible("[role='alertdialog']")), JSON.stringify(now));
  await tab.close();

  // E: the same editor, with Telegram's BackButton.
  const tctx = await context("owner", { ...devices["Pixel 7"] });
  await tctx.addInitScript(telegramStub({}));
  tab = await open(tctx, "/providers", errors);
  record("back: Telegram BackButton shown on a top-level section", await tab.evaluate(() => window.__tg.backVisible === true));
  await tab.getByRole("button", { name: "ویرایش" }).first().tap();
  await tab.locator("main form.formcard, main form.card").waitFor();
  await tab.waitForTimeout(200);
  record("back: Telegram BackButton shown for an open editor", await tab.evaluate(() => window.__tg.backVisible === true));
  await tab.locator("main form.card input").first().fill("پروفایل تغییرکرده");
  await tab.evaluate(() => window.__tg.back());
  await tab.waitForSelector("[role='alertdialog']");
  await tab.getByRole("button", { name: "بستن بدون ذخیره" }).tap();
  await tab.waitForTimeout(400);
  record("back: Telegram Back closes the dirty editor after confirmation", !(await tab.isVisible("main form.formcard, main form.card")) && new URL(tab.url()).pathname === "/providers");
  await tctx.close();

  // F: forms on detail pages that had no unsaved-change guard now ask.
  for (const [path, fill] of [[`/catalog/products/${UUID(40)}`, "main form.card input"], [`/inventory/${UUID(40)}`, "main form.card input[inputmode='numeric']"], [`/wallets/${UUID(1)}`, "main input[inputmode='numeric']"]]) {
    tab = await open(ctx, "/", errors);
    await tab.goto(`${origin}${path}`, { waitUntil: "load" });
    await settle(tab);
    await tab.locator(fill).first().fill("12");
    await tab.goBack();
    const asked = await tab.waitForSelector("[role='alertdialog']", { timeout: 3000 }).then(() => true).catch(() => false);
    record(`back: ${path.split("/")[1]} detail form asks before Back`, asked && new URL(tab.url()).pathname === path);
    await tab.close();
  }
  record("back: no runtime errors", errors.length === 0, errors.join(" | "));
  await ctx.close();

  // G: desktop: Back next to the breadcrumb, for details and editors.
  const dctx = await context("owner", { viewport: { width: 1280, height: 900 } });
  tab = await open(dctx, "/orders", []);
  await tab.locator(".item-link").first().click();
  await tab.waitForURL(/\/orders\/.+/);
  await settle(tab);
  record("back: desktop shows Back on a detail page", await tab.isVisible(".crumbs a[data-back]"));
  await tab.screenshot({ path: `${SHOTS}/p4-desktop-detail-back.png` });
  await tab.locator(".crumbs a[data-back]").click();
  await tab.waitForURL(/\/orders$/);
  await tab.goto(`${origin}/promotions`, { waitUntil: "load" });
  await settle(tab);
  await tab.getByRole("button", { name: "کد تخفیف جدید" }).click();
  await tab.locator("main form.formcard, main form.card").waitFor();
  await tab.locator(".crumbs a[data-back]").click();
  await tab.waitForTimeout(300);
  record("back: desktop Back closes an editor first", !(await tab.isVisible("main form.formcard, main form.card")) && new URL(tab.url()).pathname === "/promotions");
  await dctx.close();

  // H: restricted roles: Back targets stay within what the role can open.
  for (const [role, path, parent] of [["reviewer", `/payments/${UUID(31)}`, "/payments"], ["support", `/customers/${UUID(1)}`, "/customers"]]) {
    const rctx = await context(role, { ...devices["Pixel 7"] });
    const rtab = await open(rctx, path, []);
    await topBack(rtab).tap();
    await rtab.waitForURL(new RegExp(`${parent}$`));
    await settle(rtab);
    record(`back: ${role} Back from ${parent} detail lands on an allowed page`, !(await rtab.isVisible("text=اجازهٔ دسترسی ندارید")));
    await rctx.close();
  }
}

// P4 audit: provider connection setup, provider failure codes, version selection, auto-renew,
// Back from a directly opened top-level section, no Back on Home.
if (run("audit")) {
  const ctx = await context("owner", { ...devices["Pixel 7"] });
  const errors = [];
  let tab = await open(ctx, "/banks", errors);
  await tab.locator("header.mhead a[data-back]").tap();
  await tab.waitForURL((url) => new URL(url).pathname === "/");
  record("audit: Back from a directly opened section goes Home (replacement)", (await tab.evaluate(() => history.state?.flexIndex)) === 0);
  record("audit: no Back on Home", !(await tab.locator("header.mhead a[data-back]").isVisible()));
  await tab.close();

  posted.length = 0;
  tab = await open(ctx, "/providers", errors);
  await tab.getByRole("button", { name: "ویرایش اتصال" }).tap();
  const form = tab.locator("main form.formcard, main form.card");
  await form.waitFor();
  record("audit: connection editor never asks for the API key", (await form.locator("input[type='password']").count()) === 0 && (await form.innerText()).includes("set-pasarguard"));
  const endpoint = form.locator("input[inputmode='url']");
  await endpoint.fill("http://panel.example.test");
  record("audit: non-HTTPS panel URL is refused before saving", await form.getByRole("button", { name: "ذخیره" }).isDisabled());
  await endpoint.fill("https://panel.example.test:9443/dashboard/");
  record("audit: panel URL with a path is refused with a Persian reason", (await form.getByRole("button", { name: "ذخیره" }).isDisabled()) && (await form.innerText()).includes("/dashboard/ یا /api"));
  await endpoint.fill("https://panel.example.test:9443");
  await form.getByRole("button", { name: "ذخیره" }).tap();
  await tab.locator(".dialog").getByRole("button", { name: "ذخیره" }).tap();
  await tab.waitForTimeout(500);
  const saved = posted.find((item) => item.path.endsWith(`/providers/connections/${UUID(81)}/details`));
  record("audit: connection edit posts the fixed secret reference, no key", /^secret:\/\//.test(saved?.body?.secret_ref ?? "") && saved?.body?.endpoint === "https://panel.example.test:9443" && !JSON.stringify(saved?.body ?? {}).toLowerCase().includes("api_key"), JSON.stringify(saved?.body));
  failRefresh = true;
  // Issue #83: group sync is its own action («همگام‌سازی گروه‌ها»); a refused key is explained.
  // Exact name: the region's help button is «راهنما: همگام‌سازی گروه‌ها» and comes first.
  await tab.getByRole("button", { name: "همگام‌سازی گروه‌ها", exact: true }).first().tap();
  const explained = await tab.waitForSelector("main >> text=/set-pasarguard|کلید یا تنظیم سرور پذیرفته نشد/", { timeout: 5000 }).then(() => true, () => false);
  record("audit: provider auth failure explains the server setting", explained);
  failRefresh = false;
  record("audit: uncertain provider operations are listed with their service", await tab.locator("#operations a[href^='/services/']").isVisible());
  await tab.close();

  posted.length = 0;
  tab = await open(ctx, `/catalog/products/${UUID(40)}`, errors);
  await tab.getByRole("button", { name: "انتخاب به‌عنوان نسخهٔ فعلی" }).tap();
  await tab.locator(".dialog").getByRole("button", { name: "انتخاب نسخه" }).tap();
  await tab.waitForTimeout(400);
  const chosen = posted.find((item) => item.path.endsWith(`/catalog/products/${UUID(40)}/selection`));
  record("audit: an earlier available version can be selected again", chosen?.body?.version_id === UUID(43), JSON.stringify(chosen));
  await tab.close();

  posted.length = 0;
  tab = await open(ctx, `/services/${UUID(21)}`, errors);
  await tab.getByRole("button", { name: "توقف تمدید خودکار" }).tap();
  await tab.locator(".dialog").getByRole("button", { name: "توقف" }).tap();
  await tab.waitForTimeout(400);
  const paused = posted.find((item) => item.path.endsWith(`/auto-renew/${UUID(21)}/pause`));
  record("audit: auto-renew can be paused per service", paused?.body?.paused === true, JSON.stringify(paused));
  await tab.close();
  // The simulated provider failure (503) is the only expected console entry.
  const unexpected = errors.filter((error) => !/status of 503/.test(error));
  record("audit: no runtime errors", unexpected.length === 0, unexpected.join(" | "));
  await ctx.close();

  // A restricted reviewer sees no provider or catalog management controls.
  const rctx = await context("reviewer", { ...devices["Pixel 7"] });
  const rtab = await open(rctx, "/providers", []);
  record("audit: reviewer cannot open provider setup", await rtab.isVisible("text=اجازهٔ دسترسی ندارید"));
  await rctx.close();
}

// 10. Fulfillment queues: Mission Control → exact filtered orders; Pulse wording.
if (run("fulfillment")) {
  const ctx = await context("owner", { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  const tab = await open(ctx, "/", []);
  observedQueries.length = 0;
  await tab.locator("a.lrow-link", { hasText: "تحویل نیازمند بررسی" }).tap();
  await tab.waitForURL(/\/orders/);
  await settle(tab);
  const items = await tab.$$eval(".list li .item-link strong", (els) => els.map((el) => el.textContent));
  const select = await tab.locator("select").nth(2).inputValue();
  record("fulfillment: Mission Control opens the exact manual-review queue", JSON.stringify(items) === JSON.stringify(["Silver 60d"]) && select === "manual_review" && observedQueries.some((q) => q.includes("fulfillment=manual_review")), `${JSON.stringify(items)} ${select} ${observedQueries.join(" ")}`);
  await tab.goto(`${origin}/orders?fulfillment=delayed`, { waitUntil: "load" });
  await tab.waitForSelector("main#main");
  await settle(tab);
  const delayed = await tab.$$eval(".list li .item-link strong", (els) => els.map((el) => el.textContent));
  record("fulfillment: delayed deep link filters and badges", JSON.stringify(delayed) === JSON.stringify(["Bronze 7d"]) && (await tab.isVisible(".pill >> text=تحویل با تأخیر")), JSON.stringify(delayed));
  await tab.goto(`${origin}/pulse`, { waitUntil: "load" });
  await tab.waitForSelector(".pulse-row");
  const provider = await tab.locator(".pulse-row", { hasText: "PasarGuard" }).innerText();
  record("pulse: group verification never shown as live health", !/سالم/.test(provider) && /تأیید/.test(provider), provider.replace(/\s+/g, " "));
  await ctx.close();
}

// 11. Secondary-page permissions: pages fail closed in the UI for roles without access.
if (run("rbac2")) {
  {
    const ctx = await context("owner", { viewport: { width: 1280, height: 900 } });
    const tab = await open(ctx, "/roles/new", []);
    const raw = await tab.$$eval("main h2", (els) => els.map((el) => el.textContent.trim()).filter((t) => /^[a-z_]+$/.test(t)));
    record("role editor: every permission group has a Persian label", raw.length === 0, raw.join(","));
    await ctx.close();
  }
  for (const [role, path, allowed] of [
    ["support", "/admins", false], ["support", "/roles/new", false], ["support", "/catalog", false], ["support", "/audit", false],
    ["support", "/sms", false], ["support", "/banks", false], ["reviewer", "/inventory", false], ["reviewer", "/providers", false],
    ["reviewer", `/refunds/${UUID(51)}`, false], ["reviewer", "/test-offers", false], ["support", "/profile", true],
  ]) {
    const ctx = await context(role, { viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true });
    const errors = [];
    const tab = await open(ctx, path, errors);
    const forbidden = await tab.isVisible("text=اجازهٔ دسترسی ندارید");
    record(`rbac ${role} ${path} ${allowed ? "allowed" : "forbidden"}`, forbidden === !allowed && errors.length === 0, errors.join(" | "));
    await ctx.close();
  }
}

await browser.close();
server.kill("SIGTERM");
backend.close();
const failed = results.filter((r) => !r.ok);
console.log(`flex-os visual: ${results.length - failed.length}/${results.length} checks passed; screenshots in ${SHOTS}`);
for (const f of failed) console.log(`  ✗ ${f.name}: ${f.detail}`);
assert.equal(failed.length, 0);
