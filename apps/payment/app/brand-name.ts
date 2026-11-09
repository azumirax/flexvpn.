// Customer-facing brand for the payment Mini App (Issue #89). Pure functions, no Next imports,
// so the rules are unit-tested directly (tests/brand.test.mjs).
//
// The configured commercial brand is shown when it is valid. The project's internal names
// (also the backend's default brand before an owner saves one) are never shown to customers:
// a missing, failed, invalid or internal brand falls back to the neutral «پرداخت».

export const PAYMENT_FALLBACK_BRAND = "پرداخت";

// Same mapping as amounts.latinDigits (kept import-free so node tests load this file directly).
const latinDigits = (text: string) =>
  text.replace(/[\u06F0-\u06F9\u0660-\u0669]/g, (d) => String((d.charCodeAt(0) & 0xf) % 10));

const MAX_BRAND = 64;
// Compared after NFKC, lower-casing and removing spaces, dots, hyphens, underscores and ZWNJ.
const INTERNAL_BRANDS = /^(?:flex(?:vpn|os|360)?|فلکس(?:ویپیان)?)$/;

export function isInternalBrand(name: string): boolean {
  const compact = name.normalize("NFKC").toLowerCase().replace(/[\s.\-_\u200c\u200d]/g, "");
  return INTERNAL_BRANDS.test(compact);
}

/** The configured brand as customers may see it, or null when it must not be shown. */
export function customerBrand(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const name = latinDigits(value.normalize("NFC").replace(/\s+/g, " ").trim());
  if (!name || name.length > MAX_BRAND) return null;
  // Control/format characters other than ZWNJ, or no letter or digit at all: not a brand.
  if (/[\p{Cc}\p{Cs}\p{Co}\p{Cn}]/u.test(name) || /[\p{Cf}]/u.test(name.replace(/\u200c/g, ""))) return null;
  if (!/[\p{L}\p{N}]/u.test(name)) return null;
  return isInternalBrand(name) ? null : name;
}

/** The name shown in the page header. */
export function displayBrand(value: unknown): string {
  return customerBrand(value) ?? PAYMENT_FALLBACK_BRAND;
}

/** The document title: «پرداخت <brand>», or just «پرداخت» without a showable brand. */
export function paymentTitle(brand: string | null): string {
  return brand ? `${PAYMENT_FALLBACK_BRAND} ${brand}` : PAYMENT_FALLBACK_BRAND;
}

type FetchLike = (url: URL, init: { cache: "no-store"; signal: AbortSignal }) => Promise<{
  ok: boolean;
  json(): Promise<unknown>;
}>;

/** Reads `GET /public/brand`; any failure or unusable answer gives null (never throws). */
export async function fetchCustomerBrand(fetchImpl: FetchLike, url: () => URL, timeoutMs = 2000): Promise<string | null> {
  try {
    const response = await fetchImpl(url(), { cache: "no-store", signal: AbortSignal.timeout(timeoutMs) });
    if (!response.ok) return null;
    const body: unknown = await response.json();
    const name = typeof body === "object" && body !== null ? (body as { name?: unknown }).name : null;
    return customerBrand(name);
  } catch {
    return null;
  }
}
