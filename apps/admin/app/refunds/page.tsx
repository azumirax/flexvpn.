"use client";

import Link from "next/link";
import { useState } from "react";

import { Money, useCan } from "../../components/finance";
import { linkedValue, useLoad, usePersistedState } from "../../components/hooks";
import { Badge, Field, HelpTip, LoadGate, StateCard } from "../../components/ui";
import { REFUND_CATEGORY, REFUND_STATES, refundTone } from "../../lib/finance";
import { dateTime, label } from "../../lib/format";

interface RefundRow {
  id: string;
  order_id: string;
  state: string;
  category: string;
  cash_rial: number;
  promo_rial: number;
  bank_rial: number;
  created_at: string;
  claimed_card_masked: string | null;
}
const PAGE = 25;

export default function Refunds() {
  const can = useCan();
  const [view, setView] = usePersistedState<{ state: string; search: string; offset: number }>("refunds", { state: "PENDING_REVIEW", search: "", offset: 0 }, linkedValue("state", Object.keys(REFUND_STATES)));
  const [draft, setDraft] = useState(view.search);
  const query = new URLSearchParams({ limit: String(PAGE), offset: String(view.offset) });
  if (view.state) query.set("state", view.state);
  if (view.search) query.set("search", view.search);
  const { status, data, reload } = useLoad<RefundRow[]>(`/api/admin/refunds?${query.toString()}`);
  const searchValue = draft.trim().replace(/^@/, "");
  const searchOk = /^\w{0,64}$/.test(searchValue);
  return (
    <>
      <div className="section-head">
        <h1>
          بازپرداخت‌ها{" "}
          <HelpTip title="بازپرداخت" text="بازپرداخت کیف‌پولی خودکار اصلاح می‌شود؛ بخش بانکی پس از تأیید، دستی و خارج از سامانه به کارت مبدأ واریز و سپس اینجا ثبت می‌شود." />
        </h1>
        {can("refunds.read") ? <Link className="button ghost small" href="/finance-settings">سیاست بازپرداخت</Link> : null}
      </div>
      <form className="card filters" onSubmit={(event) => { event.preventDefault(); if (searchOk) setView({ ...view, search: searchValue, offset: 0 }); }}>
        <div className="field-grid">
          <Field label="وضعیت">
            <select value={view.state} onChange={(e) => setView({ ...view, state: e.target.value, offset: 0 })}>
              <option value="">همه</option>
              {Object.entries(REFUND_STATES).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
            </select>
          </Field>
          <Field label="شناسهٔ تلگرام یا نام کاربری">
            <input dir="ltr" value={draft} onChange={(e) => setDraft(e.target.value)} />
          </Field>
        </div>
        <div className="row"><button type="submit" className="button small" disabled={!searchOk}>جست‌وجو</button></div>
      </form>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.length === 0 && view.offset === 0 ? (
          <StateCard icon="check" title="درخواستی پیدا نشد" />
        ) : data ? (
          <section className="card list">
            <ul>
              {data.map((row) => (
                <li key={row.id} className="row-item">
                  <Link className="item-link" href={`/refunds/${row.id}`}>
                    <strong><Money rial={row.cash_rial + row.promo_rial + row.bank_rial} /></strong>
                    <span className="muted">{label(REFUND_CATEGORY, row.category)} · {dateTime(row.created_at)}</span>
                  </Link>
                  <span className="muted">بانکی: <Money rial={row.bank_rial} /></span>
                  <span className="muted" dir="ltr">{row.claimed_card_masked ?? ""}</span>
                  <Badge tone={refundTone(row.state)}>{label(REFUND_STATES, row.state)}</Badge>
                </li>
              ))}
            </ul>
            <div className="pager">
              <button type="button" className="button ghost" disabled={view.offset === 0} onClick={() => setView({ ...view, offset: Math.max(0, view.offset - PAGE) })}>قبلی</button>
              <span>صفحهٔ {(view.offset / PAGE + 1).toLocaleString("fa-IR-u-nu-latn")}</span>
              <button type="button" className="button ghost" disabled={data.length < PAGE} onClick={() => setView({ ...view, offset: view.offset + PAGE })}>بعدی</button>
            </div>
          </section>
        ) : null}
      </LoadGate>
    </>
  );
}
