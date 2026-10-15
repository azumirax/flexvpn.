"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import { sharedBootstrap, type AdminProfile, type SessionState } from "../lib/session";
import { LayerProvider } from "./layers";
import { Shell } from "./shell";
import { ToastProvider } from "./toast";
import { Skeleton, StateCard, STATES } from "./ui";

interface TelegramWebApp {
  initData?: string;
  ready?: () => void;
  expand?: () => void;
}

function telegramInitData(): string {
  const app = (window as unknown as { Telegram?: { WebApp?: TelegramWebApp } }).Telegram?.WebApp;
  app?.ready?.();
  app?.expand?.();
  return typeof app?.initData === "string" ? app.initData : "";
}

function framed(): boolean {
  try {
    return window.self !== window.top;
  } catch {
    return true;
  }
}

export type FailReason =
  | "forbidden" | "invalid" | "unavailable" | "unauthenticated" | "not_found" | "conflict";
export type ApiResult<T> =
  | { ok: true; data: T }
  | { ok: false; reason: FailReason; code?: string };
export type Method = "GET" | "POST" | "PUT";

interface AdminContext {
  profile: AdminProfile;
  api: <T>(path: string, signal?: AbortSignal) => Promise<ApiResult<T>>;
  request: <T>(method: Method, path: string, body?: unknown, idempotencyKey?: string, signal?: AbortSignal) => Promise<ApiResult<T>>;
  logout: () => Promise<void>;
}

const Context = createContext<AdminContext | null>(null);

export function useAdmin(): AdminContext {
  const value = useContext(Context);
  if (!value) throw new Error("Admin session context missing");
  return value;
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<SessionState>({ status: "loading" });

  const start = useCallback(() => {
    setState({ status: "loading" });
    void sharedBootstrap(fetch, telegramInitData(), framed()).then(setState);
  }, []);

  useEffect(() => {
    let live = true;
    void sharedBootstrap(fetch, telegramInitData(), framed()).then((next) => live && setState(next));
    return () => {
      live = false;
    };
  }, []);

  const request = useCallback(
    async <T,>(method: Method, path: string, body?: unknown, idempotencyKey?: string, signal?: AbortSignal): Promise<ApiResult<T>> => {
      try {
        const headers: Record<string, string> = {};
        if (body !== undefined) headers["Content-Type"] = "application/json";
        if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
        const response = await fetch(path, {
          method,
          headers,
          body: body === undefined ? undefined : JSON.stringify(body),
          cache: "no-store",
          signal,
        });
        if (response.status === 401) {
          // Never trust stale permission state: drop it and return to the safe screen.
          setState({ status: "expired" });
          return { ok: false, reason: "unauthenticated" };
        }
        if (response.status === 403) return { ok: false, reason: "forbidden" };
        if (response.status === 404) return { ok: false, reason: "not_found" };
        if (response.status === 400) return { ok: false, reason: "invalid" };
        if (response.status === 409) {
          const detail = (await response.json().catch(() => null)) as { code?: unknown } | null;
          return { ok: false, reason: "conflict", code: typeof detail?.code === "string" ? detail.code : undefined };
        }
        if (response.status === 503) {
          const detail = (await response.json().catch(() => null)) as { code?: unknown } | null;
          return { ok: false, reason: "unavailable", code: typeof detail?.code === "string" ? detail.code : undefined };
        }
        if (!response.ok) return { ok: false, reason: "unavailable" };
        if (response.status === 204) return { ok: true, data: undefined as T };
        return { ok: true, data: (await response.json()) as T };
      } catch {
        return { ok: false, reason: "unavailable" };
      }
    },
    [],
  );
  const api = useCallback(<T,>(path: string, signal?: AbortSignal) => request<T>("GET", path, undefined, undefined, signal), [request]);

  const logout = useCallback(async () => {
    try {
      await fetch("/api/logout", { method: "POST", cache: "no-store" });
    } finally {
      setState({ status: "expired" });
    }
  }, []);

  const value = useMemo(
    () => (state.status === "ready" ? { profile: state.profile, api, request, logout } : null),
    [state, api, request, logout],
  );

  if (value) {
    return (
      <Context.Provider value={value}>
        <LayerProvider>
          <ToastProvider>
            <Shell>{children}</Shell>
          </ToastProvider>
        </LayerProvider>
      </Context.Provider>
    );
  }
  return (
    <main className="gate">
      {state.status === "loading" ? (
        <section className="card state" aria-busy="true" aria-label="در حال ورود">
          <Skeleton lines={3} />
        </section>
      ) : state.status === "no-telegram" ? (
        <StateCard {...STATES.noTelegram} />
      ) : state.status === "denied" ? (
        <StateCard {...STATES.denied} />
      ) : state.status === "expired" ? (
        <StateCard {...STATES.expired} action={{ label: "تلاش دوباره", onClick: start }} />
      ) : (
        <StateCard
          icon="alert"
          title="اتصال برقرار نشد"
          text="ارتباط با سامانه مدیریت ممکن نیست. چند لحظه بعد دوباره تلاش کنید."
          action={{ label: "تلاش دوباره", onClick: start }}
        />
      )}
    </main>
  );
}
