// Mission Control / Pulse presentation over GET /api/admin/operations/overview. Pure, unit-tested.
// Urgency thresholds below are display hints only; they never change a backend state.

export interface Signal {
  key: string;
  count: number;
  capped: boolean;
  oldest_at: string | null;
}

export interface Overview {
  observed_at: string;
  signals: Signal[];
  readiness: Record<string, boolean> | null;
  sms_devices: { total: number; health: Record<string, number>; last_heartbeat_at: string | null } | null;
  providers: { enabled_connections: number; latest_group_verified_at: string | null } | null;
  outbox: { pending: Signal; failed: Signal } | null;
}

export interface SignalMeta {
  title: string;
  hint: string;
  href: string;
  // Age (minutes) of the oldest waiting item after which the card is marked urgent.
  urgentAfterMinutes: number;
}

export const SIGNALS: Record<string, SignalMeta> = {
  payment_reviews_pending: { title: "رسیدهای در انتظار بررسی", hint: "پرداخت‌هایی که سیستم نتوانست خودکار تأیید کند و تصمیم مدیر لازم دارند.", href: "/payments", urgentAfterMinutes: 30 },
  refunds_pending_review: { title: "درخواست‌های بازپرداخت", hint: "منتظر بررسی طبق سیاست بازپرداخت.", href: "/refunds?state=PENDING_REVIEW", urgentAfterMinutes: 24 * 60 },
  refunds_payout_pending: { title: "واریزهای بانکی بازپرداخت", hint: "تأیید شده‌اند و منتظر ثبت واریز دستی هستند.", href: "/refunds?state=BANK_PAYOUT_PENDING", urgentAfterMinutes: 24 * 60 },
  fulfillment_manual_review: { title: "تحویل نیازمند بررسی", hint: "سفارش‌های پرداخت‌شده‌ای که تحویل خودکار آن‌ها متوقف شده است.", href: "/orders?fulfillment=manual_review", urgentAfterMinutes: 15 },
  fulfillment_delayed: { title: "تحویل با تأخیر", hint: "سفارش‌های پرداخت‌شده‌ای که تحویل آن‌ها با خطا تکرار می‌شود.", href: "/orders?fulfillment=delayed", urgentAfterMinutes: 15 },
  services_error: { title: "سرویس‌های دارای خطا", hint: "سرویس‌هایی که ساخت یا همگام‌سازی آن‌ها به خطا خورده است.", href: "/services?state=error", urgentAfterMinutes: 60 },
  provider_operations_uncertain: { title: "عملیات نامطمئن سرویس‌دهنده", hint: "نتیجهٔ عملیات روی پنل معلوم نیست و تا روشن‌شدن تکرار نمی‌شود.", href: "/providers#operations", urgentAfterMinutes: 30 },
  sms_unprocessed: { title: "پیامک‌های در صف پردازش", hint: "پیامک‌های دریافتی که هنوز تفسیر نشده‌اند.", href: "/sms", urgentAfterMinutes: 10 },
};

export type Urgency = "clear" | "attention" | "urgent";

export function urgency(signal: Signal, now = Date.now()): Urgency {
  if (signal.count <= 0) return "clear";
  const meta = SIGNALS[signal.key];
  const oldest = signal.oldest_at ? new Date(signal.oldest_at).valueOf() : Number.NaN;
  if (meta && Number.isFinite(oldest) && now - oldest >= meta.urgentAfterMinutes * 60_000) return "urgent";
  return "attention";
}

export function countLabel(signal: Pick<Signal, "count" | "capped">): string {
  const value = signal.count.toLocaleString("fa-IR-u-nu-latn");
  return signal.capped ? `${value}+` : value;
}

// Known signals only (unknown keys from a newer backend are ignored), most urgent first.
export function actionItems(overview: Overview | null, now = Date.now()): (Signal & { meta: SignalMeta; urgency: Urgency })[] {
  if (!overview) return [];
  const rank: Record<Urgency, number> = { urgent: 0, attention: 1, clear: 2 };
  return overview.signals
    .filter((signal) => SIGNALS[signal.key])
    .map((signal) => ({ ...signal, meta: SIGNALS[signal.key], urgency: urgency(signal, now) }))
    .sort((a, b) => rank[a.urgency] - rank[b.urgency] || Object.keys(SIGNALS).indexOf(a.key) - Object.keys(SIGNALS).indexOf(b.key));
}

export type PulseStatus = "healthy" | "warning" | "error" | "stale" | "unavailable";

// Readiness and heartbeat rows are live observations at `observed_at`.
export const PULSE_LABELS: Record<PulseStatus, string> = {
  healthy: "سالم در زمان مشاهده", warning: "نیازمند توجه", error: "خطا", stale: "قدیمی", unavailable: "نامشخص",
};

// PasarGuard group verification is a recorded past check, never live panel health; it gets its
// own wording so a recent verification cannot read as "provider healthy".
export const PROVIDER_LABELS: Record<PulseStatus, string> = {
  healthy: "تأیید اخیر گروه‌ها", warning: "بدون اتصال یا تأیید", error: "خطا", stale: "تأیید قدیمی", unavailable: "نامشخص",
};

// The overview is a snapshot; once it is older than this on screen it is marked stale.
export const SNAPSHOT_STALE_MS = 2 * 60_000;
export const PROVIDER_VERIFIED_STALE_MS = 24 * 3600_000;
export const OUTBOX_DELAY_MS = 10 * 60_000;

export function snapshotStale(fetchedAt: number | null, now = Date.now()): boolean {
  return fetchedAt === null || now - fetchedAt > SNAPSHOT_STALE_MS;
}

export function readinessStatus(value: boolean | undefined): PulseStatus {
  return value === undefined ? "unavailable" : value ? "healthy" : "error";
}

export function smsStatus(devices: Overview["sms_devices"]): PulseStatus {
  if (!devices || devices.total === 0) return "unavailable";
  if ((devices.health.OFFLINE ?? 0) > 0) return "error";
  if ((devices.health.STALE ?? 0) > 0) return "warning";
  if ((devices.health.ONLINE ?? 0) === 0) return "warning";
  return "healthy";
}

export function providerStatus(providers: Overview["providers"], now = Date.now()): PulseStatus {
  if (!providers) return "unavailable";
  if (providers.enabled_connections === 0 || !providers.latest_group_verified_at) return "warning";
  const verified = new Date(providers.latest_group_verified_at).valueOf();
  if (!Number.isFinite(verified)) return "unavailable";
  return now - verified > PROVIDER_VERIFIED_STALE_MS ? "stale" : "healthy";
}

export function outboxStatus(outbox: Overview["outbox"], now = Date.now()): PulseStatus {
  if (!outbox) return "unavailable";
  if (outbox.failed.count > 0) return "error";
  const oldest = outbox.pending.oldest_at ? new Date(outbox.pending.oldest_at).valueOf() : Number.NaN;
  if (outbox.pending.count > 0 && Number.isFinite(oldest) && now - oldest > OUTBOX_DELAY_MS) return "warning";
  return "healthy";
}

export function pulseTone(status: PulseStatus): "good" | "warn" | "bad" | "neutral" {
  return status === "healthy" ? "good" : status === "error" ? "bad" : status === "unavailable" ? "neutral" : "warn";
}

// Relative Persian age ("5 دقیقه پیش") for a timestamp; "—" when missing or invalid.
export function ago(value: string | null | undefined, now = Date.now()): string {
  if (!value) return "—";
  const time = new Date(value).valueOf();
  if (!Number.isFinite(time)) return "—";
  const minutes = Math.max(0, Math.round((now - time) / 60_000));
  if (minutes < 1) return "همین حالا";
  if (minutes < 60) return `${minutes.toLocaleString("fa-IR-u-nu-latn")} دقیقه پیش`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours.toLocaleString("fa-IR-u-nu-latn")} ساعت پیش`;
  return `${Math.round(hours / 24).toLocaleString("fa-IR-u-nu-latn")} روز پیش`;
}
