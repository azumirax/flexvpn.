// Payment amounts and mode-specific copy for the payment page (Stage 3D, spec §4.6).
// Logic and text only; Stage 6 owns the visual design.
//
// Every amount comes from the backend's authoritative `payable_amount_rial` by exact integer
// and string arithmetic: the rial amount is primary, the toman equivalent is the same value
// divided by ten with any remainder kept as one decimal digit (never rounded away), and the
// copied value is the rial amount as plain ASCII digits with no separators or unit.

const persian = new Intl.NumberFormat("fa-IR", { useGrouping: true, maximumFractionDigits: 0 });

function checked(rial: number): number {
  // Safe integers only: every operation below is then exact (no floating-point rounding).
  if (!Number.isSafeInteger(rial) || rial <= 0) throw new RangeError("invalid payable amount");
  return rial;
}

/** The exact rial amount as banking apps expect it: ASCII digits only. */
export function rialCopyValue(rial: number): string {
  return checked(rial).toString(10);
}

/** «۵۰۰٬۰۵۱» — Persian digits and thousands separators. */
export function rialText(rial: number): string {
  return persian.format(checked(rial));
}

/** «۵۰٬۰۰۵٫۱» — the same amount in toman, with the rial remainder as one decimal digit. */
export function tomanText(rial: number): string {
  const value = checked(rial);
  const remainder = value % 10;
  const whole = (value - remainder) / 10;
  return remainder === 0 ? persian.format(whole) : `${persian.format(whole)}٫${persian.format(remainder)}`;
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

/** After a receipt: «پرداخت شما ثبت شد» with the mode-appropriate status line. */
export function submittedCopy(manual: boolean): StatusCopy {
  return {
    title: "پرداخت شما ثبت شد",
    note: manual
      ? "رسید شما برای بررسی به مدیر ارسال شد. وضعیت: در انتظار بررسی دستی. نتیجه را در ربات اطلاع می‌دهیم؛ نیازی به پرداخت دوباره نیست."
      : "رسید شما دریافت شد. وضعیت: در حال بررسی پرداخت. نتیجه را در ربات اطلاع می‌دهیم؛ نیازی به پرداخت دوباره نیست.",
  };
}

/** The exact-amount warning before payment; manual verification never promises automation. */
export function exactAmountWarning(manual: boolean): string {
  return manual
    ? "فقط مبلغ دقیق نمایش‌داده‌شده را واریز کنید؛ پرداخت پس از بررسی رسید توسط مدیر تأیید می‌شود."
    : "فقط مبلغ دقیق نمایش‌داده‌شده را واریز کنید؛ حتی چند ریال اختلاف، تأیید را به بررسی دستی می‌برد.";
}

export const MANUAL_NOTE =
  "این پرداخت نیازمند بررسی دستی است. پس از واریز مبلغ دقیق، رسید را همین‌جا بفرستید تا مدیر آن را بررسی کند.";

export const BACK_TO_BOT = "برگشت به ربات";
