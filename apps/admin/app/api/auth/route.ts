import { type NextRequest, NextResponse } from "next/server";

import { SESSION_COOKIE, backendUrl, clearSession, fail, privateHeaders, sameOrigin } from "../_backend";

export const runtime = "nodejs";

export async function POST(request: NextRequest) {
  if (!sameOrigin(request)) return fail(403, "invalid");
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return fail(400, "invalid");
  }
  const initData = (body as { init_data?: unknown } | null)?.init_data;
  if (typeof initData !== "string" || !initData || initData.length > 8192) {
    return fail(400, "invalid");
  }
  let upstream: Response;
  try {
    upstream = await fetch(backendUrl("/admin/auth/telegram"), {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: request.headers.get("origin") ?? "",
        "X-FlexVPN-CSRF": "1",
      },
      body: JSON.stringify({ init_data: initData }),
      cache: "no-store",
    });
  } catch {
    return fail(503, "unavailable");
  }
  if (upstream.status === 401 || upstream.status === 403) {
    return clearSession(fail(401, "unauthenticated"));
  }
  const cookie = upstream.headers
    .getSetCookie()
    .find((value) => value.startsWith(`${SESSION_COOKIE}=fvas_`));
  if (upstream.status !== 204 || !cookie) return fail(502, "unavailable");
  // The backend's Secure/HttpOnly/SameSite=Strict cookie is relayed byte for byte; the
  // credential never appears in a body, URL or script-readable storage.
  const response = new NextResponse(null, { status: 204, headers: privateHeaders });
  response.headers.append("Set-Cookie", cookie);
  return response;
}
