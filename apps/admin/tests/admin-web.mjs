import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import http from "node:http";

import { AUDIT_ACTIONS, actionLabel, actorLabel, auditQuery } from "../lib/audit.ts";
import { ADMIN_ROUTES, canAccess, routeFor, visibleRoutes } from "../lib/routes.ts";
import { bootstrapSession } from "../lib/session.ts";

// --- Route registry and permission-aware navigation (presentation only).
assert.deepEqual(visibleRoutes([]).map((r) => r.path), ["/", "/profile"]);
assert.deepEqual(visibleRoutes(["audit.read"]).map((r) => r.path), ["/", "/audit", "/profile"]);
assert.equal(canAccess(routeFor("/audit"), ["users.read"]), false);
assert.equal(new Set(ADMIN_ROUTES.map((r) => r.path)).size, ADMIN_ROUTES.length);
assert.equal(routeFor("/unknown"), undefined);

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

// --- BFF boundary against a fake backend.
const credential = `fvas_${"s".repeat(43)}`;
const cookieName = "__Host-flexvpn_admin_session";
const observed = { auth: [], me: [], audit: [], logout: [] };
let meStatus = 200;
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
