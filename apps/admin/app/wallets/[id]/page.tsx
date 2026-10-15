"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { BackLink, CustomerName, Money, useCan, type CustomerRef } from "../../../components/finance";
import { useAction, useLoad } from "../../../components/hooks";
import { useUnsavedGuard } from "../../../components/studio";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice } from "../../../components/ui";
import { GRANT_SOURCE, WALLET_ACTIONS, buildWalletAdjustment, type WalletForm } from "../../../lib/finance";
import { dateTime, label } from "../../../lib/format";
import { formatTomanExact, tomanToRials } from "../../../lib/money";

interface Balance { posted_rial: number; held_rial: number; available_rial: number }
interface WalletDetail {
  customer: CustomerRef;
  cash: Balance;
  promotional: Balance;
  holds: { order_id: string; source: string; amount_rial: number; created_at: string }[];
  events: { id: string; action: string; reason: string; details: Record<string, unknown>; created_at: string }[];
}
interface Grant { id: string; amount_rial: number; remaining_rial: number; source: string; reason: string; expires_at: string | null }

const ACTION_PERMISSION: Record<WalletForm["action"], string> = {
  cash_grant: "wallet_admin.adjust", promotional_grant: "promotional.grant", zero_cash: "wallet_admin.adjust",
  zero_promotional: "wallet_admin.adjust", zero_all: "wallet_admin.adjust",
};

function Adjust({ wallet, userId, onDone }: { wallet: WalletDetail; userId: string; onDone: () => void }) {
  const can = useCan();
  const action = useAction();
  const allowed = (Object.keys(ACTION_PERMISSION) as WalletForm["action"][]).filter((key) => can(ACTION_PERMISSION[key]));
  const [form, setForm] = useState<WalletForm>({ action: allowed[0] ?? "cash_grant", amount: "", reason: "", source: "manual", expiresAt: "" });
  const [confirm, setConfirm] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  useUnsavedGuard(Boolean(form.amount.trim() || form.reason.trim() || form.expiresAt));
  if (!allowed.length) return null;
  const grant = form.action.endsWith("grant");
  const amount = tomanToRials(form.amount);
  const summary = (() => {
    switch (form.action) {
      case "cash_grant": return `${amount ? formatTomanExact(amount) : "—"} به موجودی نقدی اضافه می‌شود (با سند حسابداری).`;
      case "promotional_grant": return `${amount ? formatTomanExact(amount) : "—"} اعتبار هدیه ${form.expiresAt ? `تا ${dateTime(new Date(form.expiresAt).toISOString())}` : "بدون انقضا"} اعطا می‌شود.`;
      case "zero_cash": return `موجودی نقدی قابل‌استفاده (${formatTomanExact(wallet.cash.available_rial)}) صفر می‌شود. مبلغ رزروشده برای سفارش‌های باز حفظ می‌شود.`;
      case "zero_promotional": return `اعتبار هدیهٔ قابل‌استفاده (${formatTomanExact(wallet.promotional.available_rial)}) صفر می‌شود. مبلغ رزروشده حفظ می‌شود.`;
      default: return "هر دو موجودی قابل‌استفاده صفر می‌شوند. مبالغ رزروشده و سوابق حسابداری حفظ می‌شوند.";
    }
  })();
  const open = () => {
    const built = buildWalletAdjustment(userId, form);
    if (!built.ok) return setProblem(built.error);
    setProblem(null);
    setConfirm(true);
  };
  const submit = async () => {
    const built = buildWalletAdjustment(userId, form);
    if (!built.ok) return;
    const result = await action.run("POST", "/api/admin/customer-controls/wallet-adjustments", built.payload);
    if (result.ok) {
      setConfirm(false);
      setForm({ ...form, amount: "", reason: "", expiresAt: "" });
      onDone();
    }
  };
  return (
    <section className="card stack">
      <h2>تغییر موجودی <HelpTip title="تغییر مجاز موجودی" text="فقط افزایش اعتبار یا صفرکردن ممکن است؛ بازنویسی مستقیم موجودی وجود ندارد. ساخت سرویس دستی هیچ کسری از کیف پول ندارد." /></h2>
      <div className="field-grid">
        <Field label="نوع عملیات">
          <select value={form.action} onChange={(e) => { setForm({ ...form, action: e.target.value as WalletForm["action"] }); setProblem(null); }}>
            {allowed.map((key) => <option key={key} value={key}>{WALLET_ACTIONS[key]}</option>)}
          </select>
        </Field>
        {grant ? (
          <Field label="مبلغ (تومان)">
            <input dir="ltr" inputMode="numeric" autoComplete="off" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} />
          </Field>
        ) : null}
        {grant ? (
          <Field label="منشأ">
            <select value={form.source} onChange={(e) => setForm({ ...form, source: e.target.value as WalletForm["source"] })}>
              {Object.entries(GRANT_SOURCE).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
            </select>
          </Field>
        ) : null}
        {form.action === "promotional_grant" ? (
          <Field label="انقضا (اختیاری)" help={{ title: "انقضای اعتبار هدیه", text: "پس از این زمان مانده‌ی اعتبار قابل استفاده نیست؛ سابقه حذف نمی‌شود." }}>
            <input type="datetime-local" value={form.expiresAt} onChange={(e) => setForm({ ...form, expiresAt: e.target.value })} />
          </Field>
        ) : null}
      </div>
      <Field label="دلیل (لازم)"><input value={form.reason} maxLength={1000} onChange={(e) => setForm({ ...form, reason: e.target.value })} /></Field>
      {problem ? <Notice>{problem}</Notice> : null}
      <div className="row">
        <button type="button" className={`button small${grant ? "" : " danger"}`} disabled={action.busy} onClick={open}>{WALLET_ACTIONS[form.action]}</button>
      </div>
      {confirm ? (
        <ConfirmDialog
          title={WALLET_ACTIONS[form.action]}
          summary={summary}
          confirmLabel="ثبت"
          danger={!grant}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirm(false); action.clear(); }}
        />
      ) : null}
    </section>
  );
}

function BalanceCard({ title, value }: { title: string; value: Balance }) {
  return (
    <section className="card">
      <h2>{title}</h2>
      <dl className="facts">
        <dt>قابل استفاده</dt><dd><strong><Money rial={value.available_rial} /></strong></dd>
        <dt>رزرو برای سفارش باز</dt><dd><Money rial={value.held_rial} /></dd>
        <dt>مانده در دفتر کل</dt><dd><Money rial={value.posted_rial} /></dd>
      </dl>
    </section>
  );
}

export default function WalletPage() {
  const { id } = useParams<{ id: string }>();
  const can = useCan();
  const { status, data, reload } = useLoad<WalletDetail>(`/api/admin/wallets/${id}`);
  const grants = useLoad<Grant[]>(can("promotional.read") ? `/api/admin/customer-controls/promotional-grants/${id}` : null);
  const refresh = () => {
    reload();
    grants.reload();
  };
  return (
    <>
      <BackLink href="/wallets">بازگشت به کیف پول کاربران</BackLink>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data ? (
          <div className="stack">
            <h1>کیف پول <CustomerName customer={data.customer} /></h1>
            <div className="split">
              <BalanceCard title="موجودی نقدی" value={data.cash} />
              <BalanceCard title="اعتبار هدیه" value={data.promotional} />
            </div>
            <Adjust wallet={data} userId={id} onDone={refresh} />
            {data.holds.length ? (
              <section className="card list">
                <h2>مبالغ رزروشده</h2>
                <ul className="list-plain">
                  {data.holds.map((hold) => (
                    <li key={`${hold.order_id}-${hold.source}`} className="row">
                      <Money rial={hold.amount_rial} />
                      <span>{hold.source === "cash" ? "نقدی" : "هدیه"}</span>
                      {can("orders.read") ? <Link href={`/orders/${hold.order_id}`}>سفارش</Link> : null}
                      <span className="muted">{dateTime(hold.created_at)}</span>
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}
            {can("promotional.read") ? (
              <section className="card list">
                <h2>اعتبارهای هدیه</h2>
                {grants.data?.length === 0 ? <p className="muted">اعتبار هدیه‌ای ثبت نشده است.</p> : null}
                <ul className="list-plain">
                  {grants.data?.map((grant) => (
                    <li key={grant.id} className="row">
                      <strong><Money rial={grant.amount_rial} /></strong>
                      <span>مانده: <Money rial={grant.remaining_rial} /></span>
                      <Badge>{label(GRANT_SOURCE, grant.source)}</Badge>
                      <span className="muted">{grant.expires_at ? `انقضا ${dateTime(grant.expires_at)}` : "بدون انقضا"} · {grant.reason}</span>
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}
            <section className="card list">
              <h2>سوابق تغییر موجودی</h2>
              {data.events.length === 0 ? <p className="muted">تغییری ثبت نشده است.</p> : null}
              <ul className="list-plain">
                {data.events.map((event) => {
                  const entry = (event.details.journal_entry_id ?? event.details.cash_journal_entry_id) as string | undefined;
                  const amount = (event.details.amount_rial ?? event.details.cash_rial ?? event.details.promotional_rial) as number | undefined;
                  return (
                    <li key={event.id} className="row">
                      <strong>{label(WALLET_ACTIONS, event.action)}</strong>
                      {typeof amount === "number" ? <Money rial={amount} /> : null}
                      <span className="muted">{event.reason} · {dateTime(event.created_at)}</span>
                      {entry && can("wallet_admin.read") ? <Link href={`/finance/journal/${entry}`}>سند</Link> : null}
                    </li>
                  );
                })}
              </ul>
            </section>
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}
