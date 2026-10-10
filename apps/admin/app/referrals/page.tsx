"use client";

import Link from "next/link";

import { CustomerName, Money, useCan, type CustomerRef, type Paged } from "../../components/finance";
import { useLoad, usePersistedState } from "../../components/hooks";
import { HelpTip, LoadGate, Notice, Pager, StateCard } from "../../components/ui";
import { pageQuery } from "../../lib/finance";
import { dateTime } from "../../lib/format";
import { bpsToPercent } from "../../lib/money";

interface Commission {
  order_id: string;
  referrer: CustomerRef;
  buyer: CustomerRef;
  rate_bps: number;
  base_rial: number;
  amount_rial: number;
  journal_entry_id: string | null;
  created_at: string;
}
interface Policy { id: string; rate_bps: number; created_at: string }

export default function Referrals() {
  const can = useCan();
  const [page, setPage] = usePersistedState("referrals", 1);
  const policies = useLoad<Policy[]>("/api/admin/referrals/policies");
  const { status, data, reload } = useLoad<Paged<Commission>>(`/api/admin/referrals/commissions?${pageQuery(page)}`);
  const current = policies.data?.[0];
  return (
    <>
      <div className="section-head">
        <h1>
          معرفی و پورسانت{" "}
          <HelpTip title="پورسانت معرفی" text="پورسانت مستقیم یک‌سطحی فقط از سهم پول واقعی خرید یا تمدید (کیف پول نقدی و باقی‌ماندهٔ بانکی) محاسبه می‌شود؛ اعتبار هدیه، تخفیف و افزایش یکتا شامل نمی‌شوند." />
        </h1>
        <Link className="button ghost small" href="/finance-settings">تغییر نرخ</Link>
      </div>
      <section className="card">
        <dl className="facts">
          <dt>نرخ فعلی</dt><dd><strong>{current ? `${bpsToPercent(current.rate_bps)}٪` : "۰٪ (تعریف نشده)"}</strong></dd>
          <dt>از تاریخ</dt><dd>{dateTime(current?.created_at)}</dd>
        </dl>
        {policies.data && policies.data.length > 1 ? (
          <details>
            <summary>نرخ‌های قبلی</summary>
            <ul className="list-plain">
              {policies.data.slice(1).map((policy) => (
                <li key={policy.id} className="muted">{bpsToPercent(policy.rate_bps)}٪ · {dateTime(policy.created_at)}</li>
              ))}
            </ul>
          </details>
        ) : null}
        {policies.status === "error" ? <Notice>دریافت نرخ‌ها ممکن نبود.</Notice> : null}
      </section>
      <h2>پورسانت‌های ثبت‌شده</h2>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.items.length === 0 ? <StateCard title="پورسانتی ثبت نشده" /> : data ? (
          <section className="card list">
            <ul>
              {data.items.map((row) => (
                <li key={row.order_id} className="row-item">
                  <span className="item-link">
                    <strong><Money rial={row.amount_rial} /></strong>
                    <span className="muted">{bpsToPercent(row.rate_bps)}٪ از <Money rial={row.base_rial} /> · {dateTime(row.created_at)}</span>
                  </span>
                  <span>معرف: <CustomerName customer={row.referrer} /></span>
                  <span>خریدار: <CustomerName customer={row.buyer} /></span>
                  <span className="row">
                    {can("payment_review.read") ? <Link href={`/orders/${row.order_id}`}>سفارش</Link> : null}
                    {row.journal_entry_id && can("wallet_admin.read") ? <Link href={`/finance/journal/${row.journal_entry_id}`}>سند</Link> : null}
                  </span>
                </li>
              ))}
            </ul>
            <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={setPage} />
          </section>
        ) : null}
      </LoadGate>
    </>
  );
}
