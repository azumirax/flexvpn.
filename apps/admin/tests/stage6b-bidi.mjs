// Stage 6B bidi audit (optional, local; Issue #89). On every Admin page, finds rendered text where
// Persian (RTL) text is mixed with left-to-right quantities in a way the Unicode bidi algorithm
// reorders: a number next to a Latin word or unit («0.47 GiB · 1 ساعت»), or two numbers joined by
// a neutral («960×320», «3 / 5»), outside an isolate (<bdi>, dir="ltr", code, U+2066…U+2069).
//   PLAYWRIGHT_MODULE=... node tests/stage6b-bidi.mjs      (from apps/admin, after a build)
import { ALL_ROUTES, browser, context, open, shutdown } from "./stage6b-harness.mjs";

const findings = [];
for (const [role, width] of [["owner", 1440], ["owner", 390]]) {
  const ctx = await context(role, { viewport: { width, height: 900 }, isMobile: width < 1024, hasTouch: width < 1024 }, "light");
  for (const path of ALL_ROUTES) {
    const tab = await open(ctx, path, []);
    const found = await tab.evaluate(() => {
      const RTL = /[\u0600-\u06FF]/;
      const ISOLATE = 'bdi, [dir="ltr"], [dir="auto"], code, kbd, input, textarea, select, script, style, svg';
      // Risky shapes (token-internal digits such as «7f3a» or «v2rayNG» are fine, and so is a
      // single «/», «:», «,» or «.» between two numbers, which bidi keeps as one number).
      const patterns = [
        [/(?:^|[\s(«])\d[\d.,]*\s+[A-Za-z]+/g, "number next to a Latin word"],
        [/\b\d[\d.,]*\s*(?:GiB|MiB|GB|MB|KB|TB|ms)\b/g, "number with a Latin unit"],
        [/[A-Za-z]+\s+\d[\d.,]*(?=[\s)»،؛.]|$)/g, "Latin word next to a number"],
        // «·» separates Persian phrases («صفحهٔ 1 از 1 · 2 مورد»), each read in order.
        [/\d\s*[×–—]\s*\d|\d\s+[/:-]\s*\d|\d\s*[/:-]\s+\d/g, "two numbers joined by a neutral"],
      ];
      // An element's own reading: its text and inline children; isolated children are opaque.
      const reading = (el) => [...el.childNodes].map((child) => {
        if (child.nodeType === 3) return child.nodeValue;
        if (child.nodeType !== 1) return "";
        if (child.matches(ISOLATE)) return " \u2066x\u2069 ";
        const display = getComputedStyle(child).display;
        return display.startsWith("inline") ? reading(child) : " | ";
      }).join("");
      const out = [];
      for (const el of document.body.querySelectorAll("*")) {
        if (el.closest(ISOLATE) || ![...el.childNodes].some((c) => c.nodeType === 3 && c.nodeValue.trim())) continue;
        if (getComputedStyle(el).display.startsWith("inline") && el.parentElement && getComputedStyle(el.parentElement).display.startsWith("inline")) continue;
        const box = el.getBoundingClientRect();
        if (!box.width || getComputedStyle(el).visibility === "hidden") continue;
        const text = reading(el).replace(/\u2066[^\u2069]*\u2069/g, " \u2066x\u2069 ");
        if (!RTL.test(text) && !RTL.test(el.closest("p, li, dd, td, div")?.textContent ?? "")) continue;
        for (const [pattern, why] of patterns) {
          for (const match of text.matchAll(pattern)) out.push(`${why}: «${text.slice(Math.max(0, match.index - 18), match.index + match[0].length + 18).replace(/\s+/g, " ").trim()}»`);
        }
      }
      return [...new Set(out)];
    });
    for (const line of found) findings.push(`${path} @${width}: ${line}`);
    await tab.close();
  }
  await ctx.close();
}
await browser.close();
shutdown();
const unique = [...new Set(findings)];
console.log(`${unique.length} bidi risks`);
for (const line of unique) console.log(line);
process.exit(unique.length ? 1 : 0);
