// Server-only: the installation's commercial name for page metadata (P5-U14). Only the public
// name is read; any failure falls back to the default so a page never breaks over branding.
import { connection } from "next/server";
import { backendUrl } from "../app/api/_backend";

export const DEFAULT_BRAND = "FlexVPN";

export async function brandName(): Promise<string> {
  // Rendered per request: a static build would freeze whatever brand existed at build time.
  await connection();
  try {
    const response = await fetch(backendUrl("/public/brand"), { cache: "no-store", signal: AbortSignal.timeout(2000) });
    if (!response.ok) return DEFAULT_BRAND;
    const body: unknown = await response.json();
    const name = typeof body === "object" && body !== null ? (body as { name?: unknown }).name : null;
    return typeof name === "string" && name.trim() && name.length <= 64 ? name : DEFAULT_BRAND;
  } catch {
    return DEFAULT_BRAND;
  }
}
