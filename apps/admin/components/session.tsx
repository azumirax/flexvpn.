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

import { bootstrapSession, type AdminProfile, type SessionState } from "../lib/session";
import { Shell } from "./shell";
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

export type ApiResult<T> =
  | { ok: true; data: T }
  | { ok: false; reason: "forbidden" | "invalid" | "unavailable" | "unauthenticated" };

interface AdminContext {
  profile: AdminProfile;
  api: <T>(path: string) => Promise<ApiResult<T>>;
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
    void bootstrapSession(fetch, telegramInitData()).then(setState);
  }, []);

  useEffect(() => {
    let live = true;
    void bootstrapSession(fetch, telegramInitData()).then((next) => live && setState(next));
    return () => {
      live = false;
    };
  }, []);

  const api = useCallback(async <T,>(path: string): Promise<ApiResult<T>> => {
    try {
      const response = await fetch(path, { cache: "no-store" });
      if (response.status === 401) {
        // Never trust stale permission state: drop it and return to the safe screen.
        setState({ status: "expired" });
        return { ok: false, reason: "unauthenticated" };
      }
      if (response.status === 403) return { ok: false, reason: "forbidden" };
      if (response.status === 400) return { ok: false, reason: "invalid" };
      if (!response.ok) return { ok: false, reason: "unavailable" };
      return { ok: true, data: (await response.json()) as T };
    } catch {
      return { ok: false, reason: "unavailable" };
    }
  }, []);

  const logout = useCallback(async () => {
    try {
      await fetch("/api/logout", { method: "POST", cache: "no-store" });
    } finally {
      setState({ status: "expired" });
    }
  }, []);

  const value = useMemo(
    () => (state.status === "ready" ? { profile: state.profile, api, logout } : null),
    [state, api, logout],
  );

  if (value) {
    return (
      <Context.Provider value={value}>
        <Shell>{children}</Shell>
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
