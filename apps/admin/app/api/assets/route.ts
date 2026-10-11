import { type NextRequest, NextResponse } from "next/server";

import { MAX_ASSET_BYTES, sniffImage } from "../../../lib/b3";
import { IDEMPOTENCY_KEY, safeCode } from "../../../lib/proxy";
import { SESSION_COOKIE, backendUrl, clearSession, credential, fail, privateHeaders, sameOrigin } from "../_backend";

export const runtime = "nodejs";

const MAX_UPLOAD = MAX_ASSET_BYTES + 64 * 1024;

// Image upload: bounded multipart → byte-sniffed → base64 JSON to the backend, which re-checks
// the permission for the asset purpose, the type, size and dimensions before private storage.
export async function POST(request: NextRequest): Promise<NextResponse> {
  if (request.nextUrl.search) return fail(404, "not_found");
  if (!sameOrigin(request)) return fail(403, "invalid");
  const value = credential(request);
  if (!value) return clearSession(fail(401, "unauthenticated"));
  const key = request.headers.get("idempotency-key");
  if (key === null || !IDEMPOTENCY_KEY.test(key)) return fail(400, "invalid");
  const declared = Number(request.headers.get("content-length") ?? "0");
  if (!(request.headers.get("content-type") ?? "").startsWith("multipart/form-data") || declared > MAX_UPLOAD) {
    return fail(400, "invalid");
  }
  let form: FormData;
  try {
    const raw = await request.arrayBuffer();
    if (raw.byteLength > MAX_UPLOAD) return fail(400, "invalid");
    form = await new Response(raw, { headers: { "Content-Type": request.headers.get("content-type") ?? "" } }).formData();
  } catch {
    return fail(400, "invalid");
  }
  const file = form.get("file");
  const purpose = form.get("purpose");
  const label = form.get("label");
  if (!(file instanceof File) || (purpose !== "banner" && purpose !== "bank_icon") || typeof label !== "string" || !label.trim() || label.length > 200) {
    return fail(400, "invalid");
  }
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (bytes.byteLength === 0 || bytes.byteLength > MAX_ASSET_BYTES || sniffImage(bytes) === null) {
    return NextResponse.json({ error: "conflict", code: "asset_type_unsupported" }, { status: 409, headers: privateHeaders });
  }
  let upstream: Response;
  try {
    upstream = await fetch(backendUrl("/admin/assets"), {
      method: "POST",
      headers: {
        Cookie: `${SESSION_COOKIE}=${value}`,
        Origin: request.headers.get("origin") ?? "",
        "X-FlexVPN-CSRF": "1",
        "Idempotency-Key": key,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ purpose, label: label.trim(), content_base64: Buffer.from(bytes).toString("base64") }),
      cache: "no-store",
    });
  } catch {
    return fail(503, "unavailable");
  }
  if (upstream.status === 401) return clearSession(fail(401, "unauthenticated"));
  if (upstream.status === 403) return fail(403, "forbidden");
  if (upstream.status === 409) {
    const detail = (await upstream.json().catch(() => null)) as { detail?: unknown } | null;
    return NextResponse.json({ error: "conflict", code: safeCode(detail?.detail) }, { status: 409, headers: privateHeaders });
  }
  if (!upstream.ok) return fail(upstream.status === 422 || upstream.status === 400 ? 400 : 502, upstream.status === 422 || upstream.status === 400 ? "invalid" : "unavailable");
  return new NextResponse(await upstream.text(), { status: 200, headers: { ...privateHeaders, "Content-Type": "application/json" } });
}
