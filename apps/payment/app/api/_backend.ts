import { type NextRequest, NextResponse } from "next/server";

export const SESSION_COOKIE = "__Host-flexvpn_payment_session";

export function backendUrl(path: string): URL {
  const configured = process.env.FLEXVPN_API_INTERNAL_URL;
  if (!configured) throw new Error("Payment backend is not configured");
  const origin = new URL(configured);
  if (
    !["http:", "https:"].includes(origin.protocol) ||
    origin.username ||
    origin.password ||
    origin.pathname !== "/" ||
    origin.search ||
    origin.hash
  ) {
    throw new Error("Invalid payment backend origin");
  }
  return new URL(path, origin);
}

export function requireSameOrigin(request: NextRequest): boolean {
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

export function bearer(request: NextRequest): string | null {
  const credential = request.cookies.get(SESSION_COOKIE)?.value;
  return credential && /^fvps_[A-Za-z0-9_-]{43}$/.test(credential)
    ? `Bearer ${credential}`
    : null;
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

export const privateHeaders = {
  "Cache-Control": "no-store",
  "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
  "X-Content-Type-Options": "nosniff",
};
