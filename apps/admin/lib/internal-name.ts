// Issue #93 (owner directive): the project's internal name never appears in the Admin. Same
// detector as backend/src/flexvpn/brand_guard.py and apps/payment/app/brand-name.ts; all three
// are checked against backend/tests/internal_name_vectors.json.

// The neutral label shown where a brand would stand when no commercial brand is configured.
export const NEUTRAL_BRAND = "فروشگاه";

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

/** The configured brand when it may be shown, else null (missing, invalid or internal). */
export function showableBrand(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const name = value.normalize("NFC").replace(/\s+/g, " ").trim();
  if (!name || name.length > 64 || !/[\p{L}\p{N}]/u.test(name)) return null;
  if (/[\p{Cc}\p{Cs}\p{Co}\p{Cn}]/u.test(name) || /\p{Cf}/u.test(name.replace(/\u200c/g, ""))) return null;
  return containsInternalName(name, true) ? null : name;
}
