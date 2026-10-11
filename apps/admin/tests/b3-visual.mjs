// Phase 5-B3 browser acceptance (optional, local): business dashboard, reports, backups, settings
// hub, bot settings, channels, guides, content, emoji and bank icons against the production build
// and a synthetic backend. Chromium emulation only — not a real phone or Telegram client.
//
//   npm run build --workspace=@flexvpn/admin
//   PLAYWRIGHT_MODULE=/path/to/node_modules/playwright SHOTS=/tmp/b3 node tests/b3-visual.mjs

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdirSync } from "node:fs";
import http from "node:http";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE ?? "playwright");
const SHOTS = process.env.SHOTS ?? "/tmp/b3-shots";
mkdirSync(SHOTS, { recursive: true });
const UUID = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const now = Date.now();
const iso = (offset) => new Date(now - offset).toISOString();

const PERMISSIONS = [
  "business_dashboard.read", "reports.export", "users.read", "backups.read", "backups.manage", "backups.restore",
  "maintenance.manage", "content.manage", "bot_appearance.manage", "payments.manage", "channels.manage",
  "guides.manage", "auto_renew.read", "auto_renew.manage", "subscriptions.read", "audit.read", "refunds.read",
];
const profile = { username: "owner_b3", is_owner: false, permissions: PERMISSIONS, scopes: {}, session_expires_at: new Date(now + 36e6).toISOString() };
const totals = (n) => ({ count: n, purchases: n, renewals: 0, gifts: 0, gross_list_rial: n * 500_001, discount_rial: 0, net_service_rial: n * 500_001, wallet_cash_rial: n * 500_001, promotional_rial: 0, bank_rial: 0, unattributed_rial: 0, uplift_rial: 0 });
const profit = (n) => ({ recognized_revenue_rial: n * 500_001, refunds_rial: 0, net_revenue_rial: n * 500_001, cogs_rial: n * 150_000, cogs_reversed_rial: 0, net_cogs_rial: n * 150_000, commission_rial: n * 5_000, commission_recovered_rial: 0, net_commission_rial: n * 5_000, credit_expense_rial: 100_000, net_profit_rial: n * 345_001 - 100_000 });
const period = (n, label) => ({ start: iso(864e5), end: iso(0), label, sales: { ...totals(n), wallet_cash_real_money_rial: 0 }, refunds: { count: 0, cash_rial: 0, promotional_rial: 0, bank_rial: 0, referral_recovered_rial: 0, referral_unrecovered_rial: 0 }, commissions: { count: 0, amount_rial: 0 }, profit: profit(n) });
const posts = [];

const data = {
  "business/dashboard": { generated_at: iso(0), timezone: "Asia/Tehran", calendar: "jalali", customers: { registered: 1200, with_active_service: 845, awaiting_first_connection: 31, buyers: 990 }, today: period(12, "today"), yesterday: period(9, "yesterday"), month: period(240, "1405/07"), previous_month_same_span: period(200, "1405/06"), latest_settlement_at: iso(6e4), profit: { available: true, policy: "owner_approved_2026_10_11", vat_applied: false, promotional_liability_rial: 250_000 } },
  "business/sales-series": { granularity: "day", timezone: "Asia/Tehran", generated_at: iso(0), points: Array.from({ length: 30 }, (_, i) => ({ key: `2026-09-${String(i + 1).padStart(2, "0")}`, start: iso((30 - i) * 864e5), count: i % 7, net_service_rial: (i % 7) * 500_001, discount_rial: 0, net_cogs_rial: (i % 7) * 150_000, net_profit_rial: (i % 7) * 350_001 - 400_000 })) },
  "business/top-customers": { items: Array.from({ length: 10 }, (_, i) => ({ rank: i + 1, user_id: UUID(i + 1), telegram_id: 7000000000 + i, username: i === 0 ? "a_very_long_customer_username_32" : null, orders: 20 - i, gross_service_rial: 99_000_001 - i, refunded_rial: i ? 0 : 500_001, net_spend_rial: 98_000_000 - i, last_settled_at: iso(i * 3e6) })), page: 1, page_size: 10, total: 37, period: "all", can_open_profile: true },
  reports: [{ key: "sales", title: "فروش و تمدیدهای تسویه‌شده", columns: [{ key: "settled_at", label: "زمان تسویه", kind: "datetime", labels: {} }, { key: "order_id", label: "شناسهٔ سفارش", kind: "id", labels: {} }, { key: "kind", label: "نوع", kind: "enum", labels: { purchase: "خرید" } }, { key: "net_service_rial", label: "مبلغ خالص سرویس (ریال)", kind: "money", labels: {} }], kinds: ["purchase", "renewal"], states: [], date_note: "زمان تسویه", can_export: true }, { key: "audit", title: "لاگ فعالیت‌ها", columns: [{ key: "created_at", label: "زمان", kind: "datetime", labels: {} }, { key: "action", label: "رویداد", kind: "text", labels: {} }], kinds: [], states: [], date_note: "زمان", can_export: true }],
  "reports/sales": { report: "sales", page: 1, page_size: 25, total: 2, items: [{ settled_at: iso(1e5), order_id: UUID(77), kind: "purchase", net_service_rial: 500_001 }, { settled_at: iso(2e5), order_id: UUID(78), kind: "purchase", net_service_rial: 400_000 }] },
  backups: { policy: { enabled: true, interval_hours: 12, retention_count: 7, receipt_images: 25, include_support_attachments: true, include_sms_raw: true, telegram_delivery: false }, policy_revision: UUID(300), policy_updated_at: iso(9e6), telegram_destination_configured: false, storage_ready: true, free_bytes: 42 * 1024 ** 3, max_archive_bytes: 5 * 1024 ** 3, unknown_entries: 0, last_success_at: iso(3e6), generated_at: iso(0), runs: [{ id: UUID(301), trigger: "scheduled", state: "succeeded", started_at: iso(3e6), finished_at: iso(29e5), archive_name: "flexvpn-backup-20261011T120000Z-0123abcd.zip", byte_size: 73 * 1024 ** 2, checksum_sha256: "a".repeat(64), error_code: null, delivery_state: "not_configured", file_count: 31, excluded: { receipt_beyond_limit: 112 }, schema_head: "0023_phase5_b3_management" }, { id: UUID(302), trigger: "manual", state: "failed", started_at: iso(5e7), finished_at: iso(5e7), archive_name: null, byte_size: null, checksum_sha256: null, error_code: "insufficient_space", delivery_state: "not_configured", file_count: null, excluded: {}, schema_head: null }] },
  maintenance: { customer_bot_enabled: true, message: "ربات در حال به‌روزرسانی است و به‌زودی دوباره در دسترس خواهد بود.", default_message: "x", revision: UUID(400), updated_at: iso(1e7) },
  "auto-renew/settings": { version: UUID(401), settings: { engine_enabled: true, user_bot_enabled: true, time_enabled: true, remaining_time_threshold_seconds: 86400, traffic_enabled: true, remaining_traffic_threshold_bytes: 1_000_000_000 } },
  "service-validity/settings": { version: UUID(401), settings: { new_service: "START_ON_FIRST_CONNECTION", expired_renewal: "START_ON_FIRST_CONNECTION" }, help: { new_service: { description: "زمان سرویس جدید از اولین اتصال شروع میشه، نه از زمان پرداخت." } } },
  "customer-controls/configuration/channels": { enabled: true, message: "برای اطلاع از اخبار و تخفیف‌ها ابتدا عضو کانال شوید", cache_seconds: 60, channels: [{ chat_id: -1001234567890, title: "کانال رسمی FlexVPN با نام طولانی", join_url: "https://t.me/flexvpn_news", enabled: true, archived: false, display_order: 0 }] },
  "customer-controls/configuration/guides": { platforms: [{ platform: "android", recommended: { name: "v2rayNG", download_url: "https://example.test/v2rayng.apk", instructions: "۱. برنامه را نصب کنید.\n۲. لینک اشتراک را کپی و وارد کنید.", import_template: null }, alternatives: [{ name: "HAPP", download_url: "https://example.test/happ", instructions: "", import_template: null }], enabled: true, display_order: 0 }] },
  content: { revision: UUID(500), updated_at: iso(1e6), banners: { store: UUID(501), guides: null }, banner_labels: { store: "بنر صفحهٔ خرید سرویس", guides: "بنر صفحهٔ آموزش اتصال" }, emoji_keys: ["gift", "wallet"], texts: [{ key: "welcome", label: "خوش‌آمدگویی اولین ورود", surface: "داشبورد", help: "فقط یک بار", default: "خوش آمدید!", max_length: 500, override: null, effective: "خوش آمدید!" }, { key: "terms", label: "قوانین استفاده", surface: "حساب کاربری", help: "تا خالی است مخفی", default: "", max_length: 3500, override: null, effective: "" }] },
  "assets?purpose=banner": [{ id: UUID(501), purpose: "banner", label: "بنر پاییز", content_type: "image/png", width: 960, height: 320, byte_size: 2000, created_at: iso(1e6), archived: false }],
  "assets?purpose=bank_icon": [],
  "payments/banks": [{ id: UUID(600), key: "mellat", name: "بانک ملت", is_active: true }],
  "payments/bank-icons": { [UUID(600)]: null },
  "bot-appearance/emoji": { premium_enabled: false, items: [{ key: "gift", fallback: "🎁", description: "هدیه", has_custom: true, custom_emoji_id: "1", enabled: true, message_available: true, button_available: true, display_order: 0, updated_at: iso(1e6) }, { key: "wallet", fallback: "💰", description: "کیف پول", has_custom: false, custom_emoji_id: null, enabled: true, message_available: true, button_available: true, display_order: 1, updated_at: null }] },
};
const PNG = Buffer.from("89504e470d0a1a0a0000000d49484452000000010000000108020000009077" + "53de0000000c4944415408d763f8cfc000000301010018dd8db00000000049454e44ae426082", "hex");

const backend = http.createServer(async (request, response) => {
  const url = new URL(request.url, "http://backend");
  const send = (status, body, headers = { "content-type": "application/json" }) => response.writeHead(status, headers).end(typeof body === "string" || Buffer.isBuffer(body) ? body : JSON.stringify(body));
  if (!/flexvpn_admin_session=fvas_/.test(request.headers.cookie ?? "")) return send(401, { detail: "unauthenticated" });
  const path = url.pathname.replace(/^\/admin\//, "");
  if (request.method === "POST") {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    posts.push({ path, body: Buffer.concat(chunks).toString("utf8"), csrf: request.headers["x-flexvpn-csrf"] });
    if (path === "reports/sales/export") return send(200, "﻿a,b\r\n", { "content-type": "text/csv; charset=utf-8", "content-disposition": 'attachment; filename="flexvpn-sales-20261011-120000.csv"', "x-flexvpn-rows": "2" });
    return send(200, { id: UUID(999) });
  }
  if (path === "me") return send(200, profile);
  if (path === "operations/overview") return send(403, { detail: "forbidden" });
  if (/^assets\/[^/]+\/content$/.test(path)) return send(200, PNG, { "content-type": "image/png" });
  const keyed = url.searchParams.get("purpose") ? `${path}?purpose=${url.searchParams.get("purpose")}` : path;
  if (keyed in data) return send(200, data[keyed]);
  return send(200, { items: [], page: 1, page_size: 25, total: 0 });
});
await new Promise((resolve) => backend.listen(0, "127.0.0.1", resolve));

const port = 3900 + Math.floor(Math.random() * 90);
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

const PAGES = {
  "/business": "داشبورد کسب‌وکار", "/reports": "گزارش‌ها و خروجی‌ها", "/backups": "پشتیبان‌گیری و بازیابی",
  "/settings": "تنظیمات سامانه", "/bot-settings": "تنظیمات ربات", "/channels": "کانال‌های اجباری",
  "/guides": "راهنمای اتصال", "/content": "متن‌ها و بنرهای ربات", "/emoji": "ایموجی‌های ربات", "/bank-icons": "آیکون بانک‌ها",
};
const WIDTHS = [320, 390, 768, 1440];
const browser = await chromium.launch(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {});
const failures = [];
let checks = 0;
for (const theme of ["light", "dark"]) {
  for (const width of WIDTHS) {
    const ctx = await browser.newContext({ locale: "fa-IR", viewport: { width, height: 900 }, isMobile: width < 768, hasTouch: width < 768 });
    await ctx.addInitScript((mode) => { try { localStorage.setItem("flexos:theme", mode); } catch {} }, theme);
    await ctx.addCookies([{ name: "__Host-flexvpn_admin_session", value: `fvas_${"o".repeat(43)}`, domain: "localhost", path: "/", secure: true, httpOnly: true, sameSite: "Strict" }]);
    await ctx.route(/telegram\.org/, (route) => route.abort());
    for (const [path, title] of Object.entries(PAGES)) {
      const tab = await ctx.newPage();
      const errors = [];
      tab.on("pageerror", (error) => errors.push(error.message));
      await tab.goto(`${origin}${path}`, { waitUntil: "load" });
      await tab.waitForSelector("main.content", { timeout: 15_000 });
      await tab.waitForTimeout(400);
      const metrics = await tab.evaluate(() => ({ scroll: document.scrollingElement.scrollWidth, inner: window.innerWidth, text: document.body.innerText, dir: document.documentElement.dir, theme: document.documentElement.dataset.theme ?? "" }));
      checks += 1;
      if (metrics.scroll > metrics.inner + 1) failures.push(`${theme} ${width} ${path}: horizontal overflow ${metrics.scroll}>${metrics.inner}`);
      if (!metrics.text.includes(title)) failures.push(`${theme} ${width} ${path}: title missing`);
      if (metrics.dir !== "rtl") failures.push(`${path}: not RTL`);
      if (errors.length) failures.push(`${theme} ${width} ${path}: ${errors.join(" | ")}`);
      if ((width === 390 && theme === "light") || (width === 1440 && theme === "dark")) {
        await tab.screenshot({ path: `${SHOTS}/${path.slice(1)}-${width}-${theme}.png`, fullPage: true });
      }
      await tab.close();
    }
    await ctx.close();
  }
}

// Functional flows: a consequential switch needs a specific confirmation; export posts once.
{
  const ctx = await browser.newContext({ locale: "fa-IR", viewport: { width: 390, height: 860 }, isMobile: true, hasTouch: true });
  await ctx.addCookies([{ name: "__Host-flexvpn_admin_session", value: `fvas_${"o".repeat(43)}`, domain: "localhost", path: "/", secure: true, httpOnly: true, sameSite: "Strict" }]);
  const tab = await ctx.newPage();
  await tab.goto(`${origin}/bot-settings`, { waitUntil: "load" });
  await tab.getByRole("button", { name: "روشن کردن حالت نگهداری" }).click();
  await tab.getByRole("dialog").waitFor();
  assert.equal(posts.filter((p) => p.path === "maintenance").length, 0, "no save before confirmation");
  await tab.getByRole("button", { name: "حالت نگهداری روشن شود" }).click();
  await tab.waitForTimeout(500);
  const saved = posts.find((p) => p.path === "maintenance");
  assert.ok(saved && JSON.parse(saved.body).customer_bot_enabled === false && saved.csrf === "1");
  await tab.goto(`${origin}/reports`, { waitUntil: "load" });
  const download = tab.waitForEvent("download");
  await tab.getByRole("button", { name: "خروجی CSV" }).click();
  assert.equal((await download).suggestedFilename(), "flexvpn-sales-20261011-120000.csv");
  assert.equal(posts.filter((p) => p.path === "reports/sales/export").length, 1);
  await tab.goto(`${origin}/backups`, { waitUntil: "load" });
  await tab.getByRole("button", { name: "اعتبارسنجی برای بازیابی" }).click();
  await tab.waitForTimeout(400);
  assert.ok(posts.some((p) => p.path === `backups/${UUID(301)}/verify`));
  await ctx.close();
}
await browser.close();
backend.close();
if (failures.length) {
  console.error(failures.join("\n"));
  process.exit(1);
}
console.log(`b3 visual: ${checks} page/width/theme checks and functional flows passed; screenshots in ${SHOTS}`);
process.exit(0);
