// Phase 5-B3 presentation helpers: business dashboard, reports, backups, settings and content.
// Values come from the backend; nothing here computes money that the server did not return.

import { formatTomanExact, rialsToToman, tomanToRials } from "./money.ts";

// ---------------------------------------------------------------- business dashboard

export interface SalesTotals {
  count: number; purchases: number; renewals: number; gifts: number;
  gross_list_rial: number; discount_rial: number; net_service_rial: number;
  wallet_cash_rial: number; wallet_cash_real_money_rial: number; promotional_rial: number; bank_rial: number;
  unattributed_rial: number; uplift_rial: number;
}
export interface RefundTotals {
  count: number; cash_rial: number; promotional_rial: number; bank_rial: number;
  referral_recovered_rial: number; referral_unrecovered_rial: number;
}
export interface Profit {
  recognized_revenue_rial: number; refunds_rial: number; net_revenue_rial: number;
  cogs_rial: number; cogs_reversed_rial: number; net_cogs_rial: number;
  commission_rial: number; commission_recovered_rial: number; net_commission_rial: number;
  credit_expense_rial: number; cogs_covered_rial: number; fixed_expense_rial: number; one_time_expense_rial: number;
  total_cost_rial: number; net_profit_rial: number;
  unknown_expense_count: number; uncosted_order_count: number; certain: boolean;
}
export interface Period {
  start: string; end: string; label: string;
  sales: SalesTotals; refunds: RefundTotals; commissions: { count: number; amount_rial: number };
  profit: Profit;
}
export interface Dashboard {
  generated_at: string; timezone: string; calendar: string;
  customers: { registered: number; with_active_service: number; awaiting_first_connection: number; buyers: number };
  today: Period; yesterday: Period; month: Period; previous_month_same_span: Period;
  latest_settlement_at: string | null;
  profit: { available: boolean; policy: string; vat_applied: boolean; promotional_liability_rial: number };
}
export interface SeriesPoint {
  key: string; start: string; count: number; net_service_rial: number; discount_rial: number;
  net_revenue_rial: number; net_cogs_rial: number; total_cost_rial: number; net_profit_rial: number; certain: boolean;
}
export interface Series { granularity: "day" | "month"; timezone: string; points: SeriesPoint[]; generated_at: string }
export interface TopCustomer {
  rank: number; user_id: string; telegram_id: number | null; username: string | null; orders: number;
  gross_service_rial: number; refunded_rial: number; net_spend_rial: number; last_settled_at: string;
}
export interface TopCustomers { items: TopCustomer[]; page: number; page_size: number; total: number; period: string; can_open_profile: boolean }

export const TOP_PERIODS: readonly { key: "all" | "month" | "30d"; label: string }[] = [
  { key: "all", label: "همهٔ زمان‌ها" },
  { key: "month", label: "ماه جاری (شمسی)" },
  { key: "30d", label: "30 روز اخیر" },
];

export const toman = (rials: number): string => formatTomanExact(rials);

// Why a period's profit is not final: unknown costs are never counted as zero.
export function uncertainty(profit: Pick<Profit, "unknown_expense_count" | "uncosted_order_count">): string | null {
  const parts: string[] = [];
  if (profit.unknown_expense_count) parts.push(`مبلغ ${profit.unknown_expense_count.toLocaleString("fa-IR-u-nu-latn")} هزینه هنوز مشخص نیست`);
  if (profit.uncosted_order_count) parts.push(`${profit.uncosted_order_count.toLocaleString("fa-IR-u-nu-latn")} فروش هزینهٔ حجم ندارد (نه در پلن و نه در هزینهٔ ثابت پنل)`);
  return parts.length ? `سود این دوره قطعی نیست: ${parts.join(" · ")}.` : null;
}

// ---------------------------------------------------------------- business expenses

export interface Expense {
  id: string; title: string; kind: "monthly" | "one_time"; amount_rial: number | null;
  starts_on: string; ends_on: string | null; provider_connection_id: string | null; product_id: string | null;
  server_name: string | null; target_name: string | null; includes_traffic: boolean; note: string | null;
}
export interface ExpenseList {
  items: Expense[]; panels: { id: string; name: string }[]; products: { id: string; name: string }[];
  today: string; can_manage: boolean;
}
export type ExpenseLink = "business" | "panel" | "product" | "server";
export interface ExpenseForm {
  title: string; kind: "monthly" | "one_time"; amountToman: string; unknownAmount: boolean;
  startsOn: string; endsOn: string; link: ExpenseLink; panelId: string; productId: string; serverName: string;
  includesTraffic: boolean; note: string; effectiveFrom: string;
}
export const EXPENSE_KINDS = { monthly: "ماهانه", one_time: "یک‌باره" } as const;
export const EXPENSE_LINKS: Record<ExpenseLink, string> = { business: "کل کسب‌وکار", panel: "یک پنل", product: "یک محصول", server: "یک سرور" };

// Jalali day for a YYYY-MM-DD date (the backend's Tehran day).
export function dayText(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(`${value}T00:00:00Z`);
  return Number.isNaN(date.valueOf()) ? "—" : date.toLocaleDateString("fa-IR-u-nu-latn", { timeZone: "UTC" });
}

export function expenseForm(today: string, expense?: Expense): ExpenseForm {
  if (!expense) {
    return {
      title: "", kind: "monthly", amountToman: "", unknownAmount: false, startsOn: today, endsOn: "", link: "business",
      panelId: "", productId: "", serverName: "", includesTraffic: false, note: "", effectiveFrom: today,
    };
  }
  const link: ExpenseLink = expense.provider_connection_id ? "panel" : expense.product_id ? "product" : expense.server_name ? "server" : "business";
  return {
    title: expense.title, kind: expense.kind,
    amountToman: expense.amount_rial === null ? "" : String(rialsToToman(expense.amount_rial)),
    unknownAmount: expense.amount_rial === null, startsOn: expense.starts_on, endsOn: expense.ends_on ?? "", link,
    panelId: expense.provider_connection_id ?? "", productId: expense.product_id ?? "", serverName: expense.server_name ?? "",
    includesTraffic: expense.includes_traffic, note: expense.note ?? "",
    // A change to a cost already counted applies from today unless the admin picks its start (a correction).
    effectiveFrom: expense.starts_on < today ? today : expense.starts_on,
  };
}

export interface ExpensePayload {
  title: string; kind: "monthly" | "one_time"; amount_rial: number | null; starts_on: string; ends_on: string | null;
  provider_connection_id: string | null; product_id: string | null; server_name: string | null;
  includes_traffic: boolean; note: string | null; effective_from?: string;
}

const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

export function buildExpense(form: ExpenseForm, editing: boolean): { ok: true; payload: ExpensePayload } | { ok: false; error: string } {
  const title = form.title.trim();
  if (!title || title.length > 200) return { ok: false, error: "عنوان هزینه را بنویسید (حداکثر 200 حرف)." };
  const amount = form.unknownAmount ? null : tomanToRials(form.amountToman);
  if (!form.unknownAmount && amount === null) return { ok: false, error: "مبلغ را به تومان و بدون اعشار بنویسید، یا «مبلغ هنوز مشخص نیست» را بزنید." };
  if (!ISO_DAY.test(form.startsOn)) return { ok: false, error: form.kind === "monthly" ? "تاریخ شروع را انتخاب کنید." : "تاریخ هزینه را انتخاب کنید." };
  const endsOn = form.kind === "monthly" && form.endsOn ? form.endsOn : null;
  if (endsOn && (!ISO_DAY.test(endsOn) || endsOn < form.startsOn)) return { ok: false, error: "تاریخ پایان باید بعد از تاریخ شروع باشد." };
  const serverName = form.link === "server" ? form.serverName.trim() : "";
  if (form.link === "server" && !serverName) return { ok: false, error: "نام سرور را بنویسید." };
  if (form.link === "panel" && !form.panelId) return { ok: false, error: "پنل را انتخاب کنید." };
  if (form.link === "product" && !form.productId) return { ok: false, error: "محصول را انتخاب کنید." };
  const note = form.note.trim() || null;
  if (note && note.length > 1000) return { ok: false, error: "توضیح حداکثر 1000 حرف است." };
  const payload: ExpensePayload = {
    title, kind: form.kind, amount_rial: amount, starts_on: form.startsOn, ends_on: endsOn,
    provider_connection_id: form.link === "panel" ? form.panelId : null,
    product_id: form.link === "product" ? form.productId : null,
    server_name: serverName || null,
    includes_traffic: form.kind === "monthly" && form.link !== "server" && form.includesTraffic,
    note,
  };
  if (editing && form.kind === "monthly" && ISO_DAY.test(form.effectiveFrom)) payload.effective_from = form.effectiveFrom;
  return { ok: true, payload };
}

// Signed change vs a comparison period; null when there is nothing meaningful to compare.
export function change(current: number, previous: number): { text: string; tone: "good" | "bad" | "neutral" } | null {
  if (previous === 0) return current === 0 ? null : { text: "جدید", tone: "good" };
  const percent = Math.round(((current - previous) / previous) * 100);
  if (percent === 0) return { text: "بدون تغییر", tone: "neutral" };
  return { text: `${percent > 0 ? "+" : "−"}${Math.abs(percent).toLocaleString("fa-IR-u-nu-latn")}٪`, tone: percent > 0 ? "good" : "bad" };
}

// Bar geometry for an inline SVG chart; integer heights, never negative, zero-safe.
export function bars(values: readonly number[], height: number): number[] {
  const max = Math.max(0, ...values);
  return values.map((value) => (max === 0 || value <= 0 ? 0 : Math.max(2, Math.round((value / max) * height))));
}

// Signed bars around a baseline (profit can be negative); heights are integers, zero-safe.
export function signedBars(values: readonly number[], height: number): { baseline: number; bars: { y: number; h: number; negative: boolean }[] } {
  const top = Math.max(0, ...values);
  const bottom = Math.max(0, ...values.map((v) => -v));
  const span = top + bottom;
  const baseline = span === 0 ? height : Math.round((top / span) * height);
  return {
    baseline,
    bars: values.map((value) => {
      if (span === 0 || value === 0) return { y: baseline, h: 0, negative: false };
      const h = Math.max(2, Math.round((Math.abs(value) / span) * height));
      return value > 0 ? { y: baseline - h, h, negative: false } : { y: baseline, h, negative: true };
    }),
  };
}

export function seriesLabel(point: SeriesPoint, granularity: "day" | "month"): string {
  if (granularity === "month") return point.key;
  return new Date(point.start).toLocaleDateString("fa-IR-u-nu-latn", { timeZone: "Asia/Tehran", month: "short", day: "numeric" });
}

// ---------------------------------------------------------------- reports

export interface ReportColumn { key: string; label: string; kind: string; labels: Record<string, string> }
export interface ReportInfo { key: string; title: string; columns: ReportColumn[]; kinds: string[]; states: string[]; date_note: string; can_export: boolean }
export interface ReportPage { report: string; items: Record<string, unknown>[]; page: number; page_size: number; total: number }
export interface ReportFilters { date_from: string; date_to: string; kind: string; state: string }
export const EMPTY_REPORT_FILTERS: ReportFilters = { date_from: "", date_to: "", kind: "", state: "" };
export const REPORT_KEY = /^[a-z]{1,32}$/;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

export function reportFilterProblem(filters: ReportFilters): string | null {
  for (const value of [filters.date_from, filters.date_to]) {
    if (value && !ISO_DATE.test(value)) return "تاریخ معتبر نیست.";
  }
  if (filters.date_from && filters.date_to && filters.date_from > filters.date_to) return "تاریخ شروع نباید بعد از تاریخ پایان باشد.";
  return null;
}

export function reportQuery(key: string, filters: ReportFilters, page: number, pageSize = 25): string {
  const query = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  for (const name of ["date_from", "date_to", "kind", "state"] as const) {
    if (filters[name]) query.set(name, filters[name]);
  }
  return `/api/admin/reports/${key}?${query}`;
}

export function exportBody(format: "csv" | "xlsx", filters: ReportFilters): Record<string, string | null> {
  return {
    format,
    date_from: filters.date_from || null,
    date_to: filters.date_to || null,
    kind: filters.kind || null,
    state: filters.state || null,
  };
}

export function cellText(column: ReportColumn, value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (column.kind === "money" && typeof value === "number") return formatTomanExact(value);
  if (column.kind === "int" && typeof value === "number") return value.toLocaleString("fa-IR-u-nu-latn");
  if (column.kind === "bool") return value ? "بله" : "خیر";
  if (column.kind === "datetime" && typeof value === "string") {
    const date = new Date(value);
    return Number.isNaN(date.valueOf()) ? "—" : date.toLocaleString("fa-IR-u-nu-latn", { timeZone: "Asia/Tehran" });
  }
  if (column.kind === "date" && typeof value === "string") {
    const date = new Date(`${value}T00:00:00Z`);
    return Number.isNaN(date.valueOf()) ? "—" : date.toLocaleDateString("fa-IR-u-nu-latn", { timeZone: "UTC" });
  }
  if (column.kind === "enum") return column.labels[String(value)] ?? String(value);
  if (column.kind === "id") return String(value).slice(0, 8);
  return String(value);
}

// Server Content-Disposition is trusted only in this exact shape. The downloaded name never
// carries the internal project name (Issue #93), also when an older backend still sends it.
export function exportFilename(disposition: string | null): string | null {
  const match = /^attachment; filename="(?:flexvpn|report)-([a-z]{1,32}-\d{8}-\d{6}\.(?:csv|xlsx))"$/.exec(disposition ?? "");
  return match ? `report-${match[1]}` : null;
}

// Backup archives are shown and downloaded without the stored technical prefix (Issue #93).
export function archiveLabel(name: string): string {
  return name.replace(/^flexvpn-/, "");
}

// ---------------------------------------------------------------- backups

export interface BackupPolicy {
  enabled: boolean; interval_hours: number; retention_count: number; receipt_images: number;
  include_support_attachments: boolean; include_sms_raw: boolean; telegram_delivery: boolean;
}
export interface BackupRun {
  id: string; trigger: string; state: string; started_at: string; finished_at: string | null;
  archive_name: string | null; byte_size: number | null; checksum_sha256: string | null;
  error_code: string | null; delivery_state: string; file_count: number | null;
  excluded: Record<string, number>; schema_head: string | null;
}
export interface BackupStatus {
  policy: BackupPolicy; policy_revision: string | null; policy_updated_at: string | null;
  telegram_destination_configured: boolean; storage_ready: boolean; free_bytes: number | null;
  max_archive_bytes: number; unknown_entries: number | null; last_success_at: string | null;
  runs: BackupRun[]; generated_at: string;
}
export interface Verification {
  archive_name: string; valid: boolean; error_code: string | null; entries: number | null;
  total_bytes: number | null; schema_head: string | null; schema_relation: string | null;
  dump_objects: number | null; row_counts: Record<string, number>; excluded: Record<string, number>; created_at: string | null;
}

export const BACKUP_LIMITS = { interval: [1, 168], retention: [1, 60], receipts: [0, 200] } as const;
export const RUN_STATES: Record<string, string> = {
  queued: "در صف", running: "در حال انجام", succeeded: "موفق", failed: "ناموفق", deleted: "حذف‌شده",
};
export const RUN_TRIGGERS: Record<string, string> = { manual: "دستی", scheduled: "زمان‌بندی‌شده", emergency: "اضطراری (پیش از بازیابی)" };
export const DELIVERY: Record<string, string> = { not_configured: "ارسال تلگرام خاموش", pending: "در انتظار ارسال", sent: "ارسال شد", failed: "ارسال نشد" };
export const BACKUP_ERRORS: Record<string, string> = {
  insufficient_space: "فضای دیسک کافی نیست.",
  dump_failed: "گرفتن نسخهٔ پایگاه‌داده ناموفق بود.",
  dump_unavailable: "ابزار پشتیبان‌گیری پایگاه‌داده روی سرور در دسترس نیست.",
  archive_too_large: "حجم فایل از سقف مجاز بیشتر شد.",
  private_file_corrupt: "یکی از فایل‌های خصوصی با چک‌سام ثبت‌شده مطابقت نداشت.",
  interrupted: "اجرا قطع شد (مثلاً راه‌اندازی مجدد سرور).",
  backup_root_unsafe: "پوشهٔ پشتیبان امن نیست (مالک یا دسترسی نادرست).",
  unexpected_error: "خطای پیش‌بینی‌نشده؛ گزارش سرور را بررسی کنید.",
  archive_checksum_mismatch: "چک‌سام یکی از فایل‌ها با فهرست پشتیبان مطابقت ندارد.",
  archive_schema_unknown: "نسخهٔ پایگاه‌داده در این فایل برای این نسخه از نرم‌افزار ناشناخته است.",
  archive_unsafe_entry: "فایل شامل مسیر یا نوع ورودی غیرمجاز است.",
  archive_invalid: "فایل ZIP معتبر نیست.",
  archive_incomplete: "فایل پشتیبان ناقص است.",
  archive_dump_invalid: "نسخهٔ پایگاه‌داده داخل فایل قابل خواندن نیست.",
};
export const EXCLUDED: Record<string, string> = {
  receipt_beyond_limit: "رسیدهای قدیمی‌تر از سقف تعیین‌شده",
  support_attachment_disabled: "پیوست‌های پشتیبانی (خاموش)",
  sms_raw_disabled: "متن خام پیامک‌ها (خاموش)",
  deleted_file: "فایل‌های حذف‌شده",
};

export function backupPolicyProblems(policy: BackupPolicy): Record<string, string> {
  const problems: Record<string, string> = {};
  const within = (value: number, [min, max]: readonly [number, number]) => Number.isInteger(value) && value >= min && value <= max;
  if (!within(policy.interval_hours, BACKUP_LIMITS.interval)) problems.interval_hours = "بین 1 تا 168 ساعت.";
  if (!within(policy.retention_count, BACKUP_LIMITS.retention)) problems.retention_count = "بین 1 تا 60 نسخه.";
  if (!within(policy.receipt_images, BACKUP_LIMITS.receipts)) problems.receipt_images = "بین 0 تا 200 تصویر.";
  return problems;
}

export function bytesText(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "—";
  const units = ["بایت", "کیلوبایت", "مگابایت", "گیگابایت"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${(unit === 0 ? value : Math.round(value * 10) / 10).toLocaleString("fa-IR-u-nu-latn")} ${units[unit]}`;
}

export function ageText(iso: string | null, now = Date.now()): string {
  if (!iso) return "هرگز";
  const minutes = Math.max(0, Math.round((now - new Date(iso).valueOf()) / 60000));
  if (minutes < 60) return `${minutes.toLocaleString("fa-IR-u-nu-latn")} دقیقه پیش`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours.toLocaleString("fa-IR-u-nu-latn")} ساعت پیش`;
  return `${Math.round(hours / 24).toLocaleString("fa-IR-u-nu-latn")} روز پیش`;
}

// A backup is overdue when scheduling is on and the last success is older than 2 intervals.
export function backupOverdue(status: BackupStatus, now = Date.now()): boolean {
  if (!status.policy.enabled) return false;
  if (!status.last_success_at) return true;
  return now - new Date(status.last_success_at).valueOf() > 2 * status.policy.interval_hours * 3600_000;
}

// ---------------------------------------------------------------- channels and guides

export interface Channel { chat_id: number; title: string; join_url: string; enabled: boolean; archived: boolean; display_order: number }
export interface ChannelConfig { enabled: boolean; message: string; channels: Channel[]; cache_seconds: number }
export interface GuideApp { name: string; download_url: string; instructions: string; import_template: string | null }
export interface PlatformGuide { platform: "android" | "ios" | "windows" | "macos"; recommended: GuideApp; alternatives: GuideApp[]; enabled: boolean; display_order: number }
export interface GuideConfig { platforms: PlatformGuide[] }

export const PLATFORMS: readonly { key: PlatformGuide["platform"]; label: string; suggestion: string }[] = [
  { key: "android", label: "Android", suggestion: "v2rayNG یا HAPP" },
  { key: "ios", label: "iOS (آیفون)", suggestion: "Streisand یا HAPP" },
  { key: "windows", label: "Windows", suggestion: "NetMod" },
  { key: "macos", label: "macOS", suggestion: "HAPP" },
];

export function httpUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return (url.protocol === "https:" || url.protocol === "http:") && Boolean(url.hostname);
  } catch {
    return false;
  }
}

export function channelProblems(config: ChannelConfig): string[] {
  const problems: string[] = [];
  if (!config.message.trim() || config.message.length > 2000) problems.push("متن پیام عضویت باید 1 تا 2000 نویسه باشد.");
  if (config.channels.length > 20) problems.push("حداکثر 20 کانال.");
  const ids = new Set<number>();
  for (const [index, channel] of config.channels.entries()) {
    const n = (index + 1).toLocaleString("fa-IR-u-nu-latn");
    if (!Number.isSafeInteger(channel.chat_id) || channel.chat_id >= 0) problems.push(`کانال ${n}: شناسهٔ عددی کانال باید منفی باشد (مثل ‎-100…).`);
    if (ids.has(channel.chat_id)) problems.push(`کانال ${n}: شناسهٔ تکراری.`);
    ids.add(channel.chat_id);
    if (!channel.title.trim() || channel.title.length > 200) problems.push(`کانال ${n}: عنوان لازم است.`);
    if (!httpUrl(channel.join_url)) problems.push(`کانال ${n}: لینک عضویت باید https باشد.`);
  }
  if (!Number.isInteger(config.cache_seconds) || config.cache_seconds < 0 || config.cache_seconds > 120) problems.push("مدت نگه‌داری نتیجهٔ بررسی بین 0 تا 120 ثانیه است.");
  return problems;
}

// Enabling the gate with no active channel would show a gate without join buttons.
export function activeChannels(config: ChannelConfig): number {
  return config.channels.filter((channel) => channel.enabled && !channel.archived).length;
}

export function guideProblems(config: GuideConfig): string[] {
  const problems: string[] = [];
  const seen = new Set<string>();
  for (const guide of config.platforms) {
    const name = PLATFORMS.find((p) => p.key === guide.platform)?.label ?? guide.platform;
    if (seen.has(guide.platform)) problems.push(`${name}: تکراری.`);
    seen.add(guide.platform);
    for (const app of [guide.recommended, ...guide.alternatives]) {
      if (!app.name.trim() || app.name.length > 200) problems.push(`${name}: نام برنامه لازم است.`);
      if (!httpUrl(app.download_url)) problems.push(`${name}: لینک دانلود «${app.name || "بی‌نام"}» معتبر نیست.`);
      if (app.instructions.length > 10000) problems.push(`${name}: راهنمای «${app.name}» طولانی است.`);
      if ((app.import_template ?? "").length > 2048) problems.push(`${name}: قالب ایمپورت طولانی است.`);
    }
    if (guide.alternatives.length > 10) problems.push(`${name}: حداکثر 10 برنامهٔ جایگزین.`);
  }
  return problems;
}

export function normalizeGuides(config: GuideConfig): GuideConfig {
  const app = (item: GuideApp): GuideApp => ({
    name: item.name.trim(),
    download_url: item.download_url.trim(),
    instructions: item.instructions.trim(),
    import_template: item.import_template?.trim() ? item.import_template.trim() : null,
  });
  return {
    platforms: config.platforms.map((guide, index) => ({
      ...guide,
      recommended: app(guide.recommended),
      alternatives: guide.alternatives.map(app),
      display_order: index,
    })),
  };
}

// ---------------------------------------------------------------- bot content

export interface TextSlot { key: string; label: string; surface: string; help: string; default: string; max_length: number; override: string | null; effective: string }
export interface ContentState { revision: string | null; updated_at: string | null; texts: TextSlot[]; banners: Record<string, string | null>; banner_labels: Record<string, string>; emoji_keys: string[] }
export interface Asset { id: string; purpose: string; label: string; content_type: string; width: number; height: number; byte_size: number; created_at: string; archived: boolean }

const PLACEHOLDER = /\{\{emoji:([a-z][a-z0-9_]{0,63})\}\}/g;

// Mirrors the server rule: only known {{emoji:key}} placeholders; any other brace is refused.
export function contentProblem(text: string, maxLength: number, emojiKeys: readonly string[]): string | null {
  if (text.length > maxLength) return `حداکثر ${maxLength.toLocaleString("fa-IR-u-nu-latn")} نویسه.`;
  const unknown = [...text.matchAll(PLACEHOLDER)].map((m) => m[1]).filter((key) => !emojiKeys.includes(key));
  if (unknown.length) return `ایموجی ناشناخته: ${unknown.join("، ")}`;
  if (/[{}]/.test(text.replace(PLACEHOLDER, "").replaceAll("{{brand}}", ""))) return "فقط {{emoji:نام}} و {{brand}} (نام برند) مجاز است؛ متغیر یا قالب دیگری پذیرفته نمی‌شود.";
  return null;
}

// Image sniffing for the private upload relay (bytes, never the file name).
export function sniffImage(bytes: Uint8Array): "image/png" | "image/jpeg" | "image/webp" | null {
  const starts = (sig: number[], offset = 0) => sig.every((b, i) => bytes[offset + i] === b);
  if (starts([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) return "image/png";
  if (starts([0xff, 0xd8, 0xff])) return "image/jpeg";
  if (starts([0x52, 0x49, 0x46, 0x46]) && starts([0x57, 0x45, 0x42, 0x50], 8)) return "image/webp";
  return null;
}
export const MAX_ASSET_BYTES = 5 * 1024 * 1024;

export const CONTENT_ERRORS: Record<string, string> = {
  asset_type_unsupported: "فقط تصویر PNG، JPEG یا WebP پذیرفته می‌شود.",
  asset_too_large: "حجم تصویر بیش از حد مجاز است (بنر 5 مگابایت، آیکون بانک 512 کیلوبایت).",
  asset_dimensions_invalid: "ابعاد تصویر مناسب نیست (بنر: ضلع 200 تا 2560 پیکسل و نسبت حداکثر 4؛ آیکون: 32 تا 1024 پیکسل و تقریباً مربع).",
  asset_in_use: "این تصویر در حال استفاده است؛ اول جایگزینش کنید.",
  asset_unavailable: "این تصویر برای این کار قابل استفاده نیست.",
  asset_label_invalid: "عنوان تصویر لازم است.",
  export_too_large: "تعداد ردیف‌ها از سقف خروجی بیشتر است؛ بازهٔ تاریخ را کوچک‌تر کنید.",
  confirmation_mismatch: "نام فایل واردشده با پشتیبان انتخاب‌شده یکسان نیست.",
};
