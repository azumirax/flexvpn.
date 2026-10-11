import { type NextRequest, NextResponse } from "next/server";

import { isUuid } from "../../../../lib/proxy";
import { SESSION_COOKIE, backendUrl, clearSession, credential, fail } from "../../_backend";

export const runtime = "nodejs";

type Context = { params: Promise<{ id: string }> };
const IMAGES = new Set(["image/png", "image/jpeg", "image/webp"]);
const MAX = 5 * 1024 * 1024;

// Private image preview relay; the backend re-checks the asset's own permission per request.
export async function GET(request: NextRequest, context: Context): Promise<NextResponse> {
  const { id } = await context.params;
  if (!isUuid(id) || request.nextUrl.search) return fail(404, "not_found");
  const value = credential(request);
  if (!value) return clearSession(fail(401, "unauthenticated"));
  let upstream: Response;
  try {
    upstream = await fetch(backendUrl(`/admin/assets/${id}/content`), {
      headers: { Cookie: `${SESSION_COOKIE}=${value}` },
      cache: "no-store",
    });
  } catch {
    return fail(503, "unavailable");
  }
  if (upstream.status === 401) return clearSession(fail(401, "unauthenticated"));
  if (upstream.status === 403) return fail(403, "forbidden");
  if (upstream.status === 404) return fail(404, "not_found");
  const type = upstream.headers.get("content-type") ?? "";
  const bytes = upstream.ok ? new Uint8Array(await upstream.arrayBuffer()) : null;
  if (!bytes || !IMAGES.has(type) || bytes.byteLength > MAX) return fail(502, "unavailable");
  return new NextResponse(bytes, {
    status: 200,
    headers: {
      "Cache-Control": "no-store",
      "Content-Type": type,
      "Content-Security-Policy": "default-src 'none'; sandbox",
      "X-Content-Type-Options": "nosniff",
    },
  });
}
