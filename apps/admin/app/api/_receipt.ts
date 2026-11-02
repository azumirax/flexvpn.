import { type NextRequest, NextResponse } from "next/server";

import { RECEIPT_TYPES, MAX_RECEIPT_BYTES } from "../../lib/proxy";
import { SESSION_COOKIE, backendUrl, clearSession, credential, fail } from "./_backend";

// Private receipt evidence relay shared by the review and refund receipt routes. Callers pass
// a backend path built only from validated UUIDs; the backend authorizes the session, the
// permissions and that the receipt belongs to the review or refund. This relays a bounded file
// of an allow-listed type and never caches it.
export async function relayReceipt(request: NextRequest, backendPath: string): Promise<NextResponse> {
  const value = credential(request);
  if (!value) return clearSession(fail(401, "unauthenticated"));
  let upstream: Response;
  try {
    upstream = await fetch(backendUrl(backendPath), {
      headers: { Cookie: `${SESSION_COOKIE}=${value}` },
      cache: "no-store",
    });
  } catch {
    return fail(503, "unavailable");
  }
  if (upstream.status === 401) return clearSession(fail(401, "unauthenticated"));
  if (upstream.status === 403) return fail(403, "forbidden");
  if (upstream.status === 404 || upstream.status === 422) return fail(404, "not_found");
  if (!upstream.ok) return fail(502, "unavailable");
  const type = (upstream.headers.get("content-type") ?? "").split(";", 1)[0].trim().toLowerCase();
  const declared = Number(upstream.headers.get("content-length") ?? "0");
  if (!RECEIPT_TYPES.has(type) || declared > MAX_RECEIPT_BYTES) {
    void upstream.body?.cancel().catch(() => undefined);
    return fail(502, "unavailable");
  }
  const body = await upstream.arrayBuffer();
  if (body.byteLength > MAX_RECEIPT_BYTES) return fail(502, "unavailable");
  return new NextResponse(body, {
    status: 200,
    headers: {
      "Content-Type": type,
      "Content-Length": String(body.byteLength),
      "Cache-Control": "private, no-store",
      "Content-Disposition": "inline",
      "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox",
      "X-Content-Type-Options": "nosniff",
      "Cross-Origin-Resource-Policy": "same-origin",
    },
  });
}
