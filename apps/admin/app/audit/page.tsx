"use client";

import { useCallback, useEffect, useState } from "react";

import { useAdmin } from "../../components/session";
import { HelpTip, Skeleton, StateCard, STATES } from "../../components/ui";
import {
  AUDIT_ACTIONS,
  actionLabel,
  actorLabel,
  auditQuery,
  type AuditFilters,
  type AuditItem,
} from "../../lib/audit";
import { routeFor } from "../../lib/routes";

interface AuditPage {
  items: AuditItem[];
  page: number;
  has_more: boolean;
}

const EMPTY: AuditFilters = { action: "", dateFrom: "", dateTo: "" };
type View = "loading" | "ready" | "forbidden" | "error";

export default function Audit() {
  const { api } = useAdmin();
  const [filters, setFilters] = useState<AuditFilters>(EMPTY);
  const [draft, setDraft] = useState<AuditFilters>(EMPTY);
  const [page, setPage] = useState(1);
  const [data, setData] = useState<AuditPage | null>(null);
  const [view, setView] = useState<View>("loading");
  const [attempt, setAttempt] = useState(0);
  const help = routeFor("/audit")?.help;

  const load = useCallback(async () => {
    setView("loading");
    const result = await api<AuditPage>(`/api/audit?${auditQuery(filters, page)}`);
    if (result.ok) {
      setData(result.data);
      setView("ready");
    } else if (result.reason === "forbidden") setView("forbidden");
    else if (result.reason !== "unauthenticated") setView("error");
  }, [api, filters, page]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch on filter/page/retry change
    void load();
  }, [load, attempt]);

  const apply = (next: AuditFilters) => {
    setPage(1);
    setFilters(next);
    setDraft(next);
  };

  return (
    <>
      <h1>
        لاگ فعالیت‌ها {help ? <HelpTip title={help.title} text={help.text} /> : null}
      </h1>
      <form
        className="card filters"
        onSubmit={(event) => {
          event.preventDefault();
          apply(draft);
        }}
      >
        <label>
          نوع اقدام
          <select value={draft.action} onChange={(event) => setDraft({ ...draft, action: event.target.value })}>
            <option value="">همه</option>
            {AUDIT_ACTIONS.map((action) => (
              <option key={action} value={action}>
                {actionLabel(action)}
              </option>
            ))}
          </select>
        </label>
        <label>
          از تاریخ
          <input type="date" dir="ltr" value={draft.dateFrom} onChange={(event) => setDraft({ ...draft, dateFrom: event.target.value })} />
        </label>
        <label>
          تا تاریخ
          <input type="date" dir="ltr" value={draft.dateTo} onChange={(event) => setDraft({ ...draft, dateTo: event.target.value })} />
        </label>
        <div className="row">
          <button type="submit" className="button">اعمال فیلتر</button>
          <button type="button" className="button ghost" onClick={() => apply(EMPTY)}>پاک‌کردن</button>
        </div>
      </form>
      {view === "forbidden" ? (
        <StateCard {...STATES.forbidden} />
      ) : view === "error" ? (
        <StateCard
          icon="alert"
          title="بارگذاری انجام نشد"
          text="دریافت لاگ‌ها ممکن نیست. دوباره تلاش کنید."
          action={{ label: "تلاش دوباره", onClick: () => setAttempt(attempt + 1) }}
        />
      ) : view === "loading" && !data ? (
        <section className="card" aria-busy="true"><Skeleton lines={5} /></section>
      ) : data && data.items.length === 0 ? (
        <StateCard title="موردی یافت نشد" text="برای این فیلتر، فعالیتی ثبت نشده است." />
      ) : data ? (
        <section className="card list" aria-busy={view === "loading"}>
          <ul>
            {data.items.map((item) => (
              <li key={item.id}>
                <strong>{actionLabel(item.action)}</strong>
                <span className="muted">{actorLabel(item)}</span>
                <span className="muted" dir="ltr">{item.target_type} · {item.target_ref}</span>
                <time dateTime={item.created_at}>{new Date(item.created_at).toLocaleString("fa-IR-u-nu-latn")}</time>
              </li>
            ))}
          </ul>
          <div className="pager">
            <button type="button" className="button ghost" disabled={page <= 1 || view === "loading"} onClick={() => setPage(page - 1)}>
              قبلی
            </button>
            <span>صفحهٔ {page.toLocaleString("fa-IR-u-nu-latn")}</span>
            <button type="button" className="button ghost" disabled={!data.has_more || view === "loading"} onClick={() => setPage(page + 1)}>
              بعدی
            </button>
          </div>
        </section>
      ) : null}
    </>
  );
}
