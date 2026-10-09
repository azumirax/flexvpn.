import { NextRequest, NextResponse } from "next/server";

import {
  backendUrl,
  bearer,
  clearSession,
  privateHeaders,
  requireSameOrigin,
} from "../_backend";

export const runtime = "nodejs";

export async function POST(request: NextRequest) {
  if (!requireSameOrigin(request)) {
    return NextResponse.json({ error: "درخواست نامعتبر است." }, { status: 403, headers: privateHeaders });
  }
  const authorization = bearer(request);
  const idempotencyKey = request.headers.get("idempotency-key");
  if (!authorization || !idempotencyKey || !request.body) {
    return clearSession(
      NextResponse.json(
        { error: "نشست یا رسید معتبر نیست." },
        { status: 401, headers: privateHeaders },
      ),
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
    const upstream = await fetch(backendUrl("/customer/payment/receipt"), init);
    if (!upstream.ok) {
      const status = upstream.status === 401 ? 401 : upstream.status === 413 ? 413 : 409;
      const error =
        status === 401
          ? "نشست پرداخت نامعتبر یا منقضی است."
          : status === 413
            ? "حجم رسید بیشتر از حد مجاز است."
            : "این رسید قابل ثبت نیست؛ وضعیت سفارش را بررسی کنید.";
      const response = NextResponse.json({ error }, { status, headers: privateHeaders });
      return status === 401 ? clearSession(response) : response;
    }
    return NextResponse.json(await upstream.json(), { headers: privateHeaders });
  } catch {
    return NextResponse.json({ error: "ارسال رسید انجام نشد." }, { status: 503, headers: privateHeaders });
  }
}
