"use client";

import Link from "next/link";

import { CustomerName, Money, Tabs, useCan, type CustomerRef, type Paged } from "../../components/finance";
import { useLoad, usePersistedState } from "../../components/hooks";
import { Badge, HelpTip, LoadGate, Pager, StateCard } from "../../components/ui";
import { PAYMENT_PURPOSE, PROVENANCE, pageQuery } from "../../lib/finance";
import { dateTime, label } from "../../lib/format";
import { routeFor } from "../../lib/routes";

interface PaymentRow {
  id: string;
  customer: CustomerRef;
  amount_rial: number;
  purpose: string;
  provenance: string;
  review_id: string;
  order_id: string | null;
  journal_entry_id: string;
  created_at: string;
}
interface EntryRow {
  id: string;
  description: string;
  business_reference: string | null;
  correction_kind: string | null;
  posted_at: string;
  amount_rial: number;
}
type Tab = "payments" | "journal";

function Payments() {
  const can = useCan();
  const [page, setPage] = usePersistedState("finance-payments", 1);
  const { status, data, reload } = useLoad<Paged<PaymentRow>>(`/api/admin/finance/payments?${pageQuery(page)}`);
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data && data.items.length === 0 ? <StateCard title="پرداخت تأییدشده‌ای ثبت نشده" /> : data ? (
        <section className="card list">
          <ul>
            {data.items.map((row) => (
              <li key={row.id} className="row-item">
                <span className="item-link">
                  <strong><Money rial={row.amount_rial} /></strong>
                  <span className="muted">{dateTime(row.created_at)}</span>
                </span>
                <span><CustomerName customer={row.customer} /></span>
                <span className="row">
                  <Badge>{label(PAYMENT_PURPOSE, row.purpose)}</Badge>
                  <Badge tone={row.provenance === "AUTO" ? "good" : "neutral"}>{label(PROVENANCE, row.provenance)}</Badge>
                </span>
                <span className="row">
                  {row.order_id && can("orders.read") ? <Link href={`/orders/${row.order_id}`}>سفارش</Link> : null}
                  <Link href={`/payments/${row.review_id}`}>بررسی</Link>
                  {can("wallet_admin.read") ? <Link href={`/finance/journal/${row.journal_entry_id}`}>سند</Link> : null}
                </span>
              </li>
            ))}
          </ul>
          <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={setPage} />
        </section>
      ) : null}
    </LoadGate>
  );
}

function Journal() {
  const [page, setPage] = usePersistedState("finance-journal", 1);
  const { status, data, reload } = useLoad<Paged<EntryRow>>(`/api/admin/finance/journal?${pageQuery(page)}`);
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data && data.items.length === 0 ? <StateCard title="سندی ثبت نشده" /> : data ? (
        <section className="card list">
          <ul>
            {data.items.map((row) => (
              <li key={row.id} className="row-item">
                <Link className="item-link" href={`/finance/journal/${row.id}`}>
                  <strong>{row.description}</strong>
                  <span className="muted" dir="ltr">{row.business_reference ?? ""}</span>
                </Link>
                <span><Money rial={row.amount_rial} /></span>
                <span className="muted">{dateTime(row.posted_at)}</span>
                <span>{row.correction_kind ? <Badge tone="warn">اصلاحیه</Badge> : null}</span>
              </li>
            ))}
          </ul>
          <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={setPage} />
        </section>
      ) : null}
    </LoadGate>
  );
}

export default function Finance() {
  const can = useCan();
  const tabs = ([["payments", "پرداخت‌های تأییدشده", "payment_review.read"], ["journal", "اسناد دفتر کل", "wallet_admin.read"]] as const)
    .filter(([, , permission]) => can(permission))
    .map(([key, text]) => [key, text] as const);
  const [chosen, setTab] = usePersistedState<Tab>("finance-tab", "payments");
  const tab = tabs.some(([key]) => key === chosen) ? chosen : tabs[0]?.[0];
  const help = routeFor("/finance")?.help;
  return (
    <>
      <h1>امور مالی {help ? <HelpTip title={help.title} text={help.text} /> : null}</h1>
      {tabs.length > 1 ? <Tabs tabs={tabs} value={tab ?? "payments"} onChange={setTab} /> : null}
      {tab === "payments" ? <Payments /> : tab === "journal" ? <Journal /> : null}
    </>
  );
}
