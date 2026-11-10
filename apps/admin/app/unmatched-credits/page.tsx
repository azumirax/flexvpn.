"use client";

import { useState } from "react";

import { Money, useCan } from "../../components/finance";
import { useAction, useLoad, usePersistedState } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice, Pager, StateCard } from "../../components/ui";
import { MATCH_CLASS, REVIEW_REASONS, pageQuery } from "../../lib/finance";
import { dateTime, label, telegramLabel } from "../../lib/format";
import { formatTomanExact, normalizeDigits, positiveInt } from "../../lib/money";

interface Credit {
  event_id: string;
  bank_name: string | null;
  destination_id: string | null;
  number_masked: string | null;
  amount_rial: number | null;
  bank_at: string | null;
  received_at: string;
  device_received_at: string | null;
  device_label: string;
  sim_number: number | null;
  outcome: string;
  reasons: string[];
  match_class: string;
  consumed: boolean;
  reconcilable: boolean;
  reconciliation: { user_id: string; amount_rial: number; created_at: string } | null;
  reviewed: boolean;
  notes: { reviewed: boolean; note: string; created_at: string }[];
}
interface Mapping { destination_id: string; bank_name: string; number_masked: string | null }
interface Customer { user_id: string; telegram_id: number; username: string | null }

const STATUS: Record<string, string> = {
  all: "همه", open: "بررسی‌نشده", reviewed: "بررسی‌شده", reconciled: "واریز به کیف پول", settled: "تسویهٔ پرداخت",
};

function dayStart(value: string): string | null {
  if (!value) return null;
  const at = new Date(`${value}T00:00:00`);
  return Number.isNaN(at.getTime()) ? null : at.toISOString();
}

function nextDay(value: string): string | null {
  const start = dayStart(value);
  return start ? new Date(new Date(start).getTime() + 86_400_000).toISOString() : null;
}

function NoteDialog({ credit, onDone, onCancel }: { credit: Credit; onDone: () => void; onCancel: () => void }) {
  const action = useAction();
  const [note, setNote] = useState("");
  const [reviewed, setReviewed] = useState(true);
  const submit = async () => {
    const result = await action.run("POST", `/api/admin/payments/unmatched-credits/${credit.event_id}/notes`, { note: note.trim(), reviewed });
    if (result.ok) onDone();
  };
  return (
    <ConfirmDialog
      title="یادداشت برای این واریز"
      summary={<>یادداشت‌ها پاک یا ویرایش نمی‌شوند و در تاریخچه می‌مانند. <Money rial={credit.amount_rial} /></>}
      confirmLabel="ثبت یادداشت"
      busy={action.busy}
      disabled={note.trim().length < 3}
      error={action.error}
      onConfirm={() => void submit()}
      onCancel={onCancel}
    >
      <Field label="یادداشت (دست‌کم 3 نویسه)">
        <textarea value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} />
      </Field>
      <label className="row">
        <input type="checkbox" checked={reviewed} onChange={(e) => setReviewed(e.target.checked)} />
        این واریز بررسی شد (مثلاً واریز شخصی یا نامرتبط)
      </label>
    </ConfirmDialog>
  );
}

function ReconcileDialog({ credit, onDone, onCancel }: { credit: Credit; onDone: () => void; onCancel: () => void }) {
  const { api } = useAdmin();
  const action = useAction();
  const [telegram, setTelegram] = useState("");
  const [customer, setCustomer] = useState<Customer | null>(null);
  const [lookup, setLookup] = useState<string | null>(null);
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const [verified, setVerified] = useState(false);
  const rial = positiveInt(normalizeDigits(amount), Number.MAX_SAFE_INTEGER);
  const find = async () => {
    setLookup(null);
    setCustomer(null);
    const id = positiveInt(normalizeDigits(telegram), Number.MAX_SAFE_INTEGER);
    if (!id) return setLookup("شناسهٔ عددی تلگرام را وارد کنید.");
    const result = await api<Customer>(`/api/admin/payments/unmatched-credits/customer?telegram_id=${id}`);
    if (result.ok) setCustomer(result.data);
    else setLookup(result.reason === "not_found" ? "مشتری فعالی با این شناسه پیدا نشد." : "جست‌وجو انجام نشد.");
  };
  const ready = Boolean(customer && rial && rial === credit.amount_rial && reason.trim().length >= 10 && verified);
  const submit = async () => {
    if (!customer || !rial) return;
    const result = await action.run("POST", `/api/admin/payments/unmatched-credits/${credit.event_id}/reconcile`, {
      user_id: customer.user_id, amount_rial: rial, bank_verified: verified, reason: reason.trim(),
    });
    if (result.ok || result.reason === "conflict") onDone();
  };
  return (
    <ConfirmDialog
      title="واریز به کیف پول نقدی مشتری"
      summary={
        <>
          این واریز <strong><Money rial={credit.amount_rial} /></strong> ({credit.amount_rial?.toLocaleString("fa-IR-u-nu-latn")} ریال) به کارت{" "}
          <span dir="ltr">{credit.number_masked ?? "—"}</span> فقط یک‌بار و فقط به کیف پول <strong>نقدی</strong> یک مشتری واریز می‌شود؛ هیچ سفارشی تسویه نمی‌شود و این پیامک دیگر برای هیچ پرداختی قابل استفاده نیست.
        </>
      }
      confirmLabel="واریز به کیف پول نقدی"
      danger
      busy={action.busy}
      disabled={!ready}
      error={action.error}
      onConfirm={() => void submit()}
      onCancel={onCancel}
    >
      <Field label="شناسهٔ عددی تلگرام مشتری">
        <span className="row">
          <input dir="ltr" inputMode="numeric" value={telegram} onChange={(e) => { setTelegram(e.target.value); setCustomer(null); }} />
          <button type="button" className="btn ghost sm" onClick={() => void find()}>یافتن</button>
        </span>
      </Field>
      {lookup ? <Notice>{lookup}</Notice> : null}
      {customer ? <Notice tone="good">مشتری: {telegramLabel(customer.username, customer.telegram_id)} — پیش از ادامه مطمئن شوید همین شخص واریز کرده است.</Notice> : null}
      <Field label="مبلغ دقیق واریز به ریال، همان‌طور که در صورت‌حساب بانک دیده‌اید" hint={rial && rial !== credit.amount_rial ? "با مبلغ پیامک بانک برابر نیست." : rial ? formatTomanExact(rial) : undefined}>
        <input dir="ltr" inputMode="numeric" value={amount} onChange={(e) => setAmount(e.target.value)} />
      </Field>
      <Field label="دلیل و شرح بررسی بانک (دست‌کم 10 نویسه)">
        <textarea value={reason} maxLength={2000} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <label className="row">
        <input type="checkbox" checked={verified} onChange={(e) => setVerified(e.target.checked)} />
        این واریز را مستقیم در حساب بانکی دیدم و مطمئنم متعلق به همین مشتری است.
      </label>
    </ConfirmDialog>
  );
}

export default function UnmatchedCredits() {
  const can = useCan();
  const [view, setView] = usePersistedState("unmatched-credits", {
    status: "open", from: "", to: "", destination: "", amount: "", page: 1,
  });
  const [noting, setNoting] = useState<Credit | null>(null);
  const [crediting, setCrediting] = useState<Credit | null>(null);
  const mappings = useLoad<Mapping[]>("/api/admin/payments/mappings");
  const destinations = new Map((mappings.data ?? []).map((m) => [m.destination_id, `${m.bank_name} ${m.number_masked ?? ""}`]));
  const amount = positiveInt(normalizeDigits(view.amount), Number.MAX_SAFE_INTEGER);
  const { status, data, reload } = useLoad<{ items: Credit[]; page: number; page_size: number; total: number }>(
    `/api/admin/payments/unmatched-credits?${pageQuery(view.page, {
      status: view.status,
      date_from: dayStart(view.from),
      date_to: nextDay(view.to),
      destination_id: view.destination || null,
      amount_toman: amount ? String(amount) : null,
    })}`,
  );
  const done = () => {
    setNoting(null);
    setCrediting(null);
    reload();
  };
  return (
    <div className="stack">
      <section className="card stack">
        <h1>
          واریزهای بدون سفارش همخوان{" "}
          <HelpTip title="این فهرست چیست؟" text="واریزهای واقعی بانکی که هیچ سفارشی با همان مبلغ دقیق روی همان کارت در زمان واریز نداشته‌اند. به هیچ سفارشی وصل نمی‌شوند و هیچ کیف پولی خودکار شارژ نمی‌شود. پیامک‌ها حذف نمی‌شوند." />
        </h1>
        <div className="field-grid">
          <Field label="وضعیت">
            <select value={view.status} onChange={(e) => setView({ ...view, status: e.target.value, page: 1 })}>
              {Object.entries(STATUS).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
            </select>
          </Field>
          <Field label="از تاریخ">
            <input type="date" value={view.from} onChange={(e) => setView({ ...view, from: e.target.value, page: 1 })} />
          </Field>
          <Field label="تا تاریخ">
            <input type="date" value={view.to} onChange={(e) => setView({ ...view, to: e.target.value, page: 1 })} />
          </Field>
          <Field label="کارت مقصد">
            <select value={view.destination} onChange={(e) => setView({ ...view, destination: e.target.value, page: 1 })}>
              <option value="">همه</option>
              {[...destinations].map(([id, text]) => <option key={id} value={id}>{text}</option>)}
            </select>
          </Field>
          <Field label="مبلغ (تومان)">
            <input dir="ltr" inputMode="numeric" value={view.amount} onChange={(e) => setView({ ...view, amount: e.target.value, page: 1 })} />
          </Field>
        </div>
      </section>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.items.length === 0 ? (
          <StateCard title="واریزی در این فهرست نیست" text="واریزهایی که سفارش هم‌مبلغ داشته‌اند در «بررسی پرداخت‌ها» هستند." />
        ) : data ? (
          <section className="card list">
            <ul>
              {data.items.map((credit) => (
                <li key={credit.event_id} className="stack">
                  <div className="row">
                    <strong><Money rial={credit.amount_rial} /></strong>
                    <span className="muted">{credit.amount_rial?.toLocaleString("fa-IR-u-nu-latn")} ریال</span>
                    <Badge tone={credit.consumed ? "neutral" : credit.reviewed ? "good" : "warn"}>
                      {credit.reconciliation ? "واریز شد به کیف پول" : credit.consumed ? "استفاده‌شده" : credit.reviewed ? "بررسی‌شده" : "بررسی‌نشده"}
                    </Badge>
                    <Badge>{label(MATCH_CLASS, credit.match_class)}</Badge>
                  </div>
                  <dl className="facts">
                    <dt>بانک و کارت</dt><dd>{credit.bank_name ?? "—"} <span dir="ltr">{credit.number_masked ?? "حساب نگاشت‌نشده"}</span></dd>
                    <dt>زمان واریز در پیامک بانک</dt><dd>{credit.bank_at ? `${dateTime(credit.bank_at)} (دقت دقیقه)` : "در پیامک نیست"}</dd>
                    <dt>رسیدن به سرور</dt><dd>{dateTime(credit.received_at)}</dd>
                    <dt>گوشی / سیم</dt><dd>{credit.device_label} · سیم {credit.sim_number?.toLocaleString("fa-IR-u-nu-latn") ?? "—"}</dd>
                    <dt>علت</dt><dd>{credit.reasons.map((r) => label(REVIEW_REASONS, r)).join("، ") || "—"}</dd>
                    {credit.reconciliation ? (<><dt>واریز به کیف پول</dt><dd>{dateTime(credit.reconciliation.created_at)}</dd></>) : null}
                  </dl>
                  {credit.notes.length ? (
                    <ul className="list-plain">
                      {credit.notes.map((n) => <li key={n.created_at} className="muted">{dateTime(n.created_at)}: {n.note}{n.reviewed ? " (بررسی شد)" : ""}</li>)}
                    </ul>
                  ) : null}
                  <div className="row">
                    {can("payment_review.reject") ? (
                      <button type="button" className="btn ghost sm" onClick={() => setNoting(credit)}>یادداشت / بررسی شد</button>
                    ) : null}
                    {can("payment_review.cash_credit") && credit.reconcilable && credit.amount_rial ? (
                      <button type="button" className="btn sm" onClick={() => setCrediting(credit)}>واریز به کیف پول نقدی مشتری</button>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
            <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={(page) => setView({ ...view, page })} />
          </section>
        ) : null}
      </LoadGate>
      {noting ? <NoteDialog credit={noting} onDone={done} onCancel={() => setNoting(null)} /> : null}
      {crediting ? <ReconcileDialog credit={crediting} onDone={done} onCancel={() => setCrediting(null)} /> : null}
    </div>
  );
}
