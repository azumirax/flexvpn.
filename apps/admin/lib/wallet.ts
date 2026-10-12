// Phase 6 wallet settings: admins type tomans and percents; the backend stores integer rials and
// basis points. Every feature stays off until its values are explicitly entered here.

import { bpsToPercent, percentToBps, positiveInt, tomanToRials } from "./money.ts";

export interface BonusTierInput {
  minToman: string;
  percent: string;
  capToman: string;
}

export interface WalletForm {
  topupEnabled: boolean;
  topupMin: string;
  topupMax: string;
  presets: string;
  bonusEnabled: boolean;
  tiers: BonusTierInput[];
  bonusExpiryDays: string;
  transferEnabled: boolean;
  transferMin: string;
  transferMax: string;
  transferDailyCount: string;
  transferDailyMax: string;
}

export interface WalletSettings {
  topup_enabled: boolean;
  topup_min_rial: number | null;
  topup_max_rial: number | null;
  topup_presets_rial: number[];
  bonus_enabled: boolean;
  bonus_tiers: { min_amount_rial: number; rate_bps: number; max_bonus_rial: number | null }[];
  bonus_expiry_days: number | null;
  transfer_enabled: boolean;
  transfer_min_rial: number | null;
  transfer_max_rial: number | null;
  transfer_daily_count: number | null;
  transfer_daily_max_rial: number | null;
}

const toman = (rial: number | null): string => (rial === null ? "" : String(rial / 10));

export function walletForm(settings: WalletSettings): WalletForm {
  return {
    topupEnabled: settings.topup_enabled,
    topupMin: toman(settings.topup_min_rial),
    topupMax: toman(settings.topup_max_rial),
    presets: settings.topup_presets_rial.map((rial) => rial / 10).join("، "),
    bonusEnabled: settings.bonus_enabled,
    tiers: settings.bonus_tiers.map((tier) => ({
      minToman: toman(tier.min_amount_rial),
      percent: bpsToPercent(tier.rate_bps),
      capToman: toman(tier.max_bonus_rial),
    })),
    bonusExpiryDays: settings.bonus_expiry_days === null ? "" : String(settings.bonus_expiry_days),
    transferEnabled: settings.transfer_enabled,
    transferMin: toman(settings.transfer_min_rial),
    transferMax: toman(settings.transfer_max_rial),
    transferDailyCount: settings.transfer_daily_count === null ? "" : String(settings.transfer_daily_count),
    transferDailyMax: toman(settings.transfer_daily_max_rial),
  };
}

type Built = { ok: true; payload: WalletSettings } | { ok: false; error: string };

function optionalRial(input: string): number | null | undefined {
  if (!input.trim()) return null;
  return tomanToRials(input) ?? undefined;
}

export function buildWallet(form: WalletForm): Built {
  const topupMin = optionalRial(form.topupMin);
  const topupMax = optionalRial(form.topupMax);
  if (topupMin === undefined || topupMax === undefined) return { ok: false, error: "حداقل و حداکثر شارژ باید عدد صحیح تومان باشد." };
  if (form.topupEnabled && (topupMin === null || topupMax === null)) return { ok: false, error: "برای فعال‌کردن شارژ، حداقل و حداکثر مبلغ را وارد کنید." };
  if (topupMin !== null && topupMax !== null && topupMin > topupMax) return { ok: false, error: "حداقل شارژ از حداکثر بیشتر است." };
  const presets: number[] = [];
  for (const part of form.presets.split(/[،,\s]+/).filter(Boolean)) {
    const rial = tomanToRials(part);
    if (rial === null) return { ok: false, error: "مبالغ پیشنهادی باید عدد صحیح تومان باشند." };
    if ((topupMin !== null && rial < topupMin) || (topupMax !== null && rial > topupMax)) {
      return { ok: false, error: "مبالغ پیشنهادی باید بین حداقل و حداکثر شارژ باشند." };
    }
    if (presets.includes(rial)) return { ok: false, error: "مبلغ پیشنهادی تکراری است." };
    presets.push(rial);
  }
  if (presets.length > 6) return { ok: false, error: "حداکثر شش مبلغ پیشنهادی مجاز است." };
  const tiers = [];
  for (const tier of form.tiers) {
    const min = tomanToRials(tier.minToman);
    const rate = percentToBps(tier.percent);
    const cap = optionalRial(tier.capToman);
    if (min === null || rate === null || rate < 1 || cap === undefined) {
      return { ok: false, error: "هر پلهٔ پاداش به حداقل مبلغ (تومان)، درصد بین ۰٫۰۱ تا ۱۰۰ و سقف اختیاری نیاز دارد." };
    }
    tiers.push({ min_amount_rial: min, rate_bps: rate, max_bonus_rial: cap });
  }
  if (new Set(tiers.map((tier) => tier.min_amount_rial)).size !== tiers.length) return { ok: false, error: "حداقل مبلغ دو پلهٔ پاداش یکسان است." };
  if (form.bonusEnabled && (!form.topupEnabled || tiers.length === 0)) return { ok: false, error: "پاداش فقط با شارژ فعال و دست‌کم یک پله فعال می‌شود." };
  let expiry: number | null = null;
  if (form.bonusExpiryDays.trim()) {
    expiry = positiveInt(form.bonusExpiryDays, 3650);
    if (expiry === null) return { ok: false, error: "انقضای پاداش باید بین ۱ تا ۳۶۵۰ روز باشد یا خالی بماند." };
  }
  const transferMin = optionalRial(form.transferMin);
  const transferMax = optionalRial(form.transferMax);
  const dailyMax = optionalRial(form.transferDailyMax);
  if (transferMin === undefined || transferMax === undefined || dailyMax === undefined) return { ok: false, error: "مبالغ انتقال باید عدد صحیح تومان باشند." };
  let dailyCount: number | null = null;
  if (form.transferDailyCount.trim()) {
    dailyCount = positiveInt(form.transferDailyCount, 100);
    if (dailyCount === null) return { ok: false, error: "تعداد انتقال روزانه باید بین ۱ تا ۱۰۰ باشد." };
  }
  if (form.transferEnabled && (transferMin === null || transferMax === null || dailyCount === null)) {
    return { ok: false, error: "برای فعال‌کردن انتقال، حداقل، حداکثر و تعداد مجاز روزانه را وارد کنید." };
  }
  if (transferMin !== null && transferMax !== null && transferMin > transferMax) return { ok: false, error: "حداقل انتقال از حداکثر بیشتر است." };
  return {
    ok: true,
    payload: {
      topup_enabled: form.topupEnabled,
      topup_min_rial: topupMin,
      topup_max_rial: topupMax,
      topup_presets_rial: presets,
      bonus_enabled: form.bonusEnabled,
      bonus_tiers: tiers,
      bonus_expiry_days: expiry,
      transfer_enabled: form.transferEnabled,
      transfer_min_rial: transferMin,
      transfer_max_rial: transferMax,
      transfer_daily_count: dailyCount,
      transfer_daily_max_rial: dailyMax,
    },
  };
}

// Highest reached tier only (never stacked), rounded down to a rial, then capped; mirrors the backend.
export function bonusPreview(settings: WalletSettings, amountRial: number): number {
  if (!settings.bonus_enabled) return 0;
  const reached = settings.bonus_tiers.filter((tier) => tier.min_amount_rial <= amountRial);
  if (!reached.length) return 0;
  const tier = reached.reduce((best, item) => (item.min_amount_rial > best.min_amount_rial ? item : best));
  const bonus = Math.floor((amountRial * tier.rate_bps) / 10000);
  return tier.max_bonus_rial === null ? bonus : Math.min(bonus, tier.max_bonus_rial);
}

export interface CheckoutSettings {
  acknowledgement_seconds: number;
  acknowledgement_success_threshold: number;
}

export function buildCheckout(seconds: string, threshold: string): { ok: true; payload: CheckoutSettings } | { ok: false; error: string } {
  const s = seconds.trim() === "0" ? 0 : positiveInt(seconds, 60);
  const t = threshold.trim() === "0" ? 0 : positiveInt(threshold, 1000);
  if (s === null) return { ok: false, error: "مدت مکث باید بین ۰ تا ۶۰ ثانیه باشد." };
  if (t === null) return { ok: false, error: "تعداد پرداخت موفق باید بین ۰ تا ۱۰۰۰ باشد." };
  return { ok: true, payload: { acknowledgement_seconds: s, acknowledgement_success_threshold: t } };
}

export const TOPUP_STATUS: Record<string, string> = {
  pending: "در انتظار پرداخت",
  credited: "شارژ شد",
  cash_credited: "واریز مبلغ واقعی",
  cancelled: "لغو شده",
  expired: "منقضی (پرداخت نشد)",
};

export const PAYMENT_STATE: Record<string, string> = {
  awaiting_evidence: "منتظر واریز",
  evidence_submitted: "رسید ارسال شد",
  in_review: "در حال بررسی",
  rejected: "رسید رد شد",
  expired: "منقضی",
  cancelled: "لغو شده",
  accepted: "تأییدشده",
};
