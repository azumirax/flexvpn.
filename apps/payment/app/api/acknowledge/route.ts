import { NextRequest } from "next/server";

import { relayAction } from "../_backend";

export const runtime = "nodejs";

export async function POST(request: NextRequest) {
  return relayAction(request, "/customer/payment/acknowledge");
}
