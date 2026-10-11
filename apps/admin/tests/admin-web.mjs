import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import http from "node:http";

import { AUDIT_ACTIONS, actionLabel, actorLabel, auditQuery } from "../lib/audit.ts";
import { buildVersion } from "../lib/catalog.ts";
import { customerQuery, EMPTY_CUSTOMER_FILTERS } from "../lib/customers.ts";
import { isStale, label, SERVICE_STATES } from "../lib/format.ts";
import { bpsToPercent, durationToSeconds, exactTomanToRials, formatBytes, formatTomanExact, gbToBytes, percentToBps, tomanToRials, wholeToman } from "../lib/money.ts";
import { buildDecision, buildDiscount, buildPaymentPolicy, buildRefundPolicy, buildWalletAdjustment, pageQuery } from "../lib/finance.ts";
import { errorMessage, permissionLabel, PERMISSION_LABELS } from "../lib/permissions.ts";
import { isAllowedAdminCall, isUuid, safeCode, safeQuery } from "../lib/proxy.ts";
import { ADMIN_ROUTES, canAccess, isActive, mobileTabs, parentPath, routeFor, visibleRoutes, workspaceFor, workspaces } from "../lib/routes.ts";
import { classify, foldText, hitHref, localEntries, normalizeQuery, rankLocal, searchPath, shouldQueryServer } from "../lib/spotlight.ts";
import { keyboardInset, raisesKeyboard, versionAtLeast } from "../lib/platform.ts";
import { actionItems, ago, countLabel, outboxStatus, PROVIDER_LABELS, providerStatus, PULSE_LABELS, readinessStatus, SIGNALS, smsStatus, snapshotStale, urgency } from "../lib/operations.ts";
import { bootTheme, contrast, parseMode, resolveTheme, THEME_BACKGROUND, THEME_BOOT_SCRIPT, THEME_STORAGE_KEY } from "../lib/theme.ts";
import { FULFILLMENT_FILTER } from "../lib/finance.ts";
import { readFileSync } from "node:fs";
import { serviceQuery } from "../lib/services.ts";
import { bootstrapSession, sharedBootstrap } from "../lib/session.ts";
import { buildTerms } from "../lib/test-offers.ts";
import { buildResellerPrice, rialToTomanInput, savingPercent } from "../lib/resellers.ts";

// --- Route registry and permission-aware navigation (presentation only).
assert.deepEqual(visibleRoutes([]).map((r) => r.path), ["/", "/profile"]);
assert.deepEqual(visibleRoutes(["audit.read"]).map((r) => r.path), ["/", "/audit", "/profile"]);
// Pulse needs an overview permission, matching the fail-closed backend adapter.
assert.equal(canAccess(routeFor("/pulse"), ["catalog.read"]), false);
assert.equal(canAccess(routeFor("/pulse"), ["sms.read"]), true);
assert.equal(canAccess(routeFor("/audit"), ["users.read"]), false);
assert.equal(new Set(ADMIN_ROUTES.map((r) => r.path)).size, ADMIN_ROUTES.length);
assert.equal(routeFor("/unknown"), undefined);

// --- Nested pages map to their section and parent list.
assert.equal(routeFor("/customers/00000000-0000-0000-0000-000000000001")?.path, "/customers");
assert.equal(routeFor("/services/new")?.path, "/services");
assert.equal(routeFor("/catalog/products/x")?.path, "/catalog");
assert.equal(isActive(routeFor("/services"), "/services/new"), true);
assert.equal(isActive(routeFor("/customers"), "/services/new"), false);
assert.equal(parentPath("/services/new"), "/services");
assert.equal(parentPath("/services"), null);
assert.equal(parentPath("/finance/journal/x"), "/finance");
const everything = ADMIN_ROUTES.flatMap((route) => route.permissions);
assert.deepEqual(visibleRoutes(["users.read", "admins.read"]).map((r) => r.path), ["/", "/customers", "/admins", "/profile"]);
// Every section a role can see has a page; the registry has no dead links.
import { existsSync } from "node:fs";
for (const route of ADMIN_ROUTES) {
  const page = route.path === "/" ? "app/page.tsx" : `app${route.path}/page.tsx`;
  assert.equal(existsSync(new URL(`../${page}`, import.meta.url)), true, `missing page for ${route.path}`);
}

// --- Flex OS workspaces: only non-empty groups; support (TASK 2) has no page yet, so it is hidden.
assert.deepEqual(workspaces([]).map((w) => w.key), ["operations", "system"]);
assert.deepEqual(workspaces(everything).map((w) => w.key), ["operations", "customers", "commerce", "catalog", "system"]);
assert.equal(workspaces(everything).some((w) => w.key === "support"), false);
assert.deepEqual(workspaces(["users.read"]).find((w) => w.key === "customers").routes.map((r) => r.path), ["/customers"]);
assert.deepEqual(
  workspaces(["orders.read", "payment_review.read", "payments.manage", "sms.read", "wallet_admin.read", "refunds.read", "discounts.read", "referral.read", "resellers.read"])
    .find((w) => w.key === "commerce").routes.map((r) => r.path),
  ["/orders", "/payments", "/banks", "/sms", "/wallets", "/finance", "/refunds", "/promotions", "/referrals", "/resellers", "/finance-settings"],
);
assert.equal(workspaceFor("/payments/x")?.key, "commerce");
assert.equal(workspaceFor("/test-offers/x")?.key, "catalog");
// Every route belongs to a declared workspace.
for (const route of ADMIN_ROUTES) assert.ok(["operations", "customers", "commerce", "support", "catalog", "system"].includes(route.group), route.path);
// Mobile bar: خانه always; کارتابل only with a readable queue (search/«بیشتر» are buttons).
assert.deepEqual(mobileTabs([]).map((r) => r.path), ["/"]);
assert.deepEqual(mobileTabs(["admins.read"]).map((r) => r.path), ["/"]);
assert.deepEqual(mobileTabs(["refunds.read"]).map((r) => r.path), ["/", "/workboard"]);
assert.equal(canAccess(routeFor("/workboard"), ["users.read"]), false);
// orders.read and payment_review.read are independent (owner decision P1).
assert.equal(canAccess(routeFor("/orders"), ["payment_review.read"]), false);
assert.equal(canAccess(routeFor("/orders/x"), ["orders.read"]), true);
assert.equal(canAccess(routeFor("/payments"), ["orders.read"]), false);
assert.equal(canAccess(routeFor("/resellers"), ["pricing.manage", "catalog.manage"]), false);
assert.equal(canAccess(routeFor("/resellers"), ["resellers.read"]), true);
assert.equal(routeFor("/payments/00000000-0000-0000-0000-000000000001")?.path, "/payments");
assert.equal(routeFor("/finance/journal/x")?.path, "/finance");
assert.equal(routeFor("/finance-settings")?.path, "/finance-settings");
assert.equal(canAccess(routeFor("/finance-settings"), ["referral.read"]), true);
assert.equal(canAccess(routeFor("/banks"), ["sms.read"]), false);
assert.equal(visibleRoutes(["users.read"]).some((r) => r.path === "/wallets"), false);
// A denied (OWN-only or missing) permission hides the section: presentation only.
assert.equal(canAccess(routeFor("/roles"), ["admins.read"]), false);
assert.equal(canAccess(routeFor("/catalog"), ["pricing.read"]), true);

// --- Spotlight: classification, normalization, permission-filtered local index, safe paths.
assert.equal(normalizeQuery("  ۱۲۳٤  "), "1234");
assert.equal(normalizeQuery("كيف"), "کیف");
assert.equal(classify(""), "empty");
assert.equal(classify("   "), "empty");
assert.equal(classify("00000000-0000-0000-0000-00000000000A"), "uuid");
assert.equal(classify("۷۰۰۰۰۰۱"), "telegram_id");
assert.equal(classify("9223372036854775807"), "telegram_id");
assert.equal(classify("9223372036854775808"), "text");
assert.equal(classify("0"), "text");
assert.equal(classify("@Flex_buyer"), "username");
assert.equal(classify("ab"), "text");
assert.equal(classify("پلن طلایی"), "text");
assert.equal(shouldQueryServer("پ", ["catalog.read"]), false);
assert.equal(shouldQueryServer("پلن", ["catalog.read"]), true);
assert.equal(shouldQueryServer("پلن", ["users.read"]), false);
assert.equal(shouldQueryServer("12345", ["audit.read"]), false);
assert.equal(shouldQueryServer("12345", ["orders.read"]), true);
assert.equal(searchPath("پلن طلایی"), `/api/admin/search?q=${encodeURIComponent("پلن طلایی")}`);
assert.equal(searchPath("<script>"), null);
assert.equal(searchPath("a%27"), null);
assert.equal(foldText("مي\u200cخواهم"), "میخواهم");
{
  const none = localEntries([]);
  assert.deepEqual(none.filter((e) => e.kind !== "page"), []);
  assert.ok(!none.some((e) => e.href === "/payments"));
  const reviewer = localEntries(["payment_review.read"]);
  assert.ok(reviewer.some((e) => e.kind === "action" && e.href === "/payments"));
  assert.ok(!reviewer.some((e) => e.href === "/services/new"));
  const manager = localEntries(["subscriptions.manage"]);
  assert.equal(rankLocal(manager, "سرویس دستی")[0].href, "/services/new");
  assert.equal(rankLocal(localEntries(everything), "نماینده")[0].href, "/resellers");
  assert.equal(rankLocal(localEntries(everything), "حساب")[0].href, "/profile");
  assert.deepEqual(rankLocal(localEntries(everything), ""), []);
  assert.ok(rankLocal(localEntries(everything), "ت").length <= 8);
  // Every local destination is a registered route (no dead entries).
  for (const entry of localEntries(everything)) assert.ok(routeFor(entry.href.split("?")[0]), entry.href);
}
assert.equal(hitHref({ kind: "payment_review", id: "x", title: null, subtitle: null, status: null }), "/payments/x");
assert.equal(hitHref({ kind: "product", id: "p", title: "a", subtitle: null, status: null }), "/catalog/products/p");
assert.equal(hitHref({ kind: "category", id: "c", title: "a", subtitle: null, status: null }), "/catalog");

// --- Platform helpers: Telegram version gate and keyboard inset (toolbar noise ignored).
assert.equal(versionAtLeast("8.0", "6.1"), true);
assert.equal(versionAtLeast("6.10", "6.2"), true);
assert.equal(versionAtLeast("6.1", "6.2"), false);
assert.equal(versionAtLeast(undefined, "6.1"), false);
assert.equal(versionAtLeast("7.7", "7.7"), true);
assert.equal(keyboardInset(800, 500, 0), 300);
assert.equal(keyboardInset(800, 740, 0), 0);
assert.equal(keyboardInset(800, 450, 50), 300);
assert.equal(keyboardInset(Number.NaN, 400, 0), 0);
assert.equal(raisesKeyboard({ tagName: "INPUT", type: "text" }), true);
assert.equal(raisesKeyboard({ tagName: "INPUT", type: "checkbox" }), false);
assert.equal(raisesKeyboard({ tagName: "TEXTAREA" }), true);
assert.equal(raisesKeyboard({ tagName: "BUTTON" }), false);
assert.equal(raisesKeyboard(null), false);

// --- Mission Control / Pulse: truthful urgency and status derivation.
{
  const now = Date.parse("2026-10-10T12:00:00Z");
  const old = new Date(now - 3 * 3600_000).toISOString();
  const fresh = new Date(now - 60_000).toISOString();
  assert.equal(urgency({ key: "payment_reviews_pending", count: 0, capped: false, oldest_at: null }, now), "clear");
  assert.equal(urgency({ key: "payment_reviews_pending", count: 2, capped: false, oldest_at: fresh }, now), "attention");
  assert.equal(urgency({ key: "payment_reviews_pending", count: 2, capped: false, oldest_at: old }, now), "urgent");
  assert.equal(countLabel({ count: 100, capped: true }), "۱۰۰+");
  const items = actionItems({
    observed_at: fresh, readiness: null, sms_devices: null, providers: null, outbox: null,
    signals: [
      { key: "sms_unprocessed", count: 0, capped: false, oldest_at: null },
      { key: "mystery_future_signal", count: 9, capped: false, oldest_at: null },
      { key: "payment_reviews_pending", count: 1, capped: false, oldest_at: old },
    ],
  }, now);
  assert.deepEqual(items.map((i) => [i.key, i.urgency]), [["payment_reviews_pending", "urgent"], ["sms_unprocessed", "clear"]]);
  assert.deepEqual(actionItems(null), []);
  assert.equal(readinessStatus(true), "healthy");
  assert.equal(readinessStatus(false), "error");
  assert.equal(readinessStatus(undefined), "unavailable");
  assert.equal(smsStatus(null), "unavailable");
  assert.equal(smsStatus({ total: 0, health: {}, last_heartbeat_at: null }), "unavailable");
  assert.equal(smsStatus({ total: 2, health: { ONLINE: 1, OFFLINE: 1 }, last_heartbeat_at: fresh }), "error");
  assert.equal(smsStatus({ total: 1, health: { ONLINE: 1 }, last_heartbeat_at: fresh }), "healthy");
  assert.equal(providerStatus({ enabled_connections: 1, latest_group_verified_at: fresh }, now), "healthy");
  assert.equal(providerStatus({ enabled_connections: 1, latest_group_verified_at: new Date(now - 2 * 86400_000).toISOString() }, now), "stale");
  assert.equal(providerStatus({ enabled_connections: 0, latest_group_verified_at: null }, now), "warning");
  assert.equal(providerStatus(null, now), "unavailable");
  const zero = { key: "x", count: 0, capped: false, oldest_at: null };
  assert.equal(outboxStatus({ pending: zero, failed: { ...zero, count: 1 } }, now), "error");
  assert.equal(outboxStatus({ pending: { ...zero, count: 3, oldest_at: old }, failed: zero }, now), "warning");
  assert.equal(outboxStatus({ pending: zero, failed: zero }, now), "healthy");
  assert.equal(outboxStatus(null, now), "unavailable");
  assert.equal(snapshotStale(null, now), true);
  assert.equal(snapshotStale(now - 30_000, now), false);
  assert.equal(snapshotStale(now - 5 * 60_000, now), true);
  assert.equal(ago(fresh, now), "۱ دقیقه پیش");
  assert.equal(ago(null, now), "—");
}

// --- Graphite theme: default Light, explicit modes win, System follows Telegram then the OS.
assert.equal(parseMode(null), "light");
assert.equal(parseMode("garbage"), "light");
assert.equal(parseMode("dark"), "dark");
assert.equal(parseMode("system"), "system");
assert.equal(resolveTheme("light", { telegram: "dark", prefersDark: true }), "light");
assert.equal(resolveTheme("dark", { telegram: "light", prefersDark: false }), "dark");
assert.equal(resolveTheme("system", { telegram: "dark", prefersDark: false }), "dark");
assert.equal(resolveTheme("system", { telegram: "light", prefersDark: true }), "light");
assert.equal(resolveTheme("system", { telegram: null, prefersDark: true }), "dark");
assert.equal(resolveTheme("system", { telegram: null, prefersDark: false }), "light");
assert.ok(THEME_BOOT_SCRIPT.includes(JSON.stringify(THEME_STORAGE_KEY)));
{
  // The boot script runs before paint with only browser globals.
  const run = ({ stored, hash = "", prefersDark = false, telegram, storageThrows = false }) => {
    const dataset = {};
    globalThis.window = {
      localStorage: { getItem: (key) => { if (storageThrows) throw new Error("blocked"); return key === THEME_STORAGE_KEY ? stored ?? null : null; } },
      location: { hash },
      matchMedia: () => ({ matches: prefersDark }),
      Telegram: telegram ? { WebApp: telegram } : undefined,
    };
    globalThis.document = { documentElement: { dataset } };
    bootTheme(THEME_STORAGE_KEY);
    delete globalThis.window;
    delete globalThis.document;
    return `${dataset.themeMode}:${dataset.theme}`;
  };
  assert.equal(run({}), "light:light");
  assert.equal(run({ prefersDark: true }), "light:light");
  assert.equal(run({ storageThrows: true, prefersDark: true }), "light:light");
  assert.equal(run({ stored: "dark" }), "dark:dark");
  assert.equal(run({ stored: "system", prefersDark: true }), "system:dark");
  assert.equal(run({ stored: "system", prefersDark: false }), "system:light");
  const params = (bg) => `#tgWebAppData=x&tgWebAppThemeParams=${encodeURIComponent(JSON.stringify({ bg_color: bg }))}&tgWebAppVersion=8.0`;
  assert.equal(run({ stored: "system", hash: params("#17212b"), prefersDark: false }), "system:dark");
  assert.equal(run({ stored: "system", hash: params("#ffffff"), prefersDark: true }), "system:light");
  assert.equal(run({ stored: "system", hash: "#tgWebAppThemeParams=%7Bbroken", prefersDark: true }), "system:dark");
  assert.equal(run({ stored: "system", telegram: { initData: "x", colorScheme: "dark" } }), "system:dark");
  // The WebApp object outside Telegram (no initData) never overrides the OS.
  assert.equal(run({ stored: "system", telegram: { initData: "", colorScheme: "light" }, prefersDark: true }), "system:dark");
  assert.equal(run({ stored: "light", hash: params("#000000") }), "light:light");
}
{
  // WCAG contrast of the real CSS tokens (both themes): body text 4.5:1, filled buttons 4.5:1.
  const css = readFileSync(new URL("../app/globals.css", import.meta.url), "utf8");
  const block = (selector) => {
    const start = css.indexOf(`${selector} {`);
    assert.ok(start >= 0, selector);
    return css.slice(start, css.indexOf("\n}", start));
  };
  const tokens = (text) => Object.fromEntries([...text.matchAll(/--([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})/g)].map((m) => [m[1], m[2]]));
  const light = tokens(block(":root"));
  const dark = { ...light, ...tokens(block(':root[data-theme="dark"]')) };
  assert.equal(light.bg.toLowerCase(), THEME_BACKGROUND.light.toLowerCase());
  assert.equal(dark.bg.toLowerCase(), THEME_BACKGROUND.dark.toLowerCase());
  const pairs = [
    ["ink", "bg"], ["ink", "card"], ["ink", "surface"], ["ink", "input-bg"], ["muted", "card"], ["muted", "bg"],
    ["muted", "surface"], ["muted", "soft-2"], ["muted", "pearl"], ["primary", "card"], ["primary", "bg"], ["link", "card"], ["link", "bg"], ["link", "soft-2"], ["on-brand", "brand"],
    ["on-brand", "brand-hover"], ["on-danger", "danger"], ["good", "good-bg"], ["warn", "warn-bg"], ["bad", "bad-bg"],
    ["info", "info-bg"], ["on-toast", "toast-bg"], ["on-toast", "toast-good"], ["on-toast", "toast-bad"], ["primary", "soft-2"],
  ];
  for (const [name, palette] of [["light", light], ["dark", dark]]) {
    for (const [fg, bg] of pairs) {
      const ratio = contrast(palette[fg], palette[bg]);
      assert.ok(ratio !== null && ratio >= 4.5, `${name}: --${fg} on --${bg} = ${ratio?.toFixed(2)}`);
    }
    // Icons and focus outlines are non-text UI: 3:1.
    for (const bg of ["card", "bg", "soft-2"]) assert.ok(contrast(palette.accent, palette[bg]) >= 3, `${name}: accent on ${bg}`);
  }
}

// --- Fulfillment filter matches the backend Literal; Mission Control links to exact queues.
assert.deepEqual(Object.keys(FULFILLMENT_FILTER).sort(), ["delayed", "delivered", "manual_review", "pending"]);
assert.equal(SIGNALS.fulfillment_manual_review.href, "/orders?fulfillment=manual_review");
assert.equal(SIGNALS.fulfillment_delayed.href, "/orders?fulfillment=delayed");
assert.equal(safeQuery(new URLSearchParams("fulfillment=delayed&page=1")), "fulfillment=delayed&page=1");
// Recent group verification is a recorded check: never labelled as healthy/live.
for (const text of Object.values(PROVIDER_LABELS)) assert.doesNotMatch(text, /سالم|زنده/);
assert.match(PULSE_LABELS.healthy, /زمان مشاهده/);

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
assert.equal(permissionLabel("subscriptions.manual_free"), "ساخت رایگان سرویس از ربات تلگرام");
for (const code of ["orders.read", "resellers.read", "resellers.manage"]) assert.notEqual(permissionLabel(code), code);
assert.match(errorMessage("reseller_price_above_list"), /قیمت نماینده/);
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
  ["GET", "resellers"], ["GET", "resellers/resolve"], ["GET", "resellers/preview"], ["GET", "reseller-prices"],
  ["GET", `reseller-prices/${uuid}`], ["POST", `resellers/${uuid}`], ["POST", `reseller-prices/${uuid}`],
]) assert.equal(isAllowedAdminCall(method, path), true, `${method} ${path}`);
for (const [method, path] of [
  ["POST", "resellers"], ["POST", "resellers/resolve"], ["POST", "reseller-prices"], ["GET", "resellers/not-a-uuid/x"],
  ["POST", `reseller-prices/${uuid}/history`], ["PUT", `resellers/${uuid}`], ["DELETE", `reseller-prices/${uuid}`],
]) assert.equal(isAllowedAdminCall(method, path), false, `${method} ${path}`);
for (const [method, path] of [
  ["DELETE", `customers/${uuid}`], ["GET", "session/current"], ["POST", "auth/telegram"],
  ["GET", `payments/sms/${uuid}/raw`], ["POST", "providers/connections"], ["GET", `customers/${uuid}/../audit`],
  ["GET", "customers/not-a-uuid"], ["POST", "customer-controls/broadcasts"], ["GET", "audit"],
  ["GET", `payments/reviews/${uuid}/receipts/${uuid}`], ["POST", "customer-controls/channels"],
  ["POST", `wallets/${uuid}`], ["GET", "refunds/not-a-uuid"], ["POST", `payments/reviews/${uuid}`],
  ["PUT", "payments/policy"], ["GET", "customer-controls/notification-templates"],
  ["POST", `providers/mappings/${uuid}/enabled`], ["GET", "customers/"],
]) assert.equal(isAllowedAdminCall(method, path), false, `${method} ${path}`);
assert.equal(safeQuery(new URLSearchParams("page=2&telegram_id=123")), "page=2&telegram_id=123");
for (const bad of ["admin_id=1", "page=1&page=2", "username=a%20b", "page=%3Cx%3E"]) assert.equal(safeQuery(new URLSearchParams(bad)), null, bad);
// Flex OS adapters: read-only, GET only; Spotlight `q` accepts Persian text but nothing else.
assert.equal(isAllowedAdminCall("GET", "operations/overview"), true);
assert.equal(isAllowedAdminCall("GET", "search"), true);
for (const method of ["POST", "PUT", "DELETE"]) {
  assert.equal(isAllowedAdminCall(method, "operations/overview"), false);
  assert.equal(isAllowedAdminCall(method, "search"), false);
}
assert.equal(isAllowedAdminCall("GET", "operations/overview/x"), false);
assert.equal(safeQuery(new URLSearchParams({ q: "پلن طلایی" })), new URLSearchParams({ q: "پلن طلایی" }).toString());
assert.equal(safeQuery(new URLSearchParams({ q: "@flex_buyer" })), "q=%40flex_buyer");
for (const bad of ["<script>", "a'b", "a;b", "x".repeat(65), "", "a/b", "a%b"]) assert.equal(safeQuery(new URLSearchParams({ q: bad })), null, bad);
assert.equal(safeQuery(new URLSearchParams("q=a&q=b")), null);
assert.equal(safeCode("stale"), "stale");
assert.equal(safeCode("SELECT * FROM users"), "conflict");
assert.equal(safeCode({ x: 1 }), "conflict");

// --- Phase 5-B2A: finance allow-list, exact money, payload builders.
for (const [method, path] of [
  ["GET", "orders"], ["GET", `orders/${uuid}`], ["GET", "payments/reviews"], ["GET", `payments/reviews/${uuid}`],
  ["POST", `payments/reviews/${uuid}/decision`], ["GET", "payments/banks"], ["POST", `payments/banks/${uuid}/parser`],
  ["POST", "payments/destinations"], ["POST", `payments/destinations/${uuid}/state`], ["GET", "payments/policy"],
  ["POST", "payments/sms-policy"], ["GET", "payments/parsers"], ["POST", `payments/devices/${uuid}`],
  ["POST", "payments/mappings"], ["GET", "wallets"], ["GET", "wallets/resolve"], ["GET", `wallets/${uuid}`],
  ["POST", "customer-controls/wallet-adjustments"], ["GET", `finance/journal/${uuid}`], ["GET", "discount-codes"],
  ["POST", "customer-controls/discounts"], ["POST", "customer-controls/referral-rate"], ["GET", "referrals/commissions"],
  ["GET", "refunds"], ["GET", "refunds/policy"], ["POST", `refunds/${uuid}/review`], ["POST", `refunds/${uuid}/payout-paid`],
  ["POST", `refunds/${uuid}/claimed-card`],
]) assert.equal(isAllowedAdminCall(method, path), true, `${method} ${path}`);
assert.equal(safeQuery(new URLSearchParams("state=pending&search=abc_1&outcome=SETTLED")), "state=pending&search=abc_1&outcome=SETTLED");
assert.equal(isUuid(uuid), true);
for (const bad of ["../x", `${uuid}/x`, "", "1"]) assert.equal(isUuid(bad), false, bad);
assert.equal(formatTomanExact(1_234_565), "۱۲۳٬۴۵۶٫۵ تومان");
assert.equal(formatTomanExact(100), "۱۰ تومان");
assert.equal(exactTomanToRials("12345.6"), 123_456);
assert.equal(exactTomanToRials("۱۲۳۴۵٫۶"), 123_456);
for (const bad of ["", "0", "1.23", "-1", "1e3"]) assert.equal(exactTomanToRials(bad), null, bad);
assert.equal(wholeToman("12,345"), 12_345);
assert.equal(wholeToman("1.5"), null);
assert.equal(percentToBps("7.5"), 750);
assert.equal(percentToBps("100"), 10_000);
assert.equal(percentToBps("100.01"), null);
assert.equal(percentToBps("1.234"), null);
assert.equal(bpsToPercent(750), "7.5");
assert.equal(bpsToPercent(1234), "12.34");
assert.equal(bpsToPercent(500), "5");
{
  const base = { note: "بررسی شد", amount: "", smsEventId: "", bankReference: "", overrideReason: "" };
  // A: order acceptance requires the exact verified rial amount, typed by the admin.
  assert.deepEqual(buildDecision({ ...base, action: "ACCEPT", amount: "12345.6" }, 123_456), {
    ok: true, payload: { action: "ACCEPT", note: "بررسی شد", actual_amount_rial: 123_456 },
  });
  assert.equal(buildDecision({ ...base, action: "ACCEPT", amount: "12345" }, 123_456).ok, false);
  // B: cash credit sends whole tomans only; the backend multiplies by 10 exactly once.
  assert.deepEqual(buildDecision({ ...base, action: "CASH_CREDIT", amount: "50,000" }, 1).payload, {
    action: "CASH_CREDIT", note: "بررسی شد", actual_amount_toman: 50_000,
  });
  assert.equal(buildDecision({ ...base, action: "CASH_CREDIT", amount: "10.5" }, 1).ok, false);
  assert.equal(buildDecision({ ...base, action: "CASH_CREDIT", amount: "" }, 1).ok, false);
  // C: rejection carries no amount even if one was typed.
  assert.deepEqual(buildDecision({ ...base, action: "REJECT", amount: "999" }, 1).payload, { action: "REJECT", note: "بررسی شد" });
  assert.equal(buildDecision({ ...base, action: "REJECT", note: "  " }, 1).ok, false);
  assert.equal(buildDecision({ ...base, action: "ACCEPT", amount: "1", smsEventId: "x" }, 10).ok, false);
}
{
  const policy = buildPaymentPolicy({ windowMinutes: "15", smsGraceMinutes: "0", lateWindowMinutes: "60", initialUplift: "0", step: "5", maxUplift: "15", receiptMb: "8", types: ["application/pdf", "evil/type"] });
  assert.deepEqual(policy.payload, {
    window_seconds: 900, sms_grace_seconds: 0, late_window_seconds: 3600, initial_uplift_toman: 0, step_toman: 5,
    max_uplift_toman: 15, receipt_max_bytes: 8_000_000, receipt_content_types: ["application/pdf"],
  });
  assert.equal(buildPaymentPolicy({ windowMinutes: "15", smsGraceMinutes: "0", lateWindowMinutes: "60", initialUplift: "20", step: "5", maxUplift: "15", receiptMb: "8", types: ["image/png"] }).ok, false);
  assert.equal(buildPaymentPolicy({ windowMinutes: "15", smsGraceMinutes: "0", lateWindowMinutes: "60", initialUplift: "0", step: "0", maxUplift: "15", receiptMb: "8", types: ["image/png"] }).ok, false);
  // Approved refund defaults: 24 h and 200 MB decimal.
  assert.deepEqual(buildRefundPolicy({ enabled: false, hours: "24", trafficMb: "200", text: "" }).payload, {
    enabled: false, time_seconds: 86_400, traffic_bytes: 200_000_000, policy_text: "",
  });
  const discount = buildDiscount({ code: "spring_1", kind: "percentage", value: "12.5", productIds: [], orderKind: "both", newUserOnly: true, startsAt: "", endsAt: "", maxTotal: "", maxPerUser: "1", enabled: true });
  assert.equal(discount.payload.code, "SPRING_1");
  assert.equal(discount.payload.value, 1250);
  assert.equal(discount.payload.max_uses_per_user, 1);
  assert.equal(buildDiscount({ code: "X", kind: "fixed", value: "5000", productIds: [], orderKind: "both", newUserOnly: false, startsAt: "", endsAt: "", maxTotal: "", maxPerUser: "", enabled: true }).payload.value, 50_000);
  assert.equal(buildDiscount({ code: "X", kind: "percentage", value: "0", productIds: [], orderKind: "both", newUserOnly: false, startsAt: "", endsAt: "", maxTotal: "", maxPerUser: "", enabled: true }).ok, false);
  assert.equal(buildDiscount({ code: "X", kind: "fixed", value: "1", productIds: [], orderKind: "both", newUserOnly: false, startsAt: "2026-02-01T00:00", endsAt: "2026-01-01T00:00", maxTotal: "", maxPerUser: "", enabled: true }).ok, false);
  const wallet = (form) => buildWalletAdjustment(uuid, { amount: "", reason: "دلیل", source: "manual", expiresAt: "", ...form });
  assert.deepEqual(wallet({ action: "cash_grant", amount: "1000" }).payload, { user_id: uuid, action: "cash_grant", reason: "دلیل", source: "manual", amount_rial: 10_000 });
  assert.equal("amount_rial" in wallet({ action: "zero_cash", amount: "1000" }).payload, false);
  assert.equal(wallet({ action: "promotional_grant", amount: "1", expiresAt: "2000-01-01T00:00" }).ok, false);
  assert.equal(wallet({ action: "cash_grant", amount: "1", reason: " " }).ok, false);
  assert.equal(pageQuery(2, { state: "pending", kind: "" }), "page=2&page_size=25&state=pending");
}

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
assert.equal(actionLabel("reseller.changed"), "وضعیت نماینده تغییر کرد");
assert.equal(actionLabel("reseller_price.set"), "قیمت نماینده ثبت شد");

// --- Reseller prices (owner decision R1): exact tomans → integer rials, never above list.
{
  const form = { versionId: "v", revision: 2, listPriceRial: 500_001, toman: "40000", clear: false };
  assert.deepEqual(buildResellerPrice(form), { ok: true, payload: { product_version_id: "v", expected_revision: 2, price_rial: 400_000 } });
  assert.equal(buildResellerPrice({ ...form, toman: "۵۰٬۰۰۰٫۱" }).payload.price_rial, 500_001);
  assert.equal(buildResellerPrice({ ...form, toman: "50000.2" }).ok, false);
  for (const bad of ["", "0", "-5", "1.25", "abc", "1e3"]) assert.equal(buildResellerPrice({ ...form, toman: bad }).ok, false, bad);
  assert.deepEqual(buildResellerPrice({ ...form, toman: "junk", clear: true }).payload, { product_version_id: "v", expected_revision: 2, price_rial: null });
  assert.equal(rialToTomanInput(500_001), "50000.1");
  assert.equal(rialToTomanInput(400_000), "40000");
  assert.equal(savingPercent(500_000, 400_000), "۲۰٪");
  assert.equal(savingPercent(300_000, 200_000), "۳۳٫۳۳٪");
  assert.equal(savingPercent(500_000, 500_000), "۰٪");
}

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
  } else if (request.url.startsWith("/admin/payments/reviews/")) {
    observed.proxy.push({ method: request.method, ...record });
    const kinds = {
      png: [200, { "content-type": "image/png" }, Buffer.from([0x89, 0x50, 0x4e, 0x47])],
      html: [200, { "content-type": "text/html" }, Buffer.from("<script>alert(1)</script>")],
      huge: [200, { "content-type": "application/pdf", "content-length": String(17 * 1024 * 1024) }, null],
      missing: [404, { "content-type": "application/json" }, Buffer.from('{"detail":"private"}')],
    };
    const [status, headers, payload] = kinds[proxyMode] ?? kinds.png;
    response.writeHead(status, { ...headers, "set-cookie": "leak=1" });
    if (payload === null) {
      response.write(Buffer.alloc(1024));
      response.destroy();
    } else response.end(payload);
  } else if (request.url === "/admin/session/logout") {
    observed.logout.push(record);
    response.writeHead(204).end();
  } else {
    response.writeHead(404).end();
  }
});
await new Promise((resolve) => backend.listen(0, "127.0.0.1", resolve));

// `next dev` writes AGENTS.md/CLAUDE.md into the app when it detects an AI coding agent from these
// variables; tests must never modify the working tree, so the child process does not inherit them.
const AGENT_ENV = /^(AI_AGENT|ANTIGRAVITY_AGENT|AUGMENT_AGENT|CLAUDECODE|CLAUDE_CODE.*|CODEX_.*|COPILOT_.*|CURSOR_.*|GEMINI_CLI|OPENCODE_CLIENT|REPL_ID)$/;
const childEnv = Object.fromEntries(Object.entries(process.env).filter(([name]) => !AGENT_ENV.test(name)));
const nextPort = 3103;
const nextProcess = spawn(
  process.execPath,
  ["../../node_modules/next/dist/bin/next", "dev", "--hostname", "127.0.0.1", "--port", String(nextPort)],
  {
    cwd: process.cwd(),
    env: {
      ...childEnv,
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

  // Private receipt relay: two UUIDs only, allow-listed types, bounded, never cached.
  {
    const review = "00000000-0000-0000-0000-00000000000a";
    const receipt = "00000000-0000-0000-0000-00000000000b";
    const get = (path, headers = { Cookie: cookie }) => fetch(`${origin}/api/receipts/${path}`, { headers });
    proxyMode = "png";
    const image = await get(`${review}/${receipt}`);
    assert.equal(image.status, 200);
    assert.equal(image.headers.get("content-type"), "image/png");
    assert.match(image.headers.get("cache-control") ?? "", /no-store/);
    assert.equal(image.headers.get("x-content-type-options"), "nosniff");
    assert.match(image.headers.get("content-security-policy") ?? "", /sandbox/);
    assert.equal(image.headers.get("set-cookie"), null);
    assert.equal(Buffer.from(await image.arrayBuffer())[1], 0x50);
    assert.equal(observed.proxy.at(-1).url, `/admin/payments/reviews/${review}/receipts/${receipt}`);
    assert.equal(observed.proxy.at(-1).headers.cookie, cookie);
    const calls = observed.proxy.length;
    for (const path of [`${review}/..%2F..%2Faudit`, `x/${receipt}`, `${review}/${receipt}?file=/etc/passwd`]) {
      assert.equal((await get(path)).status, 404, path);
    }
    assert.equal((await get(`${review}/${receipt}`, {})).status, 401);
    assert.equal(observed.proxy.length, calls);
    proxyMode = "html";
    assert.equal((await get(`${review}/${receipt}`)).status, 502);
    proxyMode = "huge";
    // Oversized (or truncated) evidence is refused, never partially relayed.
    assert.equal([502, 503].includes((await get(`${review}/${receipt}`)).status), true);
    proxyMode = "missing";
    const missing = await get(`${review}/${receipt}`);
    assert.equal(missing.status, 404);
    assert.equal((await missing.text()).includes("private"), false);
    proxyMode = "ok";
  }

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
