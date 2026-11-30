"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { CustomerName, Money, useCan, type CustomerRef, type Paged } from "../../components/finance";
import { linkedValues, useLoad, usePersistedState } from "../../components/hooks";
import { Badge, Field, HelpTip, LoadGate, Pager, StateCard } from "../../components/ui";
import { ATTEMPT_STATUS, FULFILLMENT, FULFILLMENT_FILTER, ORDER_KIND, ORDER_STATUS, orderTone as statusTone, pageQuery } from "../../lib/finance";
import { dateTime, label } from "../../lib/format";
import { routeFor } from "../../lib/routes";
import Gifts from "../../components/pages/gifts";
import { Sections, useSection } from "../../components/sections";

interface OrderRow {
  id: string;
  kind: string;
  gift: boolean;
  status: string;
  purchaser: CustomerRef;
  product_name: string;
  selling_price_rial: number;
  price_policy: string;
  discount_amount_rial: number;
  service_amount_rial: number;
  created_at: string;
  latest_attempt_status: string | null;
  settled: boolean;
  fulfillment_state?: string | null;
  fulfillment_problem_at?: string | null;
}
interface Filters { status: string; kind: string; fulfillment: string; page: number }
const EMPTY: Filters = { status: "", kind: "", fulfillment: "", page: 1 };

function OrderList() {
  const can = useCan();
  const [filters, setFilters] = usePersistedState<Filters>(
    "orders",
    EMPTY,
    linkedValues({ status: Object.keys(ORDER_STATUS), fulfillment: Object.keys(FULFILLMENT_FILTER) }),
  );
  const [draft, setDraft] = useState<Filters>(filters);
  // eslint-disable-next-line react-hooks/set-state-in-effect -- show restored/linked filters in the form
  useEffect(() => setDraft(filters), [filters]);
  const { status, data, reload } = useLoad<Paged<OrderRow>>(
    `/api/admin/orders?${pageQuery(filters.page, { status: filters.status, kind: filters.kind, fulfillment: filters.fulfillment })}`,
  );
  const help = routeFor("/orders")?.help;
  return (
    <>
      <h1>سفارش‌ها {help ? <HelpTip title={help.title} text={help.text} /> : null}</h1>
      <form className="card filters" onSubmit={(event) => { event.preventDefault(); setFilters({ ...draft, page: 1 }); }}>
        <div className="field-grid">
          <Field label="وضعیت">
            <select value={draft.status} onChange={(e) => setDraft({ ...draft, status: e.target.value })}>
              <option value="">همه</option>
              {Object.entries(ORDER_STATUS).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
            </select>
          </Field>
          <Field label="نوع">
            <select value={draft.kind} onChange={(e) => setDraft({ ...draft, kind: e.target.value })}>
              <option value="">همه</option>
              {Object.entries(ORDER_KIND).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
            </select>
          </Field>
          <Field label="تحویل">
            <select value={draft.fulfillment} onChange={(e) => setDraft({ ...draft, fulfillment: e.target.value })}>
              <option value="">همه</option>
              {Object.entries(FULFILLMENT_FILTER).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
            </select>
          </Field>
        </div>
        <div className="row">
          <button type="submit" className="btn">اعمال فیلتر</button>
          <button type="button" className="btn ghost" onClick={() => { setDraft(EMPTY); setFilters(EMPTY); }}>پاک‌کردن</button>
        </div>
      </form>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.items.length === 0 ? (
          <StateCard title="سفارشی پیدا نشد" text="با این فیلتر سفارشی ثبت نشده است." />
        ) : data ? (
          <section className="card list" aria-busy={status === "loading"}>
            <ul>
              {data.items.map((order) => (
                <li key={order.id} className="row-item">
                  <Link className="item-link" href={order.gift && can("gifts.read") ? `/gifts/${order.id}` : `/orders/${order.id}`}>
                    <strong>{order.product_name}</strong>
                    <span className="muted">
                      {label(ORDER_KIND, order.kind)}{order.gift ? " · هدیه" : ""} · {dateTime(order.created_at)}
                    </span>
                  </Link>
                  <span><CustomerName customer={order.purchaser} /></span>
                  <span><Money rial={order.service_amount_rial} /></span>
                  <span className="row">
                    <Badge tone={statusTone(order.status)}>{label(ORDER_STATUS, order.status)}</Badge>
                    {order.price_policy === "reseller_price" ? <Badge>قیمت نماینده</Badge> : null}
                    {order.fulfillment_state === "manual_review" ? <Badge tone="bad">{FULFILLMENT.manual_review}</Badge> : null}
                    {order.fulfillment_state === "pending" && order.fulfillment_problem_at ? <Badge tone="warn">تحویل با تأخیر</Badge> : null}
                    {order.latest_attempt_status && order.status !== "paid" ? (
                      <Badge>{label(ATTEMPT_STATUS, order.latest_attempt_status)}</Badge>
                    ) : null}
                  </span>
                </li>
              ))}
            </ul>
            <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={(page) => setFilters({ ...filters, page })} />
          </section>
        ) : null}
      </LoadGate>
    </>
  );
}

// Gifts keep their own permission (gifts.read) and their purchaser/recipient filters.
export default function Orders() {
  const can = useCan();
  const allowed = useSection();
  return (
    <Sections
      sections={[
        { key: "orders", title: "سفارش‌ها", allowed: can("orders.read"), render: () => <OrderList /> },
        { key: "gifts", title: "هدیه‌ها", allowed: allowed("/gifts"), render: () => <Gifts /> },
      ]}
    />
  );
}
