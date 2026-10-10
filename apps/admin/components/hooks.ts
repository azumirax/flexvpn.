"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { errorMessage } from "../lib/permissions";
import { useAdmin, type ApiResult, type Method } from "./session";

export type LoadStatus = "loading" | "ready" | "error" | "forbidden" | "missing";

// GET a resource; `path` null means "not yet". Reload is explicit so screens never poll.
export function useLoad<T>(path: string | null): {
  status: LoadStatus;
  data: T | null;
  reload: () => void;
} {
  const { api } = useAdmin();
  const [state, setState] = useState<{ status: LoadStatus; data: T | null }>({ status: "loading", data: null });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (path === null) return;
    let live = true;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- show loading before each fetch
    setState((previous) => ({ status: "loading", data: previous.data }));
    void api<T>(path).then((result) => {
      if (!live) return;
      if (result.ok) setState({ status: "ready", data: result.data });
      else if (result.reason === "forbidden") setState({ status: "forbidden", data: null });
      else if (result.reason === "not_found") setState({ status: "missing", data: null });
      else if (result.reason !== "unauthenticated") setState((previous) => ({ status: "error", data: previous.data }));
    });
    return () => {
      live = false;
    };
  }, [api, path, attempt]);
  const reload = useCallback(() => setAttempt((value) => value + 1), []);
  return { ...state, reload };
}

export interface ActionState {
  busy: boolean;
  error: string | null;
  run: <T = unknown>(method: Method, path: string, body?: unknown) => Promise<ApiResult<T>>;
  clear: () => void;
}

// One in-flight mutation at a time (double-submit guard). The Idempotency-Key is reused only
// when an identical request is retried after an ambiguous failure, never across different payloads.
export function useAction(): ActionState {
  const { request } = useAdmin();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inflight = useRef(false);
  const pending = useRef<{ fingerprint: string; key: string } | null>(null);
  const run = useCallback(
    async <T,>(method: Method, path: string, body?: unknown): Promise<ApiResult<T>> => {
      if (inflight.current) return { ok: false, reason: "conflict", code: "busy" };
      inflight.current = true;
      setBusy(true);
      setError(null);
      const fingerprint = `${method} ${path} ${JSON.stringify(body ?? null)}`;
      if (pending.current?.fingerprint !== fingerprint) {
        pending.current = { fingerprint, key: crypto.randomUUID() };
      }
      const result = await request<T>(method, path, body, pending.current.key);
      if (result.ok || result.reason !== "unavailable") pending.current = null;
      if (!result.ok) {
        setError(
          result.reason === "forbidden"
            ? errorMessage("forbidden")
            : result.reason === "not_found"
              ? errorMessage("not_found")
              : result.reason === "conflict"
                ? errorMessage(result.code)
                : result.reason === "invalid"
                  ? errorMessage("invalid")
                  : errorMessage(undefined),
        );
      }
      inflight.current = false;
      setBusy(false);
      return result;
    },
    [request],
  );
  const clear = useCallback(() => setError(null), []);
  return { busy, error, run, clear };
}

// Filter/page state that survives navigating to a detail page and back (per-tab, best effort).
export function usePersistedState<T>(key: string, initial: T): [T, (value: T) => void] {
  const [value, setValue] = useState<T>(initial);
  useEffect(() => {
    try {
      const stored = sessionStorage.getItem(`admin:${key}`);
      // eslint-disable-next-line react-hooks/set-state-in-effect -- restore once after mount
      if (stored) setValue(JSON.parse(stored) as T);
    } catch {
      // Storage may be unavailable; the screen works without it.
    }
  }, [key]);
  const update = useCallback(
    (next: T) => {
      setValue(next);
      try {
        sessionStorage.setItem(`admin:${key}`, JSON.stringify(next));
      } catch {
        // ignore
      }
    },
    [key],
  );
  return [value, update];
}
