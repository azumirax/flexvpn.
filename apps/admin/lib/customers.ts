// Customer list/query helpers shared by screens and tests (no framework imports).

export interface Customer {
  user_id: string;
  telegram_id: number;
  username: string | null;
  created_at: string;
  blocked: boolean;
  service_count: number;
  assigned_admin_id: string | null;
  assigned_admin_username: string | null;
}

export interface CustomerFilters {
  telegram: string;
  username: string;
  status: "" | "blocked" | "active";
  assignment: "" | "assigned" | "unassigned";
  page: number;
}

export const EMPTY_CUSTOMER_FILTERS: CustomerFilters = { telegram: "", username: "", status: "", assignment: "", page: 1 };

const PERSIAN_DIGITS = /[۰-۹٠-٩]/g;
function asciiDigits(value: string): string {
  return value.replace(PERSIAN_DIGITS, (digit) => String("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩".indexOf(digit) % 10)).trim();
}

// Returns null when a filter value is malformed, so no request is sent for it.
export function customerQuery(filters: CustomerFilters): string | null {
  const query = new URLSearchParams({ page: String(Math.max(1, Math.trunc(filters.page) || 1)), page_size: "25" });
  const telegram = asciiDigits(filters.telegram);
  if (telegram) {
    if (!/^\d{1,18}$/.test(telegram)) return null;
    query.set("telegram_id", telegram);
  }
  const username = filters.username.trim().replace(/^@/, "");
  if (username) {
    if (!/^\w{1,32}$/.test(username)) return null;
    query.set("username", username);
  }
  if (filters.status) query.set("blocked", String(filters.status === "blocked"));
  if (filters.assignment) query.set("assignment", filters.assignment);
  return query.toString();
}

// A numeric Telegram ID as a JSON-safe number, or null. Telegram IDs fit in 52 bits; anything
// above Number.MAX_SAFE_INTEGER would be silently rounded to a different ID by JSON/Number.
export function telegramIdValue(digits: string): number | null {
  if (!/^[1-9]\d{0,15}$/.test(digits)) return null;
  const value = Number(digits);
  return Number.isSafeInteger(value) ? value : null;
}
