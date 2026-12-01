// Flex Spotlight: query classification, permission-filtered local index (pages, settings,
// navigational actions) and backend hit presentation. No framework imports; unit-tested.
// Search never executes an action: every entry only navigates to an authorized workflow.

import { canAccess, visibleRoutes, WORKSPACES, type IconKey } from "./routes.ts";

export type QueryKind = "empty" | "uuid" | "telegram_id" | "username" | "text";

const DIGIT_MAP: Record<string, string> = {};
"۰۱۲۳۴۵۶۷۸۹".split("").forEach((d, i) => (DIGIT_MAP[d] = String(i)));
"٠١٢٣٤٥٦٧٨٩".split("").forEach((d, i) => (DIGIT_MAP[d] = String(i)));

// Persian/Arabic digits → ASCII, Arabic ي/ك → Persian, whitespace collapsed.
export function normalizeQuery(raw: string): string {
  return raw
    .replace(/[۰-۹٠-٩]/g, (digit) => DIGIT_MAP[digit] ?? digit)
    .replace(/ي/g, "ی")
    .replace(/ك/g, "ک")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 64);
}

// Matching form: also folds case, half-spaces and diacritics.
export function foldText(text: string): string {
  return normalizeQuery(text).toLowerCase().replace(/[‌ً-ٰٟ]/g, "").replace(/\s+/g, " ");
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const USERNAME = /^@?[A-Za-z][A-Za-z0-9_]{2,31}$/;
const MAX_TELEGRAM_ID = "9223372036854775807";

function telegramId(text: string): boolean {
  if (!/^\d{1,19}$/.test(text) || /^0+$/.test(text)) return false;
  const digits = text.replace(/^0+/, "");
  return digits.length < 19 || (digits.length === 19 && digits <= MAX_TELEGRAM_ID);
}

export function classify(raw: string): QueryKind {
  const text = normalizeQuery(raw);
  if (!text) return "empty";
  if (UUID.test(text)) return "uuid";
  if (telegramId(text)) return "telegram_id";
  if (USERNAME.test(text)) return "username";
  return "text";
}

// Permissions under which the backend search adapter can return anything.
export const SEARCH_PERMISSIONS = [
  "users.read", "subscriptions.read", "orders.read", "payment_review.read", "refunds.read", "catalog.read", "support_tickets.read",
] as const;

export function shouldQueryServer(raw: string, granted: readonly string[]): boolean {
  const kind = classify(raw);
  if (kind === "empty") return false;
  if (kind === "text" && normalizeQuery(raw).length < 2) return false;
  if (kind === "text" && !granted.includes("catalog.read")) return false;
  return SEARCH_PERMISSIONS.some((code) => granted.includes(code));
}

// Characters accepted by the BFF for `q` (Unicode letters/digits/marks and a few separators).
export const QUERY_PATTERN = /^[\p{L}\p{N}\p{M} _.@:\-‌]{1,64}$/u;

export function searchPath(raw: string): string | null {
  const text = normalizeQuery(raw);
  if (!QUERY_PATTERN.test(text)) return null;
  return `/api/admin/search?q=${encodeURIComponent(text)}`;
}

export type EntryKind = "page" | "setting" | "action";

export interface LocalEntry {
  id: string;
  kind: EntryKind;
  title: string;
  subtitle: string;
  href: string;
  icon: IconKey;
  keywords: readonly string[];
  permissions: readonly string[];
}

// Existing editable settings sections (see docs/ADMIN_SETTINGS_REGISTER.md); navigation only.
const SETTINGS: readonly Omit<LocalEntry, "kind">[] = [
  { id: "set-payment-policy", title: "مهلت پرداخت و مبلغ اضافهٔ یکتاسازی", subtitle: "تنظیمات مالی", href: "/finance-settings", icon: "settings", keywords: ["مهلت", "uplift", "رسید"], permissions: ["payments.manage"] },
  { id: "set-sms-policy", title: "روش تأیید پیامکی و سلامت گوشی", subtitle: "تنظیمات مالی", href: "/finance-settings", icon: "settings", keywords: ["پیامک", "heartbeat", "تأیید"], permissions: ["sms.read"] },
  { id: "set-refund-policy", title: "سیاست بازپرداخت", subtitle: "تنظیمات مالی", href: "/finance-settings", icon: "refund", keywords: ["بازپرداخت", "refund"], permissions: ["refunds.read"] },
  { id: "set-referral-rate", title: "نرخ پورسانت معرفی", subtitle: "تنظیمات مالی", href: "/finance-settings", icon: "referral", keywords: ["پورسانت", "referral"], permissions: ["referral.read"] },
  { id: "set-parsers", title: "قالب‌ها و فرستنده‌های پیامک", subtitle: "پیامک بانکی", href: "/sms", icon: "sms", keywords: ["parser", "قالب", "فرستنده"], permissions: ["sms.read"] },
  { id: "set-banks", title: "کارت‌ها و حساب‌های مقصد", subtitle: "بانک‌ها و کارت‌ها", href: "/banks", icon: "bank", keywords: ["کارت", "مقصد"], permissions: ["payments.manage"] },
  { id: "set-reseller-prices", title: "قیمت ویژهٔ نمایندگان", subtitle: "نمایندگان", href: "/resellers", icon: "reseller", keywords: ["قیمت", "نماینده"], permissions: ["resellers.read"] },
  { id: "set-discounts", title: "کدهای تخفیف", subtitle: "تخفیف‌ها و اعتبار هدیه", href: "/promotions", icon: "discount", keywords: ["تخفیف", "کد"], permissions: ["discounts.read"] },
  { id: "set-inventory", title: "موجودی و ظرفیت فروش", subtitle: "موجودی", href: "/inventory", icon: "inventory", keywords: ["ظرفیت", "stock"], permissions: ["inventory.read"] },
  { id: "set-notification-templates", title: "متن اعلان‌های خودکار ربات", subtitle: "استودیوی اعلان‌ها", href: "/notifications", icon: "bell", keywords: ["قالب", "پیام خودکار", "template"], permissions: ["notification_settings.read"] },
  { id: "set-alert-thresholds", title: "آستانهٔ هشدار مصرف و زمان", subtitle: "استودیوی اعلان‌ها", href: "/notifications?tab=thresholds", icon: "bell", keywords: ["80٪", "هشدار حجم", "threshold"], permissions: ["notification_settings.read"] },
  { id: "set-maintenance", title: "حالت نگهداری ربات کاربران", subtitle: "تنظیمات ربات", href: "/bot-settings", icon: "power", keywords: ["نگهداری", "خاموش کردن ربات", "maintenance"], permissions: ["maintenance.manage"] },
  { id: "set-auto-renew", title: "تمدید خودکار", subtitle: "تنظیمات ربات", href: "/bot-settings", icon: "power", keywords: ["تمدید خودکار", "auto renew", "آستانه"], permissions: ["auto_renew.read"] },
  { id: "set-policies", title: "قوانین استفاده و حریم خصوصی", subtitle: "متن‌ها و بنرهای ربات", href: "/content", icon: "palette", keywords: ["قوانین", "حریم خصوصی", "terms", "privacy"], permissions: ["content.manage"] },
  { id: "set-banners", title: "بنر صفحه‌های ربات", subtitle: "متن‌ها و بنرهای ربات", href: "/content", icon: "image", keywords: ["بنر", "تصویر", "banner"], permissions: ["content.manage"] },
  { id: "set-backup-schedule", title: "زمان‌بندی و نگه‌داری پشتیبان", subtitle: "پشتیبان‌گیری و بازیابی", href: "/backups", icon: "backup", keywords: ["بکاپ", "backup", "retention"], permissions: ["backups.read"] },
  { id: "set-support", title: "دکمه و پیام پشتیبانی ربات", subtitle: "تنظیمات پشتیبانی", href: "/support-settings", icon: "support", keywords: ["تماس", "پشتیبانی"], permissions: ["support.manage"] },
  { id: "set-profiles", title: "پروفایل‌های ساخت سرویس", subtitle: "سرویس‌دهنده", href: "/providers", icon: "providers", keywords: ["profile", "گروه"], permissions: ["providers.read"] },
];

// Navigational shortcuts to existing create/manage forms. They open the form; nothing runs here.
const ACTIONS: readonly Omit<LocalEntry, "kind">[] = [
  { id: "act-manual-service", title: "ساخت سرویس رایگان", subtitle: "باز کردن فرم ساخت (بدون کسر از کیف پول)", href: "/services/new", icon: "services", keywords: ["سرویس جدید", "سرویس دستی", "manual"], permissions: ["subscriptions.manage"] },
  { id: "act-new-admin", title: "افزودن ادمین", subtitle: "باز کردن فرم افزودن ادمین", href: "/admins/new", icon: "admins", keywords: ["ادمین جدید"], permissions: ["admins.manage"] },
  { id: "act-new-role", title: "ساخت نقش", subtitle: "باز کردن فرم نقش جدید", href: "/roles/new", icon: "roles", keywords: ["نقش جدید"], permissions: ["roles.manage"] },
  { id: "act-pending-reviews", title: "پرداخت‌های در انتظار بررسی", subtitle: "صف بررسی پرداخت", href: "/payments", icon: "payments", keywords: ["رسید", "تأیید"], permissions: ["payment_review.read"] },
  { id: "act-waiting-tickets", title: "تیکت‌های در انتظار پاسخ", subtitle: "صندوق پشتیبانی", href: "/support?queue=waiting", icon: "inbox", keywords: ["تیکت", "پاسخ"], permissions: ["support_tickets.read"] },
  { id: "act-my-tickets", title: "تیکت‌های من", subtitle: "صندوق پشتیبانی", href: "/support?queue=mine", icon: "inbox", keywords: ["تیکت من"], permissions: ["support_tickets.read"] },
  { id: "act-new-broadcast", title: "نوشتن پیام همگانی", subtitle: "باز کردن فرم ارسال همگانی", href: "/broadcasts", icon: "broadcast", keywords: ["اطلاعیه", "broadcast"], permissions: ["broadcasts.manage"] },
];

export function localEntries(granted: readonly string[]): LocalEntry[] {
  const pages: LocalEntry[] = visibleRoutes(granted).map((route) => ({
    id: `page-${route.path}`,
    kind: "page",
    title: route.title,
    subtitle: WORKSPACES.find((space) => space.key === route.group)?.title ?? "",
    href: route.path,
    icon: route.icon,
    keywords: route.keywords ?? [],
    permissions: route.permissions,
  }));
  const allowed = (entry: Omit<LocalEntry, "kind">) =>
    canAccess({ path: entry.href, title: "", icon: "home", group: "system", order: 0, permissions: entry.permissions }, granted);
  return [
    ...pages,
    ...SETTINGS.filter(allowed).map((entry) => ({ ...entry, kind: "setting" as const })),
    ...ACTIONS.filter(allowed).map((entry) => ({ ...entry, kind: "action" as const })),
  ];
}

// Simple ranked match: title prefix > title word > keyword/subtitle substring.
export function rankLocal(entries: readonly LocalEntry[], raw: string, limit = 8): LocalEntry[] {
  const query = foldText(raw);
  if (!query) return [];
  const scored: [number, LocalEntry][] = [];
  for (const entry of entries) {
    const title = foldText(entry.title);
    const extra = [entry.subtitle, ...entry.keywords].map(foldText);
    let score = 0;
    if (title.startsWith(query)) score = 4;
    else if (title.split(" ").some((word) => word.startsWith(query))) score = 3;
    else if (title.includes(query)) score = 2;
    else if (extra.some((text) => text.includes(query))) score = 1;
    if (score) scored.push([score + (entry.kind === "page" ? 0.5 : 0), entry]);
  }
  return scored.sort((a, b) => b[0] - a[0]).slice(0, limit).map(([, entry]) => entry);
}

export interface SearchHit {
  kind: "customer" | "service" | "order" | "payment_review" | "refund" | "product" | "category" | "ticket";
  id: string;
  title: string | null;
  subtitle: string | null;
  status: string | null;
  parent_id?: string | null;
}

export const HIT_GROUPS: Record<SearchHit["kind"], { label: string; icon: IconKey; permission: string }> = {
  customer: { label: "مشتری", icon: "users", permission: "users.read" },
  service: { label: "سرویس", icon: "services", permission: "subscriptions.read" },
  order: { label: "سفارش", icon: "orders", permission: "orders.read" },
  payment_review: { label: "بررسی پرداخت", icon: "payments", permission: "payment_review.read" },
  refund: { label: "بازپرداخت", icon: "refund", permission: "refunds.read" },
  product: { label: "پلن", icon: "catalog", permission: "catalog.read" },
  category: { label: "دسته", icon: "catalog", permission: "catalog.read" },
  ticket: { label: "تیکت پشتیبانی", icon: "inbox", permission: "support_tickets.read" },
};

export function hitHref(hit: SearchHit): string {
  switch (hit.kind) {
    case "customer": return `/customers/${hit.id}`;
    case "service": return `/services/${hit.id}`;
    case "order": return `/orders/${hit.id}`;
    case "payment_review": return `/payments/${hit.id}`;
    case "refund": return `/refunds/${hit.id}`;
    case "product": return `/catalog/products/${hit.id}`;
    case "ticket": return `/support/${hit.id}`;
    default: return "/catalog";
  }
}

export function hitTitle(hit: SearchHit, statusLabel: (kind: SearchHit["kind"], status: string) => string): { title: string; meta: string } {
  const group = HIT_GROUPS[hit.kind].label;
  const status = hit.status ? statusLabel(hit.kind, hit.status) : "";
  const title = hit.title ?? `${group} ${hit.id.slice(0, 8)}`;
  return { title, meta: [group, hit.subtitle, status].filter(Boolean).join(" · ") };
}
