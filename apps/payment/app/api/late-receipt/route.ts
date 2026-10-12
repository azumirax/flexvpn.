import { NextRequest } from "next/server";

import { relayReceipt } from "../_backend";

export const runtime = "nodejs";

// Manual-review-only receipt after a separate late-payment claim; never settles by itself.
export async function POST(request: NextRequest) {
  return relayReceipt(request, "/customer/payment/late-receipt");
}
