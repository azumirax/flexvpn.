// Payment amounts and mode-specific copy for the payment page (Stage 3D, spec §4.6).
// Logic and text only; the visual design lives in page.tsx, globals.css and DESIGN.md.
//
// Every amount comes from the backend's authoritative `payable_amount_rial` by exact integer
// and string arithmetic: the rial amount is primary, the toman equivalent is the same value
// divided by ten with any remainder kept as one decimal digit (never rounded away), and the
// copied value is the rial amount as plain ASCII digits with no separators or unit.
// Every visible digit is Latin 0-9 (owner decision, spec §1.4); never format with fa-IR.

const latin = new Intl.NumberFormat("en-US", { useGrouping: true, maximumFractionDigits: 0 });

/** Persian or Arabic-Indic digits in backend text shown as Latin 0-9; nothing else changes. */
export function latinDigits(text: string): string {
  return text.replace(/[\u06F0-\u06F9\u0660-\u0669]/g, (digit) => String((digit.charCodeAt(0) & 0xf) % 10));
}

/** Latin digits with thousands separators: «4,850,370». Integers only. */
export function grouped(value: number): string {
  return latin.format(value);
}

function checked(rial: number): number {
  // Safe integers only: every operation below is then exact (no floating-point rounding).
  if (!Number.isSafeInteger(rial) || rial <= 0) throw new RangeError("invalid payable amount");
  return rial;
}

/** The exact rial amount as banking apps expect it: ASCII digits only. */
export function rialCopyValue(rial: number): string {
  return checked(rial).toString(10);
}

/** «500,051» — Latin digits and thousands separators. */
export function rialText(rial: number): string {
  return latin.format(checked(rial));
}

/** «50,005.1» — the same amount in toman, with the rial remainder as one decimal digit. */
export function tomanText(rial: number): string {
  const value = checked(rial);
  const remainder = value % 10;
  const whole = (value - remainder) / 10;
  return remainder === 0 ? latin.format(whole) : `${latin.format(whole)}.${remainder}`;
}

export type AmountView = { rial: string; toman: string; copy: string };

export function amountView(rial: number): AmountView {
  return { rial: rialText(rial), toman: tomanText(rial), copy: rialCopyValue(rial) };
}

/** Like amountView, but an unusable amount hides the payment details instead of crashing. */
export function safeAmountView(rial: unknown): AmountView | null {
  try {
    return typeof rial === "number" ? amountView(rial) : null;
  } catch {
    return null;
  }
}

// Receipt uploads: images only (spec §4.5); the backend enforces the same list.
export const RECEIPT_ACCEPT = "image/png,image/jpeg";
export const RECEIPT_HINT = "تصویر رسید (JPG یا PNG)";

export type StatusCopy = { title: string; note: string };

export type SubmittedCopy = StatusCopy & { reassurance: string; pill: string };

/** After a receipt: «پرداخت شما ثبت شد» with the mode-appropriate status line. */
export function submittedCopy(manual: boolean): SubmittedCopy {
  return {
    title: "پرداخت شما ثبت شد",
    note: manual
      ? "رسیدت برای بررسی به مدیر رسید. نتیجه رو توی ربات بهت خبر می‌دیم؛"
      : "رسیدت ثبت شد. پرداختت الان در حال بررسیه. نتیجه رو توی ربات بهت خبر می‌دیم؛",
    reassurance: "لازم نیست دوباره واریز کنی.",
    pill: manual ? "در انتظار بررسی دستی" : "در حال بررسی پرداخت",
  };
}

export type WarningPoint = { lead: string; detail: string };

/**
 * The exact-amount warning before payment. Manual verification promises neither automation
 * nor approval: the receipt goes to an admin, the bot reports the result, either way.
 */
export function exactAmountWarning(manual: boolean): WarningPoint {
  return {
    lead: "دقیقاً همین مبلغ رو واریز کن.",
    detail: manual
      ? "بعد رسیدت رو همین‌جا بفرست تا مدیر واریزت رو بررسی کنه. نتیجه رو توی ربات بهت خبر می‌دیم؛ تأییدش از قبل تضمینی نیست."
      : "رُندش نکن؛ حتی چند ریال اختلاف، تأیید رو به بررسی دستی می‌بره.",
  };
}

export const MANUAL_NOTE =
  "این پرداخت دستی بررسی می‌شه. بعد از واریز مبلغ دقیق، رسیدت رو همین‌جا بفرست تا مدیر بررسیش کنه.";

export const BACK_TO_BOT = "برگشت به ربات";
