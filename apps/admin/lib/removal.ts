// Issue #78 (spec §6.4): Persian wording for the shared delete/archive dialog. The backend
// decides the outcome; these maps only explain it. Every count and effect code it can return
// has a label here (checked in tests/admin-web.mjs).

export type RemovalOutcome = "delete" | "archive";

export interface RemovalPlan {
  outcome: RemovalOutcome;
  counts: Record<string, number>;
  effects: string[];
  blocker: string | null;
}

export const OUTCOME_TEXT: Record<RemovalOutcome, string> = {
  delete: "برای همیشه حذف می‌شود؛ هیچ سابقه‌ای ندارد که از بین برود.",
  archive: "از فهرست‌ها و انتخابگرها برداشته و با همهٔ سوابقش در بایگانی می‌ماند.",
};

export const COUNT_LABELS: Record<string, string> = {
  attempts: "تلاش پرداخت",
  sms_results: "پیامک پردازش‌شده",
  accepted_payments: "پرداخت پذیرفته‌شده",
  reconciliations: "واریز تطبیق‌شده با کیف پول",
  route_changes: "تغییر مسیر ثبت‌شده",
  mappings_with_history: "اتصال پیامک دارای سابقه",
  mappings: "اتصال پیامک",
  enabled_mappings: "اتصال پیامک فعال",
  history: "پیامک تطبیق‌شده یا تغییر مسیر",
  events: "پیامک یا Ping دریافت‌شده",
  incidents: "دورهٔ قطع ثبت‌شده",
  senders: "فرستندهٔ پیامک",
  cards: "کارت فعال این بانک",
  products: "محصول",
  versions: "نسخهٔ منتشرشده",
  orders: "سفارش",
  offers: "پیشنهاد پرداخت",
  inventory: "موجودی",
  sale_health: "سابقهٔ فروش",
  subscriptions: "سرویس مشتری",
  reseller_prices: "قیمت نماینده",
  selections: "انتخاب سرویس‌دهندهٔ سفارش",
  provider_mappings: "اتصال پلن به پنل",
  bindings: "حساب سرویس‌دهنده",
  profiles: "پروفایل ساخت سرویس",
  test_grants: "سرویس تست",
  groups: "گروه سرویس‌دهنده",
  manageable_services: "سرویس قابل مدیریت",
  roles: "نقش",
  customers: "مشتری ارجاع‌شده",
  open_tickets: "تیکت باز",
  sessions: "نشست فعال",
  copies: "کپی روی پنل دیگر",
  deliveries: "تحویل سفارش پس از تعویض پنل",
  tests: "تست رایگان مخصوص این محصول",
  panel_history: "سابقهٔ تغییر آدرس یا تعویض پنل",
};

export const EFFECT_LABELS: Record<string, string> = {
  details_deleted: "مشخصات خصوصی کارت هم پاک می‌شود.",
  mappings_deleted: "اتصال‌های پیامک بدون سابقهٔ آن هم حذف می‌شوند.",
  no_new_payments: "کارت غیرفعال و غیرقابل پرداخت می‌شود و برای هیچ پرداخت جدیدی انتخاب نمی‌شود.",
  history_kept: "همهٔ سوابق دست‌نخورده می‌ماند.",
  mappings_kept: "اتصال‌های پیامک کارت دست نمی‌خورند تا پرداخت‌های در جریانش همچنان تطبیق شوند.",
  open_payments_keep_matching: "این کارت هنوز پرداخت باز یا در انتظار بررسی دارد؛ همان پرداخت‌ها مثل قبل با پیامک همین کارت تطبیق می‌شوند.",
  no_new_matches: "از این پس هیچ پیامکی از این مسیر به کارت وصل نمی‌شود.",
  key_deleted: "کلید امضای گوشی هم پاک می‌شود.",
  webhook_refused: "پیامک‌های بعدی این گوشی پذیرفته نمی‌شوند و در هشدار اتصال هم حساب نمی‌شود.",
  mappings_disabled: "اتصال‌های پیامک فعال این گوشی غیرفعال می‌شوند.",
  no_auto_approval: "پیامک‌های این بانک دیگر هیچ پرداختی را خودکار تأیید نمی‌کنند.",
  senders_deleted: "فرستنده‌های پیامک این بانک هم حذف می‌شوند.",
  mode_off: "الگوی خواندن پیامک خاموش می‌شود؛ ذخیرهٔ دوباره فقط در حالت آزمایشی یا خاموش ممکن است.",
  senders_kept: "فرستنده‌های پیامک دست نمی‌خورند.",
  products_kept: "محصولات دسته جداگانه حذف یا بایگانی می‌شوند.",
  versions_deleted: "نسخه‌های بدون استفادهٔ آن هم حذف می‌شوند.",
  current_withdrawn: "انتخاب نسخهٔ جاری لغو می‌شود و محصول تا انتخاب نسخهٔ دیگر غیرفعال می‌ماند.",
  orders_kept: "قیمت، حجم و مدت سفارش‌های گذشته تغییر نمی‌کند.",
  provider_mappings_deleted: "اتصال‌های این نسخه به پنل هم حذف می‌شوند.",
  groups_deleted: "گروه‌های این اتصال هم حذف می‌شوند.",
  management_unavailable: "سرویس‌های این اتصال دیگر از ربات مدیریت نمی‌شوند؛ VPN آن‌ها قطع نمی‌شود.",
  no_panel_call: "هیچ تغییری روی پنل یا کاربران آن انجام نمی‌شود و کلید روی سرور می‌ماند.",
  access_revoked: "دسترسی، نقش‌ها و همهٔ نشست‌های این ادمین فوراً باطل می‌شود.",
  customers_released: "مشتریان ارجاع‌شده به این ادمین آزاد می‌شوند.",
  tickets_released: "تیکت‌های باز او بدون مسئول می‌شوند.",
};

export const BLOCKER_TEXT: Record<string, string> = {
  already_archived: "این مورد از قبل بایگانی است؛ برای برگرداندنش «بازیابی» را بزنید.",
  connection_primary: "این اتصال برای سرویس‌های جدید انتخاب شده است؛ ابتدا پنل دیگری را انتخاب کنید.",
  owner_protected: "حساب مالک سامانه قابل حذف نیست.",
  self_change: "حذف حساب خودتان ممکن نیست؛ از ادمین دیگری بخواهید.",
  exceeds_authority: "این ادمین دسترسی بیش از شما دارد.",
  category_archived: "دستهٔ این محصول بایگانی است؛ ابتدا دسته را بازیابی کنید.",
};

export function countLines(plan: RemovalPlan): string[] {
  return Object.entries(plan.counts)
    .filter(([, value]) => value > 0)
    .map(([key, value]) => `${value.toLocaleString("fa-IR-u-nu-latn")} ${COUNT_LABELS[key] ?? key}`);
}

export function effectLines(plan: RemovalPlan): string[] {
  return plan.effects.map((effect) => EFFECT_LABELS[effect] ?? effect);
}

export function reasonProblem(reason: string, required: boolean): string | null {
  const text = reason.trim();
  if (required && !text) return "دلیل را بنویسید.";
  if (text.length > 1000) return "دلیل حداکثر 1000 نویسه است.";
  return null;
}

// «فعال | غیرفعال | بایگانی»: the default hides archived rows; "archived" shows only them.
export type ArchiveFilter = "current" | "active" | "inactive" | "archived";

export const ARCHIVE_FILTERS: readonly (readonly [ArchiveFilter, string])[] = [
  ["current", "فعال و غیرفعال"],
  ["active", "فعال"],
  ["inactive", "غیرفعال"],
  ["archived", "بایگانی"],
];

export function matchesArchiveFilter(filter: ArchiveFilter, row: { archived: boolean; active: boolean }): boolean {
  if (filter === "archived") return row.archived;
  if (row.archived) return false;
  return filter === "current" || (filter === "active") === row.active;
}

// Archived rows exist only behind the archive filter (the backend's `include_archived`).
export function archiveQuery(filter: ArchiveFilter): string {
  return filter === "archived" ? "?include_archived=true" : "";
}
