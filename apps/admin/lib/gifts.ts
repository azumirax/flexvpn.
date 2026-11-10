// G13 (spec §6.4): gift orders over GET /admin/gifts (gifts.read). Pure helpers, unit-tested.
import { isUuid } from "./proxy.ts";

export interface GiftRow {
  order_id: string;
  recipient: { telegram_id: number | null; username: string | null };
  kind: string;
  product_version_id: string | null;
  traffic_bytes: number;
  duration_days: number;
  amount_rial: number;
  payment_status: string;
  fulfillment_status: string;
  refund_status: string | null;
  confirmed_at: string;
  purchaser_user_id: string;
  beneficiary_user_id: string;
  subscription_id: string | null;
}

export interface GiftFilters { purchaser: string; beneficiary: string; page: number }
export const EMPTY_GIFT_FILTERS: GiftFilters = { purchaser: "", beneficiary: "", page: 1 };
export const GIFT_PAGE_SIZE = 25;

// The list path; filters are customer user ids (UUIDs) and anything else is dropped.
export function giftsPath(filters: GiftFilters): string {
  const query = new URLSearchParams({ limit: String(GIFT_PAGE_SIZE), offset: String((Math.max(1, Math.trunc(filters.page) || 1) - 1) * GIFT_PAGE_SIZE) });
  if (isUuid(filters.purchaser)) query.set("purchaser_user_id", filters.purchaser);
  if (isUuid(filters.beneficiary)) query.set("beneficiary_user_id", filters.beneficiary);
  return `/api/admin/gifts?${query.toString()}`;
}

// Deep links from the customer page: /gifts?purchaser=<user id> or ?beneficiary=<user id>.
export function giftFiltersFrom(params: URLSearchParams): GiftFilters {
  const pick = (name: string) => {
    const value = params.get(name) ?? "";
    return isUuid(value) ? value : "";
  };
  return { purchaser: pick("purchaser"), beneficiary: pick("beneficiary"), page: 1 };
}

export const GIFT_FULFILLMENT: Record<string, string> = {
  awaiting_payment: "در انتظار پرداخت", reserved: "رزرو", paid: "پرداخت‌شده", pending: "در صف تحویل",
  succeeded: "تحویل شد", delivered: "تحویل شد", manual_review: "تحویل نیازمند بررسی", delivery_review: "تحویل نیازمند بررسی",
  delivery_unavailable: "تحویل ممکن نشد", refund_pending: "در انتظار بازپرداخت", refunded: "بازپرداخت‌شده", deleted: "حذف‌شده",
};

export function giftTone(status: string): "good" | "warn" | "bad" | "neutral" {
  if (status === "succeeded" || status === "delivered") return "good";
  if (status === "manual_review" || status === "delivery_review" || status === "pending" || status === "refund_pending") return "warn";
  if (status === "delivery_unavailable") return "bad";
  return "neutral";
}
