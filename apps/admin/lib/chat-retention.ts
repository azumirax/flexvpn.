// Stage 5E (spec §4.8, §6.3): how long routine bot messages stay in a chat. The server reports the
// value in force for each kind and its source; an explicitly set environment variable wins and is
// not editable here. The form edits whole minutes; the API takes seconds. Pure, unit-tested.

export const RETENTION_KEYS = ["short_seconds", "status_seconds", "rejection_seconds"] as const;
export type RetentionKey = (typeof RETENTION_KEYS)[number];
export type RetentionSource = "environment" | "panel" | "default";

export interface ChatRetention {
  effective: Record<RetentionKey, number>;
  sources: Record<RetentionKey, RetentionSource>;
  panel: Partial<Record<RetentionKey, number>> | null;
  revision: string | null;
  limits: Record<RetentionKey, [number, number]>;
}

// Backend defaults (ChatRetentionConfiguration); sent for a value fixed by the environment so the
// published panel configuration stays complete without copying the environment value into it.
export const RETENTION_DEFAULTS: Record<RetentionKey, number> = { short_seconds: 600, status_seconds: 10_800, rejection_seconds: 3_600 };

export const RETENTION_LABELS: Record<RetentionKey, { title: string; text: string }> = {
  short_seconds: { title: "پیام‌های کوتاه", text: "پیام‌های گذرا مثل «کپی شد» یا راهنمای کوتاه." },
  status_seconds: { title: "پیام‌های وضعیت", text: "پیام‌های وضعیت مثل «پرداخت در حال بررسی» یا «سرویس در حال آماده‌سازی»." },
  rejection_seconds: { title: "پیام‌های رد", text: "پیام رد رسید یا درخواست؛ کمی بیشتر می‌ماند تا کاربر آن را ببیند." },
};

export const SOURCE_LABELS: Record<RetentionSource, string> = {
  environment: "تنظیم سرور (متغیر محیطی)", panel: "پنل مدیریت", default: "پیش‌فرض",
};

export type RetentionForm = Record<RetentionKey, string>;

export function retentionForm(data: ChatRetention): RetentionForm {
  return Object.fromEntries(RETENTION_KEYS.map((key) => [key, String(Math.round(data.effective[key] / 60))])) as RetentionForm;
}

export function minutesText(seconds: number): string {
  const minutes = Math.round(seconds / 60);
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  const n = (value: number) => value.toLocaleString("fa-IR-u-nu-latn");
  if (!hours) return `${n(minutes)} دقیقه`;
  return rest ? `${n(hours)} ساعت و ${n(rest)} دقیقه` : `${n(hours)} ساعت`;
}

export type RetentionResult =
  | { ok: true; payload: Record<RetentionKey, number> }
  | { ok: false; error: string; key: RetentionKey };

// Environment-fixed values are never sent from the form; the published panel value (or the
// default) is kept for them.
export function buildRetention(form: RetentionForm, data: ChatRetention): RetentionResult {
  const payload = {} as Record<RetentionKey, number>;
  for (const key of RETENTION_KEYS) {
    if (data.sources[key] === "environment") {
      payload[key] = data.panel?.[key] ?? RETENTION_DEFAULTS[key];
      continue;
    }
    const text = form[key].trim().replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d)));
    if (!/^\d{1,6}$/.test(text)) return { ok: false, error: `«${RETENTION_LABELS[key].title}» باید عدد صحیح دقیقه باشد.`, key };
    const seconds = Number(text) * 60;
    const [min, max] = data.limits[key];
    if (seconds < min || seconds > max) {
      return { ok: false, error: `«${RETENTION_LABELS[key].title}» باید بین ${minutesText(min)} و ${minutesText(max)} باشد.`, key };
    }
    payload[key] = seconds;
  }
  return { ok: true, payload };
}
