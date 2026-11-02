// Stage 3D: rial primary, toman secondary and the copied value all come from one
// payable_amount_rial by exact integer/string arithmetic (spec §4.6). Synthetic amounts only.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  RECEIPT_ACCEPT,
  amountView,
  exactAmountWarning,
  rialCopyValue,
  safeAmountView,
  submittedCopy,
  tomanText,
} from "../app/amounts.ts";

const ascii = (text) => text.replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d))).replace(/[٬,]/g, "").replace("٫", ".");

// Uplifted amounts as the quote produces them: whole toman and a rial remainder.
for (const [rial, toman] of [
  [500_050, "50005"],
  [500_051, "50005.1"],
  [10_000_009, "1000000.9"],
  [15_000, "1500"],
  [1, "0.1"],
  [9_007_199_254_740_991, "900719925474099.1"],
]) {
  const view = amountView(rial);
  // Copied = expected: plain ASCII digits, no separators, unit, spaces or Persian digits.
  assert.equal(view.copy, String(rial));
  assert.match(view.copy, /^[0-9]+$/);
  // Displayed rial = copied after normalising Persian digits and separators.
  assert.equal(ascii(view.rial), String(rial));
  // The toman line is the same value divided by ten; the remainder is never rounded away.
  assert.equal(ascii(view.toman), toman);
  assert.equal(ascii(tomanText(rial)), toman);
}
assert.equal(amountView(500_051).rial, "۵۰۰٬۰۵۱");
assert.equal(amountView(500_051).toman, "۵۰٬۰۰۵٫۱");
for (const bad of [0, -10, 1.5, Number.NaN, 2 ** 53]) {
  assert.throws(() => rialCopyValue(bad), RangeError);
  assert.equal(safeAmountView(bad), null);
}
assert.equal(safeAmountView("500051"), null);

// Manual verification never promises automatic approval; both modes confirm the receipt.
assert.doesNotMatch(exactAmountWarning(true), /خودکار|اختلاف/);
assert.match(exactAmountWarning(false), /ریال/);
for (const manual of [true, false]) {
  const copy = submittedCopy(manual);
  assert.equal(copy.title, "پرداخت شما ثبت شد");
  assert.doesNotMatch(copy.note, /خودکار/);
}
assert.match(submittedCopy(true).note, /دستی/);
assert.equal(RECEIPT_ACCEPT, "image/png,image/jpeg");

// The page uses only payable_amount_rial for amounts and never shows a PDF upload option.
const page = readFileSync(new URL("../app/page.tsx", import.meta.url), "utf8");
assert.doesNotMatch(page, /toman_copy_value|exact_amount_toman|application\/pdf|PDF/);
assert.match(page, /safeAmountView\(checkout\.payable_amount_rial\)/);
assert.match(page, /copy\(amount\.copy, "مبلغ"\)/);
assert.match(page, /برگشت به ربات|BACK_TO_BOT/);

console.log("payment amounts and copy: ok");
