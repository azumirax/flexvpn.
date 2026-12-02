// Service list helpers (no framework imports).
import { normalizeDigits } from "./money.ts";

export interface ServiceRow {
  id: string;
  user_id: string;
  telegram_id: number | null;
  username: string | null;
  label: string | null;
  kind: string;
  state: string;
  plan_name: string | null;
  traffic_bytes: number | null;
  activation_at: string | null;
  expiry_at: string | null;
  created_at: string;
  pending_operation: string | null;
  suspended_reason: string | null;
}

export interface ServiceFilters {
  telegram: string;
  state: string;
  kind: string;
  page: number;
}

export const EMPTY_SERVICE_FILTERS: ServiceFilters = { telegram: "", state: "", kind: "", page: 1 };
const STATES = ["provisioning", "on_hold", "active", "expired", "disabled", "error"];
const KINDS = ["paid", "trial"];

export function serviceQuery(filters: ServiceFilters): string | null {
  const query = new URLSearchParams({ page: String(Math.max(1, Math.trunc(filters.page) || 1)), page_size: "25" });
  const telegram = normalizeDigits(filters.telegram);
  if (telegram) {
    if (!/^\d{1,18}$/.test(telegram)) return null;
    query.set("telegram_id", telegram);
  }
  if (filters.state) {
    if (!STATES.includes(filters.state)) return null;
    query.set("state", filters.state);
  }
  if (filters.kind) {
    if (!KINDS.includes(filters.kind)) return null;
    query.set("kind", filters.kind);
  }
  return query.toString();
}

export function stateTone(state: string): "good" | "warn" | "bad" | "neutral" {
  if (state === "active") return "good";
  if (state === "error" || state === "disabled") return "bad";
  if (state === "expired" || state === "provisioning") return "warn";
  return "neutral";
}
