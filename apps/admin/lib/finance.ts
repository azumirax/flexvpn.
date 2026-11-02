// Commerce/finance vocabularies and payload builders (no framework imports; unit-tested).

import { exactTomanToRials, nonNegativeInt, normalizeDigits, percentToBps, positiveInt, tomanToRials, wholeToman } from "./money.ts";

export const ORDER_STATUS: Record<string, string> = {
  pending: "در انتظار تأمین", reserved: "در انتظار پرداخت", paid: "پرداخت‌شده",
  cancelled: "لغوشده", invalidated: "نامعتبرشده",
};
export const ORDER_KIND: Record<string, string> = { purchase: "خرید", renewal: "تمدید" };
export const ATTEMPT_STATUS: Record<string, string> = {
  awaiting_evidence: "در انتظار واریز", evidence_submitted: "رسید ارسال شد", expired: "منقضی",
  cancelled: "لغوشده", accepted: "تأییدشده",
};
export const FUNDING_MODE: Record<string, string> = { cash: "نقدی", bonus: "اعتبار هدیه", combined: "ترکیبی" };
export const HOLD_STATUS: Record<string, string> = { active: "رزرو فعال", released: "آزادشده", consumed: "مصرف‌شده" };
export const FULFILLMENT: Record<string, string> = { pending: "در انتظار تحویل", delivered: "تحویل‌شده", manual_review: "نیازمند بررسی" };
// Orders-list filter values accepted by GET /admin/orders?fulfillment= ("delayed" = pending with a
// recorded delivery problem, the same rule as the Mission Control signal).
export const FULFILLMENT_FILTER: Record<string, string> = {
  manual_review: "نیازمند بررسی", delayed: "با تأخیر (خطای تکرارشونده)", pending: "در انتظار تحویل", delivered: "تحویل‌شده",
};
export const DECISIONS: Record<string, string> = {
  ACCEPT: "تأیید برای سفارش", AUTO_ACCEPT: "تأیید خودکار", CASH_CREDIT: "واریز به کیف پول نقدی", REJECT: "رد / نامرتبط",
};
// Same texts as backend flexvpn/payment_reasons.py (Telegram); a backend test keeps them equal.
export const REVIEW_REASONS: Record<string, string> = {
  AMOUNT_MISMATCH: "مبلغ پیامک با مبلغ سفارش برابر نیست",
  ATTEMPT_EXPIRED: "مهلت پرداخت تمام شده بود",
  BANK_TIME_AT_CREATION: "واریز در همان دقیقهٔ ثبت سفارش؛ شاید پیش از سفارش بوده",
  BANK_TIME_AT_DEADLINE: "واریز در دقیقهٔ پایان مهلت و پیامک پس از مهلت رسید",
  BANK_TIME_INCONSISTENT: "زمان واریز پیامک با زمان دریافت آن هم‌خوان نیست",
  BANK_TIME_MISSING: "زمان واریز در پیامک بانک نیست",
  BANK_TIME_OUTSIDE_WINDOW: "زمان واریز خارج از مهلت پرداخت",
  DESTINATION_AMBIGUOUS: "حساب مقصد مبهم",
  DEVICE_DISABLED: "گوشی پیامک پیش از بررسی این پیامک توسط مدیر غیرفعال شد",
  NO_SMS_ROUTE: "کارت این پرداخت مسیر کامل پیامک بانکی ندارد؛ رسید فوراً بررسی دستی می‌شود",
  DEVICE_OFFLINE: "گوشی پیامک آفلاین شناخته شد (قاعدهٔ قبلی؛ دیگر مانع تأیید نیست)",
  LATE_CLAIM: "ادعای پرداخت دیرهنگام",
  MANUAL_MODE: "حالت بررسی دستی",
  MULTIPLE_CANDIDATES: "چند سفارش هم‌زمان با همین مبلغ",
  NO_CANDIDATE: "سفارش هم‌خوان پیدا نشد",
  NO_SMS: "پیامک واریز دریافت نشد؛ واریز را مستقیم در حساب بانکی بررسی کنید",
  NO_VALID_RECEIPT: "رسید به‌موقع ارسال نشده است",
  ORDER_CLOSED: "سفارش بسته شده بود",
  PARSER_DRIFT: "تحلیل‌گر پیامک معلق است",
  PARSER_SHADOW_MODE: "تحلیل‌گر در حالت آزمایشی",
  PLAN_SOLD_OUT: "موجودی پلن تمام شده است",
  PRIOR_HOLDER_MAY_HAVE_PAID: "خریدار قبلی همین مبلغ ممکن است دیرتر واریز کرده باشد",
  RECEIPT_LATE: "رسید یا ادعای پرداخت پس از مهلت",
  RECEIPT_REUSED: "فایل رسید قبلاً برای پرداخت دیگری استفاده شده",
  RESERVATION_REUSED: "مبلغ رزرو قبلاً استفاده شده (قاعدهٔ قدیمی)",
  REVIEW_FINALIZED: "بررسی قبلاً بسته شده بود",
  SENDER_OR_BANK_OFF: "فرستنده یا بانک غیرفعال",
  SETTLEMENT_BLOCKED: "تسویهٔ خودکار ممکن نشد",
  SMS_LATE: "پیامک پس از مهلت مجاز رسید",
  UNSUPPORTED_SMS_FORMAT: "پیامک واریز قابل‌خواندن نیست",
};
// Read-time attribution class of a bank credit (backend sms_reconciliation.credit_class).
export const MATCH_CLASS: Record<string, string> = {
  EXACT_CANDIDATE: "سفارش هم‌مبلغ دارد", AMBIGUOUS: "مبهم؛ بررسی دستی", UNMATCHED: "بدون سفارش هم‌خوان",
  SETTLED: "تسویهٔ یک پرداخت", RECONCILED: "واریز به کیف پول نقدی",
};
export const SMS_OUTCOMES: Record<string, string> = {
  PENDING: "در صف پردازش", SETTLED: "تسویه شد", REVIEW: "ارسال به بررسی", RETAINED: "نگهداری بدون اثر مالی",
  UNMATCHED: "بدون سفارش هم‌خوان", ATTACHED_TO_PAYMENT: "پیوست به پرداخت موجود", REVIEW_FINALIZED: "بررسی قبلاً بسته شده",
  RECONCILED: "واریز به کیف پول نقدی پس از بررسی بانک",
  WOULD_MATCH: "آزمایشی: تطبیق می‌شد", WOULD_REVIEW: "آزمایشی: بررسی می‌شد", WOULD_REJECT: "آزمایشی: رد می‌شد",
};
export const SMS_CATEGORY: Record<string, string> = {
  CREDIT: "واریز", DEBIT: "برداشت", PURCHASE: "خرید", OTP: "رمز پویا", UNKNOWN: "نامشخص",
};
export const DEVICE_HEALTH: Record<string, string> = { ONLINE: "متصل", STALE: "اتصال مشکوک", OFFLINE: "قطع استنباطی", DISABLED: "غیرفعال" };
export const PARSER_MODE: Record<string, string> = { OFF: "خاموش", SHADOW: "آزمایشی (بدون اثر)", AUTO: "خودکار", MANUAL: "دستی" };
export const PARSER_KEYS: Record<string, string> = { mellat: "قالب بانک ملت", tejarat: "قالب بانک تجارت", structured: "قالب ساخت‌یافته" };
export const DESTINATION_KIND: Record<string, string> = { card: "کارت", account: "حساب", iban: "شبا" };
// Why a card cannot take SMS-verified new payments (#42); configuration only, never telemetry.
export const SMS_READINESS: Record<string, string> = {
  MANUAL_MODE: "حالت تأیید دستی پرداخت فعال است",
  NOT_CARD: "فقط کارت بانکی برای پرداخت جدید انتخاب می‌شود",
  CARD_ARCHIVED: "کارت بایگانی است",
  NOT_ELIGIBLE: "برای پرداخت جدید غیرفعال است",
  BANK_INACTIVE: "بانک غیرفعال است",
  NO_MAPPING: "نگاشت پیامک فعالی ندارد",
  DEVICE_DISABLED: "گوشی نگاشت‌شده غیرفعال است",
  MAPPING_CONFLICT: "نگاشت با کارت دیگری روی همان گوشی و سیم‌کارت تداخل دارد",
  PARSER_MISSING: "تحلیل‌گر پیامک بانک خاموش یا ثبت‌نشده است",
  PARSER_SHADOW: "تحلیل‌گر پیامک بانک در حالت آزمایشی است",
  PARSER_SUSPENDED: "تحلیل‌گر پیامک بانک معلق است",
  NO_SENDER: "فرستندهٔ مجاز پیامک برای این بانک ثبت نشده است",
};
export const REFUND_STATES: Record<string, string> = {
  PENDING_REVIEW: "در انتظار بررسی", REJECTED: "ردشده", BANK_PAYOUT_PENDING: "در انتظار واریز بانکی", COMPLETED: "تکمیل‌شده",
};
export const REFUND_CATEGORY: Record<string, string> = { ORDINARY: "عادی", SERVICE_NOT_DELIVERED: "سرویس تحویل نشد" };
export const REFUND_EFFECTS: Record<string, string> = {
  cash: "برگشت به کیف پول نقدی", promo: "بازگرداندن اعتبار هدیه", bank: "بازپرداخت بانکی", discount: "آزادسازی تخفیف",
  referral_recovered: "بازپس‌گیری پورسانت", referral_unrecovered: "پورسانت غیرقابل بازپس‌گیری",
};
export const REFUND_REASONS: Record<string, string> = {
  ELIGIBLE: "واجد شرایط", UNSETTLED: "تسویه نشده", TRIAL: "سرویس تست", LATER_ENTITLEMENT: "تمدید بعدی ثبت شده",
  DELIVERY_NOT_PROVEN_FAILED: "عدم تحویل اثبات نشده", USAGE_UNVERIFIABLE: "مصرف قابل تأیید نیست", TIME_LIMIT: "مهلت زمانی گذشته",
  TRAFFIC_LIMIT: "مصرف بیش از سقف", PROMO_PROVENANCE_UNVERIFIABLE: "منشأ اعتبار هدیه نامشخص", REFUNDED: "قبلاً بازپرداخت شده",
  ROLLBACK: "بازگشت تمدید", ROLLBACK_UNVERIFIABLE: "بازگشت تمدید قابل تأیید نیست",
};
export const WALLET_ACTIONS: Record<string, string> = {
  cash_grant: "افزایش اعتبار نقدی", promotional_grant: "اعطای اعتبار هدیه", zero_cash: "صفرکردن موجودی نقدی",
  zero_promotional: "صفرکردن اعتبار هدیه", zero_all: "صفرکردن هر دو",
  grant_reversal: "برگشت اعتبار اشتباه",
};
export const PAYMENT_PURPOSE: Record<string, string> = { ORDER: "تسویهٔ سفارش", CASH_WALLET: "واریز به کیف پول" };
export const PROVENANCE: Record<string, string> = { AUTO: "خودکار (پیامک)", MANUAL: "دستی (ادمین)" };
export const GRANT_SOURCE: Record<string, string> = { manual: "دستی", campaign: "کمپین", compensation: "جبران خسارت" };

const NOTE_MAX = 2000;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
type Built<T> = { ok: true; payload: T } | { ok: false; error: string };
const fail = (error: string): { ok: false; error: string } => ({ ok: false, error });

export interface DecisionForm {
  action: "ACCEPT" | "CASH_CREDIT" | "REJECT";
  note: string;
  amount: string;
  smsEventId: string;
  bankReference: string;
  overrideReason: string;
  // Already-used receipt bytes the admin sets aside after checking the bank account directly.
  excludedReceipts?: string[];
  exclusionReason?: string;
}

// Mirrors the backend contract: ACCEPT needs the exact verified rial amount, CASH_CREDIT a
// typed whole-toman amount (never copied from the SMS), REJECT only a reason.
export function buildDecision(form: DecisionForm, expectedRial: number): Built<Record<string, unknown>> {
  const note = form.note.trim();
  if (!note) return fail("توضیح بررسی لازم است.");
  if (note.length > NOTE_MAX) return fail("توضیح طولانی است.");
  const payload: Record<string, unknown> = { action: form.action, note };
  if (form.action === "REJECT") return { ok: true, payload };
  if (form.smsEventId) {
    if (!UUID_RE.test(form.smsEventId)) return fail("پیامک انتخاب‌شده معتبر نیست.");
    payload.sms_event_id = form.smsEventId;
  }
  const reference = form.bankReference.trim();
  if (reference) payload.bank_reference = reference.slice(0, 200);
  const override = form.overrideReason.trim();
  if (override) payload.override_reason = override.slice(0, NOTE_MAX);
  const excluded = form.excludedReceipts ?? [];
  if (excluded.length) {
    if (excluded.some((id) => !UUID_RE.test(id))) return fail("رسید انتخاب‌شده معتبر نیست.");
    const reason = (form.exclusionReason ?? "").trim();
    if (reason.length < 10) return fail("دلیل کنار گذاشتن رسید تکراری را دست‌کم با ۱۰ نویسه بنویسید.");
    payload.excluded_receipt_ids = excluded;
    payload.exclusion_reason = reason.slice(0, NOTE_MAX);
  }
  if (form.action === "ACCEPT") {
    const rials = exactTomanToRials(form.amount);
    if (rials === null) return fail("مبلغ واریزی را دقیق به تومان وارد کنید.");
    if (rials !== expectedRial) return fail("مبلغ با مبلغ دقیق سفارش برابر نیست؛ برای مبلغ متفاوت «واریز به کیف پول» را انتخاب کنید.");
    payload.actual_amount_rial = rials;
  } else {
    const tomans = wholeToman(form.amount);
    if (tomans === null) return fail("مبلغ را به تومان و بدون اعشار وارد کنید.");
    payload.actual_amount_toman = tomans;
  }
  return { ok: true, payload };
}

export interface PaymentPolicyForm {
  windowMinutes: string; smsGraceMinutes: string; lateWindowMinutes: string;
  initialUplift: string; step: string; maxUplift: string; receiptMb: string;
  types: string[];
}

// New receipt uploads accept images only (owner decision 2026-11-01, spec §4.5); the backend
// refuses PDF in new policy versions, while stored PDF receipts stay viewable.
export const RECEIPT_TYPES = ["image/jpeg", "image/png"];

export const MAX_UPLIFT_TOMAN = 1_500;

export function buildPaymentPolicy(form: PaymentPolicyForm): Built<Record<string, unknown>> {
  const window = positiveInt(form.windowMinutes, 35_791_394);
  const grace = nonNegativeInt(form.smsGraceMinutes, 1440);
  const late = positiveInt(form.lateWindowMinutes, 1440);
  if (window === null || grace === null || late === null) return fail("زمان‌ها را به دقیقه و در محدودهٔ مجاز وارد کنید.");
  const initial = wholeToman(form.initialUplift, { allowZero: true });
  const step = wholeToman(form.step);
  const max = wholeToman(form.maxUplift, { allowZero: true });
  if (initial === null || step === null || max === null) return fail("مبالغ افزایش را به تومان و بدون اعشار وارد کنید.");
  // Owner hard ceiling (backend and database enforce it too): rejected, never clamped.
  if (Math.max(initial, step, max) > MAX_UPLIFT_TOMAN) return fail("افزایش یکتای مبلغ حداکثر ۱٬۵۰۰ تومان است؛ مقدار بزرگ‌تر پذیرفته نمی‌شود.");
  if (max < initial) return fail("سقف افزایش باید حداقل برابر افزایش اولیه باشد.");
  const mb = positiveInt(form.receiptMb, 1024);
  if (mb === null) return fail("حداکثر حجم رسید معتبر نیست.");
  const types = RECEIPT_TYPES.filter((type) => form.types.includes(type));
  if (!types.length) return fail("حداقل یک نوع فایل رسید لازم است.");
  return {
    ok: true,
    payload: {
      window_seconds: window * 60, sms_grace_seconds: grace * 60, late_window_seconds: late * 60,
      initial_uplift_toman: initial, step_toman: step, max_uplift_toman: max,
      receipt_max_bytes: mb * 1_000_000, receipt_content_types: types,
    },
  };
}

export interface RefundPolicyForm { enabled: boolean; hours: string; trafficMb: string; text: string }

export function buildRefundPolicy(form: RefundPolicyForm): Built<Record<string, unknown>> {
  const hours = nonNegativeInt(form.hours, 596_523);
  const mb = nonNegativeInt(form.trafficMb, 9_000_000_000);
  if (hours === null) return fail("مهلت را به ساعت وارد کنید.");
  if (mb === null) return fail("سقف مصرف را به مگابایت وارد کنید.");
  if (form.text.length > 2000) return fail("متن سیاست طولانی است.");
  // Decimal megabytes, matching the approved 200 MB = 200,000,000 bytes rule.
  return { ok: true, payload: { enabled: form.enabled, time_seconds: hours * 3600, traffic_bytes: mb * 1_000_000, policy_text: form.text } };
}

export interface DiscountForm {
  code: string; kind: "percentage" | "fixed"; value: string; productIds: string[];
  orderKind: "purchase" | "renewal" | "both"; newUserOnly: boolean; startsAt: string; endsAt: string;
  maxTotal: string; maxPerUser: string; enabled: boolean;
}

function isoOrNull(local: string): string | null | undefined {
  if (!local) return null;
  const date = new Date(local);
  return Number.isNaN(date.valueOf()) ? undefined : date.toISOString();
}

export function buildDiscount(form: DiscountForm): Built<Record<string, unknown>> {
  const code = normalizeDigits(form.code).toUpperCase();
  if (!/^[A-Z0-9_-]{1,64}$/.test(code)) return fail("کد فقط شامل حروف انگلیسی، عدد، - و _ باشد.");
  const value = form.kind === "percentage" ? percentToBps(form.value) : tomanToRials(form.value);
  if (value === null || value <= 0) {
    return fail(form.kind === "percentage" ? "درصد باید بین ۰٫۰۱ تا ۱۰۰ باشد." : "مبلغ تخفیف را به تومان وارد کنید.");
  }
  const startsAt = isoOrNull(form.startsAt);
  const endsAt = isoOrNull(form.endsAt);
  if (startsAt === undefined || endsAt === undefined) return fail("تاریخ معتبر نیست.");
  if (startsAt && endsAt && startsAt >= endsAt) return fail("پایان باید بعد از شروع باشد.");
  const total = form.maxTotal.trim() ? positiveInt(form.maxTotal) : null;
  const perUser = form.maxPerUser.trim() ? positiveInt(form.maxPerUser) : null;
  if ((form.maxTotal.trim() && total === null) || (form.maxPerUser.trim() && perUser === null)) return fail("سقف استفاده باید عدد مثبت باشد.");
  if (form.productIds.some((id) => !UUID_RE.test(id))) return fail("پلن انتخاب‌شده معتبر نیست.");
  return {
    ok: true,
    payload: {
      code, kind: form.kind, value, product_ids: form.productIds, order_kind: form.orderKind,
      new_user_only: form.newUserOnly, starts_at: startsAt, ends_at: endsAt,
      max_total_uses: total, max_uses_per_user: perUser, enabled: form.enabled,
    },
  };
}

export interface WalletForm {
  action: "cash_grant" | "promotional_grant" | "zero_cash" | "zero_promotional" | "zero_all";
  amount: string; reason: string; source: "manual" | "campaign" | "compensation"; expiresAt: string;
}

export function buildWalletAdjustment(userId: string, form: WalletForm): Built<Record<string, unknown>> {
  const reason = form.reason.trim();
  if (!reason) return fail("دلیل لازم است.");
  if (reason.length > 1000) return fail("دلیل طولانی است.");
  const payload: Record<string, unknown> = { user_id: userId, action: form.action, reason, source: form.source };
  if (form.action.endsWith("grant")) {
    const rials = tomanToRials(form.amount);
    if (rials === null) return fail("مبلغ را به تومان و بدون اعشار وارد کنید.");
    payload.amount_rial = rials;
  }
  if (form.action === "promotional_grant" && form.expiresAt) {
    const expires = isoOrNull(form.expiresAt);
    if (!expires) return fail("تاریخ انقضا معتبر نیست.");
    if (new Date(expires).valueOf() <= Date.now()) return fail("تاریخ انقضا باید در آینده باشد.");
    payload.expires_at = expires;
  }
  return { ok: true, payload };
}

export function pageQuery(page: number, extra: Record<string, string | null | undefined> = {}): string {
  const query = new URLSearchParams({ page: String(Math.max(1, Math.trunc(page) || 1)), page_size: "25" });
  for (const [key, value] of Object.entries(extra)) if (value) query.set(key, value);
  return query.toString();
}

export type Tone = "good" | "warn" | "bad" | "neutral";
export function orderTone(status: string): Tone {
  return status === "paid" ? "good" : status === "reserved" || status === "pending" ? "warn" : status === "invalidated" ? "bad" : "neutral";
}
export function refundTone(state: string): Tone {
  return state === "COMPLETED" ? "good" : state === "REJECTED" ? "neutral" : "warn";
}
// Server-side inference only (#44); never an input to a payment decision (#40).
export const CONNECTIVITY: Record<string, string> = {
  CONNECTED: "متصل", SUSPECT: "اتصال مشکوک", INFERRED_OFFLINE: "قطع استنباطی",
  NO_CONTACT: "هنوز ارتباطی ثبت نشده", DISABLED: "غیرفعال",
};
export const PING_STATUS: Record<string, string> = { pass: "سالم", warn: "هشدار", fail: "خطا" };
export const HEALTH_CHECKS: Record<string, string> = {
  "battery:level": "باتری", "battery:charging": "شارژ", "connection:status": "اینترنت به گزارش گوشی",
  "connection:transport": "نوع شبکه", "connection:cellular": "شبکهٔ همراه", "messages:failed": "پیامک خروجی ناموفق در یک ساعت",
};

export function connectivityTone(state: string): Tone {
  return state === "CONNECTED" ? "good" : state === "SUSPECT" ? "warn" : state === "INFERRED_OFFLINE" ? "bad" : "neutral";
}

// Kind-aware destination number check (A2), mirroring payment_config.normalize_destination_number.
// The backend is authoritative; this only gives early feedback. Returns [normalized, problem].

function luhn(digits: string): boolean {
  let total = 0;
  for (let index = 0; index < digits.length; index += 1) {
    let value = Number(digits[digits.length - 1 - index]) * (index % 2 ? 2 : 1);
    if (value > 9) value -= 9;
    total += value;
  }
  return total % 10 === 0;
}

// New payment destinations are bank cards only (owner decision); the backend enforces the same.
export function cardNumber(raw: string): [string, string | null] {
  const digits = raw.replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d))).replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)));
  const text = digits.replace(/[\s‌\-./_]/g, "");
  if (!/^[0-9]{16}$/.test(text)) return [text, "شمارهٔ کارت باید دقیقاً ۱۶ رقم باشد (شمارهٔ موبایل، حساب یا شبا پذیرفته نمی‌شود)."];
  if (!luhn(text)) return [text, "رقم کنترل شمارهٔ کارت درست نیست؛ شماره را دوباره بررسی کنید."];
  return [text, null];
}
