"use client";

// G12 (spec §6.4): provider operations and each operation's own event history, for every status
// the API filters by (GET providers/operations?status&subscription_id&limit&offset, oldest first;
// GET providers/operations/{id}/history). Read only; providers.read.
import Link from "next/link";
import { useState } from "react";

import { DotGlyph, EmptyLine, Fig, Ledger, Pill, Region, Row, Segmented } from "./console";
import { useLoad } from "./hooks";
import { Icon } from "./icons";
import { Sheet } from "./layers";
import { LoadGate } from "./ui";
import { dateTime, label } from "../lib/format";

export interface ProviderOperation {
  id: string;
  subscription_id: string;
  operation_type: string;
  status: string;
  created_at: string;
  started_at?: string | null;
  completed_at?: string | null;
  error_code: string | null;
}
interface OperationEvent { id: string; operation_id: string; status: string; evidence_ref: string | null; error_code: string | null; created_at: string }

export const OPERATION_TYPES: Record<string, string> = { provision: "ساخت سرویس", renew: "تمدید", disable: "غیرفعال‌سازی", enable: "فعال‌سازی", rotate_link: "تعویض لینک" };
// Backend OperationStatus (subscriptions.py) for operations and their events.
export const OPERATION_STATUS: Record<string, string> = {
  pending: "در صف", running: "در حال انجام", succeeded: "موفق", failed: "ناموفق", uncertain: "نامطمئن", refunded: "بازپرداخت‌شده",
};
const FILTERS = [["uncertain", "نامطمئن"], ["failed", "ناموفق"], ["running", "در حال انجام"], ["pending", "در صف"], ["succeeded", "موفق"], ["refunded", "بازپرداخت‌شده"], ["all", "همه"]] as const;
type Filter = (typeof FILTERS)[number][0];
const PAGE = 25;

export const operationTone = (state: string) => (state === "succeeded" ? "good" : state === "failed" ? "bad" : state === "uncertain" ? "warn" : "neutral");

// Path for one page of operations; the BFF allow-lists these query keys.
export function operationsPath(filter: Filter, page: number, subscriptionId?: string): string {
  const query = new URLSearchParams({ limit: String(PAGE), offset: String((Math.max(1, page) - 1) * PAGE) });
  if (filter !== "all") query.set("status", filter);
  if (subscriptionId) query.set("subscription_id", subscriptionId);
  return `/api/admin/providers/operations?${query.toString()}`;
}

function OperationHistory({ operation, onClose }: { operation: ProviderOperation; onClose: () => void }) {
  const history = useLoad<OperationEvent[]>(`/api/admin/providers/operations/${operation.id}/history`);
  return (
    <Sheet open title={`سابقهٔ ${label(OPERATION_TYPES, operation.operation_type)}`} onClose={onClose}>
      <LoadGate status={history.status === "ready" && !history.data ? "loading" : history.status} onRetry={history.reload}>
        {history.data?.length === 0 ? <EmptyLine glyph="dot">رویدادی برای این عملیات ثبت نشده است.</EmptyLine> : null}
        {history.data?.length ? (
          <Ledger label="رویدادهای عملیات">
            {history.data.map((event) => (
              <Row
                key={event.id}
                lead={<DotGlyph name={event.status === "succeeded" ? "check" : event.status === "failed" || event.status === "uncertain" ? "alert" : "dot"} size={16} />}
                title={label(OPERATION_STATUS, event.status)}
                sub={<>{dateTime(event.created_at)}{event.error_code ? <> · <code dir="ltr">{event.error_code}</code></> : null}{event.evidence_ref ? <> · شاهد <code dir="ltr">{event.evidence_ref}</code></> : null}</>}
                status={<Pill tone={operationTone(event.status)}>{label(OPERATION_STATUS, event.status)}</Pill>}
              />
            ))}
          </Ledger>
        ) : null}
      </LoadGate>
    </Sheet>
  );
}

export function ProviderOperations({
  title,
  help,
  defaultFilter = "uncertain",
  subscriptionId,
  id,
}: {
  title: string;
  help?: { title: string; text: string };
  defaultFilter?: Filter;
  subscriptionId?: string;
  id?: string;
}) {
  const [view, setView] = useState<{ filter: Filter; page: number }>({ filter: defaultFilter, page: 1 });
  const { status, data, reload } = useLoad<ProviderOperation[]>(operationsPath(view.filter, view.page, subscriptionId));
  const [open, setOpen] = useState<ProviderOperation | null>(null);
  const more = (data?.length ?? 0) === PAGE;
  return (
    <Region
      id={id}
      title={title}
      help={help}
      aside={<button type="button" className="btn ghost sm" onClick={reload} disabled={status === "loading"}>تازه‌سازی</button>}
    >
      <div className="stack">
        <Segmented label="وضعیت عملیات" options={FILTERS} value={view.filter} onChange={(filter) => setView({ filter, page: 1 })} />
        <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
          {data && data.length === 0 ? (
            <EmptyLine glyph="check">{view.filter === "uncertain" ? "عملیات نامطمئنی وجود ندارد." : "عملیاتی با این وضعیت ثبت نشده است."}</EmptyLine>
          ) : data ? (
            <>
              <Ledger label="عملیات سرویس‌دهنده" busy={status === "loading"}>
                {data.map((operation) => (
                  <Row
                    key={operation.id}
                    tone={operation.status === "uncertain" || operation.status === "failed" ? "attention" : undefined}
                    lead={<Icon name="providers" size={18} />}
                    title={label(OPERATION_TYPES, operation.operation_type)}
                    sub={<>{dateTime(operation.created_at)}{operation.completed_at ? <> · پایان {dateTime(operation.completed_at)}</> : null}{operation.error_code ? <> · <code dir="ltr">{operation.error_code}</code></> : null}</>}
                    status={<Pill tone={operationTone(operation.status)}>{label(OPERATION_STATUS, operation.status)}</Pill>}
                    trail={
                      <>
                        <button type="button" className="btn ghost sm" onClick={() => setOpen(operation)} aria-haspopup="dialog">سابقهٔ رویدادها</button>
                        {subscriptionId ? null : <Link className="btn quiet sm" href={`/services/${operation.subscription_id}`}>سرویس مربوط</Link>}
                      </>
                    }
                  />
                ))}
              </Ledger>
              <div className="pager">
                <button type="button" className="btn ghost sm" disabled={view.page <= 1 || status === "loading"} onClick={() => setView({ ...view, page: view.page - 1 })}>قبلی</button>
                <span>صفحهٔ <Fig>{view.page}</Fig> · به ترتیب ثبت، قدیمی‌ترین اول</span>
                <button type="button" className="btn ghost sm" disabled={!more || status === "loading"} onClick={() => setView({ ...view, page: view.page + 1 })}>بعدی</button>
              </div>
            </>
          ) : null}
        </LoadGate>
      </div>
      {open ? <OperationHistory operation={open} onClose={() => setOpen(null)} /> : null}
    </Region>
  );
}
