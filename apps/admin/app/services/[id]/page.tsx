"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useRef, useState } from "react";

import { ProviderOperations } from "../../../components/provider-operations";
import { BackLink } from "../../../components/finance";
import { useAction, useLoad } from "../../../components/hooks";
import { useAdmin } from "../../../components/session";
import { Badge, ConfirmDialog, HelpTip, LoadGate, Notice } from "../../../components/ui";
import { dateTime, label, OPERATIONS, SERVICE_KINDS, SERVICE_STATES, telegramLabel } from "../../../lib/format";
import { formatBytes, formatDuration } from "../../../lib/money";
import { stateTone, type ServiceRow } from "../../../lib/services";

interface Detail extends ServiceRow {
  provider_name: string;
  group_name: string;
  duration_days: number | null;
  duration_seconds: number | null;
  sync_status: string;
  last_synced_at: string | null;
  remaining_bytes: number | null;
  usage_observed_at: string | null;
  can_disable: boolean;
  can_enable: boolean;
}
interface AutoRenew {
  subscription_id: string;
  desired_enabled: boolean;
  admin_paused?: boolean;
  operational_state: string;
  reason?: string | null;
  last_evaluated_at?: string | null;
}

const AUTO_RENEW_STATES: Record<string, string> = {
  ACTIVE: "فعال", ADMIN_PAUSED: "متوقف‌شده توسط ادمین", DISABLED_BY_USER: "خاموش توسط کاربر",
  WAITING_BALANCE: "در انتظار موجودی", WAITING_TOPUP_CONFIRMATION: "در انتظار تأیید شارژ", AWAITING_FULFILLMENT: "در انتظار تحویل",
  CYCLE_COMPLETED: "این دوره انجام شد", PLAN_UNAVAILABLE: "پلن در دسترس نیست", SERVICE_UNAVAILABLE: "سرویس قابل تمدید نیست", SOLD_OUT: "موجودی تمام شده",
};

// Per-service auto-renew (read with auto_renew.read; pause/resume with auto_renew.manage). Pausing
// only stops automatic renewals; resuming never renews a service whose customer turned it off.
function AutoRenewCard({ subscriptionId, canManage }: { subscriptionId: string; canManage: boolean }) {
  const { status, data, reload } = useLoad<AutoRenew>(`/api/admin/auto-renew/${subscriptionId}`);
  const action = useAction();
  const [confirm, setConfirm] = useState(false);
  if (status === "forbidden" || status === "missing") return null;
  const paused = Boolean(data?.admin_paused);
  const submit = async () => {
    const result = await action.run("POST", `/api/admin/auto-renew/${subscriptionId}/pause`, { paused: !paused });
    if (result.ok) {
      setConfirm(false);
      reload();
    }
  };
  return (
    <section className="card stack" aria-labelledby="auto-renew">
      <h2 id="auto-renew">تمدید خودکار</h2>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data ? (
          <>
            <dl className="facts">
              <dt>انتخاب کاربر</dt><dd>{data.desired_enabled ? "روشن" : "خاموش"}</dd>
              <dt>وضعیت</dt><dd>{AUTO_RENEW_STATES[data.operational_state] ?? data.operational_state}</dd>
              <dt>توقف ادمین</dt><dd>{paused ? "بله" : "خیر"}</dd>
              <dt>آخرین بررسی</dt><dd>{dateTime(data.last_evaluated_at ?? null)}</dd>
            </dl>
            {canManage && data.desired_enabled ? (
              <div className="row">
                <button type="button" className={`btn sm${paused ? "" : " ghost"}`} onClick={() => setConfirm(true)}>
                  {paused ? "ادامهٔ تمدید خودکار" : "توقف تمدید خودکار"}
                </button>
              </div>
            ) : null}
          </>
        ) : null}
      </LoadGate>
      {confirm ? (
        <ConfirmDialog
          title={paused ? "ادامهٔ تمدید خودکار" : "توقف تمدید خودکار"}
          summary={paused ? "تمدید خودکار این سرویس طبق انتخاب کاربر دوباره بررسی می‌شود." : "تا ادامهٔ دوباره، این سرویس به‌طور خودکار تمدید نمی‌شود. انتخاب کاربر و سرویس فعلی تغییری نمی‌کند."}
          confirmLabel={paused ? "ادامه" : "توقف"}
          danger={!paused}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirm(false); action.clear(); }}
        />
      ) : null}
    </section>
  );
}

interface HistoryItem {
  id: string;
  state: string;
  effective_at: string;
}

export default function ServiceDetail() {
  const { id } = useParams<{ id: string }>();
  const { profile } = useAdmin();
  const { status, data, reload } = useLoad<Detail>(`/api/admin/services/${id}`);
  const history = useLoad<HistoryItem[]>(`/api/admin/subscriptions/${id}/history?limit=20`);
  const action = useAction();
  const [pending, setPending] = useState<"disable" | "enable" | null>(null);
  const businessKey = useRef<string | null>(null);
  const canManage = profile.permissions.includes("subscriptions.manage");

  const open = (kind: "disable" | "enable") => {
    businessKey.current = crypto.randomUUID(); // one operation identity per confirmation
    setPending(kind);
  };
  const submit = async () => {
    if (!pending || !businessKey.current) return;
    const result = await action.run("POST", `/api/admin/subscriptions/${id}/${pending}-intent`, {
      business_key: businessKey.current,
    });
    if (result.ok) {
      setPending(null);
      reload();
    }
  };

  return (
    <>
      <BackLink href="/services">بازگشت به سرویس‌ها</BackLink>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data ? (
          <div className="stack">
            <h1>{data.label ?? data.plan_name ?? "سرویس"}</h1>
            <section className="card">
              <dl className="facts">
                <dt>کاربر</dt>
                <dd>
                  <Link href={`/customers/${data.user_id}`} dir="ltr">{telegramLabel(data.username, data.telegram_id)}</Link>
                </dd>
                <dt>نوع</dt><dd>{label(SERVICE_KINDS, data.kind)}</dd>
                <dt>وضعیت</dt>
                <dd>
                  <Badge tone={stateTone(data.state)}>{label(SERVICE_STATES, data.state)}</Badge>{" "}
                  {data.pending_operation ? <Badge tone="warn">{label(OPERATIONS, data.pending_operation)}</Badge> : null}
                  {data.suspended_reason ? <Badge tone="bad">محدودشده</Badge> : null}
                </dd>
                <dt>پلن</dt><dd>{data.plan_name ?? "—"}</dd>
                <dt>
                  حجم <HelpTip title="حجم واقعی" text="حجم واقعی از مقدار ثبت‌شده در سامانه است؛ نام پلن (مثلاً «نامحدود») ممکن است سقف استفادهٔ منصفانه را نشان ندهد." />
                </dt>
                <dd>{formatBytes(data.traffic_bytes)}</dd>
                <dt>مدت</dt>
                <dd>{data.duration_seconds ? formatDuration(data.duration_seconds) : "—"}</dd>
                <dt>
                  شروع اعتبار <HelpTip title="شروع اعتبار" text="اعتبار سرویس از اولین اتصال واقعی شروع می‌شود؛ دریافت لینک یا QR سرویس را فعال نمی‌کند." />
                </dt>
                <dd>{data.activation_at ? dateTime(data.activation_at) : "هنوز متصل نشده"}</dd>
                <dt>انقضا</dt><dd>{data.expiry_at ? dateTime(data.expiry_at) : "—"}</dd>
                <dt>حجم باقی‌مانده</dt>
                <dd>{data.remaining_bytes === null ? "نامشخص (دادهٔ تازه موجود نیست)" : formatBytes(data.remaining_bytes)}</dd>
                <dt>سرویس‌دهنده</dt><dd>{data.provider_name} · {data.group_name}</dd>
              </dl>
              {canManage && (data.can_disable || data.can_enable) ? (
                <div className="row">
                  {data.can_disable ? <button type="button" className="btn danger sm" onClick={() => open("disable")}>غیرفعال‌سازی سرویس</button> : null}
                  {data.can_enable ? <button type="button" className="btn sm" onClick={() => open("enable")}>فعال‌سازی مجدد</button> : null}
                </div>
              ) : null}
              {data.pending_operation ? <Notice tone="warn">یک عملیات روی این سرویس در حال انجام است؛ تا پایان آن عملیات جدیدی ثبت نمی‌شود.</Notice> : null}
            </section>
            <section className="card list">
              <h2>تاریخچهٔ وضعیت</h2>
              {history.status === "error" ? <Notice>دریافت تاریخچه ممکن نبود.</Notice> : null}
              <ul>
                {history.data?.map((event) => (
                  <li key={event.id}>
                    <strong>{label(SERVICE_STATES, event.state)}</strong>
                    <time dateTime={event.effective_at}>{dateTime(event.effective_at)}</time>
                  </li>
                ))}
              </ul>
              {history.data && history.data.length === 0 ? <p className="muted">رویدادی ثبت نشده است.</p> : null}
            </section>
            {profile.is_owner || profile.permissions.includes("providers.read") ? (
              <ProviderOperations title="عملیات سرویس‌دهندهٔ این سرویس" defaultFilter="all" subscriptionId={id} />
            ) : null}
            {profile.permissions.includes("auto_renew.read") ? (
              <AutoRenewCard subscriptionId={id} canManage={profile.permissions.includes("auto_renew.manage")} />
            ) : null}
          </div>
        ) : null}
      </LoadGate>
      {pending && data ? (
        <ConfirmDialog
          title={pending === "disable" ? "غیرفعال‌سازی سرویس" : "فعال‌سازی مجدد سرویس"}
          summary={
            pending === "disable"
              ? `سرویس «${data.label ?? data.plan_name ?? ""}» کاربر ${telegramLabel(data.username, data.telegram_id)} غیرفعال می‌شود و اتصال قطع خواهد شد. حجم و اعتبار حفظ می‌شود.`
              : `سرویس «${data.label ?? data.plan_name ?? ""}» کاربر ${telegramLabel(data.username, data.telegram_id)} دوباره فعال می‌شود. اگر حجم تمام شده باشد، فعال‌سازی انجام نمی‌شود.`
          }
          confirmLabel={pending === "disable" ? "غیرفعال شود" : "فعال شود"}
          danger={pending === "disable"}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setPending(null); action.clear(); }}
        />
      ) : null}
    </>
  );
}
