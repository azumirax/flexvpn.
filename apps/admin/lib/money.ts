// Money and size helpers. Backend money is integer RIALS; admins type TOMANS (1 toman = 10 rials).
// Integer-only arithmetic: no floating point ever touches a price.

const MAX_RIALS = 9_007_199_254_740_991; // Number.MAX_SAFE_INTEGER: larger values lose precision
const DIGITS: Record<string, string> = {};
"۰۱۲۳۴۵۶۷۸۹".split("").forEach((digit, index) => (DIGITS[digit] = String(index)));
"٠١٢٣٤٥٦٧٨٩".split("").forEach((digit, index) => (DIGITS[digit] = String(index)));

export function normalizeDigits(value: string): string {
  return value.replace(/[۰-۹٠-٩]/g, (digit) => DIGITS[digit]).replace(/[,٬،\s]/g, "");
}

// Whole tomans → rials (×10, exactly once). Returns null for empty, fractional, negative, or unsafe input.
export function tomanToRials(input: string, { allowZero = false } = {}): number | null {
  const text = normalizeDigits(input);
  if (!/^\d{1,16}$/.test(text)) return null;
  const tomans = Number(text);
  const rials = tomans * 10;
  if (!Number.isSafeInteger(rials) || rials > MAX_RIALS) return null;
  if (!allowZero && rials === 0) return null;
  return rials;
}

export function rialsToToman(rials: number): number {
  return Math.floor(rials / 10);
}

export function formatToman(rials: number): string {
  const tomans = Math.floor(rials / 10);
  return `${tomans.toLocaleString("fa-IR")} تومان`;
}

const GB = 1_000_000_000; // decimal GB, as used for customer display and cost-per-GB

// Decimal GB (up to 3 fraction digits) → integer bytes.
export function gbToBytes(input: string): number | null {
  const text = normalizeDigits(input).replace("٫", ".");
  const match = /^(\d{1,9})(?:\.(\d{1,3}))?$/.exec(text);
  if (!match) return null;
  const fraction = (match[2] ?? "").padEnd(3, "0");
  const bytes = Number(match[1]) * GB + Number(fraction) * (GB / 1000);
  return Number.isSafeInteger(bytes) && bytes > 0 ? bytes : null;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "—";
  const gb = bytes / GB;
  if (gb >= 0.1) return `${Number(gb.toFixed(2)).toLocaleString("fa-IR")} گیگابایت`;
  return `${Math.round(bytes / 1_000_000).toLocaleString("fa-IR")} مگابایت`;
}

export function positiveInt(input: string, max = 2 ** 31 - 1): number | null {
  const text = normalizeDigits(input);
  if (!/^\d{1,10}$/.test(text)) return null;
  const value = Number(text);
  return value > 0 && value <= max ? value : null;
}

export function nonNegativeInt(input: string, max = 2 ** 31 - 1): number | null {
  const text = normalizeDigits(input);
  if (!/^\d{1,10}$/.test(text)) return null;
  const value = Number(text);
  return value <= max ? value : null;
}

// Duration for TestOffers is stored in seconds; admins enter hours or days.
export function durationToSeconds(amount: string, unit: "hour" | "day"): number | null {
  const value = positiveInt(amount, 10_000);
  if (value === null) return null;
  const seconds = value * (unit === "hour" ? 3600 : 86400);
  return seconds <= 2 ** 31 - 1 ? seconds : null;
}

export function formatDuration(seconds: number): string {
  if (seconds % 86400 === 0) return `${(seconds / 86400).toLocaleString("fa-IR")} روز`;
  if (seconds % 3600 === 0) return `${(seconds / 3600).toLocaleString("fa-IR")} ساعت`;
  return `${Math.round(seconds / 60).toLocaleString("fa-IR")} دقیقه`;
}
