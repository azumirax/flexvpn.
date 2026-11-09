"use client";

import Link from "next/link";
import { useState } from "react";

import { useLoad, usePersistedState } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { Badge, Field, HelpTip, LoadGate, Pager, StateCard } from "../../components/ui";
import { telegramLabel } from "../../lib/format";
import { customerQuery, EMPTY_CUSTOMER_FILTERS as EMPTY, type Customer, type CustomerFilters as Filters } from "../../lib/customers";
import { routeFor } from "../../lib/routes";

interface Page {
  items: Customer[];
  page: number;
  page_size: number;
  total: number;
}

export default function Customers() {
  const { profile } = useAdmin();
  const [filters, setFilters] = usePersistedState<Filters>("customers", EMPTY);
  const [draft, setDraft] = useState<Filters>(filters);
  const query = customerQuery(filters);
  const { status, data, reload } = useLoad<Page>(query === null ? null : `/api/admin/customers?${query}`);
  const help = routeFor("/customers")?.help;
  const global = profile.is_owner || profile.scopes?.["users.read"] === "global";

  return (
    <>
      <h1>کاربران {help ? <HelpTip title={help.title} text={help.text} /> : null}</h1>
      {!global ? (
        <p className="notice warn">دسترسی شما محدود به کاربرانی است که به شما ارجاع شده‌اند.</p>
      ) : null}
      <form
        className="card filters"
        onSubmit={(event) => {
          event.preventDefault();
          setFilters({ ...draft, page: 1 });
        }}
      >
        <Field label="شناسهٔ عددی تلگرام">
          <input dir="ltr" inputMode="numeric" value={draft.telegram} onChange={(e) => setDraft({ ...draft, telegram: e.target.value })} />
        </Field>
        <Field label="نام کاربری">
          <input dir="ltr" value={draft.username} onChange={(e) => setDraft({ ...draft, username: e.target.value })} />
        </Field>
        <Field label="وضعیت">
          <select value={draft.status} onChange={(e) => setDraft({ ...draft, status: e.target.value as Filters["status"] })}>
            <option value="">همه</option>
            <option value="active">فعال</option>
            <option value="blocked">مسدود</option>
          </select>
        </Field>
        {global ? (
          <Field label="ارجاع">
            <select value={draft.assignment} onChange={(e) => setDraft({ ...draft, assignment: e.target.value as Filters["assignment"] })}>
              <option value="">همه</option>
              <option value="assigned">ارجاع‌شده</option>
              <option value="unassigned">بدون ارجاع</option>
            </select>
          </Field>
        ) : null}
        <div className="row">
          <button type="submit" className="button">جست‌وجو</button>
          <button type="button" className="button ghost" onClick={() => { setDraft(EMPTY); setFilters(EMPTY); }}>پاک‌کردن</button>
        </div>
      </form>
      {query === null ? (
        <StateCard icon="alert" title="فیلتر نامعتبر است" text="شناسهٔ تلگرام باید عددی و نام کاربری فقط شامل حروف انگلیسی، عدد و _ باشد." />
      ) : (
        <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
          {data && data.items.length === 0 ? (
            <StateCard title="کاربری پیدا نشد" text={global ? "کاربری با این فیلتر وجود ندارد." : "هنوز کاربری به شما ارجاع نشده است."} />
          ) : data ? (
            <section className="card list" aria-busy={status === "loading"}>
              <ul>
                {data.items.map((customer) => (
                  <li key={customer.user_id} className="row-item">
                    <Link className="item-link" href={`/customers/${customer.user_id}`}>
                      <strong dir="ltr">{telegramLabel(customer.username, customer.telegram_id)}</strong>
                      <span className="muted" dir="ltr">{customer.telegram_id}</span>
                    </Link>
                    <span>{customer.service_count.toLocaleString("fa-IR-u-nu-latn")} سرویس</span>
                    <span>{customer.blocked ? <Badge tone="bad">مسدود</Badge> : <Badge tone="good">فعال</Badge>}</span>
                    <span className="muted">
                      {customer.assigned_admin_id ? `ارجاع: ${customer.assigned_admin_username ? `@${customer.assigned_admin_username}` : "ادمین"}` : "بدون ارجاع"}
                    </span>
                  </li>
                ))}
              </ul>
              <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={(page) => setFilters({ ...filters, page })} />
            </section>
          ) : null}
        </LoadGate>
      )}
    </>
  );
}
