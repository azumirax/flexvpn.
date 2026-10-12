import { NextRequest, NextResponse } from "next/server";

import { backendUrl, bearer } from "../_backend";

export const runtime = "nodejs";

const IMAGE_TYPES = new Set(["image/png", "image/jpeg", "image/webp"]);

// The bank icon snapshotted on this session's payment attempt; only validated image bytes.
export async function GET(request: NextRequest) {
  const authorization = bearer(request);
  if (!authorization) return new NextResponse(null, { status: 404, headers: { "Cache-Control": "no-store" } });
  try {
    const upstream = await fetch(backendUrl("/customer/payment/bank-icon"), {
      headers: { Authorization: authorization },
      cache: "no-store",
    });
    const type = upstream.headers.get("content-type")?.split(";", 1)[0] ?? "";
    if (!upstream.ok || !IMAGE_TYPES.has(type)) {
      return new NextResponse(null, { status: 404, headers: { "Cache-Control": "no-store" } });
    }
    return new NextResponse(await upstream.arrayBuffer(), {
      headers: {
        "Content-Type": type,
        "Cache-Control": "private, max-age=300",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
      },
    });
  } catch {
    return new NextResponse(null, { status: 404, headers: { "Cache-Control": "no-store" } });
  }
}
