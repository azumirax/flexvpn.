// Builds docs/ADMIN_STAGE6B_COVERAGE.md from the real source (Issue #89, Stage 6B): every Admin
// page, the permissions and API paths it uses, its write actions, dialogs and shared components.
// Re-run after changes:  node apps/admin/tests/coverage-matrix.mjs
// The generated tables are facts read from code; the status columns for the redesign are kept in
// `apps/admin/tests/coverage-status.json` (hand-maintained evidence per route).
import { readdirSync, readFileSync, statSync, writeFileSync, existsSync } from "node:fs";
import { join, relative } from "node:path";

const root = new URL("..", import.meta.url).pathname;
const repo = join(root, "..", "..");

const walk = (dir) =>
  readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? walk(path) : [path];
  });

const routesSource = readFileSync(join(root, "lib", "routes.ts"), "utf8");
const registry = [...routesSource.matchAll(/path: "([^"]+)", title: "([^"]+)"[^}]*?group: "([a-z]+)", (?:permissions: ([^,}]+(?:\[[^\]]*\])?)|order)/g)].map((m) => ({
  path: m[1], title: m[2], group: m[3],
}));

const readJson = (name) => (existsSync(join(root, "tests", name)) ? JSON.parse(readFileSync(join(root, "tests", name), "utf8")) : {});
// Hand-maintained redesign status per route, and the browser inventories (old main build vs this
// branch) written by tests/stage6b-inventory.mjs against the synthetic backend.
const status = readJson("coverage-status.json");
const baseline = readJson("stage6b-inventory-baseline.json");
const final = readJson("stage6b-inventory-final.json");
const allow = readJson("stage6b-inventory-allow.json");
const patternOf = (route) => route.replace(/\/0{8}-0000-4000-8000-\d{12}/g, "/[id]").replace(/\/notifications\/[a-z_]+$/, "/notifications/[key]");
const norm = (item) => item.replace(/[\u066C\u060C]/g, ",").replace(/\s+/g, " ").trim();
const actionEvidence = {};
for (const [route, before] of Object.entries(baseline)) {
  const after = final[route];
  const items = [...before.buttons, ...before.links, ...before.fields];
  if (!after) { actionEvidence[patternOf(route)] = `route missing (${items.length} actions)`; continue; }
  const have = new Set([...after.buttons, ...after.links, ...after.fields].map(norm));
  const found = items.filter((item) => have.has(norm(item)) || [...have].some((other) => other.startsWith(`${norm(item)} `)));
  const explained = items.filter((item) => !found.includes(item) && (allow[route]?.[item] || allow["*"]?.[item]));
  const missing = items.length - found.length - explained.length;
  actionEvidence[patternOf(route)] = `${found.length}/${items.length} found${explained.length ? `, ${explained.length} moved (explained)` : ""}${missing ? `, **${missing} MISSING**` : ""}`;
}
for (const route of Object.keys(final)) if (!baseline[route]) actionEvidence[patternOf(route)] = `new page (${final[route].buttons.length + final[route].links.length + final[route].fields.length} actions)`;

const pages = walk(join(root, "app")).filter((file) => file.endsWith("/page.tsx")).sort();
const routeOf = (file) => {
  const dir = relative(join(root, "app"), file).replace(/\/?page\.tsx$/, "");
  return `/${dir}`.replace(/\/\[([a-z0-9_]+)\]/gi, "/[$1]") || "/";
};

const unique = (list) => [...new Set(list)].sort();
const rows = pages.map((file) => {
  const source = readFileSync(file, "utf8");
  const route = routeOf(file);
  // Pull in imported local components so dialogs and actions that live in components are counted.
  const imported = [...source.matchAll(/from "(\.\.?\/[^"]*components\/[^"]+)"/g)].map((m) => m[1].split("/").pop());
  const permissions = unique([...source.matchAll(/(?:can|useCan\(\)|holds\([^,]+,)\(?\s*"([a-z_.]+)"/g)].map((m) => m[1]));
  const reads = unique([...source.matchAll(/useLoad(?:<[^>]*>)?\(\s*[`"]\/api\/admin\/([^`"?$]+)/g)].map((m) => m[1].replace(/\/$/, "")));
  const writes = unique([...source.matchAll(/\.run(?:<[^>]*>)?\(\s*"(POST|PUT|PATCH|DELETE)",\s*[`"]\/api\/admin\/([^`"?$]+)/g)].map((m) => `${m[1]} ${m[2].replace(/\/$/, "")}`));
  const dialogs = unique([...source.matchAll(/<(ConfirmDialog|RemoveDialog|Sheet|Dialog|ResetPanel|PanelDialog)\b/g)].map((m) => m[1]));
  return { route, file: relative(repo, file), lines: source.split("\n").length, imported: unique(imported), permissions, reads, writes, dialogs };
});

const components = walk(join(root, "components")).filter((f) => f.endsWith(".tsx")).sort()
  .map((file) => `${relative(repo, file)} (${readFileSync(file, "utf8").split("\n").length} lines)`);

const routeTitle = (route) => registry.find((entry) => entry.path === route)?.title ?? registry.find((entry) => route.startsWith(`${entry.path}/`))?.title ?? "";
const cell = (items) => (items.length ? items.map((item) => `\`${item}\``).join(", ") : "—");

// Required controls (owner list, Issue #89) checked against the code, not the documents.
const has = (pattern, files) => files.some((file) => new RegExp(pattern).test(readFileSync(join(root, file), "utf8")));
const all = walk(join(root, "app")).concat(walk(join(root, "components"))).filter((f) => /\.tsx?$/.test(f)).map((f) => relative(root, f));
const REQUIRED = [
  ["G1/R1/R2", "Cards: holder-name correction, replace (+SMS route transfer), delete/archive/restore, filters", "/banks", /اصلاح نام/, /\/replace/, /include_archived/, /\/restore/],
  ["G2/R3–R5", "SMS: phones, parsers, senders, mappings, «انتقال/کپی نگاشت», delete/archive", "/sms", /کپی نگاشت/, /parser\/remov|removal/, /devices\/\$\{[^}]+\}\/restore|\/restore/],
  ["R6–R8/G11", "Catalog: category/plan/version remove-archive-restore, «تغییر دسته»", "/catalog", /تغییر دسته/, /بازیابی/, /catalog\/(versions|products|categories)\/\$\{[^}]+\}\/removal|removalPath|removal/],
  ["G4/R10/R11", "Admins and roles: removal preview, role archive/restore, «انتخاب همه»/«لغو همه»", "/admins, /roles", /انتخاب همه/, /لغو همه/, /admins\/\$\{[^}]+\}\/removal|removal/],
  ["R9", "Several PasarGuard panels: «تغییر آدرس پنل», «انتخاب برای سرویس‌های جدید», «کپی پلن‌ها», held orders", "/providers", /تغییر آدرس/, /انتخاب برای سرویس/, /کپی پلن/, /cutover-holds/],
  ["Issue #83", "«بررسی سازگاری API», «همگام‌سازی گروه‌ها», «حذف‌شده از پنل», «پلن مشکل‌دار», «رفع محدودیت»", "/providers", /بررسی سازگاری API/, /همگام‌سازی گروه/, /حذف‌شده از پنل/, /پلن مشکل‌دار/, /رفع محدودیت/],
  ["G5", "Wallet credit reversal «برگشت این اعتبار»", "/wallets/[id]", /برگشت این اعتبار/],
  ["G8", "Trial grant and reset history (read-only)", "/customers/[id]", /test-grants/, /test-offer-resets/],
  ["G9", "Banners and bank icons: archived filter, restore, inline rename", "/content, /bank-icons", /assets\/\$\{[^}]+\}\/restore/, /assets\/\$\{[^}]+\}\/label/],
  ["G12", "Refund receipts; provider-operation lists (every API status) with event history", "/refunds/[id], /providers, /services/[id]", /refund-receipts/, /operations\/\$\{[^}]+\}\/history/, /subscription_id/],
  ["G13", "Gift orders list and detail", "/gifts, /gifts/[id]", /api\/admin\/gifts/],
  ["5E", "Chat retention settings with sources and limits", "/bot-settings", /chat-retention/],
  ["Bank key", "Bank key editable", "/banks", /disabled=\{Boolean\(bank\)\}/],
];
// Real-browser evidence for each control: what a check actually exercised (synthetic backend),
// not what is merely present. tests/stage6b-workflows.mjs, tests/stage6b-regressions.mjs and the
// ported suites; «present» means only that the inventory found the control.
const BROWSER = {
  "G1/R1/R2": "stage6b-regressions: holder-name correction (payload, reason, stale 409 explained, also 390 px dark), replacement (Luhn, route transfer only when chosen), archive via removal plan, restore from the archive filter, archive stale reload; stage6b-workflows (bank form); flex-os-visual (banks editor)",
  "G2/R3–R5": "stage6b-regressions: mapping move/copy (mapping id, never an account number; another card forces move), mapping archive and archive filter, read-only role without actions; flex-os-visual (/sms layout, RBAC). Phone/parser/sender removal: present only (inventory), not exercised",
  "R6–R8/G11": "stage6b-regressions: «تغییر دسته» (expected category, stale accepted), plan archive per backend plan, category restore to disabled, read-only role without actions; p5-part3-visual (catalog activation); flex-os-visual (version selection). Version removal: present only",
  "G4/R10/R11": "stage6b-regressions: role «انتخاب همه»/«لغو همه» (global and per group), scope edit, saved payload with expected_version, no escalation beyond the admin's own authority; flex-os-visual (/admins, /roles pages). Admin removal preview and role archive/restore: present only (inventory), not exercised",
  "R9": "stage6b-regressions: cutover (preview, reason, typed panel name, stale reloads the preview), plan copy with the verified profile, read-only role without actions; stage6b-workflows: «تغییر آدرس پنل» present; flex-os-visual connection editor (no key input). Held orders: list rendered only, «تصمیم» not exercised",
  "Issue #83": "stage6b-workflows: «بررسی سازگاری API» and «همگام‌سازی گروه‌ها» are separate calls; stage6b-regressions: «رفع محدودیت» confirms and clears only that capability on that panel; «حذف‌شده از پنل», «پلن مشکل‌دار» rendered only",
  "G5": "stage6b-workflows: only unreversed grant offers it, reason required, CSRF + Idempotency-Key, 409 grant_used message, RBAC",
  "G8": "stage6b-workflows: grants and resets listed next to reset actions",
  "G9": "stage6b-workflows: archived filter, «بازیابی», rename with expected_label, stale 409; bank icons archived view",
  "G12": "stage6b-workflows: receipt image via relay (no-store), hidden without payment_review.read; provider operations filtered by status (uncertain, succeeded, failed and «همه» opened with their histories), per-service list by subscription_id, no list without providers.read",
  "G13": "stage6b-workflows: list, detail links, purchaser deep link, support role forbidden",
  "5E": "stage6b-workflows: environment value locked, bounds, exact payload, read-only without manage",
  "Bank key": "stage6b-workflows: key editable, invalid key blocks save, payload carries new key",
};
const checked = REQUIRED.map(([id, text, where, ...patterns]) => {
  const found = patterns.map((pattern) => has(pattern.source, all));
  // Bank key: the control is *missing* while the input is still disabled for an existing bank.
  const state = id === "Bank key" ? (found[0] ? "MISSING (field still read-only)" : "present") : found.every(Boolean) ? "present" : found.some(Boolean) ? "PARTIAL" : "MISSING";
  return { id, text, where, state, browser: BROWSER[id] ?? "—" };
});

const out = [];
out.push("# Admin Stage 6B coverage matrix (generated)\n");
out.push("Generated by `apps/admin/tests/coverage-matrix.mjs` from the source on the branch it is run on.");
out.push("Facts below (routes, permissions, API paths, write actions, dialogs) are read from code; they");
out.push("are the checklist the redesign must preserve. Redesign status per route is in");
out.push("`apps/admin/tests/coverage-status.json` and is merged into the last column.\n");
out.push(`Pages: **${rows.length}**. Components: **${components.length}**. Registered routes: **${registry.length}**.\n`);
out.push("## Required controls (Issue #89): state in the current code\n");
out.push("| ID | Control | Where | In code | Verified in the browser |\n| --- | --- | --- | --- | --- |");
for (const item of checked) out.push(`| ${item.id} | ${item.text} | ${item.where} | ${item.state} | ${item.browser} |`);
out.push("\n## Pages\n");
out.push("Per route: the facts read from code, the redesign status (`coverage-status.json`), the browser");
out.push("action inventory against the old `main` build (`stage6b-inventory-*.json`; buttons, tabs,");
out.push("switches, link targets and form fields an owner can use) and the browser suites that open it.\n");
out.push("| Route | Section | File (lines) | Permissions seen in page | Reads | Writes | Dialogs | Redesign | Actions vs `main` (browser) | Browser suites |");
out.push("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |");
for (const row of rows) {
  const st = status[row.route];
  out.push(`| \`${row.route}\` | ${routeTitle(row.route)} | \`${row.file.replace("apps/admin/", "")}\` (${row.lines}) | ${cell(row.permissions)} | ${cell(row.reads)} | ${cell(row.writes)} | ${cell(row.dialogs)} | ${st ? `${st.redesign}: ${st.composition}` : "**not recorded**"} | ${actionEvidence[row.route] ?? "not inventoried"} | ${st ? st.suites.join(", ") : "—"} |`);
}
const unrecorded = rows.filter((row) => !status[row.route]).map((row) => row.route);
out.push(`\n${unrecorded.length ? `**Routes without a recorded status:** ${unrecorded.join(", ")}` : "Every page has a recorded redesign status."}`);
const moved = Object.entries(allow).filter(([key]) => key !== "*").flatMap(([route, items]) => Object.entries(items).map(([item, why]) => `- \`${route}\` — «${item}»: ${why}`));
if (moved.length) { out.push("\n### Baseline actions that moved (explained)\n"); out.push(...moved); }
out.push("\n## Components\n");
for (const item of components) out.push(`- \`${item.replace("apps/admin/", "")}\``);
out.push("");
writeFileSync(join(repo, "docs", "ADMIN_STAGE6B_COVERAGE.md"), `${out.join("\n")}\n`);
console.log(`${rows.length} pages, ${components.length} components`);
for (const item of checked) console.log(item.state.padEnd(34), item.id.padEnd(12), item.text);
