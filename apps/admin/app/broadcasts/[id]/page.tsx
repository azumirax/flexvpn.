"use client";

import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import { Progress, phaseTone } from "../../../components/broadcast";
import { BackLink } from "../../../components/finance";
import { useCan } from "../../../components/finance";
import { useAction, useLoad } from "../../../components/hooks";
import { Icon } from "../../../components/icons";
import { ConfirmDialog, LoadGate, Notice, PageHeader, StatusChip } from "../../../components/ui";
import {
  AUDIENCES,
  broadcastPhase,
  CONTENT_KINDS,
  PHASE_LABELS,
  reasonLabel,
  resolvedShare,
  segments,
  type BroadcastDetail,
} from "../../../lib/communications";
import { dateTime } from "../../../lib/format";
import { ago } from "../../../lib/operations";

const STATUS_LABEL: Record<string, string> = { failed: "ناموفق", uncertain: "نامشخص", skipped: "ردشده" };

export default function BroadcastDetailPage() {
  const { id } = useParams<{ id: string }>();
  const { status, data, reload } = useLoad<BroadcastDetail>(`/api/admin/broadcasts/${id}`);
  // Refresh when the tab becomes visible again; there is no live push from the delivery worker.
  useEffect(() => {
    const visible = () => document.visibilityState === "visible" && reload();
    document.addEventListener("visibilitychange", visible);
    return () => document.removeEventListener("visibilitychange", visible);
  }, [reload]);
  const share = data ? resolvedShare(data) : null;
  const can = useCan();
  const action = useAction();
  const [stopping, setStopping] = useState(false);
  const phase = data ? broadcastPhase(data) : null;
  const stop = async () => {
    const result = await action.run("POST", `/api/admin/customer-controls/broadcasts/${id}/stop`);
    if (result.ok || result.reason === "conflict") {
      setStopping(false);
      reload();
    }
  };
  return (
    <>
      <BackLink href="/broadcasts?tab=history">سابقهٔ ارسال</BackLink>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data ? (
          <div className="stack">
            <PageHeader
              title={`ارسال همگانی — ${AUDIENCES[data.audience]?.title ?? data.audience}`}
              subtitle={<>ثبت {dateTime(data.created_at)} ({ago(data.created_at)}){data.actor_label ? <> توسط <bdi dir="ltr">{data.actor_label}</bdi></> : null} · {CONTENT_KINDS[data.content_kind] ?? data.content_kind}</>}
              actions={
                <>
                  {can("broadcasts.manage") && (phase === "preparing" || phase === "sending") ? (
                    <button type="button" className="button danger small" onClick={() => { action.clear(); setStopping(true); }}>توقف ارسال</button>
                  ) : null}
                  <button type="button" className="button ghost small" onClick={reload} disabled={status === "loading"}>
                    <Icon name="refresh" size={16} /> به‌روزرسانی
                  </button>
                </>
              }
            />
            <section className="card stack tight">
              <div className="row between">
                <StatusChip tone={phaseTone(data)}>{PHASE_LABELS[broadcastPhase(data)]}</StatusChip>
                <span className="muted">
                  {data.expanded ? `${data.queued.toLocaleString("fa-IR-u-nu-latn")} گیرنده در صف قرار گرفت` : "فهرست گیرندگان هنوز کامل نشده است"}
                  {share !== null ? ` · ${Math.round(share * 100).toLocaleString("fa-IR-u-nu-latn")}٪ نتیجهٔ نهایی دارد` : ""}
                </span>
              </div>
              <Progress item={data} />
              <div className="segments">
                {segments(data).map((part) => (
                  <div key={part.key}>
                    <span>{part.label}</span>
                    <strong>{part.value.toLocaleString("fa-IR-u-nu-latn")}</strong>
                  </div>
                ))}
              </div>
              {data.uncertain ? (
                <Notice tone="warn">برای {data.uncertain.toLocaleString("fa-IR-u-nu-latn")} گیرنده پاسخ تلگرام دریافت نشد. ممکن است پیام رسیده باشد یا نه؛ برای جلوگیری از پیام تکراری دوباره ارسال نمی‌شود.</Notice>
              ) : null}
              {data.stopped_at ? <Notice tone="warn">ارسال در {dateTime(data.stopped_at)} متوقف شد. پیام‌های ارسال‌شده باقی می‌مانند؛ گیرندگان باقی‌مانده «ردشده» ثبت می‌شوند.</Notice> : null}
              <p className="muted">«ارسال‌شده» فقط وقتی شمرده می‌شود که تلگرام شناسهٔ پیام برگرداند. این صفحه با «به‌روزرسانی» یا بازگشت به آن تازه می‌شود.</p>
            </section>
            {data.reasons.length ? (
              <section className="card list">
                <h2>دلایل ثبت‌شده</h2>
                <ul>
                  {data.reasons.map((reason) => (
                    <li key={`${reason.status}:${reason.code}`} className="row-item">
                      <span><strong>{STATUS_LABEL[reason.status] ?? reason.status}</strong> · {reasonLabel(reason.code)}</span>
                      <span className="num">{reason.count.toLocaleString("fa-IR-u-nu-latn")}</span>
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}
            <section className="card">
              <h2>محتوا</h2>
              {data.message ? (
                <div className="tg-preview"><div className="tg-message" dir="auto">{data.message}</div></div>
              ) : (
                <p className="muted">این ارسال از چت خصوصی ادمین با ربات به‌صورت {CONTENT_KINDS[data.content_kind]} ثبت شده و محتوای آن در پنل وب نگهداری نمی‌شود.</p>
              )}
            </section>
          </div>
        ) : null}
      </LoadGate>
      {stopping ? (
        <ConfirmDialog
          title="توقف ارسال همگانی"
          summary="ارسال به گیرندگانی که هنوز پیام را نگرفته‌اند متوقف می‌شود. پیام‌های ارسال‌شده پس گرفته نمی‌شوند و این کار برگشت‌پذیر نیست."
          confirmLabel="توقف ارسال"
          danger
          busy={action.busy}
          error={action.error}
          onConfirm={() => void stop()}
          onCancel={() => setStopping(false)}
        />
      ) : null}
    </>
  );
}
