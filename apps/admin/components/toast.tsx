"use client";

// Short, non-blocking confirmations. Toasts only report outcomes the server already confirmed;
// failures that need a decision stay inline next to the form that caused them.

import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";

import { Icon } from "./icons";
import { usePlatform } from "./platform";

type Tone = "good" | "bad" | "neutral";
interface Toast {
  id: number;
  tone: Tone;
  text: string;
}

const Context = createContext<(text: string, tone?: Tone) => void>(() => undefined);

export function useToast(): (text: string, tone?: Tone) => void {
  return useContext(Context);
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const next = useRef(1);
  const { haptic } = usePlatform();
  const remove = useCallback((id: number) => setItems((list) => list.filter((item) => item.id !== id)), []);
  const show = useCallback(
    (text: string, tone: Tone = "neutral") => {
      const id = next.current++;
      setItems((list) => [...list.slice(-2), { id, tone, text }]);
      if (tone !== "neutral") haptic(tone === "good" ? "success" : "error");
      window.setTimeout(() => remove(id), tone === "bad" ? 6000 : 3500);
    },
    [haptic, remove],
  );
  const value = useMemo(() => show, [show]);
  return (
    <Context.Provider value={value}>
      {children}
      <div className="toasts" aria-live="polite" aria-atomic="false">
        {items.map((item) => (
          <div key={item.id} className={`toast ${item.tone}`} role={item.tone === "bad" ? "alert" : "status"}>
            <Icon name={item.tone === "bad" ? "alert" : "check"} size={18} />
            <span>{item.text}</span>
            <button type="button" aria-label="بستن پیام" onClick={() => remove(item.id)}>
              <Icon name="close" size={16} />
            </button>
          </div>
        ))}
      </div>
    </Context.Provider>
  );
}
