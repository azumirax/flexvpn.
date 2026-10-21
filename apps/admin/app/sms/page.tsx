"use client";

import Link from "next/link";
import { useState } from "react";

import { Money, Tabs, useCan, type Paged } from "../../components/finance";
import { useAction, useLoad, usePersistedState } from "../../components/hooks";
import { Panel } from "../../components/layers";
import { useDirtyGuard } from "../../components/studio";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice, Pager, StateCard } from "../../components/ui";
import {
  CONNECTIVITY, DESTINATION_KIND, HEALTH_CHECKS, PARSER_KEYS, PARSER_MODE, PING_STATUS, SMS_CATEGORY, SMS_OUTCOMES, connectivityTone, pageQuery,
} from "../../lib/finance";
import { dateTime, label, tehranTime } from "../../lib/format";
import { normalizeDigits, positiveInt } from "../../lib/money";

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
}
interface Device {
  id: string;
  label: string;
  external_id: string;
  enabled: boolean;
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
  if (key === "battery:level") return `${check.value.toLocaleString("fa-IR")}٪`;
  if (key === "battery:charging") return check.value & 1 ? "در حال شارژ" : "بدون شارژ";
  if (key === "connection:status") return check.value ? "وصل" : "قطع";
  if (key === "messages:failed") return check.value.toLocaleString("fa-IR");
  return label(PING_STATUS, check.status);
}

function seconds(value: number | null): string {
  return value === null ? "—" : `${value.toLocaleString("fa-IR")} ثانیه`;
}
interface ParserBank {
  id: string;
  name: string;
  is_active: boolean;
  parser: { parser_key: string; mode: string; suspended: boolean; profile: { template: string; unit: string } | null; activated_at: string } | null;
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
}
type Tab = "events" | "devices" | "parsers";

function Events() {
  const [view, setView] = usePersistedState("sms-events", { kind: "production", outcome: "", page: 1 });
  const { status, data, reload } = useLoad<Paged<SmsRow>>(
    `/api/admin/payments/sms?${pageQuery(view.page, { kind: view.kind, outcome: view.outcome })}`,
  );
  return (
    <>
      <div className="card filters">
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
      </div>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.items.length === 0 ? (
          <StateCard title="پیامکی پیدا نشد" />
        ) : data ? (
          <section className="card list">
            <ul>
              {data.items.map((sms) => (
                <li key={sms.id} className="row-item">
                  <Link className="item-link" href={`/sms/${sms.id}`}>
                    <strong>{sms.amount_rial !== null ? <Money rial={sms.amount_rial} /> : label(SMS_CATEGORY, sms.category ?? "UNKNOWN")}</strong>
                    <span className="muted">{sms.device_label} · {dateTime(sms.device_received_at ?? sms.ingested_at)}</span>
                  </Link>
                  <span className="row">
                    <Badge tone={sms.category === "CREDIT" ? "good" : "neutral"}>{label(SMS_CATEGORY, sms.category ?? "UNKNOWN")}</Badge>
                    {sms.is_test ? <Badge>آزمایشی</Badge> : null}
                  </span>
                  <span>{label(SMS_OUTCOMES, sms.outcome)}</span>
                  <span className="muted">{label(PARSER_MODE, sms.mode)}</span>
                </li>
              ))}
            </ul>
            <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={(page) => setView({ ...view, page })} />
          </section>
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
          help={{ title: "کلید امضا", text: "کلید تصادفی ۳۲ کاراکتر یا بیشتر که در برنامهٔ گوشی هم وارد شده است. پس از ذخیره هرگز نمایش داده نمی‌شود.", warning: "تغییر کلید یا ویرایش گوشی، آن را تا اتصال دوباره آفلاین می‌کند." }}
        >
          <input dir="ltr" type="password" autoComplete="new-password" value={key} maxLength={512} onChange={(e) => setKey(e.target.value)} />
        </Field>
      </div>
      <label className="check"><input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> فعال</label>
      {key && key.length < 32 ? <Notice tone="warn">کلید باید حداقل ۳۲ کاراکتر باشد.</Notice> : null}
      {action.error ? <Notice>{action.error}</Notice> : null}
      <div className="row">
        <button type="submit" className="button small" disabled={!valid || action.busy}>ذخیره</button>
        <button type="button" className="button ghost small" onClick={onCancel}>انصراف</button>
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
        <Field label="شمارهٔ سیم‌کارت (از ۱)"><input dir="ltr" inputMode="numeric" value={sim} onChange={(e) => setSim(e.target.value)} /></Field>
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
        <button type="submit" className="button small" disabled={!valid || action.busy}>ذخیره</button>
        <button type="button" className="button ghost small" onClick={onCancel}>انصراف</button>
      </div>
    </form>
  );
}

// Every mapping, enabled or not, targeted by its own ID; the account is never asked again.
function Mappings({ manage, onChanged }: { manage: boolean; onChanged: () => void }) {
  const can = useCan();
  const mappings = useLoad<Mapping[]>("/api/admin/payments/mappings");
  const action = useAction();
  const [target, setTarget] = useState<Mapping | null>(null);
  const toggle = async () => {
    if (!target) return;
    const result = await action.run("POST", `/api/admin/payments/mappings/${target.id}/state`, {
      enabled: !target.enabled, expected_enabled: target.enabled,
    });
    if (result.ok || result.reason === "conflict") {
      setTarget(null);
      mappings.reload();
      onChanged();
    }
  };
  return (
    <section className="card stack">
      <h2>
        اتصال‌های پیامک <HelpTip title="اتصال‌ها" text="هر ردیف یک اتصال «گوشی + سیم‌کارت + حساب» به یک کارت است. اتصال غیرفعال هیچ پیامکی را به آن کارت وصل نمی‌کند؛ سابقه حذف نمی‌شود." />
      </h2>
      <LoadGate status={mappings.status === "ready" && !mappings.data ? "loading" : mappings.status} onRetry={mappings.reload}>
        {mappings.data?.length === 0 ? <p className="muted">اتصالی ثبت نشده است.</p> : null}
        <ul className="list-plain">
          {mappings.data?.map((item) => (
            <li key={item.id} className="row">
              <span>{item.device_label} · سیم {item.sim_number.toLocaleString("fa-IR")} · {item.bank_name} · {label(DESTINATION_KIND, item.destination_kind)} <span dir="ltr">{item.number_masked ?? "—"}</span></span>
              <Badge tone={item.enabled ? "good" : "neutral"}>{item.enabled ? "اتصال پیامک فعال" : "اتصال پیامک غیرفعال"}</Badge>
              {item.enabled ? <Badge tone={item.effective_mode === "AUTO" ? "good" : "neutral"}>حالت مؤثر: {label(PARSER_MODE, item.effective_mode)}</Badge> : null}
              {/* #43: the card's own state, never merged with the mapping's. */}
              {!item.destination_active || !item.payment_eligible ? (
                <Badge tone="warn">{item.destination_active ? "کارت برای پرداخت جدید غیرفعال است" : "کارت برای پرداخت جدید بایگانی شده است"}</Badge>
              ) : null}
              {(!item.destination_active || !item.payment_eligible) && can("payments.manage") ? (
                <Link className="button ghost small" href={`/banks#destination-${item.destination_id}`}>بازیابی همین کارت</Link>
              ) : null}
              {item.ambiguous ? <Badge tone="bad">چند اتصال فعال برای یک حساب و سیم‌کارت</Badge> : null}
              {manage ? (
                <button type="button" className={`button ghost small${item.enabled ? " danger" : ""}`} onClick={() => { action.clear(); setTarget(item); }}>
                  {item.enabled ? "غیرفعال‌سازی" : "فعال‌سازی دوباره"}
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      </LoadGate>
      {target ? (
        <ConfirmDialog
          title={target.enabled ? "غیرفعال‌سازی اتصال پیامک" : "فعال‌سازی دوبارهٔ اتصال پیامک"}
          summary={`${target.device_label} · سیم ${target.sim_number.toLocaleString("fa-IR")} · ${target.bank_name} ${target.number_masked ?? ""}: ${target.enabled ? "پیامک‌های این حساب دیگر به این کارت وصل نمی‌شوند و پرداخت‌های آن به بررسی دستی می‌روند." : "پیامک‌های این حساب دوباره برای تطبیق خودکار این کارت استفاده می‌شوند."}${!target.enabled && !target.destination_active ? " کارت همچنان بایگانی می‌ماند؛ برای پرداخت جدید باید جداگانه در «بانک‌ها و کارت‌ها» بازیابی شود." : ""}`}
          confirmLabel={target.enabled ? "غیرفعال شود" : "فعال شود"}
          danger={target.enabled}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void toggle()}
          onCancel={() => setTarget(null)}
        />
      ) : null}
    </section>
  );
}

function Devices() {
  const can = useCan();
  const devices = useLoad<Device[]>("/api/admin/payments/devices");
  const banks = useLoad<ParserBank[]>("/api/admin/payments/parsers");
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
  return (
    <>
      <div className="card row">
        <button type="button" className="button ghost small" disabled={devices.status === "loading"} onClick={() => { devices.reload(); setRefreshed(new Date().toISOString()); }}>
          تازه‌سازی وضعیت اتصال
        </button>
        <span className="muted">
          مشاهدهٔ سرور: {tehranTime(observed)} · تازه‌سازی صفحه: {tehranTime(refreshed)} (وقت تهران). این دکمه از گوشی Ping تازه نمی‌خواهد؛ آخرین وضعیت ثبت‌شده در سرور را می‌خواند.
        </span>
      </div>
      {manage && editing === null && !mapping ? (
        <div className="row">
          <button type="button" className="button small" onClick={() => setEditing("new")}>افزودن گوشی</button>
          {devices.data?.length && banks.data?.some((bank) => bank.destinations.length) ? (
            <button type="button" className="button ghost small" onClick={() => setMapping(true)}>اتصال مقصد به گوشی</button>
          ) : null}
        </div>
      ) : null}
      {editing ? (
        <Panel onClose={() => setEditing(null)}>
          <DeviceForm key={editing === "new" ? "new" : editing.id} device={editing === "new" ? undefined : editing} onDone={done} onCancel={() => setEditing(null)} />
        </Panel>
      ) : null}
      {mapping && devices.data && banks.data ? (
        <Panel onClose={() => setMapping(false)}>
          <MappingForm devices={devices.data} banks={banks.data} onDone={done} onCancel={() => setMapping(false)} />
        </Panel>
      ) : null}
      <LoadGate status={devices.status === "ready" && !devices.data ? "loading" : devices.status} onRetry={devices.reload}>
        {devices.data && devices.data.length === 0 ? (
          <StateCard title="گوشی پیامکی ثبت نشده" text="بدون گوشی متصل، همهٔ پرداخت‌ها به بررسی دستی می‌روند." />
        ) : (
          <div className="stack">
            {devices.data?.map((device) => (
              <section key={device.id} className="card stack">
                <div className="section-head">
                  <h2>{device.label}</h2>
                  <Badge tone={connectivityTone(device.connectivity)}>{label(CONNECTIVITY, device.connectivity)}</Badge>
                </div>
                <dl className="facts">
                  <dt>آخرین ارتباط احرازشده</dt>
                  <dd>{tehranTime(device.contact_at)}{device.contact_age_seconds !== null ? ` (${seconds(device.contact_age_seconds)} پیش)` : ""}</dd>
                  <dt>آخرین Ping دریافتی</dt>
                  <dd>{tehranTime(device.last_ping_received_at)}{device.ping_status ? ` · گزارش گوشی: ${label(PING_STATUS, device.ping_status)}` : ""}</dd>
                  <dt>بازهٔ مشاهده‌شدهٔ Ping</dt><dd>{seconds(device.observed_interval_seconds)}</dd>
                  <dt>آستانه‌ها</dt><dd>مشکوک پس از {seconds(device.suspect_after_seconds)}، قطع استنباطی پس از {seconds(device.offline_after_seconds)}</dd>
                  <dt>آخرین پیامک</dt><dd>{tehranTime(device.last_sms)}</dd>
                  <dt>آخرین اجرای برنامه</dt><dd>{tehranTime(device.last_app_start)}</dd>
                </dl>
                {device.observed_interval_seconds !== null && device.observed_interval_seconds * 2 + 25 > device.offline_after_seconds ? (
                  <Notice tone="warn">آستانهٔ قطع استنباطی برای بازهٔ Ping این گوشی کوتاه است و ممکن است تأخیر کوتاه شبکه قطع نشان داده شود؛ در «تنظیمات مالی» آن را بیشتر کنید.</Notice>
                ) : null}
                {device.health_checks && Object.keys(device.health_checks).length ? (
                  <div className="row">
                    {Object.entries(device.health_checks).map(([key, check]) => (
                      <Badge key={key} tone={check.status === "pass" ? "neutral" : check.status === "warn" ? "warn" : "bad"}>
                        {label(HEALTH_CHECKS, key)}: {checkValue(key, check)}
                      </Badge>
                    ))}
                  </div>
                ) : null}
                {device.incident ? (
                  <Notice tone={device.incident.state === "OFFLINE" ? "bad" : "warn"}>
                    {device.incident.state === "OFFLINE" ? "دورهٔ قطع باز است" : "ارتباط برگشته و تا ۶۰ دقیقه پایداری زیر نظر است"}
                    {` · قطع‌ها: ${device.incident.outage_count.toLocaleString("fa-IR")} · آخرین ارتباط پیش از قطع: ${tehranTime(device.incident.last_contact_before_at)} · قطع استنباطی از: ${tehranTime(device.incident.last_offline_at)}`}
                    {device.incident.last_resumed_at ? ` · ارتباط دوباره: ${tehranTime(device.incident.last_resumed_at)}` : ""}
                    {device.incident.stable_at ? ` · بسته‌شدن دوره در صورت پایداری: ${tehranTime(device.incident.stable_at)}` : ""}
                  </Notice>
                ) : null}
                <p className="muted">وضعیت اتصال فقط گزارش است: تأیید خودکار پرداخت به آن وابسته نیست و پیامک امضاشده از گوشی فعال، با همهٔ کنترل‌های خودش بررسی می‌شود.</p>
                {device.destinations.length ? (
                  <ul className="list-plain">
                    {device.destinations.map((d) => (
                      <li key={`${d.destination_id}-${d.sim_number}`} className="row">
                        <span>{bankName(d.bank_id)} · سیم {d.sim_number.toLocaleString("fa-IR")}</span>
                        <Badge tone={d.effective_mode === "AUTO" ? "good" : "neutral"}>حالت مؤثر: {label(PARSER_MODE, d.effective_mode)}</Badge>
                      </li>
                    ))}
                  </ul>
                ) : <p className="muted">به هیچ مقصد واریزی وصل نیست.</p>}
                {manage ? <div className="row"><button type="button" className="button ghost small" onClick={() => setEditing(device)}>ویرایش</button></div> : null}
              </section>
            ))}
          </div>
        )}
      </LoadGate>
      <Mappings key={mapping ? "editing" : "list"} manage={manage} onChanged={devices.reload} />
    </>
  );
}

function ParserForm({ bank, onDone }: { bank: ParserBank; onDone: () => void }) {
  const action = useAction();
  const current = bank.parser;
  const [draft, setDraft] = useState({
    parser_key: current?.parser_key ?? "mellat",
    mode: current?.mode ?? "SHADOW",
    template: current?.profile?.template ?? "",
    unit: current?.profile?.unit ?? "RIAL",
    recover: false,
  });
  const [confirm, setConfirm] = useState(false);
  const changed = !current || current.parser_key !== draft.parser_key || (draft.parser_key === "structured" && current.profile?.template !== draft.template);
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
          help={{ title: "حالت تحلیل‌گر", text: "خاموش: پیامک نادیده گرفته می‌شود. آزمایشی: فقط نتیجه ثبت می‌شود و هیچ اثر مالی ندارد. خودکار: واریز دقیق و بدون ابهام، سفارش را تسویه می‌کند.", warning: "قالب جدید یا تغییرکرده ابتدا باید در حالت آزمایشی اجرا شود." }}
        >
          <select value={draft.mode} onChange={(e) => setDraft({ ...draft, mode: e.target.value })}>
            {["OFF", "SHADOW", "AUTO"].map((mode) => <option key={mode} value={mode}>{label(PARSER_MODE, mode)}</option>)}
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
        <label className="check"><input type="checkbox" checked={draft.recover} onChange={(e) => setDraft({ ...draft, recover: e.target.checked })} /> بازیابی تحلیل‌گر معلق (پس از بررسی پیامک‌های ناشناخته)</label>
      ) : null}
      {autoBlocked ? <Notice tone="warn">قالب جدید یا تغییرکرده را ابتدا در حالت «آزمایشی» ذخیره کنید.</Notice> : null}
      {action.error && !confirm ? <Notice>{action.error}</Notice> : null}
      <div className="row">
        <button type="button" className="button small" disabled={autoBlocked || action.busy || (draft.parser_key === "structured" && !draft.template.trim())} onClick={() => setConfirm(true)}>
          ذخیرهٔ تحلیل‌گر
        </button>
      </div>
      {confirm ? (
        <ConfirmDialog
          title={`تحلیل‌گر پیامک ${bank.name}`}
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
      <div className="row"><button type="submit" className="button small" disabled={!sender.trim() || !bank || action.busy}>افزودن</button></div>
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
      <button type="button" className={`button ghost small${sender.enabled ? " danger" : ""}`} disabled={action.busy} onClick={() => { action.clear(); setConfirm(true); }}>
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
  const bankName = (id: string) => banks.data?.find((bank) => bank.id === id)?.name ?? "—";
  return (
    <LoadGate status={banks.status === "ready" && !banks.data ? "loading" : banks.status} onRetry={banks.reload}>
      <div className="stack">
        {banks.data?.length === 0 ? <StateCard title="بانکی ثبت نشده" text="ابتدا در «بانک‌ها و کارت‌ها» بانک اضافه کنید." /> : null}
        {banks.data?.map((bank) => (
          <section key={bank.id} className="card stack">
            <div className="section-head">
              <h2>{bank.name}</h2>
              {bank.parser ? (
                <Badge tone={bank.parser.suspended ? "bad" : bank.parser.mode === "AUTO" ? "good" : "neutral"}>
                  {label(PARSER_KEYS, bank.parser.parser_key)} · {bank.parser.suspended ? "معلق به‌دلیل پیامک‌های ناشناخته" : label(PARSER_MODE, bank.parser.mode)}
                </Badge>
              ) : <Badge>تنظیم نشده</Badge>}
            </div>
            {manage ? (
              open === bank.id ? <ParserForm bank={bank} onDone={() => { setOpen(null); banks.reload(); }} /> : (
                <div className="row"><button type="button" className="button ghost small" onClick={() => setOpen(bank.id)}>تنظیم تحلیل‌گر</button></div>
              )
            ) : null}
          </section>
        ))}
        {manage && banks.data?.length ? <SenderForm banks={banks.data} onDone={senders.reload} /> : null}
        <section className="card list">
          <h2>فرستنده‌های مجاز</h2>
          {senders.status === "error" ? <Notice>دریافت فرستنده‌ها ممکن نبود.</Notice> : null}
          {senders.data?.length === 0 ? <p className="muted">فرستنده‌ای ثبت نشده است.</p> : null}
          <ul className="list-plain">
            {senders.data?.map((sender) => (
              <li key={sender.id} className="row">
                <strong dir="ltr">{sender.identity}</strong>
                <span>{bankName(sender.bank_id)}</span>
                {sender.is_test ? <Badge>آزمایشی</Badge> : null}
                <Badge tone={sender.enabled ? "good" : "neutral"}>{sender.enabled ? "فعال" : "غیرفعال"}</Badge>
                {manage ? <SenderToggle sender={sender} onDone={senders.reload} /> : null}
              </li>
            ))}
          </ul>
        </section>
      </div>
    </LoadGate>
  );
}

export default function Sms() {
  const [tab, setTab] = usePersistedState<Tab>("sms-tab", "events");
  return (
    <>
      <h1>
        پیامک بانکی{" "}
        <HelpTip title="پیامک بانکی" text="گوشی دریافت پیامک، قالب‌های بانک و پیامک‌های دریافتی. فقط پیامک «واریز» واقعی می‌تواند پرداخت را تأیید کند؛ برداشت، خرید، رمز پویا، موجودی و پیامک آزمایشی هرگز اثر مالی ندارند." />
      </h1>
      <Tabs tabs={[["events", "پیامک‌های دریافتی"], ["devices", "گوشی‌ها"], ["parsers", "قالب‌ها و فرستنده‌ها"]] as const} value={tab} onChange={setTab} />
      {tab === "events" ? <Events /> : tab === "devices" ? <Devices /> : <Parsers />}
    </>
  );
}
