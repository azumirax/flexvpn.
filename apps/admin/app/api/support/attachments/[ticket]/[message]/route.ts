import { type NextRequest, NextResponse } from "next/server";

import { isUuid, MAX_SUPPORT_BYTES, SUPPORT_TYPES } from "../../../../../../lib/proxy";
import { sniffAttachment } from "../../../../../../lib/support";
import { SESSION_COOKIE, backendUrl, clearSession, credential, fail } from "../../../../_backend";

export const runtime = "nodejs";

type Context = { params: Promise<{ ticket: string; message: string }> };

const EXTENSIONS: Record<string, string> = { "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "application/pdf": "pdf" };

// Private support attachment for one ticket message. The backend authorizes the session and
// support_tickets.read and that the message belongs to this ticket; this route accepts two UUIDs
// only (no storage keys or paths), re-checks the content signature and never caches the bytes.
export async function GET(request: NextRequest, context: Context): Promise<NextResponse> {
  const { ticket, message } = await context.params;
  if (!isUuid(ticket) || !isUuid(message) || request.nextUrl.search) return fail(404, "not_found");
  const value = credential(request);
  if (!value) return clearSession(fail(401, "unauthenticated"));
  let upstream: Response;
  try {
    upstream = await fetch(backendUrl(`/admin/support/tickets/${ticket}/messages/${message}/attachment`), {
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
  if (!SUPPORT_TYPES.has(type) || declared > MAX_SUPPORT_BYTES) {
    void upstream.body?.cancel().catch(() => undefined);
    return fail(502, "unavailable");
  }
  const body = new Uint8Array(await upstream.arrayBuffer());
  if (body.byteLength > MAX_SUPPORT_BYTES || sniffAttachment(body) !== type) return fail(502, "unavailable");
  // Images may render inline inside the sandboxed page; PDFs always download.
  const disposition = type === "application/pdf" ? "attachment" : "inline";
  return new NextResponse(body, {
    status: 200,
    headers: {
      "Content-Type": type,
      "Content-Length": String(body.byteLength),
      "Cache-Control": "private, no-store",
      "Content-Disposition": `${disposition}; filename="ticket-attachment.${EXTENSIONS[type]}"`,
      "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox",
      "X-Content-Type-Options": "nosniff",
      "Cross-Origin-Resource-Policy": "same-origin",
    },
  });
}
