// Broadcasts, notification Studio, alert thresholds and support settings: pure presentation and
// validation helpers mirroring the backend contracts (unit-tested). The backend re-validates
// everything; nothing here decides delivery, permissions or persistence.

// ------------------------------------------------------------------ broadcasts

import { containsInternalName } from "./internal-name.ts";

export type Audience = "all" | "buyers";

export const AUDIENCES: Record<Audience, { title: string; text: string }> = {
  all: { title: "همهٔ کاربران ثبت‌شده", text: "هر کاربری که ربات را شروع کرده و در زمان ثبت ارسال عضو است." },
  buyers: { title: "خریداران", text: "کاربرانی که دست‌کم یک خرید یا تمدید موفق (تسویه‌شده) داشته‌اند؛ داشتن سرویس فعال شرط نیست." },
};

export const CONTENT_KINDS: Record<string, string> = { text: "متن", copy: "کپی پیام", forward: "فوروارد اصل پیام" };

export interface Audiences { observed_at: string; all: number; buyers: number }

export interface BroadcastItem {
  id: string;
  audience: Audience;
  content_kind: "text" | "copy" | "forward";
  created_at: string;
  expanded: boolean;
  queued: number;
  sent: number;
  failed: number;
  uncertain: number;
  skipped: number;
  pending: number;
  actor_label: string | null;
  preview: string | null;
  // Set once an admin stopped it: recipients not yet sent are skipped, nothing is deleted.
  stopped_at?: string | null;
}
export interface BroadcastPage { items: BroadcastItem[]; page: number; page_size: number; total: number }
export interface BroadcastDetail extends BroadcastItem {
  message: string | null;
  reasons: { status: "failed" | "uncertain" | "skipped"; code: string | null; count: number }[];
}

// Telegram text limit as enforced by the backend (Unicode code points).
export const MAX_BROADCAST = 4096;

export function codePoints(text: string): number {
  return [...text].length;
}

export function broadcastProblem(text: string): string | null {
  if (!text.trim()) return "متن پیام خالی است.";
  if (codePoints(text) > MAX_BROADCAST) return `متن پیام حداکثر ${MAX_BROADCAST.toLocaleString("fa-IR-u-nu-latn")} نویسه است.`;
  return null;
}

export type BroadcastPhase = "preparing" | "sending" | "finished" | "stopped";

// Truthful phase from persisted counts: queued is never shown as delivered.
export function broadcastPhase(item: Pick<BroadcastItem, "expanded" | "pending" | "stopped_at">): BroadcastPhase {
  if (item.stopped_at) return "stopped";
  if (!item.expanded) return "preparing";
  return item.pending > 0 ? "sending" : "finished";
}

export const PHASE_LABELS: Record<BroadcastPhase, string> = {
  preparing: "در حال آماده‌سازی فهرست گیرندگان",
  sending: "در حال ارسال",
  finished: "پایان یافته",
  stopped: "متوقف‌شده؛ گیرندگان باقی‌مانده پیام را دریافت نمی‌کنند",
};

export interface Segment { key: "sent" | "failed" | "uncertain" | "skipped" | "pending"; label: string; value: number; tone: "good" | "bad" | "warn" | "neutral" | "info" }

export function segments(item: Pick<BroadcastItem, "sent" | "failed" | "uncertain" | "skipped" | "pending">): Segment[] {
  return [
    { key: "sent", label: "ارسال‌شده", value: item.sent, tone: "good" },
    { key: "failed", label: "ناموفق", value: item.failed, tone: "bad" },
    { key: "uncertain", label: "نامشخص (تکرار نمی‌شود)", value: item.uncertain, tone: "warn" },
    { key: "skipped", label: "ردشده (مسدود یا غیرمجاز)", value: item.skipped, tone: "neutral" },
    { key: "pending", label: "در صف", value: item.pending, tone: "info" },
  ];
}

// Share of queued recipients with a final outcome; null before expansion queued anyone.
export function resolvedShare(item: Pick<BroadcastItem, "queued" | "pending">): number | null {
  if (item.queued <= 0) return null;
  return Math.min(1, Math.max(0, (item.queued - item.pending) / item.queued));
}

export const DELIVERY_REASONS: Record<string, string> = {
  "telegram.forbidden": "کاربر ربات را مسدود کرده است",
  "telegram.chat_not_found": "گفت‌وگو با کاربر پیدا نشد",
  "telegram.bad_request": "تلگرام درخواست را نپذیرفت",
  "telegram.message_too_long": "پیام برای تلگرام طولانی است",
  "telegram.source_missing": "پیام منبع در ربات پیدا نشد",
  "telegram.unsupported_source": "نوع پیام منبع قابل ارسال نیست",
  "telegram.flood": "محدودیت سرعت تلگرام",
  "telegram.transient": "خطای موقت شبکه",
  "telegram.unauthorized": "توکن ربات نامعتبر است",
  "telegram.unexpected": "خطای پیش‌بینی‌نشده",
  "telegram.uncertain": "نتیجهٔ ارسال معلوم نشد؛ برای جلوگیری از ارسال تکراری دوباره ارسال نمی‌شود",
  "notification.skipped": "کاربر مسدود، غیرفعال یا خارج از شرایط دریافت است",
};

export function reasonLabel(code: string | null): string {
  return code ? (DELIVERY_REASONS[code] ?? "سایر موارد") : "بدون کد خطا";
}

// ------------------------------------------------------------------ notification templates

export interface TemplateCatalogEntry { default: string; variables: string[]; mandatory: boolean }
export interface TemplateOverride { enabled?: boolean; text?: string | null }
export interface TemplateCatalog {
  catalog: Record<string, TemplateCatalogEntry>;
  overrides: Record<string, TemplateOverride>;
  revision: string | null;
  updated_at: string | null;
}

export interface TemplateGroup { key: string; title: string }

export const TEMPLATE_GROUPS: readonly TemplateGroup[] = [
  { key: "payments", title: "پرداخت" },
  { key: "provisioning", title: "آماده‌سازی و تحویل سرویس" },
  { key: "usage", title: "مصرف و انقضا" },
  { key: "renewals", title: "تمدید و تمدید خودکار" },
  { key: "trials", title: "سرویس تست" },
  { key: "gifts", title: "هدیه" },
  { key: "refunds", title: "بازپرداخت" },
  { key: "referrals", title: "معرفی و پورسانت" },
  { key: "support", title: "گفت‌وگوهای پشتیبانی" },
  { key: "links", title: "تغییر لینک و حذف سرویس" },
  { key: "service_end", title: "پایان سرویس و یادآوری‌ها" },
  { key: "other", title: "سایر اعلان‌ها" },
];

// Persian names and explanations for the backend's event keys (presentation only). The catalog
// itself always comes from the backend; an unknown future key falls back to «سایر اعلان‌ها».
export const TEMPLATE_INFO: Record<string, { group: string; title: string; help: string }> = {
  payment_confirmed: { group: "payments", title: "تأیید پرداخت", help: "پس از تسویهٔ پرداخت سفارش برای خریدار ارسال می‌شود." },
  payment_rejected: { group: "payments", title: "رد رسید پرداخت", help: "وقتی رسید رد می‌شود؛ دلیل نوشته‌شده توسط بررسی‌کننده به مشتری نمایش داده می‌شود." },
  payment_cash_credited: { group: "payments", title: "واریز مبلغ واقعی به کیف پول", help: "وقتی بررسی‌کننده مبلغ واقعی واریزی را به کیف پول نقدی اضافه می‌کند." },
  topup_credited: { group: "payments", title: "تأیید شارژ کیف پول", help: "پس از تأیید پرداخت شارژ؛ پاداش در صورت وجود در همین پیام ذکر می‌شود." },
  transfer_received: { group: "payments", title: "دریافت انتقال کیف پول", help: "برای گیرندهٔ انتقال نقدی از کاربر دیگر؛ هویت فرستنده نمایش داده نمی‌شود." },
  fulfillment_delayed: { group: "provisioning", title: "تأخیر در آماده‌سازی", help: "وقتی پرداخت ثبت شده ولی ساخت سرویس طول کشیده است." },
  service_ready: { group: "provisioning", title: "آماده شدن سرویس", help: "پس از ساخت موفق سرویس؛ زمان سرویس از اولین اتصال شروع می‌شود." },
  service_activated: { group: "provisioning", title: "اولین اتصال", help: "وقتی اولین اتصال سرویس ثبت و اعتبار آن شروع می‌شود." },
  traffic_warning: { group: "usage", title: "هشدار مصرف حجم", help: "با رسیدن مصرف به آستانه‌های تنظیم‌شده؛ در هر دوره فقط بالاترین آستانه یک‌بار." },
  time_warning: { group: "usage", title: "هشدار زمان باقی‌مانده", help: "با رسیدن زمان باقی‌مانده به آستانه‌های تنظیم‌شده؛ فقط فوری‌ترین مورد یک‌بار." },
  traffic_exhausted: { group: "service_end", title: "پیام اول: پایان حجم", help: "یک‌بار در هر دوره، وقتی حجم سرویس تمام می‌شود؛ زمان آن در «پایان سرویس» تنظیم می‌شود." },
  service_expired: { group: "service_end", title: "پیام اول: پایان اعتبار", help: "یک‌بار در هر دوره، وقتی اعتبار زمانی سرویس تمام می‌شود؛ زمان آن در «پایان سرویس» تنظیم می‌شود." },
  service_end_reminder: { group: "service_end", title: "پیام دوم: یادآوری خرید مجدد", help: "در مهلت پیش از حذف سرویس پایان‌یافته، یک‌بار در هر دوره." },
  service_end_final: { group: "service_end", title: "پیام سوم: نزدیک بودن حذف", help: "آخرین یادآوری پیش از حذف خودکار سرویس، یک‌بار در هر دوره." },
  renewal_succeeded: { group: "renewals", title: "تمدید موفق", help: "پس از تمدید دستی موفق سرویس." },
  renewal_disabled: { group: "renewals", title: "تمدید سرویس غیرفعال", help: "تمدید ثبت شده اما سرویس تا فعال‌سازی مجاز غیرفعال می‌ماند." },
  auto_renew_succeeded: { group: "renewals", title: "تمدید خودکار موفق", help: "پس از تمدید خودکار موفق از کیف پول." },
  auto_renew_waiting_balance: { group: "renewals", title: "کمبود موجودی تمدید خودکار", help: "تمدید خودکار به دلیل موجودی ناکافی انجام نشد." },
  auto_renew_confirmation: { group: "renewals", title: "نیاز به تأیید تمدید خودکار", help: "پس از شارژ، تمدید خودکار منتظر تأیید مشتری است." },
  auto_renew_plan_unavailable: { group: "renewals", title: "پلن تمدید خودکار در دسترس نیست", help: "پلن قبلی دیگر قابل فروش نیست." },
  auto_renew_legacy_closed: { group: "renewals", title: "تمدید پلن پنل قبلی بسته شد", help: "پس از تعویض پنل، سرویس پنل قبلی تمدید نمی‌شود و مشتری به خرید پلن جدید هدایت می‌شود." },
  auto_renew_sold_out: { group: "renewals", title: "ظرفیت پلن تمدید خودکار تمام شده", help: "موجودی پلن برای تمدید خودکار کافی نبود." },
  auto_renew_paused: { group: "renewals", title: "توقف تمدید خودکار توسط مدیریت", help: "وقتی مدیریت تمدید خودکار را موقتاً متوقف کرده است." },
  test_ready: { group: "trials", title: "آماده شدن سرویس تست", help: "پس از ساخت سرویس تست رایگان." },
  test_expired: { group: "service_end", title: "پیام اول: پایان سرویس تست", help: "وقتی مهلت سرویس تست تمام می‌شود؛ زمان آن در «پایان سرویس» تنظیم می‌شود." },
  gift_purchaser: { group: "gifts", title: "وضعیت هدیه برای خریدار", help: "وضعیت هدیهٔ خریداری‌شده برای فرستنده." },
  gift_recipient: { group: "gifts", title: "دریافت هدیه", help: "برای گیرندهٔ هدیه با مشخصات حجم و مدت." },
  refund_update: { group: "refunds", title: "به‌روزرسانی بازپرداخت", help: "تغییر وضعیت درخواست بازپرداخت مشتری." },
  referral_joined: { group: "referrals", title: "دعوت موفق زیرمجموعه", help: "وقتی کاربر جدید با لینک دعوت عضو می‌شود؛ دعوت‌های هر یک ساعت در همان پیام شمرده می‌شوند." },
  referral_earned: { group: "referrals", title: "پورسانت معرفی", help: "پس از واریز پورسانت خرید زیرمجموعه؛ خریدهای هر یک ساعت با جمع پورسانت در همان پیام به‌روز می‌شوند." },
  support_reply: { group: "support", title: "پاسخ جدید پشتیبانی", help: "وقتی ادمین به تیکت مشتری پاسخ می‌دهد." },
  support_closed: { group: "support", title: "بسته شدن تیکت", help: "وقتی پشتیبانی تیکت را می‌بندد." },
  link_rotated: { group: "links", title: "تغییر لینک سرویس", help: "پس از تغییر موفق لینک و اطلاعات اتصال." },
  link_rotation_failed: { group: "links", title: "ناموفق بودن تغییر لینک", help: "تغییر لینک انجام نشد و لینک فعلی معتبر است." },
  service_deleted: { group: "links", title: "حذف سرویس", help: "پس از حذف کامل سرویس به درخواست مشتری." },
};

export const VARIABLE_INFO: Record<string, { title: string; sample: string }> = {
  customer_name: { title: "نام کاربری مشتری", sample: "@sample_customer" },
  brand: { title: "نام برند فروشگاه", sample: "Azumi VPN" },
  amount: { title: "مبلغ (تومان)", sample: "250,000" },
  plan: { title: "نام پلن", sample: "پلن طلایی 30 روزه" },
  service: { title: "نام سرویس", sample: "سرویس شخصی" },
  expiry: { title: "پایان اعتبار", sample: "1405/08/20 ساعت 18:00" },
  percent: { title: "درصد مصرف", sample: "80" },
  remaining: { title: "حجم باقی‌مانده", sample: "20 گیگابایت" },
  left: { title: "زمان باقی‌مانده", sample: "24 ساعت" },
  status: { title: "متن وضعیت", sample: "هدیهٔ شما ارسال شد." },
  sender: { title: "فرستندهٔ هدیه", sample: "@gift_sender" },
  traffic: { title: "حجم", sample: "50 گیگابایت" },
  days: { title: "تعداد روز", sample: "30" },
  detail: { title: "جزئیات", sample: "50,000 تومان پورسانت ثبت شد." },
  count: { title: "تعداد در این یک ساعت", sample: "3" },
  total: { title: "جمع پورسانت واریزی (تومان)", sample: "12,500" },
  ticket: { title: "شمارهٔ تیکت", sample: "1042" },
  bonus: { title: "سطر پاداش شارژ (در صورت وجود)", sample: "\n🎁 پاداش شارژ: 25,000 تومان اعتبار هدیه" },
  title: { title: "عنوان پرداخت", sample: "شارژ کیف پول" },
  reason: { title: "دلیل رد", sample: "مبلغ رسید با مبلغ سفارش یکسان نیست." },
  end_reason: { title: "علت پایان سرویس", sample: "اتمام حجم" },
  removal_in: { title: "زمان باقی‌مانده تا حذف", sample: "4 روز" },
};

export function templateInfo(key: string): { group: string; title: string; help: string } {
  return TEMPLATE_INFO[key] ?? { group: "other", title: key, help: "اعلان ثبت‌شده در سامانه." };
}

export function variableTitle(name: string): string {
  return VARIABLE_INFO[name]?.title ?? name;
}

export interface TemplateRow {
  key: string;
  info: { group: string; title: string; help: string };
  entry: TemplateCatalogEntry;
  override: TemplateOverride | null;
  enabled: boolean;
  customized: boolean;
  effective: string;
}

export function templateRows(data: TemplateCatalog): TemplateRow[] {
  return Object.entries(data.catalog).map(([key, entry]) => {
    const override = data.overrides[key] ?? null;
    const enabled = override?.enabled !== false;
    const text = override?.text ?? null;
    return { key, info: templateInfo(key), entry, override, enabled, customized: text !== null, effective: text ?? entry.default };
  });
}

export function groupRows(rows: readonly TemplateRow[]): { group: TemplateGroup; rows: TemplateRow[] }[] {
  return TEMPLATE_GROUPS.map((group) => ({ group, rows: rows.filter((row) => row.info.group === group.key) })).filter((entry) => entry.rows.length > 0);
}

export const MAX_TEMPLATE = 1500;

export type Token = { kind: "text"; value: string } | { kind: "var"; name: string };

// Mirrors Python str.format placeholder parsing used by the backend: "{{"/"}}" are literal
// braces, "{name}" is a variable; any format spec, conversion, attribute or unmatched brace is
// invalid. Returns null when the template would be rejected.
export function parseTemplate(text: string): Token[] | null {
  const tokens: Token[] = [];
  let buffer = "";
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (char === "{") {
      if (text[index + 1] === "{") {
        buffer += "{";
        index += 1;
        continue;
      }
      const end = text.indexOf("}", index + 1);
      if (end < 0) return null;
      const name = text.slice(index + 1, end);
      if (!/^[a-z_]+$/.test(name)) return null;
      if (buffer) tokens.push({ kind: "text", value: buffer });
      buffer = "";
      tokens.push({ kind: "var", name });
      index = end;
    } else if (char === "}") {
      if (text[index + 1] !== "}") return null;
      buffer += "}";
      index += 1;
    } else {
      buffer += char;
    }
  }
  if (buffer) tokens.push({ kind: "text", value: buffer });
  return tokens;
}

export function templateProblem(text: string, allowed: readonly string[]): string | null {
  if (!text.trim()) return "متن اعلان خالی است.";
  if (text.length > MAX_TEMPLATE) return `متن اعلان حداکثر ${MAX_TEMPLATE.toLocaleString("fa-IR-u-nu-latn")} نویسه است.`;
  const tokens = parseTemplate(text);
  if (!tokens) return "آکولاد نامعتبر است. متغیرها را فقط به شکل {نام} بنویسید؛ برای خود آکولاد {{ یا }} بنویسید.";
  const unknown = tokens.filter((token): token is { kind: "var"; name: string } => token.kind === "var" && !allowed.includes(token.name));
  if (unknown.length) return `متغیر مجاز نیست: ${[...new Set(unknown.map((token) => token.name))].join("، ")}`;
  return null;
}

// Simulated preview with sample values; variable values are plain text (never markup).
export function renderPreview(text: string, allowed: readonly string[]): string | null {
  const tokens = parseTemplate(text);
  if (!tokens) return null;
  const rendered = tokens
    .map((token) => (token.kind === "text" ? token.value : allowed.includes(token.name) ? (VARIABLE_INFO[token.name]?.sample ?? "—") : `{${token.name}}`))
    .join("");
  return rendered.slice(0, 4000);
}

export function insertAt(text: string, start: number, end: number, insert: string): { text: string; caret: number } {
  const safeStart = Math.max(0, Math.min(start, text.length));
  const safeEnd = Math.max(safeStart, Math.min(end, text.length));
  return { text: text.slice(0, safeStart) + insert + text.slice(safeEnd), caret: safeStart + insert.length };
}

export interface TemplateSave { expected_revision: string | null; enabled: boolean; text: string | null }

// Restore default = enabled with no custom text (the backend then removes the override).
export function buildTemplateSave(revision: string | null, enabled: boolean, text: string, entry: TemplateCatalogEntry): TemplateSave {
  const custom = text === entry.default ? null : text;
  return { expected_revision: revision, enabled: entry.mandatory ? true : enabled, text: custom };
}

export const STUDIO_ERRORS: Record<string, string> = {
  stale: "ادمین دیگری در این فاصله اعلان‌ها را تغییر داده است. نسخهٔ تازه بارگذاری شد؛ تغییر خود را دوباره اعمال کنید.",
  mandatory_template: "این اعلان اجباری است و غیرفعال نمی‌شود.",
  invalid_placeholder: "متن شامل متغیر یا قالب‌بندی غیرمجاز است.",
};

// ------------------------------------------------------------------ alert thresholds

export interface UsageThreshold { percentage: number; enabled: boolean }
export interface TimeThreshold { seconds: number; enabled: boolean }
export interface AlertSettings { usage: UsageThreshold[]; time: TimeThreshold[] }
export const MAX_THRESHOLDS = 10;

export type TimeUnit = "minute" | "hour" | "day";
export const UNIT_SECONDS: Record<TimeUnit, number> = { minute: 60, hour: 3600, day: 86400 };
export const UNIT_LABELS: Record<TimeUnit, string> = { minute: "دقیقه", hour: "ساعت", day: "روز" };

// Largest unit that represents the stored seconds exactly (no rounding of saved values).
export function splitSeconds(seconds: number): { value: number; unit: TimeUnit } | null {
  for (const unit of ["day", "hour", "minute"] as const) {
    if (seconds > 0 && seconds % UNIT_SECONDS[unit] === 0) return { value: seconds / UNIT_SECONDS[unit], unit };
  }
  return null;
}

export function durationLabel(seconds: number): string {
  const split = splitSeconds(seconds);
  return split ? `${split.value.toLocaleString("fa-IR-u-nu-latn")} ${UNIT_LABELS[split.unit]}` : `${seconds.toLocaleString("fa-IR-u-nu-latn")} ثانیه`;
}

export function thresholdProblem(settings: AlertSettings): string | null {
  if (settings.usage.length > MAX_THRESHOLDS || settings.time.length > MAX_THRESHOLDS) return "حداکثر 10 آستانه برای هر نوع مجاز است.";
  for (const item of settings.usage) {
    if (!Number.isInteger(item.percentage) || item.percentage < 1 || item.percentage > 99) return "درصد مصرف باید عددی صحیح بین 1 تا 99 باشد.";
  }
  for (const item of settings.time) {
    if (!Number.isInteger(item.seconds) || item.seconds < 1 || item.seconds > 31_536_000) return "زمان باقی‌مانده باید بین 1 دقیقه تا 365 روز باشد.";
  }
  if (new Set(settings.usage.map((t) => t.percentage)).size !== settings.usage.length) return "درصد تکراری مجاز نیست.";
  if (new Set(settings.time.map((t) => t.seconds)).size !== settings.time.length) return "زمان تکراری مجاز نیست.";
  return null;
}

export function sortedThresholds(settings: AlertSettings): AlertSettings {
  return {
    usage: [...settings.usage].sort((a, b) => a.percentage - b.percentage),
    time: [...settings.time].sort((a, b) => b.seconds - a.seconds),
  };
}

// ------------------------------------------------------------------ service end (Issue #102)

// Mirrors renewal_settings.ServiceEndConfiguration (the backend validates again).
export interface ServiceEndSettings {
  auto_delete_enabled: boolean;
  retention_days: number;
  reminders_enabled: boolean;
  reminders: number[]; // hours after the end, in order; 0-3 messages
  buy_button_text: string;
}
export const MAX_REMINDERS = 3;
export const BUTTON_TEXT_MAX = 40;
// The template each message uses, by position (the first has one per end reason).
export const REMINDER_TEMPLATES: string[][] = [
  ["traffic_exhausted", "service_expired", "test_expired"],
  ["service_end_reminder"],
  ["service_end_final"],
];
export const REMINDER_TITLES = ["پیام اول: اعلام پایان سرویس", "پیام دوم: یادآوری خرید مجدد", "پیام سوم: نزدیک بودن حذف"];

export function serviceEndProblem(settings: ServiceEndSettings): string | null {
  const days = settings.retention_days;
  if (!Number.isInteger(days) || days < 1 || days > 90) return "مدت نگهداری باید عددی صحیح بین 1 تا 90 روز باشد.";
  if (settings.reminders.length > MAX_REMINDERS) return "حداکثر سه پیام یادآوری مجاز است.";
  if (settings.reminders.some((hours) => !Number.isInteger(hours) || hours < 0 || hours > 90 * 24)) return "زمان هر پیام باید تعداد ساعت صحیح پس از پایان سرویس باشد.";
  if (settings.reminders.some((hours, index) => index > 0 && hours <= settings.reminders[index - 1])) return "زمان پیام‌ها باید به ترتیب و هر پیام بعد از پیام قبلی باشد.";
  if (settings.auto_delete_enabled && settings.reminders.length && settings.reminders[settings.reminders.length - 1] >= days * 24) return "همهٔ پیام‌ها باید پیش از زمان حذف سرویس ارسال شوند.";
  const text = settings.buy_button_text.trim();
  if (!text) return "متن دکمهٔ خرید لازم است.";
  if (settings.buy_button_text.length > BUTTON_TEXT_MAX) return "متن دکمهٔ خرید حداکثر 40 نویسه است.";
  if (containsInternalName(settings.buy_button_text)) return "نام داخلی پروژه در متن دکمه مجاز نیست.";
  return null;
}

// What a customer sees after a service ends, in order (preview only).
export function serviceEndTimeline(settings: ServiceEndSettings): { at: number; label: string }[] {
  const steps = (settings.reminders_enabled ? settings.reminders : []).map((hours, index) => ({ at: hours, label: REMINDER_TITLES[index] ?? `پیام ${index + 1}` }));
  if (settings.auto_delete_enabled) steps.push({ at: settings.retention_days * 24, label: "حذف دائمی سرویس از پنل" });
  return steps;
}

export function hoursLabel(hours: number): string {
  if (hours === 0) return "همان لحظهٔ پایان";
  if (hours % 24 === 0) return `${(hours / 24).toLocaleString("fa-IR-u-nu-latn")} روز بعد`;
  return `${hours.toLocaleString("fa-IR-u-nu-latn")} ساعت بعد`;
}

// ------------------------------------------------------------------ support settings

export interface SupportConfig { label: string; message: string; contact_url: string | null }
export const SUPPORT_LIMITS = { label: 200, message: 4000, url: 2048 } as const;

export function supportProblems(config: SupportConfig): Partial<Record<keyof SupportConfig, string>> {
  const problems: Partial<Record<keyof SupportConfig, string>> = {};
  if (!config.label.trim()) problems.label = "عنوان دکمه لازم است.";
  else if (config.label.length > SUPPORT_LIMITS.label) problems.label = "عنوان حداکثر 200 نویسه است.";
  if (config.message.length > SUPPORT_LIMITS.message) problems.message = "پیام حداکثر 4000 نویسه است.";
  if (config.contact_url) {
    let ok = false;
    try {
      const url = new URL(config.contact_url);
      ok = (url.protocol === "https:" || url.protocol === "http:") && Boolean(url.hostname) && config.contact_url.length <= SUPPORT_LIMITS.url;
    } catch {
      ok = false;
    }
    if (!ok) problems.contact_url = "یک نشانی کامل با https:// وارد کنید؛ مثلاً https://t.me/your_support";
  }
  return problems;
}

export function normalizeSupport(config: SupportConfig): SupportConfig {
  const url = config.contact_url?.trim() ?? "";
  return { label: config.label.trim(), message: config.message.replace(/\s+$/u, ""), contact_url: url ? url : null };
}
