// Stage 6B action inventory (optional, local; Issue #89). Opens every Admin page against the
// synthetic backend and records what an owner can act on inside <main>: buttons, tabs and
// switches, link targets, form-field labels and headings. Run once on the old build (baseline)
// and once on the redesign, then compare:
//   OUT=/tmp/inv-old.json PLAYWRIGHT_MODULE=... node tests/stage6b-inventory.mjs
//   node tests/stage6b-inventory.mjs --compare /tmp/inv-old.json /tmp/inv-new.json
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";

if (process.argv[2] === "--compare") {
  const [oldFile, newFile] = process.argv.slice(3);
  const before = JSON.parse(readFileSync(oldFile, "utf8"));
  const after = JSON.parse(readFileSync(newFile, "utf8"));
  // Explained differences: { route | "*": { "<baseline item>": "<why it is not lost>" } }.
  const allow = JSON.parse(readFileSync(process.env.ALLOW ?? new URL("./stage6b-inventory-allow.json", import.meta.url), "utf8"));
  const norm = (item) => item.replace(/[\u066C\u060C]/g, ",").replace(/\s+/g, " ").trim();
  const explained = {};
  let missing = 0;
  const report = {};
  for (const route of Object.keys(before)) {
    const a = before[route];
    const b = after[route];
    if (!b) { report[route] = { missingRoute: true }; missing += 1; continue; }
    const have = new Set(b.buttons.concat(b.links, b.fields).map(norm));
    const present = (item) => have.has(norm(item)) || [...have].some((other) => other.startsWith(`${norm(item)} `));
    const why = (item) => allow[route]?.[item] ?? allow["*"]?.[item];
    const diff = (key) => a[key].filter((item) => {
      if (present(item)) return false;
      if (why(item)) { (explained[route] ??= []).push(`${item} — ${why(item)}`); return false; }
      return true;
    });
    const added = (key) => b[key].filter((item) => !a[key].includes(item));
    const entry = { buttons: diff("buttons"), links: diff("links"), fields: diff("fields"), addedButtons: added("buttons"), addedLinks: added("links"), errors: b.errors };
    const lost = entry.buttons.length + entry.links.length + entry.fields.length;
    missing += lost;
    if (lost || entry.errors.length || process.env.VERBOSE) report[route] = entry;
  }
  console.log(JSON.stringify(report, null, 1));
  if (process.env.EXPLAINED) writeFileSync(process.env.EXPLAINED, JSON.stringify(explained, null, 1));
  console.log(`${Object.keys(before).length} routes compared; ${missing} baseline actions not found in the redesign`);
  process.exit(missing ? 1 : 0);
}

const { ALL_ROUTES, browser, context, open, shutdown } = await import("./stage6b-harness.mjs");
const out = {};
if (process.env.SNAP) mkdirSync(process.env.SNAP, { recursive: true });
const ctx = await context("owner", { viewport: { width: 1440, height: 900 } }, "light");
for (const path of ALL_ROUTES) {
  const errors = [];
  const tab = await open(ctx, path, errors).catch((error) => { errors.push(String(error)); return null; });
  if (!tab) { out[path] = { buttons: [], links: [], fields: [], headings: [], errors }; continue; }
  const found = await tab.evaluate(() => {
    const main = document.querySelector("main");
    if (!main) return { buttons: [], links: [], fields: [], headings: [], failed: [`no <main>: ${(document.body.innerText ?? "").slice(0, 120)}`] };
    const latin = (text) => (text ?? "").replace(/[۰-۹]/g, (d) => String(d.charCodeAt(0) - 0x06F0)).replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 0x0660)).replace(/\s+/g, " ").trim();
    const shown = (el) => { const box = el.getBoundingClientRect(); const style = getComputedStyle(el); return style.visibility !== "hidden" && style.display !== "none" && (box.width > 0 || box.height > 0); };
    const name = (el) => latin(el.innerText) || latin(el.getAttribute("aria-label")) || latin(el.getAttribute("title"));
    const unique = (list) => [...new Set(list.filter(Boolean))].sort();
    const fieldName = (el) => latin(el.labels?.[0]?.querySelector(".field-label")?.textContent) || latin(el.getAttribute("aria-label")) || latin(el.labels?.[0]?.innerText) || latin(el.getAttribute("placeholder")) || `${el.tagName.toLowerCase()}:${el.getAttribute("type") ?? ""}`;
    return {
      buttons: unique([...main.querySelectorAll("button, [role=tab], [role=switch]")].filter(shown).map(name)),
      links: unique([...main.querySelectorAll("a[href]")].filter(shown).map((a) => a.getAttribute("href").replace(/#.*$/, "") || "#")),
      fields: unique([...main.querySelectorAll("input:not([type=hidden]), select, textarea")].filter((el) => shown(el) || el.type === "checkbox" || el.type === "radio").map(fieldName)),
      headings: unique([...main.querySelectorAll("h1, h2, h3")].filter(shown).map((h) => latin(h.textContent))),
      failed: [...main.querySelectorAll('[role="status"], [role="alert"]')].map((el) => latin(el.textContent)).filter((t) => /بارگذاری انجام نشد|مورد پیدا نشد|اجازهٔ دسترسی ندارید/.test(t)),
    };
  });
  out[path] = { ...found, errors: [...errors, ...found.failed] };
  if (process.env.SNAP) await tab.screenshot({ path: `${process.env.SNAP}/${path.replace(/\//g, "_") || "_"}.png` });
  delete out[path].failed;
  await tab.close();
}
await browser.close();
shutdown();
writeFileSync(process.env.OUT ?? "/tmp/stage6b-inventory.json", JSON.stringify(out, null, 1));
const broken = Object.entries(out).filter(([, v]) => v.errors.length);
console.log(`${Object.keys(out).length} routes; ${broken.length} with errors`);
for (const [route, v] of broken) console.log(route, v.errors.join(" | ").slice(0, 300));
process.exit(0);
