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

import { b3Data } from "./b3-fixtures.mjs";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE ?? "playwright");
const SHOTS = process.env.SHOTS ?? "/tmp/b3-shots";
mkdirSync(SHOTS, { recursive: true });
const UUID = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const now = Date.now();

const PERMISSIONS = [
  "business_dashboard.read", "reports.export", "users.read", "backups.read", "backups.manage", "backups.restore",
  "maintenance.manage", "content.manage", "bot_appearance.manage", "payments.manage", "channels.manage",
  "guides.manage", "auto_renew.read", "auto_renew.manage", "subscriptions.read", "audit.read", "refunds.read",
];
const profile = { username: "owner_b3", is_owner: false, permissions: PERMISSIONS, scopes: {}, session_expires_at: new Date(now + 36e6).toISOString() };
const posts = [];
const data = b3Data(now);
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
