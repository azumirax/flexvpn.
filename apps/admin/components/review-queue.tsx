"use client";

// Payment review queue (GET /api/admin/payments/reviews). Full ledger on /payments; the same
// queue in compact form beside an open review on wide screens (master–detail).

import { Fig, Ledger, Pill, Row, Segmented, EmptyLine } from "./console";
import { CustomerName, Money, type CustomerRef, type Paged } from "./finance";
import { useLoad, usePersistedState } from "./hooks";
import { Icon } from "./icons";
import { LoadGate, Pager } from "./ui";
import { DECISIONS, REVIEW_REASONS, pageQuery } from "../lib/finance";
import { dateTime, label } from "../lib/format";
import { ago } from "../lib/operations";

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

const n = (value: number) => value.toLocaleString("fa-IR-u-nu-latn");

export function ReviewQueue({ selected, compact }: { selected?: string; compact?: boolean }) {
  const [view, setView] = usePersistedState<{ state: State; page: number }>("payments", { state: "pending", page: 1 });
  const { status, data, reload } = useLoad<Paged<ReviewRow>>(`/api/admin/payments/reviews?${pageQuery(view.page, { state: view.state })}`);
  return (
    <div className="stack">
      <div className="bank-tools">
        <Segmented
          label="وضعیت بررسی"
          options={[["pending", "در انتظار تصمیم"], ["decided", "تصمیم‌گرفته‌شده"]] as const}
          value={view.state}
          onChange={(state) => setView({ state, page: 1 })}
          counts={view.state === "pending" && data ? { pending: data.total } : undefined}
        />
        {compact ? null : (
          <button type="button" className="btn ghost sm" onClick={reload} disabled={status === "loading"}>
            <Icon name="refresh" size={16} />
            تازه‌سازی
          </button>
        )}
      </div>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.items.length === 0 ? (
          <EmptyLine>{view.state === "pending" ? "موردی در انتظار بررسی نیست." : "هنوز تصمیمی ثبت نشده."}</EmptyLine>
        ) : data ? (
          <>
            <Ledger label="پرداخت‌های نیازمند بررسی" busy={status === "loading"}>
              {data.items.map((review) => (
                <Row
                  key={review.id}
                  href={`/payments/${review.id}`}
                  selected={review.id === selected}
                  tone={review.decision ? "quiet" : "attention"}
                  lead={<Icon name={review.purpose === "topup" ? "wallet" : "payments"} size={18} />}
                  title={<Money rial={review.expected_amount_rial} />}
                  sub={
                    compact ? (
                      <>{review.customer.username ? <bdi dir="ltr">@{review.customer.username}</bdi> : <Fig>{review.customer.telegram_id}</Fig>} · {ago(review.created_at)}</>
                    ) : (
                      <>
                        <CustomerName customer={review.customer} /> · {review.purpose === "topup" ? "شارژ کیف پول · " : ""}{review.bank_name} · {dateTime(review.created_at)}
                        <br />
                        {review.reasons.slice(0, 2).map((reason) => label(REVIEW_REASONS, reason)).join("، ") || "بررسی دستی"}
                      </>
                    )
                  }
                  status={
                    compact ? null : review.decision ? (
                      <Pill tone={review.decision === "REJECT" ? "neutral" : "good"}>{label(DECISIONS, review.decision)}</Pill>
                    ) : (
                      <>
                        <Pill tone={review.receipt_count ? "info" : "neutral"}>{n(review.receipt_count)} رسید</Pill>
                        <Pill tone={review.sms_count ? "info" : "warn"}>{n(review.sms_count)} پیامک</Pill>
                      </>
                    )
                  }
                />
              ))}
            </Ledger>
            <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={(page) => setView({ ...view, page })} />
          </>
        ) : null}
      </LoadGate>
    </div>
  );
}
