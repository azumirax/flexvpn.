import { type NextRequest, NextResponse } from "next/server";

import { isUuid } from "../../../../../lib/proxy";
import { SESSION_COOKIE, backendUrl, clearSession, credential, fail, privateHeaders } from "../../../_backend";

export const runtime = "nodejs";

type Context = { params: Promise<{ id: string }> };
// The download is named without the internal project name (Issue #93), also when an older
// backend still sends the stored archive name.
const NAME = /^attachment; filename="(?:flexvpn-)?(backup-\d{8}T\d{6}Z-[0-9a-f]{8}\.zip)"$/;

// Private archive relay: the backend re-checks backups.manage and audits the download; the bytes
// are streamed with no-store and never cached or exposed through a public path.
export async function GET(request: NextRequest, context: Context): Promise<NextResponse> {
  const { id } = await context.params;
  if (!isUuid(id) || request.nextUrl.search) return fail(404, "not_found");
  const value = credential(request);
  if (!value) return clearSession(fail(401, "unauthenticated"));
  let upstream: Response;
  try {
    upstream = await fetch(backendUrl(`/admin/backups/${id}/download`), {
      headers: { Cookie: `${SESSION_COOKIE}=${value}` },
      cache: "no-store",
    });
  } catch {
    return fail(503, "unavailable");
  }
  if (upstream.status === 401) return clearSession(fail(401, "unauthenticated"));
  if (upstream.status === 403) return fail(403, "forbidden");
  if (upstream.status === 404) return fail(404, "not_found");
  const match = NAME.exec(upstream.headers.get("content-disposition") ?? "");
  if (!upstream.ok || !upstream.body || upstream.headers.get("content-type") !== "application/zip" || !match) {
    return fail(502, "unavailable");
  }
  const length = upstream.headers.get("content-length");
  return new NextResponse(upstream.body, {
    status: 200,
    headers: {
      ...privateHeaders,
      "Content-Type": "application/zip",
      "Content-Disposition": `attachment; filename="${match[1]}"`,
      ...(length && /^\d+$/.test(length) ? { "Content-Length": length } : {}),
    },
  });
}
