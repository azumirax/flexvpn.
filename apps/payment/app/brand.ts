// Server-only: the installation's commercial name for the Mini App title (P5-U14, Issue #89).
// Only the public name is read. A missing, failed, invalid or internal (project default) brand
// gives null, and the page then shows the neutral «پرداخت»; checkout never breaks.
import { connection } from "next/server";
import { backendUrl } from "./api/_backend";
import { fetchCustomerBrand } from "./brand-name";

export async function brandName(): Promise<string | null> {
  // Rendered per request: a static build would freeze whatever brand existed at build time.
  await connection();
  return fetchCustomerBrand(fetch, () => backendUrl("/public/brand"));
}
