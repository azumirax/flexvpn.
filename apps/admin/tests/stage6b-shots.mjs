// Stage 6B layout sweep (optional, local; Issue #89): every Admin page at the given widths and
// themes against the synthetic backend. Reports horizontal overflow and console errors per page
// and writes screenshots.
//   WIDTHS=320,360,375,390,430,1440 THEMES=light,dark SHOTS=/tmp/s PLAYWRIGHT_MODULE=... node tests/stage6b-shots.mjs
import { mkdirSync, writeFileSync } from "node:fs";

import { ALL_ROUTES, browser, context, open, overflow, shutdown } from "./stage6b-harness.mjs";

const widths = (process.env.WIDTHS ?? "390,1440").split(",").map(Number);
const themes = (process.env.THEMES ?? "light").split(",");
const only = process.env.ROUTES ? process.env.ROUTES.split(",") : null;
const out = process.env.SHOTS_DIR ?? process.env.SHOTS ?? "/tmp/stage6b-shots";
const take = process.env.NO_SHOTS !== "1";
mkdirSync(out, { recursive: true });
const problems = [];
const report = [];
for (const theme of themes) {
  for (const width of widths) {
    const phone = width < 1024;
    const ctx = await context(process.env.ROLE ?? "owner", { viewport: { width, height: phone ? 844 : 900 }, isMobile: phone, hasTouch: phone }, theme);
    for (const path of ALL_ROUTES.filter((route) => !only || only.some((prefix) => route === prefix || route.startsWith(`${prefix}/`)))) {
      const errors = [];
      const tab = await open(ctx, path, errors);
      const wide = await overflow(tab);
      if (wide.overflow > 0) problems.push(`${path} @${width} ${theme}: overflow ${wide.overflow}px ${wide.offenders.join(" | ")}`);
      for (const error of errors) problems.push(`${path} @${width} ${theme}: ${error}`);
      report.push({ path, width, theme, overflow: wide.overflow, errors: errors.length });
      if (take) {
        const name = `${path.replace(/\//g, "_") || "_"}-${width}-${theme}`;
        const height = await tab.evaluate(() => document.documentElement.scrollHeight);
        await tab.screenshot({ path: `${out}/${name}.png`, fullPage: phone, clip: phone ? { x: 0, y: 0, width, height: Math.min(height, 2600) } : undefined });
      }
      await tab.close();
    }
    await ctx.close();
  }
}
await browser.close();
shutdown();
writeFileSync(`${out}/report.json`, JSON.stringify(report, null, 1));
console.log(`${report.length} page renders; ${problems.length} problems`);
for (const line of problems) console.log(line.slice(0, 400));
process.exit(problems.length ? 1 : 0);
