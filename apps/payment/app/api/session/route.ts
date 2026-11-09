import { NextRequest, NextResponse } from "next/server";

import {
  SESSION_COOKIE,
  backendUrl,
  clearSession,
  privateHeaders,
  requireSameOrigin,
} from "../_backend";

export const runtime = "nodejs";

export async function POST(request: NextRequest) {
  if (!requireSameOrigin(request)) {
    return NextResponse.json({ error: "درخواست نامعتبر است." }, { status: 403, headers: privateHeaders });
  }
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "درخواست نامعتبر است." }, { status: 400, headers: privateHeaders });
  }
  if (
    typeof body !== "object" ||
    body === null ||
    typeof (body as { init_data?: unknown }).init_data !== "string" ||
    typeof (body as { checkout?: unknown }).checkout !== "string" ||
    (body as { init_data: string }).init_data.length > 8192 ||
    !/^[A-Za-z0-9_-]{43}$/.test((body as { checkout: string }).checkout)
  ) {
    return NextResponse.json({ error: "درخواست نامعتبر است." }, { status: 400, headers: privateHeaders });
  }
  let upstream: Response;
  try {
    upstream = await fetch(backendUrl("/customer/payment/session"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
    });
  } catch {
    return NextResponse.json({ error: "سامانه پرداخت الان در دسترس نیست؛ چند لحظه بعد دوباره امتحان کن." }, { status: 503, headers: privateHeaders });
  }
  if (!upstream.ok) {
    return clearSession(
      NextResponse.json(
        { error: "زمان ورود امن به پرداخت تموم شده. به ربات برگرد و دکمهٔ پرداخت همین سفارش یا شارژ رو دوباره بزن." },
        { status: 401, headers: privateHeaders },
      ),
    );
  }
  const payload = (await upstream.json()) as { credential?: unknown; expires_at?: unknown };
  if (
    typeof payload.credential !== "string" ||
    !/^fvps_[A-Za-z0-9_-]{43}$/.test(payload.credential) ||
    typeof payload.expires_at !== "string"
  ) {
    return NextResponse.json({ error: "پاسخ سامانه پرداخت نامعتبر است." }, { status: 502, headers: privateHeaders });
  }
  const expires = new Date(payload.expires_at);
  if (!Number.isFinite(expires.valueOf()) || expires <= new Date()) {
    return clearSession(
      NextResponse.json(
        { error: "زمان ورود امن به پرداخت تموم شده. به ربات برگرد و دکمهٔ پرداخت همین سفارش یا شارژ رو دوباره بزن." },
        { status: 401, headers: privateHeaders },
      ),
    );
  }
  const response = NextResponse.json({ expires_at: payload.expires_at }, { headers: privateHeaders });
  response.cookies.set(SESSION_COOKIE, payload.credential, {
    httpOnly: true,
    secure: true,
    sameSite: "strict",
    path: "/",
    expires,
  });
  return response;
}
