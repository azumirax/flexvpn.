import { type NextRequest, NextResponse } from "next/server";

export const SESSION_COOKIE = "__Host-flexvpn_admin_session";
const CREDENTIAL = /^fvas_[A-Za-z0-9_-]{43}$/;

export const privateHeaders = {
  "Cache-Control": "no-store",
  "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
  "X-Content-Type-Options": "nosniff",
};

export function backendUrl(path: string): URL {
  const configured = process.env.FLEXVPN_API_INTERNAL_URL;
  if (!configured) throw new Error("Admin backend is not configured");
  const origin = new URL(configured);
  if (
    !["http:", "https:"].includes(origin.protocol) ||
    origin.username ||
    origin.password ||
    origin.pathname !== "/" ||
    origin.search ||
    origin.hash
  ) {
    throw new Error("Invalid admin backend origin");
  }
  return new URL(path, origin);
}

export function sameOrigin(request: NextRequest): boolean {
  const origin = request.headers.get("origin");
  const fetchSite = request.headers.get("sec-fetch-site");
  const forwardedHost = request.headers.get("x-forwarded-host")?.split(",", 1)[0].trim();
  const host = forwardedHost || request.headers.get("host");
  if (!origin || !host || (fetchSite && fetchSite !== "same-origin")) return false;
  try {
    return new URL(origin).host === host;
  } catch {
    return false;
  }
}

export function fail(status: number, error: string): NextResponse {
  return NextResponse.json({ error }, { status, headers: privateHeaders });
}

export function clearSession(response: NextResponse): NextResponse {
  response.cookies.set(SESSION_COOKIE, "", {
    httpOnly: true,
    secure: true,
    sameSite: "strict",
    path: "/",
    expires: new Date(0),
    maxAge: 0,
  });
  return response;
}

export function credential(request: NextRequest): string | null {
  const value = request.cookies.get(SESSION_COOKIE)?.value;
  return value && CREDENTIAL.test(value) ? value : null;
}

// Authenticated read: the cookie is forwarded server-side; raw backend errors never reach
// the browser, and an invalid session also clears the cookie.
export async function authenticatedGet(request: NextRequest, path: string): Promise<NextResponse> {
  const value = credential(request);
  if (!value) return clearSession(fail(401, "unauthenticated"));
  let upstream: Response;
  try {
    upstream = await fetch(backendUrl(path), {
      headers: { Cookie: `${SESSION_COOKIE}=${value}` },
      cache: "no-store",
    });
  } catch {
    return fail(503, "unavailable");
  }
  if (upstream.status === 401) return clearSession(fail(401, "unauthenticated"));
  if (upstream.status === 403) return fail(403, "forbidden");
  if (upstream.status === 422) return fail(400, "invalid");
  if (!upstream.ok) return fail(502, "unavailable");
  return new NextResponse(await upstream.text(), {
    status: 200,
    headers: { ...privateHeaders, "Content-Type": "application/json" },
  });
}
