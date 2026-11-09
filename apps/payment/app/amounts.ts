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

/**
 * After a receipt (owner wording, spec §1.4): the receipt is recorded and under review, the bot
 * reports the result. The same for manual and SMS-assisted review: it never claims approval,
 * never promises an automatic one and never asks for a second transfer.
 */
export function submittedCopy(): SubmittedCopy {
  return {
    title: "رسیدت با موفقیت ثبت شد",
    note: "رسیدت رو دریافت کردیم و پرداختت در حال بررسیه. وقتی نتیجه مشخص بشه، توی ربات بهت خبر می‌دیم.",
    reassurance: "خیالت راحت، برای پیگیری این پرداخت لازم نیست دوباره واریز کنی.",
    pill: "در انتظار بررسی پرداخت",
  };
}

// Pre-payment warning (Issue #89 §3); its four points are in page.tsx (they carry markup).
export const WARNING_TITLE = "قبل از واریز، این نکته‌ها رو بخون";
export const ACK_LABEL = "خوندم، متوجه شدم";

// Manual mode: an admin reviews the receipt; the result, either way, comes in the bot.
export const MANUAL_NOTE =
  "این پرداخت رو مدیر دستی بررسی می‌کنه. بعد از واریز مبلغ دقیق، عکس رسیدت رو همین‌جا بفرست؛ نتیجه رو توی ربات بهت خبر می‌دیم.";

export const BACK_TO_BOT = "برگشت به ربات";
