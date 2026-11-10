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

// Traffic is integer bytes. PasarGuard shows limits in base 1024, so a "gig" sold from P5 Part 3
// on is one GiB (1 073 741 824 bytes); legacy versions keep decimal GB (10^9) and their bytes.
export const GIB = 1_073_741_824;
export const DECIMAL_GB = 1_000_000_000;
const MIB = 1_048_576;

// GiB (up to 3 fraction digits) → integer bytes, rounded half up to a whole byte.
export function gbToBytes(input: string): number | null {
  const text = normalizeDigits(input).replace("٫", ".");
  const match = /^(\d{1,6})(?:\.(\d{1,3}))?$/.exec(text);
  if (!match) return null;
  // Split so every intermediate stays an exact safe integer (≤ ~10^15).
  const fraction = Number((match[2] ?? "").padEnd(3, "0"));
  const bytes = Number(match[1]) * GIB + Math.floor((fraction * GIB + 500) / 1000);
  return Number.isSafeInteger(bytes) && bytes > 0 ? bytes : null;
}

// Bytes → GiB text for a form field ("" when not exactly representable with 3 decimals).
export function bytesToGb(bytes: number): string {
  const thousandths = Math.round((bytes * 1000) / GIB);
  const text = (thousandths / 1000).toFixed(3).replace(/\.?0+$/, "");
  return gbToBytes(text) === bytes ? text : "";
}

// A size reads as one left-to-right unit inside Persian text (bidi isolate, as dateTime does), so
// «0.47 GiB · 1 ساعت» never reorders into «1 ساعت GiB 0.47». Display only; form fields use
// bytesToGb().
export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "—";
  if (bytes === 0 || bytes >= GIB / 10) return `\u2066${Number((bytes / GIB).toFixed(2)).toLocaleString("fa-IR-u-nu-latn")} GiB\u2069`;
  return `\u2066${Math.round(bytes / MIB).toLocaleString("fa-IR-u-nu-latn")} MiB\u2069`;
}

// Unit label of a catalog version's commercial "gig" (legacy versions sold decimal GB).
export function unitLabel(unitBytes: number | undefined): string {
  return unitBytes === DECIMAL_GB ? "GB اعشاری (قدیمی)" : "GiB";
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
  if (seconds % 86400 === 0) return `${(seconds / 86400).toLocaleString("fa-IR-u-nu-latn")} روز`;
  if (seconds % 3600 === 0) return `${(seconds / 3600).toLocaleString("fa-IR-u-nu-latn")} ساعت`;
  if (seconds % 60 === 0) return `${(seconds / 60).toLocaleString("fa-IR-u-nu-latn")} دقیقه`;
  return `${seconds.toLocaleString("fa-IR-u-nu-latn")} ثانیه`;
}

// Exact display: a rial amount that is not a whole toman keeps its one fractional digit.
export function formatTomanExact(rials: number): string {
  const sign = rials < 0 ? "-" : "";
  const value = Math.abs(rials);
  const whole = Math.floor(value / 10).toLocaleString("fa-IR-u-nu-latn");
  const fraction = value % 10;
  return `${sign}${whole}${fraction ? `.${fraction.toLocaleString("fa-IR-u-nu-latn")}` : ""} تومان`;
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
