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

const status = existsSync(join(root, "tests", "coverage-status.json")) ? JSON.parse(readFileSync(join(root, "tests", "coverage-status.json"), "utf8")) : {};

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
  ["G12", "Refund receipts and provider-operation history", "/refunds/[id], /pulse", /refund-receipts/, /operations\/\$\{[^}]+\}\/history/],
  ["G13", "Gift orders list and detail", "/gifts (no route)", /api\/admin\/gifts/],
  ["5E", "Chat retention settings with sources and limits", "/bot-settings", /chat-retention/],
  ["Bank key", "Bank key editable", "/banks", /disabled=\{Boolean\(bank\)\}/],
];
const checked = REQUIRED.map(([id, text, where, ...patterns]) => {
  const found = patterns.map((pattern) => has(pattern.source, all));
  // Bank key: the control is *missing* while the input is still disabled for an existing bank.
  const state = id === "Bank key" ? (found[0] ? "MISSING (field still read-only)" : "present") : found.every(Boolean) ? "present" : found.some(Boolean) ? "PARTIAL" : "MISSING";
  return { id, text, where, state };
});

const out = [];
out.push("# Admin Stage 6B coverage matrix (generated)\n");
out.push("Generated by `apps/admin/tests/coverage-matrix.mjs` from the source on the branch it is run on.");
out.push("Facts below (routes, permissions, API paths, write actions, dialogs) are read from code; they");
out.push("are the checklist the redesign must preserve. Redesign status per route is in");
out.push("`apps/admin/tests/coverage-status.json` and is merged into the last column.\n");
out.push(`Pages: **${rows.length}**. Components: **${components.length}**. Registered routes: **${registry.length}**.\n`);
out.push("## Required controls (Issue #89): state in the current code\n");
out.push("| ID | Control | Where | State |\n| --- | --- | --- | --- |");
for (const item of checked) out.push(`| ${item.id} | ${item.text} | ${item.where} | ${item.state} |`);
out.push("\n## Pages\n");
out.push("| Route | Section | File (lines) | Permissions seen in page | Reads | Writes | Dialogs | Redesign status |");
out.push("| --- | --- | --- | --- | --- | --- | --- | --- |");
for (const row of rows) {
  const st = status[row.route];
  out.push(`| \`${row.route}\` | ${routeTitle(row.route)} | \`${row.file.replace("apps/admin/", "")}\` (${row.lines}) | ${cell(row.permissions)} | ${cell(row.reads)} | ${cell(row.writes)} | ${cell(row.dialogs)} | ${st ?? "old presentation"} |`);
}
out.push("\n## Components\n");
for (const item of components) out.push(`- \`${item.replace("apps/admin/", "")}\``);
out.push("");
writeFileSync(join(repo, "docs", "ADMIN_STAGE6B_COVERAGE.md"), `${out.join("\n")}\n`);
console.log(`${rows.length} pages, ${components.length} components`);
for (const item of checked) console.log(item.state.padEnd(34), item.id.padEnd(12), item.text);
