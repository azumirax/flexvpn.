"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { useCan } from "../../components/finance";
import { Panel } from "../../components/layers";
import { ArchiveFilterSelect, RemoveDialog, RestoreDialog } from "../../components/remove-dialog";
import { useDirtyGuard } from "../../components/studio";
import { useAction, useLoad, usePersistedState } from "../../components/hooks";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice, StateCard } from "../../components/ui";
import { cardNumber, DESTINATION_KIND, PARSER_KEYS, PARSER_MODE, SMS_READINESS } from "../../lib/finance";
import { dateTime, label } from "../../lib/format";
import { nonNegativeInt } from "../../lib/money";
import { archiveQuery, matchesArchiveFilter, reasonProblem, type ArchiveFilter } from "../../lib/removal";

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
  // G1: a replaced card stays visible for history and links to its successor.
  replaced_by?: string | null;
  replaces?: string | null;
  // Issue #78: set on an archived card (shown only through the archive filter).
  archived_at?: string | null;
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
      ? "پس از ذخیره کارت غیرفعال می‌ماند و برای هیچ پرداخت جدیدی انتخاب نمی‌شود."
      : draft.eligible
        ? `پس از ذخیره کارت فعال است و با اولویت ${order === null ? "—" : order.toLocaleString("fa-IR")} برای پرداخت‌های جدید قابل انتخاب است.`
        : "پس از ذخیره کارت فعال است ولی برای پرداخت جدید انتخاب نمی‌شود."
    : "";
  return (
    <>
      <button type="button" className={`button ${restore ? "" : "ghost "}small`} onClick={open}>
        {restore ? "فعال‌سازی کارت برای پرداخت‌های جدید" : "تغییر وضعیت"}
      </button>
      {draft && seen ? (
        <ConfirmDialog
          title={restore ? `فعال‌سازی کارت ${destination.number_masked ?? ""}` : `وضعیت کارت ${destination.number_masked ?? ""}`}
          summary={`فقط پرداخت‌های جدید اثر می‌گیرند؛ پرداخت‌های در جریان، پیامک‌ها و سوابق همان کارت قبلی را نگه می‌دارند و اتصال‌های پیامک تغییر نمی‌کنند. ${outcome}`}
          confirmLabel={restore ? "فعال شود" : "ذخیره"}
          danger={!draft.active || !draft.eligible}
          busy={action.busy || unchanged || order === null}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={close}
        >
          <label className="check"><input type="checkbox" checked={draft.active} onChange={(e) => setDraft({ ...draft, active: e.target.checked })} /> کارت فعال باشد</label>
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

// G1 (Stage 6 item 1): correct the holder name; the stored number is reused, never asked again.
function CorrectName({ destination, onDone }: { destination: Destination; onDone: () => void }) {
  const action = useAction();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState(destination.recipient_name ?? "");
  const [reason, setReason] = useState("");
  const [changed, setChanged] = useState(false);
  const problem = reasonProblem(reason, true);
  const valid = Boolean(name.trim()) && name.trim() !== destination.recipient_name && problem === null;
  const submit = async () => {
    if (!valid || !destination.recipient_name) return;
    const result = await action.run("POST", `/api/admin/payments/destinations/${destination.id}/details`, {
      recipient_name: name.trim(), expected_recipient_name: destination.recipient_name, reason: reason.trim(),
    });
    if (result.ok) {
      setOpen(false);
      onDone();
    } else if (result.reason === "conflict" && result.code === "stale") {
      setChanged(true);
      onDone();
    }
  };
  return (
    <>
      <button type="button" className="button ghost small" disabled={!destination.recipient_name} onClick={() => { action.clear(); setName(destination.recipient_name ?? ""); setReason(""); setChanged(false); setOpen(true); }}>
        اصلاح نام صاحب کارت
      </button>
      {open ? (
        <ConfirmDialog
          title={`اصلاح نام صاحب کارت ${destination.number_masked ?? ""}`}
          summary="فقط نام نمایش‌داده‌شده به مشتری اصلاح می‌شود؛ شمارهٔ کارت، پرداخت‌ها و مسیر پیامک همان می‌ماند و نام قبلی در سوابق نگه داشته می‌شود."
          confirmLabel="ذخیره"
          busy={action.busy || !valid}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => setOpen(false)}
        >
          {changed ? <Notice tone="warn">نام کارت در این فاصله تغییر کرده بود؛ فهرست تازه شد. دوباره بررسی کنید.</Notice> : null}
          <Field label="نام درست صاحب کارت"><input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="دلیل (الزامی)"><textarea rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        </ConfirmDialog>
      ) : null}
    </>
  );
}

// G1 (Stage 6 item 2): a new card for a new number; the old card is retired for good with its
// history, and its SMS routes move only when asked and only after its payments end.
function ReplaceCard({ bank, banks, destination, onDone, onCancel }: { bank: BankRow; banks: BankRow[]; destination: Destination; onDone: () => void; onCancel: () => void }) {
  const can = useCan();
  const action = useAction();
  const [number, setNumber] = useState("");
  const [recipient, setRecipient] = useState(destination.recipient_name ?? "");
  const [bankId, setBankId] = useState(bank.id);
  const [move, setMove] = useState(false);
  const [reason, setReason] = useState("");
  const [confirm, setConfirm] = useState(false);
  useDirtyGuard({ number, recipient, bankId, move, reason });
  const [clean, numberProblem] = cardNumber(number);
  const sameBank = bankId === bank.id;
  const canMove = can("sms.manage") && sameBank;
  const valid = numberProblem === null && Boolean(recipient.trim()) && reasonProblem(reason, true) === null;
  const submit = async () => {
    if (!valid) return;
    const result = await action.run("POST", `/api/admin/payments/destinations/${destination.id}/replace`, {
      number: clean,
      recipient_name: recipient.trim() === destination.recipient_name ? null : recipient.trim(),
      bank_id: sameBank ? null : bankId,
      move_mappings: canMove && move,
      reason: reason.trim(),
    });
    if (result.ok) {
      setNumber("");
      setConfirm(false);
      onDone();
    }
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); if (valid) setConfirm(true); }}>
      <h2>جایگزینی کارت {destination.number_masked ?? ""}</h2>
      <p className="muted">وقتی شمارهٔ کارت عوض شده است. برای اصلاح نام صاحب همین کارت از «اصلاح نام صاحب کارت» استفاده کنید.</p>
      <div className="field-grid">
        <Field label="شمارهٔ کارت جدید" hint={numberProblem === null && clean ? `پایان ${clean.slice(-4)}` : undefined}>
          <input dir="ltr" type="password" inputMode="numeric" autoComplete="off" value={number} maxLength={40} onChange={(e) => setNumber(e.target.value)} />
        </Field>
        <Field label="نام صاحب کارت"><input value={recipient} maxLength={200} onChange={(e) => setRecipient(e.target.value)} /></Field>
        <Field label="بانک">
          <select value={bankId} onChange={(e) => { setBankId(e.target.value); setMove(false); }}>
            {banks.filter((item) => item.is_active || item.id === bank.id).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </Field>
      </div>
      {number && numberProblem ? <Notice tone="warn">{numberProblem}</Notice> : null}
      {can("sms.manage") ? (
        <label className="check">
          <input type="checkbox" checked={canMove && move} disabled={!canMove} onChange={(e) => setMove(e.target.checked)} /> مسیرهای پیامک این کارت به کارت جدید منتقل شوند
          <HelpTip title="انتقال مسیر پیامک" text="فقط وقتی کارت قبلی هیچ پرداخت باز، مهلت پیامک یا بررسی تصمیم‌نگرفته‌ای نداشته باشد ممکن است. در غیر این صورت ابتدا پرداخت جدید روی کارت قبلی را متوقف کنید و بعد از پایان پرداخت‌هایش دوباره تلاش کنید." />
        </label>
      ) : null}
      {!sameBank ? <Notice tone="warn">با تغییر بانک، مسیر پیامک منتقل نمی‌شود؛ کارت جدید اتصال پیامک خودش را لازم دارد.</Notice> : null}
      <Field label="دلیل (الزامی)"><textarea rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      {action.error && !confirm ? <Notice>{action.error}</Notice> : null}
      <div className="row">
        <button type="submit" className="button small" disabled={!valid || action.busy}>ادامه</button>
        <button type="button" className="button ghost small" onClick={onCancel}>انصراف</button>
      </div>
      {confirm ? (
        <ConfirmDialog
          title="جایگزینی کارت"
          summary={`کارت جدید با پایان ${clean.slice(-4)} جایگزین کارت ${destination.number_masked ?? ""} می‌شود. کارت قبلی برای همیشه بازنشسته می‌شود (غیرفعال و غیرقابل پرداخت) و پرداخت‌های در جریانش همچنان روی همان کارت تطبیق می‌شوند. ${canMove && move ? "مسیرهای پیامک فعال آن به کارت جدید منتقل می‌شوند." : "مسیرهای پیامک منتقل نمی‌شوند؛ کارت جدید اتصال پیامک خودش را لازم دارد."}`}
          confirmLabel="جایگزین شود"
          danger
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirm(false); action.clear(); }}
        />
      ) : null}
    </form>
  );
}

export default function Banks() {
  const can = useCan();
  const [filter, setFilter] = usePersistedState<ArchiveFilter>("banks-archive", "current");
  const { status, data, reload } = useLoad<BankRow[]>(`/api/admin/payments/banks${archiveQuery(filter)}`);
  const [replacing, setReplacing] = useState<{ bank: BankRow; destination: Destination } | null>(null);
  const [removing, setRemoving] = useState<Destination | null>(null);
  const [restoring, setRestoring] = useState<Destination | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const masked = (id: string | null | undefined) => data?.flatMap((bank) => bank.destinations).find((d) => d.id === id)?.number_masked ?? "کارت دیگر";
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
    setReplacing(null);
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
      {replacing && data ? (
        <Panel onClose={() => setReplacing(null)}>
          <ReplaceCard key={replacing.destination.id} bank={replacing.bank} banks={data} destination={replacing.destination} onDone={done} onCancel={() => setReplacing(null)} />
        </Panel>
      ) : null}
      {removing ? (
        <RemoveDialog
          title={`حذف کارت ${removing.number_masked ?? ""}`}
          subject={`کارت ${removing.number_masked ?? ""} به نام «${removing.recipient_name ?? "—"}»`}
          planPath={`/api/admin/payments/destinations/${removing.id}/removal`}
          removePath={`/api/admin/payments/destinations/${removing.id}/remove`}
          onDone={(outcome) => { setRemoving(null); setNotice(outcome === "deleted" ? "کارت حذف شد." : "کارت بایگانی شد؛ با فیلتر «بایگانی» دیده می‌شود."); reload(); }}
          onCancel={() => setRemoving(null)}
        />
      ) : null}
      {restoring ? (
        <RestoreDialog
          title={`بازیابی کارت ${restoring.number_masked ?? ""}`}
          summary="کارت به فهرست برمی‌گردد ولی غیرفعال و غیرقابل پرداخت می‌ماند؛ برای پرداخت جدید آن را جداگانه با «فعال‌سازی» روشن کنید. کارت جایگزین‌شده هرگز دوباره فعال نمی‌شود."
          path={`/api/admin/payments/destinations/${restoring.id}/restore`}
          onDone={() => { setRestoring(null); setNotice("کارت از بایگانی برگشت و غیرفعال است."); reload(); }}
          onCancel={() => setRestoring(null)}
        />
      ) : null}
      <div className="card filters">
        <div className="field-grid">
          <ArchiveFilterSelect value={filter} onChange={setFilter} label="کارت‌ها" />
        </div>
      </div>
      {notice ? <Notice tone="good">{notice}</Notice> : null}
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
                  {bank.destinations.filter((d) => matchesArchiveFilter(filter, { archived: Boolean(d.archived_at), active: d.is_active })).map((destination) => (
                    <li key={destination.id} id={`destination-${destination.id}`} className="row destination-row">
                      <strong>{label(DESTINATION_KIND, destination.kind)} <span dir="ltr">{destination.number_masked ?? "—"}</span></strong>
                      {destination.format_valid === false ? <Badge tone="warn">قالب شماره با نوع آن نمی‌خواند — بررسی کنید</Badge> : null}
                      {destination.kind !== "card" ? <Badge tone="warn">فقط برای سوابق؛ در پرداخت‌های جدید انتخاب نمی‌شود</Badge> : null}
                      <span>{destination.recipient_name ?? "—"}</span>
                      <Badge tone={destination.is_active && destination.payment_eligible ? "good" : "neutral"}>
                        {destination.archived_at ? "بایگانی" : destination.replaced_by ? "جایگزین‌شده" : !destination.is_active ? "غیرفعال" : destination.payment_eligible ? "فعال برای پرداخت" : "غیرفعال برای پرداخت جدید"}
                      </Badge>
                      {destination.replaced_by ? <a className="muted" href={`#destination-${destination.replaced_by}`}>جایگزین با {masked(destination.replaced_by)}</a> : null}
                      {destination.replaces ? <span className="muted">جایگزین {masked(destination.replaces)}</span> : null}
                      <span className="muted">اولویت {destination.priority.toLocaleString("fa-IR")} · {dateTime(destination.created_at)}</span>
                      {destination.kind === "card" ? (
                        <Badge tone={destination.sms_ready ? "good" : "warn"}>
                          {destination.sms_ready ? "آمادهٔ تأیید پیامکی" : "بدون مسیر پیامک — بررسی دستی"}
                        </Badge>
                      ) : null}
                      {destination.kind === "card" && !destination.sms_ready ? (
                        <span className="muted">{destination.sms_reasons.map((reason) => label(SMS_READINESS, reason)).join("، ")}</span>
                      ) : null}
                      {destination.archived_at ? (
                        <button type="button" className="button ghost small" onClick={() => setRestoring(destination)}>بازیابی از بایگانی</button>
                      ) : (
                        <>
                          {destination.replaced_by ? null : <DestinationState destination={destination} onDone={reload} onStale={reload} />}
                          {destination.kind === "card" && !destination.replaced_by ? <CorrectName destination={destination} onDone={reload} /> : null}
                          {destination.kind === "card" && !destination.replaced_by ? (
                            <button type="button" className="button ghost small" onClick={() => setReplacing({ bank, destination })}>جایگزینی با کارت جدید</button>
                          ) : null}
                          <button type="button" className="button ghost small danger" onClick={() => { setNotice(null); setRemoving(destination); }}>حذف</button>
                        </>
                      )}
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
