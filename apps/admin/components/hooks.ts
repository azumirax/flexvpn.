"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { errorMessage } from "../lib/permissions";
import { useAdmin, type ApiResult, type Method } from "./session";

export type LoadStatus = "loading" | "ready" | "error" | "forbidden" | "missing";

// GET a resource; `path` null means "not yet". Reload is explicit so screens never poll.
// Reloading the same resource keeps it on screen (`refreshing`): open dialogs and in-place
// editors stay mounted, so a stale (409) message or a form draft is not lost. A different path
// (another filter or page) shows loading until its own data arrives.
export function useLoad<T>(path: string | null): {
  status: LoadStatus;
  data: T | null;
  refreshing: boolean;
  reload: () => void;
} {
  const { api } = useAdmin();
  const [state, setState] = useState<{ status: LoadStatus; data: T | null; path: string | null; refreshing: boolean }>({ status: "loading", data: null, path: null, refreshing: false });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (path === null) return;
    let live = true;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- show loading before each fetch
    setState((previous) =>
      previous.path === path && previous.status === "ready" && previous.data !== null
        ? { ...previous, refreshing: true }
        : { status: "loading", data: previous.data, path: previous.path, refreshing: false },
    );
    void api<T>(path).then((result) => {
      if (!live) return;
      if (result.ok) setState({ status: "ready", data: result.data, path, refreshing: false });
      else if (result.reason === "forbidden") setState({ status: "forbidden", data: null, path, refreshing: false });
      else if (result.reason === "not_found") setState({ status: "missing", data: null, path, refreshing: false });
      else if (result.reason !== "unauthenticated") setState((previous) => ({ status: "error", data: previous.data, path, refreshing: false }));
    });
    return () => {
      live = false;
    };
  }, [api, path, attempt]);
  const reload = useCallback(() => setAttempt((value) => value + 1), []);
  return { status: state.status, data: state.data, refreshing: state.refreshing, reload };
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
                  : errorMessage(result.code),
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
// `fromUrl` lets a validated deep link (e.g. /services?state=error from Mission Control) override
// the stored value once; the query is then removed so later edits are not overridden again.
export function usePersistedState<T>(
  key: string,
  initial: T,
  fromUrl?: (params: URLSearchParams) => Partial<T> | null,
): [T, (value: T) => void] {
  const [value, setValue] = useState<T>(initial);
  const parse = useRef(fromUrl);
  useEffect(() => {
    let next: T | null = null;
    try {
      const stored = sessionStorage.getItem(`admin:${key}`);
      if (stored) next = JSON.parse(stored) as T;
    } catch {
      // Storage may be unavailable; the screen works without it.
    }
    const linked = parse.current?.(new URLSearchParams(window.location.search)) ?? null;
    if (linked) {
      next = { ...initial, ...linked };
      try {
        sessionStorage.setItem(`admin:${key}`, JSON.stringify(next));
      } catch {
        // ignore
      }
      // Keep the hash: it names the section of a merged page (components/sections.tsx).
      window.history.replaceState(window.history.state, "", window.location.pathname + window.location.hash);
    }
    if (next !== null) setValue(next);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- initial is a constant default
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

// Several allow-listed query values at once; null when none of them is present and valid.
export function linkedValues<K extends string>(spec: Record<K, readonly string[]>) {
  return (params: URLSearchParams): Partial<Record<K, string>> | null => {
    const found: Partial<Record<K, string>> = {};
    for (const name of Object.keys(spec) as K[]) {
      const value = params.get(name);
      if (value && spec[name].includes(value)) found[name] = value;
    }
    return Object.keys(found).length ? found : null;
  };
}

// Accepts a single allow-listed query value, for deep links into list filters.
export function linkedValue<K extends string, V extends string = string>(name: K, allowed: readonly V[]) {
  return (params: URLSearchParams): Partial<Record<K, V>> | null => {
    const value = params.get(name);
    return value && (allowed as readonly string[]).includes(value) ? ({ [name]: value } as Partial<Record<K, V>>) : null;
  };
}
