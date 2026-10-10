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

// Exact display: a rial amount that is not a whole toman keeps its one fractional digit.
export function formatTomanExact(rials: number): string {
  const sign = rials < 0 ? "-" : "";
  const value = Math.abs(rials);
  const whole = Math.floor(value / 10).toLocaleString("fa-IR");
  const fraction = value % 10;
  return `${sign}${whole}${fraction ? `٫${fraction.toLocaleString("fa-IR")}` : ""} تومان`;
}

// Tomans with at most one fractional digit (an exact rial) → integer rials, without floats.
export function exactTomanToRials(input: string): number | null {
  const text = normalizeDigits(input).replace("٫", ".");
  const match = /^(\d{1,15})(?:\.(\d))?$/.exec(text);
  if (!match) return null;
  const rials = Number(match[1]) * 10 + Number(match[2] ?? "0");
  return Number.isSafeInteger(rials) && rials > 0 ? rials : null;
}

// Whole tomans as an integer (the backend multiplies by 10 exactly once).
export function wholeToman(input: string, { allowZero = false } = {}): number | null {
  const rials = tomanToRials(input, { allowZero });
  return rials === null ? null : rials / 10;
}

// Percent with up to two decimals ↔ integer basis points (100 bps = 1 %).
export function percentToBps(input: string, max = 10_000): number | null {
  const text = normalizeDigits(input).replace("٫", ".");
  const match = /^(\d{1,3})(?:\.(\d{1,2}))?$/.exec(text);
  if (!match) return null;
  const bps = Number(match[1]) * 100 + Number((match[2] ?? "").padEnd(2, "0"));
  return bps <= max ? bps : null;
}

export function bpsToPercent(bps: number): string {
  const whole = Math.floor(bps / 100);
  const fraction = bps % 100;
  return fraction ? `${whole}.${String(fraction).padStart(2, "0").replace(/0$/, "")}` : String(whole);
}
