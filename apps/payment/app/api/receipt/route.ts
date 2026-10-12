import { NextRequest } from "next/server";

import { relayReceipt } from "../_backend";

export const runtime = "nodejs";

export async function POST(request: NextRequest) {
  return relayReceipt(request, "/customer/payment/receipt");
}
