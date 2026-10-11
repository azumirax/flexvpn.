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
  "promotional.grant", "referral.read", "referral.manage",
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
  { id: UUID(11), kind: "purchase", gift: false, status: "reserved", purchaser: customer(1, "Ali_Rezaei_Very_Long_Username_32"), product_name: "پلن طلایی ۳۰ روزه — ۱۰۰ گیگابایت (ویژهٔ تست طولانی نام)", selling_price_rial: 2_500_000, price_policy: "list_price", discount_amount_rial: 0, service_amount_rial: 2_500_000, created_at: iso(30), latest_attempt_status: "evidence_submitted", settled: false },
  { id: UUID(12), kind: "renewal", gift: true, status: "paid", purchaser: customer(2, null), product_name: "Silver 60d", selling_price_rial: 1_200_000, price_policy: "reseller_price", discount_amount_rial: 0, service_amount_rial: 1_100_000, created_at: iso(300), latest_attempt_status: "accepted", settled: true },
];
const SERVICES = [
  { id: UUID(21), user_id: UUID(1), telegram_id: 7_000_000_001, username: "Ali_Rezaei_Very_Long_Username_32", label: "سرویس شخصی علی", kind: "paid", state: "active", plan_name: "پلن طلایی", traffic_bytes: 100e9, activation_at: iso(1000), expiry_at: iso(-20000), created_at: iso(1000), pending_operation: null, suspended_reason: null },
  { id: UUID(22), user_id: UUID(1), telegram_id: 7_000_000_001, username: null, label: null, kind: "trial", state: "error", plan_name: "Trial 1h", traffic_bytes: 1e9, activation_at: null, expiry_at: null, created_at: iso(500), pending_operation: "provision", suspended_reason: null },
];
const REVIEW_LIST = [{ id: UUID(31), attempt_id: UUID(32), order_id: UUID(11), customer: customer(1, "Ali_Rezaei_Very_Long_Username_32"), expected_amount_rial: 2_500_070, bank_name: "ملت", reasons: ["AMOUNT_MISMATCH", "NO_SMS"], created_at: iso(95), decision: null, decided_at: null, receipt_count: 1, sms_count: 0 }];
const REVIEW = { id: UUID(31), order_id: UUID(11), customer_id: UUID(1), expected_amount_rial: 2_500_070, deadline: iso(-30), receipt_ids: [], receipt_times: [], sms: [], late_claim_at: null, reasons: ["AMOUNT_MISMATCH"], decision: null, actor_admin_id: null, note: null, actual_amount_rial: null, decided_at: null };
const ORDER_DETAIL = { ...ORDERS[0], beneficiary: ORDERS[0].purchaser, product_version_id: UUID(41), traffic_bytes: 100e9, duration_days: 30, discount_code: null, target_subscription_id: null, subscription_id: null, closed_at: null, funding: { mode: "cash", cash_rial: 0, promotional_rial: 0, bank_base_rial: 2_500_000 }, holds: [], attempts: [], settlement: null, fulfillment: null, refunds: [], product_id: UUID(40), reseller_price_id: null };

const routes = (role, url) => {
  const path = url.pathname.replace(/^\/admin\//, "");
  const q = url.searchParams;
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
  if (path === "orders") return page(q.get("status") ? ORDERS.filter((o) => o.status === q.get("status")) : ORDERS);
  if (path.startsWith("orders/")) return ORDER_DETAIL;
  if (path === "services") return page(q.get("state") ? SERVICES.filter((s) => s.state === q.get("state")) : SERVICES);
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
  if (path === "admins") return page([{ id: UUID(900), username: "support_agent", telegram_id: 123456789, is_active: true }]);
  if (path === "payments/policy") return { id: UUID(70), created_at: iso(5000), window_seconds: 1800, sms_grace_seconds: 300, late_window_seconds: 3600, initial_uplift_toman: 1, step_toman: 1, max_uplift_toman: 999, receipt_max_bytes: 5_000_000, receipt_content_types: ["image/jpeg", "image/png"] };
  if (path === "refunds/policy") return { id: UUID(71), enabled: false, time_seconds: 86400, traffic_bytes: 200_000_000, policy_text: "" };
  if (path === "customer-controls/referral-rate") return { id: null, rate_bps: 500 };
  if (path === "payments/sms-policy") return { id: null, verification_mode: "MANUAL", replay_seconds: 600, heartbeat_stale_seconds: 300, heartbeat_offline_seconds: 900, drift_min_samples: 20, drift_unknown_percent: 30, drift_window_seconds: 3600, unmatched_min_rial: 100000, unmatched_max_rial: 100000000, recent_attempt_seconds: 3600 };
  if (path === "manual-service/options") return [{ product_id: UUID(40), plan_name: "پلن طلایی", category_name: "ویژه", traffic_bytes: 100e9, duration_days: 30, profile_id: UUID(80), profile_label: "Default", group_name: "DE-1", group_verified_at: iso(60), stock_limited: false, stock_available: 0 }];
  if (path === "customer-controls/users/" + UUID(1) + "/block") return { blocked: false };
  if (path === "test-grants" || path.startsWith("test-offer-resets") || path.startsWith("customer-controls/promotional-grants/")) return [];
  return page([]);
};

const observedForbidden = [];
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
    response.writeHead(204).end();
    return;
  }
  const delay = url.pathname.endsWith("/search") ? 120 : 30;
  setTimeout(() => response.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify(routes(role, url))), delay);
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
  await tab.waitForSelector("main.content", { timeout: 15_000 });
  await settle(tab);
  return tab;
}

// Wait until skeletons are gone (all bounded fixture requests answered).
async function settle(tab) {
  await tab.waitForFunction(() => !document.querySelector('[aria-busy="true"], .skeleton'), null, { timeout: 10_000 }).catch(() => undefined);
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
const WIDTHS = [320, 360, 375, 390, 430, 768, 1280, 1440];

// 1. Layout matrix: every width × key page as owner (most content), no horizontal overflow.
if (run("layout")) {
  for (const width of WIDTHS) {
    const mobile = width < 900;
    const ctx = await context("owner", { viewport: { width, height: mobile ? 780 : 900 }, isMobile: mobile && width < 700, hasTouch: mobile, deviceScaleFactor: mobile ? 2 : 1 });
    for (const path of PAGES) {
      const errors = [];
      const tab = await open(ctx, path, errors);
      const result = await overflow(tab);
      record(`layout ${width}px ${path}`, result.overflow <= 1 && errors.length === 0, `${result.overflow}px ${result.offenders.join(",")} ${errors.join(" | ")}`);
      if ([360, 390, 768, 1440].includes(width) && ["/", `/customers/${UUID(1)}`, "/workboard", "/payments", "/orders", "/pulse", "/finance", "/resellers", "/wallets"].includes(path)) {
        await tab.screenshot({ path: `${SHOTS}/w${width}${path.replace(/[/]/g, "_").replace(/-[0-9a-f-]+$/, "") || "_home"}.png`, fullPage: true });
      }
      if (mobile) {
        // Bottom bar touch targets and safe placement.
        const nav = await tab.evaluate(() => [...document.querySelectorAll(".bottom-nav .nav-link")].map((el) => el.getBoundingClientRect().height));
        record(`bottom nav targets ${width}px ${path}`, nav.length >= 3 && nav.every((h) => h >= 44), nav.join(","));
      }
      await tab.close();
    }
    await ctx.close();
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
  await tab.getByRole("button", { name: "بیشتر" }).tap();
  await tab.waitForSelector(".sheet .launcher");
  record("more sheet opens", await tab.isVisible(".sheet .launcher"));
  record("background scroll locked", await tab.evaluate(() => document.documentElement.classList.contains("scroll-locked")));
  await tab.screenshot({ path: `${SHOTS}/android-more-sheet.png` });
  await tab.goBack();
  await tab.waitForTimeout(250);
  record("browser Back closes sheet first", !(await tab.isVisible(".sheet")) && new URL(tab.url()).pathname === "/orders", tab.url());
  record("scroll unlocked after Back", !(await tab.evaluate(() => document.documentElement.classList.contains("scroll-locked"))));
  // Launcher navigation replaces the sheet entry: Back returns to the opener page.
  await tab.getByRole("button", { name: "بیشتر" }).tap();
  await tab.locator(".launcher-item", { hasText: "نمایندگان" }).tap();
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
  await tab.waitForSelector(".identity");
  record("spotlight touch navigation", !(await tab.isVisible(".spotlight")));
  await tab.goBack();
  await tab.waitForURL(/\/orders$/);
  record("Back after spotlight returns to origin (no stale layer)", new URL(tab.url()).pathname === "/orders", tab.url());
  await tab.goForward();
  await tab.waitForSelector(".identity");
  await tab.getByRole("button", { name: "اقدامات مشتری" }).tap();
  await tab.waitForSelector(".sheet >> text=مسدودسازی کاربر");
  await tab.locator(".sheet").getByRole("button", { name: "مسدودسازی کاربر" }).tap();
  await tab.waitForSelector(".dialog");
  await tab.screenshot({ path: `${SHOTS}/android-c360-confirm.png` });
  await tab.goBack();
  await tab.waitForTimeout(250);
  record("Back closes nested dialog only", !(await tab.isVisible(".dialog")) && (await tab.isVisible(".sheet")));
  await tab.goBack();
  await tab.waitForTimeout(250);
  record("second Back closes action sheet", !(await tab.isVisible(".sheet")) && /\/customers\//.test(tab.url()));
  // Keyboard: shrinking the viewport while an input is focused (Android resizes-content).
  await tab.goto(`${origin}/services/new`, { waitUntil: "load" });
  await tab.waitForSelector("main input");
  await tab.locator("main input").first().focus();
  await tab.setViewportSize({ width: 412, height: 500 });
  await tab.waitForTimeout(600);
  const keyboard = await tab.evaluate(() => ({ open: document.documentElement.dataset.keyboard, nav: getComputedStyle(document.querySelector(".bottom-nav")).visibility, focused: (() => { const r = document.activeElement.getBoundingClientRect(); return r.top >= 0 && r.bottom <= window.innerHeight; })() }));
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
  await tab.waitForSelector(".spotlight-item >> text=پلن طلایی ۳۰ روزه");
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
  const groups = await tab.$$eval(".sidebar-group h2", (els) => els.map((el) => el.textContent));
  record("owner sidebar groups", JSON.stringify(groups) === JSON.stringify(["مرکز عملیات", "مشتریان", "فروش و امور مالی", "پلن‌ها و سرویس‌ها", "سیستم و مدیریت"]), JSON.stringify(groups));
  record("no support workspace placeholder", !groups.includes("پشتیبانی و ارتباطات"));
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
  await tab.waitForSelector("main.content");
  record("unauthorized route shows forbidden state", await tab.isVisible("text=اجازهٔ دسترسی ندارید"));
  await tab.goto(`${origin}/`, { waitUntil: "load" });
  await tab.waitForSelector(".hero");
  await settle(tab);
  record("support-only home has no finance cards", !(await tab.locator(".action-card", { hasText: "رسید" }).count()));
  const emptyState = await tab.locator("main", { hasText: "صف عملیاتی تعریف نشده" }).count();
  record("support-only home: no overview request, honest empty state", observedForbidden.length === 0 && emptyState > 0, `forbidden=${observedForbidden.join(",")} empty=${emptyState}`);
  const bottom = await tab.$$eval(".bottom-nav .nav-link", (els) => els.map((el) => el.textContent?.trim()));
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
  record("reviewer sees pending review card", await tab2.locator(".action-card", { hasText: "رسیدهای در انتظار بررسی" }).isVisible());
  record("reviewer has کارتابل", await tab2.locator(".bottom-nav .nav-link", { hasText: "کارتابل" }).isVisible());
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
    record(`telegram ${scheme}: brand header colour set`, tg.calls.includes("header:#F5F9FC") && tg.calls.includes("bg:#F5F9FC"), JSON.stringify(tg.calls));
    record(`telegram ${scheme}: stable viewport height applied`, tg.height === "620px", tg.height);
    record(`telegram ${scheme}: host theme recorded, app stays light`, tg.host === scheme && (await tab.evaluate(() => getComputedStyle(document.body).backgroundColor)) === "rgb(245, 249, 252)");
    const pads = await tab.evaluate(() => ({ top: getComputedStyle(document.querySelector(".topbar")).paddingTop, bottom: getComputedStyle(document.querySelector(".bottom-nav")).paddingBottom }));
    record(`telegram ${scheme}: safe areas applied once`, pads.top === "46px" && pads.bottom === "24px", JSON.stringify(pads));
    // Unstable viewport changes are ignored; stable ones applied.
    await tab.evaluate(() => { window.Telegram.WebApp.viewportStableHeight = 400; window.__tg.handlers.viewportChanged.forEach((h) => h({ isStateStable: false })); });
    const during = await tab.evaluate(() => document.documentElement.style.getPropertyValue("--app-height"));
    await tab.evaluate(() => window.__tg.handlers.viewportChanged.forEach((h) => h({ isStateStable: true })));
    const after = await tab.evaluate(() => document.documentElement.style.getPropertyValue("--app-height"));
    record(`telegram ${scheme}: no resize during unstable drag`, during === "620px" && after === "400px", `${during}→${after}`);
    await tab.screenshot({ path: `${SHOTS}/telegram-${scheme}-home.png` });
    // BackButton: hidden on home, visible on detail, closes sheet first.
    record(`telegram ${scheme}: back hidden on home`, !(await tab.evaluate(() => window.__tg.backVisible)));
    await tab.locator(".action-card", { hasText: "رسیدهای در انتظار بررسی" }).tap();
    await tab.waitForURL(/\/payments$/);
    await tab.locator(".item-link").first().tap();
    await tab.waitForURL(/\/payments\/.+/);
    await tab.waitForTimeout(300);
    record(`telegram ${scheme}: back visible on detail`, await tab.evaluate(() => window.__tg.backVisible === true));
    await tab.getByRole("button", { name: "بیشتر" }).tap();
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
  record("telegram 6.0: UI back link present", await tab.isVisible(".topbar a[aria-label^='بازگشت']"));
  await ctx.close();
}

// 7. Reduced motion, large text, slow network/error states.
if (run("resilience")) {
  const ctx = await context("owner", { viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true, reducedMotion: "reduce" });
  const tab = await open(ctx, "/", []);
  await tab.getByRole("button", { name: "بیشتر" }).tap();
  const duration = await tab.evaluate(() => getComputedStyle(document.querySelector(".sheet")).animationDuration);
  record("reduced motion shortens animations", duration === "0.001s" || duration === "1e-03s", duration);
  await tab.goBack();
  await tab.addStyleTag({ content: "body { font-size: 20px !important; } .button, .nav-link { font-size: 1.15em !important; }" });
  for (const path of ["/", `/customers/${UUID(1)}`, "/orders"]) {
    await tab.goto(`${origin}${path}`, { waitUntil: "load" });
    await tab.addStyleTag({ content: "body { font-size: 20px !important; }" });
    await tab.waitForTimeout(150);
    const result = await overflow(tab);
    if (process.env.DEBUG) console.log(path, await tab.evaluate(() => [".shell", "main", ".topbar", ".bottom-nav", "main > *"].map((sel) => [...document.querySelectorAll(sel)].slice(0, 6).map((el) => `${sel}:${Math.round(el.getBoundingClientRect().left)}..${Math.round(el.getBoundingClientRect().right)} sw${el.scrollWidth}`).join(" ")).join("\n")));
    record(`large text no overflow ${path}`, result.overflow <= 1, `${result.overflow}px ${result.offenders.join(",")}`);
  }
  await tab.screenshot({ path: `${SHOTS}/large-text-orders.png`, fullPage: true });
  // Overview failure keeps an honest error state (no fabricated numbers).
  await ctx.route(/operations\/overview/, (route) => route.fulfill({ status: 502, body: '{"error":"unavailable"}', contentType: "application/json" }));
  await tab.goto(`${origin}/`, { waitUntil: "load" });
  await tab.waitForTimeout(300);
  record("overview error shows retry and no counts", (await tab.isVisible("text=دریافت وضعیت انجام نشد")) && !(await tab.locator(".ac-count").count()));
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

await browser.close();
server.kill("SIGTERM");
backend.close();
const failed = results.filter((r) => !r.ok);
console.log(`flex-os visual: ${results.length - failed.length}/${results.length} checks passed; screenshots in ${SHOTS}`);
for (const f of failed) console.log(`  ✗ ${f.name}: ${f.detail}`);
assert.equal(failed.length, 0);
