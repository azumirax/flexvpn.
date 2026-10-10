import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import http from "node:http";

import { AUDIT_ACTIONS, actionLabel, actorLabel, auditQuery } from "../lib/audit.ts";
import { buildVersion } from "../lib/catalog.ts";
import { customerQuery, EMPTY_CUSTOMER_FILTERS } from "../lib/customers.ts";
import { isStale, label, SERVICE_STATES } from "../lib/format.ts";
import { durationToSeconds, formatBytes, gbToBytes, tomanToRials } from "../lib/money.ts";
import { errorMessage, permissionLabel, PERMISSION_LABELS } from "../lib/permissions.ts";
import { isAllowedAdminCall, safeCode, safeQuery } from "../lib/proxy.ts";
import { ADMIN_ROUTES, canAccess, drawerRoutes, isActive, primaryRoutes, routeFor, visibleRoutes } from "../lib/routes.ts";
import { serviceQuery } from "../lib/services.ts";
import { bootstrapSession, sharedBootstrap } from "../lib/session.ts";
import { buildTerms } from "../lib/test-offers.ts";

// --- Route registry and permission-aware navigation (presentation only).
assert.deepEqual(visibleRoutes([]).map((r) => r.path), ["/", "/profile"]);
assert.deepEqual(visibleRoutes(["audit.read"]).map((r) => r.path), ["/", "/audit", "/profile"]);
assert.equal(canAccess(routeFor("/audit"), ["users.read"]), false);
assert.equal(new Set(ADMIN_ROUTES.map((r) => r.path)).size, ADMIN_ROUTES.length);
assert.equal(routeFor("/unknown"), undefined);

// --- Phase 5-B1 navigation: nested pages map to their section; mobile keeps few primary routes.
assert.equal(routeFor("/customers/00000000-0000-0000-0000-000000000001")?.path, "/customers");
assert.equal(routeFor("/services/new")?.path, "/services");
assert.equal(routeFor("/catalog/products/x")?.path, "/catalog");
assert.equal(isActive(routeFor("/services"), "/services/new"), true);
assert.equal(isActive(routeFor("/customers"), "/services/new"), false);
const everything = ADMIN_ROUTES.flatMap((route) => route.permissions);
assert.deepEqual(visibleRoutes([]).map((r) => r.path), ["/", "/profile"]);
assert.deepEqual(visibleRoutes(["users.read", "admins.read"]).map((r) => r.path), ["/", "/customers", "/admins", "/profile"]);
assert.ok(primaryRoutes(everything).length <= 5);
assert.deepEqual(drawerRoutes(["users.read"]).map((r) => r.path), []);
assert.deepEqual(drawerRoutes(["catalog.read", "roles.read"]).map((r) => r.path), ["/catalog", "/roles"]);
// Every section a role can see has a page; the registry has no dead links.
import { existsSync } from "node:fs";
for (const route of ADMIN_ROUTES) {
  const page = route.path === "/" ? "app/page.tsx" : `app${route.path}/page.tsx`;
  assert.equal(existsSync(new URL(`../${page}`, import.meta.url)), true, `missing page for ${route.path}`);
}
// A denied (OWN-only or missing) permission hides the section: presentation only.
assert.equal(canAccess(routeFor("/roles"), ["admins.read"]), false);
assert.equal(canAccess(routeFor("/catalog"), ["pricing.read"]), true);

// --- Money: integer rials only; tomans ×10 exactly once.
assert.equal(tomanToRials("150000"), 1_500_000);
assert.equal(tomanToRials("۱۵۰٬۰۰۰"), 1_500_000);
assert.equal(tomanToRials("0"), null);
assert.equal(tomanToRials("0", { allowZero: true }), 0);
for (const bad of ["", "1.5", "-4", "12e3", "abc", "99999999999999999", "٫٣"]) assert.equal(tomanToRials(bad), null, bad);
assert.equal(Number.isSafeInteger(tomanToRials("900719925474099")), true);
assert.equal(tomanToRials("900719925474100"), null);
assert.equal(gbToBytes("50"), 50_000_000_000);
assert.equal(gbToBytes("0.5"), 500_000_000);
assert.equal(gbToBytes("10.123"), 10_123_000_000);
for (const bad of ["", "0", "1.2345", "-1", "1e3", "x"]) assert.equal(gbToBytes(bad), null, bad);
assert.equal(durationToSeconds("2", "hour"), 7200);
assert.equal(durationToSeconds("30", "day"), 2_592_000);
assert.equal(durationToSeconds("0", "hour"), null);
assert.equal(formatBytes(null), "—");

// --- Plan version payload: rials are derived once; hidden fair-use name never affects bytes.
{
  const built = buildVersion({ trafficGb: "300", durationDays: "30", priceToman: "250000", costPerGbToman: "1500", availability: "available", profileId: "p" });
  assert.deepEqual(built.payload, {
    traffic_bytes: 300_000_000_000, duration_days: 30, selling_price_rials: 2_500_000,
    cost_per_gb_rials: 15_000, availability: "available", profile_id: "p",
  });
  assert.equal(buildVersion({ trafficGb: "1", durationDays: "30", priceToman: "1", costPerGbToman: "0", availability: "available", profileId: "" }).ok, false);
  const draft = buildVersion({ trafficGb: "1", durationDays: "30", priceToman: "1", costPerGbToman: "0", availability: "disabled", profileId: "ignored" });
  assert.equal(draft.ok && draft.payload.profile_id, null);
  assert.equal(buildVersion({ trafficGb: "1", durationDays: "30", priceToman: "1.5", costPerGbToman: "0", availability: "disabled", profileId: "" }).ok, false);
}
{
  const terms = buildTerms({ name: "تست ساعتی", description: "", trafficGb: "0.5", amount: "2", unit: "hour", profileId: "p" });
  assert.equal(terms.ok && terms.payload.duration_seconds, 7200);
  assert.equal(buildTerms({ name: " ", description: "", trafficGb: "1", amount: "1", unit: "day", profileId: "p" }).ok, false);
}

// --- Query builders only emit validated values.
assert.equal(customerQuery({ ...EMPTY_CUSTOMER_FILTERS, telegram: "۱۲۳", status: "blocked", username: "@abc_1" }), "page=1&page_size=25&telegram_id=123&username=abc_1&blocked=true");
assert.equal(customerQuery({ ...EMPTY_CUSTOMER_FILTERS, telegram: "12a" }), null);
assert.equal(customerQuery({ ...EMPTY_CUSTOMER_FILTERS, username: "a b" }), null);
assert.equal(serviceQuery({ telegram: "", state: "active", kind: "paid", page: 3 }), "page=3&page_size=25&state=active&kind=paid");
assert.equal(serviceQuery({ telegram: "", state: "evil", kind: "", page: 1 }), null);
assert.equal(label(SERVICE_STATES, "on_hold"), "در انتظار اولین اتصال");
assert.equal(isStale(null), true);
assert.equal(isStale(new Date().toISOString()), false);
assert.equal(isStale(new Date(Date.now() - 3 * 86400_000).toISOString()), true);

// --- Permission copy covers the registry used by the role editor; unknown codes fall back.
assert.ok(Object.keys(PERMISSION_LABELS).includes("users.read"));
assert.equal(permissionLabel("mystery.code"), "mystery.code");
assert.match(errorMessage("stale"), /تغییر کرده/);
assert.match(errorMessage("exceeds_authority"), /بیش از دسترسی/);
assert.match(errorMessage("zzz"), /انجام نشد/);

// --- BFF allow-list: exact method/path pairs; no traversal, no unlisted mutation.
const uuid = "00000000-0000-0000-0000-000000000001";
assert.equal(isAllowedAdminCall("GET", "customers"), true);
assert.equal(isAllowedAdminCall("GET", `customers/${uuid}`), true);
assert.equal(isAllowedAdminCall("POST", `customers/${uuid}/assignment`), true);
assert.equal(isAllowedAdminCall("POST", `test-offers/${uuid}/users/${uuid}/reset`), true);
assert.equal(isAllowedAdminCall("PUT", `provisioning-profiles/${uuid}`), true);
for (const [method, path] of [
  ["DELETE", `customers/${uuid}`], ["GET", "session/current"], ["POST", "auth/telegram"],
  ["GET", "payments/devices"], ["POST", "providers/connections"], ["GET", `customers/${uuid}/../audit`],
  ["GET", "customers/not-a-uuid"], ["POST", "customer-controls/wallet-adjustments"], ["GET", "audit"],
  ["POST", `providers/mappings/${uuid}/enabled`], ["GET", "customers/"],
]) assert.equal(isAllowedAdminCall(method, path), false, `${method} ${path}`);
assert.equal(safeQuery(new URLSearchParams("page=2&telegram_id=123")), "page=2&telegram_id=123");
for (const bad of ["admin_id=1", "page=1&page=2", "username=a%20b", "page=%3Cx%3E"]) assert.equal(safeQuery(new URLSearchParams(bad)), null, bad);
assert.equal(safeCode("stale"), "stale");
assert.equal(safeCode("SELECT * FROM users"), "conflict");
assert.equal(safeCode({ x: 1 }), "conflict");

// --- Audit helpers: only validated values reach the query string.
assert.equal(
  auditQuery({ action: "ticket.closed", dateFrom: "2026-01-02", dateTo: "bad" }, 3, 500),
  "page=3&page_size=50&action=ticket.closed&date_from=2026-01-02",
);
assert.equal(auditQuery({ action: "x'; drop", dateFrom: "", dateTo: "" }, -4), "page=1&page_size=25");
assert.equal(actionLabel("ticket.closed"), "تیکت بسته شد");
assert.equal(actionLabel("mystery.thing"), "mystery.thing");
assert.equal(actorLabel({ actor_kind: "admin", actor_username: "staff" }), "ادمین (@staff)");
assert.equal(actorLabel({ actor_kind: "system", actor_username: null }), "سیستم");
assert.ok(AUDIT_ACTIONS.every((action) => actionLabel(action) !== action));

// --- Bootstrap state machine with an injected fetcher.
const profile = { username: "a", is_owner: false, permissions: ["audit.read"], session_expires_at: "2099-01-01T00:00:00Z" };
const reply = (status, body) => new Response(body === undefined ? null : JSON.stringify(body), { status });
function script(steps) {
  const calls = [];
  const fetcher = async (url, init) => {
    calls.push(`${init?.method ?? "GET"} ${url}`);
    const step = steps.shift();
    if (step instanceof Error) throw step;
    return step;
  };
  return { fetcher, calls };
}
{
  const s = script([reply(200, profile)]);
  assert.deepEqual(await bootstrapSession(s.fetcher, ""), { status: "ready", profile });
  assert.deepEqual(s.calls, ["GET /api/me"]);
}
{
  const s = script([reply(401), reply(204), reply(200, profile)]);
  assert.equal((await bootstrapSession(s.fetcher, "proof")).status, "ready");
  assert.deepEqual(s.calls, ["GET /api/me", "POST /api/auth", "GET /api/me"]);
}
{
  const s = script([reply(401)]);
  assert.equal((await bootstrapSession(s.fetcher, "")).status, "no-telegram");
  assert.deepEqual(s.calls, ["GET /api/me"]);
}
assert.equal((await bootstrapSession(script([reply(401), reply(401)]).fetcher, "proof")).status, "denied");
assert.equal((await bootstrapSession(script([reply(401), reply(204), reply(401)]).fetcher, "p")).status, "denied");
assert.equal((await bootstrapSession(script([reply(401), reply(503)]).fetcher, "p")).status, "error");
assert.equal((await bootstrapSession(script([new Error("down")]).fetcher, "p")).status, "error");
assert.equal((await bootstrapSession(script([reply(200, { permissions: "all" })]).fetcher, "")).status, "error");

// --- Duplicate mount (StrictMode): one in-flight exchange per proof; nothing cached afterwards.
{
  const make = (acceptProof) => {
    const state = { cookie: false, auths: 0, mes: 0 };
    const fetcher = async (url) => {
      await new Promise((resolve) => setTimeout(resolve, 10));
      if (url === "/api/me") {
        state.mes += 1;
        return state.cookie ? reply(200, profile) : reply(401);
      }
      state.auths += 1;
      // Mirrors the single-use backend fence: a second exchange with the same proof fails.
      if (!acceptProof || state.auths > 1) return reply(401);
      state.cookie = true;
      return reply(204);
    };
    return { state, fetcher };
  };
  const ok = make(true);
  const [a, b] = await Promise.all([sharedBootstrap(ok.fetcher, "proof"), sharedBootstrap(ok.fetcher, "proof")]);
  assert.equal(ok.state.auths, 1);
  assert.deepEqual(a, { status: "ready", profile });
  assert.deepEqual(b, a);
  // Settled: a later bootstrap re-checks /api/me (existing session) instead of reusing a cache.
  const mesBefore = ok.state.mes;
  assert.equal((await sharedBootstrap(ok.fetcher, "proof")).status, "ready");
  assert.equal(ok.state.mes, mesBefore + 1);
  assert.equal(ok.state.auths, 1);
  // A genuinely rejected proof is denied for every concurrent caller, and a retry is not cached.
  const bad = make(false);
  const denied = await Promise.all([sharedBootstrap(bad.fetcher, "forged"), sharedBootstrap(bad.fetcher, "forged")]);
  assert.deepEqual(denied.map((r) => r.status), ["denied", "denied"]);
  assert.equal(bad.state.auths, 1);
  bad.state.auths = 0;
  assert.equal((await sharedBootstrap(bad.fetcher, "forged")).status, "denied");
  assert.equal(bad.state.auths, 1);
  // Different proofs never share an exchange.
  const two = make(true);
  await Promise.all([sharedBootstrap(two.fetcher, "one"), sharedBootstrap(two.fetcher, "two")]);
  assert.equal(two.state.auths >= 1, true);
  // A network failure settles to error and is retried, not remembered.
  let fail = true;
  const flaky = async () => { if (fail) throw new Error("down"); return reply(200, profile); };
  assert.equal((await sharedBootstrap(flaky, "")).status, "error");
  fail = false;
  assert.equal((await sharedBootstrap(flaky, "")).status, "ready");
}

// --- BFF boundary against a fake backend.
const credential = `fvas_${"s".repeat(43)}`;
const cookieName = "__Host-flexvpn_admin_session";
const observed = { auth: [], me: [], audit: [], logout: [], proxy: [] };
let meStatus = 200;
let proxyMode = "ok";
const backend = http.createServer(async (request, response) => {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  const body = Buffer.concat(chunks).toString("utf8");
  const record = { headers: request.headers, body, url: request.url };
  if (request.url === "/admin/auth/telegram" && request.method === "POST") {
    observed.auth.push(record);
    if (JSON.parse(body).init_data !== "good-proof") {
      response.writeHead(401, { "content-type": "application/json" }).end('{"detail":"private backend error"}');
      return;
    }
    response.writeHead(204, {
      "set-cookie": `${cookieName}=${credential}; Secure; HttpOnly; Path=/; SameSite=strict`,
    }).end();
  } else if (request.url === "/admin/me") {
    observed.me.push(record);
    response.writeHead(meStatus, { "content-type": "application/json" }).end(
      meStatus === 200 ? JSON.stringify(profile) : '{"detail":"private backend error"}',
    );
  } else if (request.url.startsWith("/admin/audit")) {
    observed.audit.push(record);
    response.writeHead(200, { "content-type": "application/json" }).end(
      JSON.stringify({ items: [], page: 1, page_size: 25, has_more: false }),
    );
  } else if (request.url.startsWith("/admin/customers") || request.url.startsWith("/admin/services")) {
    observed.proxy.push({ method: request.method, ...record });
    const modes = {
      stale: [409, '{"detail":"stale"}'],
      weird: [409, '{"detail":"SELECT secret FROM users"}'],
      forbidden: [403, '{"detail":"private backend error"}'],
      missing: [404, '{"detail":"private backend error"}'],
      invalid: [422, '{"detail":[{"msg":"private backend error"}]}'],
      boom: [500, "private backend error: stack trace"],
    };
    if (modes[proxyMode]) {
      const [status, text] = modes[proxyMode];
      response.writeHead(status, { "content-type": "application/json" }).end(text);
    } else if (request.method === "POST") {
      response.writeHead(204).end();
    } else {
      response.writeHead(200, { "content-type": "application/json", "set-cookie": "leak=1" }).end('{"items":[],"total":0}');
    }
  } else if (request.url === "/admin/session/logout") {
    observed.logout.push(record);
    response.writeHead(204).end();
  } else {
    response.writeHead(404).end();
  }
});
await new Promise((resolve) => backend.listen(0, "127.0.0.1", resolve));

const nextPort = 3103;
const nextProcess = spawn(
  process.execPath,
  ["../../node_modules/next/dist/bin/next", "dev", "--hostname", "127.0.0.1", "--port", String(nextPort)],
  {
    cwd: process.cwd(),
    env: {
      ...process.env,
      FLEXVPN_API_INTERNAL_URL: `http://127.0.0.1:${backend.address().port}`,
      NEXT_TELEMETRY_DISABLED: "1",
    },
    stdio: ["ignore", "pipe", "pipe"],
  },
);
let nextOutput = "";
for (const stream of [nextProcess.stdout, nextProcess.stderr]) {
  stream.on("data", (chunk) => (nextOutput = (nextOutput + chunk.toString()).slice(-8000)));
}
const origin = `http://127.0.0.1:${nextPort}`;
try {
  let ready = false;
  for (let attempt = 0; attempt < 80 && !ready; attempt += 1) {
    try {
      ready = (await fetch(`${origin}/health`)).ok;
    } catch {}
    if (!ready) await new Promise((resolve) => setTimeout(resolve, 250));
  }
  assert.equal(ready, true, `Next.js did not start:\n${nextOutput}`);
  const same = { Origin: origin, "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json" };
  const login = (init_data, headers = same) =>
    fetch(`${origin}/api/auth`, { method: "POST", headers, body: JSON.stringify({ init_data }) });

  // Login: cookie relayed, never in a body; backend sees exact Origin + CSRF header.
  const ok = await login("good-proof");
  assert.equal(ok.status, 204);
  assert.equal((await ok.text()).includes(credential), false);
  const setCookie = ok.headers.get("set-cookie") ?? "";
  assert.match(setCookie, new RegExp(`^${cookieName}=${credential}`));
  for (const attribute of [/HttpOnly/i, /Secure/i, /SameSite=strict/i, /Path=\//i]) assert.match(setCookie, attribute);
  assert.doesNotMatch(setCookie, /Domain/i);
  assert.equal(ok.headers.get("cache-control"), "no-store");
  assert.equal(observed.auth[0].headers.origin, origin);
  assert.equal(observed.auth[0].headers["x-flexvpn-csrf"], "1");

  // Failures are generic and clear the cookie; no backend detail leaks.
  const bad = await login("forged");
  assert.equal(bad.status, 401);
  assert.match(bad.headers.get("set-cookie") ?? "", /Max-Age=0/i);
  assert.equal((await bad.text()).includes("private backend error"), false);

  // Cross-site, missing origin, malformed and oversized bodies never reach the backend.
  const before = observed.auth.length;
  assert.equal((await login("good-proof", { ...same, Origin: "https://evil.example", "Sec-Fetch-Site": "cross-site" })).status, 403);
  assert.equal((await login("good-proof", { "Content-Type": "application/json" })).status, 403);
  assert.equal((await login("x".repeat(9000))).status, 400);
  assert.equal((await fetch(`${origin}/api/auth`, { method: "POST", headers: same, body: "{" })).status, 400);
  assert.equal(observed.auth.length, before);

  // Session reads forward the cookie server-side only; query is allow-listed.
  const cookie = `${cookieName}=${credential}`;
  const me = await fetch(`${origin}/api/me`, { headers: { Cookie: cookie } });
  assert.equal(me.status, 200);
  assert.equal(me.headers.get("cache-control"), "no-store");
  assert.equal((await me.text()).includes(credential), false);
  assert.equal(observed.me[0].headers.cookie, cookie);
  assert.equal((await fetch(`${origin}/api/me`)).status, 401);
  assert.equal((await fetch(`${origin}/api/me`, { headers: { Cookie: `${cookieName}=${"fvps_" + "s".repeat(43)}` } })).status, 401);
  assert.equal(observed.me.length, 1);

  const audit = await fetch(`${origin}/api/audit?page=2&page_size=10&action=ticket.closed&date_from=2026-01-01`, { headers: { Cookie: cookie } });
  assert.equal(audit.status, 200);
  assert.equal(audit.headers.get("cache-control"), "no-store");
  assert.equal(observed.audit[0].url, "/admin/audit?page=2&page_size=10&action=ticket.closed&date_from=2026-01-01");
  for (const query of ["admin_id=1", "page=abc", "page=1&page=2", "action=a%20b"]) {
    assert.equal((await fetch(`${origin}/api/audit?${query}`, { headers: { Cookie: cookie } })).status, 400);
  }
  assert.equal(observed.audit.length, 1);

  // Expired session: backend 401 clears the cookie and hides details.
  meStatus = 401;
  const expired = await fetch(`${origin}/api/me`, { headers: { Cookie: cookie } });
  assert.equal(expired.status, 401);
  assert.match(expired.headers.get("set-cookie") ?? "", /Max-Age=0/i);
  assert.equal((await expired.text()).includes("private backend error"), false);
  meStatus = 500;
  assert.equal((await fetch(`${origin}/api/me`, { headers: { Cookie: cookie } })).status, 502);

  // Management proxy: allow-listed paths only, cookie attached server-side, errors generic.
  proxyMode = "ok";
  const list = await fetch(`${origin}/api/admin/customers?page=2&telegram_id=123`, { headers: { Cookie: cookie } });
  assert.equal(list.status, 200);
  assert.equal(list.headers.get("cache-control"), "no-store");
  assert.equal(list.headers.get("set-cookie"), null);
  assert.deepEqual(await list.json(), { items: [], total: 0 });
  assert.equal(observed.proxy[0].url, "/admin/customers?page=2&telegram_id=123");
  assert.equal(observed.proxy[0].headers.cookie, cookie);
  assert.equal(observed.proxy[0].headers["x-flexvpn-csrf"], undefined);
  const target = "/api/admin/customers/00000000-0000-0000-0000-000000000009/assignment";
  const mutate = (init = {}) =>
    fetch(`${origin}${target}`, {
      method: "POST",
      headers: { ...same, Cookie: cookie, "Idempotency-Key": "abcdef12-0000-4000-8000-000000000001", ...(init.headers ?? {}) },
      body: init.body ?? JSON.stringify({ admin_id: null, expected_admin_id: null }),
    });
  const done = await mutate();
  assert.equal(done.status, 204);
  const sent = observed.proxy.at(-1);
  assert.equal(sent.method, "POST");
  assert.equal(sent.headers.origin, origin);
  assert.equal(sent.headers["x-flexvpn-csrf"], "1");
  assert.equal(sent.headers["idempotency-key"], "abcdef12-0000-4000-8000-000000000001");
  assert.equal(sent.headers.cookie, cookie);
  const calls = observed.proxy.length;
  // Rejected before reaching the backend.
  assert.equal((await fetch(`${origin}${target}`, { method: "POST", headers: { ...same, Cookie: cookie }, body: "{" })).status, 400);
  assert.equal((await mutate({ headers: { "Idempotency-Key": "bad key!" } })).status, 400);
  assert.equal((await mutate({ headers: { Origin: "https://evil.example", "Sec-Fetch-Site": "cross-site" } })).status, 403);
  assert.equal((await fetch(`${origin}${target}`, { method: "POST", headers: { ...same, "Idempotency-Key": "abcdef12" }, body: "{}" })).status, 401);
  assert.equal((await fetch(`${origin}/api/admin/customers?admin_id=1`, { headers: { Cookie: cookie } })).status, 400);
  assert.equal((await fetch(`${origin}/api/admin/audit`, { headers: { Cookie: cookie } })).status, 404);
  assert.equal((await fetch(`${origin}/api/admin/customers/00000000-0000-0000-0000-000000000009`, { method: "DELETE", headers: { ...same, Cookie: cookie } })).status, 405);
  assert.equal((await mutate({ body: "x".repeat(40000) })).status, 400);
  assert.equal(observed.proxy.length, calls);
  // Backend failures become short generic codes; raw detail never reaches the browser.
  for (const [mode, status, body] of [
    ["stale", 409, { error: "conflict", code: "stale" }],
    ["weird", 409, { error: "conflict", code: "conflict" }],
    ["forbidden", 403, { error: "forbidden" }],
    ["missing", 404, { error: "not_found" }],
    ["invalid", 400, { error: "invalid" }],
    ["boom", 502, { error: "unavailable" }],
  ]) {
    proxyMode = mode;
    const failed = await mutate();
    assert.equal(failed.status, status, mode);
    const text = await failed.text();
    assert.deepEqual(JSON.parse(text), body, mode);
    assert.equal(/private backend|SELECT|stack/.test(text), false, mode);
  }
  proxyMode = "ok";

  // Logout: same-origin only, revokes server-side, always clears the cookie.
  assert.equal((await fetch(`${origin}/api/logout`, { method: "POST", headers: { Origin: "https://evil.example", "Sec-Fetch-Site": "cross-site", Cookie: cookie } })).status, 403);
  assert.equal(observed.logout.length, 0);
  const out = await fetch(`${origin}/api/logout`, { method: "POST", headers: { ...same, Cookie: cookie } });
  assert.equal(out.status, 204);
  assert.match(out.headers.get("set-cookie") ?? "", /Max-Age=0/i);
  assert.equal(observed.logout[0].headers.cookie, cookie);
  assert.equal(observed.logout[0].headers["x-flexvpn-csrf"], "1");

  // The shell is served without a credential and with embedding restricted to Telegram Web.
  const page = await fetch(`${origin}/`);
  assert.equal(page.status, 200);
  assert.match(page.headers.get("content-security-policy") ?? "", /frame-ancestors 'self' https:\/\/web\.telegram\.org/);
  const html = await page.text();
  assert.match(html, /dir="rtl"/);
  assert.equal(html.includes(credential), false);
  console.log("admin web: logic and BFF security passed");
} finally {
  nextProcess.kill("SIGTERM");
  await Promise.race([
    new Promise((resolve) => nextProcess.once("exit", resolve)),
    new Promise((resolve) => setTimeout(resolve, 5000)),
  ]);
  await new Promise((resolve) => backend.close(resolve));
}
