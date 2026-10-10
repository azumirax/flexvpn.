// Plan-version form → backend payload. Money is typed in tomans and sent as integer rials.
import { gbToBytes, nonNegativeInt, positiveInt, tomanToRials } from "./money.ts";

export interface VersionForm {
  trafficGb: string;
  durationDays: string;
  priceToman: string;
  costPerGbToman: string;
  availability: "available" | "disabled";
  profileId: string;
}

export interface VersionPayload {
  traffic_bytes: number;
  duration_days: number;
  selling_price_rials: number;
  cost_per_gb_rials: number;
  availability: "available" | "disabled";
  profile_id: string | null;
}

export type Built = { ok: true; payload: VersionPayload } | { ok: false; error: string };

export function buildVersion(form: VersionForm): Built {
  const traffic = gbToBytes(form.trafficGb);
  if (traffic === null) return { ok: false, error: "حجم را به گیگابایت (حداکثر سه رقم اعشار) وارد کنید." };
  const days = positiveInt(form.durationDays, 3650);
  if (days === null) return { ok: false, error: "مدت را به صورت عدد صحیح روز وارد کنید." };
  const price = tomanToRials(form.priceToman);
  if (price === null) return { ok: false, error: "قیمت فروش را به صورت تومان و عدد صحیح مثبت وارد کنید." };
  const cost = tomanToRials(form.costPerGbToman, { allowZero: true });
  if (cost === null) return { ok: false, error: "هزینهٔ هر گیگ را به صورت تومان و عدد صحیح وارد کنید." };
  if (form.availability === "available" && !form.profileId) {
    return { ok: false, error: "برای انتشار قابل‌فروش، پروفایل سرویس‌دهنده را انتخاب کنید." };
  }
  return {
    ok: true,
    payload: {
      traffic_bytes: traffic,
      duration_days: days,
      selling_price_rials: price,
      cost_per_gb_rials: cost,
      availability: form.availability,
      profile_id: form.availability === "available" ? form.profileId : null,
    },
  };
}

export function sortOrder(input: string): number | null {
  return nonNegativeInt(input, 1_000_000);
}
