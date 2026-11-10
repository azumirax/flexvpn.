// Stage 6B browser harness (optional, local; derived from flex-os-visual.mjs). Runs the production Admin build behind a
// synthetic fake backend and drives it with Playwright Chromium: layout at the required widths,
// Android-like and iOS-like *emulation* (Chromium only; not WebKit, not a real device), Back and
// layer behaviour, Spotlight, simulated Telegram WebApp host and keyboard resize.
//
// Usage (after `npm run build --workspace=@flexvpn/admin`, from apps/admin):
//   PLAYWRIGHT_MODULE=/path/to/node_modules/playwright SHOTS=/tmp/gate node tests/stage6b-gate.mjs
// Playwright is intentionally not a project dependency. All data below is synthetic.

import { spawn } from "node:child_process";
import { mkdirSync } from "node:fs";
import http from "node:http";
import { createRequire } from "node:module";

import { B2B_PERMISSIONS, b2bRoute, b2bState, PNG } from "./b2b-fixtures.mjs";
import { b3Data } from "./b3-fixtures.mjs";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE ?? "playwright");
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
  "bot_appearance.manage", "gifts.read", "channels.manage", "guides.manage", "subscriptions.manual_free", "business_dashboard.read", "reports.export",
  "backups.read", "backups.manage", "backups.restore", "maintenance.manage", "content.manage", "wallet_settings.manage", "branding.manage",
];
const PROFILES = {
  owner: { username: "flex_owner_with_a_long_name", is_owner: true, permissions: ALL, scopes: {}, session_expires_at: iso(-600) },
  support: { username: "support_agent", is_owner: false, permissions: ["users.read"], scopes: { "users.read": "own" }, session_expires_at: iso(-600) },
  reviewer: { username: null, is_owner: false, permissions: ["payment_review.read", "payment_review.accept"], scopes: {}, session_expires_at: iso(-600) },
  // Reads without the matching manage/grant permissions (Stage 6B RBAC checks).
  // Read-only on SMS, catalog, providers and roles (no manage buttons expected).
  auditor: { username: "auditor", is_owner: false, permissions: ["sms.read", "catalog.read", "pricing.read", "providers.read", "roles.read"], scopes: {}, session_expires_at: iso(-600) },
  // A role manager who holds users.read only for their own customers (R10 authority check).
  rolemgr: { username: "role_manager", is_owner: false, permissions: ["roles.read", "roles.manage", "users.read"], scopes: { "users.read": "own" }, session_expires_at: iso(-600) },
  // Service desk: services without provider access (G12 visibility check).
  desk: { username: "service_desk", is_owner: false, permissions: ["users.read", "subscriptions.read"], scopes: {}, session_expires_at: iso(-600) },
  viewer: { username: "read_only_admin", is_owner: false, permissions: ["users.read", "wallet_admin.read", "promotional.read", "trials.read", "gifts.read", "notification_settings.read", "refunds.read", "providers.read", "content.manage"], scopes: {}, session_expires_at: iso(-600) },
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
// Stage 6B gate: shapes current as of Issue #78/#83 (the older visual suite predates them).
const DEST = (n, extra) => ({ id: UUID(n), kind: "card", is_active: true, payment_eligible: true, priority: 1, created_at: iso(6000), recipient_name: "نام گیرندهٔ نمونه", number_masked: "•••• •••• •••• 0000", format_valid: true, sms_ready: true, sms_reasons: [], sms_mappings: 1, replaced_by: null, replaces: null, archived_at: null, ...extra });
const BANKS = [
  { id: UUID(320), key: "mellat", name: "ملت", icon_asset_id: null, is_active: true, parser: { parser_key: "mellat", mode: "SHADOW", suspended: false }, destinations: [DEST(321), DEST(322, { priority: 2, is_active: false, payment_eligible: false, number_masked: "•••• •••• •••• 1111", sms_ready: false, sms_reasons: ["NO_MAPPING"], sms_mappings: 0 })] },
  { id: UUID(323), key: "saman", name: "سامان", icon_asset_id: null, is_active: true, parser: null, destinations: [DEST(324, { number_masked: "•••• •••• •••• 2222", sms_ready: false, sms_reasons: ["NO_PARSER"], sms_mappings: 0 })] },
];
const GATE_REVIEW = { ...REVIEW, topup_id: null, receipt_ids: [UUID(33)], receipt_times: [iso(92)], receipt_types: ["image/png"], receipt_reused: [], receipt_exclusions: [], attempt_status: "evidence_submitted", attempt_created_at: iso(100), device_health: ["ONLINE"], unlinked_credits: 0, reasons: ["AMOUNT_MISMATCH", "NO_SMS"], reason_seen_at: {}, other_credits: [{ event_id: UUID(302), amount_rial: 2_500_000, bank_at: iso(91), ingested_at: iso(91), consumed: false, linked_by_old_rule: false }],
  sms: [] };
const B3 = b3Data(now);
const CONN = (n, extra) => ({ id: UUID(n), name: n === 81 ? "PasarGuard اصلی" : "PasarGuard قدیمی", endpoint: `https://panel-${n}.example.test:8443`, enabled: true, new_services: n === 81, state: n === 81 ? "primary" : "legacy", slot: n === 81 ? 1 : 2, slot_configured: true, slot_origin_mismatch: false, services: n === 81 ? 120 : 37, archived_at: null, ...extra });
const CONNECTIONS = [CONN(81), CONN(83)];
const READS = ["system", "groups", "group", "account", "account_lookup"].map((capability) => ({ capability, status: "compatible", error_code: null, checked_at: iso(30), last_success_at: iso(30), stale: false }));
const WRITES = ["create", "modify", "next_plan", "activate_next", "disable", "revoke_sub", "delete"].map((capability) => ({ capability, status: capability === "revoke_sub" ? "restricted" : "allowed", error_code: capability === "revoke_sub" ? "request_rejected" : null, restricted_at: capability === "revoke_sub" ? iso(120) : null, restricted_plans: capability === "revoke_sub" ? ["پلن طلایی 30 روزه"] : [], last_success_at: iso(300), blocked_plans: [] }));
const COMPAT = (n) => ({ connection_id: UUID(n), observed_version: "v1.2.0", normalized_version: "1.2.0", source_reviewed: true, version_observed_at: iso(60), previous_version: null, version_changed_at: null, checked_at: iso(30), completed_at: iso(29), last_error_code: null, next_check_at: iso(-300), stale: false, reads: READS, writes: n === 81 ? WRITES : WRITES.map((w) => ({ ...w, status: "allowed", error_code: null, restricted_at: null, restricted_plans: [] })), sync: { attempt_at: iso(20), success_at: n === 81 ? iso(20) : iso(4000), error_code: n === 81 ? null : "auth_configuration", count: 3 }, removed_groups: n === 81 ? [{ id: UUID(84), name: "Netherlands — Amsterdam", external_id: "17", removed_at: iso(200), plans: ["پلن نقره‌ای"] }] : [] });
const CREDIT = (n, extra) => ({ event_id: UUID(n), bank_name: "ملت", destination_id: UUID(321), number_masked: "•••• 0000", amount_rial: 1_230_000, bank_at: iso(50), received_at: iso(49), device_received_at: iso(49), device_label: "گوشی پیامک ۱", sim_number: 1, outcome: "UNMATCHED", reasons: ["NO_CANDIDATE"], match_class: "none", consumed: false, reconcilable: true, reconciliation: null, reviewed: false, notes: [], ...extra });
const WALLET_EVENTS = [
  { id: UUID(601), action: "cash_grant", reason: "جبران قطعی سرویس", details: { amount_rial: 500_000, journal_entry_id: UUID(62) }, actor_admin_id: UUID(900), created_at: iso(3000), reversed_by_event_id: null },
  { id: UUID(602), action: "promotional_grant", reason: "اعتبار اشتباه", details: { amount_rial: 200_000 }, actor_admin_id: UUID(900), created_at: iso(2000), reversed_by_event_id: UUID(603) },
  { id: UUID(603), action: "grant_reversal", reason: "ثبت اشتباه", details: { amount_rial: 200_000, reverses_event_id: UUID(602), source: "promotional", journal_entry_id: UUID(62) }, actor_admin_id: UUID(900), created_at: iso(1000), reversed_by_event_id: null },
];
const GIFT = { order_id: UUID(12), recipient: { telegram_id: 7_000_000_002, username: "gift_receiver" }, kind: "purchase", product_version_id: UUID(41), traffic_bytes: 50e9, duration_days: 30, amount_rial: 1_100_000, payment_status: "paid", fulfillment_status: "succeeded", refund_status: null, confirmed_at: iso(290), purchaser_user_id: UUID(1), beneficiary_user_id: UUID(2), subscription_id: UUID(21) };
const MAPPING = (n, extra) => ({ id: UUID(n), enabled: true, device_label: "گوشی پیامک ۱", sim_number: 1, destination_kind: "card", number_masked: "•••• 0000", bank_name: "ملت", destination_id: UUID(321), destination_active: true, payment_eligible: true, ambiguous: false, effective_mode: "MANUAL", device_id: UUID(310), bank_id: UUID(320), archived_at: null, destination_archived: false, device_id_archived: false, ...extra });
const DEVICE = (n, extra) => ({ id: UUID(n), label: n === 310 ? "گوشی پیامک ۱" : "گوشی پیامک ۲", external_id: `android-device-${n}`, enabled: true, archived_at: null, observed_at: iso(0), connectivity: "online", health: "ONLINE", suspect_after_seconds: 300, offline_after_seconds: 900, contact_at: iso(1), contact_age_seconds: 60, last_ping_received_at: iso(1), ping_status: "ok", last_heartbeat: iso(1), observed_interval_seconds: 60, health_checks: null, last_sms: iso(3), last_app_start: iso(600), incident: null, destinations: n === 310 ? [{ destination_id: UUID(321), sim_number: 1, bank_id: UUID(320), effective_mode: "MANUAL" }] : [], ...extra });
const gateRoute = (path, q) => {
  if (/\/removal$/.test(path)) return { outcome: "archive", counts: {}, effects: [], blocker: null };
  if (path === "payments/mappings") return q?.get("include_archived") ? [MAPPING(340), MAPPING(341, { archived_at: iso(900), enabled: false, sim_number: 2 })] : [MAPPING(340)];
  if (path === "payments/devices") return q?.get("include_archived") ? [DEVICE(310), DEVICE(311), DEVICE(312, { archived_at: iso(5000), enabled: false })] : [DEVICE(310), DEVICE(311)];
  if (path === "payments/parsers") return [{ id: UUID(320), name: "ملت", is_active: true, parser: { parser_key: "mellat", mode: "SHADOW", suspended: false, profile: null, activated_at: iso(5000), archived_at: null }, destinations: [{ id: UUID(321), kind: "card", is_active: true, created_at: iso(6000) }, { id: UUID(322), kind: "card", is_active: true, created_at: iso(3000) }] }];
  if (path === "catalog/categories") return [{ id: UUID(39), name: "ویژه", description: "پلن‌های پرسرعت", display_order: 1, state: "available" }, { id: UUID(38), name: "اقتصادی", description: null, display_order: 2, state: "disabled" }, ...(q?.get("include_archived") ? [{ id: UUID(37), name: "دستهٔ قدیمی", description: null, display_order: 3, state: "archived" }] : [])];
  if (/^catalog\/categories\/[^/]+\/products$/.test(path)) return [{ id: UUID(40), name: "پلن طلایی ۳۰ روزه — ۱۰۰ گیگابایت", state: "available" }, ...(q?.get("include_archived") ? [{ id: UUID(45), name: "پلن قدیمی", state: "archived" }] : [])];
  if (path === "provisioning-profiles") return [{ id: UUID(80), label: "Default — DE", enabled: true, provider_connection_id: UUID(81), provider_group_id: UUID(82), display_order: 1 }, { id: UUID(96), label: "Old — DE", enabled: true, provider_connection_id: UUID(83), provider_group_id: UUID(86), display_order: 2 }];
  if (/^wallets\/[^/]+$/.test(path) && path !== "wallets/resolve") return { customer: customer(1, "Ali_Rezaei_Very_Long_Username_32"), cash: { posted_rial: 5_000_000, held_rial: 0, available_rial: 5_000_000 }, promotional: { posted_rial: 120_000, held_rial: 20_000, available_rial: 100_000 }, holds: [{ order_id: UUID(11), source: "cash", amount_rial: 250_000, created_at: iso(30) }], events: WALLET_EVENTS };
  if (path === "test-grants") return [{ id: UUID(610), user_id: UUID(1), offer_id: UUID(85), version_id: UUID(86), profile_id: UUID(80), provider_connection_id: UUID(81), provider_group_id: UUID(82), traffic_bytes: 500e6, duration_seconds: 3600, policy: {}, source_id: UUID(611), reset_generation: 1, created_at: iso(5000) }, { id: UUID(612), user_id: UUID(1), offer_id: UUID(85), version_id: UUID(86), profile_id: UUID(80), provider_connection_id: UUID(81), provider_group_id: UUID(82), traffic_bytes: 500e6, duration_seconds: 3600, policy: {}, source_id: UUID(613), reset_generation: 0, created_at: iso(9000) }];
  if (/^test-offer-resets\//.test(path)) return [{ id: UUID(614), user_id: UUID(1), offer_id: UUID(85), actor_admin_id: UUID(900), reason: "درخواست پشتیبانی برای تست دوباره", created_at: iso(6000) }];
  if (path === "assets" && q?.get("include_archived")) return [...(B3[`assets?purpose=${q.get("purpose")}`] ?? []), { id: UUID(620), purpose: q.get("purpose"), label: "بنر قدیمی تابستان", content_type: "image/png", width: 960, height: 320, byte_size: 2000, created_at: iso(9e5), archived: true }];
  if (/^refunds\/[^/]+\/receipts$/.test(path)) return [UUID(33)];
  if (/^providers\/operations\/[^/]+\/history$/.test(path)) return [{ id: UUID(630), operation_id: UUID(87), status: "pending", evidence_ref: null, error_code: null, created_at: iso(41) }, { id: UUID(631), operation_id: UUID(87), status: "running", evidence_ref: null, error_code: null, created_at: iso(40) }, { id: UUID(632), operation_id: UUID(87), status: "uncertain", evidence_ref: null, error_code: "provider.timeout", created_at: iso(39) }];
  if (path === "gifts") return [GIFT, { ...GIFT, order_id: UUID(14), fulfillment_status: "manual_review", amount_rial: 500_000, recipient: { telegram_id: 7_000_000_003, username: null }, confirmed_at: iso(80), subscription_id: null }];
  if (/^gifts\/[^/]+$/.test(path)) return GIFT;
  if (path === "customer-controls/chat-retention") return { effective: { short_seconds: 600, status_seconds: 10_800, rejection_seconds: 7200 }, sources: { short_seconds: "default", status_seconds: "environment", rejection_seconds: "panel" }, panel: { rejection_seconds: 7200 }, revision: UUID(640), limits: { short_seconds: [60, 3600], status_seconds: [600, 165_600], rejection_seconds: [600, 165_600] } };
  const keyed = q?.get("purpose") ? `${path}?purpose=${q.get("purpose")}` : path;
  if (path === "providers/connections") return q?.get("include_archived") ? [...CONNECTIONS, CONN(85, { name: "پنل بایگانی‌شده", enabled: false, new_services: false, state: "archived", services: 0, archived_at: iso(9000), slot: null })] : CONNECTIONS;
  if (/^providers\/connections\/[^/]+\/groups$/.test(path)) return path.includes(UUID(83)) ? [{ id: UUID(86), provider_connection_id: UUID(83), external_id: "3", name: "Germany — Old", enabled: true, verified_at: iso(4000) }] : [{ id: UUID(82), provider_connection_id: UUID(81), external_id: "12", name: "Germany — Frankfurt", enabled: true, verified_at: iso(60) }, { id: UUID(84), provider_connection_id: UUID(81), external_id: "17", name: "Netherlands — Amsterdam", enabled: false, verified_at: iso(200) }];
  if (path === "providers/secret-slots") return [{ slot: 1, configured: true, origin: "https://panel-81.example.test:8443", connection_id: UUID(81) }, { slot: 2, configured: true, origin: "https://panel-83.example.test:8443", connection_id: UUID(83) }, { slot: 3, configured: false, origin: null, connection_id: null }];
  if (path === "providers/compatibility") return [COMPAT(81), COMPAT(83)];
  if (/^providers\/connections\/[^/]+\/cutover$/.test(path)) return { current_primary_id: UUID(81), current_primary_name: "PasarGuard اصلی", counts: { services: 37, pending_orders: 1, renewals: 2 }, blocker: null };
  if (/^providers\/connections\/[^/]+\/plan-copies$/.test(path)) return [{ product_id: UUID(40), name: "پلن طلایی 30 روزه", category: "ویژه", version_id: UUID(41), traffic_bytes: 100e9, duration_days: 30, selling_price_rials: 2_500_000, connection_id: UUID(81), reseller_prices: 1, stock_managed: true, copied_to: [] }];
  if (path === "providers/cutover-holds") return [{ order_id: UUID(13), state: q?.get("state") ?? "held", kind: "purchase", plan: "Bronze 7d", connection: "PasarGuard قدیمی", traffic_bytes: 20e9, duration_days: 7, amount_rial: 500_000, order_created_at: iso(90), held_at: iso(80), subscription_id: null }];
  if (path === "payments/unmatched-credits") return page([CREDIT(311), CREDIT(312, { amount_rial: 990_000, reviewed: true, notes: [{ reviewed: true, note: "واریز شخصی؛ مربوط به فروش نیست.", created_at: iso(20) }] })]);
  if (path === "payments/mappings") return [{ destination_id: UUID(321), bank_name: "ملت", number_masked: "•••• 0000" }];
  if (path === "brand") return { name: "FlexVPN", latin_wordmark: "FLEXVPN", description: "", short_description: "", revision: null, is_default: true, suggested_wordmark: "FLEXVPN", literal_texts: [], can_sync_profile: true, profile_in_sync: null, last_sync: null };
  if (path !== "payments/banks" && keyed in B3) return B3[keyed];
  if (path === "payments/banks") return q?.get("include_archived") ? [{ ...BANKS[0], destinations: [...BANKS[0].destinations, DEST(325, { priority: 9, is_active: false, payment_eligible: false, number_masked: "•••• •••• •••• 3333", archived_at: iso(4000), sms_ready: false, sms_reasons: ["NO_MAPPING"], sms_mappings: 0 })] }, BANKS[1]] : BANKS;
  if (/^payments\/reviews\/[^/]+$/.test(path)) return GATE_REVIEW;
  return undefined;
};
const routes = (role, url) => {
  const path = url.pathname.replace(/^\/admin\//, "");
  const q = url.searchParams;
  const gate = gateRoute(path, q);
  if (gate !== undefined) return gate;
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
  if (path === "payments/banks") return [{ id: UUID(320), key: "mellat", name: "ملت", icon_asset_id: null, is_active: true, parser: { parser_key: "mellat", mode: "SHADOW", suspended: false }, destinations: [{ id: UUID(321), kind: "card", is_active: true, payment_eligible: true, priority: 1, created_at: iso(6000), recipient_name: "نام گیرندهٔ نمونه", number_masked: "•••• 0000" }] }];
  if (path === "catalog/categories") return [{ id: UUID(39), name: "ویژه", description: "پلن‌های پرسرعت با پشتیبانی اولویت‌دار", display_order: 1, state: "available" }, { id: UUID(38), name: "اقتصادی", description: null, display_order: 2, state: "disabled" }];
  if (/^catalog\/categories\/[^/]+\/products$/.test(path)) return [{ id: UUID(40), name: "پلن طلایی ۳۰ روزه — ۱۰۰ گیگابایت", state: "available" }];
  if (path === "customer-controls/configuration/wallet") return { topup_enabled: true, topup_min_rial: 100_000, topup_max_rial: 50_000_000, topup_presets_rial: [1_000_000, 5_000_000], bonus_enabled: false, bonus_tiers: [], bonus_expiry_days: null, transfer_enabled: false, transfer_min_rial: null, transfer_max_rial: null, transfer_daily_count: null, transfer_daily_max_rial: null };
  if (path === "customer-controls/configuration/checkout") return { acknowledgement_seconds: 5, acknowledgement_success_threshold: 3 };
  if (path === "wallet-topups") return [{ id: UUID(97), customer: customer(1, "Ali_Rezaei_Very_Long_Username_32"), amount_rial: 1_000_000, bonus_rate_bps: 0, bonus_rial: 0, status: "pending", payment_state: "awaiting_evidence", created_at: iso(15) }];
  if (path === "wallet-transfers") return [{ id: UUID(98), sender: customer(1, "Ali_Rezaei_Very_Long_Username_32"), recipient: customer(2, null), amount_rial: 500_000, created_at: iso(60), reversed_at: null, reversal_reason: null }];
  if (path === "providers/operations") {
    const ops = [
      { id: UUID(87), subscription_id: UUID(21), business_key: UUID(88), term_id: UUID(89), operation_type: "renew", status: "uncertain", created_at: iso(40), started_at: iso(40), completed_at: null, evidence_ref: null, error_code: "provider.timeout" },
      { id: UUID(91), subscription_id: UUID(21), business_key: UUID(92), term_id: UUID(89), operation_type: "provision", status: "succeeded", created_at: iso(1000), started_at: iso(1000), completed_at: iso(999), evidence_ref: "acct:Ab12Cd34", error_code: null },
      { id: UUID(93), subscription_id: UUID(22), business_key: UUID(94), term_id: null, operation_type: "provision", status: "failed", created_at: iso(500), started_at: iso(500), completed_at: iso(499), evidence_ref: null, error_code: "request_rejected" },
    ];
    return ops.filter((op) => (!q.get("status") || op.status === q.get("status")) && (!q.get("subscription_id") || op.subscription_id === q.get("subscription_id")));
  }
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
// GET URLs seen by the backend, and one-shot POST failures: [{ test: RegExp, status, detail }].
const requested = [];
const postFailures = [];
let failRefresh = false;
const observedQueries = [];
let RECEIPT = null;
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
      posted.push({ path: url.pathname, body: body ? JSON.parse(body) : null, csrf: request.headers["x-flexvpn-csrf"] ?? null, key: request.headers["idempotency-key"] ?? null, role });
      if (url.pathname.endsWith("/remove") && !postFailures.some((item) => item.test.test(url.pathname))) {
        response.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify({ outcome: JSON.parse(body || "{}").expected_outcome === "delete" ? "deleted" : "archived" }));
        return;
      }
      if (url.pathname.endsWith("/providers/plan-copies") && !postFailures.some((item) => item.test.test(url.pathname))) {
        const items = JSON.parse(body || "{}").items ?? [];
        response.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify(items.map((item, index) => ({ source_product_id: item.product_id, product_id: UUID(970 + index) }))));
        return;
      }
      const failure = postFailures.findIndex((item) => item.test.test(url.pathname));
      if (failure >= 0) {
        const [item] = postFailures.splice(failure, 1);
        response.writeHead(item.status, { "content-type": "application/json" }).end(JSON.stringify({ detail: item.detail }));
        return;
      }
      if (url.pathname.endsWith("/groups/refresh") && failRefresh) {
        response.writeHead(503, { "content-type": "application/json" }).end('{"detail":"auth_configuration"}');
        return;
      }
      response.writeHead(204).end();
    });
    return;
  }
  if (url.pathname.endsWith("/attachment") || /\/assets\/[^/]+\/content$/.test(url.pathname) || (/\/receipts\/[^/]+$/.test(url.pathname) && !/\/refunds\/[^/]+\/receipts$/.test(url.pathname))) {
    if (RECEIPT && /\/receipts\//.test(url.pathname)) { response.writeHead(200, { "content-type": "image/png", "content-length": String(RECEIPT.length) }).end(RECEIPT); return; }
    response.writeHead(200, { "content-type": "image/png", "content-length": String(PNG.length) }).end(PNG);
    return;
  }
  requested.push(`${url.pathname}${url.search}`);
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
// A synthetic bank-transfer receipt image (no real bank, card or customer data).
{
  const tab = await browser.newPage({ viewport: { width: 360, height: 560 } });
  await tab.setContent(`<body style="margin:0;font:15px system-ui;background:#eef1f4;direction:rtl"><div style="margin:18px;background:#fff;border-radius:14px;padding:22px;box-shadow:0 2px 8px #0001">
  <div style="text-align:center;color:#2b7a4b;font-weight:700;font-size:18px">انتقال موفق</div><div style="text-align:center;color:#888;margin:4px 0 18px">رسید نمونه — داده آزمایشی</div>
  ${[["مبلغ", "2,500,000 ریال"], ["از کارت", "•••• 9999"], ["به کارت", "•••• 0000"], ["نام گیرنده", "نام گیرندهٔ نمونه"], ["تاریخ", "1405/08/18 — 14:22"], ["شماره پیگیری", "000000123456"]].map(([k, v]) => `<div style="display:flex;justify-content:space-between;padding:10px 0;border-bottom:1px dashed #ddd"><span style="color:#777">${k}</span><b>${v}</b></div>`).join("")}
  </div></body>`);
  RECEIPT = await tab.screenshot();
  await tab.close();
}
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
  await tab.waitForSelector("main#main, main.content", { timeout: 15_000 });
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



// Every Admin page with a fixture id for its dynamic segment (61 pages).
export const ALL_ROUTES = [
  "/", "/workboard", "/pulse", "/business", "/reports",
  "/customers", `/customers/${UUID(1)}`, "/services", `/services/${UUID(21)}`, "/services/new",
  "/orders", `/orders/${UUID(11)}`, "/payments", `/payments/${UUID(31)}`,
  "/support", `/support/${UUID(700)}`, "/broadcasts", `/broadcasts/${UUID(800)}`, "/notifications", "/notifications/payment_confirmed", "/support-settings",
  "/catalog", `/catalog/products/${UUID(40)}`, "/inventory", `/inventory/${UUID(40)}`, "/providers", "/test-offers", `/test-offers/${UUID(85)}`,
  "/banks", "/sms", `/sms/${UUID(301)}`, "/unmatched-credits", "/wallets", `/wallets/${UUID(1)}`, "/wallet-activity", "/wallet-settings",
  "/finance", `/finance/journal/${UUID(62)}`, "/refunds", `/refunds/${UUID(51)}`, "/promotions", "/referrals", "/resellers", "/finance-settings",
  "/settings", "/bot-settings", "/channels", "/guides", "/content", "/branding", "/emoji", "/bank-icons",
  "/gifts", `/gifts/${UUID(12)}`,
  "/backups", "/admins", `/admins/${UUID(900)}`, "/admins/new", "/roles", `/roles/${UUID(950)}`, "/roles/new", "/audit", "/profile",
];
export { UUID, iso, now, PROFILES, SHOTS, browser, server, backend, origin, context, open, settle, overflow, posted, observedQueries, requested, postFailures, ALL };
export function shutdown() {
  server.kill("SIGTERM");
  backend.close();
}
