import { type NextRequest, NextResponse } from "next/server";

import { isUuid } from "../../../../../lib/proxy";
import { fail } from "../../../_backend";
import { relayReceipt } from "../../../_receipt";

export const runtime = "nodejs";

type Context = { params: Promise<{ review: string; receipt: string }> };

// Private receipt evidence for one review. The backend authorizes the session, the review
// permission and that the receipt belongs to this review; this route only accepts two UUIDs,
// never a storage path, and relays a bounded file of an allow-listed type.
export async function GET(request: NextRequest, context: Context): Promise<NextResponse> {
  const { review, receipt } = await context.params;
  if (!isUuid(review) || !isUuid(receipt) || request.nextUrl.search) return fail(404, "not_found");
  return relayReceipt(request, `/admin/payments/reviews/${review}/receipts/${receipt}`);
}
