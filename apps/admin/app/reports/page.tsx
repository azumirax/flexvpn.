"use client";

import { useEffect, useState } from "react";

import { useLoad, usePersistedState } from "../../components/hooks";
import { useToast } from "../../components/toast";
import { Field, LoadGate, Notice, PageHeader, Pager, StateCard } from "../../components/ui";
import {
  cellText, columnLabel, EMPTY_REPORT_FILTERS, exportBody, exportFilename, reportFilterProblem, reportQuery,
  type ReportFilters, type ReportInfo, type ReportPage,
} from "../../lib/b3";
import { AUDIT_ACTIONS, actionLabel } from "../../lib/audit";
import { errorMessage } from "../../lib/permissions";
import { routeFor } from "../../lib/routes";

interface State { report: string; filters: ReportFilters; page: number }

const fa = (value: number) => value.toLocaleString("fa-IR-u-nu-latn");

export default function Reports() {
  const catalog = useLoad<ReportInfo[]>("/api/admin/reports");
  const [state, setState] = usePersistedState<State>("reports", { report: "", filters: EMPTY_REPORT_FILTERS, page: 1 });
  const [draft, setDraft] = useState<ReportFilters>(state.filters);
  const [exporting, setExporting] = useState<"csv" | "xlsx" | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const toast = useToast();
  // eslint-disable-next-line react-hooks/set-state-in-effect -- show restored filters in the form
  useEffect(() => setDraft(state.filters), [state.filters]);
  const reports = catalog.data ?? [];
  const info = reports.find((item) => item.key === state.report) ?? reports[0];
  const rows = useLoad<ReportPage>(info ? reportQuery(info.key, state.filters, state.page) : null);
  const problem = reportFilterProblem(draft);

  const download = async (format: "csv" | "xlsx") => {
    if (!info || exporting) return;
    setExporting(format);
    setExportError(null);
    try {
      const response = await fetch(`/api/reports/${info.key}/export`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(exportBody(format, state.filters)),
        cache: "no-store",
      });
      if (!response.ok) {
        const detail = (await response.json().catch(() => null)) as { code?: string; error?: string } | null;
        setExportError(errorMessage(detail?.code ?? detail?.error, "ساخت فایل انجام نشد."));
        return;
      }
      const name = exportFilename(response.headers.get("content-disposition")) ?? `report-${info.key}.${format}`;
      const url = URL.createObjectURL(await response.blob());
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = name;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 30_000);
      const count = Number(response.headers.get("x-flexvpn-rows") ?? "0");
      toast(`فایل ${name} با ${fa(count)} ردیف ساخته شد.`, "good");
    } catch {
      setExportError("ارتباط برقرار نشد. دوباره تلاش کنید.");
    } finally {
      setExporting(null);
    }
  };

  const choose = (report: string) => setState({ report, filters: EMPTY_REPORT_FILTERS, page: 1 });
  const kinds = info?.key === "audit" ? AUDIT_ACTIONS : info?.kinds ?? [];
  const kindLabel = (value: string) => (info?.key === "audit" ? actionLabel(value) : info?.columns.find((c) => c.labels[value])?.labels[value] ?? value);
  const stateLabel = (value: string) => (value === "buyers" ? "فقط خریداران" : value === "blocked" ? "فقط مسدودها" : info?.columns.find((c) => c.labels[value])?.labels[value] ?? value);

  return (
    <>
      <PageHeader title="گزارش‌ها و خروجی‌ها" help={routeFor("/reports")?.help} subtitle="زمان‌ها به وقت تهران و مبالغ به تومان دقیق؛ فایل خروجی مبالغ را به ریال صحیح دارد." />
      <LoadGate status={catalog.status} onRetry={catalog.reload}>
        {reports.length === 0 ? (
          <StateCard title="گزارشی در دسترس نیست" text="هیچ‌کدام از دسترسی‌های گزارش برای حساب شما فعال نیست." />
        ) : info ? (
          <div className="bankdesk">
            <div className="bank-index" role="tablist" aria-label="نوع گزارش">
              {reports.map((item) => (
                <button key={item.key} type="button" role="tab" className="bank-tab" aria-selected={item.key === info.key} onClick={() => choose(item.key)}>
                  <strong>{item.title}</strong>
                  <small>{item.can_export ? "قابل خروجی" : "فقط مشاهده"}{item.date_note ? ` · ${item.date_note}` : ""}</small>
                </button>
              ))}
            </div>
            <section className="stack" role="tabpanel" aria-label={info.title}>
              <div className="bank-head">
                <h2>{info.title}</h2>
                <div className="bank-tools">
                  <span className="muted">{rows.data ? <>{fa(rows.data.total)} ردیف · جدیدترین اول</> : "در حال دریافت…"}</span>
                  {info.can_export ? (
                    <div className="form-actions">
                      <button type="button" className="btn ghost sm" disabled={Boolean(exporting)} aria-busy={exporting === "xlsx" || undefined} onClick={() => void download("xlsx")}>
                        {exporting === "xlsx" ? "در حال ساخت…" : "خروجی Excel"}
                      </button>
                      <button type="button" className="btn ghost sm" disabled={Boolean(exporting)} aria-busy={exporting === "csv" || undefined} onClick={() => void download("csv")}>
                        {exporting === "csv" ? "در حال ساخت…" : "خروجی CSV"}
                      </button>
                    </div>
                  ) : <span className="muted">خروجی فایل نیاز به دسترسی «خروجی گرفتن از گزارش‌ها» دارد.</span>}
                </div>
                {exportError ? <Notice>{exportError}</Notice> : null}
                {info.can_export ? <p className="muted" style={{ margin: 0, fontSize: 12.5 }}>خروجی همین فیلتر اعمال‌شده را دارد، در سوابق فعالیت‌ها ثبت می‌شود و اگر از سقف مجاز سرور بیشتر باشد ساخته نمی‌شود (بدون برش پنهان).</p> : null}
              </div>
              <form className="filters" onSubmit={(event) => { event.preventDefault(); if (!problem) setState({ ...state, report: info.key, filters: draft, page: 1 }); }}>
                <div className="field-grid">
                  {info.date_note ? (
                    <>
                      <Field label={`از تاریخ (${info.date_note})`}><input type="date" dir="ltr" value={draft.date_from} onChange={(e) => setDraft({ ...draft, date_from: e.target.value })} /></Field>
                      <Field label="تا تاریخ"><input type="date" dir="ltr" value={draft.date_to} onChange={(e) => setDraft({ ...draft, date_to: e.target.value })} /></Field>
                    </>
                  ) : null}
                  {kinds.length ? (
                    <Field label={info.key === "audit" ? "رویداد" : "نوع"}>
                      <select value={draft.kind} onChange={(e) => setDraft({ ...draft, kind: e.target.value })}>
                        <option value="">همه</option>
                        {kinds.map((value) => <option key={value} value={value}>{kindLabel(value)}</option>)}
                      </select>
                    </Field>
                  ) : null}
                  {info.states.length ? (
                    <Field label="وضعیت">
                      <select value={draft.state} onChange={(e) => setDraft({ ...draft, state: e.target.value })}>
                        <option value="">همه</option>
                        {info.states.map((value) => <option key={value} value={value}>{stateLabel(value)}</option>)}
                      </select>
                    </Field>
                  ) : null}
                </div>
                {problem ? <Notice tone="warn">{problem}</Notice> : null}
                <div className="form-actions">
                  <button type="submit" className="btn sm" disabled={Boolean(problem)}>اعمال فیلتر</button>
                  <button type="button" className="btn ghost sm" onClick={() => choose(info.key)}>پاک‌کردن</button>
                </div>
              </form>
              <LoadGate status={rows.status === "ready" && !rows.data ? "loading" : rows.status} onRetry={rows.reload}>
                {rows.data && rows.data.items.length === 0 ? (
                  <StateCard title="ردیفی پیدا نشد" text="با این فیلتر داده‌ای ثبت نشده است." />
                ) : rows.data ? (
                  <div aria-busy={rows.status === "loading" || rows.refreshing}>
                    <div className="table-scroll ledger-table">
                      <table className="data-table">
                        <thead><tr>{info.columns.map((column) => <th key={column.key} scope="col">{columnLabel(column)}</th>)}</tr></thead>
                        <tbody>
                          {rows.data.items.map((row, index) => (
                            <tr key={index}>
                              {info.columns.map((column) => (
                                <td key={column.key} className={column.kind === "money" || column.kind === "int" ? "num" : undefined} dir={column.kind === "id" ? "ltr" : undefined}>
                                  {cellText(column, row[column.key])}
                                </td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <Pager page={rows.data.page} total={rows.data.total} pageSize={rows.data.page_size} busy={rows.status === "loading"} onPage={(page) => setState({ ...state, report: info.key, page })} />
                  </div>
                ) : null}
              </LoadGate>
            </section>
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}
