// Issue #89: the customer never sees the project's internal name. A valid configured brand is
// shown; a missing, failed, invalid or internal (backend default) brand gives «پرداخت».
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  PAYMENT_FALLBACK_BRAND,
  customerBrand,
  displayBrand,
  fetchCustomerBrand,
  isInternalBrand,
  paymentTitle,
} from "../app/brand-name.ts";

assert.equal(PAYMENT_FALLBACK_BRAND, "پرداخت");

// Valid custom brands are kept as configured (Persian, Latin, ZWNJ, digits shown as Latin).
assert.equal(customerBrand("پرواز"), "پرواز");
assert.equal(customerBrand("  Azumi   VPN "), "Azumi VPN");
assert.equal(customerBrand("نت‌یار"), "نت‌یار");
assert.equal(customerBrand("وی‌پی‌ان ۳۶۰"), "وی‌پی‌ان 360");
assert.equal(customerBrand("FlexiNet"), "FlexiNet"); // a real brand that merely starts with "Flex"
assert.equal(customerBrand("Reflex"), "Reflex");

// Internal project names (and the backend's default brand) are never shown.
const INTERNAL = ["Flex" + "VPN", "FLEX" + "VPN", "flex vpn", "Flex", "Flex-VPN", "Flex.VPN", "Flex OS", "Flex 360", "فلکس", "فلکس وی‌پی‌ان"];
for (const name of INTERNAL) {
  assert.ok(isInternalBrand(name), name);
  assert.equal(customerBrand(name), null, name);
  assert.equal(displayBrand(name), "پرداخت", name);
}

// Missing or invalid values.
for (const bad of [undefined, null, "", "   ", 42, {}, [], "x".repeat(65), "!!!", "a\u0000b", "a‮b"]) {
  assert.equal(customerBrand(bad), null, JSON.stringify(bad));
  assert.equal(displayBrand(bad), "پرداخت");
}

// Page title: «پرداخت <brand>», or just «پرداخت».
assert.equal(paymentTitle("پرواز"), "پرداخت پرواز");
assert.equal(paymentTitle(null), "پرداخت");

// GET /public/brand through the server helper's fetch path.
const url = () => new URL("http://backend.test/public/brand");
const answer = (body, ok = true) => async () => ({ ok, json: async () => body });
assert.equal(await fetchCustomerBrand(answer({ name: "پرواز", wordmark: "" }), url), "پرواز");
// Unconfigured installation: the backend answers with its internal default.
assert.equal(await fetchCustomerBrand(answer({ name: "Flex" + "VPN", wordmark: "FLEX" + "VPN" }), url), null);
assert.equal(await fetchCustomerBrand(answer({}), url), null); // missing name
assert.equal(await fetchCustomerBrand(answer({ name: "" }), url), null);
assert.equal(await fetchCustomerBrand(answer(null), url), null);
assert.equal(await fetchCustomerBrand(answer("Brand"), url), null);
assert.equal(await fetchCustomerBrand(answer({ name: "پرواز" }, false), url), null); // HTTP error
assert.equal(await fetchCustomerBrand(async () => { throw new TypeError("network"); }, url), null);
assert.equal(
  await fetchCustomerBrand(async () => ({ ok: true, json: async () => { throw new SyntaxError("bad json"); } }), url),
  null,
);
assert.equal(await fetchCustomerBrand(answer({ name: "پرواز" }), () => { throw new Error("not configured"); }), null);

// Metadata and UI use only these helpers; no internal-name fallback remains anywhere visible.
const source = (file) => readFileSync(new URL(`../app/${file}`, import.meta.url), "utf8");
assert.match(source("layout.tsx"), /title: paymentTitle\(await brandName\(\)\)/);
assert.match(source("brand.ts"), /fetchCustomerBrand\(/);
assert.match(source("page.tsx"), /displayBrand\(checkout\?\.brand_name\)/);
const internal = /Flex\s*VPN|FLEXVPN|\bFlex\b|فلکس/;
for (const file of ["brand.ts", "layout.tsx", "page.tsx", "amounts.ts", "signal.tsx", "deadline.ts"]) {
  const code = source(file).split("\n").filter((line) => !/^\s*(\/\/|\*|\/\*)/.test(line)).join("\n");
  assert.doesNotMatch(code, internal, file);
}

console.log("payment brand: ok");
