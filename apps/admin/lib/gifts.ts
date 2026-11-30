// G13 (spec §6.4): a gift order's detail (gifts.read); the gift list is the orders list filter.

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
