"use client";

import { useParams } from "next/navigation";

import { BackLink, Money } from "../../../../components/finance";
import { useLoad } from "../../../../components/hooks";
import { Badge, HelpTip, LoadGate } from "../../../../components/ui";
import { dateTime } from "../../../../lib/format";

interface Entry {
  id: string;
  description: string;
  business_reference: string | null;
  status: string;
  correction_kind: string | null;
  posted_at: string | null;
  lines: { side: "debit" | "credit"; amount_rial: number; account_code: string; account_name: string; classification: string }[];
}

const CLASSES: Record<string, string> = { asset: "دارایی", liability: "بدهی", equity: "سرمایه", income: "درآمد", expense: "هزینه" };

export default function JournalEntryPage() {
  const { id } = useParams<{ id: string }>();
  const { status, data, reload } = useLoad<Entry>(`/api/admin/finance/journal/${id}`);
  const total = (side: "debit" | "credit") => data?.lines.filter((line) => line.side === side).reduce((sum, line) => sum + line.amount_rial, 0) ?? 0;
  return (
    <>
      <BackLink href="/finance">بازگشت به امور مالی</BackLink>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data ? (
          <div className="stack">
            <div className="section-head">
              <h1>{data.description}</h1>
              <span className="row">
                <Badge tone={data.status === "posted" ? "good" : "warn"}>{data.status === "posted" ? "قطعی" : "پیش‌نویس"}</Badge>
                {data.correction_kind ? <Badge tone="warn">اصلاحیه</Badge> : null}
              </span>
            </div>
            <section className="card">
              <dl className="facts">
                <dt>مرجع</dt><dd dir="ltr">{data.business_reference ?? "—"}</dd>
                <dt>زمان ثبت قطعی</dt><dd>{dateTime(data.posted_at)}</dd>
              </dl>
            </section>
            <section className="card">
              <h2>ردیف‌ها <HelpTip title="سند متوازن" text="جمع بدهکار و بستانکار هر سند برابر است و سند قطعی هرگز ویرایش نمی‌شود؛ اصلاح فقط با سند معکوس انجام می‌شود." /></h2>
              <div className="table-scroll">
                <table className="ledger-lines">
                  <thead><tr><th>حساب</th><th>نوع</th><th>بدهکار</th><th>بستانکار</th></tr></thead>
                  <tbody>
                    {data.lines.map((line, index) => (
                      <tr key={index}>
                        <td><span>{line.account_name}</span> <span className="muted" dir="ltr">{line.account_code}</span></td>
                        <td>{CLASSES[line.classification] ?? line.classification}</td>
                        <td>{line.side === "debit" ? <Money rial={line.amount_rial} /> : ""}</td>
                        <td>{line.side === "credit" ? <Money rial={line.amount_rial} /> : ""}</td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot><tr><th colSpan={2}>جمع</th><th><Money rial={total("debit")} /></th><th><Money rial={total("credit")} /></th></tr></tfoot>
                </table>
              </div>
            </section>
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}
