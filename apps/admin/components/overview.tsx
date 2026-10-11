"use client";

// One shared, bounded snapshot of GET /api/admin/operations/overview for the shell badge,
// Mission Control, Workboard and Pulse. No interval polling: it refreshes on demand, when the
// tab becomes visible again and when Home is opened with an old snapshot.

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import type { Overview } from "../lib/operations";
import { OVERVIEW_PERMISSIONS } from "../lib/routes";
import { useAdmin } from "./session";

// "forbidden": this role holds no overview permission, so nothing is requested.
export type OverviewStatus = "loading" | "ready" | "error" | "forbidden";

interface OverviewValue {
  status: OverviewStatus;
  data: Overview | null;
  fetchedAt: number | null;
  refresh: () => void;
  // Refresh only when the snapshot is older than `maxAgeMs`.
  refreshIfOlder: (maxAgeMs: number) => void;
}

const Context = createContext<OverviewValue | null>(null);
const VISIBLE_REFRESH_MS = 60_000;

export function OverviewProvider({ children }: { children: ReactNode }) {
  const { api, profile } = useAdmin();
  const eligible = profile.is_owner || OVERVIEW_PERMISSIONS.some((code) => profile.permissions.includes(code));
  const [state, setState] = useState<{ status: OverviewStatus; data: Overview | null; fetchedAt: number | null }>({
    status: "loading",
    data: null,
    fetchedAt: null,
  });
  const inflight = useRef<AbortController | null>(null);
  const fetchedAt = useRef<number | null>(null);

  const refresh = useCallback(() => {
    if (!eligible) {
      setState({ status: "forbidden", data: null, fetchedAt: null });
      return;
    }
    inflight.current?.abort();
    const controller = new AbortController();
    inflight.current = controller;
    setState((previous) => ({ ...previous, status: previous.data ? previous.status : "loading" }));
    void api<Overview>("/api/admin/operations/overview", controller.signal).then((result) => {
      if (controller.signal.aborted) return;
      inflight.current = null;
      if (result.ok) {
        fetchedAt.current = Date.now();
        setState({ status: "ready", data: result.data, fetchedAt: fetchedAt.current });
      } else if (result.reason === "forbidden") {
        setState({ status: "forbidden", data: null, fetchedAt: null });
      } else if (result.reason !== "unauthenticated") {
        // Keep the last snapshot visible but flagged; never invent replacement values.
        setState((previous) => ({ ...previous, status: "error" }));
      }
    });
  }, [api, eligible]);

  const refreshIfOlder = useCallback(
    (maxAgeMs: number) => {
      if (inflight.current || !eligible) return;
      if (fetchedAt.current === null || Date.now() - fetchedAt.current > maxAgeMs) refresh();
    },
    [refresh, eligible],
  );

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial snapshot
    refresh();
    const visible = () => {
      if (document.visibilityState === "visible") refreshIfOlder(VISIBLE_REFRESH_MS);
    };
    document.addEventListener("visibilitychange", visible);
    return () => {
      document.removeEventListener("visibilitychange", visible);
      inflight.current?.abort();
    };
  }, [refresh, refreshIfOlder]);

  const value = useMemo(() => ({ ...state, refresh, refreshIfOlder }), [state, refresh, refreshIfOlder]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useOverview(): OverviewValue {
  const value = useContext(Context);
  if (!value) throw new Error("Overview context missing");
  return value;
}
