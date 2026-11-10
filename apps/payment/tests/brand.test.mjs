// Issue #89 / Issue #93: the customer never sees the project's internal name, in any spelling or
// as part of a name. A valid configured brand is shown; a missing, failed, invalid or internal
// brand gives «پرداخت».
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  PAYMENT_FALLBACK_BRAND,
  containsInternalName,
  customerBrand,
  displayBrand,
  fetchCustomerBrand,
  isInternalBrand,
  paymentTitle,
  visibleText,
} from "../app/brand-name.ts";

assert.equal(PAYMENT_FALLBACK_BRAND, "پرداخت");

// Valid custom brands are kept as configured (Persian, Latin, ZWNJ, digits shown as Latin).
assert.equal(customerBrand("پرواز"), "پرواز");
assert.equal(customerBrand("  Azumi   VPN "), "Azumi VPN");
assert.equal(customerBrand("نت‌یار"), "نت‌یار");
assert.equal(customerBrand("وی‌پی‌ان ۳۶۰"), "وی‌پی‌ان 360");
// Issue #93 supersedes the Issue #89 exact-name rule: a brand that contains the internal name as
// a fragment is not shown either (the backend refuses to save one).
assert.equal(customerBrand("FlexiNet"), null);
assert.equal(customerBrand("Reflex"), null);

// Internal project names (and the backend's default brand) are never shown.
const INTERNAL = [
  "Flex" + "VPN", "FLEX" + "VPN", "flex vpn", "Flex", "Flex-VPN", "Flex.VPN", "Flex OS", "Flex 360", "\u0641\u0644\u06a9\u0633",
  "\u0641\u0644\u06a9\u0633 \u0648\u06cc\u200c\u067e\u06cc\u200c\u0627\u0646", "Flex" + "VPN Pro", "\uff26\uff4c\uff45\uff58", "Fl\u0435x", "f.l.e.x",
];
for (const name of INTERNAL) {
  assert.ok(isInternalBrand(name), name);
  assert.equal(customerBrand(name), null, name);
  assert.equal(displayBrand(name), "پرداخت", name);
}

// The same detector as the backend and the Admin (shared vectors, Issue #93).
const { vectors } = JSON.parse(readFileSync(new URL("../../../backend/tests/internal_name_vectors.json", import.meta.url), "utf8"));
assert.ok(vectors.length > 60);
for (const vector of vectors) {
  assert.equal(containsInternalName(vector.text), vector.word, vector.text);
  assert.equal(containsInternalName(vector.text, true), vector.strict, vector.text);
}

// A plan title from an older release is never shown with the internal name.
assert.equal(visibleText("پلن ماهانه"), "پلن ماهانه");
assert.equal(visibleText("Flex" + "VPN ماهانه"), "پرداخت");
assert.equal(visibleText(null), "پرداخت");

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
assert.match(source("page.tsx"), /visibleText\(checkout\.title\)/);
for (const file of ["brand.ts", "brand-name.ts", "layout.tsx", "page.tsx", "amounts.ts", "signal.tsx", "deadline.ts", "resume.ts"]) {
  const code = source(file).split("\n").filter((line) => !/^\s*(\/\/|\*|\/\*)/.test(line)).join("\n");
  assert.equal(containsInternalName(code.replace(/flexvpn-bot/g, " "), true), false, file); // flexvpn-bot: a sessionStorage key
}

console.log("payment brand: ok");
