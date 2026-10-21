"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { useCan } from "../../components/finance";
import { Panel } from "../../components/layers";
import { useDirtyGuard } from "../../components/studio";
import { useAction, useLoad } from "../../components/hooks";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice, StateCard } from "../../components/ui";
import { cardNumber, DESTINATION_KIND, PARSER_KEYS, PARSER_MODE, SMS_READINESS } from "../../lib/finance";
import { dateTime, label } from "../../lib/format";
import { nonNegativeInt } from "../../lib/money";

interface Destination {
  id: string;
  kind: string;
  is_active: boolean;
  payment_eligible: boolean;
  priority: number;
  created_at: string;
  recipient_name: string | null;
  number_masked: string | null;
  // Read-only check of destinations saved before kind-aware validation (A2).
  format_valid?: boolean | null;
  // #42: SMS readiness from configuration only (mapping, device, parser, sender), never telemetry.
  sms_ready: boolean;
  sms_reasons: string[];
  sms_mappings: number;
}
interface BankRow {
  id: string;
  key: string;
  name: string;
  icon_asset_id: string | null;
  is_active: boolean;
  parser: { parser_key: string; mode: string; suspended: boolean } | null;
  destinations: Destination[];
}

function BankForm({ bank, onDone, onCancel }: { bank?: BankRow; onDone: () => void; onCancel: () => void }) {
  const action = useAction();
  const [key, setKey] = useState(bank?.key ?? "");
  const [name, setName] = useState(bank?.name ?? "");
  const [active, setActive] = useState(bank?.is_active ?? true);
  useDirtyGuard({ key, name, active });
  const keyOk = /^[a-z0-9_-]{1,64}$/.test(key);
  const submit = async () => {
    if (!keyOk || !name.trim()) return;
    const result = await action.run("POST", bank ? `/api/admin/payments/banks/${bank.id}` : "/api/admin/payments/banks", {
      key, name: name.trim(), is_active: active, icon_asset_id: bank?.icon_asset_id ?? null,
    });
    if (result.ok) onDone();
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <h2>{bank ? `ویرایش ${bank.name}` : "افزودن بانک"}</h2>
      <div className="field-grid">
        <Field label="نام نمایشی بانک"><input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="شناسهٔ لاتین" help={{ title: "شناسهٔ بانک", text: "شناسهٔ ثابت داخلی با حروف کوچک انگلیسی، عدد، - یا _ ؛ مثلاً mellat." }}>
          <input dir="ltr" value={key} maxLength={64} disabled={Boolean(bank)} onChange={(e) => setKey(e.target.value.trim())} />
        </Field>
      </div>
      <label className="check"><input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} /> فعال</label>
      <p className="muted">نماد بانک از این صفحه قابل بارگذاری نیست؛ نماد ثبت‌شدهٔ قبلی حفظ می‌شود.</p>
      {action.error ? <Notice>{action.error}</Notice> : null}
      <div className="row">
        <button type="submit" className="button small" disabled={action.busy || !keyOk || !name.trim()}>ذخیره</button>
        <button type="button" className="button ghost small" onClick={onCancel}>انصراف</button>
      </div>
    </form>
  );
}

function DestinationForm({ bank, onDone, onCancel }: { bank: BankRow; onDone: () => void; onCancel: () => void }) {
  const action = useAction();
  const [recipient, setRecipient] = useState("");
  const [number, setNumber] = useState("");
  const [priority, setPriority] = useState("0");
  const [confirm, setConfirm] = useState(false);
  useDirtyGuard({ recipient, number, priority });
  const [clean, numberProblem] = cardNumber(number);
  const numberOk = numberProblem === null;
  const order = nonNegativeInt(priority, 10_000);
  const valid = numberOk && Boolean(recipient.trim()) && order !== null;
  const submit = async () => {
    if (!valid) return;
    const result = await action.run("POST", "/api/admin/payments/destinations", {
      bank_id: bank.id, kind: "card", recipient_name: recipient.trim(), number: clean, priority: order,
    });
    if (result.ok) {
      setNumber("");
      setConfirm(false);
      onDone();
    }
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); if (valid) setConfirm(true); }}>
      <h2>مقصد واریز جدید برای {bank.name}</h2>
      <div className="field-grid">
        <Field label="نام صاحب حساب"><input value={recipient} maxLength={200} onChange={(e) => setRecipient(e.target.value)} /></Field>
        <Field
          label="شماره کارت بانکی"
          help={{
            title: "شماره کارت بانکی",
            text: "۱۶ رقم کارت بانکی. پس از ذخیره فقط چهار رقم آخر نمایش داده می‌شود.",
            warning: "شماره قابل ویرایش نیست؛ برای تغییر، مقصد جدید بسازید و مقصد قبلی را غیرفعال کنید.",
          }}
        >
          <input dir="ltr" inputMode="numeric" autoComplete="off" value={number} maxLength={40} onChange={(e) => setNumber(e.target.value)} />
        </Field>
        <Field label="اولویت" help={{ title: "اولویت", text: "عدد کمتر زودتر برای پرداخت انتخاب می‌شود." }}>
          <input dir="ltr" inputMode="numeric" value={priority} onChange={(e) => setPriority(e.target.value)} />
        </Field>
      </div>
      {number && numberProblem ? <Notice tone="warn">{numberProblem}</Notice> : null}
      <div className="row">
        <button type="submit" className="button small" disabled={!valid || action.busy}>ثبت مقصد</button>
        <button type="button" className="button ghost small" onClick={onCancel}>انصراف</button>
      </div>
      {confirm ? (
        <ConfirmDialog
          title="ثبت مقصد واریز"
          summary={`کارت به نام «${recipient.trim()}» با پایان ${clean.slice(-4)} برای ${bank.name} ثبت و برای پرداخت فعال می‌شود.`}
          confirmLabel="ثبت"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirm(false); action.clear(); }}
        />
      ) : null}
    </form>
  );
}

interface StateDraft { active: boolean; eligible: boolean; priority: string }

function DestinationState({ destination, onDone, onStale }: { destination: Destination; onDone: () => void; onStale: () => void }) {
  const action = useAction();
  // What this screen showed when the dialog opened; a different stored state is refused (409).
  const [seen, setSeen] = useState<Destination | null>(null);
  const [draft, setDraft] = useState<StateDraft | null>(null);
  const order = draft ? nonNegativeInt(draft.priority, 10_000) : null;
  const restore = !destination.is_active;
  const unchanged = Boolean(seen && draft && order !== null && draft.active === seen.is_active && draft.eligible === seen.payment_eligible && order === seen.priority);
  const open = () => {
    action.clear();
    setSeen(destination);
    // Restoring proposes "active" only; payment eligibility and priority stay explicit choices.
    setDraft({ active: restore ? true : destination.is_active, eligible: destination.payment_eligible, priority: String(destination.priority) });
  };
  const close = () => { setDraft(null); setSeen(null); action.clear(); };
  const submit = async () => {
    if (!draft || !seen || order === null || unchanged) return;
    const result = await action.run("POST", `/api/admin/payments/destinations/${destination.id}/state`, {
      is_active: draft.active, payment_eligible: draft.eligible, priority: order,
      expected_is_active: seen.is_active, expected_payment_eligible: seen.payment_eligible, expected_priority: seen.priority,
    });
    if (result.ok) {
      close();
      onDone();
    } else if (result.reason === "conflict") onStale();
  };
  const outcome = draft
    ? !draft.active
      ? "پس از ذخیره کارت بایگانی می‌ماند و برای هیچ پرداخت جدیدی انتخاب نمی‌شود."
      : draft.eligible
        ? `پس از ذخیره کارت فعال است و با اولویت ${order === null ? "—" : order.toLocaleString("fa-IR")} برای پرداخت‌های جدید قابل انتخاب است.`
        : "پس از ذخیره کارت فعال است ولی برای پرداخت جدید انتخاب نمی‌شود."
    : "";
  return (
    <>
      <button type="button" className={`button ${restore ? "" : "ghost "}small`} onClick={open}>
        {restore ? "بازیابی کارت برای پرداخت‌های جدید" : "تغییر وضعیت"}
      </button>
      {draft && seen ? (
        <ConfirmDialog
          title={restore ? `بازیابی کارت ${destination.number_masked ?? ""}` : `وضعیت کارت ${destination.number_masked ?? ""}`}
          summary={`فقط پرداخت‌های جدید اثر می‌گیرند؛ پرداخت‌های در جریان، پیامک‌ها و سوابق همان کارت قبلی را نگه می‌دارند و اتصال‌های پیامک تغییر نمی‌کنند. ${outcome}`}
          confirmLabel={restore ? "بازیابی" : "ذخیره"}
          danger={!draft.active || !draft.eligible}
          busy={action.busy || unchanged || order === null}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={close}
        >
          <label className="check"><input type="checkbox" checked={draft.active} onChange={(e) => setDraft({ ...draft, active: e.target.checked })} /> کارت فعال باشد (غیرفعال = بایگانی)</label>
          <label className="check"><input type="checkbox" checked={draft.eligible} onChange={(e) => setDraft({ ...draft, eligible: e.target.checked })} /> قابل انتخاب برای پرداخت جدید</label>
          <Field label="اولویت (عدد کمتر زودتر)"><input dir="ltr" inputMode="numeric" value={draft.priority} onChange={(e) => setDraft({ ...draft, priority: e.target.value })} /></Field>
          {order === null ? <Notice tone="warn">اولویت باید عدد صفر یا مثبت باشد.</Notice> : null}
          {unchanged ? <Notice tone="warn">تغییری انتخاب نشده است.</Notice> : null}
          {draft.active && draft.eligible && !destination.sms_ready && destination.kind === "card" ? (
            <Notice tone="warn">این کارت مسیر پیامک کامل ندارد؛ فقط وقتی کارت آمادهٔ پیامکی مبلغ آزاد نداشته باشد انتخاب می‌شود و مشتری پیام «این پرداخت نیازمند بررسی دستی است» را می‌بیند.</Notice>
          ) : null}
        </ConfirmDialog>
      ) : null}
    </>
  );
}

export default function Banks() {
  const can = useCan();
  const { status, data, reload } = useLoad<BankRow[]>("/api/admin/payments/banks");
  // Links from «پیامک بانکی» open the exact card: /banks#destination-<id>.
  useEffect(() => {
    if (!data || typeof window === "undefined" || !window.location.hash.startsWith("#destination-")) return;
    document.getElementById(window.location.hash.slice(1))?.scrollIntoView({ block: "center" });
  }, [data]);
  const [editing, setEditing] = useState<BankRow | "new" | null>(null);
  const [adding, setAdding] = useState<BankRow | null>(null);
  const done = () => {
    setEditing(null);
    setAdding(null);
    reload();
  };
  return (
    <>
      <div className="section-head">
        <h1>
          بانک‌ها و کارت‌ها{" "}
          <HelpTip
            title="بانک‌ها و مقصدهای واریز"
            text="بانک‌ها و کارت‌های مقصد واریز. پرداخت‌های جدید فقط به کارت بانکی است؛ شمارهٔ کامل فقط در فضای ذخیرهٔ خصوصی نگهداری می‌شود. ترتیب انتخاب کارت برای پرداخت جدید: اول کارت‌های «آمادهٔ تأیید پیامکی» به ترتیب اولویت، سپس فقط اگر هیچ‌کدام مبلغ آزاد نداشت کارت بدون مسیر پیامک؛ در این حالت مشتری پیام «این پرداخت نیازمند بررسی دستی است» را می‌بیند. وضعیت اتصال گوشی (Ping، باتری) در این ترتیب اثری ندارد."
          />
        </h1>
        {editing === null ? <button type="button" className="button small" onClick={() => setEditing("new")}>افزودن بانک</button> : null}
      </div>
      {editing ? (
        <Panel onClose={() => setEditing(null)}>
          <BankForm key={editing === "new" ? "new" : editing.id} bank={editing === "new" ? undefined : editing} onDone={done} onCancel={() => setEditing(null)} />
        </Panel>
      ) : null}
      {adding ? (
        <Panel onClose={() => setAdding(null)}>
          <DestinationForm key={adding.id} bank={adding} onDone={done} onCancel={() => setAdding(null)} />
        </Panel>
      ) : null}
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.length === 0 ? (
          <StateCard title="بانکی ثبت نشده" text="برای دریافت پرداخت کارت‌به‌کارت، ابتدا بانک و مقصد واریز را اضافه کنید." />
        ) : (
          <div className="stack">
            {data?.map((bank) => (
              <section key={bank.id} className="card stack">
                <div className="section-head">
                  <h2>{bank.name} <span className="muted" dir="ltr">{bank.key}</span></h2>
                  <span className="row">
                    {bank.is_active ? <Badge tone="good">فعال</Badge> : <Badge>غیرفعال</Badge>}
                    {bank.parser ? (
                      <Badge tone={bank.parser.suspended ? "bad" : bank.parser.mode === "AUTO" ? "good" : "neutral"}>
                        {label(PARSER_KEYS, bank.parser.parser_key)} · {bank.parser.suspended ? "معلق" : label(PARSER_MODE, bank.parser.mode)}
                      </Badge>
                    ) : (
                      <Badge>بدون تحلیل‌گر پیامک</Badge>
                    )}
                  </span>
                </div>
                {bank.destinations.length === 0 ? <p className="muted">مقصد واریزی ندارد.</p> : null}
                <ul className="list-plain">
                  {bank.destinations.map((destination) => (
                    <li key={destination.id} id={`destination-${destination.id}`} className="row destination-row">
                      <strong>{label(DESTINATION_KIND, destination.kind)} <span dir="ltr">{destination.number_masked ?? "—"}</span></strong>
                      {destination.format_valid === false ? <Badge tone="warn">قالب شماره با نوع آن نمی‌خواند — بررسی کنید</Badge> : null}
                      {destination.kind !== "card" ? <Badge tone="warn">فقط برای سوابق؛ در پرداخت‌های جدید انتخاب نمی‌شود</Badge> : null}
                      <span>{destination.recipient_name ?? "—"}</span>
                      <Badge tone={destination.is_active && destination.payment_eligible ? "good" : "neutral"}>
                        {!destination.is_active ? "بایگانی" : destination.payment_eligible ? "فعال برای پرداخت" : "غیرفعال برای پرداخت جدید"}
                      </Badge>
                      <span className="muted">اولویت {destination.priority.toLocaleString("fa-IR")} · {dateTime(destination.created_at)}</span>
                      {destination.kind === "card" ? (
                        <Badge tone={destination.sms_ready ? "good" : "warn"}>
                          {destination.sms_ready ? "آمادهٔ تأیید پیامکی" : "بدون مسیر پیامک — بررسی دستی"}
                        </Badge>
                      ) : null}
                      {destination.kind === "card" && !destination.sms_ready ? (
                        <span className="muted">{destination.sms_reasons.map((reason) => label(SMS_READINESS, reason)).join("، ")}</span>
                      ) : null}
                      <DestinationState destination={destination} onDone={reload} onStale={reload} />
                    </li>
                  ))}
                </ul>
                <div className="row">
                  <button type="button" className="button ghost small" onClick={() => setAdding(bank)}>افزودن مقصد واریز</button>
                  <button type="button" className="button ghost small" onClick={() => setEditing(bank)}>ویرایش بانک</button>
                  {can("sms.read") ? <Link className="button ghost small" href="/sms">تحلیل‌گر و پیامک</Link> : null}
                </div>
              </section>
            ))}
          </div>
        )}
      </LoadGate>
    </>
  );
}
