import { NextRequest, NextResponse } from "next/server";

import { backendUrl, bearer, clearSession, privateHeaders } from "../_backend";

export const runtime = "nodejs";

export async function GET(request: NextRequest) {
  const authorization = bearer(request);
  if (!authorization) {
    return clearSession(
      NextResponse.json(
        { error: "نشست پرداخت منقضی است." },
        { status: 401, headers: privateHeaders },
      ),
    );
  }
  try {
    const upstream = await fetch(backendUrl("/customer/payment/checkout"), {
      headers: { Authorization: authorization },
      cache: "no-store",
    });
    if (!upstream.ok) {
      const status = upstream.status === 401 ? 401 : 502;
      const error = status === 401 ? "نشست پرداخت نامعتبر یا منقضی است." : "وضعیت پرداخت در دسترس نیست.";
      const response = NextResponse.json({ error }, { status, headers: privateHeaders });
      return status === 401 ? clearSession(response) : response;
    }
    return NextResponse.json(await upstream.json(), { headers: privateHeaders });
  } catch {
    return NextResponse.json({ error: "سامانه پرداخت در دسترس نیست." }, { status: 503, headers: privateHeaders });
  }
}
