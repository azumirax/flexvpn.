"use client";

import Link from "next/link";
import { useState } from "react";

import { Money, Tabs, useCan, type Paged } from "../../components/finance";
import { EmptyLine, Facts, Ledger, Masthead, Pill, Region, Row } from "../../components/console";
import { useAction, useLoad, usePersistedState } from "../../components/hooks";
import { Icon } from "../../components/icons";
import { Panel } from "../../components/layers";
import { ArchiveFilterSelect, RemoveDialog, RestoreDialog } from "../../components/remove-dialog";
import { useDirtyGuard } from "../../components/studio";
import { ConfirmDialog, Field, HelpTip, LoadGate, Notice, Pager, StateCard } from "../../components/ui";
import {
  CONNECTIVITY, DESTINATION_KIND, HEALTH_CHECKS, PARSER_KEYS, PARSER_MODE, PING_STATUS, SMS_CATEGORY, SMS_OUTCOMES, connectivityTone, pageQuery,
} from "../../lib/finance";
import { dateTime, label, tehranTime } from "../../lib/format";
import { normalizeDigits, positiveInt } from "../../lib/money";
import { archiveQuery, matchesArchiveFilter, reasonProblem, type ArchiveFilter } from "../../lib/removal";

interface SmsRow {
  id: string;
  device_label: string;
  sender: string | null;
  is_test: boolean;
  mode: string;
  device_received_at: string | null;
  ingested_at: string;
  category: string | null;
  amount_rial: number | null;
  outcome: string;
  reasons: string[];
  // No payment, review or reconciliation link and not a real deposit (owner 2026-12-02).
  removable: boolean;
}
interface Device {
  id: string;
  label: string;
  external_id: string;
  enabled: boolean;
  // Issue #78: set on an archived phone (shown only through the archive filter).
  archived_at?: string | null;
  // A server snapshot at observed_at (#44): refreshing re-reads it and never pings the phone.
  observed_at: string;
  connectivity: string;
  health: string;
  suspect_after_seconds: number;
  offline_after_seconds: number;
  contact_at: string | null;
  contact_age_seconds: number | null;
  last_ping_received_at: string | null;
  ping_status: string | null;
  last_heartbeat: string | null;
  observed_interval_seconds: number | null;
  health_checks: Record<string, { status: string; value: number | null }> | null;
  last_sms: string | null;
  last_app_start: string | null;
  incident: {
    state: string; opened_at: string; last_contact_before_at: string | null; last_offline_at: string;
    last_resumed_at: string | null; outage_count: number; stable_at: string | null;
  } | null;
  destinations: { destination_id: string; sim_number: number; bank_id: string; effective_mode: string }[];
}

function checkValue(key: string, check: { status: string; value: number | null }): string {
  if (check.value === null) return label(PING_STATUS, check.status);
  if (key === "battery:level") return `${check.value.toLocaleString("fa-IR-u-nu-latn")}٪`;
  if (key === "battery:charging") return check.value & 1 ? "در حال شارژ" : "بدون شارژ";
  if (key === "connection:status") return check.value ? "وصل" : "قطع";
  if (key === "messages:failed") return check.value.toLocaleString("fa-IR-u-nu-latn");
  return label(PING_STATUS, check.status);
}

function seconds(value: number | null): string {
  return value === null ? "—" : `${value.toLocaleString("fa-IR-u-nu-latn")} ثانیه`;
}
interface ParserBank {
  id: string;
  name: string;
  is_active: boolean;
  parser: { parser_key: string; mode: string; suspended: boolean; profile: { template: string; unit: string } | null; activated_at: string; archived_at?: string | null } | null;
  destinations: { id: string; kind: string; is_active: boolean; created_at: string }[];
}
interface Sender { id: string; identity: string; bank_id: string; is_test: boolean; enabled: boolean }
interface Mapping {
  id: string;
  enabled: boolean;
  device_label: string;
  sim_number: number;
  destination_kind: string;
  number_masked: string | null;
  bank_name: string;
  destination_id: string;
  destination_active: boolean;
  payment_eligible: boolean;
  ambiguous: boolean;
  effective_mode: string;
  device_id: string;
  bank_id: string;
  // Issue #78: the mapping, its card or its phone is archived (archive filter only).
  archived_at?: string | null;
  destination_archived?: boolean;
  device_id_archived?: boolean;
}
type Tab = "events" | "devices" | "parsers";

function RemoveSms({ ids, onDone, onCancel }: { ids: string[]; onDone: () => void; onCancel: () => void }) {
  const action = useAction();
  const count = ids.length.toLocaleString("fa-IR-u-nu-latn");
  const submit = async () => {
    const result = await action.run("POST", "/api/admin/payments/sms/dismiss", { event_ids: ids });
    if (result.ok) onDone();
  };
  return (
    <ConfirmDialog
      title={ids.length === 1 ? "حذف پیامک از فهرست" : `حذف ${count} پیامک از فهرست`}
      summary="فقط پیامک‌هایی حذف می‌شوند که هیچ اثر مالی، پرداخت یا بررسی ندارند و واریز واقعی نیستند. پیامک حذف‌شده دیگر هرگز برای تأیید پرداخت استفاده نمی‌شود."
      confirmLabel="حذف شود"
      danger
      busy={action.busy}
      error={action.error}
      onConfirm={() => void submit()}
      onCancel={onCancel}
    />
  );
}

function Events() {
  const [view, setView] = usePersistedState("sms-events", { kind: "production", outcome: "", page: 1 });
  const { status, data, reload } = useLoad<Paged<SmsRow>>(
    `/api/admin/payments/sms?${pageQuery(view.page, { kind: view.kind, outcome: view.outcome })}`,
  );
  const manage = useCan()("sms.manage");
  const [removing, setRemoving] = useState<string[] | null>(null);
  const removable = (data?.items ?? []).filter((sms) => sms.removable).map((sms) => sms.id);
  return (
    <>
      <div className="filters">
        <div className="field-grid">
          <Field label="نوع پیامک">
            <select value={view.kind} onChange={(e) => setView({ ...view, kind: e.target.value, page: 1 })}>
              <option value="production">واقعی</option>
              <option value="test">آزمایشی</option>
              <option value="">همه</option>
            </select>
          </Field>
          <Field label="نتیجه">
            <select value={view.outcome} onChange={(e) => setView({ ...view, outcome: e.target.value, page: 1 })}>
              <option value="">همه</option>
              {Object.entries(SMS_OUTCOMES).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
            </select>
          </Field>
        </div>
        {manage && removable.length > 1 ? (
          <button type="button" className="btn ghost sm" onClick={() => setRemoving(removable)}>
            حذف همهٔ پیامک‌های بی‌اثر این صفحه
          </button>
        ) : null}
      </div>
      {removing ? <RemoveSms ids={removing} onDone={() => { setRemoving(null); reload(); }} onCancel={() => setRemoving(null)} /> : null}
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.items.length === 0 ? (
          <StateCard title="پیامکی پیدا نشد" />
        ) : data ? (
          <>
            <Ledger label="پیامک‌های دریافتی" busy={status === "loading"}>
              {data.items.map((sms) => (
                <Row
                  key={sms.id}
                  href={`/sms/${sms.id}`}
                  tone={sms.is_test ? "quiet" : undefined}
                  lead={<Icon name="sms" size={18} />}
                  title={sms.amount_rial !== null ? <Money rial={sms.amount_rial} /> : label(SMS_CATEGORY, sms.category ?? "UNKNOWN")}
                  sub={<>{sms.device_label} · {dateTime(sms.device_received_at ?? sms.ingested_at)} · {label(SMS_OUTCOMES, sms.outcome)} · {label(PARSER_MODE, sms.mode)}</>}
                  status={
                    <>
                      <Pill tone={sms.category === "CREDIT" ? "good" : "neutral"}>{label(SMS_CATEGORY, sms.category ?? "UNKNOWN")}</Pill>
                      {sms.is_test ? <Pill>آزمایشی</Pill> : null}
                    </>
                  }
                  trail={manage && sms.removable ? (
                    <button type="button" className="btn ghost sm" onClick={() => setRemoving([sms.id])}>حذف</button>
                  ) : null}
                />
              ))}
            </Ledger>
            <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={(page) => setView({ ...view, page })} />
          </>
        ) : null}
      </LoadGate>
    </>
  );
}

function DeviceForm({ device, onDone, onCancel }: { device?: Device; onDone: () => void; onCancel: () => void }) {
  const action = useAction();
  const [externalId, setExternalId] = useState(device?.external_id ?? "");
  const [name, setName] = useState(device?.label ?? "");
  const [enabled, setEnabled] = useState(device ? device.health !== "DISABLED" : true);
  const [key, setKey] = useState("");
  useDirtyGuard({ externalId, name, enabled, key });
  const keyOk = device ? key === "" || key.length >= 32 : key.length >= 32;
  const valid = Boolean(externalId.trim() && name.trim()) && keyOk;
  const submit = async () => {
    if (!valid) return;
    const result = device
      ? await action.run("POST", `/api/admin/payments/devices/${device.id}`, { label: name.trim(), enabled, signing_key: key || null })
      : await action.run("POST", "/api/admin/payments/devices", { external_id: externalId.trim(), label: name.trim(), signing_key: key, enabled });
    if (result.ok) {
      setKey("");
      onDone();
    }
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <h2>{device ? `ویرایش ${device.label}` : "افزودن گوشی پیامک"}</h2>
      <div className="field-grid">
        <Field label="نام گوشی"><input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="شناسهٔ دستگاه در برنامه" help={{ title: "شناسهٔ دستگاه", text: "همان deviceId که برنامهٔ SMS Gateway روی گوشی نشان می‌دهد. بعد از ثبت قابل تغییر نیست." }}>
          <input dir="ltr" value={externalId} maxLength={200} disabled={Boolean(device)} onChange={(e) => setExternalId(e.target.value)} />
        </Field>
        <Field
          label={device ? "کلید امضای جدید (اختیاری)" : "کلید امضا"}
          help={{ title: "کلید امضا", text: "کلید تصادفی 32 کاراکتر یا بیشتر که در برنامهٔ گوشی هم وارد شده است. پس از ذخیره هرگز نمایش داده نمی‌شود.", warning: "تغییر کلید یا ویرایش گوشی، آن را تا اتصال دوباره آفلاین می‌کند." }}
        >
          <input dir="ltr" type="password" autoComplete="new-password" value={key} maxLength={512} onChange={(e) => setKey(e.target.value)} />
        </Field>
      </div>
      <label className="check"><input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> فعال</label>
      {key && key.length < 32 ? <Notice tone="warn">کلید باید حداقل 32 کاراکتر باشد.</Notice> : null}
      {action.error ? <Notice>{action.error}</Notice> : null}
      <div className="row">
        <button type="submit" className="btn sm" disabled={!valid || action.busy}>ذخیره</button>
        <button type="button" className="btn ghost sm" onClick={onCancel}>انصراف</button>
      </div>
    </form>
  );
}

function MappingForm({ devices, banks, onDone, onCancel }: { devices: Device[]; banks: ParserBank[]; onDone: () => void; onCancel: () => void }) {
  const action = useAction();
  const options = banks.flatMap((bank) => bank.destinations.map((d) => ({ ...d, bank: bank.name })));
  const [destination, setDestination] = useState(options[0]?.id ?? "");
  const [device, setDevice] = useState(devices[0]?.id ?? "");
  const [sim, setSim] = useState("1");
  const [account, setAccount] = useState("");
  const [enabled, setEnabled] = useState(true);
  useDirtyGuard({ destination, device, sim, account, enabled });
  const digits = normalizeDigits(account);
  const simNumber = positiveInt(sim, 16);
  const valid = Boolean(destination && device) && simNumber !== null && /^[0-9]{6,34}$/.test(digits);
  const submit = async () => {
    if (!valid) return;
    const result = await action.run("POST", "/api/admin/payments/mappings", {
      destination_id: destination, device_id: device, sim_number: simNumber, account: digits, enabled,
    });
    if (result.ok) {
      setAccount("");
      onDone();
    }
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <h2>اتصال مقصد واریز به گوشی و سیم‌کارت</h2>
      <div className="field-grid">
        <Field label="مقصد واریز">
          <select value={destination} onChange={(e) => setDestination(e.target.value)}>
            {options.map((option) => (
              <option key={option.id} value={option.id}>{option.bank} · {label(DESTINATION_KIND, option.kind)} · {dateTime(option.created_at)}{option.is_active ? "" : " (بایگانی)"}</option>
            ))}
          </select>
        </Field>
        <Field label="گوشی">
          <select value={device} onChange={(e) => setDevice(e.target.value)}>
            {devices.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
          </select>
        </Field>
        <Field label="شمارهٔ سیم‌کارت (از 1)"><input dir="ltr" inputMode="numeric" value={sim} onChange={(e) => setSim(e.target.value)} /></Field>
        <Field
          label="شمارهٔ حساب در پیامک بانک"
          help={{ title: "شمارهٔ حساب", text: "ارقام حساب همان‌طور که در پیامک بانک می‌آید. فقط اثر رمزنگاری‌شدهٔ آن ذخیره می‌شود؛ برای غیرفعال‌سازی یا فعال‌سازی دوباره از فهرست «اتصال‌های پیامک» استفاده کنید." }}
        >
          <input dir="ltr" autoComplete="off" value={account} maxLength={40} onChange={(e) => setAccount(e.target.value)} />
        </Field>
      </div>
      <label className="check"><input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> فعال</label>
      {action.error ? <Notice>{action.error}</Notice> : null}
      <div className="row">
        <button type="submit" className="btn sm" disabled={!valid || action.busy}>ذخیره</button>
        <button type="button" className="btn ghost sm" onClick={onCancel}>انصراف</button>
      </div>
    </form>
  );
}

// G2 (Stage 6 item 3): copy or move one mapping with its stored account hash (no digits). Another
// card is reachable only by a move, and only once the source card's payments have ended.
function CopyMapping({ item, devices, banks, onDone, onCancel }: { item: Mapping; devices: Device[]; banks: ParserBank[]; onDone: () => void; onCancel: () => void }) {
  const action = useAction();
  const cards = banks.find((bank) => bank.id === item.bank_id)?.destinations ?? [];
  const phones = devices.filter((device) => !device.archived_at);
  const [device, setDevice] = useState(phones.some((d) => d.id === item.device_id) ? item.device_id : phones[0]?.id ?? "");
  const [sim, setSim] = useState(String(item.sim_number));
  const [card, setCard] = useState(cards.some((c) => c.id === item.destination_id) ? item.destination_id : cards[0]?.id ?? "");
  const [move, setMove] = useState(true);
  const [reason, setReason] = useState("");
  const simNumber = positiveInt(sim, 16);
  const otherCard = card !== item.destination_id;
  const moving = move || otherCard;
  const unchanged = device === item.device_id && simNumber === item.sim_number && card === item.destination_id;
  const valid = Boolean(device && card) && simNumber !== null && !unchanged && reasonProblem(reason, true) === null;
  const submit = async () => {
    if (!valid) return;
    const result = await action.run("POST", `/api/admin/payments/mappings/${item.id}/copy`, {
      device_id: device, sim_number: simNumber, destination_id: card, move: moving, expected_enabled: item.enabled, reason: reason.trim(),
    });
    if (result.ok || (result.reason === "conflict" && result.code === "stale")) onDone();
  };
  return (
    <ConfirmDialog
      title="انتقال یا کپی اتصال پیامک به کارت"
      summary={`${item.device_label} · سیم ${item.sim_number.toLocaleString("fa-IR-u-nu-latn")} · ${item.bank_name} ${item.number_masked ?? ""}. حساب ذخیره‌شده دوباره پرسیده نمی‌شود. ${moving ? "با انتقال، نگاشت مبدأ در همین لحظه غیرفعال می‌شود." : "با کپی، نگاشت مبدأ فعال می‌ماند."}${otherCard ? " انتقال به کارت دیگر فقط وقتی ممکن است که پرداخت‌های کارت مبدأ تمام شده باشد." : ""}`}
      confirmLabel={moving ? "منتقل شود" : "کپی شود"}
      busy={action.busy}
      disabled={!valid}
      error={action.error}
      onConfirm={() => void submit()}
      onCancel={onCancel}
    >
      <Field label="گوشی">
        <select value={device} onChange={(e) => setDevice(e.target.value)}>
          {phones.map((phone) => <option key={phone.id} value={phone.id}>{phone.label}</option>)}
        </select>
      </Field>
      <Field label="شمارهٔ سیم‌کارت (از 1)"><input dir="ltr" inputMode="numeric" value={sim} onChange={(e) => setSim(e.target.value)} /></Field>
      <Field label="کارت مقصد">
        <select value={card} onChange={(e) => setCard(e.target.value)}>
          {cards.map((option) => <option key={option.id} value={option.id}>{item.bank_name} · {label(DESTINATION_KIND, option.kind)} · {dateTime(option.created_at)}{option.is_active ? "" : " (غیرفعال)"}</option>)}
        </select>
      </Field>
      <label className="check"><input type="checkbox" checked={moving} disabled={otherCard} onChange={(e) => setMove(e.target.checked)} /> انتقال (اتصال قبلی غیرفعال شود)</label>
      {cards.length === 0 ? <Notice tone="warn">کارت فعالی از همین بانک برای مقصد وجود ندارد.</Notice> : null}
      {unchanged ? <Notice tone="warn">گوشی، سیم یا کارت دیگری انتخاب کنید.</Notice> : null}
      <Field label="دلیل (الزامی)"><textarea rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
    </ConfirmDialog>
  );
}

// Every mapping, enabled or not, targeted by its own ID; the account is never asked again.
function Mappings({ manage, devices, banks, onChanged }: { manage: boolean; devices: Device[]; banks: ParserBank[]; onChanged: () => void }) {
  const can = useCan();
  const [filter, setFilter] = usePersistedState<ArchiveFilter>("sms-mappings-archive", "current");
  const mappings = useLoad<Mapping[]>(`/api/admin/payments/mappings${archiveQuery(filter)}`);
  const action = useAction();
  const [target, setTarget] = useState<Mapping | null>(null);
  const [copying, setCopying] = useState<Mapping | null>(null);
  const [removing, setRemoving] = useState<Mapping | null>(null);
  const archived = (item: Mapping) => Boolean(item.archived_at || item.destination_archived || item.device_id_archived);
  const rows = mappings.data?.filter((item) => matchesArchiveFilter(filter, { archived: archived(item), active: item.enabled })) ?? null;
  const changed = () => {
    mappings.reload();
    onChanged();
  };
  const toggle = async () => {
    if (!target) return;
    const result = await action.run("POST", `/api/admin/payments/mappings/${target.id}/state`, {
      enabled: !target.enabled, expected_enabled: target.enabled,
    });
    if (result.ok || result.reason === "conflict") {
      setTarget(null);
      changed();
    }
  };
  const subject = (item: Mapping) => `${item.device_label} · سیم ${item.sim_number.toLocaleString("fa-IR-u-nu-latn")} · ${item.bank_name} ${item.number_masked ?? ""}`;
  return (
    <Region
      title="اتصال‌های پیامک"
      help={{ title: "اتصال‌ها", text: "هر ردیف یک اتصال «گوشی + سیم‌کارت + حساب» به یک کارت است. اتصال غیرفعال هیچ پیامکی را به آن کارت وصل نمی‌کند؛ سابقه حذف نمی‌شود. اتصال‌های کارت یا گوشی بایگانی‌شده فقط با فیلتر «بایگانی» دیده می‌شوند." }}
      aside={<ArchiveFilterSelect value={filter} onChange={setFilter} label="اتصال‌ها" />}
    >
      <LoadGate status={mappings.status === "ready" && !mappings.data ? "loading" : mappings.status} onRetry={mappings.reload}>
        {rows?.length === 0 ? <EmptyLine glyph="dot">اتصالی در این فیلتر نیست.</EmptyLine> : null}
        {rows?.length ? (
          <Ledger label="اتصال‌های پیامک">
            {rows.map((item) => (
              <Row
                key={item.id}
                tone={item.archived_at || !item.enabled ? "quiet" : item.ambiguous ? "attention" : undefined}
                lead={<Icon name="sms" size={18} />}
                title={<>{item.device_label} · سیم <bdi dir="ltr">{item.sim_number}</bdi></>}
                sub={<>{item.bank_name} · {label(DESTINATION_KIND, item.destination_kind)} <bdi dir="ltr">{item.number_masked ?? "—"}</bdi>{manage && item.archived_at ? <><br />برای بازیابی، همین کارت، گوشی، سیم و حساب را دوباره از «اتصال مقصد به گوشی» ثبت کنید.</> : null}</>}
                status={
                  <>
                    {item.archived_at ? <Pill>بایگانی</Pill> : <Pill tone={item.enabled ? "good" : "neutral"}>{item.enabled ? "اتصال پیامک فعال" : "اتصال پیامک غیرفعال"}</Pill>}
                    {item.enabled ? <Pill tone={item.effective_mode === "AUTO" ? "good" : "neutral"}>حالت مؤثر: {label(PARSER_MODE, item.effective_mode)}</Pill> : null}
                    {item.destination_archived ? <Pill tone="warn">کارت بایگانی شده است</Pill> : null}
                    {item.device_id_archived ? <Pill tone="warn">گوشی بایگانی شده است</Pill> : null}
                    {/* #43: the card's own state, never merged with the mapping's. */}
                    {!item.destination_archived && (!item.destination_active || !item.payment_eligible) ? (
                      <Pill tone="warn">{item.destination_active ? "کارت برای پرداخت جدید غیرفعال است" : "کارت برای پرداخت جدید غیرفعال شده است"}</Pill>
                    ) : null}
                    {item.ambiguous ? <Pill tone="bad">چند اتصال فعال برای یک حساب و سیم‌کارت</Pill> : null}
                  </>
                }
                trail={
                  (manage && !item.archived_at) || (!item.destination_archived && (!item.destination_active || !item.payment_eligible) && can("payments.manage")) ? (
                    <>
                      {!item.destination_archived && (!item.destination_active || !item.payment_eligible) && can("payments.manage") ? (
                        <Link className="btn ghost sm" href={`/banks#destination-${item.destination_id}`}>فعال‌سازی همین کارت</Link>
                      ) : null}
                      {manage && !item.archived_at ? (
                        <>
                          {!item.destination_archived && !item.device_id_archived ? (
                            <button type="button" className={`btn sm${item.enabled ? " risk" : " ghost"}`} onClick={() => { action.clear(); setTarget(item); }}>
                              {item.enabled ? "غیرفعال‌سازی" : "فعال‌سازی دوباره"}
                            </button>
                          ) : null}
                          <button type="button" className="btn ghost sm" onClick={() => setCopying(item)}>انتقال یا کپی اتصال</button>
                          <button type="button" className="btn sm risk" onClick={() => setRemoving(item)}>حذف</button>
                        </>
                      ) : null}
                    </>
                  ) : null
                }
              />
            ))}
          </Ledger>
        ) : null}
      </LoadGate>
      {target ? (
        <ConfirmDialog
          title={target.enabled ? "غیرفعال‌سازی اتصال پیامک" : "فعال‌سازی دوبارهٔ اتصال پیامک"}
          summary={`${subject(target)}: ${target.enabled ? "پیامک‌های این حساب دیگر به این کارت وصل نمی‌شوند و پرداخت‌های آن به بررسی دستی می‌روند." : "پیامک‌های این حساب دوباره برای تطبیق خودکار این کارت استفاده می‌شوند."}${!target.enabled && !target.destination_active ? " کارت همچنان غیرفعال می‌ماند؛ برای پرداخت جدید باید جداگانه در «بانک‌ها و کارت‌ها» فعال شود." : ""}`}
          confirmLabel={target.enabled ? "غیرفعال شود" : "فعال شود"}
          danger={target.enabled}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void toggle()}
          onCancel={() => setTarget(null)}
        />
      ) : null}
      {copying ? <CopyMapping item={copying} devices={devices} banks={banks} onDone={() => { setCopying(null); changed(); }} onCancel={() => setCopying(null)} /> : null}
      {removing ? (
        <RemoveDialog
          title="حذف اتصال پیامک"
          subject={subject(removing)}
          planPath={`/api/admin/payments/mappings/${removing.id}/removal`}
          removePath={`/api/admin/payments/mappings/${removing.id}/remove`}
          onDone={() => { setRemoving(null); changed(); }}
          onCancel={() => setRemoving(null)}
        />
      ) : null}
    </Region>
  );
}

function Devices() {
  const can = useCan();
  const [filter, setFilter] = usePersistedState<ArchiveFilter>("sms-devices-archive", "current");
  const devices = useLoad<Device[]>(`/api/admin/payments/devices${archiveQuery(filter)}`);
  const banks = useLoad<ParserBank[]>("/api/admin/payments/parsers");
  const [removing, setRemoving] = useState<Device | null>(null);
  const [restoring, setRestoring] = useState<Device | null>(null);
  const [newKey, setNewKey] = useState("");
  const [newLabel, setNewLabel] = useState("");
  const live = devices.data?.filter((device) => !device.archived_at) ?? [];
  const shown = devices.data?.filter((device) => matchesArchiveFilter(filter, { archived: Boolean(device.archived_at), active: device.enabled })) ?? null;
  const [editing, setEditing] = useState<Device | "new" | null>(null);
  const [mapping, setMapping] = useState(false);
  const [refreshed, setRefreshed] = useState<string | null>(null);
  const bankName = (id: string) => banks.data?.find((bank) => bank.id === id)?.name ?? "بانک";
  const manage = can("sms.manage");
  const done = () => {
    setEditing(null);
    setMapping(false);
    devices.reload();
  };
  const observed = devices.data?.[0]?.observed_at ?? null;
  const [selected, setSelected] = useState<string | null>(null);
  const current = shown?.find((device) => device.id === selected) ?? shown?.[0];
  return (
    <>
      <div className="filters">
        <div className="bank-tools">
          <ArchiveFilterSelect value={filter} onChange={setFilter} label="گوشی‌ها" />
          {manage && editing === null && !mapping ? (
            <div className="form-actions">
              <button type="button" className="btn sm" onClick={() => setEditing("new")}>افزودن گوشی</button>
              {live.length && banks.data?.some((bank) => bank.destinations.length) ? (
                <button type="button" className="btn ghost sm" onClick={() => setMapping(true)}>اتصال مقصد به گوشی</button>
              ) : null}
            </div>
          ) : null}
        </div>
        <div className="bank-tools">
          <span className="muted" style={{ fontSize: 12.5 }}>
            مشاهدهٔ سرور: {tehranTime(observed)} · تازه‌سازی صفحه: {tehranTime(refreshed)} (وقت تهران). این دکمه از گوشی Ping تازه نمی‌خواهد؛ آخرین وضعیت ثبت‌شده در سرور را می‌خواند.
          </span>
          <button type="button" className="btn ghost sm" disabled={devices.status === "loading"} onClick={() => { devices.reload(); setRefreshed(new Date().toISOString()); }}>
            تازه‌سازی وضعیت اتصال
          </button>
        </div>
      </div>
      {removing ? (
        <RemoveDialog
          title={`حذف گوشی ${removing.label}`}
          subject={`گوشی «${removing.label}» (${removing.external_id})`}
          planPath={`/api/admin/payments/devices/${removing.id}/removal`}
          removePath={`/api/admin/payments/devices/${removing.id}/remove`}
          onDone={() => { setRemoving(null); devices.reload(); }}
          onCancel={() => setRemoving(null)}
        />
      ) : null}
      {restoring ? (
        <RestoreDialog
          title={`ثبت دوبارهٔ گوشی ${restoring.label}`}
          summary="گوشی با کلید امضای جدید دوباره فعال می‌شود و تا اتصال بعدی آفلاین نشان داده می‌شود. اتصال‌های پیامک آن خاموش می‌مانند تا یکی‌یکی فعالشان کنید."
          path={`/api/admin/payments/devices/${restoring.id}/restore`}
          body={{ signing_key: newKey, label: newLabel.trim() || null }}
          valid={newKey.length >= 32}
          extra={
            <>
              <Field label="کلید امضای جدید (الزامی، دست‌کم 32 نویسه)" help={{ title: "کلید جدید", text: "کلید باید با کلید قبلی فرق داشته باشد و همان کلیدی باشد که در برنامهٔ گوشی وارد می‌کنید. پس از ذخیره هرگز نمایش داده نمی‌شود." }}>
                <input dir="ltr" type="password" autoComplete="new-password" value={newKey} maxLength={512} onChange={(e) => setNewKey(e.target.value)} />
              </Field>
              <Field label="نام گوشی (اختیاری)"><input value={newLabel} maxLength={200} onChange={(e) => setNewLabel(e.target.value)} /></Field>
            </>
          }
          onDone={() => { setRestoring(null); setNewKey(""); devices.reload(); }}
          onCancel={() => { setRestoring(null); setNewKey(""); }}
        />
      ) : null}
      {editing ? (
        <Panel onClose={() => setEditing(null)}>
          <DeviceForm key={editing === "new" ? "new" : editing.id} device={editing === "new" ? undefined : editing} onDone={done} onCancel={() => setEditing(null)} />
        </Panel>
      ) : null}
      {mapping && devices.data && banks.data ? (
        <Panel onClose={() => setMapping(false)}>
          <MappingForm devices={live} banks={banks.data} onDone={done} onCancel={() => setMapping(false)} />
        </Panel>
      ) : null}
      <LoadGate status={devices.status === "ready" && !devices.data ? "loading" : devices.status} onRetry={devices.reload}>
        {shown && shown.length === 0 ? (
          filter === "archived" ? <StateCard title="گوشی بایگانی‌شده‌ای نیست" /> : <StateCard title="گوشی پیامکی ثبت نشده" text="بدون گوشی متصل، همهٔ پرداخت‌ها به بررسی دستی می‌روند." />
        ) : (
          <div className="bankdesk">
            <div className="bank-index" role="tablist" aria-label="گوشی‌های پیامک">
              {shown?.map((device) => (
                <button key={device.id} type="button" role="tab" className="bank-tab" aria-selected={device.id === current?.id} onClick={() => setSelected(device.id)}>
                  <strong><span className={`state-dot${!device.archived_at && connectivityTone(device.connectivity) === "good" ? "" : " off"}`} aria-hidden="true" />{device.label}</strong>
                  <small>{device.archived_at ? "بایگانی" : label(CONNECTIVITY, device.connectivity)}</small>
                </button>
              ))}
            </div>
            {current ? ((device) => (
              <section className="stack" role="tabpanel" aria-label={device.label}>
                <div className="bank-head">
                  <h2>{device.label} <code dir="ltr">{device.external_id}</code></h2>
                  <div className="idband-pills">
                    {device.archived_at ? <Pill>بایگانی</Pill> : <Pill tone={connectivityTone(device.connectivity)}>{label(CONNECTIVITY, device.connectivity)}</Pill>}
                    {device.health_checks && Object.keys(device.health_checks).length
                      ? Object.entries(device.health_checks).map(([key, check]) => (
                          <Pill key={key} tone={check.status === "pass" ? "neutral" : check.status === "warn" ? "warn" : "bad"}>
                            {label(HEALTH_CHECKS, key)}: {checkValue(key, check)}
                          </Pill>
                        ))
                      : null}
                  </div>
                  {manage ? (
                    <div className="form-actions">
                      {device.archived_at ? (
                        <button type="button" className="btn ghost sm" onClick={() => { setNewKey(""); setNewLabel(device.label); setRestoring(device); }}>ثبت دوباره با کلید جدید</button>
                      ) : (
                        <>
                          <button type="button" className="btn ghost sm" onClick={() => setEditing(device)}>ویرایش</button>
                          <button type="button" className="btn sm risk" onClick={() => setRemoving(device)}>حذف</button>
                        </>
                      )}
                    </div>
                  ) : null}
                </div>
                <Facts
                  columns={3}
                  items={[
                    ["آخرین ارتباط احرازشده", <>{tehranTime(device.contact_at)}{device.contact_age_seconds !== null ? ` (${seconds(device.contact_age_seconds)} پیش)` : ""}</>],
                    ["آخرین Ping دریافتی", <>{tehranTime(device.last_ping_received_at)}{device.ping_status ? ` · گزارش گوشی: ${label(PING_STATUS, device.ping_status)}` : ""}</>],
                    ["بازهٔ مشاهده‌شدهٔ Ping", seconds(device.observed_interval_seconds)],
                    ["آستانه‌ها", <>مشکوک پس از {seconds(device.suspect_after_seconds)}، قطع استنباطی پس از {seconds(device.offline_after_seconds)}</>],
                    ["آخرین پیامک", tehranTime(device.last_sms)],
                    ["آخرین اجرای برنامه", tehranTime(device.last_app_start)],
                  ]}
                />
                {device.observed_interval_seconds !== null && device.observed_interval_seconds * 2 + 25 > device.offline_after_seconds ? (
                  <Notice tone="warn">آستانهٔ قطع استنباطی برای بازهٔ Ping این گوشی کوتاه است و ممکن است تأخیر کوتاه شبکه قطع نشان داده شود؛ در «تنظیمات مالی» آن را بیشتر کنید.</Notice>
                ) : null}
                {device.incident ? (
                  <Notice tone={device.incident.state === "OFFLINE" ? "bad" : "warn"}>
                    {device.incident.state === "OFFLINE" ? "دورهٔ قطع باز است" : "ارتباط برگشته و تا 60 دقیقه پایداری زیر نظر است"}
                    {` · قطع‌ها: ${device.incident.outage_count.toLocaleString("fa-IR-u-nu-latn")} · آخرین ارتباط پیش از قطع: ${tehranTime(device.incident.last_contact_before_at)} · قطع استنباطی از: ${tehranTime(device.incident.last_offline_at)}`}
                    {device.incident.last_resumed_at ? ` · ارتباط دوباره: ${tehranTime(device.incident.last_resumed_at)}` : ""}
                    {device.incident.stable_at ? ` · بسته‌شدن دوره در صورت پایداری: ${tehranTime(device.incident.stable_at)}` : ""}
                  </Notice>
                ) : null}
                <Region title="مقصدهای این گوشی">
                  {device.destinations.length ? (
                    <Ledger label={`مقصدهای ${device.label}`}>
                      {device.destinations.map((d) => (
                        <Row
                          key={`${d.destination_id}-${d.sim_number}`}
                          lead={<Icon name="bank" size={18} />}
                          title={<>{bankName(d.bank_id)} · سیم <bdi dir="ltr">{d.sim_number}</bdi></>}
                          status={<Pill tone={d.effective_mode === "AUTO" ? "good" : "neutral"}>حالت مؤثر: {label(PARSER_MODE, d.effective_mode)}</Pill>}
                        />
                      ))}
                    </Ledger>
                  ) : <EmptyLine glyph="dot">به هیچ مقصد واریزی وصل نیست.</EmptyLine>}
                </Region>
                <p className="muted" style={{ margin: 0, fontSize: 12.5 }}>وضعیت اتصال فقط گزارش است: تأیید خودکار پرداخت به آن وابسته نیست و پیامک امضاشده از گوشی فعال، با همهٔ کنترل‌های خودش بررسی می‌شود.</p>
              </section>
            ))(current) : null}
          </div>
        )}
      </LoadGate>
      <Mappings key={mapping ? "editing" : "list"} manage={manage} devices={live} banks={banks.data ?? []} onChanged={devices.reload} />
    </>
  );
}

function ParserForm({ bank, onDone }: { bank: ParserBank; onDone: () => void }) {
  const action = useAction();
  const current = bank.parser;
  const [draft, setDraft] = useState({
    parser_key: current?.parser_key ?? "mellat",
    mode: current && !current.archived_at ? current.mode : "SHADOW",
    template: current?.profile?.template ?? "",
    unit: current?.profile?.unit ?? "RIAL",
    recover: false,
  });
  const [confirm, setConfirm] = useState(false);
  const archived = Boolean(current?.archived_at);
  const changed = !current || archived || current.parser_key !== draft.parser_key || (draft.parser_key === "structured" && current.profile?.template !== draft.template);
  const autoBlocked = draft.mode === "AUTO" && changed;
  const submit = async () => {
    const result = await action.run("POST", `/api/admin/payments/banks/${bank.id}/parser`, {
      parser_key: draft.parser_key,
      mode: draft.mode,
      profile: draft.parser_key === "structured" ? { template: draft.template, unit: draft.unit } : null,
      recover: draft.recover,
    });
    if (result.ok) {
      setConfirm(false);
      onDone();
    }
  };
  return (
    <div className="stack">
      <div className="field-grid">
        <Field label="قالب پیامک">
          <select value={draft.parser_key} onChange={(e) => setDraft({ ...draft, parser_key: e.target.value })}>
            {Object.entries(PARSER_KEYS).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
          </select>
        </Field>
        <Field
          label="حالت"
          help={{ title: "حالت الگوی خواندن پیامک", text: "خاموش: پیامک نادیده گرفته می‌شود. آزمایشی: فقط نتیجه ثبت می‌شود و هیچ اثر مالی ندارد. خودکار: واریز دقیق و بدون ابهام، سفارش را تسویه می‌کند.", warning: "قالب جدید یا تغییرکرده ابتدا باید در حالت آزمایشی اجرا شود." }}
        >
          <select value={draft.mode} onChange={(e) => setDraft({ ...draft, mode: e.target.value })}>
            {(archived ? ["OFF", "SHADOW"] : ["OFF", "SHADOW", "AUTO"]).map((mode) => <option key={mode} value={mode}>{label(PARSER_MODE, mode)}</option>)}
          </select>
        </Field>
      </div>
      {draft.parser_key === "structured" ? (
        <div className="field-grid">
          <Field label="الگوی واریز" help={{ title: "الگوی ساخت‌یافته", text: "متن ثابت واریز با جای‌خالی‌های {account} {amount} {date} {time}؛ عبارت «واریز» لازم است و برداشت/خرید/رمز مجاز نیست." }}>
            <textarea dir="rtl" rows={3} maxLength={1000} value={draft.template} onChange={(e) => setDraft({ ...draft, template: e.target.value })} />
          </Field>
          <Field label="واحد مبلغ">
            <select value={draft.unit} onChange={(e) => setDraft({ ...draft, unit: e.target.value })}>
              <option value="RIAL">ریال</option>
              <option value="TOMAN">تومان</option>
            </select>
          </Field>
        </div>
      ) : null}
      {current?.suspended ? (
        <label className="check"><input type="checkbox" checked={draft.recover} onChange={(e) => setDraft({ ...draft, recover: e.target.checked })} /> بازیابی الگوی خواندن پیامک معلق (پس از بررسی پیامک‌های ناشناخته)</label>
      ) : null}
      {archived ? <Notice tone="warn">این الگوی خواندن پیامک بایگانی است؛ ذخیرهٔ دوباره آن را برمی‌گرداند، ولی فقط در حالت «آزمایشی» یا «خاموش».</Notice> : null}
      {autoBlocked ? <Notice tone="warn">قالب جدید، تغییرکرده یا بایگانی‌شده را ابتدا در حالت «آزمایشی» ذخیره کنید.</Notice> : null}
      {action.error && !confirm ? <Notice>{action.error}</Notice> : null}
      <div className="row">
        <button type="button" className="btn sm" disabled={autoBlocked || action.busy || (draft.parser_key === "structured" && !draft.template.trim())} onClick={() => setConfirm(true)}>
          ذخیرهٔ الگوی خواندن پیامک
        </button>
      </div>
      {confirm ? (
        <ConfirmDialog
          title={`الگوی خواندن پیامک ${bank.name}`}
          summary={draft.mode === "AUTO" ? "پیامک‌های واریز این بانک از این پس می‌توانند سفارش را به‌صورت خودکار تسویه کنند." : `حالت «${label(PARSER_MODE, draft.mode)}» هیچ سفارشی را خودکار تسویه نمی‌کند.`}
          confirmLabel="ذخیره"
          danger={draft.mode === "AUTO"}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirm(false); action.clear(); }}
        />
      ) : null}
    </div>
  );
}

function SenderForm({ banks, onDone }: { banks: ParserBank[]; onDone: () => void }) {
  const action = useAction();
  const [sender, setSender] = useState("");
  const [bank, setBank] = useState(banks[0]?.id ?? "");
  const [test, setTest] = useState(false);
  const submit = async () => {
    if (!sender.trim() || !bank) return;
    const result = await action.run("POST", "/api/admin/payments/senders", { sender: sender.trim(), bank_id: bank, is_test: test, enabled: true });
    if (result.ok) {
      setSender("");
      onDone();
    }
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <h2>افزودن فرستندهٔ پیامک</h2>
      <div className="field-grid">
        <Field label="شماره یا نام فرستنده"><input dir="ltr" value={sender} maxLength={200} onChange={(e) => setSender(e.target.value)} /></Field>
        <Field label="بانک">
          <select value={bank} onChange={(e) => setBank(e.target.value)}>
            {banks.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </Field>
      </div>
      <label className="check">
        <input type="checkbox" checked={test} onChange={(e) => setTest(e.target.checked)} /> فرستندهٔ آزمایشی
        <HelpTip title="فرستندهٔ آزمایشی" text="پیامک فرستندهٔ آزمایشی فقط برای تست قالب است و هرگز سفارشی را تسویه نمی‌کند. نوع فرستنده بعداً قابل تغییر نیست." />
      </label>
      {action.error ? <Notice>{action.error}</Notice> : null}
      <div className="row"><button type="submit" className="btn sm" disabled={!sender.trim() || !bank || action.busy}>افزودن</button></div>
    </form>
  );
}

function SenderToggle({ sender, onDone }: { sender: Sender; onDone: () => void }) {
  const action = useAction();
  const [confirm, setConfirm] = useState(false);
  const toggle = async () => {
    const result = await action.run("POST", "/api/admin/payments/senders", {
      sender: sender.identity, bank_id: sender.bank_id, is_test: sender.is_test, enabled: !sender.enabled,
    });
    if (result.ok) {
      setConfirm(false);
      onDone();
    }
  };
  return (
    <>
      <button type="button" className={`btn sm${sender.enabled ? " risk" : " ghost"}`} disabled={action.busy} onClick={() => { action.clear(); setConfirm(true); }}>
        {sender.enabled ? "غیرفعال‌سازی" : "فعال‌سازی"}
      </button>
      {confirm ? (
        <ConfirmDialog
          title={sender.enabled ? "غیرفعال‌سازی فرستنده" : "فعال‌سازی فرستنده"}
          summary={sender.enabled ? `پیامک‌های «${sender.identity}» دیگر پردازش مالی نمی‌شوند و فقط نگهداری می‌شوند.` : `پیامک‌های «${sender.identity}» دوباره برای تطبیق پرداخت استفاده می‌شوند.`}
          confirmLabel={sender.enabled ? "غیرفعال شود" : "فعال شود"}
          danger={sender.enabled}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void toggle()}
          onCancel={() => setConfirm(false)}
        />
      ) : null}
    </>
  );
}

function Parsers() {
  const can = useCan();
  const banks = useLoad<ParserBank[]>("/api/admin/payments/parsers");
  const senders = useLoad<Sender[]>("/api/admin/payments/senders");
  const manage = can("parsers.manage");
  const [open, setOpen] = useState<string | null>(null);
  const [removing, setRemoving] = useState<ParserBank | null>(null);
  const bankName = (id: string) => banks.data?.find((bank) => bank.id === id)?.name ?? "—";
  return (
    <LoadGate status={banks.status === "ready" && !banks.data ? "loading" : banks.status} onRetry={banks.reload}>
      <div className="stack">
        {banks.data?.length === 0 ? <StateCard title="بانکی ثبت نشده" text="ابتدا در «بانک‌ها و کارت‌ها» بانک اضافه کنید." /> : null}
        {banks.data?.length ? (
          <Region title="الگوی خواندن پیامک هر بانک">
            <Ledger label="الگوهای خواندن پیامک">
              {banks.data.map((bank) => (
                <Row
                  key={bank.id}
                  tone={bank.parser && !bank.parser.archived_at ? undefined : "quiet"}
                  lead={<Icon name="bank" size={18} />}
                  title={bank.name}
                  status={
                    bank.parser?.archived_at ? (
                      <Pill>الگوی خواندن پیامک بایگانی‌شده (خاموش)</Pill>
                    ) : bank.parser ? (
                      <Pill tone={bank.parser.suspended ? "bad" : bank.parser.mode === "AUTO" ? "good" : "neutral"}>
                        {label(PARSER_KEYS, bank.parser.parser_key)} · {bank.parser.suspended ? "معلق به‌دلیل پیامک‌های ناشناخته" : label(PARSER_MODE, bank.parser.mode)}
                      </Pill>
                    ) : <Pill>تنظیم نشده</Pill>
                  }
                  trail={
                    manage ? (
                      open === bank.id ? <div className="stack" style={{ width: "100%" }}><ParserForm bank={bank} onDone={() => { setOpen(null); banks.reload(); }} /></div> : (
                        <>
                          <button type="button" className="btn ghost sm" onClick={() => setOpen(bank.id)}>{bank.parser?.archived_at ? "بازیابی الگوی خواندن پیامک" : "تنظیم الگوی خواندن پیامک"}</button>
                          {bank.parser && !bank.parser.archived_at ? (
                            <button type="button" className="btn sm risk" onClick={() => setRemoving(bank)}>حذف الگوی خواندن پیامک</button>
                          ) : null}
                        </>
                      )
                    ) : null
                  }
                />
              ))}
            </Ledger>
          </Region>
        ) : null}
        {removing ? (
          <RemoveDialog
            title={`حذف الگوی خواندن پیامک ${removing.name}`}
            subject={`الگوی خواندن پیامک بانک ${removing.name}`}
            planPath={`/api/admin/payments/banks/${removing.id}/parser/removal`}
            removePath={`/api/admin/payments/banks/${removing.id}/parser/remove`}
            onDone={() => { setRemoving(null); banks.reload(); senders.reload(); }}
            onCancel={() => setRemoving(null)}
          />
        ) : null}
        {manage && banks.data?.length ? <SenderForm banks={banks.data.filter((bank) => bank.parser)} onDone={senders.reload} /> : null}
        <Region title="فرستنده‌های مجاز">
          {senders.status === "error" ? <Notice>دریافت فرستنده‌ها ممکن نبود.</Notice> : null}
          {senders.data?.length === 0 ? <EmptyLine glyph="dot">فرستنده‌ای ثبت نشده است.</EmptyLine> : null}
          {senders.data?.length ? (
            <Ledger label="فرستنده‌های مجاز">
              {senders.data.map((sender) => (
                <Row
                  key={sender.id}
                  tone={sender.enabled ? undefined : "quiet"}
                  lead={<Icon name="sms" size={18} />}
                  title={<bdi dir="ltr">{sender.identity}</bdi>}
                  sub={bankName(sender.bank_id)}
                  status={
                    <>
                      {sender.is_test ? <Pill>آزمایشی</Pill> : null}
                      <Pill tone={sender.enabled ? "good" : "neutral"}>{sender.enabled ? "فعال" : "غیرفعال"}</Pill>
                    </>
                  }
                  trail={manage ? <SenderToggle sender={sender} onDone={senders.reload} /> : null}
                />
              ))}
            </Ledger>
          ) : null}
        </Region>
      </div>
    </LoadGate>
  );
}

export default function Sms() {
  const [tab, setTab] = usePersistedState<Tab>("sms-tab", "events");
  return (
    <>
      <Masthead
        title="پیامک بانکی"
        help={{ title: "پیامک بانکی", text: "گوشی دریافت پیامک، قالب‌های بانک و پیامک‌های دریافتی. فقط پیامک «واریز» واقعی می‌تواند پرداخت را تأیید کند؛ برداشت، خرید، رمز پویا، موجودی و پیامک آزمایشی هرگز اثر مالی ندارند." }}
        lede="پیامک‌های دریافتی و نتیجهٔ پردازش آن‌ها، گوشی‌های گیرنده و اتصالشان به کارت‌ها، و قالب‌ها و فرستنده‌های هر بانک."
      />
      <Tabs tabs={[["events", "پیامک‌های دریافتی"], ["devices", "گوشی‌ها"], ["parsers", "قالب‌ها و فرستنده‌ها"]] as const} value={tab} onChange={setTab} />
      {tab === "events" ? <Events /> : tab === "devices" ? <Devices /> : <Parsers />}
    </>
  );
}
