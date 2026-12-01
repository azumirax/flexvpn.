// TestOffer terms form → backend payload (duration stored in seconds, so hourly offers work).
import { durationToSeconds, gbToBytes } from "./money.ts";

export interface TermsForm {
  name: string;
  description: string;
  trafficGb: string;
  amount: string;
  unit: "hour" | "day";
  profileId: string;
  // Issue #101: the product this test belongs to; without a profile it uses the product's own.
  productId?: string;
}

export interface TermsPayload {
  display_name: string;
  description: string;
  traffic_bytes: number;
  duration_seconds: number;
  profile_id: string | null;
}

export type BuiltTerms = { ok: true; payload: TermsPayload } | { ok: false; error: string };

export function buildTerms(form: TermsForm): BuiltTerms {
  if (!form.name.trim()) return { ok: false, error: "نام نمایشی را وارد کنید." };
  const traffic = gbToBytes(form.trafficGb);
  if (traffic === null) return { ok: false, error: "حجم را به گیگ (GiB) وارد کنید." };
  const seconds = durationToSeconds(form.amount, form.unit);
  if (seconds === null) return { ok: false, error: "مدت را به صورت عدد صحیح وارد کنید." };
  if (!form.profileId && !form.productId) return { ok: false, error: "محصول یا پروفایل سرویس‌دهنده را انتخاب کنید." };
  return {
    ok: true,
    payload: {
      display_name: form.name.trim(),
      description: form.description.trim(),
      traffic_bytes: traffic,
      duration_seconds: seconds,
      profile_id: form.profileId || null,
    },
  };
}
