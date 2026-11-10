"use client";

// Support queues for Mission Control from GET /api/admin/support/summary (support_tickets.read).
// Counts are the server's; the «فوری» marker is a display hint based on the oldest waiting time.

import { EmptyLine, Ledger, Pill, Region, Row } from "./console";
import { useLoad } from "./hooks";
import { Icon } from "./icons";
import { ago } from "../lib/operations";
import { supportUrgency, type SupportSummary } from "../lib/support";

const n = (value: number) => value.toLocaleString("fa-IR-u-nu-latn");

export function SupportQueue() {
  const load = useLoad<SupportSummary>("/api/admin/support/summary");
  if (load.status === "forbidden") return null;
  // An unexpected body (older backend, proxy error page) is treated as a failed read, never as
  // numbers; one bad response must not take Mission Control down.
  const valid = (queue: unknown) => typeof queue === "object" && queue !== null && typeof (queue as { count?: unknown }).count === "number";
  const data = load.data && valid(load.data.waiting) && valid(load.data.mine_waiting) && valid(load.data.unassigned) ? load.data : null;
  const malformed = load.status === "ready" && load.data !== null && data === null;
  const queues = data
    ? [
        { key: "waiting", title: "تیکت‌های در انتظار پاسخ", queue: data.waiting, href: "/support?queue=waiting", extra: data.waiting_high ? `${n(data.waiting_high)} با اولویت فوری` : "" },
        { key: "mine", title: "تیکت‌های من منتظر پاسخ", queue: data.mine_waiting, href: "/support?queue=mine", extra: "" },
        { key: "unassigned", title: "تیکت‌های بدون مسئول", queue: data.unassigned, href: "/support?queue=unassigned", extra: "" },
      ]
    : [];
  return (
    <Region
      title="پشتیبانی"
      aside={
        <>
          {data ? <span>به‌روزشده {ago(data.observed_at)}</span> : null}
          <button type="button" className="icon-btn" aria-label="به‌روزرسانی صف پشتیبانی" onClick={load.reload} disabled={load.status === "loading"}>
            <Icon name="refresh" size={16} />
          </button>
        </>
      }
    >
      {load.status === "error" || malformed ? <p className="muted" role="alert">دریافت صف پشتیبانی انجام نشد؛ عددی نمایش داده نمی‌شود.</p> : null}
      {!data && load.status === "loading" ? <EmptyLine glyph="wait">در حال دریافت…</EmptyLine> : null}
      {data ? (
        <Ledger label="صف‌های پشتیبانی">
          {queues.map((item) => {
            const urgency = supportUrgency(item.queue);
            return (
              <Row
                key={item.key}
                href={item.href}
                tone={urgency === "urgent" ? "urgent" : urgency === "clear" ? "quiet" : "attention"}
                lead={<Icon name="inbox" size={18} />}
                title={item.title}
                sub={[
                  item.queue.count ? (item.queue.oldest_at ? `قدیمی‌ترین: ${ago(item.queue.oldest_at)}` : "") : "موردی در انتظار نیست",
                  item.extra,
                ].filter(Boolean).join(" · ")}
                figure={<span aria-label={`${n(item.queue.count)} تیکت`}>{n(item.queue.count)}</span>}
                status={urgency === "urgent" ? <Pill tone="bad">انتظار طولانی</Pill> : null}
              />
            );
          })}
        </Ledger>
      ) : null}
    </Region>
  );
}
