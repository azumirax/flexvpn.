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

const ERRORS: Record<number, string> = {
  401: "نشست پرداخت نامعتبر یا منقضی است.",
  409: "این کار با وضعیت فعلی پرداخت ممکن نیست؛ «بررسی دوباره وضعیت» رو بزن.",
};

// Body-less, session-pinned POST to one fixed backend path; backend detail never leaks.
export async function relayAction(request: NextRequest, path: string): Promise<NextResponse> {
  if (!requireSameOrigin(request)) {
    return NextResponse.json({ error: "درخواست نامعتبر است." }, { status: 403, headers: privateHeaders });
  }
  const authorization = bearer(request);
  if (!authorization) {
    return clearSession(NextResponse.json({ error: ERRORS[401] }, { status: 401, headers: privateHeaders }));
  }
  try {
    const upstream = await fetch(backendUrl(path), {
      method: "POST",
      headers: { Authorization: authorization },
      cache: "no-store",
    });
    if (!upstream.ok) {
      const status = upstream.status === 401 ? 401 : upstream.status === 409 ? 409 : 502;
      const response = NextResponse.json(
        { error: ERRORS[status] ?? "سامانه پرداخت پاسخ نداد." },
        { status, headers: privateHeaders },
      );
      return status === 401 ? clearSession(response) : response;
    }
    return NextResponse.json(await upstream.json(), { headers: privateHeaders });
  } catch {
    return NextResponse.json({ error: "سامانه پرداخت در دسترس نیست." }, { status: 503, headers: privateHeaders });
  }
}

// Streams one receipt to a fixed backend path with the session credential attached server-side.
export async function relayReceipt(request: NextRequest, path: string): Promise<NextResponse> {
  if (!requireSameOrigin(request)) {
    return NextResponse.json({ error: "درخواست نامعتبر است." }, { status: 403, headers: privateHeaders });
  }
  const authorization = bearer(request);
  const idempotencyKey = request.headers.get("idempotency-key");
  if (!authorization || !idempotencyKey || !request.body) {
    return clearSession(
      NextResponse.json({ error: "نشست یا رسید معتبر نیست." }, { status: 401, headers: privateHeaders }),
    );
  }
  try {
    const init: RequestInit & { duplex: "half" } = {
      method: "POST",
      headers: {
        Authorization: authorization,
        "Content-Type": request.headers.get("content-type") || "application/octet-stream",
        "Idempotency-Key": idempotencyKey,
      },
      body: request.body,
      cache: "no-store",
      duplex: "half",
    };
    const upstream = await fetch(backendUrl(path), init);
    if (!upstream.ok) {
      const status = upstream.status === 401 ? 401 : upstream.status === 413 ? 413 : 409;
      const error =
        status === 401
          ? ERRORS[401]
          : status === 413
            ? "حجم عکس رسید زیاده؛ یه عکس کوچیک‌تر بفرست."
            : "این رسید الان ثبت نشد؛ «بررسی دوباره وضعیت» رو بزن یا از پشتیبانی کمک بگیر.";
      const response = NextResponse.json({ error }, { status, headers: privateHeaders });
      return status === 401 ? clearSession(response) : response;
    }
    return NextResponse.json(await upstream.json(), { headers: privateHeaders });
  } catch {
    return NextResponse.json({ error: "ارسال رسید انجام نشد؛ اتصالت رو بررسی کن و دوباره امتحان کن." }, { status: 503, headers: privateHeaders });
  }
}
