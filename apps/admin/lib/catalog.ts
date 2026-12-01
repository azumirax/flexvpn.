// Plan-version form → backend payload. Money is typed in tomans and sent as integer rials.
import { gbToBytes, nonNegativeInt, positiveInt, tomanToRials } from "./money.ts";

export interface VersionForm {
  trafficGb: string;
  durationDays: string;
  priceToman: string;
  costPerGbToman: string;
  availability: "available" | "disabled";
  profileId: string;
  // Explicit choice to put a disabled product on sale with this publication (never implied).
  activate?: boolean;
}

export interface VersionPayload {
  traffic_bytes: number;
  duration_days: number;
  selling_price_rials: number;
  cost_per_gb_rials: number;
  availability: "available" | "disabled";
  profile_id: string | null;
  activate_product: boolean;
}

export type Built = { ok: true; payload: VersionPayload } | { ok: false; error: string };

export function buildVersion(form: VersionForm): Built {
  const traffic = gbToBytes(form.trafficGb);
  if (traffic === null) return { ok: false, error: "حجم را به گیگ (GiB، حداکثر سه رقم اعشار) وارد کنید." };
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
      activate_product: form.availability === "available" && form.activate === true,
    },
  };
}

export function sortOrder(input: string): number | null {
  return nonNegativeInt(input, 1_000_000);
}

// Why a plan is missing from the bot's shop (server-computed, same rules as the shop itself).
export const REASONS: Record<string, string> = {
  category_disabled: "دسته غیرفعال است",
  category_archived: "دسته بایگانی شده است",
  product_disabled: "خود پلن غیرفعال است — وضعیت پلن را «در دسترس» کنید",
  no_current_version: "نسخهٔ فعلی قابل‌فروش ندارد — یک نسخه منتشر کنید",
  no_mapping: "نسخهٔ فعلی به پروفایل سرویس‌دهنده وصل نیست",
  profile_missing: "پروفایل اتصال این پلن به پنل پیدا نشد",
  profile_disabled: "پروفایل سرویس‌دهنده غیرفعال است",
  profile_group_mismatch: "گروه پروفایل با گروه اتصال پلن به پنل یکی نیست",
  profile_connection_mismatch: "اتصال پروفایل با اتصال گروه یکی نیست",
  group_disabled: "گروه PasarGuard غیرفعال است",
  group_unverified: "گروه PasarGuard هنوز تأیید (بروزرسانی) نشده است",
  group_origin_mismatch: "گروه از آدرس دیگری از پنل تأیید شده؛ گروه‌ها را دوباره بروزرسانی کنید",
  connection_disabled: "اتصال PasarGuard غیرفعال است",
  connection_not_primary: "پنل این پلن برای سرویس‌های جدید انتخاب نشده است (پنل قبلی یا پنلی که هنوز انتخاب نشده)",
  unknown: "شرط ناشناخته — گزارش دهید",
};
export const NOTES: Record<string, string> = {
  legacy_decimal_unit: "نسخهٔ فعلی با واحد قدیمی GB اعشاری است؛ برای فروش گیگ کامل (GiB) نسخهٔ جدید منتشر کنید",
  sold_out_at_checkout: "موجودی تمام شده؛ پلن دیده می‌شود ولی خرید در مرحلهٔ پرداخت رد می‌شود",
};
