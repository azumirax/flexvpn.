// Display labels for backend vocabularies.

export const SERVICE_STATES: Record<string, string> = {
  provisioning: "در حال ساخت", on_hold: "در انتظار اولین اتصال", active: "فعال",
  expired: "منقضی", disabled: "غیرفعال", error: "خطا",
};
export const SERVICE_KINDS: Record<string, string> = { paid: "پولی", trial: "تست" };
export const OPERATIONS: Record<string, string> = {
  provision: "در حال ساخت", renew: "در حال تمدید", disable: "در حال غیرفعال‌سازی",
  enable: "در حال فعال‌سازی", rotate_link: "در حال تعویض لینک",
};
export const AVAILABILITY: Record<string, string> = { available: "در دسترس", disabled: "غیرفعال", archived: "بایگانی‌شده" };
export const STALE_AFTER_MS = 24 * 3600 * 1000;

export function label(table: Record<string, string>, key: string | null | undefined): string {
  return key ? (table[key] ?? key) : "—";
}

// A date and time read as one left-to-right unit inside right-to-left text (bidi isolate), so the
// comma and the two numbers never reorder.
export function isolate(text: string): string {
  return `\u2066${text}\u2069`;
}
const ltr = isolate;

// «64 / 1000», «12 / 0»: a pair of numbers read as one left-to-right unit inside Persian text
// (without the isolate, bidi shows «1000 / 64»).
export function ratio(part: number, whole: number): string {
  return isolate(`${part.toLocaleString("fa-IR-u-nu-latn")} / ${whole.toLocaleString("fa-IR-u-nu-latn")}`);
}

export function dateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? "—" : ltr(date.toLocaleString("fa-IR-u-nu-latn"));
}

// Seconds and an explicit Tehran zone, for connectivity observations (#44).
export function tehranTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.valueOf())) return "—";
  return ltr(date.toLocaleString("fa-IR-u-nu-latn", {
    timeZone: "Asia/Tehran", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
  }));
}

// Provider Group data is cached; stale data may be displayed but never authorizes provisioning.
export function isStale(verifiedAt: string | null | undefined, now = Date.now()): boolean {
  if (!verifiedAt) return true;
  const time = new Date(verifiedAt).valueOf();
  return Number.isNaN(time) || now - time > STALE_AFTER_MS;
}

export function telegramLabel(username: string | null | undefined, telegramId: number | null | undefined): string {
  if (username) return `@${username}`;
  return telegramId ? String(telegramId) : "—";
}

// Spec §1.4 / Issue #89: every visible digit is ASCII 0-9, including digits inside admin-typed
// names, customer text and backend messages. Display only: stored values are never rewritten.
// Persian (U+06F0–06F9) and Arabic-Indic (U+0660–0669) digits become 0-9; the Arabic thousands
// and decimal separators between digits become «,» and «.».
const ARABIC_THOUSANDS = new RegExp(`(\\d)${String.fromCharCode(0x66c)}(?=\\d)`, "g");
const ARABIC_DECIMAL = new RegExp(`(\\d)${String.fromCharCode(0x66b)}(?=\\d)`, "g");
const NON_LATIN_DIGIT = /[۰-۹٠-٩]/g;
export function latinDigits(text: string): string {
  if (!/[۰-۹٠-٩٫٬]/.test(text)) return text;
  return text
    .replace(NON_LATIN_DIGIT, (digit) => String((digit.charCodeAt(0) & 0xf) % 10))
    .replace(ARABIC_THOUSANDS, "$1,")
    .replace(ARABIC_DECIMAL, "$1.");
}
