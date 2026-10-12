"use client";

import { useState } from "react";

import { CustomerName, Money, Tabs, useCan, type CustomerRef } from "../../components/finance";
import { useAction, useLoad, usePersistedState } from "../../components/hooks";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, StateCard } from "../../components/ui";
import { dateTime, label } from "../../lib/format";
import { bpsToPercent } from "../../lib/money";
import { routeFor } from "../../lib/routes";
import { PAYMENT_STATE, TOPUP_STATUS } from "../../lib/wallet";

interface TopupRow {
  id: string;
  customer: CustomerRef;
  amount_rial: number;
  bonus_rate_bps: number;
  bonus_rial: number;
  status: string;
  payment_state: string | null;
  created_at: string;
}
interface TransferRow {
  id: string;
  sender: CustomerRef;
  recipient: CustomerRef;
  amount_rial: number;
  created_at: string;
  reversed_at: string | null;
  reversal_reason: string | null;
}
type View = "topups" | "transfers";

function Topups() {
  const { status, data, reload } = useLoad<TopupRow[]>("/api/admin/wallet-topups?limit=100");
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data && data.length === 0 ? <StateCard icon="check" title="هنوز درخواست شارژی ثبت نشده" /> : null}
      {data && data.length ? (
        <section className="card list">
          <ul>
            {data.map((row) => (
              <li key={row.id} className="row-item">
                <span>
                  <strong><Money rial={row.amount_rial} /></strong>
                  {row.bonus_rial ? <span className="muted"> · پاداش <Money rial={row.bonus_rial} /> ({bpsToPercent(row.bonus_rate_bps)}٪)</span> : null}
                </span>
                <span><CustomerName customer={row.customer} /></span>
                <span className="muted">{dateTime(row.created_at)}</span>
                <span className="row">
                  <Badge tone={row.status === "credited" ? "good" : row.status === "pending" ? "warn" : "neutral"}>{label(TOPUP_STATUS, row.status)}</Badge>
                  {row.status === "pending" && row.payment_state ? <Badge>{label(PAYMENT_STATE, row.payment_state)}</Badge> : null}
                </span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </LoadGate>
  );
}

function Transfers() {
  const can = useCan();
  const { status, data, reload } = useLoad<TransferRow[]>("/api/admin/wallet-transfers?limit=100");
  const action = useAction();
  const [target, setTarget] = useState<TransferRow | null>(null);
  const [reason, setReason] = useState("");
  const submit = async () => {
    if (!target || !reason.trim()) return;
    const result = await action.run("POST", `/api/admin/wallet-transfers/${target.id}/reverse`, { reason: reason.trim() });
    if (result.ok) {
      setTarget(null);
      setReason("");
      reload();
    }
  };
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data && data.length === 0 ? <StateCard icon="check" title="هنوز انتقالی انجام نشده" /> : null}
      {data && data.length ? (
        <section className="card list">
          <ul>
            {data.map((row) => (
              <li key={row.id} className="row-item">
                <strong><Money rial={row.amount_rial} /></strong>
                <span>
                  <CustomerName customer={row.sender} /> ← <CustomerName customer={row.recipient} />
                </span>
                <span className="muted">{dateTime(row.created_at)}</span>
                <span className="row">
                  {row.reversed_at ? (
                    <Badge>برگشت‌خورده {row.reversal_reason ? `· ${row.reversal_reason}` : ""}</Badge>
                  ) : can("wallet_admin.adjust") ? (
                    <button type="button" className="button ghost small" onClick={() => { setTarget(row); setReason(""); action.clear(); }}>
                      برگشت انتقال
                    </button>
                  ) : null}
                </span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {target ? (
        <ConfirmDialog
          title="برگشت انتقال"
          summary={<>مبلغ <Money rial={target.amount_rial} /> از کیف پول نقدی گیرنده به فرستنده برمی‌گردد؛ فقط اگر گیرنده هنوز همین مبلغ را داشته باشد. موجودی منفی یا بدهی ایجاد نمی‌شود.</>}
          confirmLabel="برگشت"
          danger
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setTarget(null); action.clear(); }}
        >
          <Field label="دلیل (لازم)">
            <textarea rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
          </Field>
        </ConfirmDialog>
      ) : null}
    </LoadGate>
  );
}

export default function WalletActivity() {
  const [view, setView] = usePersistedState<{ tab: View }>("wallet-activity", { tab: "topups" });
  const help = routeFor("/wallet-activity")?.help;
  return (
    <>
      <div className="section-head">
        <h1>شارژ و انتقال کیف پول {help ? <HelpTip title={help.title} text={help.text} /> : null}</h1>
      </div>
      <Tabs tabs={[["topups", "درخواست‌های شارژ"], ["transfers", "انتقال‌ها"]] as const} value={view.tab} onChange={(tab) => setView({ tab })} />
      {view.tab === "topups" ? <Topups /> : <Transfers />}
    </>
  );
}
