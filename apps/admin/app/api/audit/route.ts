import type { NextRequest } from "next/server";

import { authenticatedGet, fail } from "../_backend";

export const runtime = "nodejs";

const ALLOWED: Record<string, RegExp> = {
  page: /^\d{1,5}$/,
  page_size: /^\d{1,2}$/,
  action: /^[a-z_]+\.[a-z_]+$/,
  date_from: /^\d{4}-\d{2}-\d{2}$/,
  date_to: /^\d{4}-\d{2}-\d{2}$/,
};

export function GET(request: NextRequest) {
  const query = new URLSearchParams();
  for (const [key, value] of request.nextUrl.searchParams) {
    if (!ALLOWED[key]?.test(value) || query.has(key)) return Promise.resolve(fail(400, "invalid"));
    query.set(key, value);
  }
  return authenticatedGet(request, `/admin/audit?${query.toString()}`);
}
