import { type NextRequest, NextResponse } from "next/server";

import { SESSION_COOKIE, backendUrl, clearSession, credential, fail, privateHeaders, sameOrigin } from "../_backend";

export const runtime = "nodejs";

export async function POST(request: NextRequest) {
  if (!sameOrigin(request)) return fail(403, "invalid");
  const value = credential(request);
  if (value) {
    try {
      await fetch(backendUrl("/admin/session/logout"), {
        method: "POST",
        headers: {
          Cookie: `${SESSION_COOKIE}=${value}`,
          Origin: request.headers.get("origin") ?? "",
          "X-FlexVPN-CSRF": "1",
        },
        cache: "no-store",
      });
    } catch {
      // The local cookie is cleared regardless; server expiry bounds any residue.
    }
  }
  return clearSession(new NextResponse(null, { status: 204, headers: privateHeaders }));
}
