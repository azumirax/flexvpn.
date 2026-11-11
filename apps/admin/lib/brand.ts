// Brand settings form (P5-U14). The backend validates again; these checks give early feedback.
import { containsInternalName } from "./internal-name.ts";

export type ProfileField = "name" | "description" | "short_description";

export const PROFILE_FIELDS: Record<ProfileField, string> = {
  name: "نام بالای چت (نام نمایشی ربات)",
  short_description: "توضیح کوتاه پروفایل",
  description: "توضیح پیش از شروع ربات",
};

export interface BrandForm {
  name: string;
  latinWordmark: string;
  description: string;
  shortDescription: string;
}

export interface BrandView {
  name: string;
  latin_wordmark: string;
  description: string;
  short_description: string;
  revision: string | null;
  is_default: boolean;
  // Issue #93: the saved brand is the project's internal name (never shown; neutral label used).
  internal_name_saved: boolean;
  suggested_wordmark: string | null;
  literal_texts: { kind: "content" | "notification"; key: string; label: string; revision: string }[];
  can_sync_profile: boolean;
  last_sync: { status: string; created_at: string; brand_configuration_id: string; requested: Record<string, string>; result: Record<string, unknown> } | null;
  profile_in_sync: boolean | null;
}

// Issue #93: the project's internal name is never a brand and never named here either.
export const INTERNAL_NAME_PROBLEM = "نام داخلی پروژه در برند مجاز نیست؛ نام تجاری خود فروشگاه را بنویسید.";

const WORDMARK = /^[A-Z0-9](?:[A-Z0-9 .-]{0,14}[A-Z0-9])?$/;
// Controls, bidi overrides and invisible characters (ZWNJ stays allowed for Persian words).
const INVISIBLE = /[\u0000-\u001f\u007f-\u009f​‍-‏‪-‮⁠-⁤⁦-⁯﻿]/;

export function brandProblem(form: BrandForm): string | null {
  const name = form.name.trim();
  if (!name) return "نام تجاری را وارد کنید.";
  if (name.length > 32) return "نام تجاری حداکثر 32 نویسه است.";
  if (/[<>{}"`\\]/.test(name) || INVISIBLE.test(name)) return "نام تجاری نویسهٔ نامجاز دارد.";
  if (!/[\p{L}\p{N}]/u.test(name)) return "نام تجاری باید حرف یا عدد داشته باشد.";
  if ([name, form.latinWordmark, form.description, form.shortDescription].some((text) => containsInternalName(text, true))) return INTERNAL_NAME_PROBLEM;
  if (form.latinWordmark && !WORDMARK.test(form.latinWordmark)) return "نشان لاتین: حداکثر 16 حرف بزرگ لاتین، عدد، فاصله، نقطه یا خط تیره.";
  if (form.shortDescription.length > 120) return "توضیح کوتاه حداکثر 120 نویسه است.";
  if (form.description.length > 512) return "توضیح حداکثر 512 نویسه است.";
  for (const text of [form.description, form.shortDescription]) {
    if (/[<>{}]/.test(text) || INVISIBLE.test(text.replaceAll("\n", ""))) return "توضیح نویسهٔ نامجاز دارد.";
  }
  return null;
}
