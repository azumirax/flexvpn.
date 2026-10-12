"use client";

import Link from "next/link";

import { CustomerName, Money, Tabs, type CustomerRef, type Paged } from "../../components/finance";
import { useLoad, usePersistedState } from "../../components/hooks";
import { Badge, HelpTip, LoadGate, Pager, StateCard } from "../../components/ui";
import { DECISIONS, REVIEW_REASONS, pageQuery } from "../../lib/finance";
import { dateTime, label } from "../../lib/format";
import { routeFor } from "../../lib/routes";

interface ReviewRow {
  id: string;
  order_id: string | null;
  purpose?: string;
  customer: CustomerRef;
  expected_amount_rial: number;
  bank_name: string;
  reasons: string[];
  created_at: string;
  decision: string | null;
  decided_at: string | null;
  receipt_count: number;
  sms_count: number;
}
type State = "pending" | "decided";

export default function Payments() {
  const [view, setView] = usePersistedState<{ state: State; page: number }>("payments", { state: "pending", page: 1 });
  const { status, data, reload } = useLoad<Paged<ReviewRow>>(`/api/admin/payments/reviews?${pageQuery(view.page, { state: view.state })}`);
  const help = routeFor("/payments")?.help;
  return (
    <>
      <div className="section-head">
        <h1>بررسی پرداخت‌ها {help ? <HelpTip title={help.title} text={help.text} /> : null}</h1>
        <button type="button" className="button ghost small" onClick={reload}>تازه‌سازی</button>
      </div>
      <Tabs tabs={[["pending", "در انتظار تصمیم"], ["decided", "تصمیم‌گرفته‌شده"]] as const} value={view.state} onChange={(state) => setView({ state, page: 1 })} />
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.items.length === 0 ? (
          <StateCard icon="check" title={view.state === "pending" ? "موردی در انتظار بررسی نیست" : "هنوز تصمیمی ثبت نشده"} />
        ) : data ? (
          <section className="card list" aria-busy={status === "loading"}>
            <ul>
              {data.items.map((review) => (
                <li key={review.id} className="row-item">
                  <Link className="item-link" href={`/payments/${review.id}`}>
                    <strong><Money rial={review.expected_amount_rial} /></strong>
                    <span className="muted">
                      {review.purpose === "topup" ? "شارژ کیف پول · " : ""}{review.bank_name} · {dateTime(review.created_at)}
                    </span>
                  </Link>
                  <span><CustomerName customer={review.customer} /></span>
                  <span className="muted">
                    {review.reasons.slice(0, 2).map((reason) => label(REVIEW_REASONS, reason)).join("، ") || "بررسی دستی"}
                  </span>
                  <span className="row">
                    {review.decision ? (
                      <Badge tone={review.decision === "REJECT" ? "neutral" : "good"}>{label(DECISIONS, review.decision)}</Badge>
                    ) : (
                      <Badge tone="warn">{review.receipt_count.toLocaleString("fa-IR")} رسید · {review.sms_count.toLocaleString("fa-IR")} پیامک</Badge>
                    )}
                  </span>
                </li>
              ))}
            </ul>
            <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={(page) => setView({ ...view, page })} />
          </section>
        ) : null}
      </LoadGate>
    </>
  );
}
