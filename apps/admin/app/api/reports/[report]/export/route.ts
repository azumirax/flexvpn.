import { type NextRequest, NextResponse } from "next/server";

import { exportFilename, REPORT_KEY } from "../../../../../lib/b3";
import { safeCode } from "../../../../../lib/proxy";
import { SESSION_COOKIE, backendUrl, clearSession, credential, fail, privateHeaders, sameOrigin } from "../../../_backend";

export const runtime = "nodejs";

type Context = { params: Promise<{ report: string }> };
const TYPES = new Set(["text/csv; charset=utf-8", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"]);

// Authorized export relay: same-origin POST with CSRF to the backend, which re-checks the report
// and export permissions, records the audited intent and streams the generated file back.
export async function POST(request: NextRequest, context: Context): Promise<NextResponse> {
  const { report } = await context.params;
  if (!REPORT_KEY.test(report) || request.nextUrl.search) return fail(404, "not_found");
  if (!sameOrigin(request)) return fail(403, "invalid");
  const value = credential(request);
  if (!value) return clearSession(fail(401, "unauthenticated"));
  const text = await request.text();
  if (text.length > 2048) return fail(400, "invalid");
  try {
    JSON.parse(text);
  } catch {
    return fail(400, "invalid");
  }
  let upstream: Response;
  try {
    upstream = await fetch(backendUrl(`/admin/reports/${report}/export`), {
      method: "POST",
      headers: {
        Cookie: `${SESSION_COOKIE}=${value}`,
        Origin: request.headers.get("origin") ?? "",
        "X-FlexVPN-CSRF": "1",
        "Content-Type": "application/json",
      },
      body: text,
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
  if (upstream.status === 400 || upstream.status === 422) return fail(400, "invalid");
  const type = upstream.headers.get("content-type") ?? "";
  const filename = exportFilename(upstream.headers.get("content-disposition"));
  if (!upstream.ok || !upstream.body || !TYPES.has(type) || !filename) return fail(502, "unavailable");
  return new NextResponse(upstream.body, {
    status: 200,
    headers: {
      ...privateHeaders,
      "Content-Type": type,
      "Content-Disposition": `attachment; filename="${filename}"`,
      "X-FlexVPN-Rows": (upstream.headers.get("x-flexvpn-rows") ?? "").replace(/\D/g, ""),
    },
  });
}
