// Stage 6B design screenshots (optional, local). Synthetic data only.
//   SHOTS=/tmp/gate PLAYWRIGHT_MODULE=... node tests/stage6b-gate.mjs   (from apps/admin, after a build)
import { browser, context, open, overflow, shutdown, SHOTS, UUID } from "./stage6b-harness.mjs";

// ---------------------------------------------------------------- Stage 6B design gate
// Representative screens for the owner's visual approval (Issue #89): Mission Control, payment
// review + decision, customer profile, one complex form (banks and cards) and one settings page.
// Synthetic data only; screenshots at mobile and desktop widths, light and dark.
//   SHOTS=/tmp/gate PLAYWRIGHT_MODULE=... node tests/stage6b-gate.mjs
const GATE = [
  ["home", "/"],
  ["payments", "/payments"],
  ["payment-detail", `/payments/${UUID(31)}`],
  ["customer", `/customers/${UUID(1)}`],
  ["banks", "/banks"],
  ["settings", "/wallet-settings"],
];
const SIZES = [["m", 390, 844], ["d", 1440, 900]];
const errors = [];
for (const theme of (process.env.THEMES ?? "light,dark").split(",")) {
  for (const [tag, width, height] of SIZES) {
    const ctx = await context("owner", { viewport: { width, height }, isMobile: width < 768, hasTouch: width < 768, deviceScaleFactor: 1 }, theme);
    for (const [name, path] of GATE) {
      const tab = await open(ctx, path, errors);
      const wide = await overflow(tab);
      if (wide.overflow > 0 && process.env.DEBUG_WIDE) console.log(await tab.evaluate(() => [...document.querySelectorAll("main *")].filter((el) => el.getBoundingClientRect().width > document.documentElement.clientWidth + 1).slice(0, 8).map((el) => `${el.tagName}.${el.className} w=${Math.round(el.getBoundingClientRect().width)}`).join("\n")));
      if (wide.overflow > 0) errors.push(`${path} @${width}px overflows by ${wide.overflow}px: ${wide.offenders.join(" | ")}`);
      await tab.screenshot({ path: `${SHOTS}/${name}-${tag}-${theme}.png`, fullPage: process.env.FULL === "1" });
      await tab.close();
    }
    await ctx.close();
  }
}
await browser.close();
shutdown();
console.log(errors.length ? `console errors:\n${errors.join("\n")}` : "gate screenshots written, no console errors");
process.exit(0);
