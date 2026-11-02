import { type NextRequest, NextResponse } from "next/server";

import { isUuid } from "../../../../../lib/proxy";
import { fail } from "../../../_backend";
import { relayReceipt } from "../../../_receipt";

export const runtime = "nodejs";

type Context = { params: Promise<{ refund: string; receipt: string }> };

// Receipt evidence of a refunded order (Stage 5, G12). The backend requires refunds.read and
// payment_review.read and that the receipt belongs to this refund's order; this route only
// accepts two UUIDs and relays a bounded file of an allow-listed type.
export async function GET(request: NextRequest, context: Context): Promise<NextResponse> {
  const { refund, receipt } = await context.params;
  if (!isUuid(refund) || !isUuid(receipt) || request.nextUrl.search) return fail(404, "not_found");
  return relayReceipt(request, `/admin/refunds/${refund}/receipts/${receipt}`);
}
