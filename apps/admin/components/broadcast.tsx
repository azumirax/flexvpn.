"use client";

import { broadcastPhase, segments, type BroadcastItem } from "../lib/communications";

// Stacked bar of final outcomes over queued recipients; pending stays empty (never shown as sent).
export function Progress({ item }: { item: BroadcastItem }) {
  const parts = segments(item);
  const total = Math.max(1, item.queued);
  return (
    <div className="progress" role="img" aria-label={parts.map((part) => `${part.label} ${part.value.toLocaleString("fa-IR-u-nu-latn")}`).join("، ")}>
      {parts.filter((part) => part.key !== "pending" && part.value > 0).map((part) => (
        <span key={part.key} className={part.tone} style={{ width: `${(part.value / total) * 100}%` }} />
      ))}
    </div>
  );
}

export function phaseTone(item: BroadcastItem): "info" | "warn" | "good" {
  const phase = broadcastPhase(item);
  return phase === "finished" ? "good" : phase === "sending" ? "info" : "warn";
}

