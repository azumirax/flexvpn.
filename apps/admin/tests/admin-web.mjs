import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import http from "node:http";

import { AUDIT_ACTIONS, actionLabel, actorLabel, auditQuery } from "../lib/audit.ts";
import { buildVersion } from "../lib/catalog.ts";
import { customerQuery, EMPTY_CUSTOMER_FILTERS, telegramIdValue } from "../lib/customers.ts";
import { isStale, label, latinDigits, ratio, SERVICE_STATES } from "../lib/format.ts";
import { bpsToPercent, bytesToGb, durationToSeconds, exactTomanToRials, formatBytes, formatTomanExact, gbToBytes, percentToBps, tomanToRials, unitLabel, wholeToman } from "../lib/money.ts";
import { buildDecision, buildDiscount, buildPaymentPolicy, buildRefundPolicy, buildWalletAdjustment, GRANT_REASON, pageQuery } from "../lib/finance.ts";
import { clearGrants, errorMessage, grantableScope, permissionLabel, PERMISSION_LABELS, selectAllGrants, selectedCount } from "../lib/permissions.ts";
import { isAllowedAdminCall, isUuid, machineCode, safeCode, safeQuery } from "../lib/proxy.ts";
import { ADMIN_ROUTES, backStep, canAccess, canOpen, canOpenSection, isActive, mobileTabs, parentPath, routeFor, visibleRoutes, workspaceFor, workspaces } from "../lib/routes.ts";
import { classify, foldText, hitHref, localEntries, normalizeQuery, rankLocal, searchPath, shouldQueryServer } from "../lib/spotlight.ts";
import { keyboardInset, raisesKeyboard, versionAtLeast } from "../lib/platform.ts";
import { actionItems, ago, countLabel, outboxStatus, PROVIDER_LABELS, providerStatus, PULSE_LABELS, readinessStatus, SIGNALS, smsStatus, snapshotStale, urgency } from "../lib/operations.ts";
import { bootTheme, contrast, parseMode, resolveTheme, THEME_BACKGROUND, THEME_BOOT_SCRIPT, THEME_STORAGE_KEY } from "../lib/theme.ts";
import { cardNumber, FULFILLMENT_FILTER } from "../lib/finance.ts";
import { archiveQuery, BLOCKER_TEXT, COUNT_LABELS, countLines, EFFECT_LABELS, effectLines, matchesArchiveFilter, reasonProblem } from "../lib/removal.ts";
import { readFileSync } from "node:fs";
import { serviceQuery } from "../lib/services.ts";
import { giftFiltersFrom, giftsPath, giftTone } from "../lib/gifts.ts";
import { buildRetention, minutesText, retentionForm } from "../lib/chat-retention.ts";
import { bootstrapSession, sharedBootstrap } from "../lib/session.ts";
import { buildTerms } from "../lib/test-offers.ts";
import { archivePhrase, capabilityLabel, compatibilityHeadline, connectionPayload, connectionProblem, connectionState, cutoverLines, groupsSnapshot, readStatus, SECRET_SLOT_REFS, slotRef, subscriptionBaseProblem, writeStatus } from "../lib/providers.ts";
import { buildResellerPrice, rialToTomanInput, savingPercent } from "../lib/resellers.ts";
import { bonusPreview, buildCheckout, buildWallet, walletForm } from "../lib/wallet.ts";
import {
  attachmentUrl, EMPTY_FILTERS, eventText, mergeMessages, normalizeTicketSearch, QUEUE_KEYS, queueCount, replyProblem,
  sniffAttachment, SUPPORT_ERRORS, supportUrgency, ticketsPath, timeline,
} from "../lib/support.ts";
import {
  AUDIENCES, broadcastPhase, broadcastProblem, buildTemplateSave, codePoints, durationLabel, groupRows, insertAt,
  normalizeSupport, parseTemplate, reasonLabel, renderPreview, resolvedShare, segments, sortedThresholds, splitSeconds,
  STUDIO_ERRORS, supportProblems, TEMPLATE_INFO, templateProblem, templateRows, thresholdProblem, VARIABLE_INFO,
} from "../lib/communications.ts";

// --- Issue #93: the project's internal name never appears in the Admin (any spelling).
const names = await import("../lib/internal-name.ts");
{
  const brand = await import("../lib/brand.ts");
  const { vectors } = JSON.parse(readFileSync(new URL("../../../backend/tests/internal_name_vectors.json", import.meta.url), "utf8"));
  assert.ok(vectors.length > 60);
  for (const vector of vectors) {
    assert.equal(names.containsInternalName(vector.text), vector.word, vector.text);
    assert.equal(names.containsInternalName(vector.text, true), vector.strict, vector.text);
  }
  assert.equal(names.showableBrand(" Azumi  VPN "), "Azumi VPN");
  for (const bad of ["Flex" + "VPN", "Flex" + "VPN Pro", "\u0641\u0644\u06a9\u0633", "Flexi", "", "  ", null, 42]) {
    assert.equal(names.showableBrand(bad), null, String(bad));
  }
  const form = { name: "Azumi", latinWordmark: "", description: "", shortDescription: "" };
  assert.equal(brand.brandProblem(form), null);
  for (const field of ["name", "description", "shortDescription"]) {
    assert.equal(brand.brandProblem({ ...form, [field]: "Flex" + " vpn" }), brand.INTERNAL_NAME_PROBLEM, field);
  }
  assert.equal(brand.brandProblem({ ...form, latinWordmark: "FLEX OS" }), brand.INTERNAL_NAME_PROBLEM);
  assert.equal(names.containsInternalName(brand.INTERNAL_NAME_PROBLEM, true), false);
  // Screenshot 1 regression: the Brand page help said «مثلاً «Flex»» and its dialog named the
  // project; no line of the page (help, hints, previews, dialogs) may name it again.
  const page = readFileSync(new URL("../components/pages/branding.tsx", import.meta.url), "utf8");
  const code = page.split("\n").filter((line) => !/^\s*(\/\/|\*|\/\*)/.test(line)).join("\n");
  assert.equal(names.containsInternalName(code, true), false);
  assert.match(page, /internal_name_saved/);
  // The console shell and page title fall back to neutral wording, never a default brand.
  const shell = readFileSync(new URL("../components/shell.tsx", import.meta.url), "utf8");
  assert.match(shell, /showableBrand\(profile\.brand\) \?\? NEUTRAL_BRAND/);
  const server = readFileSync(new URL("../lib/brand-server.ts", import.meta.url), "utf8");
  assert.match(server, /return name \? `\$\{name\} · مدیریت` : "مدیریت";/);
}

// --- Phase 6 wallet settings: tomans/percents ↔ rials/bps, explicit values, no stacking.
{
  const off = walletForm({
    topup_enabled: false, topup_min_rial: null, topup_max_rial: null, topup_presets_rial: [], bonus_enabled: false,
    bonus_tiers: [], bonus_expiry_days: null,
  });
  assert.deepEqual(buildWallet(off), { ok: true, payload: {
    topup_enabled: false, topup_min_rial: null, topup_max_rial: null, topup_presets_rial: [], bonus_enabled: false,
    bonus_tiers: [], bonus_expiry_days: null,
  } });
  assert.equal(buildWallet({ ...off, topupEnabled: true }).ok, false);
  assert.equal(buildWallet({ ...off, bonusEnabled: true, tiers: [{ minToman: "100000", percent: "5", capToman: "" }] }).ok, false);
  const enabled = buildWallet({
    ...off, topupEnabled: true, topupMin: "۱۰٬۰۰۰", topupMax: "5000000", presets: "100000، 500000",
    bonusEnabled: true, tiers: [{ minToman: "100000", percent: "5", capToman: "" }, { minToman: "1000000", percent: "10", capToman: "80000" }],
    bonusExpiryDays: "30",
  });
  assert.equal(enabled.ok, true);
  assert.deepEqual(enabled.payload.topup_presets_rial, [1_000_000, 5_000_000]);
  assert.deepEqual(enabled.payload.bonus_tiers[1], { min_amount_rial: 10_000_000, rate_bps: 1000, max_bonus_rial: 800_000 });
  assert.equal(bonusPreview(enabled.payload, 999_990), 0);
  assert.equal(bonusPreview(enabled.payload, 2_000_000), 100_000);
  assert.equal(bonusPreview(enabled.payload, 50_000_000), 800_000);
  assert.equal(buildWallet({ ...off, topupEnabled: true, topupMin: "100", topupMax: "50", presets: "" }).ok, false);
  assert.deepEqual(buildCheckout("2"), { ok: true, payload: { acknowledgement_success_threshold: 2 } });
  assert.deepEqual(buildCheckout("0").ok, true);
  assert.equal(buildCheckout("1001").ok, false);
  assert.equal(isAllowedAdminCall("POST", "customer-controls/wallet"), true);
  assert.equal(isAllowedAdminCall("GET", "customer-controls/configuration/wallet"), true);
  assert.equal(isAllowedAdminCall("POST", "wallet-transfers/00000000-0000-0000-0000-000000000000/reverse"), true);
  assert.equal(isAllowedAdminCall("GET", "wallet-transfers/x/reverse"), false);
  // Issue #101: the live X-UI inbound list (read) and a product's sale destination (write).
  const uuid = "00000000-0000-0000-0000-000000000000";
  assert.equal(isAllowedAdminCall("GET", `providers/connections/${uuid}/inbounds`), true);
  assert.equal(isAllowedAdminCall("POST", `providers/connections/${uuid}/inbounds`), false);
  assert.equal(isAllowedAdminCall("POST", `catalog/products/${uuid}/destination`), true);
  // Issue #110: subscription base addresses are written only through their own route.
  assert.equal(isAllowedAdminCall("POST", `providers/connections/${uuid}/subscription-bases`), true);
  assert.equal(isAllowedAdminCall("GET", `providers/connections/${uuid}/subscription-bases`), false);
  for (const ok of ["https://sub.example.test:2096/sub/", "http://sub.example.test/sub", "https://sub.example.test/"]) assert.equal(subscriptionBaseProblem(ok), null, ok);
  for (const bad of ["", "sub.example.test/sub/", "ftp://sub.example.test/sub/", "https://u:p@sub.example.test/sub/", "https://sub.example.test/sub/?a=1", "https://sub.example.test/sub/#x", "https://sub.example.test/%73ub/", "https://sub.example.test/a/../b/", "https://sub.example.test/a b/"]) assert.notEqual(subscriptionBaseProblem(bad), null, bad);
  assert.equal(isAllowedAdminCall("GET", `catalog/products/${uuid}/destination`), false);
  assert.equal(permissionLabel("wallet_settings.manage"), "تنظیمات شارژ و پاداش کیف پول");
}

// --- Route registry and permission-aware navigation (presentation only).
assert.deepEqual(visibleRoutes([]).map((r) => r.path), ["/", "/profile"]);
// audit.read also opens the reports workspace (audit export report).
assert.deepEqual(visibleRoutes(["audit.read"]).map((r) => r.path), ["/reports", "/", "/audit", "/profile"]);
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

// --- Flex OS workspaces: only non-empty groups; «پشتیبانی و ارتباطات» appears with its pages (B2B).
assert.deepEqual(workspaces([]).map((w) => w.key), ["operations", "system"]);
assert.deepEqual(workspaces(everything).map((w) => w.key), ["business", "operations", "customers", "commerce", "support", "catalog", "settings", "system"]);
assert.deepEqual(workspaces(everything).find((w) => w.key === "support").routes.map((r) => r.path), ["/support", "/broadcasts", "/notifications", "/support-settings"]);
assert.deepEqual(workspaces(["support_tickets.read"]).find((w) => w.key === "support").routes.map((r) => r.path), ["/support"]);
assert.deepEqual(workspaces(["broadcasts.manage"]).find((w) => w.key === "support").routes.map((r) => r.path), ["/broadcasts"]);
assert.equal(workspaces(["users.read"]).some((w) => w.key === "support"), false);
assert.equal(canAccess(routeFor("/support/00000000-0000-0000-0000-000000000001"), ["support_tickets.read"]), true);
assert.equal(canAccess(routeFor("/support/x"), ["support_tickets.manage"]), false);
assert.equal(canAccess(routeFor("/notifications/test_ready"), ["notification_settings.read"]), true);
assert.equal(canAccess(routeFor("/notifications"), ["notification_settings.manage"]), false);
assert.equal(canAccess(routeFor("/support-settings"), ["support_tickets.manage"]), false);
assert.equal(canAccess(routeFor("/broadcasts/x"), ["support.manage"]), false);
assert.equal(parentPath("/support/x"), "/support");
assert.equal(parentPath("/broadcasts/x"), "/broadcasts");

// --- P4 audit: Telegram IDs beyond 2^53 would round to another ID; they are refused instead.
assert.equal(telegramIdValue("100000001"), 100000001);
assert.equal(telegramIdValue("9007199254740991"), 9007199254740991);
for (const bad of ["9007199254740993", "123456789012345678", "0123", "", "12a"]) assert.equal(telegramIdValue(bad), null, bad);

// --- P4 U06: one Back rule. Open layers and earlier Admin entries go back through history; a
// page opened directly is replaced by its parent (never pushed, so Back cannot loop); a
// top-level page opened directly has nowhere to go inside the Admin.
assert.deepEqual(backStep(1, 0, "/banks"), { kind: "history" });
assert.deepEqual(backStep(0, 3, "/customers/x"), { kind: "history" });
assert.deepEqual(backStep(0, 0, "/customers/x"), { kind: "replace", href: "/customers" });
assert.deepEqual(backStep(0, 0, "/broadcasts/x", "/broadcasts?tab=history"), { kind: "replace", href: "/broadcasts?tab=history" });
assert.deepEqual(backStep(0, 0, "/finance/journal/x"), { kind: "replace", href: "/finance" });
assert.deepEqual(backStep(0, 0, "/orders"), { kind: "replace", href: "/" });
assert.deepEqual(backStep(0, 0, "/"), { kind: "none" });
// Create pages need the manage permission even on a deep link; detail pages keep the section's.
assert.equal(canOpen("/admins/new", ["admins.read"]), false);
assert.equal(canOpen("/admins/new", ["admins.read", "admins.manage"]), true);
assert.equal(canOpen("/roles/new", ["roles.read"]), false);
assert.equal(canOpen("/services/new", ["subscriptions.read"]), false);
assert.equal(canOpen("/services/x", ["subscriptions.read"]), true);
assert.equal(canOpen("/orders", []), false);
assert.equal(canOpen("/profile", []), true);
// Every nested page has a parent, and the parent needs exactly the permissions of the nested page
// (no Back target a restricted admin could not open).
for (const nested of ["/admins/x", "/admins/new", "/broadcasts/x", "/catalog/products/x", "/customers/x", "/finance/journal/x", "/inventory/x", "/notifications/x", "/orders/x", "/payments/x", "/refunds/x", "/roles/x", "/roles/new", "/services/x", "/services/new", "/sms/x", "/support/x", "/test-offers/x", "/wallets/x"]) {
  const parent = parentPath(nested);
  assert.ok(parent, nested);
  assert.deepEqual(routeFor(parent).permissions, routeFor(nested).permissions, nested);
}
assert.equal(canAccess(routeFor("/workboard"), ["support_tickets.read"]), true);
assert.deepEqual(workspaces(["users.read"]).find((w) => w.key === "customers").routes.map((r) => r.path), ["/customers"]);
assert.deepEqual(
  workspaces(["orders.read", "payment_review.read", "payments.manage", "sms.read", "wallet_admin.read", "refunds.read", "discounts.read", "referral.read", "resellers.read"])
    .find((w) => w.key === "commerce").routes.map((r) => r.path),
  ["/orders", "/payments", "/banks", "/sms", "/wallets", "/finance", "/refunds", "/promotions", "/referrals", "/resellers", "/finance-settings"],
);
// Merged pages are sections of their host: not in the menu, still guarded by their own permissions,
// and the host opens for anyone who may open one of its sections.
for (const route of ADMIN_ROUTES.filter((item) => item.host)) {
  assert.equal(visibleRoutes(everything).some((item) => item.path === route.path), false, route.path);
  const host = routeFor(route.host);
  for (const code of route.permissions) assert.ok(host.permissions.length === 0 || host.permissions.includes(code), `${route.path} ${code}`);
}
assert.equal(canOpenSection("/unmatched-credits", ["sms.read"]), true);
assert.equal(canOpenSection("/unmatched-credits", ["payment_review.read"]), false);
assert.equal(workspaceFor("/payments/x")?.key, "commerce");
assert.equal(workspaceFor("/test-offers/x")?.key, "catalog");
// Every route belongs to a declared workspace.
for (const route of ADMIN_ROUTES) assert.ok(["business", "operations", "customers", "commerce", "support", "catalog", "settings", "system"].includes(route.group), route.path);
// Mobile bar: خانه always; پرداخت‌ها with payment review (search/«بیشتر» are buttons).
assert.deepEqual(mobileTabs([]).map((r) => r.path), ["/"]);
assert.deepEqual(mobileTabs(["admins.read"]).map((r) => r.path), ["/"]);
assert.deepEqual(mobileTabs(["payment_review.read"]).map((r) => r.path), ["/", "/payments"]);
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
  assert.equal(countLabel({ count: 100, capped: true }), "100+");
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
  assert.equal(ago(fresh, now), "1 دقیقه پیش");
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
    ["info", "info-bg"], ["signal-ink", "card"], ["signal-ink", "bg"], ["on-slab", "slab"], ["slab-muted", "slab"], ["on-toast", "toast-bg"], ["on-toast", "toast-good"], ["on-toast", "toast-bad"], ["primary", "soft-2"],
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
// P5-U01: a new "gig" is one GiB, exactly what PasarGuard shows as 1 GB.
assert.equal(gbToBytes("1"), 1_073_741_824);
assert.equal(gbToBytes("5"), 5_368_709_120);
assert.equal(gbToBytes("30"), 32_212_254_720);
assert.equal(gbToBytes("۳۰"), 32_212_254_720);
assert.equal(gbToBytes("50"), 53_687_091_200);
assert.equal(gbToBytes("0.5"), 536_870_912);
assert.equal(gbToBytes("10.123"), 10_869_488_484);
assert.equal(gbToBytes("999999"), 999_999 * 1_073_741_824);
for (const bad of ["", "0", "1.2345", "-1", "1e3", "x", "1000000"]) assert.equal(gbToBytes(bad), null, bad);
assert.equal(bytesToGb(32_212_254_720), "30");
assert.equal(bytesToGb(536_870_912), "0.5");
assert.equal(bytesToGb(30_000_000_000), "");
assert.equal(formatBytes(32_212_254_720), "\u206630 GiB\u2069"); // bidi-isolated size
// A legacy decimal 30 GB entitlement is shown truthfully, never as 30.
assert.equal(formatBytes(30_000_000_000), "\u206627.94 GiB\u2069");
assert.equal(formatBytes(1_000_000_000), "\u20660.93 GiB\u2069");
assert.equal(formatBytes(52_428_800), "\u206650 MiB\u2069");
assert.equal(unitLabel(1_000_000_000), "GB اعشاری (قدیمی)");
assert.equal(unitLabel(1_073_741_824), "GiB");
assert.equal(durationToSeconds("2", "hour"), 7200);
assert.equal(durationToSeconds("30", "day"), 2_592_000);
assert.equal(durationToSeconds("0", "hour"), null);
assert.equal(formatBytes(null), "—");

// --- A2: kind-aware bank destinations (backend payment_config is authoritative).
{
  assert.deepEqual(cardNumber("0000-0000-0004-4321"), ["0000000000044321", null]);
  assert.deepEqual(cardNumber("۰۰۰۰ ۰۰۰۰ ۰۰۰۴ ۴۳۲۱"), ["0000000000044321", null]);
  assert.match(cardNumber("09121234567")[1] ?? "", /16 رقم/); // a mobile number
  assert.match(cardNumber("0000000000044322")[1] ?? "", /رقم کنترل/);
  assert.deepEqual(cardNumber("٠٠٠٠٠٠٠٠٠٠٠٤٤٣٢١"), ["0000000000044321", null]);
  assert.match(cardNumber("IR820540102680020817909002")[1] ?? "", /16 رقم/); // IBAN is not a card
  assert.match(cardNumber("0000000000044321a")[1] ?? "", /16 رقم/);
}

// --- Plan version payload: rials are derived once; hidden fair-use name never affects bytes.
{
  const built = buildVersion({ trafficGb: "300", durationDays: "30", priceToman: "250000", costPerGbToman: "1500", availability: "available", profileId: "p" });
  assert.deepEqual(built.payload, {
    traffic_bytes: 322_122_547_200, duration_days: 30, selling_price_rials: 2_500_000,
    cost_per_gb_rials: 15_000, availability: "available", profile_id: "p", activate_product: false,
  });
  assert.equal(buildVersion({ trafficGb: "1", durationDays: "30", priceToman: "1", costPerGbToman: "0", availability: "available", profileId: "" }).ok, false);
  const draft = buildVersion({ trafficGb: "1", durationDays: "30", priceToman: "1", costPerGbToman: "0", availability: "disabled", profileId: "ignored" });
  assert.equal(draft.ok && draft.payload.profile_id, null);
  assert.equal(buildVersion({ trafficGb: "1", durationDays: "30", priceToman: "1.5", costPerGbToman: "0", availability: "disabled", profileId: "" }).ok, false);
}
{
  // PasarGuard connection: the panel origin only; a dashboard or API path is refused like the backend does.
  const connection = (endpoint) => connectionProblem({ name: "PasarGuard", endpoint, enabled: true });
  for (const ok of ["https://panel.example.test", "https://panel.example.test/", "https://panel.example.test:8443", " https://panel.example.test:8443/ "]) assert.equal(connection(ok), null, ok);
  for (const bad of ["https://panel.example.test/dashboard/", "https://panel.example.test:8443/api", "https://panel.example.test/api/", "https://panel.example.test//", "https://panel.example.test/./", "https://panel.example.test\\api"]) assert.match(connection(bad) ?? "", /\/dashboard\/ یا \/api/, bad);
  assert.match(connection("http://panel.example.test") ?? "", /https/);
  const terms = buildTerms({ name: "تست ساعتی", description: "", trafficGb: "0.5", amount: "2", unit: "hour", profileId: "p" });
  assert.equal(terms.ok && terms.payload.duration_seconds, 7200);
  assert.equal(buildTerms({ name: " ", description: "", trafficGb: "1", amount: "1", unit: "day", profileId: "p" }).ok, false);
  // Issue #101: a product's own test may leave the profile empty (the product's destination).
  const productTest = buildTerms({ name: "تست آلمان", description: "", trafficGb: "1", amount: "1", unit: "day", profileId: "", productId: "x" });
  assert.equal(productTest.ok && productTest.payload.profile_id, null);
  assert.equal(buildTerms({ name: "تست", description: "", trafficGb: "1", amount: "1", unit: "day", profileId: "" }).ok, false);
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
assert.equal(permissionLabel("subscriptions.manual_free"), "ساخت سرویس رایگان از ربات تلگرام");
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
  ["GET", `payments/sms/${uuid}/raw`], ["GET", `customers/${uuid}/../audit`], ["POST", `providers/connections/${uuid}/groups`],
  ["POST", `providers/groups/${uuid}/details`], ["POST", "providers/mappings"], ["POST", `catalog/products/${uuid}/current`],
  ["GET", "customers/not-a-uuid"], ["GET", "customer-controls/broadcasts"], ["GET", "audit"],
  ["GET", `payments/reviews/${uuid}/receipts/${uuid}`], ["POST", "customer-controls/notifications"],
  ["POST", `wallets/${uuid}`], ["GET", "refunds/not-a-uuid"], ["POST", `payments/reviews/${uuid}`],
  ["PUT", "payments/policy"], ["POST", "customer-controls/notification-templates"],
  ["POST", `providers/mappings/${uuid}/enabled`], ["GET", "customers/"],
]) assert.equal(isAllowedAdminCall(method, path), false, `${method} ${path}`);
// P4 audit: PasarGuard connection setup, version selection, provider operations and auto-renew.
for (const [method, path] of [
  ["POST", "providers/connections"], ["POST", `providers/connections/${uuid}/details`], ["GET", "providers/operations"],
  ["POST", `catalog/products/${uuid}/selection`], ["GET", `auto-renew/${uuid}`], ["POST", `auto-renew/${uuid}/pause`],
  ["GET", "payments/mappings"], ["POST", `payments/mappings/${uuid}/state`],
  ["POST", `customer-controls/broadcasts/${uuid}/stop`],
  // Issue #41: unmatched bank credits, customer check, notes and verified CASH reconciliation.
  ["GET", "payments/unmatched-credits"], ["GET", "payments/unmatched-credits/customer"],
  ["POST", `payments/unmatched-credits/${uuid}/notes`], ["POST", `payments/unmatched-credits/${uuid}/reconcile`],
]) assert.equal(isAllowedAdminCall(method, path), true, `${method} ${path}`);
// Reconciliation is POST-only and ID-targeted; no list-level write or GET on the action exists.
for (const [method, path] of [
  ["POST", "payments/unmatched-credits"], ["GET", `payments/unmatched-credits/${uuid}/reconcile`],
  ["POST", "payments/unmatched-credits/not-a-uuid/reconcile"],
]) assert.equal(isAllowedAdminCall(method, path), false, `${method} ${path}`);
// Stage 5 (spec §6.3): new admin controls are ID-targeted POSTs; reads stay GET-only.
for (const [method, path] of [
  ["POST", `roles/${uuid}/archive`], ["POST", `roles/${uuid}/restore`],
  ["POST", `assets/${uuid}/restore`], ["POST", `assets/${uuid}/label`],
  ["GET", `providers/operations/${uuid}/history`], ["GET", `refunds/${uuid}/receipts`],
  ["GET", "gifts"], ["GET", `gifts/${uuid}`],
  ["POST", `payments/destinations/${uuid}/details`], ["POST", `payments/destinations/${uuid}/replace`],
  ["POST", `payments/mappings/${uuid}/copy`],
  ["GET", "customer-controls/chat-retention"], ["POST", "customer-controls/chat-retention"],
]) assert.equal(isAllowedAdminCall(method, path), true, `${method} ${path}`);
for (const [method, path] of [
  ["GET", `roles/${uuid}/archive`], ["POST", "roles/not-a-uuid/archive"], ["DELETE", `roles/${uuid}`],
  ["GET", `assets/${uuid}/restore`], ["POST", `gifts/${uuid}`], ["POST", "gifts"],
  ["GET", `refunds/${uuid}/receipts/${uuid}`], ["POST", `providers/operations/${uuid}/history`],
  ["GET", `payments/destinations/${uuid}/details`], ["POST", "payments/destinations/x/replace"],
  ["PUT", `payments/mappings/${uuid}/copy`],
]) assert.equal(isAllowedAdminCall(method, path), false, `${method} ${path}`);
assert.equal(safeQuery(new URLSearchParams("include_archived=true")), "include_archived=true");
assert.equal(
  safeQuery(new URLSearchParams(`purchaser_user_id=${uuid}&beneficiary_user_id=${uuid}&limit=50`)),
  `purchaser_user_id=${uuid}&beneficiary_user_id=${uuid}&limit=50`,
);
// Stage 5 G5: a grant reversal is an ID-targeted POST only.
assert.equal(isAllowedAdminCall("POST", `customer-controls/wallet-adjustments/${uuid}/reverse`), true);
assert.equal(isAllowedAdminCall("GET", `customer-controls/wallet-adjustments/${uuid}/reverse`), false);
assert.equal(isAllowedAdminCall("POST", "customer-controls/wallet-adjustments/x/reverse"), false);
assert.equal(
  safeQuery(new URLSearchParams(`status=open&amount_toman=4010&destination_id=${uuid}&date_from=2026-10-21T00:00:00.000Z`)),
  `status=open&amount_toman=4010&destination_id=${uuid}&date_from=2026-10-21T00%3A00%3A00.000Z`,
);
assert.equal(machineCode("auth_configuration"), "auth_configuration");
assert.equal(machineCode("Provider endpoint requires HTTPS"), null);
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

// --- Phase 5-B2B: support/communications allow-list (exact pairs; uploads use their own relay).
for (const [method, path] of [
  ["GET", "support/summary"], ["GET", "support/tickets"], ["GET", `support/tickets/${uuid}`], ["GET", `support/tickets/${uuid}/messages`],
  ["GET", "support/assignees"], ["POST", `support/tickets/${uuid}/reply`], ["POST", `support/tickets/${uuid}/assign`],
  ["POST", `support/tickets/${uuid}/priority`], ["POST", `support/tickets/${uuid}/close`], ["POST", `support/tickets/${uuid}/reopen`],
  ["GET", "broadcasts"], ["GET", "broadcasts/audiences"], ["GET", `broadcasts/${uuid}`], ["POST", "customer-controls/broadcasts"],
  ["GET", "customer-controls/notification-templates"], ["POST", "customer-controls/notification-templates/test_ready"],
  ["GET", "notification-settings"], ["POST", "notification-settings"], ["GET", "customer-controls/configuration/support"],
  ["POST", "customer-controls/support"], ["GET", "service-end-settings"], ["POST", "service-end-settings"],
]) assert.equal(isAllowedAdminCall(method, path), true, `${method} ${path}`);
for (const [method, path] of [
  ["GET", `support/tickets/${uuid}/messages/${uuid}/attachment`], ["POST", `support/tickets/${uuid}/attachment-reply`],
  ["POST", "support/tickets"], ["POST", `support/tickets/${uuid}`], ["GET", "support/tickets/1234"], ["POST", "broadcasts"],
  ["POST", `broadcasts/${uuid}`], ["GET", "broadcasts/abc"], ["POST", "customer-controls/notification-templates/Test-Ready"],
  ["POST", "customer-controls/notification-templates/../notifications"], ["POST", "customer-controls/notifications"],
  ["PUT", "notification-settings"], ["PUT", "customer-controls/channels"], ["PUT", "service-end-settings"],
]) assert.equal(isAllowedAdminCall(method, path), false, `${method} ${path}`);
for (const [method, path] of [["GET", "business/expenses"], ["POST", "business/expenses"]]) assert.equal(isAllowedAdminCall(method, path), true, `${method} ${path}`);
assert.equal(isAllowedAdminCall("POST", "business/expenses/123e4567-e89b-12d3-a456-426614174000/remove"), false);
for (const [method, path] of [["GET", "business/report-settings"], ["POST", "business/report-settings"]]) assert.equal(isAllowedAdminCall(method, path), true, `${method} ${path}`);
assert.equal(isAllowedAdminCall("PUT", "business/report-settings"), false);
// Phase 5-B3 helpers: chart geometry, comparisons, filters, export names and validation.
{
  const b3 = await import("../lib/b3.ts");
  // Pre-sale review: money cells are toman, so their header never says rial.
  assert.equal(b3.columnLabel({ key: "p", label: "قیمت پیش از تخفیف (ریال)", kind: "money", labels: {} }), "قیمت پیش از تخفیف (تومان)");
  assert.equal(b3.columnLabel({ key: "n", label: "تعداد (ریال)", kind: "int", labels: {} }), "تعداد (ریال)");
  assert.deepEqual(b3.bars([0, 50, 100], 120), [0, 60, 120]);
  assert.deepEqual(b3.bars([0, 0], 120), [0, 0]);
  const signed = b3.signedBars([30, -10, 0], 120);
  assert.equal(signed.baseline, 90);
  assert.deepEqual(signed.bars, [{ y: 0, h: 90, negative: false }, { y: 90, h: 30, negative: true }, { y: 90, h: 0, negative: false }]);
  assert.equal(b3.cellText({ key: "d", label: "", kind: "date", labels: {} }, "2026-10-11"), new Date("2026-10-11T00:00:00Z").toLocaleDateString("fa-IR-u-nu-latn", { timeZone: "UTC" }));
  assert.equal(b3.change(0, 0), null);
  // Profit is compared only with complete cost information on both sides (spec §3.1/§3.2).
  assert.equal(b3.profitComplete({ missing_expenses: [], zero_cost_orders: 0 }), true);
  assert.equal(b3.profitComplete({ missing_expenses: [], zero_cost_orders: 1 }), false);
  assert.equal(b3.profitComplete({ missing_expenses: ["ip_rial"], zero_cost_orders: 0 }), false);
  assert.match(errorMessage("report_recipient_not_allowed"), /داشبورد کسب‌وکار/);
  // Monthly expenses (spec §3.1): empty = not entered, 0 = real zero, whole tomans only.
  const month = { month: "2026-11-22", label: "1405/09", panels_rial: 400_000_000, servers_rial: 0, traffic_rial: null, ip_rial: null, other_rial: null, per_gb_cost: false, total_rial: 400_000_000, missing: ["traffic_rial", "ip_rial", "other_rial"] };
  const form = b3.expenseForm(month);
  assert.deepEqual([form.panels_rial, form.servers_rial, form.traffic_rial, form.perGbCost], ["40000000", "0", "", false]);
  assert.deepEqual(b3.buildExpenses({ ...form, ip_rial: "۲۵,۰۰۰" }), { ok: true, payload: { per_gb_cost: false, panels_rial: 400_000_000, servers_rial: 0, traffic_rial: null, ip_rial: 250_000, other_rial: null } });
  assert.equal(b3.buildExpenses({ ...form, other_rial: "12.5" }).ok, false);
  assert.equal(b3.missingText(["ip_rial", "panels_rial"]), "هزینهٔ پنل‌ها، هزینهٔ IP");
  assert.match(errorMessage("expense_month_changed"), /ماه جدید/);
  // Comparisons: a cost rise is bad; around zero or a loss no misleading percentage.
  assert.deepEqual(b3.change(120, 100, { lowerIsBetter: true }), { text: "+20٪", tone: "bad" });
  assert.deepEqual(b3.change(-50, -100), { text: "بیشتر", tone: "good" });
  assert.deepEqual(b3.change(0, 100), { text: "−100٪", tone: "bad" });
  assert.deepEqual(b3.change(5, 0), { text: "بیشتر", tone: "good" });
  assert.deepEqual(b3.change(150, 100), { text: "+50٪", tone: "good" });
  assert.equal(b3.reportFilterProblem({ ...b3.EMPTY_REPORT_FILTERS, date_from: "2026-10-12", date_to: "2026-10-11" }) !== null, true);
  assert.equal(b3.reportQuery("sales", { ...b3.EMPTY_REPORT_FILTERS, kind: "renewal" }, 2), "/api/admin/reports/sales?page=2&page_size=25&kind=renewal");
  // Issue #93: downloads never carry the internal name, also from an older backend.
  assert.equal(b3.exportFilename('attachment; filename="report-sales-20261011-120000.xlsx"'), "report-sales-20261011-120000.xlsx");
  assert.equal(b3.exportFilename('attachment; filename="flexvpn-sales-20261011-120000.xlsx"'), "report-sales-20261011-120000.xlsx");
  assert.equal(b3.archiveLabel("flexvpn-backup-20261011T120000Z-0123abcd.zip"), "backup-20261011T120000Z-0123abcd.zip");
  assert.equal(b3.archiveLabel("backup-20261011T120000Z-0123abcd.zip"), "backup-20261011T120000Z-0123abcd.zip");
  assert.equal(b3.exportFilename('attachment; filename="../x.csv"'), null);
  assert.equal(b3.cellText({ key: "a", label: "", kind: "money", labels: {} }, 5_000_005), "500,000.5 تومان");
  assert.equal(b3.cellText({ key: "a", label: "", kind: "enum", labels: { paid: "پولی" } }, "paid"), "پولی");
  assert.equal(b3.contentProblem("{{emoji:gift}} سلام", 100, ["gift"]), null);
  assert.notEqual(b3.contentProblem("{{order.amount}}", 100, ["gift"]), null);
  assert.notEqual(b3.contentProblem("{{emoji:unknown}}", 100, ["gift"]), null);
  assert.equal(b3.sniffImage(new Uint8Array([0xff, 0xd8, 0xff, 0xe0])), "image/jpeg");
  assert.equal(b3.sniffImage(new TextEncoder().encode("<svg>")), null);
  assert.deepEqual(Object.keys(b3.backupPolicyProblems({ enabled: true, interval_hours: 0, retention_count: 61, receipt_images: 25, include_support_attachments: true, include_sms_raw: true, telegram_delivery: false })), ["interval_hours", "retention_count"]);
  const channel = { chat_id: -1001, title: "اخبار", join_url: "https://t.me/news", enabled: true, archived: false, display_order: 0 };
  assert.deepEqual(b3.channelProblems({ enabled: true, message: "عضو شوید", channels: [channel], cache_seconds: 60 }), []);
  assert.equal(b3.channelProblems({ enabled: true, message: "x", channels: [channel, { ...channel, chat_id: 5 }], cache_seconds: 60 }).length, 1);
  assert.equal(b3.activeChannels({ enabled: true, message: "x", channels: [{ ...channel, archived: true }], cache_seconds: 0 }), 0);
  const app = { name: "v2rayNG", download_url: "javascript:alert(1)", instructions: "", import_template: null };
  assert.equal(b3.guideProblems({ platforms: [{ platform: "android", recommended: app, alternatives: [], enabled: true, display_order: 0 }] }).length, 1);
  assert.equal(b3.backupOverdue({ policy: { enabled: true, interval_hours: 1 }, last_success_at: null }), true);
}
// Phase 5-B3: settings editors, BI/report reads, backup and content operations are allow-listed;
// binary exports/downloads/uploads use dedicated relays and never the generic JSON proxy.
for (const [method, path] of [
  ["GET", "customer-controls/configuration/channels"], ["GET", "customer-controls/configuration/guides"],
  ["POST", "customer-controls/channels"], ["POST", "customer-controls/guides"], ["GET", "auto-renew/settings"],
  ["POST", "service-validity/settings"], ["GET", "business/dashboard"], ["GET", "reports/sales"], ["GET", "backups"],
  ["POST", `backups/${uuid}/verify`], ["POST", "maintenance"], ["POST", "content/texts/store_intro"],
  ["POST", `payments/banks/${uuid}/icon`], ["POST", "bot-appearance/emoji/gift/reset"],
]) assert.equal(isAllowedAdminCall(method, path), true, `${method} ${path}`);
for (const [method, path] of [
  ["POST", "reports/sales/export"], ["GET", `backups/${uuid}/download`], ["POST", "assets"], ["GET", `assets/${uuid}/content`],
  ["GET", "reports/Sales"], ["GET", "reports/../backups"], ["POST", `backups/${uuid}/restore`], ["POST", "content/texts/../x"],
  ["POST", "bot-appearance/emoji/gift/custom"],
]) assert.equal(isAllowedAdminCall(method, path), false, `${method} ${path}`);
assert.equal(safeQuery(new URLSearchParams(`queue=waiting&category=payment&priority=high&before=${uuid}&search=1042`)), `queue=waiting&category=payment&priority=high&before=${uuid}&search=1042`);
assert.equal(safeQuery(new URLSearchParams("search=%231042")), null);
assert.equal(safeQuery(new URLSearchParams(`status=succeeded&subscription_id=${uuid}&limit=25&offset=25`)), `status=succeeded&subscription_id=${uuid}&limit=25&offset=25`);

// --- Support Inbox logic: exact search normalization, paging merge, timeline, validation.
{
  assert.equal(normalizeTicketSearch(" #۱۰۴۲ "), "1042");
  assert.equal(normalizeTicketSearch("@Flex_buyer"), "@Flex_buyer");
  assert.equal(normalizeTicketSearch("مشکل اتصال"), null);
  assert.equal(normalizeTicketSearch("   "), null);
  assert.equal(ticketsPath({ ...EMPTY_FILTERS, queue: "mine", page: 2, category: "payment", search: "#۱۰۴۲" }), "/api/admin/support/tickets?queue=mine&page=2&page_size=20&category=payment&search=1042");
  assert.equal(ticketsPath({ ...EMPTY_FILTERS, queue: "all", search: "متن آزاد" }, uuid), `/api/admin/support/tickets?queue=all&page=1&page_size=20&user_id=${uuid}`);
  assert.deepEqual(QUEUE_KEYS, ["waiting", "mine", "unassigned", "open", "closed"]);
  const m = (id, at, body = id) => ({ id, author: "customer", admin: null, body, attachment: null, created_at: at });
  const page2 = [m("a", "2026-10-01T10:00:00Z"), m("b", "2026-10-01T10:01:00Z")];
  const page1 = [m("c", "2026-10-01T10:02:00Z"), m("d", "2026-10-01T10:02:00Z")];
  // Pages, refreshes and replies arrive in any order; the thread stays complete and unique.
  const merged = mergeMessages(mergeMessages(page1, page2), [...page1, m("e", "2026-10-01T10:05:00Z")]);
  assert.deepEqual(merged.map((x) => x.id), ["a", "b", "c", "d", "e"]);
  const events = [
    { id: "e0", action: "created", actor_kind: "customer", actor: null, assignee: null, priority: null, created_at: "2026-10-01T09:59:59Z" },
    { id: "e1", action: "assigned", actor_kind: "admin", actor: { id: "x", label: "@agent" }, assignee: { id: "x", label: "@agent" }, priority: null, created_at: "2026-10-01T10:03:00Z" },
    { id: "e2", action: "admin_replied", actor_kind: "admin", actor: null, assignee: null, priority: null, created_at: "2026-10-01T10:04:00Z" },
  ];
  const rows = timeline(merged, events, true).filter((row) => row.kind !== "day").map((row) => row.key);
  assert.deepEqual(rows, ["e:e0", "m:a", "m:b", "m:c", "m:d", "e:e1", "m:e"]);
  // While older history is unloaded, older events are held back (never shown out of order).
  assert.deepEqual(timeline(page1, events, false).filter((row) => row.kind === "event").map((row) => row.key), ["e:e1"]);
  assert.equal(eventText(events[1]), "@agent تیکت را به @agent سپرد");
  assert.equal(eventText({ ...events[0], action: "priority_changed", actor_kind: "admin", actor: { id: "y", label: "@boss" }, priority: "high" }), "@boss اولویت را «فوری» کرد");
  assert.equal(replyProblem("  ", null), "متن پاسخ یا یک فایل لازم است.");
  assert.equal(replyProblem("", { size: 10 }), null);
  assert.match(replyProblem("", { size: 10 * 1024 * 1024 + 1 }), /10 مگابایت/);
  assert.match(replyProblem("x".repeat(4001), null), /حداکثر/);
  assert.equal(sniffAttachment(new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0])), "image/png");
  assert.equal(sniffAttachment(new Uint8Array([0xff, 0xd8, 0xff, 0xe0])), "image/jpeg");
  assert.equal(sniffAttachment(new TextEncoder().encode("RIFF0000WEBPVP8 ")), "image/webp");
  assert.equal(sniffAttachment(new TextEncoder().encode("%PDF-1.7")), "application/pdf");
  for (const bad of ["<svg onload=alert(1)>", "GIF89a", "<html>", "PK\u0003\u0004"]) assert.equal(sniffAttachment(new TextEncoder().encode(bad)), null, bad);
  assert.equal(attachmentUrl(uuid, uuid), `/api/support/attachments/${uuid}/${uuid}`);
  assert.equal(queueCount({ waiting: { count: 3 }, mine: { count: 1 }, unassigned: { count: 2 }, open: { count: 5 }, closed: 9 }, "closed"), 9);
  assert.equal(queueCount(null, "waiting"), null);
  assert.equal(supportUrgency({ count: 0, oldest_at: null }), "clear");
  assert.equal(supportUrgency({ count: 2, oldest_at: new Date(Date.now() - 5 * 60_000).toISOString() }), "attention");
  assert.equal(supportUrgency({ count: 2, oldest_at: new Date(Date.now() - 61 * 60_000).toISOString() }), "urgent");
  for (const code of Object.keys(SUPPORT_ERRORS)) assert.equal(safeCode(code), code, code);
}

// --- Broadcasts: validation, truthful phases and segments.
{
  assert.equal(broadcastProblem("   "), "متن پیام خالی است.");
  assert.equal(broadcastProblem("😀".repeat(4096)), null); // code points, as the backend counts
  assert.match(broadcastProblem("x".repeat(4097)), /حداکثر/);
  assert.equal(codePoints("😀a"), 2);
  assert.equal(broadcastPhase({ expanded: false, pending: 0 }), "preparing");
  assert.equal(broadcastPhase({ expanded: true, pending: 3 }), "sending");
  assert.equal(broadcastPhase({ expanded: true, pending: 0 }), "finished");
  // A stopped broadcast reads as stopped even while skipped recipients drain from the queue.
  assert.equal(broadcastPhase({ expanded: true, pending: 4, stopped_at: "2026-10-20T10:00:00Z" }), "stopped");
  const item = { queued: 10, sent: 5, failed: 1, uncertain: 1, skipped: 1, pending: 2 };
  assert.deepEqual(segments(item).map((s) => [s.key, s.value]), [["sent", 5], ["failed", 1], ["uncertain", 1], ["skipped", 1], ["pending", 2]]);
  assert.equal(resolvedShare(item), 0.8);
  assert.equal(resolvedShare({ queued: 0, pending: 0 }), null);
  assert.equal(reasonLabel("telegram.forbidden"), "کاربر ربات را مسدود کرده است");
  assert.equal(reasonLabel("telegram.zzz"), "سایر موارد");
  assert.deepEqual(Object.keys(AUDIENCES), ["all", "buyers"]);
}

// --- Notification Studio: parser mirrors Python str.format, allow-lists, preview, save payloads.
{
  const allowed = ["customer_name", "service"];
  assert.deepEqual(parseTemplate("a {service} {{x}}"), [{ kind: "text", value: "a " }, { kind: "var", name: "service" }, { kind: "text", value: " {x}" }]);
  for (const bad of ["{", "}", "{service", "{service!r}", "{service:>10}", "{}", "{a.b}", "{0}", "{x[0]}"]) assert.equal(parseTemplate(bad), null, bad);
  assert.equal(templateProblem("سلام {service}", allowed), null);
  assert.match(templateProblem("مبلغ {amount}", allowed), /amount/);
  assert.match(templateProblem("{service!r}", allowed), /آکولاد/);
  assert.equal(templateProblem("   ", allowed), "متن اعلان خالی است.");
  assert.match(templateProblem("x".repeat(1501), allowed), /حداکثر/);
  assert.equal(renderPreview("«{service}» برای {customer_name} {{ok}}", allowed), "«سرویس شخصی» برای @sample_customer {ok}");
  // Sample values are plain text; markup-looking text stays literal.
  assert.equal(renderPreview("<b>{service}</b>", allowed), "<b>سرویس شخصی</b>");
  assert.deepEqual(insertAt("ab", 1, 1, "{service}"), { text: "a{service}b", caret: 10 });
  const entry = { default: "پیش‌فرض {service}", variables: allowed, mandatory: false };
  assert.deepEqual(buildTemplateSave("r1", true, "پیش‌فرض {service}", entry), { expected_revision: "r1", enabled: true, text: null });
  assert.deepEqual(buildTemplateSave(null, false, "جدید", entry), { expected_revision: null, enabled: false, text: "جدید" });
  assert.equal(buildTemplateSave(null, false, "x", { ...entry, mandatory: true }).enabled, true);
  const catalog = {
    catalog: { payment_confirmed: { default: "p", variables: ["amount"], mandatory: true }, future_event: { default: "f", variables: [], mandatory: false }, test_ready: entry },
    overrides: { test_ready: { enabled: false, text: "سفارشی" } },
    revision: "r1",
    updated_at: null,
  };
  const rows = templateRows(catalog);
  assert.equal(rows.find((r) => r.key === "test_ready").effective, "سفارشی");
  assert.equal(rows.find((r) => r.key === "test_ready").enabled, false);
  assert.equal(rows.find((r) => r.key === "payment_confirmed").customized, false);
  // Every backend event renders, including unknown future keys (grouped under «سایر»).
  assert.deepEqual(groupRows(rows).map((g) => [g.group.key, g.rows.map((r) => r.key)]), [["payments", ["payment_confirmed"]], ["trials", ["test_ready"]], ["other", ["future_event"]]]);
  // Presentation labels cover the whole current backend catalog and every variable.
  const source = readFileSync(new URL("../../../backend/src/flexvpn/notification_templates.py", import.meta.url), "utf8");
  const keys = [...source.matchAll(/^    "([a-z_]+)": Template\(/gm)].map((match) => match[1]);
  assert.ok(keys.length >= 27, "backend catalog parsed");
  for (const key of keys) assert.ok(TEMPLATE_INFO[key], `missing label for ${key}`);
  for (const block of source.matchAll(/frozenset\(\{([^}]*)\}\)/g)) {
    for (const name of block[1].split(",").map((part) => part.trim().replace(/"/g, "")).filter(Boolean)) {
      assert.ok(VARIABLE_INFO[name], `missing variable label ${name}`);
    }
  }
  for (const code of Object.keys(STUDIO_ERRORS)) assert.equal(safeCode(code), code, code);
}

// --- Alert thresholds and support settings: exact units, backend bounds, URL safety.
{
  assert.deepEqual(splitSeconds(86400), { value: 1, unit: "day" });
  assert.deepEqual(splitSeconds(21600), { value: 6, unit: "hour" });
  assert.deepEqual(splitSeconds(90 * 60), { value: 90, unit: "minute" });
  assert.equal(splitSeconds(90), null);
  assert.equal(durationLabel(21600), "6 ساعت");
  const ok = { usage: [{ percentage: 80, enabled: true }, { percentage: 90, enabled: false }], time: [{ seconds: 86400, enabled: true }] };
  assert.equal(thresholdProblem(ok), null);
  assert.match(thresholdProblem({ ...ok, usage: [{ percentage: 100, enabled: true }] }), /99/);
  assert.match(thresholdProblem({ ...ok, usage: [{ percentage: 0, enabled: true }] }), /99/);
  assert.match(thresholdProblem({ ...ok, usage: [{ percentage: 80, enabled: true }, { percentage: 80, enabled: false }] }), /تکراری/);
  assert.match(thresholdProblem({ ...ok, time: Array.from({ length: 11 }, (_, i) => ({ seconds: 3600 * (i + 1), enabled: true })) }), /10/);
  assert.match(thresholdProblem({ ...ok, time: [{ seconds: 31_536_001, enabled: true }] }), /365/);
  assert.deepEqual(sortedThresholds({ usage: [{ percentage: 90, enabled: true }, { percentage: 80, enabled: true }], time: [{ seconds: 3600, enabled: true }, { seconds: 86400, enabled: true }] }), {
    usage: [{ percentage: 80, enabled: true }, { percentage: 90, enabled: true }],
    time: [{ seconds: 86400, enabled: true }, { seconds: 3600, enabled: true }],
  });
  assert.deepEqual(supportProblems({ label: "پشتیبانی", message: "", contact_url: "https://t.me/flex" }), {});
  assert.ok(supportProblems({ label: " ", message: "", contact_url: null }).label);
  for (const bad of ["javascript:alert(1)", "t.me/flex", "ftp://x.test", "data:text/html,x"]) assert.ok(supportProblems({ label: "x", message: "", contact_url: bad }).contact_url, bad);
  assert.ok(supportProblems({ label: "x", message: "m".repeat(4001), contact_url: null }).message);
  assert.deepEqual(normalizeSupport({ label: " پشتیبانی ", message: "متن  \n", contact_url: "  " }), { label: "پشتیبانی", message: "متن", contact_url: null });
}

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
assert.equal(formatTomanExact(1_234_565), "123,456.5 تومان");
assert.equal(formatTomanExact(100), "10 تومان");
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
  // D: an already-used receipt is set aside only explicitly, with a written reason.
  const receipt = "11111111-2222-4333-8444-555555555555";
  const excluded = { ...base, action: "ACCEPT", amount: "12345.6", excludedReceipts: [receipt] };
  assert.equal(buildDecision({ ...excluded, exclusionReason: "short" }, 123_456).ok, false);
  assert.deepEqual(buildDecision({ ...excluded, exclusionReason: "  Separate deposit on statement " }, 123_456).payload, {
    action: "ACCEPT", note: "بررسی شد", actual_amount_rial: 123_456,
    excluded_receipt_ids: [receipt], exclusion_reason: "Separate deposit on statement",
  });
  assert.equal(buildDecision({ ...excluded, excludedReceipts: ["x"], exclusionReason: "Separate deposit" }, 123_456).ok, false);
  assert.deepEqual(buildDecision({ ...excluded, action: "REJECT", exclusionReason: "Separate deposit" }, 1).payload, { action: "REJECT", note: "بررسی شد" });
}
{
  const policy = buildPaymentPolicy({ windowMinutes: "15", smsGraceMinutes: "0", lateWindowMinutes: "60", initialUplift: "0", step: "5", maxUplift: "15" });
  // Receipt limits are automatic (spec §4.5), not part of the form.
  assert.deepEqual(policy.payload, {
    window_seconds: 900, sms_grace_seconds: 0, late_window_seconds: 3600, initial_uplift_toman: 0, step_toman: 5, max_uplift_toman: 15,
  });
  assert.equal(buildPaymentPolicy({ windowMinutes: "15", smsGraceMinutes: "0", lateWindowMinutes: "60", initialUplift: "20", step: "5", maxUplift: "15" }).ok, false);
  assert.equal(buildPaymentPolicy({ windowMinutes: "15", smsGraceMinutes: "0", lateWindowMinutes: "60", initialUplift: "0", step: "0", maxUplift: "15" }).ok, false);
  // Owner ceiling: 1,500 toman is accepted, anything above is rejected (never clamped).
  const capped = { windowMinutes: "15", smsGraceMinutes: "15", lateWindowMinutes: "60", initialUplift: "1", step: "1", maxUplift: "1500" };
  assert.equal(buildPaymentPolicy(capped).payload.max_uplift_toman, 1500);
  for (const field of ["maxUplift", "initialUplift", "step"]) {
    const result = buildPaymentPolicy({ ...capped, [field]: "1501", ...(field === "initialUplift" ? { maxUplift: "1501" } : {}) });
    assert.equal(result.ok, false, field);
    assert.match(result.error, /1,500/);
  }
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
  // A grant without a reason records the fixed audited reason (spec §6.6); zeroing still needs one.
  assert.equal(wallet({ action: "cash_grant", amount: "1", reason: " " }).payload.reason, GRANT_REASON);
  assert.equal(wallet({ action: "zero_cash", reason: " " }).ok, false);
  assert.equal(pageQuery(2, { state: "pending", kind: "" }), "page=2&page_size=25&state=pending");
}

// --- Issue #78 (spec §6.4): delete/archive dialog wording, archive filter, BFF entries.
{
  const uuid = "00000000-0000-0000-0000-000000000000";
  for (const [method, path] of [
    ["GET", `payments/destinations/${uuid}/removal`], ["POST", `payments/destinations/${uuid}/remove`],
    ["POST", `payments/destinations/${uuid}/restore`], ["GET", `payments/devices/${uuid}/removal`],
    ["POST", `payments/devices/${uuid}/remove`], ["POST", `payments/devices/${uuid}/restore`],
    ["GET", `payments/banks/${uuid}/parser/removal`], ["POST", `payments/banks/${uuid}/parser/remove`],
    ["GET", `payments/mappings/${uuid}/removal`], ["POST", `payments/mappings/${uuid}/remove`],
    ["POST", `payments/destinations/${uuid}/details`], ["POST", `payments/destinations/${uuid}/replace`],
    ["POST", `payments/mappings/${uuid}/copy`],
  ]) assert.equal(isAllowedAdminCall(method, path), true, `${method} ${path}`);
  for (const [method, path] of [
    ["POST", `payments/destinations/${uuid}/removal`], ["GET", `payments/destinations/${uuid}/remove`],
    ["POST", "payments/destinations/x/remove"], ["POST", `payments/devices/${uuid}/restore/x`],
  ]) assert.equal(isAllowedAdminCall(method, path), false, `${method} ${path}`);
  assert.equal(safeQuery(new URLSearchParams("include_archived=true")), "include_archived=true");
  // Every count and effect the backend's R1–R5 plans return has Persian wording.
  for (const code of ["attempts", "sms_results", "accepted_payments", "reconciliations", "route_changes", "mappings_with_history", "mappings", "enabled_mappings", "history", "events", "incidents", "senders", "cards"]) {
    assert.ok(COUNT_LABELS[code], code);
  }
  for (const code of ["details_deleted", "mappings_deleted", "no_new_payments", "history_kept", "mappings_kept", "open_payments_keep_matching", "no_new_matches", "key_deleted", "webhook_refused", "mappings_disabled", "no_auto_approval", "senders_deleted", "mode_off", "senders_kept"]) {
    assert.ok(EFFECT_LABELS[code], code);
  }
  assert.ok(BLOCKER_TEXT.already_archived);
  const plan = { outcome: "archive", counts: { attempts: 2, mappings: 0 }, effects: ["no_new_payments"], blocker: null };
  assert.deepEqual(countLines(plan), ["2 تلاش پرداخت"]);
  assert.match(effectLines(plan)[0], /غیرفعال/);
  assert.equal(reasonProblem("  ", true), "دلیل را بنویسید.");
  assert.equal(reasonProblem("", false), null);
  assert.equal(reasonProblem("x".repeat(1001), false), "دلیل حداکثر 1000 نویسه است.");
  // «فعال | غیرفعال | بایگانی»: archived rows only behind the archive filter.
  const active = { archived: false, active: true };
  const off = { archived: false, active: false };
  const gone = { archived: true, active: false };
  assert.deepEqual(["current", "active", "inactive", "archived"].map((f) => [matchesArchiveFilter(f, active), matchesArchiveFilter(f, off), matchesArchiveFilter(f, gone)]), [
    [true, true, false], [true, false, false], [false, true, false], [false, false, true],
  ]);
  assert.equal(archiveQuery("archived"), "?include_archived=true");
  assert.equal(archiveQuery("current"), "");
  for (const code of [
    "destination_archived", "device_archived", "mapping_archived", "parser_shadow_required", "signing_key_reused",
    "removal_dependency", "already_archived", "not_archived", "destination_receiving", "same_number", "card_format",
    "card_checksum", "already_replaced", "destination_exists", "mapping_bank_mismatch", "details_unavailable",
    "move_required", "mapping_conflict", "destination_replaced",
  ]) assert.notEqual(errorMessage(code), errorMessage("zzz"), code);
  // PR 3 (R10, R11, G4): select all within authority; own scope where held only own.
  {
    const items = [{ code: "users.read", scopable: true }, { code: "users.manage", scopable: true }, { code: "audit.read", scopable: false }, { code: "admins.manage", scopable: false }];
    const scoped = { is_owner: false, permissions: ["users.read", "users.manage", "audit.read"], scopes: { "users.read": "global", "users.manage": "own", "audit.read": "global" } };
    assert.equal(grantableScope(scoped, items[0]), "global");
    assert.equal(grantableScope(scoped, items[1]), "own");
    assert.equal(grantableScope(scoped, items[3]), null);
    assert.equal(grantableScope({ is_owner: true, permissions: [] }, items[3]), "global");
    // Older backends without scopes: a held scopable code is granted narrowly (own).
    assert.equal(grantableScope({ is_owner: false, permissions: ["users.manage"] }, items[1]), "own");
    const all = selectAllGrants(scoped, items, {});
    assert.deepEqual(all, { "users.read": "global", "users.manage": "own", "audit.read": "global" });
    // A code already picked keeps its scope; clearing a group removes only that group.
    assert.deepEqual(selectAllGrants(scoped, items, { "users.read": "own" })["users.read"], "own");
    assert.deepEqual(clearGrants(items.slice(0, 2), all), { "audit.read": "global" });
    assert.equal(selectedCount(all, items), "3 مجوز از 4 انتخاب شده");
    for (const [method, path] of [["GET", `admins/${uuid}/removal`], ["POST", `admins/${uuid}/remove`], ["POST", `roles/${uuid}/archive`], ["POST", `roles/${uuid}/restore`]]) {
      assert.equal(isAllowedAdminCall(method, path), true, `${method} ${path}`);
    }
    assert.equal(safeQuery(new URLSearchParams("page=1&state=removed")), "page=1&state=removed");
    for (const code of ["roles", "customers", "open_tickets", "sessions"]) assert.ok(COUNT_LABELS[code], code);
    for (const code of ["access_revoked", "customers_released", "tickets_released"]) assert.ok(EFFECT_LABELS[code], code);
    for (const code of ["owner_protected", "self_change", "exceeds_authority"]) assert.ok(BLOCKER_TEXT[code], code);
    for (const code of ["admin_removed", "role_assigned", "role_archived"]) assert.notEqual(errorMessage(code), errorMessage("zzz"), code);
    for (const action of ["admin.removed", "admin.restored"]) {
      assert.ok(AUDIT_ACTIONS.includes(action), action);
      assert.notEqual(actionLabel(action), action, action);
    }
  }
  // PR 4 (R9): provider entries, codes, labels; keys never travel.
  for (const [method, path] of [
    ["GET", "providers/secret-slots"], ["GET", `providers/connections/${uuid}/cutover`],
    ["GET", `providers/connections/${uuid}/removal`], ["GET", `providers/connections/${uuid}/plan-copies`],
    ["GET", "providers/cutover-holds"], ["POST", `providers/connections/${uuid}/endpoint`],
    ["POST", `providers/connections/${uuid}/primary`], ["POST", `providers/connections/${uuid}/remove`],
    ["POST", `providers/connections/${uuid}/restore`], ["POST", "providers/plan-copies"],
    ["POST", `providers/cutover-holds/${uuid}/deliver`], ["POST", `providers/cutover-holds/${uuid}/release`],
  ]) assert.equal(isAllowedAdminCall(method, path), true, `${method} ${path}`);
  assert.equal(isAllowedAdminCall("POST", "providers/secret-slots"), false);
  assert.equal(isAllowedAdminCall("GET", `providers/connections/${uuid}/primary`), false);
  for (const code of [
    "panel_identity_unproven", "slot_origin_mismatch", "endpoint_change_requires_verification", "secret_slot_in_use",
    "secret_slot_unconfigured", "connection_not_primary", "connection_primary", "connection_unavailable", "connection_archived",
    "already_primary", "no_sellable_plan", "hold_decided", "order_not_paid", "customer_confirmation_required",
    "already_copied", "same_connection", "no_current_version", "legacy_renewal_closed",
  ]) assert.notEqual(errorMessage(code), errorMessage("zzz"), code);
  assert.match(errorMessage("legacy_renewal_closed"), /دیگر قابل تمدید نیست/);
  // Issue #83 (owner revision): compatibility entries, specific sanitized causes, no version gate,
  // per-capability write restriction, and the API check kept apart from the group sync.
  for (const [method, path] of [
    ["GET", "providers/compatibility"],
    ["POST", `providers/connections/${uuid}/compatibility/check`],
    ["POST", `providers/connections/${uuid}/compatibility/create/clear`],
  ]) {
    assert.equal(isAllowedAdminCall(method, path), true, `${method} ${path}`);
  }
  assert.equal(isAllowedAdminCall("POST", "providers/compatibility"), false);
  assert.equal(isAllowedAdminCall("GET", `providers/connections/${uuid}/compatibility/create/clear`), false);
  assert.equal(isAllowedAdminCall("POST", `providers/connections/${uuid}/compatibility/Create/clear`), false);
  for (const action of ["provider.compatibility_checked", "provider.capability_restriction_cleared"]) {
    assert.ok(AUDIT_ACTIONS.includes(action), action);
    assert.notEqual(actionLabel(action), action, action);
  }
  assert.equal(isAllowedAdminCall("GET", `providers/connections/${uuid}/compatibility/check`), false);
  for (const code of [
    "missing_scope", "schema_incompatible", "rate_limited", "panel_unreachable", "capability_restricted",
    "version_changed", "endpoint_not_found", "identity_mismatch", "unexpected_status", "capability_not_restricted",
    "compatibility_check_in_progress", "compatibility_check_too_soon", "provider_configuration_changed",
  ]) {
    assert.equal(machineCode(code), code, code);
    assert.notEqual(errorMessage(code), errorMessage("zzz"), code);
  }
  // The retired version gate has no message left that would tell an admin writes are blocked by version.
  for (const code of ["unknown_write_capability", "write_unverified"]) assert.equal(errorMessage(code), errorMessage("zzz"), code);
  assert.doesNotMatch(errorMessage("unsupported"), /نسخهٔ فعلی پنل پشتیبانی نمی‌شود/);
  for (const capability of ["system", "groups", "group", "account", "account_lookup", "create", "modify", "next_plan", "activate_next", "disable", "revoke_sub", "delete"]) {
    assert.notEqual(capabilityLabel(capability), capability, capability);
  }
  assert.equal(readStatus("compatible").tone, "good");
  assert.equal(readStatus("unavailable").tone, "warn");
  assert.equal(readStatus("bogus").text, readStatus("not_tested").text);
  assert.equal(writeStatus("allowed").tone, "good");
  assert.equal(writeStatus("working").tone, "good");
  assert.equal(writeStatus("restricted").tone, "bad");
  assert.equal(writeStatus("bogus").text, writeStatus("allowed").text);
  const write = (status = "allowed") => ({ capability: "create", status, error_code: status === "restricted" ? "request_rejected" : null, restricted_at: null, restricted_plans: [], last_success_at: null, blocked_plans: [] });
  const compatView = (sync, extra = {}) => ({
    connection_id: uuid, observed_version: "5.6.0", normalized_version: "5.6.0", source_reviewed: true,
    version_observed_at: "2026-11-04T09:00:00Z", previous_version: "5.4.1", version_changed_at: null, checked_at: "2026-11-04T09:00:00Z",
    completed_at: "2026-11-04T09:00:00Z", last_error_code: null, next_check_at: null, stale: false,
    reads: [{ capability: "system", status: "compatible", error_code: null }, { capability: "groups", status: "compatible", error_code: null }],
    writes: [write()], sync: { attempt_at: null, success_at: null, error_code: null, count: null, ...sync }, removed_groups: [], ...extra,
  });
  // Only a complete, successful sync confirms the stored groups; an API probe never does.
  assert.equal(groupsSnapshot(compatView({})).confirmed, false);
  assert.equal(groupsSnapshot(compatView({ attempt_at: "2026-11-04T09:00:00Z", success_at: "2026-11-04T09:00:00Z", count: 0 })).confirmed, true);
  const failedSync = groupsSnapshot(compatView({ attempt_at: "2026-11-04T09:00:00Z", success_at: "2026-11-03T09:00:00Z", error_code: "rate_limited" }));
  assert.equal(failedSync.confirmed, false);
  assert.match(failedSync.note, /ذخیره‌شده/);
  assert.equal(failedSync.refreshedAt, "2026-11-03T09:00:00Z");
  assert.equal(failedSync.attemptAt, "2026-11-04T09:00:00Z");
  assert.match(groupsSnapshot(compatView({ attempt_at: "2026-11-03T09:00:00Z", success_at: "2026-11-03T09:00:00Z" }, { version_changed_at: "2026-11-04T09:00:00Z" })).note, /تغییر نسخه/);
  assert.equal(groupsSnapshot(undefined).confirmed, false);
  assert.equal(compatibilityHeadline(undefined).tone, "neutral");
  // A newer, untested or unlisted version alone is never a warning about writes.
  assert.equal(compatibilityHeadline(compatView({}, { observed_version: "5.9.0", normalized_version: "5.9.0", source_reviewed: false })).tone, "good");
  assert.doesNotMatch(compatibilityHeadline(compatView({})).text, /نوشتن/);
  assert.equal(compatibilityHeadline(compatView({}, { reads: [{ capability: "groups", status: "incompatible", error_code: "schema_incompatible" }] })).tone, "bad");
  assert.equal(compatibilityHeadline(compatView({}, { writes: [write("restricted")] })).tone, "bad");
  assert.match(compatibilityHeadline(compatView({}, { writes: [write("restricted")] })).text, /یک عملیات/);
  for (const code of ["subscriptions", "bindings", "selections", "test_grants", "profiles", "provider_mappings", "groups", "manageable_services", "panel_history", "copies", "deliveries"]) {
    assert.ok(COUNT_LABELS[code], code);
  }
  for (const code of ["groups_deleted", "management_unavailable", "no_panel_call"]) assert.ok(EFFECT_LABELS[code], code);
  assert.ok(BLOCKER_TEXT.connection_primary);
  for (const action of ["provider.endpoint_changed", "provider.primary_changed", "provider.archived", "provider.restored", "provider.deleted", "product.copied", "fulfillment.held", "fulfillment.approved", "fulfillment.released"]) {
    assert.ok(AUDIT_ACTIONS.includes(action), action);
    assert.notEqual(actionLabel(action), action, action);
  }
  assert.deepEqual(connectionPayload({ name: " B ", endpoint: "https://b.example.test", enabled: true, slot: 2 }).secret_ref, "secret://pasarguard/panel-2");
  assert.equal(connectionPayload({ name: "A", endpoint: "https://a.example.test", enabled: true }).secret_ref, "secret://pasarguard/e2-test");
  assert.deepEqual(SECRET_SLOT_REFS, ["secret://pasarguard/e2-test", "secret://pasarguard/panel-2", "secret://pasarguard/panel-3"]);
  assert.equal(slotRef(3), "secret://pasarguard/panel-3");
  // Issue #101: one X-UI panel slot; its URL keeps the panel base path; PasarGuard is unchanged.
  const xuiForm = { name: "X-UI", endpoint: "https://x.example.test:2053/abc", enabled: true, type: "xui" };
  assert.equal(connectionPayload(xuiForm).secret_ref, "secret://xui/panel-1");
  assert.equal(connectionPayload(xuiForm).provider_type, "xui");
  assert.equal(connectionProblem(xuiForm), null);
  assert.notEqual(connectionProblem({ ...xuiForm, endpoint: "https://x.example.test/a%2e/" }), null);
  assert.notEqual(connectionProblem({ ...xuiForm, type: "pasarguard" }), null);
  assert.equal(slotRef(2, "xui"), "secret://xui/panel-1");
  assert.equal(archivePhrase("delete", 0), null);
  assert.equal(archivePhrase("archive", 0), "بایگانی اتصال");
  assert.match(archivePhrase("archive", 2) ?? "", /2 سرویس/);
  assert.equal(connectionState("legacy").tone, "warn");
  assert.match(cutoverLines({ undelivered_orders: 2 })[0], /تحویل‌نشده/);
  // PR 2 (R6–R8, G11): catalog entries, codes and audit labels.
  for (const [method, path] of [
    ["GET", `catalog/categories/${uuid}/removal`], ["POST", `catalog/categories/${uuid}/remove`],
    ["POST", `catalog/categories/${uuid}/restore`], ["GET", `catalog/products/${uuid}/removal`],
    ["POST", `catalog/products/${uuid}/remove`], ["POST", `catalog/products/${uuid}/restore`],
    ["POST", `catalog/products/${uuid}/category`], ["GET", `catalog/versions/${uuid}/removal`],
    ["POST", `catalog/versions/${uuid}/remove`],
  ]) assert.equal(isAllowedAdminCall(method, path), true, `${method} ${path}`);
  assert.equal(isAllowedAdminCall("DELETE", `catalog/versions/${uuid}`), false);
  for (const code of ["products", "versions", "orders", "offers", "inventory", "sale_health", "subscriptions", "reseller_prices", "selections", "provider_mappings"]) {
    assert.ok(COUNT_LABELS[code], code);
  }
  for (const code of ["products_kept", "orders_kept", "current_withdrawn", "provider_mappings_deleted"]) assert.ok(EFFECT_LABELS[code], code);
  for (const code of ["category_archived", "product_archived"]) assert.notEqual(errorMessage(code), errorMessage("zzz"), code);
  for (const action of ["category.archived", "category.restored", "category.deleted", "product.archived", "product.restored", "product.moved", "product.deleted", "version.archived", "version.deleted"]) {
    assert.ok(AUDIT_ACTIONS.includes(action), action);
    assert.notEqual(actionLabel(action), action, action);
  }
  for (const action of ["destination.archived", "destination.restored", "destination.deleted", "sms.archived", "sms.restored", "sms.deleted", "parser.archived", "parser.restored", "parser.deleted"]) {
    assert.ok(AUDIT_ACTIONS.includes(action), action);
    assert.notEqual(actionLabel(action), action, action);
  }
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
  assert.equal(savingPercent(500_000, 400_000), "20٪");
  assert.equal(savingPercent(300_000, 200_000), "33.33٪");
  assert.equal(savingPercent(500_000, 500_000), "0٪");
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
{
  // The framed (Telegram Web) flag rides with the proof; top-level launches send false.
  const bodies = [];
  const capture = () => async (url, init) => {
    if (url === "/api/auth") {
      bodies.push(JSON.parse(init.body));
      return reply(204);
    }
    return bodies.length ? reply(200, profile) : reply(401);
  };
  assert.equal((await bootstrapSession(capture(), "proof")).status, "ready");
  assert.deepEqual(bodies, [{ init_data: "proof", embedded: false }]);
  bodies.length = 0;
  assert.equal((await sharedBootstrap(capture(), "framed-proof", true)).status, "ready");
  assert.deepEqual(bodies, [{ init_data: "framed-proof", embedded: true }]);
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
let supportMode = "png";
let b3Mode = "csv";

// G13: gift list filters accept customer user ids only; deep links from the customer page.
{
  const id = "00000000-0000-4000-8000-000000000001";
  assert.equal(giftsPath({ purchaser: "", beneficiary: "", page: 1 }), "/api/admin/gifts?limit=25&offset=0");
  assert.equal(giftsPath({ purchaser: id, beneficiary: "x;drop", page: 3 }), `/api/admin/gifts?limit=25&offset=50&purchaser_user_id=${id}`);
  assert.deepEqual(giftFiltersFrom(new URLSearchParams(`beneficiary=${id}&purchaser=not-a-uuid`)), { purchaser: "", beneficiary: id, page: 1 });
  // The gift list is a section of /orders that gifts.read alone opens (no orders.read needed).
  assert.ok(canAccess(routeFor("/orders"), ["gifts.read"]));
  assert.ok(canOpenSection("/gifts", ["gifts.read"]));
  assert.ok(!canOpenSection("/gifts", ["orders.read"]));
  assert.equal(giftTone("succeeded"), "good");
  assert.equal(giftTone("manual_review"), "warn");
  assert.ok(canAccess(ADMIN_ROUTES.find((r) => r.path === "/gifts"), ["gifts.read"]));
  assert.ok(!canAccess(ADMIN_ROUTES.find((r) => r.path === "/gifts"), ["orders.read"]));
  assert.ok(canOpen(`/gifts/${id}`, ["gifts.read"]));
}

// Stage 5E: retention edits whole minutes within the server's limits (Admin-only setting).
{
  const data = {
    effective: { short_seconds: 600, status_seconds: 7200, rejection_seconds: 3600 },
    panel: { rejection_seconds: 3600 },
    revision: null,
    limits: { short_seconds: [60, 3600], status_seconds: [600, 165600], rejection_seconds: [600, 165600] },
  };
  const form = retentionForm(data);
  assert.deepEqual(form, { short_seconds: "10", status_seconds: "120", rejection_seconds: "60" });
  const built = buildRetention({ ...form, short_seconds: "۱۵", status_seconds: "999" }, data);
  assert.deepEqual(built, { ok: true, payload: { short_seconds: 900, status_seconds: 59940, rejection_seconds: 3600 } });
  assert.equal(buildRetention({ ...form, short_seconds: "0" }, data).ok, false);
  assert.equal(buildRetention({ ...form, rejection_seconds: "2761" }, data).ok, false);
  assert.equal(buildRetention({ ...form, rejection_seconds: "2760" }, data).ok, true);
  assert.equal(buildRetention({ ...form, short_seconds: "1.5" }, data).ok, false);
  assert.equal(minutesText(10800), "3 ساعت");
  assert.equal(minutesText(5400), "1 ساعت و 30 دقیقه");
}

// Issue #89 / spec §1.4: every visible digit in the Admin is Latin 0-9. Formatting uses the
// Latin-digit locale (Jalali dates keep their calendar), and Persian or Arabic-Indic digits
// appear in sources only where input is normalized (parsers accept what an admin types).
{
  const { readFileSync, readdirSync, statSync } = await import("node:fs");
  const { join } = await import("node:path");
  const sources = [];
  const walk = (dir) => {
    for (const name of readdirSync(dir)) {
      const path = join(dir, name);
      if (statSync(path).isDirectory()) walk(path);
      else if (/\.(ts|tsx)$/.test(name)) sources.push(path);
    }
  };
  for (const dir of ["app", "components", "lib"]) walk(new URL(`../${dir}`, import.meta.url).pathname);
  const NON_LATIN = /[\u06F0-\u06F9\u0660-\u0669\u066B\u066C]/;
  // Lines that normalize typed input keep the non-Latin digits they must recognise.
  const NORMALIZER = /۰-۹|۰۱۲۳۴۵۶۷۸۹|٠-٩|٠١٢٣٤٥٦٧٨٩|\[,٬|replace\("٫"/;
  for (const file of sources) {
    readFileSync(file, "utf8").split("\n").forEach((line, index) => {
      // Strings mirrored byte-for-byte from the backend (checked by backend tests) keep the
      // backend's digits in source; the display layer shows them as 0-9.
      if (/^\s*(\/\/|\*)/.test(line) || NORMALIZER.test(line) || /\/\/ backend-exact$/.test(line)) return;
      assert.doesNotMatch(line, NON_LATIN, `${file}:${index + 1} shows a non-Latin digit`);
      assert.doesNotMatch(line, /"fa-IR"/, `${file}:${index + 1} uses fa-IR digits; use fa-IR-u-nu-latn`);
    });
  }
  assert.equal(formatTomanExact(123_456_5), "123,456.5 تومان");
  // Digits inside data (admin-typed plan names, customer and backend text) are shown as 0-9.
  assert.equal(latinDigits("پلن ۳۰ روزه — ۱۰۰ گیگ"), "پلن 30 روزه — 100 گیگ");
  assert.equal(latinDigits("١٬٢٣٤ ٥٫٦"), "1,234 5.6");
  assert.equal(latinDigits("ABC-123 ٪"), "ABC-123 ٪");
  assert.equal(ratio(64, 1000), "\u206664 / 1,000\u2069"); // counters read as one LTR unit
  // Backend-exact messages keep their source digits and are displayed with 0-9.
  assert.match(latinDigits(errorMessage("exclusion_reason_required")), /دست‌کم 10 نویسه/);
  assert.equal((1234567).toLocaleString("fa-IR-u-nu-latn"), "1,234,567");
  assert.match(new Date("2026-10-11T00:00:00Z").toLocaleDateString("fa-IR-u-nu-latn", { timeZone: "UTC" }), /^1405\/\d+\/\d+$/);
}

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
  } else if (request.url.startsWith("/admin/payments/reviews/") || /^\/admin\/refunds\/[^/]+\/receipts\//.test(request.url)) {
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
  } else if (request.url.startsWith("/admin/support/")) {
    observed.proxy.push({ method: request.method, ...record });
    if (request.method === "POST") {
      const modes = { stale: [409, '{"detail":"stale"}'], weird: [409, '{"detail":"private backend error"}'] };
      const [status, payload] = modes[supportMode] ?? [200, JSON.stringify({ id: "t", version: 3, message_id: "m" })];
      response.writeHead(status, { "content-type": "application/json", "set-cookie": "leak=1" }).end(payload);
      return;
    }
    const png = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2]);
    const kinds = {
      png: [200, { "content-type": "image/png" }, png],
      pdf: [200, { "content-type": "application/pdf" }, Buffer.from("%PDF-1.7 x")],
      spoofed: [200, { "content-type": "image/png" }, Buffer.from("<script>alert(1)</script>")],
      svg: [200, { "content-type": "image/svg+xml" }, Buffer.from("<svg/>")],
      missing: [404, { "content-type": "application/json" }, Buffer.from('{"detail":"private"}')],
    };
    const [status, headers, payload] = kinds[supportMode] ?? kinds.png;
    response.writeHead(status, { ...headers, "set-cookie": "leak=1" }).end(payload);
  } else if (request.url.startsWith("/admin/reports/") || request.url.startsWith("/admin/backups/") || request.url.startsWith("/admin/assets")) {
    observed.proxy.push({ method: request.method, ...record });
    const kinds = {
      csv: [200, { "content-type": "text/csv; charset=utf-8", "content-disposition": 'attachment; filename="flexvpn-sales-20261011-120000.csv"', "x-flexvpn-rows": "2" }, "\ufeffa,b\r\n"],
      evilname: [200, { "content-type": "text/csv; charset=utf-8", "content-disposition": 'attachment; filename="../../etc/passwd"' }, "x"],
      html: [200, { "content-type": "text/html", "content-disposition": 'attachment; filename="flexvpn-sales-20261011-120000.csv"' }, "<script>"],
      large: [409, { "content-type": "application/json" }, '{"detail":"export_too_large"}'],
      zip: [200, { "content-type": "application/zip", "content-disposition": 'attachment; filename="flexvpn-backup-20261011T120000Z-0123abcd.zip"' }, "PK\u0003\u0004"],
      asset: [200, { "content-type": "application/json" }, '{"id":"00000000-0000-4000-8000-000000000001"}'],
    };
    const [status, headers, payload] = kinds[b3Mode] ?? kinds.csv;
    response.writeHead(status, { ...headers, "set-cookie": "leak=1" }).end(payload);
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

  assert.doesNotMatch(setCookie, /Partitioned|SameSite=None/i);
  assert.deepEqual(JSON.parse(observed.auth[0].body), { init_data: "good-proof" });

  // Telegram Web frames the app: Strict cookies are refused there, so a framed login gets the
  // same credential as a CHIPS cookie partitioned to the embedding site. The flag never reaches
  // the backend and grants nothing.
  const framed = await fetch(`${origin}/api/auth`, {
    method: "POST", headers: same, body: JSON.stringify({ init_data: "good-proof", embedded: true }),
  });
  assert.equal(framed.status, 204);
  const framedCookies = framed.headers.getSetCookie();
  assert.equal(framedCookies.length, 1);
  assert.match(framedCookies[0], new RegExp(`^${cookieName}=${credential}`));
  for (const attribute of [/; HttpOnly/i, /; Secure/i, /; SameSite=None/i, /; Path=\//i, /; Partitioned$/i]) {
    assert.match(framedCookies[0], attribute);
  }
  assert.doesNotMatch(framedCookies[0], /SameSite=strict|Domain/i);
  assert.deepEqual(JSON.parse(observed.auth.at(-1).body), { init_data: "good-proof" });
  const authCalls = observed.auth.length;
  for (const embedded of ["true", 1, null]) {
    const response = await fetch(`${origin}/api/auth`, {
      method: "POST", headers: same, body: JSON.stringify({ init_data: "good-proof", embedded }),
    });
    assert.equal(response.status, 400);
  }
  assert.equal(observed.auth.length, authCalls);

  // Failures are generic and clear the cookie in both modes; no backend detail leaks.
  const bad = await login("forged");
  assert.equal(bad.status, 401);
  assert.match(bad.headers.get("set-cookie") ?? "", /Max-Age=0/i);
  const cleared = bad.headers.getSetCookie();
  assert.equal(cleared.length, 2);
  assert.ok(cleared.every((value) => value.startsWith(`${cookieName}=;`) && /Max-Age=0/i.test(value)));
  assert.ok(cleared.some((value) => /SameSite=strict/i.test(value) && !/Partitioned/i.test(value)));
  assert.ok(cleared.some((value) => /SameSite=None/i.test(value) && /; Partitioned$/i.test(value)));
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

  // Refund receipt relay (Stage 5, G12): the same rules through the shared relay.
  {
    const refund = "00000000-0000-0000-0000-00000000000e";
    const receipt = "00000000-0000-0000-0000-00000000000f";
    const get = (path, headers = { Cookie: cookie }) => fetch(`${origin}/api/refund-receipts/${path}`, { headers });
    proxyMode = "png";
    const image = await get(`${refund}/${receipt}`);
    assert.equal(image.status, 200);
    assert.equal(image.headers.get("content-type"), "image/png");
    assert.match(image.headers.get("cache-control") ?? "", /no-store/);
    assert.equal(image.headers.get("set-cookie"), null);
    assert.equal(observed.proxy.at(-1).url, `/admin/refunds/${refund}/receipts/${receipt}`);
    const calls = observed.proxy.length;
    for (const path of [`${refund}/..%2F..%2Faudit`, `x/${receipt}`, `${refund}/${receipt}?file=/etc/passwd`]) {
      assert.equal((await get(path)).status, 404, path);
    }
    assert.equal((await get(`${refund}/${receipt}`, {})).status, 401);
    assert.equal(observed.proxy.length, calls);
    proxyMode = "html";
    assert.equal((await get(`${refund}/${receipt}`)).status, 502);
    proxyMode = "missing";
    assert.equal((await get(`${refund}/${receipt}`)).status, 404);
    proxyMode = "ok";
  }

  // Private support attachments: two UUIDs only, sniffed allow-listed types, never cached.
  {
    const ticket = "00000000-0000-0000-0000-00000000000c";
    const message = "00000000-0000-0000-0000-00000000000d";
    const get = (path, headers = { Cookie: cookie }) => fetch(`${origin}/api/support/attachments/${path}`, { headers });
    supportMode = "png";
    const image = await get(`${ticket}/${message}`);
    assert.equal(image.status, 200);
    assert.equal(image.headers.get("content-type"), "image/png");
    assert.match(image.headers.get("cache-control") ?? "", /no-store/);
    assert.equal(image.headers.get("x-content-type-options"), "nosniff");
    assert.match(image.headers.get("content-security-policy") ?? "", /sandbox/);
    assert.match(image.headers.get("content-disposition") ?? "", /^inline; filename="ticket-attachment\.png"$/);
    assert.equal(image.headers.get("set-cookie"), null);
    assert.equal(observed.proxy.at(-1).url, `/admin/support/tickets/${ticket}/messages/${message}/attachment`);
    assert.equal(observed.proxy.at(-1).headers.cookie, cookie);
    supportMode = "pdf";
    assert.match((await get(`${ticket}/${message}`)).headers.get("content-disposition") ?? "", /^attachment;/);
    const calls = observed.proxy.length;
    for (const path of [`${ticket}/..%2F..%2Fsession`, `x/${message}`, `${ticket}/${message}?path=/etc/passwd`, `${ticket}`]) {
      assert.equal((await get(path)).status, 404, path);
    }
    assert.equal((await get(`${ticket}/${message}`, {})).status, 401);
    assert.equal(observed.proxy.length, calls);
    for (const mode of ["spoofed", "svg"]) {
      supportMode = mode;
      assert.equal((await get(`${ticket}/${message}`)).status, 502, mode);
    }
    supportMode = "missing";
    const missing = await get(`${ticket}/${message}`);
    assert.equal(missing.status, 404);
    assert.equal((await missing.text()).includes("private"), false);

    // Attachment reply relay: same-origin, cookie, key, multipart → sniffed base64 JSON.
    const png = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 7, 7]);
    const upload = (form, headers = {}) =>
      fetch(`${origin}/api/support/tickets/${ticket}/attachment-reply`, {
        method: "POST",
        headers: { Origin: origin, "Sec-Fetch-Site": "same-origin", Cookie: cookie, "Idempotency-Key": "abcdef12-0000-4000-8000-0000000000aa", ...headers },
        body: form,
      });
    const form = (bytes, name = "رسید.png", body = "فایل راهنما") => {
      const data = new FormData();
      data.set("expected_version", "3");
      data.set("body", body);
      data.set("file", new Blob([bytes]), name);
      return data;
    };
    supportMode = "ok";
    const sent = await upload(form(png));
    assert.equal(sent.status, 200, await sent.clone().text());
    assert.equal(sent.headers.get("set-cookie"), null);
    const forwarded = observed.proxy.at(-1);
    assert.equal(forwarded.url, `/admin/support/tickets/${ticket}/attachment-reply`);
    assert.equal(forwarded.headers["x-flexvpn-csrf"], "1");
    assert.equal(forwarded.headers.origin, origin);
    assert.equal(forwarded.headers["idempotency-key"], "abcdef12-0000-4000-8000-0000000000aa");
    const payload = JSON.parse(forwarded.body);
    assert.deepEqual(Buffer.from(payload.content_base64, "base64"), Buffer.from(png));
    assert.equal(payload.expected_version, 3);
    assert.equal(payload.body, "فایل راهنما");
    assert.equal(payload.filename, "رسید.png");
    const before = observed.proxy.length;
    const html = await upload(form(new TextEncoder().encode("<html><script>x</script>")));
    assert.equal(html.status, 409);
    assert.deepEqual(await html.json(), { error: "conflict", code: "attachment_rejected" });
    const big = new Uint8Array(10 * 1024 * 1024 + 1);
    big.set(png);
    assert.equal((await upload(form(big))).status, 409);
    assert.equal((await upload(form(png), { Origin: "https://evil.example", "Sec-Fetch-Site": "cross-site" })).status, 403);
    assert.equal((await upload(form(png), { "Idempotency-Key": "bad key!" })).status, 400);
    assert.equal((await upload(form(png), { Cookie: "" })).status, 401);
    assert.equal((await upload(form(png, "x.png", "x".repeat(4001)))).status, 400);
    assert.equal((await fetch(`${origin}/api/support/tickets/not-a-uuid/attachment-reply`, { method: "POST", headers: { Origin: origin, "Sec-Fetch-Site": "same-origin", Cookie: cookie, "Idempotency-Key": "abcdef12" }, body: form(png) })).status, 404);
    const json = await upload(JSON.stringify({ content_base64: "x" }), { "Content-Type": "application/json" });
    assert.equal(json.status, 400);
    assert.equal(observed.proxy.length, before);
    for (const [mode, code] of [["stale", "stale"], ["weird", "conflict"]]) {
      supportMode = mode;
      const failed = await upload(form(png));
      assert.equal(failed.status, 409);
      const text = await failed.text();
      assert.deepEqual(JSON.parse(text), { error: "conflict", code });
      assert.equal(text.includes("private"), false);
    }
    supportMode = "png";
  }

  // Phase 5-B3 relays: export, backup download and image upload never pass arbitrary content.
  {
    const exportCall = (headers = same) => fetch(`${origin}/api/reports/sales/export`, { method: "POST", headers: { ...headers, Cookie: cookie }, body: JSON.stringify({ format: "csv" }) });
    assert.equal((await exportCall({ ...same, Origin: "https://evil.example", "Sec-Fetch-Site": "cross-site" })).status, 403);
    const csv = await exportCall();
    assert.equal(csv.status, 200);
    assert.equal(csv.headers.get("content-disposition"), 'attachment; filename="report-sales-20261011-120000.csv"');
    assert.equal(csv.headers.get("cache-control"), "no-store");
    assert.equal(csv.headers.get("set-cookie"), null);
    assert.equal(csv.headers.get("x-flexvpn-rows"), "2");
    const sent = observed.proxy.at(-1);
    assert.equal(sent.url, "/admin/reports/sales/export");
    assert.equal(sent.headers["x-flexvpn-csrf"], "1");
    for (const mode of ["evilname", "html"]) {
      b3Mode = mode;
      assert.equal((await exportCall()).status, 502, mode);
    }
    b3Mode = "large";
    assert.deepEqual(await (await exportCall()).json(), { error: "conflict", code: "export_too_large" });
    assert.equal((await fetch(`${origin}/api/reports/..%2Fbackups/export`, { method: "POST", headers: { ...same, Cookie: cookie }, body: "{}" })).status, 404);
    b3Mode = "zip";
    const zip = await fetch(`${origin}/api/backups/${uuid}/download`, { headers: { Cookie: cookie } });
    assert.equal(zip.status, 200);
    assert.equal(zip.headers.get("content-type"), "application/zip");
    // Issue #93: an older backend's stored archive name is downloaded without the internal name.
    assert.equal(zip.headers.get("content-disposition"), 'attachment; filename="backup-20261011T120000Z-0123abcd.zip"');
    assert.equal(zip.headers.get("cache-control"), "no-store");
    assert.equal((await fetch(`${origin}/api/backups/not-a-uuid/download`, { headers: { Cookie: cookie } })).status, 404);
    b3Mode = "csv";
    assert.equal((await fetch(`${origin}/api/backups/${uuid}/download`, { headers: { Cookie: cookie } })).status, 502);
    const before = observed.proxy.length;
    const svg = new FormData();
    svg.set("file", new Blob(["<svg onload=alert(1)>"], { type: "image/png" }), "x.png");
    svg.set("purpose", "banner");
    svg.set("label", "x");
    const rejected = await fetch(`${origin}/api/assets`, { method: "POST", headers: { Origin: origin, "Sec-Fetch-Site": "same-origin", Cookie: cookie, "Idempotency-Key": "upload-key-1" }, body: svg });
    assert.deepEqual(await rejected.json(), { error: "conflict", code: "asset_type_unsupported" });
    assert.equal(observed.proxy.length, before);
    b3Mode = "asset";
    const image = new FormData();
    image.set("file", new Blob([new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1])]), "a.png");
    image.set("purpose", "bank_icon");
    image.set("label", "بانک");
    const accepted = await fetch(`${origin}/api/assets`, { method: "POST", headers: { Origin: origin, "Sec-Fetch-Site": "same-origin", Cookie: cookie, "Idempotency-Key": "upload-key-2" }, body: image });
    assert.equal(accepted.status, 200);
    const forwarded = JSON.parse(observed.proxy.at(-1).body);
    assert.equal(forwarded.purpose, "bank_icon");
    assert.equal(Buffer.from(forwarded.content_base64, "base64")[0], 0x89);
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
  // Issue #93: without a showable brand the served title is neutral, and no rendered text or
  // attribute names the project (scripts and styles hold framework data and storage keys only).
  assert.match(html, /<title>مدیریت<\/title>/);
  const rendered = html.replace(/<script\b[\s\S]*?<\/script>/gi, " ").replace(/<style\b[\s\S]*?<\/style>/gi, " ");
  assert.equal(names.containsInternalName(rendered, true), false);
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

// --- Issue #102: service-end settings mirror ServiceEndConfiguration; the timeline is the preview.
{
  const c = await import("../lib/communications.ts");
  const base = { auto_delete_enabled: true, retention_days: 7, reminders_enabled: true, reminders: [0, 72, 144], buy_button_text: "🛒 خرید سرویس" };
  assert.equal(c.serviceEndProblem(base), null);
  assert.match(c.serviceEndProblem({ ...base, reminders: [0, 72, 168] }), /پیش از زمان حذف/);
  assert.match(c.serviceEndProblem({ ...base, reminders: [72, 0] }), /به ترتیب/);
  assert.match(c.serviceEndProblem({ ...base, reminders: [0, 1, 2, 3] }), /سه پیام/);
  assert.match(c.serviceEndProblem({ ...base, retention_days: 0 }), /1 تا 90/);
  assert.match(c.serviceEndProblem({ ...base, buy_button_text: " " }), /دکمه/);
  assert.match(c.serviceEndProblem({ ...base, buy_button_text: "Flex" + "VPN" }), /نام داخلی/);
  assert.equal(c.serviceEndProblem({ ...base, auto_delete_enabled: false, reminders: [0, 300] }), null);
  assert.deepEqual(c.serviceEndTimeline(base).map((s) => s.at), [0, 72, 144, 168]);
  assert.deepEqual(c.serviceEndTimeline({ ...base, reminders_enabled: false, auto_delete_enabled: false }), []);
  assert.equal(c.hoursLabel(72), "3 روز بعد");
}
