// Stage 3D: rial primary, toman secondary and the copied value all come from one
// payable_amount_rial by exact integer/string arithmetic (spec §4.6). Every visible digit is
// Latin 0-9 (spec §1.4, Issue #89). Synthetic amounts only.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  RECEIPT_ACCEPT,
  amountView,
  exactAmountWarning,
  grouped,
  latinDigits,
  rialCopyValue,
  safeAmountView,
  submittedCopy,
  tomanText,
} from "../app/amounts.ts";

// Displayed amounts: Latin digits, "," thousands separators and "." for a fractional toman.
const NON_LATIN_DIGIT = /[\u0660-\u0669\u06F0-\u06F9٬٫]/;
const ascii = (text) => {
  assert.doesNotMatch(text, NON_LATIN_DIGIT);
  assert.match(text, /^[0-9]{1,3}(,[0-9]{3})*(\.[0-9])?$/);
  return text.replace(/,/g, "");
};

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
assert.equal(amountView(500_051).rial, "500,051");
assert.equal(amountView(500_051).toman, "50,005.1");
assert.equal(amountView(4_850_370).rial, "4,850,370");
assert.equal(amountView(4_850_370).toman, "485,037");
assert.equal(amountView(4_850_370).copy, "4850370");
assert.equal(grouped(1234), "1,234");
for (const bad of [0, -10, 1.5, Number.NaN, 2 ** 53]) {
  assert.throws(() => rialCopyValue(bad), RangeError);
  assert.equal(safeAmountView(bad), null);
}
assert.equal(safeAmountView("500051"), null);

// Manual verification never promises automatic approval; both modes confirm the receipt.
const warningText = (manual) => {
  const { lead, detail } = exactAmountWarning(manual);
  return `${lead} ${detail}`;
};
assert.doesNotMatch(warningText(true), /خودکار|اختلاف/);
assert.match(warningText(false), /ریال/);
for (const manual of [true, false]) {
  assert.match(exactAmountWarning(manual).lead, /دقیقاً همین مبلغ/);
  const copy = submittedCopy(manual);
  assert.equal(copy.title, "پرداخت شما ثبت شد");
  assert.doesNotMatch(`${copy.note} ${copy.reassurance} ${copy.pill}`, /خودکار/);
  assert.match(copy.reassurance, /لازم نیست دوباره واریز کنی/);
}
assert.match(`${submittedCopy(true).note} ${submittedCopy(true).pill}`, /دستی|مدیر/);

// Manual mode (Issue #89): exact amount, send the receipt, an admin reviews, the bot reports
// the result, and approval is not promised. Neither mode claims the payment «will be approved».
{
  const { lead, detail } = exactAmountWarning(true);
  assert.match(lead, /دقیقاً همین مبلغ رو واریز کن/);
  assert.match(detail, /رسید/);
  assert.match(detail, /مدیر/);
  assert.match(detail, /بررسی/);
  assert.match(detail, /ربات/);
  assert.match(detail, /تضمینی نیست/);
}
for (const manual of [true, false]) {
  assert.doesNotMatch(warningText(manual), /تأیید می‌شه|تأیید می‌شود|تأیید میشه|حتماً/);
}

// Backend text shown with Latin digits; nothing but digit shapes changes.
assert.equal(latinDigits("بانک ۱۲۳ و ٤٥٦"), "بانک 123 و 456");
assert.equal(latinDigits("۶۱۰۴۳۳۸۹۱۲۰۶۷۷۴۵"), "6104338912067745");
assert.equal(latinDigits("no digits"), "no digits");
assert.equal(RECEIPT_ACCEPT, "image/png,image/jpeg");

// The page uses only payable_amount_rial for amounts and never shows a PDF upload option.
const page = readFileSync(new URL("../app/page.tsx", import.meta.url), "utf8");
assert.doesNotMatch(page, /toman_copy_value|exact_amount_toman|application\/pdf|PDF/);
assert.match(page, /safeAmountView\(checkout\.payable_amount_rial\)/);
assert.match(page, /copy\(amount\.copy, "مبلغ"\)/);
assert.match(page, /برگشت به ربات|BACK_TO_BOT/);
// The card number is copied as the raw destination value, never the grouped display.
assert.match(page, /copy\(checkout\.destination_copy_value, "شماره کارت"\)/);

// Latin digits only (spec §1.4): no Persian/Arabic digits and no fa-IR formatting in any
// customer-visible source of the payment page.
for (const file of ["page.tsx", "amounts.ts", "signal.tsx", "layout.tsx"]) {
  const source = readFileSync(new URL(`../app/${file}`, import.meta.url), "utf8");
  assert.doesNotMatch(source, NON_LATIN_DIGIT, file);
  assert.doesNotMatch(source.replace(/^\s*\/\/.*$/gm, ""), /fa-IR/, file);
}

// The pre-payment warning: modal over an inert page, all four points, and the button waits for
// the server's remaining time (aria-disabled, never a client-only gate).
assert.match(page, /role="dialog" aria-modal="true"/);
assert.match(page, /inert=\{gate\}/);
assert.match(page, /setReadLeft\(next\.acknowledgement\.remaining_seconds\)/);
assert.match(page, /aria-disabled=\{waiting \|\| busy\}/);
for (const point of ["warning.lead", "<bdi>24</bdi>", "رسید به‌تنهایی تأیید پرداخت نیست", "دیگه به این کارت واریز نکن"]) {
  assert.ok(page.includes(point), point);
}

assert.match(page, /destination_copy_value: latinDigits\(/);

console.log("payment amounts and copy: ok");
