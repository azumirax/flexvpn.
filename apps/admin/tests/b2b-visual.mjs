// Phase 5-B2B browser acceptance (optional, local): Support Inbox, broadcasts, notification Studio,
// thresholds, support settings and their Flex OS integrations, driven by Playwright against the
// production build and a *stateful synthetic* backend. Engines: Chromium; WebKit when installed.
// This is browser/device emulation only — not a real phone or a real Telegram client.
//
//   npm run build --workspace=@flexvpn/admin
//   PLAYWRIGHT_MODULE=/path/to/node_modules/playwright SHOTS=/tmp/b2b node tests/b2b-visual.mjs

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdirSync } from "node:fs";
import http from "node:http";
import { createRequire } from "node:module";

import { B2B_PERMISSIONS, b2bRoute, b2bState, BROADCAST_ID, PNG, TICKET_ID } from "./b2b-fixtures.mjs";

const require = createRequire(import.meta.url);
const { chromium, webkit, devices } = require(process.env.PLAYWRIGHT_MODULE ?? "playwright");
const SHOTS = process.env.SHOTS ?? "/tmp/b2b-shots";
mkdirSync(SHOTS, { recursive: true });
const UUID = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const now = Date.now();

const BASE = ["users.read", "subscriptions.read", "orders.read", "wallet_admin.read", "payment_review.read"];
const PROFILES = {
  // A full B2B admin with selected commerce reads (not the installed owner wildcard).
  owner: { username: "flex_owner_with_a_long_name", is_owner: false, permissions: [...BASE, ...B2B_PERMISSIONS], scopes: {}, session_expires_at: new Date(now + 36e6).toISOString() },
  reader: { username: "support_reader", is_owner: false, permissions: ["support_tickets.read"], scopes: {}, session_expires_at: new Date(now + 36e6).toISOString() },
  agent: { username: "support_agent", is_owner: false, permissions: ["support_tickets.read", "support_tickets.manage"], scopes: {}, session_expires_at: new Date(now + 36e6).toISOString() },
  caster: { username: "caster", is_owner: false, permissions: ["broadcasts.manage", "notification_settings.read"], scopes: {}, session_expires_at: new Date(now + 36e6).toISOString() },
};
const credentialFor = (role) => `fvas_${`${role}-`.padEnd(43, "0")}`;
const roleOf = (cookie) => /__Host-flexvpn_admin_session=fvas_([a-z]+)-/.exec(cookie ?? "")?.[1] ?? null;

let state = b2bState(now);
const posts = [];
const control = { staleOnce: false, failList: false, slow: 0 };

const reset = () => {
  state = b2bState(now);
  posts.length = 0;
  Object.assign(control, { staleOnce: false, failList: false, slow: 0 });
};

function ticketState(ticket, messageId = null) {
  return { id: ticket.id, number: ticket.number, version: state.version, status: ticket.status, awaiting: ticket.awaiting, priority: ticket.priority, assignee: ticket.assignee, message_id: messageId };
}

function mutate(path, body) {
  const main = state.tickets[0];
  const match = /^support\/tickets\/([^/]+)\/([a-z-]+)$/.exec(path);
  if (match) {
    if (body.expected_version !== state.version || control.staleOnce) {
      if (control.staleOnce) {
        // Another admin acted meanwhile: newer version plus a customer message.
        control.staleOnce = false;
        state.version += 1;
        state.messages.push({ id: UUID(5000 + state.messages.length), author: "customer", admin: null, body: "پیام تازهٔ مشتری در همین فاصله", attachment: null, created_at: new Date().toISOString() });
      }
      return [409, { detail: "stale" }];
    }
    const action = match[2];
    let messageId = null;
    if (action === "reply" || action === "attachment-reply") {
      if (main.status !== "open") return [409, { detail: "ticket_closed" }];
      messageId = UUID(6000 + state.messages.length);
      state.messages.push({
        id: messageId, author: "admin", admin: { id: UUID(901), label: "@flex_owner_with_a_long_name" }, body: body.body ?? null,
        attachment: action === "attachment-reply" ? { content_type: "image/png", filename: body.filename ?? "file.png", byte_size: 68 } : null,
        created_at: new Date().toISOString(),
      });
      main.awaiting = "customer";
    } else if (action === "close") {
      main.status = "closed";
      main.closed_at = new Date().toISOString();
      main.closed_by = "admin";
    } else if (action === "reopen") {
      main.status = "open";
      main.closed_at = null;
      main.awaiting = "admin";
    } else if (action === "priority") {
      main.priority = body.priority;
    } else if (action === "assign") {
      main.assignee = body.assignee_admin_id ? { id: body.assignee_admin_id, label: "@flex_owner_with_a_long_name" } : null;
    }
    state.version += 1;
    return [200, ticketState(main, messageId)];
  }
  if (path === "customer-controls/broadcasts") return [200, { id: BROADCAST_ID }];
  const template = /^customer-controls\/notification-templates\/([a-z_]+)$/.exec(path);
  if (template) {
    if (body.expected_revision !== state.templates.revision) return [409, { detail: "stale" }];
    const overrides = { ...state.templates.overrides };
    delete overrides[template[1]];
    if (!body.enabled || body.text !== null) overrides[template[1]] = { enabled: body.enabled, text: body.text };
    state.templates = { ...state.templates, overrides, revision: UUID(1600 + posts.length + 1), updated_at: new Date().toISOString() };
    return [200, { id: state.templates.revision }];
  }
  if (path === "notification-settings") {
    state.alerts = { version: UUID(1700 + posts.length + 1), settings: body };
    return [200, { id: state.alerts.version }];
  }
  if (path === "customer-controls/support") {
    state.supportConfig = { ...body };
    return [200, { id: UUID(1800) }];
  }
  return [404, { detail: "not_found" }];
}

const backend = http.createServer(async (request, response) => {
  const url = new URL(request.url, "http://backend");
  const role = roleOf(request.headers.cookie);
  const send = (status, body, type = "application/json") => {
    const run = () => response.writeHead(status, { "content-type": type }).end(typeof body === "string" || Buffer.isBuffer(body) ? body : JSON.stringify(body));
    if (control.slow) setTimeout(run, control.slow);
    else run();
  };
  if (!role || !PROFILES[role]) return send(401, { detail: "unauthenticated" });
  const path = url.pathname.replace(/^\/admin\//, "");
  if (request.method === "POST") {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}");
    posts.push({ path, body, key: request.headers["idempotency-key"], csrf: request.headers["x-flexvpn-csrf"], role });
    if (path.startsWith("support/") && !PROFILES[role].permissions.includes("support_tickets.manage")) return send(403, { detail: "forbidden" });
    const [status, payload] = mutate(path, body);
    return setTimeout(() => send(status, payload), 120);
  }
  if (path === "me") return send(200, PROFILES[role]);
  if (path === "operations/overview") return send(403, { detail: "forbidden" });
  if (path === "search") {
    const q = url.searchParams.get("q") ?? "";
    const hits = q === "1040" && PROFILES[role].permissions.includes("support_tickets.read") ? [{ kind: "ticket", id: TICKET_ID, title: "#1040", subtitle: "payment", status: "open", parent_id: null }] : [];
    return send(200, { query: q, interpreted_as: "telegram_id", hits });
  }
  if (path.endsWith("/attachment")) return send(200, PNG, "image/png");
  if (control.failList && path === "support/tickets") return send(502, { detail: "boom" });
  if (path === "refunds") return send(200, []);
  if (/^wallets\/[^/]+$/.test(path)) return send(200, { customer: { user_id: UUID(1), telegram_id: 7000000001, username: "Ali" }, cash: { posted_rial: 0, held_rial: 0, available_rial: 0 }, promotional: { posted_rial: 0, held_rial: 0, available_rial: 0 }, holds: [], events: [] });
  if (path.startsWith("customers/")) return send(200, { user_id: UUID(1), telegram_id: 7000000001, username: "Ali_Rezaei_Very_Long_Username_32", created_at: new Date(now - 9e8).toISOString(), blocked: false, service_count: 1, assigned_admin_id: null, assigned_admin_username: null });
  const b2b = b2bRoute(state, path, url.searchParams, PROFILES[role].permissions);
  if (b2b) return b2b.status ? send(b2b.status, { detail: "forbidden" }) : send(200, b2b.body);
  return send(200, { items: [], page: 1, page_size: 25, total: 0 });
});
await new Promise((resolve) => backend.listen(0, "127.0.0.1", resolve));

const port = 3700 + Math.floor(Math.random() * 200);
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
if (process.env.HOLD) {
  // Debug aid: keep the synthetic stack up for manual inspection.
  console.log(`b2b stack at ${origin}`);
  await new Promise((resolve) => setTimeout(resolve, Number(process.env.HOLD)));
}

const results = [];
const record = (name, ok, detail = "") => {
  results.push({ name, ok, detail });
  if (!ok) console.error(`FAIL ${name} ${detail}`);
};
const telegramStub = `
  window.__tg = { calls: [] };
  window.Telegram = { WebApp: { initData: "synthetic", version: "8.0", platform: "ios", colorScheme: "light", viewportStableHeight: 0,
    isVersionAtLeast() { return true; }, ready() {}, expand() {}, close() { __tg.calls.push("close"); }, onEvent() {}, offEvent() {},
    setHeaderColor() {}, setBackgroundColor() {}, enableClosingConfirmation() { __tg.calls.push("guard:on"); }, disableClosingConfirmation() { __tg.calls.push("guard:off"); },
    HapticFeedback: { notificationOccurred(t) { __tg.calls.push("haptic:" + t); }, selectionChanged() {} },
    BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} } } };`;

async function contextFor(engine, role, options = {}, theme = null) {
  const ctx = await engine.newContext({ locale: "fa-IR", ...options });
  if (theme) await ctx.addInitScript((mode) => { try { localStorage.setItem("flexos:theme", mode); } catch {} }, theme);
  await ctx.addCookies([{ name: "__Host-flexvpn_admin_session", value: credentialFor(role), domain: "localhost", path: "/", secure: true, httpOnly: true, sameSite: "Strict" }]);
  await ctx.route(/telegram\.org/, (route) => route.abort());
  return ctx;
}

async function open(ctx, path, errors) {
  const tab = await ctx.newPage();
  tab.on("pageerror", (error) => errors.push(`${path}: ${error.message}`));
  tab.on("console", (message) => {
    if (message.type() === "error" && !/telegram\.org|ERR_FAILED|net::|^Event$|status of 40[349]|status of 502/.test(message.text())) errors.push(`${path}: ${message.text()}`);
  });
  await tab.goto(`${origin}${path}`, { waitUntil: "load" });
  await tab.waitForSelector("main#main", { timeout: 15_000 });
  await settle(tab);
  return tab;
}

async function settle(tab) {
  await tab.waitForFunction(() => !document.querySelector('[aria-busy="true"], .skeleton, .ghostrows'), null, { timeout: 10_000 }).catch(() => undefined);
  await tab.waitForTimeout(250);
}

const overflow = (tab) => tab.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
const run = (name) => !process.env.ONLY || process.env.ONLY.split(",").includes(name);
const engines = [["chromium", chromium]];
try {
  const probe = await webkit.launch();
  await probe.close();
  engines.push(["webkit", webkit]);
} catch (error) {
  record("webkit engine available (informational)", true, `not installed: ${String(error.message).split("\n")[0]}`);
}

for (const [engineName, engineType] of engines) {
  const engine = await engineType.launch(engineName === "chromium" && process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {});
  const tag = (name) => `${engineName} ${name}`;

  // 1. Screens at every required width in Light and Graphite Dark: no overflow, no runtime error.
  if (run("layout")) {
    const pages = ["/support", `/support/${TICKET_ID}`, "/broadcasts", "/broadcasts?tab=history", `/broadcasts/${BROADCAST_ID}`, "/notifications", "/notifications?tab=thresholds", "/notifications/traffic_warning", "/notifications/payment_confirmed", "/support-settings", "/", "/workboard", `/customers/${UUID(1)}`];
    for (const theme of ["light", "dark"]) {
      for (const width of [320, 360, 375, 390, 430, 768, 1280, 1440]) {
        reset();
        const mobile = width < 900;
        const ctx = await contextFor(engine, "owner", { viewport: { width, height: mobile ? 780 : 900 }, isMobile: engineName === "chromium" && mobile && width < 700, hasTouch: mobile, deviceScaleFactor: mobile ? 2 : 1 }, theme);
        for (const path of pages) {
          const errors = [];
          const tab = await open(ctx, path, errors);
          const over = await overflow(tab);
          record(tag(`layout ${theme} ${width}px ${path}`), over <= 1 && errors.length === 0, `${over}px ${errors.join(" | ")}`);
          if ([390, 1440].includes(width) && engineName === "chromium") {
            await tab.screenshot({ path: `${SHOTS}/${theme}-w${width}${path.replace(/[/?=]/g, "_").replace(/_0{8}-[0-9a-f-]+/g, "_id") || "_home"}.png` });
          }
          await tab.close();
        }
        await ctx.close();
      }
    }
  }

  // 2. Conversation on a phone: full history paging, reply, stale conflict, attachment, close.
  if (run("conversation")) {
    reset();
    const device = engineName === "webkit" ? devices["iPhone 14 Pro"] : devices["Pixel 7"];
    const ctx = await contextFor(engine, "owner", { ...device });
    const errors = [];
    const tab = await open(ctx, "/support", errors);
    record(tag("queue tabs show server counts"), (await tab.locator(".queue-tabs [role=tab]").count()) === 5 && (await tab.locator(".queue-tabs .tab-count").first().innerText()) === "3");
    await tab.locator(".ticket-row").first().click();
    await tab.waitForURL(new RegExp(`/support/${TICKET_ID}$`));
    await settle(tab);
    record(tag("mobile conversation hides the list"), !(await tab.isVisible(".inbox-list")) && (await tab.isVisible(".thread")));
    const initial = await tab.locator(".thread .bubble").count();
    const atBottom = await tab.evaluate(() => { const t = document.querySelector(".thread"); return t.scrollHeight - t.scrollTop - t.clientHeight < 4; });
    record(tag("newest page loaded and scrolled to bottom"), initial === 30 && atBottom, `${initial} ${atBottom}`);
    await tab.evaluate(() => { document.querySelector(".thread").scrollTop = 0; });
    const before = await tab.evaluate(() => document.querySelector(".thread").scrollHeight);
    await tab.getByRole("button", { name: "نمایش پیام‌های قدیمی‌تر" }).click();
    await tab.waitForSelector(".thread-start");
    const ids = await tab.evaluate(() => [...document.querySelectorAll(".thread .bubble-text")].map((p) => p.textContent));
    const after = await tab.evaluate(() => ({ top: document.querySelector(".thread").scrollTop, height: document.querySelector(".thread").scrollHeight }));
    record(tag("older messages complete, unique and chronological"), (await tab.locator(".thread .bubble").count()) === 41 && new Set(ids).size === ids.length && ids[0].startsWith("سلام"), `${ids.length}`);
    record(tag("reading position kept after loading older"), after.top >= after.height - before - 40, JSON.stringify({ before, ...after }));
    record(tag("system events interleaved"), (await tab.locator(".thread-event").count()) === 3);
    record(tag("image attachment via private relay"), await tab.evaluate(() => { const img = document.querySelector(".bubble-image img"); return Boolean(img && img.complete && img.naturalWidth > 0 && img.src.includes("/api/support/attachments/")); }));
    record(tag("pdf attachment downloads"), (await tab.locator(".bubble-file[download]").count()) === 1);
    await tab.screenshot({ path: `${SHOTS}/${engineName}-conversation-history.png` });

    // Keyboard open: the composer stays inside the visible viewport.
    const box = tab.locator(".composer textarea");
    await box.focus();
    if (engineName === "chromium") {
      await tab.setViewportSize({ width: device.viewport.width, height: Math.round(device.viewport.height * 0.55) });
      await tab.waitForTimeout(500);
    }
    const composer = await tab.evaluate(() => { const r = document.querySelector(".composer").getBoundingClientRect(); return { bottom: r.bottom, view: (window.visualViewport ?? window).height ?? window.innerHeight, kb: document.documentElement.dataset.keyboard ?? "" }; });
    record(tag("composer visible with keyboard open"), composer.bottom <= composer.view + 1, JSON.stringify(composer));
    await tab.screenshot({ path: `${SHOTS}/${engineName}-conversation-keyboard.png` });
    if (engineName === "chromium") await tab.setViewportSize(device.viewport);

    // Reply → new message, exact payload, idempotency key; double submit sends once.
    await box.fill("سلام، لطفاً برنامه را به‌روزرسانی کنید و دوباره وصل شوید.");
    await tab.locator(".composer-send").dblclick();
    await tab.waitForSelector(".thread .bubble.admin:not(.pending) .bubble-text >> text=لطفاً برنامه را به‌روزرسانی");
    await tab.waitForSelector(".composer-send:not([aria-busy])");
    const replies = posts.filter((p) => p.path.endsWith("/reply"));
    record(tag("reply sent once with version, key and CSRF"), replies.length === 1 && replies[0].body.expected_version === 4 && /^[0-9a-f-]{36}$/.test(replies[0].key) && replies[0].csrf === "1", JSON.stringify(replies));
    record(tag("composer cleared after success"), (await box.inputValue()) === "");

    // Stale: another admin changed the ticket; the draft survives and a retry uses the new version.
    control.staleOnce = true;
    await box.fill("پاسخ دوم");
    await tab.locator(".composer-send").click();
    await tab.waitForSelector(".composer .note >> text=همین حالا تغییر کرده");
    await settle(tab);
    record(tag("stale conflict keeps the draft and refreshes"), (await box.inputValue()) === "پاسخ دوم" && (await tab.locator(".bubble-text >> text=پیام تازهٔ مشتری").count()) === 1);
    await tab.locator(".composer-send").click();
    await tab.waitForSelector(".thread .bubble.admin:not(.pending) .bubble-text >> text=پاسخ دوم");
    await tab.waitForSelector(".composer-send:not([aria-busy])");
    const retry = posts.filter((p) => p.path.endsWith("/reply")).at(-1);
    record(tag("retry after stale uses the refreshed version"), retry.body.expected_version === state.version - 1, JSON.stringify(retry.body));

    // Attachment reply through the multipart relay (sniffed, base64 to the backend).
    await tab.setInputFiles(".composer input[type=file]", { name: "راهنما.png", mimeType: "image/png", buffer: PNG });
    await tab.waitForSelector(".file-chip");
    await tab.locator(".composer-send").click();
    await tab.waitForFunction(() => document.querySelectorAll(".bubble-image").length >= 2);
    const upload = posts.find((p) => p.path.endsWith("/attachment-reply"));
    record(tag("attachment reply relayed as sniffed base64"), Boolean(upload) && Buffer.from(upload.body.content_base64, "base64").equals(PNG) && upload.body.filename === "راهنما.png");
    await tab.setInputFiles(".composer input[type=file]", { name: "evil.png", mimeType: "image/png", buffer: Buffer.from("<script>alert(1)</script>") });
    await tab.locator(".composer-send").click();
    await tab.waitForSelector(".composer .note >> text=فایل پذیرفته نشد");
    record(tag("spoofed file refused before reaching the backend"), posts.filter((p) => p.path.endsWith("/attachment-reply")).length === 1);
    await tab.locator(".file-chip button").click();

    // Draft preservation across navigation (this tab only).
    await box.fill("پیش‌نویس نیمه‌کاره");
    await tab.goto(`${origin}/support`);
    await settle(tab);
    await tab.goto(`${origin}/support/${TICKET_ID}`);
    await settle(tab);
    record(tag("unsent draft restored"), (await tab.locator(".composer textarea").inputValue()) === "پیش‌نویس نیمه‌کاره");
    await tab.locator(".composer textarea").fill("");

    // Close via details sheet with confirmation; the composer turns into the closed note.
    await tab.getByRole("button", { name: "جزئیات و اقدامات" }).click();
    await tab.waitForSelector(".sheet .manage-panel");
    await tab.screenshot({ path: `${SHOTS}/${engineName}-conversation-details.png` });
    await tab.locator(".sheet .manage-panel").getByRole("button", { name: "بستن تیکت" }).click();
    await tab.waitForSelector(".dialog");
    await tab.locator(".dialog").getByRole("button", { name: "بستن تیکت" }).dblclick();
    await tab.waitForSelector(".composer.closed-note");
    record(tag("close confirmed once"), posts.filter((p) => p.path.endsWith("/close")).length === 1);
    await tab.goBack();
    await tab.waitForTimeout(300);
    record(tag("Back closes the details sheet first"), !(await tab.isVisible(".sheet")) && new URL(tab.url()).pathname === `/support/${TICKET_ID}`, tab.url());
    record(tag("conversation runtime errors"), errors.length === 0, errors.join(" | "));
    await ctx.close();
  }

  // 3. Desktop split view and keyboard: list + conversation side by side, Ctrl+Enter sends.
  if (run("desktop")) {
    reset();
    const ctx = await contextFor(engine, "agent", { viewport: { width: 1440, height: 900 } });
    const errors = [];
    const tab = await open(ctx, `/support/${TICKET_ID}`, errors);
    record(tag("desktop split view"), (await tab.isVisible(".inbox-list")) && (await tab.isVisible(".conversation")) && (await tab.isVisible(".conv-side")));
    await tab.locator(".composer textarea").fill("پاسخ با میانبر");
    await tab.keyboard.press("Control+Enter");
    await tab.waitForSelector(".thread .bubble-text >> text=پاسخ با میانبر");
    record(tag("Ctrl+Enter sends"), posts.some((p) => p.body.body === "پاسخ با میانبر"));
    // Agent has no users/subscriptions/orders/wallet: no finance or service context leaks into the panel.
    const side = await tab.locator(".conv-side").innerText();
    record(tag("support agent sees no finance/service context"), !/کیف پول|سفارش‌های اخیر|سرویس‌ها|Flex 360/.test(side), side.slice(0, 120));
    // Assign to self through the sheet.
    await tab.getByRole("button", { name: /واگذاری|تغییر مسئول/ }).first().click();
    await tab.waitForSelector(".sheet >> text=سپردن به خودم");
    await tab.getByRole("button", { name: "سپردن به خودم" }).click();
    await tab.waitForFunction(() => !document.querySelector(".sheet"));
    record(tag("assign to self"), posts.some((p) => p.path.endsWith("/assign") && p.body.assignee_admin_id === UUID(901)));
    record(tag("desktop runtime errors"), errors.length === 0, errors.join(" | "));
    await ctx.close();
  }

  // 4. Permissions: read-only and unrelated roles get no working mutation controls or menus.
  if (run("rbac")) {
    reset();
    for (const [role, expectSupport, expectBroadcast] of [["reader", true, false], ["caster", false, true]]) {
      const ctx = await contextFor(engine, role, { viewport: { width: 1280, height: 860 } });
      const errors = [];
      const tab = await open(ctx, "/", errors);
      // Stage 6B shell: the support workspace's pages are listed in the context panel once its
      // rail item is selected; a role without it has no such rail item.
      const rail = tab.locator('.rail-item[title="پشتیبانی و ارتباطات"]');
      if (await rail.count()) await rail.click();
      const nav = await tab.locator(".navpanel").innerText();
      record(tag(`${role} sidebar`), nav.includes("صندوق پشتیبانی") === expectSupport && nav.includes("ارسال همگانی") === expectBroadcast && !nav.includes("تنظیمات پشتیبانی"), nav.replace(/\s+/g, " ").slice(0, 200));
      const inbox = await open(ctx, `/support/${TICKET_ID}`, errors);
      if (expectSupport) {
        record(tag(`${role} conversation is read-only`), (await inbox.locator(".composer textarea").count()) === 0 && (await inbox.locator(".manage-panel").count()) === 0 && (await inbox.locator("text=فقط مشاهده").count()) > 0);
      } else {
        record(tag(`${role} cannot open inbox`), (await inbox.locator("text=اجازهٔ دسترسی ندارید").count()) > 0);
      }
      const settings = await open(ctx, "/support-settings", errors);
      record(tag(`${role} support settings forbidden`), (await settings.locator("text=اجازهٔ دسترسی ندارید").count()) > 0);
      if (role === "caster") {
        const studio = await open(ctx, "/notifications/test_ready", errors);
        record(tag("read-only Studio has no save"), (await studio.locator("textarea[disabled]").count()) === 1 && (await studio.locator(".sticky-actions").count()) === 0);
      }
      record(tag(`${role} runtime errors`), errors.length === 0, errors.join(" | "));
      await ctx.close();
    }
  }

  // 5. Broadcast composer: preview, confirmation with count, single submission, history/detail.
  if (run("broadcast")) {
    reset();
    const ctx = await contextFor(engine, "owner", { ...(engineName === "webkit" ? devices["iPhone 14 Pro"] : devices["Pixel 7"]) });
    await ctx.addInitScript(telegramStub);
    const errors = [];
    const tab = await open(ctx, "/broadcasts", errors);
    record(tag("audience counts shown"), (await tab.locator(".audience .count").first().innerText()) === "4,210");
    await tab.locator(".audience", { hasText: "خریداران" }).click();
    const text = "اطلاعیه: سرورها امشب ساعت ۲ به‌روزرسانی می‌شوند.\nhttps://t.me/flex_news";
    await tab.locator("textarea").fill(text);
    await tab.getByRole("tab", { name: "پیش‌نمایش در تلگرام" }).click();
    record(tag("telegram preview shows plain text"), (await tab.locator(".tg-message").first().innerText()).includes("سرورها امشب"));
    await tab.getByRole("tab", { name: "ویرایش" }).click();
    await tab.getByRole("button", { name: "بررسی و ارسال" }).click();
    await tab.waitForSelector(".dialog");
    record(tag("confirmation names audience and count"), (await tab.locator(".dialog").innerText()).includes("1,730"));
    await tab.screenshot({ path: `${SHOTS}/${engineName}-broadcast-confirm.png` });
    await tab.locator(".dialog").getByRole("button", { name: "ثبت ارسال" }).dblclick();
    await tab.waitForURL(new RegExp(`/broadcasts/${BROADCAST_ID}$`));
    const sent = posts.filter((p) => p.path === "customer-controls/broadcasts");
    record(tag("broadcast submitted once with exact payload"), sent.length === 1 && sent[0].body.audience === "buyers" && sent[0].body.message === text && Boolean(sent[0].key), JSON.stringify(sent));
    await settle(tab);
    record(tag("detail separates uncertain from failed"), (await tab.locator(".segments").innerText()).includes("نامشخص") && (await tab.locator("text=پاسخ تلگرام دریافت نشد").count()) === 1);
    await tab.goto(`${origin}/broadcasts`);
    await settle(tab);
    await tab.getByRole("button", { name: "بازگشت به چت ربات" }).click();
    record(tag("bot handoff closes the Mini App"), (await tab.evaluate(() => window.__tg.calls)).includes("close"));
    record(tag("broadcast runtime errors"), errors.length === 0, errors.join(" | "));
    await ctx.close();
  }

  // 6. Notification Studio: catalog, variable insertion, validation, save/reload, guard, mandatory.
  if (run("studio")) {
    reset();
    const ctx = await contextFor(engine, "owner", { viewport: { width: 1280, height: 900 } });
    const errors = [];
    const tab = await open(ctx, "/notifications", errors);
    record(tag("catalog renders every backend event"), (await tab.locator(".template-row").count()) === Object.keys(state.templates.catalog).length);
    record(tag("disabled and custom states visible"), (await tab.locator(".template-row", { hasText: "پایان اعتبار" }).innerText()).includes("خاموش"));
    await tab.goto(`${origin}/notifications/test_ready`);
    await settle(tab);
    const area = tab.locator("form textarea");
    await area.fill("سرویس تست ");
    await area.press("End");
    await tab.locator(".var-chip", { hasText: "نام سرویس" }).click();
    record(tag("variable inserted at caret"), (await area.inputValue()) === "سرویس تست {service}");
    record(tag("simulated preview uses samples"), (await tab.locator(".tg-message").innerText()).includes("سرویس شخصی"));
    await area.fill("مبلغ {amount}");
    record(tag("unsupported variable blocks save"), (await tab.locator(".field-error").innerText()).includes("amount") && (await tab.locator(".sticky-actions button[type=submit]").isDisabled()));
    await area.fill("🧪 «{service}» آماده است.");
    // In-app navigation with unsaved edits asks first.
    await tab.locator('.rail-item[title="پشتیبانی و ارتباطات"]').click();
    await tab.locator(".navpanel a", { hasText: "صندوق پشتیبانی" }).click();
    await tab.waitForSelector(".dialog >> text=ذخیره نشده");
    record(tag("unsaved guard on navigation"), new URL(tab.url()).pathname === "/notifications/test_ready");
    await tab.locator(".dialog").getByRole("button", { name: /ماندن|انصراف/ }).click();
    await tab.locator(".sticky-actions button[type=submit]").click();
    await tab.waitForSelector(".toast");
    const saved = posts.find((p) => p.path === "customer-controls/notification-templates/test_ready");
    record(tag("template saved with revision"), saved?.body.expected_revision === UUID(1600) && saved?.body.text === "🧪 «{service}» آماده است." && saved?.body.enabled === true, JSON.stringify(saved?.body));
    await settle(tab);
    record(tag("reload shows custom state"), (await tab.locator(".pill", { hasText: "متن سفارشی ذخیره‌شده" }).count()) === 1);
    await tab.goto(`${origin}/notifications/payment_confirmed`);
    await settle(tab);
    record(tag("mandatory template cannot be disabled"), (await tab.locator("form input[type=checkbox]").count()) === 0 && (await tab.locator("text=همیشه ارسال می‌شود").count()) === 1);
    // Thresholds.
    await tab.goto(`${origin}/notifications?tab=thresholds`);
    await settle(tab);
    await tab.getByLabel("درصد آستانهٔ 1").fill("75");
    await tab.locator(".sticky-actions button[type=submit]").click();
    await tab.waitForSelector(".toast");
    const alerts = posts.find((p) => p.path === "notification-settings");
    record(tag("thresholds saved sorted with exact units"), JSON.stringify(alerts?.body) === JSON.stringify({ usage: [{ percentage: 75, enabled: true }, { percentage: 90, enabled: true }], time: [{ seconds: 86400, enabled: true }, { seconds: 21600, enabled: true }] }), JSON.stringify(alerts?.body));
    // Support settings.
    await tab.goto(`${origin}/support-settings`);
    await settle(tab);
    await tab.locator("input[type=url]").fill("javascript:alert(1)");
    record(tag("unsafe contact URL rejected in the form"), (await tab.locator(".field-error").count()) === 1);
    await tab.locator("input[type=url]").fill("https://t.me/flex_help");
    await tab.locator(".sticky-actions button[type=submit]").click();
    await tab.waitForSelector(".toast");
    const support = posts.find((p) => p.path === "customer-controls/support");
    record(tag("support settings saved"), support?.body.contact_url === "https://t.me/flex_help" && support?.body.label === "ارتباط با پشتیبانی", JSON.stringify(support?.body));
    record(tag("studio runtime errors"), errors.length === 0, errors.join(" | "));
    await ctx.close();
  }

  // 7. Integrations: Mission Control cards, Workboard lane, Customer 360 tab, Spotlight hit.
  if (run("integration")) {
    reset();
    const ctx = await contextFor(engine, "owner", { viewport: { width: 390, height: 800 }, hasTouch: true, isMobile: engineName === "chromium" });
    const errors = [];
    const home = await open(ctx, "/", errors);
    const card = home.locator("a.lrow-link", { hasText: "تیکت‌های در انتظار پاسخ" });
    record(tag("mission control support card"), (await card.count()) === 1 && (await card.getAttribute("href")) === "/support?queue=waiting");
    await card.click();
    await home.waitForURL(/\/support$/);
    await settle(home);
    record(tag("deep link selects queue"), (await home.locator(".queue-tabs [aria-selected=true]").innerText()).includes("در انتظار پاسخ"));
    const board = await open(ctx, "/workboard", errors);
    record(tag("workboard support lane read-only"), (await board.locator(".flow-lane", { hasText: "تیکت‌های در انتظار پاسخ" }).locator("a.flow-item").count()) === 3);
    const c360 = await open(ctx, `/customers/${UUID(1)}`, errors);
    await c360.getByRole("tab", { name: "تیکت‌ها" }).click();
    await settle(c360);
    record(tag("customer 360 tickets tab"), (await c360.locator(`a[href="/support/${TICKET_ID}"]`).count()) >= 1);
    await c360.getByRole("button", { name: "جست‌وجو" }).click();
    await c360.locator(".spotlight-input input").fill("۱۰۴۰");
    await c360.waitForSelector(".spotlight-item >> text=#1040");
    await c360.locator(".spotlight-item", { hasText: "#1040" }).click();
    await c360.waitForURL(new RegExp(`/support/${TICKET_ID}$`));
    record(tag("spotlight opens ticket"), true);
    // Error and slow network: honest error state with retry; no fabricated rows.
    control.failList = true;
    const failing = await open(ctx, "/support", errors);
    record(tag("inbox error state"), (await failing.locator("text=دریافت تیکت‌ها انجام نشد").count()) === 1 && (await failing.locator(".ticket-row").count()) === 0);
    control.failList = false;
    await failing.getByRole("button", { name: "تلاش دوباره" }).click();
    await settle(failing);
    record(tag("retry recovers"), (await failing.locator(".ticket-row").count()) > 0);
    control.slow = 1500;
    const slow = await ctx.newPage();
    await slow.goto(`${origin}/support/${TICKET_ID}`);
    await slow.waitForSelector(".ghostrows", { timeout: 5000 }).catch(() => undefined);
    record(tag("slow network shows skeleton"), (await slow.locator(".ghostrows").count()) > 0);
    control.slow = 0;
    await settle(slow);
    // Large text: 20 px base, still no horizontal overflow.
    await slow.addStyleTag({ content: "html { font-size: 20px !important; } body { font-size: 20px !important; }" });
    await slow.waitForTimeout(200);
    record(tag("large text conversation without overflow"), (await overflow(slow)) <= 1);
    await slow.screenshot({ path: `${SHOTS}/${engineName}-large-text-conversation.png` });
    record(tag("integration runtime errors"), errors.length === 0, errors.join(" | "));
    await ctx.close();
  }

  // 8. Reduced motion and System theme follow the OS; Dark keeps readable bubbles.
  if (run("themes")) {
    reset();
    const ctx = await contextFor(engine, "owner", { viewport: { width: 390, height: 800 }, colorScheme: "dark", reducedMotion: "reduce" }, "system");
    const errors = [];
    const tab = await open(ctx, `/support/${TICKET_ID}`, errors);
    record(tag("system theme follows OS dark"), (await tab.evaluate(() => document.documentElement.dataset.theme)) === "dark");
    await tab.screenshot({ path: `${SHOTS}/${engineName}-system-dark-conversation.png` });
    record(tag("themes runtime errors"), errors.length === 0, errors.join(" | "));
    await ctx.close();
  }
  await engine.close();
}

const failed = results.filter((item) => !item.ok);
console.log(`b2b visual: ${results.length - failed.length}/${results.length} checks passed; screenshots in ${SHOTS}`);
for (const item of failed) console.log(`  ✗ ${item.name}: ${item.detail}`);
server.kill("SIGTERM");
backend.close();
assert.equal(failed.length, 0);
process.exit(0);
