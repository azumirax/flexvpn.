// Reseller price form → backend payload (no framework imports; unit-tested).
// Prices are integer rials; admins type tomans with at most one decimal (one exact rial).

import { exactTomanToRials } from "./money.ts";

export const PRICE_POLICY: Record<string, string> = { catalog_version: "قیمت عادی", reseller_price: "قیمت نماینده" };

export interface PriceForm {
  versionId: string;
  revision: number;
  listPriceRial: number;
  // Empty with `clear` removes the reseller price for this version.
  toman: string;
  clear: boolean;
}

export type PricePayload = { product_version_id: string; expected_revision: number; price_rial: number | null };
type Built = { ok: true; payload: PricePayload } | { ok: false; error: string };

export function buildResellerPrice(form: PriceForm): Built {
  const base = { product_version_id: form.versionId, expected_revision: form.revision };
  if (form.clear) return { ok: true, payload: { ...base, price_rial: null } };
  const rial = exactTomanToRials(form.toman);
  if (rial === null) return { ok: false, error: "قیمت را به تومان وارد کنید (حداکثر یک رقم اعشار)." };
  if (rial > form.listPriceRial) return { ok: false, error: "قیمت نماینده نمی‌تواند از قیمت عادی بیشتر باشد." };
  return { ok: true, payload: { ...base, price_rial: rial } };
}

// Toman input prefilled from an exact rial price (one decimal only when not a whole toman).
export function rialToTomanInput(rial: number): string {
  return rial % 10 ? `${Math.floor(rial / 10)}.${rial % 10}` : String(rial / 10);
}

// Basis-point saving relative to the list price, floored; display only.
export function savingPercent(listRial: number, priceRial: number): string {
  if (listRial <= 0 || priceRial >= listRial) return "0٪";
  const bps = Math.floor(((listRial - priceRial) * 10_000) / listRial);
  const whole = Math.floor(bps / 100);
  const fraction = bps % 100;
  const text = fraction ? `${whole}.${String(fraction).padStart(2, "0").replace(/0$/, "")}` : String(whole);
  return `${Number(text).toLocaleString("fa-IR-u-nu-latn")}٪`;
}
