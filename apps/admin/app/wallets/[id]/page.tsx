"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { EmptyLine, Ledger, Masthead, Pill, Region, Row } from "../../../components/console";
import { CustomerName, Money, useCan, type CustomerRef } from "../../../components/finance";
import { Icon } from "../../../components/icons";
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
  events: WalletEvent[];
}
interface WalletEvent {
  id: string;
  action: string;
  reason: string;
  details: Record<string, unknown>;
  created_at: string;
  // G5: set on a manual grant that was reversed; the reversal is its own event.
  reversed_by_event_id?: string | null;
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
  // Owner decision (spec §6.6): a grant runs at once; only zeroing a balance asks to confirm.
  const open = () => {
    const built = buildWalletAdjustment(userId, form);
    if (!built.ok) return setProblem(built.error);
    setProblem(null);
    if (grant) void submit();
    else setConfirm(true);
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
    <section className="formcard">
      <h2>تغییر موجودی <HelpTip title="تغییر مجاز موجودی" text="فقط شارژ کیف پول، دادن اعتبار هدیه یا صفر کردن ممکن است؛ بازنویسی مستقیم موجودی وجود ندارد. ساخت سرویس دستی هیچ کسری از کیف پول ندارد." /></h2>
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
      <Field label={grant ? "دلیل (اختیاری)" : "دلیل (لازم)"}><input value={form.reason} maxLength={1000} onChange={(e) => setForm({ ...form, reason: e.target.value })} /></Field>
      {grant && action.error ? <Notice>{action.error}</Notice> : null}
      {problem ? <Notice>{problem}</Notice> : null}
      <div className="form-actions">
        <button type="button" className={`btn sm${grant ? "" : " danger"}`} disabled={action.busy} onClick={open}>{WALLET_ACTIONS[form.action]}</button>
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

// G5 (spec §6.3): reverse one mistaken manual cash or promotional grant exactly and completely,
// as a new balanced entry. The backend refuses an ineligible or repeated reversal with a 409
// (already_reversed, grant_expired, grant_used, insufficient_balance, adjustment_unavailable).
const REVERSIBLE: Record<string, { permission: string; source: string }> = {
  cash_grant: { permission: "wallet_admin.adjust", source: "موجودی نقدی" },
  promotional_grant: { permission: "promotional.grant", source: "اعتبار هدیه" },
};

function ReverseGrant({ event, amount, onDone }: { event: WalletEvent; amount: number | undefined; onDone: () => void }) {
  const action = useAction();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  // After a refusal (409) the message stays in the dialog; the history reloads when it closes.
  const [refused, setRefused] = useState(false);
  const kind = REVERSIBLE[event.action];
  const submit = async () => {
    if (!reason.trim()) return;
    const result = await action.run("POST", `/api/admin/customer-controls/wallet-adjustments/${event.id}/reverse`, { reason: reason.trim() });
    if (result.ok) {
      setOpen(false);
      setReason("");
      onDone();
    } else if (result.reason === "conflict") setRefused(true);
  };
  return (
    <>
      <button type="button" className="btn risk sm" onClick={() => { action.clear(); setReason(""); setOpen(true); }}>برگشت این اعتبار</button>
      {open ? (
        <ConfirmDialog
          title="برگشت این اعتبار"
          summary={
            <>
              <p>
                {typeof amount === "number" ? <>مبلغ <Money rial={amount} /> </> : "تمام مبلغ "}
                که در {dateTime(event.created_at)} به {kind.source} اضافه شده بود، به‌طور کامل برگشت می‌خورد.
              </p>
              <p className="muted">یک سند حسابداری جدید ثبت می‌شود و سابقهٔ اعتبار اصلی حذف نمی‌شود. اگر بخشی از این اعتبار خرج یا رزرو شده باشد، برگشت انجام نمی‌شود.</p>
            </>
          }
          confirmLabel="برگشت اعتبار"
          danger
          busy={action.busy}
          disabled={!reason.trim() || refused}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setOpen(false); action.clear(); if (refused) { setRefused(false); onDone(); } }}
        >
          <Field label="دلیل (لازم)"><textarea rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        </ConfirmDialog>
      ) : null}
    </>
  );
}

function BalanceTile({ title, value, slab }: { title: string; value: Balance; slab?: boolean }) {
  return (
    <div className={`balance${slab ? " slab" : ""}`}>
      <span>{title} · قابل استفاده</span>
      <strong><Money rial={value.available_rial} /></strong>
      <span>رزرو برای سفارش باز <Money rial={value.held_rial} /> · مانده در دفتر کل <Money rial={value.posted_rial} /></span>
    </div>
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
  const amountOf = (event: WalletEvent) => (event.details.amount_rial ?? event.details.cash_rial ?? event.details.promotional_rial) as number | undefined;
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data ? (
        <div className="stack">
          <Masthead title={<>کیف پول <CustomerName customer={data.customer} /></>} lede="موجودی نقدی و اعتبار هدیه، تغییر مجاز موجودی و سابقهٔ هر تغییر. افزایش و برگشت اعتبار با سند حسابداری ثبت می‌شود." />
          <div className="balances">
            <BalanceTile title="موجودی نقدی" value={data.cash} slab />
            <BalanceTile title="اعتبار هدیه" value={data.promotional} />
          </div>
          <Adjust wallet={data} userId={id} onDone={refresh} />
          {data.holds.length ? (
            <Region title="مبالغ رزروشده">
              <Ledger label="مبالغ رزروشده">
                {data.holds.map((hold) => (
                  <Row
                    key={`${hold.order_id}-${hold.source}`}
                    href={can("orders.read") ? `/orders/${hold.order_id}` : undefined}
                    lead={<Icon name="clock" size={18} />}
                    title={<Money rial={hold.amount_rial} />}
                    sub={`${hold.source === "cash" ? "نقدی" : "هدیه"} · ${dateTime(hold.created_at)}`}
                    status={can("orders.read") ? <Pill>سفارش</Pill> : null}
                  />
                ))}
              </Ledger>
            </Region>
          ) : null}
          {can("promotional.read") ? (
            <Region title="اعتبارهای هدیه">
              {grants.data?.length === 0 ? <EmptyLine glyph="dot">اعتبار هدیه‌ای ثبت نشده است.</EmptyLine> : null}
              {grants.data?.length ? (
                <Ledger label="اعتبارهای هدیه">
                  {grants.data.map((grant) => (
                    <Row
                      key={grant.id}
                      lead={<Icon name="discount" size={18} />}
                      title={<Money rial={grant.amount_rial} />}
                      sub={`${grant.expires_at ? `انقضا ${dateTime(grant.expires_at)}` : "بدون انقضا"} · ${grant.reason}`}
                      status={<><Pill tone="info">مانده <Money rial={grant.remaining_rial} /></Pill><Badge>{label(GRANT_SOURCE, grant.source)}</Badge></>}
                    />
                  ))}
                </Ledger>
              ) : null}
            </Region>
          ) : null}
          <Region title="سوابق تغییر موجودی">
            {data.events.length === 0 ? <EmptyLine glyph="dot">تغییری ثبت نشده است.</EmptyLine> : null}
            {data.events.length ? (
              <Ledger label="سوابق تغییر موجودی">
                {data.events.map((event) => {
                  const entry = (event.details.journal_entry_id ?? event.details.cash_journal_entry_id) as string | undefined;
                  const amount = amountOf(event);
                  const reversible = REVERSIBLE[event.action];
                  const reversal = event.reversed_by_event_id ? data.events.find((other) => other.id === event.reversed_by_event_id) : undefined;
                  const reverses = event.action === "grant_reversal" ? data.events.find((other) => other.id === event.details.reverses_event_id) : undefined;
                  return (
                    <Row
                      key={event.id}
                      id={`event-${event.id}`}
                      tone={event.reversed_by_event_id ? "quiet" : undefined}
                      lead={<Icon name={event.action === "grant_reversal" ? "refund" : "wallet"} size={18} />}
                      title={<>{label(WALLET_ACTIONS, event.action)}{typeof amount === "number" ? <> · <Money rial={amount} /></> : null}</>}
                      sub={
                        <>
                          {event.reason} · {dateTime(event.created_at)}
                          {reverses ? <> · برگشتِ «{label(WALLET_ACTIONS, reverses.action)}» ثبت‌شده در <a href={`#event-${reverses.id}`}>{dateTime(reverses.created_at)}</a></> : null}
                        </>
                      }
                      status={
                        event.reversed_by_event_id ? (
                          <Pill>برگشت‌خورده{reversal ? <> · <a href={`#event-${reversal.id}`}>{dateTime(reversal.created_at)}</a></> : null}</Pill>
                        ) : null
                      }
                      trail={
                        (entry && can("wallet_admin.read")) || (reversible && !event.reversed_by_event_id && can(reversible.permission)) ? (
                          <>
                            {reversible && !event.reversed_by_event_id && can(reversible.permission) ? <ReverseGrant event={event} amount={amount} onDone={refresh} /> : null}
                            {entry && can("wallet_admin.read") ? <Link className="btn quiet sm" href={`/finance/journal/${entry}`}>سند</Link> : null}
                          </>
                        ) : null
                      }
                    />
                  );
                })}
              </Ledger>
            ) : null}
          </Region>
        </div>
      ) : null}
    </LoadGate>
  );
}
