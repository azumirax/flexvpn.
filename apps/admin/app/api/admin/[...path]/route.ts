import { type NextRequest, NextResponse } from "next/server";

import { IDEMPOTENCY_KEY, isAllowedAdminCall, machineCode, safeCode, safeQuery } from "../../../../lib/proxy";
import {
  SESSION_COOKIE,
  backendUrl,
  clearSession,
  credential,
  fail,
  privateHeaders,
  sameOrigin,
} from "../../_backend";

export const runtime = "nodejs";

const MAX_BODY = 32_768;

type Context = { params: Promise<{ path: string[] }> };

// Browser → BFF → backend. The session cookie is attached server-side only; the browser
// never sees the credential, backend error text, or any route outside the allow-list.
async function proxy(request: NextRequest, context: Context): Promise<NextResponse> {
  const target = (await context.params).path.join("/");
  const method = request.method;
  if (!isAllowedAdminCall(method, target)) return fail(404, "not_found");
  const mutation = method !== "GET";
  if (mutation && !sameOrigin(request)) return fail(403, "invalid");
  const value = credential(request);
  if (!value) return clearSession(fail(401, "unauthenticated"));
  const query = safeQuery(request.nextUrl.searchParams);
  if (query === null) return fail(400, "invalid");

  const headers: Record<string, string> = { Cookie: `${SESSION_COOKIE}=${value}` };
  let body: string | undefined;
  if (mutation) {
    headers.Origin = request.headers.get("origin") ?? "";
    headers["X-FlexVPN-CSRF"] = "1";
    const key = request.headers.get("idempotency-key");
    if (key !== null) {
      if (!IDEMPOTENCY_KEY.test(key)) return fail(400, "invalid");
      headers["Idempotency-Key"] = key;
    }
    const text = await request.text();
    if (text.length > MAX_BODY) return fail(400, "invalid");
    try {
      JSON.parse(text || "{}");
    } catch {
      return fail(400, "invalid");
    }
    body = text || "{}";
    headers["Content-Type"] = "application/json";
  }

  let upstream: Response;
  try {
    upstream = await fetch(backendUrl(`/admin/${target}${query ? `?${query}` : ""}`), {
      method,
      headers,
      body,
      cache: "no-store",
    });
  } catch {
    return fail(503, "unavailable");
  }
  if (upstream.status === 401) return clearSession(fail(401, "unauthenticated"));
  if (upstream.status === 403) return fail(403, "forbidden");
  if (upstream.status === 404) return fail(404, "not_found");
  if (upstream.status === 409 || upstream.status === 410) {
    const detail = (await upstream.json().catch(() => null)) as { detail?: unknown } | null;
    return NextResponse.json(
      { error: "conflict", code: safeCode(detail?.detail) },
      { status: 409, headers: privateHeaders },
    );
  }
  if (upstream.status === 400 || upstream.status === 422) return fail(400, "invalid");
  if (upstream.status === 503) {
    // Provider failures carry a machine code (auth_configuration, timeout…) that tells the
    // admin what to fix; free text is never relayed.
    const detail = (await upstream.json().catch(() => null)) as { detail?: unknown } | null;
    const code = machineCode(detail?.detail);
    return NextResponse.json(code ? { error: "unavailable", code } : { error: "unavailable" }, { status: 503, headers: privateHeaders });
  }
  if (!upstream.ok) return fail(502, "unavailable");
  if (upstream.status === 204) return new NextResponse(null, { status: 204, headers: privateHeaders });
  return new NextResponse(await upstream.text(), {
    status: 200,
    headers: { ...privateHeaders, "Content-Type": "application/json" },
  });
}

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
