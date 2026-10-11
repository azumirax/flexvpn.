"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { linkedValue, useLoad, usePersistedState } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { Badge, Field, LoadGate, Pager, StateCard } from "../../components/ui";
import { dateTime, label, OPERATIONS, SERVICE_KINDS, SERVICE_STATES, telegramLabel } from "../../lib/format";
import { formatBytes } from "../../lib/money";
import { EMPTY_SERVICE_FILTERS as EMPTY, serviceQuery, stateTone, type ServiceFilters, type ServiceRow } from "../../lib/services";

interface Page {
  items: ServiceRow[];
  page: number;
  page_size: number;
  total: number;
}

export default function Services() {
  const { profile } = useAdmin();
  const [filters, setFilters] = usePersistedState<ServiceFilters>("services", EMPTY, linkedValue("state", Object.keys(SERVICE_STATES)));
  const [draft, setDraft] = useState<ServiceFilters>(filters);
  // eslint-disable-next-line react-hooks/set-state-in-effect -- show restored/linked filters in the form
  useEffect(() => setDraft(filters), [filters]);
  const query = serviceQuery(filters);
  const { status, data, reload } = useLoad<Page>(query === null ? null : `/api/admin/services?${query}`);
  const canCreate = profile.permissions.includes("subscriptions.manage");

  return (
    <>
      <div className="section-head">
        <h1>سرویس‌ها</h1>
        {canCreate ? <Link className="button small" href="/services/new">ساخت سرویس دستی</Link> : null}
      </div>
      <form className="card filters" onSubmit={(event) => { event.preventDefault(); setFilters({ ...draft, page: 1 }); }}>
        <Field label="شناسهٔ تلگرام کاربر">
          <input dir="ltr" inputMode="numeric" value={draft.telegram} onChange={(e) => setDraft({ ...draft, telegram: e.target.value })} />
        </Field>
        <Field label="وضعیت">
          <select value={draft.state} onChange={(e) => setDraft({ ...draft, state: e.target.value })}>
            <option value="">همه</option>
            {Object.entries(SERVICE_STATES).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
          </select>
        </Field>
        <Field label="نوع">
          <select value={draft.kind} onChange={(e) => setDraft({ ...draft, kind: e.target.value })}>
            <option value="">همه</option>
            <option value="paid">پولی</option>
            <option value="trial">تست</option>
          </select>
        </Field>
        <div className="row">
          <button type="submit" className="button">اعمال فیلتر</button>
          <button type="button" className="button ghost" onClick={() => { setDraft(EMPTY); setFilters(EMPTY); }}>پاک‌کردن</button>
        </div>
      </form>
      {query === null ? (
        <StateCard icon="alert" title="فیلتر نامعتبر است" text="شناسهٔ تلگرام باید فقط عدد باشد." />
      ) : (
        <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
          {data && data.items.length === 0 ? (
            <StateCard title="سرویسی پیدا نشد" text="با این فیلتر سرویسی در محدودهٔ دسترسی شما وجود ندارد." />
          ) : data ? (
            <section className="card list" aria-busy={status === "loading"}>
              <ul>
                {data.items.map((service) => (
                  <li key={service.id} className="row-item">
                    <Link className="item-link" href={`/services/${service.id}`}>
                      <strong>{service.label ?? service.plan_name ?? "سرویس"}</strong>
                      <span className="muted" dir="ltr">{telegramLabel(service.username, service.telegram_id)}</span>
                    </Link>
                    <span>{service.plan_name ?? "—"} · {formatBytes(service.traffic_bytes)}</span>
                    <span className="muted">{service.expiry_at ? `انقضا: ${dateTime(service.expiry_at)}` : "اعتبار از اولین اتصال"}</span>
                    <span className="row">
                      <Badge tone={stateTone(service.state)}>{label(SERVICE_STATES, service.state)}</Badge>
                      <Badge>{label(SERVICE_KINDS, service.kind)}</Badge>
                      {service.pending_operation ? <Badge tone="warn">{label(OPERATIONS, service.pending_operation)}</Badge> : null}
                    </span>
                  </li>
                ))}
              </ul>
              <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={(page) => setFilters({ ...filters, page })} />
            </section>
          ) : null}
        </LoadGate>
      )}
      {profile.scopes?.["subscriptions.read"] === "own" ? <p className="muted">فقط سرویس‌های کاربران ارجاع‌شده به شما نمایش داده می‌شود.</p> : null}
    </>
  );
}
