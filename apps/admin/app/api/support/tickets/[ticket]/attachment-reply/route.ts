import { type NextRequest, NextResponse } from "next/server";

import { IDEMPOTENCY_KEY, isUuid, MAX_SUPPORT_BYTES, MAX_SUPPORT_UPLOAD, safeCode } from "../../../../../../lib/proxy";
import { MAX_BODY, sniffAttachment } from "../../../../../../lib/support";
import { SESSION_COOKIE, backendUrl, clearSession, credential, fail, privateHeaders, sameOrigin } from "../../../../_backend";

export const runtime = "nodejs";

type Context = { params: Promise<{ ticket: string }> };

async function capped(request: NextRequest): Promise<Uint8Array<ArrayBuffer> | null> {
  const reader = request.body?.getReader();
  if (!reader) return new Uint8Array(new ArrayBuffer(0));
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > MAX_SUPPORT_UPLOAD) {
      await reader.cancel().catch(() => undefined);
      return null;
    }
    chunks.push(value);
  }
  const out = new Uint8Array(new ArrayBuffer(size));
  let offset = 0;
  for (const chunk of chunks) {
    out.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return out;
}

// Attachment reply: browser multipart → bounded, content-sniffed, base64 JSON to the backend,
// which re-checks permission, version, sniffing, size and single use before storing privately.
// Same-origin, session cookie and Idempotency-Key rules match the generic admin proxy.
export async function POST(request: NextRequest, context: Context): Promise<NextResponse> {
  const { ticket } = await context.params;
  if (!isUuid(ticket) || request.nextUrl.search) return fail(404, "not_found");
  if (!sameOrigin(request)) return fail(403, "invalid");
  const value = credential(request);
  if (!value) return clearSession(fail(401, "unauthenticated"));
  const key = request.headers.get("idempotency-key");
  if (key === null || !IDEMPOTENCY_KEY.test(key)) return fail(400, "invalid");
  const declared = Number(request.headers.get("content-length") ?? "0");
  if (!(request.headers.get("content-type") ?? "").startsWith("multipart/form-data") || declared > MAX_SUPPORT_UPLOAD) {
    return fail(400, "invalid");
  }
  const raw = await capped(request);
  if (raw === null) return fail(400, "invalid");
  let form: FormData;
  try {
    form = await new Response(raw, { headers: { "Content-Type": request.headers.get("content-type") ?? "" } }).formData();
  } catch {
    return fail(400, "invalid");
  }
  const file = form.get("file");
  const version = Number(form.get("expected_version"));
  const caption = form.get("body");
  if (!(file instanceof File) || !Number.isInteger(version) || version < 1 || (caption !== null && typeof caption !== "string")) {
    return fail(400, "invalid");
  }
  const bytes = new Uint8Array(await file.arrayBuffer());
  const text = typeof caption === "string" && caption.trim() ? caption.trim() : null;
  if (bytes.byteLength === 0 || bytes.byteLength > MAX_SUPPORT_BYTES || sniffAttachment(bytes) === null) {
    return NextResponse.json({ error: "conflict", code: "attachment_rejected" }, { status: 409, headers: privateHeaders });
  }
  if (text !== null && text.length > MAX_BODY) return fail(400, "invalid");
  const name = file.name.replace(/[\u0000-\u001f\u007f]/g, "").slice(0, 200) || null;

  let upstream: Response;
  try {
    upstream = await fetch(backendUrl(`/admin/support/tickets/${ticket}/attachment-reply`), {
      method: "POST",
      headers: {
        Cookie: `${SESSION_COOKIE}=${value}`,
        Origin: request.headers.get("origin") ?? "",
        "X-FlexVPN-CSRF": "1",
        "Idempotency-Key": key,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ expected_version: version, body: text, filename: name, content_base64: Buffer.from(bytes).toString("base64") }),
      cache: "no-store",
    });
  } catch {
    return fail(503, "unavailable");
  }
  if (upstream.status === 401) return clearSession(fail(401, "unauthenticated"));
  if (upstream.status === 403) return fail(403, "forbidden");
  if (upstream.status === 404) return fail(404, "not_found");
  if (upstream.status === 409) {
    const detail = (await upstream.json().catch(() => null)) as { detail?: unknown } | null;
    return NextResponse.json({ error: "conflict", code: safeCode(detail?.detail) }, { status: 409, headers: privateHeaders });
  }
  if (upstream.status === 400 || upstream.status === 413 || upstream.status === 422) return fail(400, "invalid");
  if (!upstream.ok) return fail(502, "unavailable");
  return new NextResponse(await upstream.text(), { status: 200, headers: { ...privateHeaders, "Content-Type": "application/json" } });
}
