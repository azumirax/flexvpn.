// Server-only: the installation's commercial name for page metadata (P5-U14). Only the public
// name is read. Any failure, a missing brand or the project's internal name gives null and the
// page title is the neutral «مدیریت» (Issue #93); a page never breaks over branding.
import { connection } from "next/server";
import { backendUrl } from "../app/api/_backend";
import { showableBrand } from "./internal-name.ts";

export async function brandName(): Promise<string | null> {
  // Rendered per request: a static build would freeze whatever brand existed at build time.
  await connection();
  try {
    const response = await fetch(backendUrl("/public/brand"), { cache: "no-store", signal: AbortSignal.timeout(2000) });
    if (!response.ok) return null;
    const body: unknown = await response.json();
    return showableBrand(typeof body === "object" && body !== null ? (body as { name?: unknown }).name : null);
  } catch {
    return null;
  }
}

/** «<brand> · مدیریت», or just «مدیریت» without a showable brand. */
export function adminTitle(name: string | null): string {
  return name ? `${name} · مدیریت` : "مدیریت";
}
