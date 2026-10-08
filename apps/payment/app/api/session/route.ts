import { NextRequest, NextResponse } from "next/server";

import {
  SESSION_COOKIE,
  backendUrl,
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
  let upstream: Response;
  try {
    upstream = await fetch(backendUrl("/customer/payment/session"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
    });
  } catch {
    return NextResponse.json({ error: "سامانه پرداخت در دسترس نیست." }, { status: 503, headers: privateHeaders });
  }
  if (!upstream.ok) {
    return NextResponse.json({ error: "احراز هویت پرداخت نامعتبر یا منقضی است." }, { status: 401, headers: privateHeaders });
  }
  const payload = (await upstream.json()) as { credential?: unknown; expires_at?: unknown };
  if (typeof payload.credential !== "string" || typeof payload.expires_at !== "string") {
    return NextResponse.json({ error: "پاسخ سامانه پرداخت نامعتبر است." }, { status: 502, headers: privateHeaders });
  }
  const expires = new Date(payload.expires_at);
  if (!Number.isFinite(expires.valueOf()) || expires <= new Date()) {
    return NextResponse.json({ error: "نشست پرداخت منقضی است." }, { status: 401, headers: privateHeaders });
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
