"use client";

// Support queue cards for Mission Control from GET /api/admin/support/summary (support_tickets.read).
// Counts are the server's; the «فوری» marker is a display hint based on the oldest waiting time.

import Link from "next/link";

import { useLoad } from "./hooks";
import { Icon } from "./icons";
import { ago } from "../lib/operations";
import { supportUrgency, type SupportSummary } from "../lib/support";

export function SupportCards() {
  const load = useLoad<SupportSummary>("/api/admin/support/summary");
  if (load.status === "forbidden") return null;
  const data = load.data;
  const cards = data
    ? [
        { key: "waiting", title: "تیکت‌های در انتظار پاسخ", queue: data.waiting, href: "/support?queue=waiting", extra: data.waiting_high ? `${data.waiting_high.toLocaleString("fa-IR")} با اولویت فوری` : "" },
        { key: "mine", title: "تیکت‌های من منتظر پاسخ", queue: data.mine_waiting, href: "/support?queue=mine", extra: "" },
        { key: "unassigned", title: "تیکت‌های بدون مسئول", queue: data.unassigned, href: "/support?queue=unassigned", extra: "" },
      ]
    : [];
  return (
    <>
      <div className="section-title">
        <h2>پشتیبانی</h2>
        <span className="stamp">
          {data ? <>به‌روزشده {ago(data.observed_at)}</> : null}
          <button type="button" className="icon-button" aria-label="به‌روزرسانی صف پشتیبانی" onClick={load.reload} disabled={load.status === "loading"}>
            <Icon name="refresh" size={18} />
          </button>
        </span>
      </div>
      {load.status === "error" ? <p className="muted" role="alert">دریافت صف پشتیبانی انجام نشد؛ عددی نمایش داده نمی‌شود.</p> : null}
      {!data && load.status === "loading" ? <p className="muted" aria-busy="true">در حال دریافت…</p> : null}
      {data ? (
        <div className="grid-cards">
          {cards.map((card) => {
            const urgency = supportUrgency(card.queue);
            return (
              <Link key={card.key} href={card.href} className="action-card" data-urgency={urgency}>
                <span className="ac-icon"><Icon name="inbox" /></span>
                <span className="ac-text">
                  <strong>{card.title}</strong>
                  <span>
                    {card.queue.count ? (card.queue.oldest_at ? `قدیمی‌ترین: ${ago(card.queue.oldest_at)}` : "") : "موردی در انتظار نیست"}
                    {card.extra ? ` · ${card.extra}` : ""}
                    {urgency === "urgent" ? " · انتظار طولانی" : ""}
                  </span>
                </span>
                <span className="ac-count" aria-label={`${card.queue.count.toLocaleString("fa-IR")} تیکت`}>{card.queue.count.toLocaleString("fa-IR")}</span>
              </Link>
            );
          })}
        </div>
      ) : null}
    </>
  );
}
