"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { useCan } from "../../components/finance";
import { Panel } from "../../components/layers";
import { EmptyLine, Fig, Ledger, Masthead, Pill, Segmented } from "../../components/console";
import { Icon } from "../../components/icons";
import { RemoveDialog, RestoreDialog } from "../../components/remove-dialog";
import { useDirtyGuard } from "../../components/studio";
import { useAction, useLoad, usePersistedState } from "../../components/hooks";
import { ConfirmDialog, Field, HelpTip, LoadGate, Notice, StateCard } from "../../components/ui";
import { cardNumber, DESTINATION_KIND, PARSER_KEYS, PARSER_MODE, SMS_READINESS } from "../../lib/finance";
import { dateTime, label } from "../../lib/format";
import { nonNegativeInt } from "../../lib/money";
import { ARCHIVE_FILTERS, archiveQuery, matchesArchiveFilter, reasonProblem, type ArchiveFilter } from "../../lib/removal";
import BankIcons from "../../components/pages/bank-icons";
import { Sections, useSection } from "../../components/sections";

const n = (value: number) => value.toLocaleString("fa-IR-u-nu-latn");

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
    <form className="formcard" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <h2>{bank ? `ویرایش ${bank.name}` : "افزودن بانک"}</h2>
      <div className="field-grid">
        <Field label="نام نمایشی بانک"><input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="شناسهٔ لاتین" help={{ title: "شناسهٔ بانک", text: "شناسهٔ داخلی با حروف کوچک انگلیسی، عدد، - یا _ ؛ مثلاً mellat. در هر سامانه یکتاست." }} hint={key && !keyOk ? "فقط حروف کوچک انگلیسی، عدد، - یا _ (حداکثر 64 نویسه)." : undefined}>
          <input dir="ltr" value={key} maxLength={64} autoComplete="off" spellCheck={false} onChange={(e) => setKey(e.target.value.trim())} />
        </Field>
      </div>
      <label className="check"><input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} /> فعال</label>
      <p className="muted">نماد بانک از این صفحه قابل بارگذاری نیست؛ نماد ثبت‌شدهٔ قبلی حفظ می‌شود.</p>
      {action.error ? <Notice>{action.error}</Notice> : null}
      <div className="form-actions">
        <button type="submit" className="btn sm" disabled={action.busy || !keyOk || !name.trim()}>ذخیره</button>
        <button type="button" className="btn ghost sm" onClick={onCancel}>انصراف</button>
      </div>
    </form>
  );
}

function DestinationForm({ bank, onDone, onCancel }: { bank: BankRow; onDone: () => void; onCancel: () => void }) {
  const action = useAction();
  const [recipient, setRecipient] = useState("");
  const [number, setNumber] = useState("");
  const [priority, setPriority] = useState("0");
  // Owner decision 2026-12-02: a card names its bank's SMS structure when the bank has none.
  const [format, setFormat] = useState("");
  const [confirm, setConfirm] = useState(false);
  useDirtyGuard({ recipient, number, priority, format });
  const [clean, numberProblem] = cardNumber(number);
  const numberOk = numberProblem === null;
  const order = nonNegativeInt(priority, 10_000);
  const valid = numberOk && Boolean(recipient.trim()) && order !== null;
  const submit = async () => {
    if (!valid) return;
    const result = await action.run("POST", "/api/admin/payments/destinations", {
      bank_id: bank.id, kind: "card", recipient_name: recipient.trim(), number: clean, priority: order,
      sms_format: !bank.parser && format ? { parser_key: format } : null,
    });
    if (result.ok) {
      setNumber("");
      setConfirm(false);
      onDone();
    }
  };
  return (
    <form className="formcard" onSubmit={(event) => { event.preventDefault(); if (valid) setConfirm(true); }}>
      <h2>مقصد واریز جدید برای {bank.name}</h2>
      <div className="field-grid">
        <Field label="نام صاحب حساب"><input value={recipient} maxLength={200} onChange={(e) => setRecipient(e.target.value)} /></Field>
        <Field
          label="شماره کارت بانکی"
          help={{
            title: "شماره کارت بانکی",
            text: "16 رقم کارت بانکی. پس از ذخیره فقط چهار رقم آخر نمایش داده می‌شود.",
            warning: "شماره قابل ویرایش نیست؛ برای تغییر، مقصد جدید بسازید و مقصد قبلی را غیرفعال کنید.",
          }}
        >
          <input dir="ltr" inputMode="numeric" autoComplete="off" value={number} maxLength={40} onChange={(e) => setNumber(e.target.value)} />
        </Field>
        <Field label="اولویت" help={{ title: "اولویت", text: "عدد کمتر زودتر برای پرداخت انتخاب می‌شود." }}>
          <input dir="ltr" inputMode="numeric" value={priority} onChange={(e) => setPriority(e.target.value)} />
        </Field>
        {bank.parser ? (
          <Field label="قالب پیامک بانک">
            <input value={label(PARSER_KEYS, bank.parser.parser_key)} disabled />
          </Field>
        ) : (
          <Field
            label="قالب پیامک بانک"
            help={{ title: "قالب پیامک بانک", text: "قالب پیامک واریز این بانک. ابتدا در حالت آزمایشی ذخیره می‌شود و پرداختی را خودکار تأیید نمی‌کند تا آن را از بخش «قالب‌ها و فرستنده‌ها» فعال کنید. قالب ساخت‌یافته را از همان بخش بسازید." }}
          >
            <select value={format} onChange={(e) => setFormat(e.target.value)}>
              <option value="">بعداً تنظیم می‌کنم</option>
              <option value="mellat">{PARSER_KEYS.mellat}</option>
              <option value="tejarat">{PARSER_KEYS.tejarat}</option>
            </select>
          </Field>
        )}
      </div>
      {number && numberProblem ? <Notice tone="warn">{numberProblem}</Notice> : null}
      <div className="form-actions">
        <button type="submit" className="btn sm" disabled={!valid || action.busy}>ثبت مقصد</button>
        <button type="button" className="btn ghost sm" onClick={onCancel}>انصراف</button>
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
        ? `پس از ذخیره کارت فعال است و با اولویت ${order === null ? "—" : order.toLocaleString("fa-IR-u-nu-latn")} برای پرداخت‌های جدید قابل انتخاب است.`
        : "پس از ذخیره کارت فعال است ولی برای پرداخت جدید انتخاب نمی‌شود."
    : "";
  return (
    <>
      <button type="button" className={`btn ${restore ? "" : "ghost "}sm`} onClick={open}>
        {restore ? "فعال‌سازی کارت برای پرداخت‌های جدید" : "تغییر وضعیت"}
      </button>
      {draft && seen ? (
        <ConfirmDialog
          title={restore ? `فعال‌سازی کارت ${destination.number_masked ?? ""}` : `وضعیت کارت ${destination.number_masked ?? ""}`}
          summary={`فقط پرداخت‌های جدید اثر می‌گیرند؛ پرداخت‌های در جریان، پیامک‌ها و سوابق همان کارت قبلی را نگه می‌دارند و اتصال‌های پیامک تغییر نمی‌کنند. ${outcome}`}
          confirmLabel={restore ? "فعال شود" : "ذخیره"}
          danger={!draft.active || !draft.eligible}
          busy={action.busy}
          disabled={unchanged || order === null}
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
      <button type="button" className="btn ghost sm" disabled={!destination.recipient_name} onClick={() => { action.clear(); setName(destination.recipient_name ?? ""); setReason(""); setChanged(false); setOpen(true); }}>
        اصلاح نام صاحب کارت
      </button>
      {open ? (
        <ConfirmDialog
          title={`اصلاح نام صاحب کارت ${destination.number_masked ?? ""}`}
          summary="فقط نام نمایش‌داده‌شده به مشتری اصلاح می‌شود؛ شمارهٔ کارت، پرداخت‌ها و مسیر پیامک همان می‌ماند و نام قبلی در سوابق نگه داشته می‌شود."
          confirmLabel="ذخیره"
          busy={action.busy}
          disabled={!valid}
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
    <form className="formcard" onSubmit={(event) => { event.preventDefault(); if (valid) setConfirm(true); }}>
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
      <div className="form-actions">
        <button type="submit" className="btn sm" disabled={!valid || action.busy}>ادامه</button>
        <button type="button" className="btn ghost sm" onClick={onCancel}>انصراف</button>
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

function BankList() {
  const can = useCan();
  const [filter, setFilter] = usePersistedState<ArchiveFilter>("banks-archive", "current");
  const { status, data, reload } = useLoad<BankRow[]>(`/api/admin/payments/banks${archiveQuery(filter)}`);
  const [replacing, setReplacing] = useState<{ bank: BankRow; destination: Destination } | null>(null);
  const [removing, setRemoving] = useState<Destination | null>(null);
  const [restoring, setRestoring] = useState<Destination | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const masked = (id: string | null | undefined) => data?.flatMap((bank) => bank.destinations).find((d) => d.id === id)?.number_masked ?? "کارت دیگر";
  const [selected, setSelected] = usePersistedState<string | null>("banks-selected", null);
  // Links from «پیامک بانکی» open the exact card: /banks#destination-<id> selects its bank.
  useEffect(() => {
    if (!data || typeof window === "undefined" || !window.location.hash.startsWith("#destination-")) return;
    const id = window.location.hash.slice("#destination-".length);
    const owner = data.find((item) => item.destinations.some((d) => d.id === id));
    if (owner) setSelected(owner.id);
    requestAnimationFrame(() => document.getElementById(`destination-${id}`)?.scrollIntoView({ block: "center" }));
  }, [data, setSelected]);
  const [editing, setEditing] = useState<BankRow | "new" | null>(null);
  const [adding, setAdding] = useState<BankRow | null>(null);
  const done = () => {
    setEditing(null);
    setAdding(null);
    setReplacing(null);
    reload();
  };
  const banks = data ?? [];
  const bank = banks.find((item) => item.id === selected) ?? banks[0];
  const shown = bank ? bank.destinations.filter((d) => matchesArchiveFilter(filter, { archived: Boolean(d.archived_at), active: d.is_active })) : [];
  const ready = (item: BankRow) => item.destinations.filter((d) => !d.archived_at && d.is_active && d.payment_eligible).length;
  return (
    <>
      <Masthead
        title="بانک‌ها و کارت‌ها"
        help={{
          title: "بانک‌ها و مقصدهای واریز",
          text: "بانک‌ها و کارت‌های مقصد واریز. پرداخت‌های جدید فقط به کارت بانکی است؛ شمارهٔ کامل فقط در فضای ذخیرهٔ خصوصی نگهداری می‌شود. ترتیب انتخاب کارت برای پرداخت جدید: اول کارت‌های «آمادهٔ تأیید پیامکی» به ترتیب اولویت، سپس فقط اگر هیچ‌کدام مبلغ آزاد نداشت کارت بدون مسیر پیامک؛ در این حالت مشتری پیام «این پرداخت نیازمند بررسی دستی است» را می‌بیند. وضعیت اتصال گوشی (Ping، باتری) در این ترتیب اثری ندارد.",
        }}
        lede="کارت‌های مقصد واریز هر بانک، ترتیب انتخاب آن‌ها برای پرداخت جدید و آمادگی پیامکی‌شان."
        actions={editing === null ? <button type="button" className="btn" onClick={() => setEditing("new")}><Icon name="plus" size={18} />افزودن بانک</button> : null}
      />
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
      {notice ? <Notice tone="good">{notice}</Notice> : null}
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.length === 0 ? (
          <StateCard title="بانکی ثبت نشده" text="برای دریافت پرداخت کارت‌به‌کارت، ابتدا بانک و مقصد واریز را اضافه کنید." />
        ) : bank ? (
          <div className="bankdesk">
            <div className="bank-index" role="tablist" aria-label="بانک‌ها">
              {banks.map((item) => (
                <button key={item.id} type="button" role="tab" className="bank-tab" aria-selected={item.id === bank.id} onClick={() => setSelected(item.id)}>
                  <strong><span className={`state-dot${item.is_active ? "" : " off"}`} aria-hidden="true" />{item.name}</strong>
                  <small>{n(ready(item))} کارت فعال از {n(item.destinations.filter((d) => !d.archived_at).length)}</small>
                </button>
              ))}
            </div>
            <section className="stack" role="tabpanel" aria-label={bank.name}>
              <div className="bank-head">
                <h2>{bank.name} <code dir="ltr">{bank.key}</code></h2>
                <div className="idband-pills">
                  {bank.is_active ? <Pill tone="good">بانک فعال</Pill> : <Pill>بانک غیرفعال</Pill>}
                  {bank.parser ? (
                    <Pill tone={bank.parser.suspended ? "bad" : bank.parser.mode === "AUTO" ? "good" : "neutral"}>
                      {label(PARSER_KEYS, bank.parser.parser_key)} · {bank.parser.suspended ? "معلق" : label(PARSER_MODE, bank.parser.mode)}
                    </Pill>
                  ) : (
                    <Pill tone="warn">بدون الگوی خواندن پیامک</Pill>
                  )}
                </div>
                <div className="form-actions">
                  <button type="button" className="btn sm" onClick={() => setAdding(bank)}><Icon name="plus" size={16} />افزودن مقصد واریز</button>
                  <button type="button" className="btn ghost sm" onClick={() => setEditing(bank)}>ویرایش بانک</button>
                  {can("sms.read") ? <Link className="btn quiet sm" href="/sms">پیامک بانکی <Icon name="chevron" size={14} /></Link> : null}
                </div>
              </div>
              <div className="bank-tools">
                <Segmented label="نمایش کارت‌ها" options={ARCHIVE_FILTERS} value={filter} onChange={setFilter} />
              </div>
              {shown.length === 0 ? (
                <EmptyLine glyph="dot">{bank.destinations.length === 0 ? "مقصد واریزی ندارد." : "در این فیلتر کارتی نیست."}</EmptyLine>
              ) : (
                <Ledger label={`کارت‌های ${bank.name}`}>
                  {shown.map((destination) => {
                    const live = destination.is_active && destination.payment_eligible && !destination.archived_at && !destination.replaced_by;
                    return (
                      <li key={destination.id} id={`destination-${destination.id}`} className="lrow cardrow" data-tone={live ? undefined : "quiet"}>
                        <div className="lrow-body">
                          <span className="row-lead card-lead" aria-hidden="true" />
                          <span className="row-main">
                            <span className="row-title">
                              <span className="card-number">{destination.number_masked ?? "—"}</span>
                              {destination.kind !== "card" ? <> · {label(DESTINATION_KIND, destination.kind)}</> : null}
                            </span>
                            <span className="row-sub">
                              {destination.recipient_name ?? "—"} · اولویت <Fig>{destination.priority}</Fig> · {dateTime(destination.created_at)}
                              {destination.replaced_by ? <> · <a href={`#destination-${destination.replaced_by}`}>جایگزین با <bdi dir="ltr">{masked(destination.replaced_by)}</bdi></a></> : null}
                              {destination.replaces ? <> · جایگزین <bdi dir="ltr">{masked(destination.replaces)}</bdi></> : null}
                            </span>
                          </span>
                          <span className="row-status">
                            <Pill tone={live ? "good" : "neutral"}>
                              {destination.archived_at ? "بایگانی" : destination.replaced_by ? "جایگزین‌شده" : !destination.is_active ? "غیرفعال" : destination.payment_eligible ? "فعال برای پرداخت" : "غیرفعال برای پرداخت جدید"}
                            </Pill>
                            {destination.kind === "card" ? (
                              <Pill tone={destination.sms_ready ? "good" : "warn"}>{destination.sms_ready ? "آمادهٔ تأیید پیامکی" : "بدون مسیر پیامک — بررسی دستی"}</Pill>
                            ) : null}
                            {destination.format_valid === false ? <Pill tone="warn">قالب شماره با نوع آن نمی‌خواند — بررسی کنید</Pill> : null}
                            {destination.kind !== "card" ? <Pill tone="warn">فقط برای سوابق؛ در پرداخت‌های جدید انتخاب نمی‌شود</Pill> : null}
                          </span>
                        </div>
                        {destination.kind === "card" && !destination.sms_ready && destination.sms_reasons.length ? (
                          <p className="row-trail muted" style={{ margin: 0, fontSize: 12.5 }}>{destination.sms_reasons.map((reason) => label(SMS_READINESS, reason)).join("، ")}</p>
                        ) : null}
                        <div className="row-trail">
                          {destination.archived_at ? (
                            <button type="button" className="btn ghost sm" onClick={() => setRestoring(destination)}>بازیابی از بایگانی</button>
                          ) : (
                            <>
                              {destination.replaced_by ? null : <DestinationState destination={destination} onDone={reload} onStale={reload} />}
                              {destination.kind === "card" && !destination.replaced_by ? <CorrectName destination={destination} onDone={reload} /> : null}
                              {destination.kind === "card" && !destination.replaced_by ? (
                                <button type="button" className="btn ghost sm" onClick={() => setReplacing({ bank, destination })}>جایگزینی با کارت جدید</button>
                              ) : null}
                              <button type="button" className="btn risk sm" onClick={() => { setNotice(null); setRemoving(destination); }}>حذف</button>
                            </>
                          )}
                        </div>
                      </li>
                    );
                  })}
                </Ledger>
              )}
            </section>
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}

export default function BanksPage() {
  const can = useCan();
  const allowed = useSection();
  return (
    <Sections
      sections={[
        { key: "banks", title: "بانک‌ها و کارت‌ها", allowed: can("payments.manage"), render: () => <BankList /> },
        { key: "icons", title: "آیکون بانک‌ها", allowed: allowed("/bank-icons"), render: () => <BankIcons /> },
      ]}
    />
  );
}
