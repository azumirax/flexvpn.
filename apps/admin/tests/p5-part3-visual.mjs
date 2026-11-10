// P5 Part 3 browser acceptance (optional, local): the per-product state control and readiness
// reasons on the catalog page (C01), and the brand page with its separately confirmed Telegram
// profile sync (U14). Production Admin build + synthetic backend + Playwright Chromium at phone
// and desktop widths. Chromium emulation only — not a real iPhone or Telegram client.
//
//   npm run build --workspace=@flexvpn/admin
//   PLAYWRIGHT_MODULE=/path/to/node_modules/playwright SHOTS=/tmp/p5 node tests/p5-part3-visual.mjs

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdirSync } from "node:fs";
import http from "node:http";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE ?? "playwright");
const SHOTS = process.env.SHOTS ?? "/tmp/p5-part3-shots";
mkdirSync(SHOTS, { recursive: true });
const UUID = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const CATEGORY = UUID(1);
const PRODUCT = UUID(2);
const REVISION = UUID(3);

const profile = {
  username: "owner_p5", brand: "Azumi VPN", is_owner: true, scopes: {},
  permissions: ["catalog.read", "catalog.manage", "pricing.read", "pricing.manage", "branding.manage"],
  session_expires_at: new Date(Date.now() + 36e6).toISOString(),
};
const state = { product: "disabled", brand: { name: "FlexVPN", revision: null, synced: false } };
const posts = [];

function readiness() {
  const sellable = state.product === "available";
  return [{ product_id: PRODUCT, product_name: "یک ماهه", product_state: state.product, category_id: CATEGORY, category_name: "پلن یک ماهه", category_state: "available", version_number: 1, traffic_bytes: 32_212_254_720, traffic_unit_bytes: 1_073_741_824, sellable, reasons: sellable ? [] : ["product_disabled"], notes: [] }];
}

function brandView() {
  return {
    name: state.brand.name, latin_wordmark: state.brand.name === "FlexVPN" ? "FLEXVPN" : "AZUMI VPN", description: "", short_description: "",
    revision: state.brand.revision, is_default: state.brand.revision === null, suggested_wordmark: "AZUMI VPN",
    literal_texts: [{ kind: "content", key: "welcome", label: "خوش‌آمدگویی اولین ورود", revision: UUID(9) }],
    can_sync_profile: true, profile_in_sync: state.brand.synced ? true : null,
    last_sync: state.brand.synced ? { status: "succeeded", created_at: new Date().toISOString(), brand_configuration_id: REVISION, requested: { name: state.brand.name }, result: { name: { applied: true, verified: true, remote: state.brand.name } } } : null,
  };
}

const backend = http.createServer(async (request, response) => {
  const url = new URL(request.url, "http://backend");
  const send = (status, body) => response.writeHead(status, { "content-type": "application/json" }).end(JSON.stringify(body));
  // Public (no session), as in the backend: used server-side for page metadata.
  if (url.pathname === "/public/brand") return send(200, { name: state.brand.name, wordmark: "" });
  if (!/flexvpn_admin_session=fvas_/.test(request.headers.cookie ?? "")) return send(401, { detail: "unauthenticated" });
  const path = url.pathname.replace(/^\/admin\//, "");
  if (request.method === "POST") {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks).toString("utf8") || "null");
    posts.push({ path, body, csrf: request.headers["x-flexvpn-csrf"] });
    if (path === `catalog/products/${PRODUCT}/state`) {
      if (body.expected_state && body.expected_state !== state.product) return send(409, { detail: "conflict" });
      state.product = body.state;
      return send(200, { id: PRODUCT, category_id: CATEGORY, name: "یک ماهه", state: state.product, created_at: "", updated_at: "" });
    }
    if (path === "brand") {
      state.brand = { name: body.brand.name, revision: REVISION, synced: false };
      return send(200, brandView());
    }
    if (path === "brand/telegram-profile") {
      assert.equal(body.confirm, true);
      state.brand.synced = true;
      return send(200, brandView());
    }
    return send(404, { detail: "not_found" });
  }
  if (path === "me") return send(200, profile);
  if (path === "operations/overview") return send(403, { detail: "forbidden" });
  if (path === "catalog/categories") return send(200, [{ id: CATEGORY, name: "پلن یک ماهه", description: null, display_order: 0, state: "available", created_at: "", updated_at: "" }]);
  if (path === `catalog/categories/${CATEGORY}/products`) return send(200, [{ id: PRODUCT, category_id: CATEGORY, name: "یک ماهه", state: state.product, created_at: "", updated_at: "" }]);
  if (path === "catalog/readiness") return send(200, readiness());
  if (path === "brand") return send(200, brandView());
  return send(200, { items: [], page: 1, page_size: 25, total: 0 });
});
await new Promise((resolve) => backend.listen(0, "127.0.0.1", resolve));

const port = 3990 + Math.floor(Math.random() * 9);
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

const browser = await chromium.launch(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {});
async function context(width) {
  const ctx = await browser.newContext({ locale: "fa-IR", viewport: { width, height: 860 }, isMobile: width < 768, hasTouch: width < 768 });
  await ctx.addCookies([{ name: "__Host-flexvpn_admin_session", value: `fvas_${"o".repeat(43)}`, domain: "localhost", path: "/", secure: true, httpOnly: true, sameSite: "Strict" }]);
  await ctx.route(/telegram\.org/, (route) => route.abort());
  return ctx;
}
async function overflow(tab) {
  return tab.evaluate(() => document.scrollingElement.scrollWidth - window.innerWidth);
}

// C01: a disabled plan explains itself and is activated from its own row, once, after a confirmation.
{
  const ctx = await context(320);
  const tab = await ctx.newPage();
  const errors = [];
  tab.on("pageerror", (error) => errors.push(error.message));
  await tab.goto(`${origin}/catalog`, { waitUntil: "load" });
  // Stage 6B: categories are tabs of the catalog desk; the reason also shows as a pill.
  await tab.getByRole("tab", { name: /پلن یک ماهه/ }).click();
  await tab.getByText("در ربات دیده نمی‌شود").first().waitFor();
  assert.ok((await tab.locator("body").innerText()).includes("خود پلن غیرفعال است"));
  assert.ok((await overflow(tab)) <= 1, "no horizontal scroll at 320 px");
  await tab.screenshot({ path: `${SHOTS}/catalog-disabled-320.png`, fullPage: true });
  await tab.getByLabel("تغییر وضعیت پلن یک ماهه").selectOption("available");
  await tab.getByRole("dialog").waitFor();
  assert.equal(posts.filter((p) => p.path.endsWith("/state")).length, 0, "nothing saved before confirmation");
  await tab.getByRole("button", { name: "ثبت تغییر" }).click();
  await tab.getByText("در ربات قابل خرید").waitFor();
  const saved = posts.filter((p) => p.path === `catalog/products/${PRODUCT}/state`);
  assert.deepEqual(saved.map((p) => p.body), [{ state: "available", expected_state: "disabled" }]);
  assert.equal(saved[0].csrf, "1");
  await tab.screenshot({ path: `${SHOTS}/catalog-available-320.png`, fullPage: true });
  assert.deepEqual(errors, []);
  await ctx.close();
}

// U14: brand saved after a confirmation; the Telegram profile sync is a second, explicit step.
for (const width of [320, 390, 1440]) {
  const ctx = await context(width);
  const tab = await ctx.newPage();
  await tab.goto(`${origin}/branding`, { waitUntil: "load" });
  await tab.getByRole("heading", { name: "برند فروشگاه" }).waitFor();
  assert.ok((await overflow(tab)) <= 1, `no horizontal scroll at ${width} px`);
  if (width === 390) {
    const before = posts.length;
    await tab.getByLabel("نام تجاری (فارسی یا انگلیسی)").fill("Azumi VPN");
    await tab.getByRole("button", { name: "بررسی و ذخیره" }).click();
    await tab.getByRole("dialog").waitFor();
    assert.equal(posts.length, before, "brand not saved before confirmation");
    await tab.getByRole("dialog").getByRole("button", { name: "ذخیره" }).click();
    await tab.getByText("ذخیره‌شده").waitFor();
    assert.equal(posts.filter((p) => p.path === "brand/telegram-profile").length, 0, "saving never touches Telegram");
    await tab.getByRole("button", { name: "اعمال روی پروفایل تلگرام…" }).click();
    await tab.getByRole("dialog").waitFor();
    assert.equal(posts.filter((p) => p.path === "brand/telegram-profile").length, 0, "no sync before confirmation");
    await tab.getByRole("button", { name: "اعمال در تلگرام" }).click();
    await tab.getByText("هماهنگ با برند فعلی").waitFor();
    const sync = posts.find((p) => p.path === "brand/telegram-profile");
    assert.deepEqual(sync.body, { confirm: true, fields: ["name"], expected_revision: REVISION });
    await tab.screenshot({ path: `${SHOTS}/branding-synced-390.png`, fullPage: true });
    // The Admin home header (session profile) and the page title (server metadata) show the brand.
    await tab.goto(`${origin}/`, { waitUntil: "load" });
    await tab.locator(".mhead-title strong").getByText("Azumi VPN").waitFor();
    assert.equal(await tab.title(), "Azumi VPN · مدیریت");
  }
  await ctx.close();
}

await browser.close();
backend.close();
console.log(`p5 part3 visual: catalog activation and branding passed (${posts.length} writes)`);
process.exit(0);
