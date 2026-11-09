// Stage 3D: rial primary, toman secondary and the copied value all come from one
// payable_amount_rial by exact integer/string arithmetic (spec §4.6). Every visible digit is
// Latin 0-9 (spec §1.4, Issue #89). Synthetic amounts only.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  ACK_LABEL,
  MANUAL_NOTE,
  RECEIPT_ACCEPT,
  WARNING_TITLE,
  amountView,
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

// After a receipt (owner wording, spec §1.4): recorded and under review, result in the bot,
// never approval, never automatic, never a second transfer. Same for manual and SMS review.
{
  const copy = submittedCopy();
  assert.equal(copy.title, "رسیدت با موفقیت ثبت شد");
  assert.equal(copy.pill, "در انتظار بررسی پرداخت");
  assert.equal(copy.note, "رسیدت رو دریافت کردیم و پرداختت در حال بررسیه.");
  assert.equal(
    copy.reassurance,
    "وضعیت پرداختت از همین صفحه قابل پیگیریه و به‌محض مشخص شدن نتیجه، توی ربات هم بهت اطلاع می‌دیم.",
  );
  // The result-in-the-bot promise is made once, not repeated in the sentence before it.
  assert.doesNotMatch(copy.note, /ربات/);
  assert.doesNotMatch(`${copy.title} ${copy.note} ${copy.reassurance} ${copy.pill}`, /خودکار|تأیید شد|تأیید می‌شه|تضمین/);
}

// Pre-payment warning (Issue #89 §3): owner title, four points, confirmation label. Manual mode
// adds the admin review note; nothing promises approval.
assert.equal(WARNING_TITLE, "قبل از واریز، این نکته‌ها رو بخون");
assert.equal(ACK_LABEL, "خوندم، متوجه شدم");
assert.match(MANUAL_NOTE, /مدیر/);
assert.match(MANUAL_NOTE, /رسید/);
assert.match(MANUAL_NOTE, /ربات/);
assert.doesNotMatch(MANUAL_NOTE, /خودکار|تأیید می‌شه|تأیید می‌شود/);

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
// The four points as the customer reads them (markup removed), in order.
const sheet = page.slice(page.indexOf('<ul>', page.indexOf("WARNING_TITLE}")), page.indexOf("</ul>", page.indexOf("WARNING_TITLE}")));
const points = [...sheet.matchAll(/<li>([\s\S]*?)<\/li>/g)].map((m) =>
  m[1].replace(/\{" "\}/g, " ").replace(/<[^>]+>/g, "").replace(/\s+/g, " ").trim(),
);
assert.deepEqual(points, [
  "برای اینکه پرداختت راحت‌تر بررسی بشه، مبلغ رو دقیقاً همون‌طور که نوشته شده واریز کن.",
  "اگه مبلغ متفاوت باشه، بررسی ممکنه تا 24 ساعت زمان ببره.",
  "بعد از واریز، عکس رسید رو همین‌جا بفرست. رسیدت ثبت می‌شه و نتیجه بررسی رو توی ربات بهت خبر می‌دیم.",
  "ارسال رسید به معنی تأیید نهایی نیست. بعد از تموم‌شدن مهلت هم به این کارت واریز نکن.",
]);
assert.ok(sheet.includes("<bdi>24</bdi>"), "24 is an LTR island");
assert.match(page, /\{busy \? "یه لحظه…" : ACK_LABEL\}/);
// Customer copy never asks for a second transfer to settle an existing payment.
assert.doesNotMatch(page, /دوباره پرداخت کن|دوباره واریز کن(?!ی)/);

assert.match(page, /destination_copy_value: latinDigits\(/);

console.log("payment amounts and copy: ok");
