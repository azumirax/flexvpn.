import type { NextRequest } from "next/server";

import { authenticatedGet } from "../_backend";

export const runtime = "nodejs";

export function GET(request: NextRequest) {
  return authenticatedGet(request, "/admin/me");
}
