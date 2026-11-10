// Customer-facing brand for the payment Mini App (Issue #89, Issue #93). Pure functions, no
// Next imports, so the rules are unit-tested directly (tests/brand.test.mjs).
//
// The configured commercial brand is shown when it is valid. The project's internal name, in
// any spelling or as a fragment, is never shown to customers: a missing, failed, invalid or
// internal brand falls back to the neutral «پرداخت». The detector is the same as
// backend/src/flexvpn/brand_guard.py and apps/admin/lib/internal-name.ts (shared test vectors in
// backend/tests/internal_name_vectors.json); it is inlined so this file stays import-free.

export const PAYMENT_FALLBACK_BRAND = "پرداخت";

// Same mapping as amounts.latinDigits (kept import-free so node tests load this file directly).
const latinDigits = (text: string) =>
  text.replace(/[\u06F0-\u06F9\u0660-\u0669]/g, (d) => String((d.charCodeAt(0) & 0xf) % 10));

const MAX_BRAND = 64;
const LOOKALIKE: Record<string, string> = {
  "а": "a", "е": "e", "ё": "e", "є": "e", "о": "o", "р": "p", "с": "c", "х": "x", "ѕ": "s",
  "і": "i", "ӏ": "l", "ѵ": "v", "ν": "v", "ο": "o", "ρ": "p", "χ": "x", "ε": "e", "ι": "i", "ϝ": "f",
  "ƒ": "f", "ǀ": "l", "×": "x", "ⅹ": "x", "ك": "ک", "ڪ": "ک", "ي": "ی", "ى": "ی", "ئ": "ی",
};

/** Comparison skeleton: NFKD without marks, lower case, look-alike letters, no joiners. */
export function foldName(text: string): string {
  let out = "";
  for (const character of text) {
    if (character === "\u0640" || /\p{Cf}/u.test(character)) continue;
    for (const part of character.normalize("NFKD")) {
      if (/[\p{Mn}\p{Me}]/u.test(part)) continue;
      for (const lower of part.toLowerCase()) out += LOOKALIKE[lower] ?? lower;
    }
  }
  return out;
}

// SEP: between words (and, guarded by word boundaries, letters); JOIN: inside one word only.
const SEP = String.raw`[\s\-_.\u00b7*'\u2019/\\|]`;
const JOIN = String.raw`[\-_.\u00b7*'\u2019/\\|]`;
const LATIN_WORD = `f${SEP}{0,2}[l1i|]${SEP}{0,2}[e3]${SEP}{0,2}x`;
const LATIN_PART = `f${JOIN}{0,2}[l1i|]${JOIN}{0,2}[e3]${JOIN}{0,2}x`;
const PERSIAN = String.raw`\u0641${JOIN}{0,2}\u0644${JOIN}{0,2}\u06a9${JOIN}{0,2}\u0633`;
const PERSIAN_WORD = String.raw`\u0641${SEP}{0,2}\u0644${SEP}{0,2}\u06a9${SEP}{0,2}\u0633`;
const SUFFIX = String.raw`(?:${SEP}{0,3}(?:v${SEP}{0,2}p${SEP}{0,2}n|o${SEP}{0,2}[s5]|360|\u0648${SEP}{0,2}\u06cc${SEP}{0,2}\u067e${SEP}{0,2}\u06cc${SEP}{0,2}\u0627${SEP}{0,2}\u0646))?`;
const NAME = new RegExp(String.raw`(?<![a-z0-9])${LATIN_WORD}${SUFFIX}(?![a-z])|(?<![\u0600-\u06ff])${PERSIAN_WORD}${SUFFIX}`);
const FRAGMENT = new RegExp(`${LATIN_PART}|${PERSIAN}`);

/** Whether `text` names the project as a word (`strict`: also any fragment, e.g. "Flexi"). */
export function containsInternalName(text: string | null | undefined, strict = false): boolean {
  if (!text) return false;
  const folded = foldName(text);
  return NAME.test(folded) || (strict && FRAGMENT.test(folded));
}

/** A brand that is, contains or spells the project's internal name in any way. */
export function isInternalBrand(name: string): boolean {
  return containsInternalName(name, true);
}

/** A server-provided display text (e.g. a plan title) or the neutral «پرداخت». */
export function visibleText(value: unknown): string {
  return typeof value === "string" && value.trim() && !containsInternalName(value) ? value : PAYMENT_FALLBACK_BRAND;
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
