"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { DotGlyph, EmptyLine, Ledger, Pill, Row } from "../../components/console";
import { useAction, useLoad } from "../../components/hooks";
import { Icon } from "../../components/icons";
import { Panel, Sheet } from "../../components/layers";
import { CutoverHolds, EndpointDialog, PlanCopyDialog, PrimaryDialog, type CutoverConnection } from "../../components/provider-cutover";
import { RemoveDialog, RestoreDialog } from "../../components/remove-dialog";
import { useAdmin } from "../../components/session";
import { useDirtyGuard } from "../../components/studio";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice } from "../../components/ui";
import { dateTime, isStale, label } from "../../lib/format";
import { nonNegativeInt } from "../../lib/money";
import { archivePhrase, capabilityLabel, compatDetail, compatibilityHeadline, connectionPayload, connectionProblem, connectionState, groupsSnapshot, readStatus, setupSteps, writeStatus, type Compatibility, type ConnectionForm, type SecretSlot } from "../../lib/providers";

type Connection = CutoverConnection;
interface Operation { id: string; subscription_id: string; operation_type: string; status: string; created_at: string; error_code: string | null }

const OPERATION_TYPES: Record<string, string> = { provision: "ساخت سرویس", renew: "تمدید", disable: "غیرفعال‌سازی", enable: "فعال‌سازی", rotate_link: "تعویض لینک" };
interface Group { id: string; provider_connection_id: string; external_id: string; name: string; enabled: boolean; verified_at: string | null }
interface Profile { id: string; label: string; enabled: boolean; provider_connection_id: string; provider_group_id: string | null; display_order: number }

function host(endpoint: string): string {
  try {
    return new URL(endpoint).host;
  } catch {
    return "—";
  }
}

type ConnectionAction = "endpoint" | "primary" | "copy" | "remove" | "restore";

// Issue #83: what this connection's panel was last observed to support. The version is metadata;
// each read is judged by its own validated response. Writes are sent normally; only a capability
// with a real recorded failure on this panel is held, and only its own plans stop selling.
function CompatibilityPanel({ connection, view, canManage, onChecked }: { connection: Connection; view: Compatibility | undefined; canManage: boolean; onChecked: () => void }) {
  const action = useAction();
  const [clearing, setClearing] = useState<string | null>(null);
  const headline = compatibilityHeadline(view);
  const restricted = (view?.writes ?? []).filter((item) => item.status === "restricted");
  const check = async () => {
    const result = await action.run("POST", `/api/admin/providers/connections/${connection.id}/compatibility/check`, {});
    if (result.ok) onChecked();
  };
  const clear = async (capability: string) => {
    const result = await action.run("POST", `/api/admin/providers/connections/${connection.id}/compatibility/${capability}/clear`, {});
    if (result.ok) { setClearing(null); onChecked(); }
  };
  return (
    <details className="stack" open={restricted.length > 0 || undefined}>
      <summary className="row">
        <strong>بررسی سازگاری API</strong>
        <Badge tone={headline.tone}>{headline.text}</Badge>
        {view?.observed_version ? <span className="muted">نسخهٔ گزارش‌شده: <bdi dir="ltr">{view.observed_version}</bdi></span> : null}
      </summary>
      <div className="row">
        <span className="muted">آخرین تلاش: {dateTime(view?.checked_at)}</span>
        <span className="muted">آخرین بررسی بدون خطا: {dateTime(view?.completed_at)}</span>
        {view?.stale ? <Badge tone="warn">قدیمی</Badge> : null}
        {canManage && connection.enabled ? (
          <button type="button" className="btn ghost sm" onClick={() => void check()} disabled={action.busy} aria-busy={action.busy || undefined}>
            {action.busy ? "در حال بررسی…" : "بررسی سازگاری API"}
          </button>
        ) : null}
        <HelpTip title="بررسی سازگاری API" text="فقط چند درخواست خواندنی (نسخه، صفحهٔ اول گروه‌ها، یک گروه از همان فهرست و در صورت وجود یک حساب ساخته‌شده توسط همین ربات) فرستاده می‌شود؛ هیچ کاربری ساخته یا تغییر داده نمی‌شود و فهرست ذخیره‌شدهٔ گروه‌ها هم تغییر نمی‌کند. بررسی خودکار جداگانه برای هر اتصال، با فاصله و پس از تغییر نسخه یا کلید زودتر انجام می‌شود." />
      </div>
      {view?.version_changed_at ? (
        <Notice tone="warn">نسخهٔ پنل از <bdi dir="ltr">{view.previous_version ?? "—"}</bdi> به <bdi dir="ltr">{view.observed_version ?? "—"}</bdi> تغییر کرد ({dateTime(view.version_changed_at)}). این فقط اطلاع است و خرید و تمدید را متوقف نمی‌کند؛ نتایج قبل از این زمان قدیمی حساب می‌شوند.</Notice>
      ) : null}
      {restricted.length ? (
        <Notice tone="warn">فقط عملیات زیر روی همین پنل پس از خطای واقعی متوقف است؛ درخواست تکراری فرستاده نمی‌شود. سفارش‌های پرداخت‌شده در صف می‌مانند و پول دوباره کسر نمی‌شود؛ سایر عملیات، پلن‌ها و پنل‌ها عادی کار می‌کنند.</Notice>
      ) : null}
      {action.error ? <Notice>{action.error}</Notice> : null}
      <h3>خواندن</h3>
      <ul className="list-plain">
        {(view?.reads ?? []).map((item) => (
          <li key={item.capability} className="row">
            <span>{capabilityLabel(item.capability)}</span>
            <Badge tone={readStatus(item.status).tone}>{readStatus(item.status).text}</Badge>
            {compatDetail(item.error_code) ? <span className="muted">{compatDetail(item.error_code)}</span> : null}
            {item.checked_at ? <span className="muted">تلاش: {dateTime(item.checked_at)}</span> : null}
            {item.last_success_at ? <span className="muted">موفق: {dateTime(item.last_success_at)}</span> : null}
          </li>
        ))}
      </ul>
      <h3>نوشتن</h3>
      <ul className="list-plain">
        {(view?.writes ?? []).map((item) => (
          <li key={item.capability} className="stack">
            <span className="row">
              <span>{capabilityLabel(item.capability)}</span>
              <Badge tone={writeStatus(item.status).tone}>{writeStatus(item.status).text}</Badge>
              {item.status === "restricted" && compatDetail(item.error_code) ? <span className="muted">{compatDetail(item.error_code)}</span> : null}
              {item.restricted_at ? <span className="muted">از: {dateTime(item.restricted_at)}</span> : null}
              {item.last_success_at ? <span className="muted">موفق: {dateTime(item.last_success_at)}</span> : null}
              {canManage && item.status === "restricted" ? <button type="button" className="btn ghost sm" onClick={() => setClearing(item.capability)}>رفع محدودیت</button> : null}
            </span>
            {item.status === "restricted" && item.restricted_plans.length ? <span className="muted">پلن مشکل‌دار: {item.restricted_plans.join("، ")} (سایر پلن‌های همان گروه فروخته می‌شوند)</span> : null}
            {item.blocked_plans.length ? <span className="muted">فروش این پلن‌ها روی این پنل متوقف است: {item.blocked_plans.join("، ")}</span> : null}
          </li>
        ))}
      </ul>
      <p className="muted">نسخهٔ پنل هیچ عملیاتی را متوقف نمی‌کند. هر عملیات نوشتنی با محافظ‌های همیشگی (شناسهٔ ثابت، قفل، جلوگیری از تکرار و بررسی نتیجه با خواندن دوباره) انجام می‌شود و فقط خطای واقعی همان عملیات روی همین پنل آن را موقتاً متوقف می‌کند.</p>
      {clearing ? (
        <ConfirmDialog
          title={`رفع محدودیت «${capabilityLabel(clearing)}»`}
          summary="اکنون درخواستی به پنل فرستاده نمی‌شود؛ عملیات بعدی یک بار عادی تلاش می‌شود. اگر پنل دوباره رد کند چیزی ساخته یا تغییر داده نمی‌شود و همین عملیات دوباره متوقف می‌شود."
          confirmLabel="رفع محدودیت"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void clear(clearing)}
          onCancel={() => { setClearing(null); action.clear(); }}
        />
      ) : null}
    </details>
  );
}

function GroupsBlock({ connection, groups, compat, canManage, onRefreshed, onEdit, onAction }: { connection: Connection; groups: Group[]; compat: Compatibility | undefined; canManage: boolean; onRefreshed: () => void; onEdit: () => void; onAction: (action: ConnectionAction) => void }) {
  const action = useAction();
  const snapshot = groupsSnapshot(compat);
  const removed = compat?.removed_groups ?? [];
  const removedIds = new Set(removed.map((group) => group.id));
  const active = groups.filter((group) => !removedIds.has(group.id));
  // Before the first recorded sync (older data), fall back to the newest stored verification.
  const latest = snapshot.refreshedAt ?? active.map((group) => group.verified_at).filter(Boolean).sort().at(-1) ?? null;
  const syncError = compat?.sync.error_code ?? null;
  const refresh = async () => {
    await action.run("POST", `/api/admin/providers/connections/${connection.id}/groups/refresh`, {});
    // A failed sync is recorded with its own time and error; reload either way so the stored state is labeled.
    onRefreshed();
  };
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>{connection.name}</h2>
        <span className="row">
          <Badge tone={connectionState(connection.state).tone}>{connectionState(connection.state).text}</Badge>
          {connection.slot ? <Badge>اسلات کلید {connection.slot.toLocaleString("fa-IR-u-nu-latn")}{connection.slot_configured ? "" : " (تنظیم‌نشده روی سرور)"}</Badge> : null}
          {canManage && !connection.archived_at ? <button type="button" className="btn ghost sm" onClick={onEdit}>ویرایش اتصال</button> : null}
        </span>
      </div>
      <p className="muted" dir="ltr">{host(connection.endpoint)}</p>
      {connection.services ? <p className="muted">{connection.services.toLocaleString("fa-IR-u-nu-latn")} سرویس مشتری روی این پنل</p> : null}
      {connection.state === "legacy" ? <Notice tone="warn">این پنل دیگر سرویس جدید نمی‌گیرد و سرویس‌هایش تمدید نمی‌شوند؛ لینک، مصرف و مدیریت مجاز سرویس‌های فعلی‌اش از ربات ادامه دارد.</Notice> : null}
      {connection.slot_origin_mismatch ? (
        <Notice tone="warn">آدرس پنل در تنظیمات سرور با این اتصال یکی نیست؛ تا «تغییر آدرس پنل» انجام نشود مدیریت سرویس‌ها از ربات خطا می‌دهد (VPN مشتریان قطع نمی‌شود).</Notice>
      ) : null}
      {canManage ? (
        <div className="row">
          {connection.archived_at ? (
            <button type="button" className="btn ghost sm" onClick={() => onAction("restore")}>بازیابی</button>
          ) : (
            <>
              {connection.enabled ? <button type="button" className="btn ghost sm" onClick={() => onAction("endpoint")}>تغییر آدرس پنل</button> : null}
              {connection.enabled && !connection.new_services ? <button type="button" className="btn sm" onClick={() => onAction("primary")}>انتخاب برای سرویس‌های جدید</button> : null}
              {connection.enabled ? <button type="button" className="btn ghost sm" onClick={() => onAction("copy")}>کپی پلن‌ها به این پنل</button> : null}
              <button type="button" className="btn sm risk" onClick={() => onAction("remove")}>حذف</button>
            </>
          )}
        </div>
      ) : null}
      {connection.enabled && !connection.archived_at ? <CompatibilityPanel connection={connection} view={compat} canManage={canManage} onChecked={onRefreshed} /> : null}
      <h3>همگام‌سازی گروه‌ها</h3>
      <div className="row">
        <span className="muted">آخرین همگام‌سازی کامل و موفق: {dateTime(latest)} {isStale(latest) ? <Badge tone="warn">قدیمی</Badge> : null}</span>
        {snapshot.attemptAt ? <span className="muted">آخرین تلاش: {dateTime(snapshot.attemptAt)}</span> : null}
        {syncError ? <Badge tone="bad">ناموفق</Badge> : null}
        {compat?.sync.count != null && !syncError ? <span className="muted">{compat.sync.count.toLocaleString("fa-IR-u-nu-latn")} گروه در پنل</span> : null}
        {canManage && connection.enabled ? (
          <button type="button" className="btn ghost sm" onClick={() => void refresh()} disabled={action.busy} aria-busy={action.busy || undefined}>
            {action.busy ? "در حال همگام‌سازی…" : "همگام‌سازی گروه‌ها"}
          </button>
        ) : null}
        <HelpTip title="همگام‌سازی گروه‌ها" text="همهٔ صفحه‌های فهرست گروه‌ها از پنل گرفته، اعتبارسنجی و فقط در صورت کامل بودن یک‌جا ذخیره می‌شود. اگر ناموفق باشد گروه‌های ذخیره‌شده دست‌نخورده می‌مانند. گروهی که در همگام‌سازی کامل دیگر نیست از فهرست و انتخابگرها حذف و فقط پلن‌های همان گروه از فروش خارج می‌شوند؛ سابقه، سرویس‌ها و سفارش‌ها حفظ می‌شوند. نسخهٔ پنل فقط ثبت می‌شود." />
      </div>
      {syncError ? <Notice>{compatDetail(syncError) ?? "همگام‌سازی ناموفق بود."} گروه‌های ذخیره‌شده تغییری نکرد.</Notice> : null}
      {action.error ? <Notice>{action.error} داده‌های ذخیره‌شده تغییری نکرد.</Notice> : null}
      {snapshot.note && active.length ? <Notice tone="warn">{snapshot.note}</Notice> : null}
      {!connection.enabled ? <p className="muted">اتصال غیرفعال است؛ برای دریافت گروه‌ها و ساخت سرویس ابتدا آن را فعال کنید.</p> : null}
      <ul className="list-plain">
        {active.map((group) => (
          <li key={group.id} className="row">
            <strong>{group.name}</strong>
            <span className="muted" dir="ltr">#{group.external_id}</span>
            <Badge tone={group.enabled ? (snapshot.confirmed ? "good" : "neutral") : "warn"}>{group.enabled ? (snapshot.confirmed ? "فعال" : "فعال (ذخیره‌شده، تأییدنشده)") : "غیرفعال در پنل"}</Badge>
          </li>
        ))}
      </ul>
      {active.length === 0 ? <p className="muted">{snapshot.confirmed ? "پنل هیچ گروهی برای این کلید برنگرداند." : "هنوز گروهی دریافت نشده است. «همگام‌سازی گروه‌ها» را بزنید."}</p> : null}
      {removed.length ? (
        <details className="stack">
          <summary className="row"><strong>حذف‌شده از پنل</strong><Badge tone="warn">{removed.length.toLocaleString("fa-IR-u-nu-latn")}</Badge></summary>
          <ul className="list-plain">
            {removed.map((group) => (
              <li key={group.id} className="stack">
                <span className="row">
                  <strong>{group.name}</strong>
                  <span className="muted" dir="ltr">#{group.external_id}</span>
                  <span className="muted">از {dateTime(group.removed_at)}</span>
                </span>
                <span className="muted">{group.plans.length ? `دیگر قابل فروش نیست چون این گروه در پنل حذف شده: ${group.plans.join("، ")}` : "پلن فعالی به این گروه وصل نیست."}</span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  );
}

function ConnectionEditor({ initial, others, slots, onSaved, onCancel }: { initial?: Connection; others: Connection[]; slots: SecretSlot[]; onSaved: () => void; onCancel: () => void }) {
  const action = useAction();
  const free = slots.find((slot) => slot.configured && !slot.connection_id) ?? slots[0];
  const [form, setForm] = useState<ConnectionForm>({
    name: initial?.name ?? "PasarGuard",
    endpoint: initial?.endpoint ?? free?.origin ?? "",
    enabled: initial?.enabled ?? true,
    slot: initial?.slot ?? free?.slot ?? 1,
  });
  const [confirming, setConfirming] = useState(false);
  useDirtyGuard(form);
  const problem = connectionProblem(form);
  // Issue #78: one enabled connection per server secret slot (one slot per panel).
  const blocking = form.enabled ? others.find((item) => item.enabled && (item.slot ?? 1) === form.slot) : undefined;
  const chosen = slots.find((slot) => slot.slot === form.slot);
  const changesTarget = Boolean(initial) && (initial?.endpoint !== form.endpoint.trim() || initial?.enabled !== form.enabled);
  const submit = async () => {
    if (problem || blocking) return;
    const result = await action.run("POST", initial ? `/api/admin/providers/connections/${initial.id}/details` : "/api/admin/providers/connections", connectionPayload(form));
    if (result.ok) onSaved();
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); if (!problem && !blocking) setConfirming(true); }}>
      <h2>{initial ? `ویرایش اتصال «${initial.name}»` : "اتصال پنل پاسارگارد"}</h2>
      <p className="muted">
        کلید API در این صفحه وارد نمی‌شود و به مرورگر نمی‌رسد. هر پنل یک اسلات کلید روی سرور دارد که با <code dir="ltr">sudo flexvpn config set-pasarguard --slot N</code> تنظیم می‌شود
        و این اتصال فقط مرجع امن همان اسلات را نگه می‌دارد. نشانی پنل باید دقیقاً همان نشانی ثبت‌شده در سرور باشد. پنل تازه تا «انتخاب برای سرویس‌های جدید» فقط آماده می‌شود و سرویس جدیدی نمی‌سازد.
      </p>
      <div className="field-grid">
        <Field label="اسلات کلید روی سرور">
          <select value={form.slot} disabled={Boolean(initial)} onChange={(e) => {
            const slot = slots.find((item) => item.slot === Number(e.target.value));
            setForm({ ...form, slot: Number(e.target.value), endpoint: slot?.origin ?? form.endpoint });
          }}>
            {slots.map((slot) => (
              <option key={slot.slot} value={slot.slot}>
                اسلات {slot.slot.toLocaleString("fa-IR-u-nu-latn")} — {slot.configured ? (slot.origin ?? "") : "تنظیم‌نشده"}{slot.connection_id && slot.connection_id !== initial?.id ? " (در حال استفاده)" : ""}
              </option>
            ))}
          </select>
        </Field>
        <Field label="نام اتصال"><input value={form.name} maxLength={200} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
        <Field label="نشانی پنل (HTTPS)" help={{ title: "نشانی پنل", text: "نشانی کامل پنل پاسارگارد، مثلاً https://panel.example.com:8443 — بدون نام کاربری، رمز یا پارامتر." }}>
          <input dir="ltr" inputMode="url" autoComplete="off" placeholder="https://panel.example.com:8443" value={form.endpoint} maxLength={2048} onChange={(e) => setForm({ ...form, endpoint: e.target.value })} />
        </Field>
      </div>
      <label className="check"><input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} /> فعال</label>
      {form.endpoint && problem ? <Notice tone="warn">{problem}</Notice> : null}
      {blocking ? <Notice tone="warn">اسلات این کلید را اتصال فعال «{blocking.name}» استفاده می‌کند؛ برای پنل دیگر اسلات دیگری روی سرور تنظیم و انتخاب کنید.</Notice> : null}
      {chosen && !chosen.configured ? <Notice tone="warn">این اسلات روی سرور تنظیم نشده است؛ پیش از استفاده با <code dir="ltr">sudo flexvpn config set-pasarguard --slot {chosen.slot}</code> آن را تنظیم کنید.</Notice> : null}
      {initial ? <p className="muted">نشانی اتصالی که سرویس یا گروه دارد از اینجا تغییر نمی‌کند؛ از «تغییر آدرس پنل» استفاده کنید.</p> : null}
      <div className="row">
        <button type="submit" className="btn sm" disabled={action.busy || Boolean(problem) || Boolean(blocking)}>ذخیره</button>
        <button type="button" className="btn ghost sm" onClick={onCancel}>انصراف</button>
      </div>
      {confirming ? (
        <ConfirmDialog
          title={initial ? "ذخیرهٔ تغییرات اتصال" : "ثبت اتصال پاسارگارد"}
          summary={
            initial && changesTarget
              ? `اتصال «${form.name.trim()}» ${form.enabled ? "به" : "غیرفعال می‌شود؛ نشانی"} ${form.endpoint.trim()} ${form.enabled ? "اشاره می‌کند" : "حفظ می‌شود"}. ساخت، تمدید و همگام‌سازی سرویس‌ها از این پس با همین تنظیم انجام می‌شود؛ پس از ذخیره، گروه‌ها را دوباره بررسی کنید.`
              : `اتصال «${form.name.trim()}» به ${form.endpoint.trim()} ${initial ? "ذخیره" : "ثبت"} می‌شود. ساخت و تغییر کاربران پنل تا فعال‌سازی صریح روی سرور خاموش می‌ماند.`
          }
          confirmLabel="ذخیره"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirming(false); action.clear(); }}
        />
      ) : null}
    </form>
  );
}

function SetupPath({ connections, groups, profiles, canManage, onConnect }: { connections: Connection[]; groups: Group[]; profiles: Profile[]; canManage: boolean; onConnect: () => void }) {
  const steps = setupSteps({ connections, groups, profiles });
  if (steps.every((step) => step.done)) return null;
  const text = {
    connection: "اتصال فعال به پنل پاسارگارد",
    groups: "بررسی اتصال و دریافت گروه‌ها از پنل",
    profile: "پروفایل فعال ساخت سرویس با یک گروه",
  } as const;
  return (
    <section className="card stack" aria-labelledby="setup-path">
      <h2 id="setup-path">مسیر راه‌اندازی سرویس‌دهنده</h2>
      <ol className="list-plain">
        {steps.map((step, index) => (
          <li key={step.key} className="row">
            <Badge tone={step.done ? "good" : "warn"}>{step.done ? "انجام شده" : "لازم"}</Badge>
            <span>{(index + 1).toLocaleString("fa-IR-u-nu-latn")}. {text[step.key]}</span>
          </li>
        ))}
        <li className="row">
          <Badge>بعد</Badge>
          <span>4. انتخاب پروفایل در <Link href="/catalog">نسخهٔ پلن</Link> یا <Link href="/test-offers">پلن تست</Link></span>
        </li>
      </ol>
      {!steps[0].done && canManage ? <div className="row"><button type="button" className="btn sm" onClick={onConnect}>افزودن اتصال</button></div> : null}
    </section>
  );
}

interface OperationEvent { id: string; operation_id: string; status: string; evidence_ref: string | null; error_code: string | null; created_at: string }
const OPERATION_STATUS: Record<string, string> = {
  pending: "در صف", running: "در حال انجام", succeeded: "موفق", failed: "ناموفق", uncertain: "نامطمئن", refunded: "بازپرداخت‌شده",
};
const operationTone = (state: string) => (state === "succeeded" ? "good" : state === "failed" ? "bad" : state === "uncertain" ? "warn" : "neutral");

// G12: one provider operation's own event history (GET providers/operations/{id}/history).
function OperationHistory({ operation, onClose }: { operation: Operation; onClose: () => void }) {
  const history = useLoad<OperationEvent[]>(`/api/admin/providers/operations/${operation.id}/history`);
  return (
    <Sheet open title={`سابقهٔ ${OPERATION_TYPES[operation.operation_type] ?? operation.operation_type}`} onClose={onClose}>
      <LoadGate status={history.status === "ready" && !history.data ? "loading" : history.status} onRetry={history.reload}>
        {history.data?.length === 0 ? <EmptyLine glyph="dot">رویدادی برای این عملیات ثبت نشده است.</EmptyLine> : null}
        {history.data?.length ? (
          <Ledger label="رویدادهای عملیات">
            {history.data.map((event) => (
              <Row
                key={event.id}
                lead={<DotGlyph name={event.status === "succeeded" ? "check" : event.status === "failed" || event.status === "uncertain" ? "alert" : "dot"} size={16} />}
                title={label(OPERATION_STATUS, event.status)}
                sub={<>{dateTime(event.created_at)}{event.error_code ? <> · <code dir="ltr">{event.error_code}</code></> : null}{event.evidence_ref ? <> · شاهد <code dir="ltr">{event.evidence_ref}</code></> : null}</>}
                status={<Pill tone={operationTone(event.status)}>{label(OPERATION_STATUS, event.status)}</Pill>}
              />
            ))}
          </Ledger>
        ) : null}
      </LoadGate>
    </Sheet>
  );
}

function UncertainOperations() {
  const { status, data, reload } = useLoad<Operation[]>("/api/admin/providers/operations?status=uncertain&limit=50");
  const [open, setOpen] = useState<Operation | null>(null);
  return (
    <section className="card list" id="operations" aria-labelledby="ops-title">
      <div className="section-head">
        <h2 id="ops-title">عملیات نامطمئن روی پنل <HelpTip title="عملیات نامطمئن" text="نتیجهٔ این عملیات روی پنل معلوم نیست؛ تا بررسی و تطبیق، تکرار نمی‌شوند و سرویس در همان وضعیت قبلی می‌ماند." /></h2>
        <button type="button" className="btn ghost sm" onClick={reload} disabled={status === "loading"}>تازه‌سازی</button>
      </div>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.length === 0 ? <EmptyLine glyph="check">عملیات نامطمئنی وجود ندارد.</EmptyLine> : (
          <Ledger label="عملیات نامطمئن">
            {data?.map((operation) => (
              <Row
                key={operation.id}
                tone="attention"
                lead={<Icon name="providers" size={18} />}
                title={OPERATION_TYPES[operation.operation_type] ?? operation.operation_type}
                sub={<>{dateTime(operation.created_at)}{operation.error_code ? <> · <code dir="ltr">{operation.error_code}</code></> : null}</>}
                status={<Pill tone={operationTone(operation.status)}>{label(OPERATION_STATUS, operation.status)}</Pill>}
                trail={
                  <>
                    <button type="button" className="btn ghost sm" onClick={() => setOpen(operation)} aria-haspopup="dialog">سابقهٔ رویدادها</button>
                    <Link className="btn quiet sm" href={`/services/${operation.subscription_id}`}>سرویس مربوط</Link>
                  </>
                }
              />
            ))}
          </Ledger>
        )}
      </LoadGate>
      {open ? <OperationHistory operation={open} onClose={() => setOpen(null)} /> : null}
    </section>
  );
}

function ProfileForm({ initial, connections, groups, onSaved, onCancel }: { initial?: Profile; connections: Connection[]; groups: Group[]; onSaved: () => void; onCancel: () => void }) {
  const action = useAction();
  const [form, setForm] = useState({
    label: initial?.label ?? "",
    connection: initial?.provider_connection_id ?? connections[0]?.id ?? "",
    group: initial?.provider_group_id ?? "",
    enabled: initial?.enabled ?? true,
    order: String(initial?.display_order ?? 0),
  });
  const [confirming, setConfirming] = useState(false);
  useDirtyGuard(form);
  // Removed (Issue #83: disabled by the sync) and panel-disabled groups are never offered.
  const available = groups.filter((group) => group.provider_connection_id === form.connection && group.enabled);
  const order = nonNegativeInt(form.order, 1_000_000);
  const chosen = groups.find((group) => group.id === form.group);
  const submit = async () => {
    if (order === null || !form.label.trim() || !form.group) return;
    const body = { label: form.label.trim(), enabled: form.enabled, provider_connection_id: form.connection, provider_group_id: form.group, display_order: order };
    const result = await action.run(initial ? "PUT" : "POST", initial ? `/api/admin/provisioning-profiles/${initial.id}` : "/api/admin/provisioning-profiles", body);
    if (result.ok) onSaved();
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); setConfirming(true); }}>
      <h2>{initial ? "ویرایش پروفایل" : "پروفایل جدید"}</h2>
      <Field label="نام پروفایل" help={{ title: "پروفایل ساخت سرویس", text: "پروفایل مشخص می‌کند سرویس‌های جدید روی کدام اتصال و گروه سرویس‌دهنده ساخته شوند." }}>
        <input value={form.label} maxLength={200} onChange={(e) => setForm({ ...form, label: e.target.value })} />
      </Field>
      <Field label="اتصال سرویس‌دهنده">
        <select value={form.connection} onChange={(e) => setForm({ ...form, connection: e.target.value, group: "" })}>
          {connections.map((connection) => <option key={connection.id} value={connection.id}>{connection.name}</option>)}
        </select>
      </Field>
      <Field label="گروه" help={{ title: "گروه", text: "گروه فقط از فهرست دریافت‌شده از پنل انتخاب می‌شود و دستی نوشته نمی‌شود. گروه‌های غیرفعال قابل انتخاب نیستند." }}>
        <select value={form.group} onChange={(e) => setForm({ ...form, group: e.target.value })}>
          <option value="">انتخاب کنید…</option>
          {available.map((group) => <option key={group.id} value={group.id}>{group.name}{isStale(group.verified_at) ? " (تأیید قدیمی)" : ""}</option>)}
        </select>
      </Field>
      <label className="check"><input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} /> فعال برای ساخت سرویس جدید</label>
      <Field label="ترتیب نمایش"><input dir="ltr" inputMode="numeric" value={form.order} onChange={(e) => setForm({ ...form, order: e.target.value })} /></Field>
      <div className="row">
        <button type="submit" className="btn sm" disabled={action.busy || !form.label.trim() || !form.group || order === null}>ذخیره</button>
        <button type="button" className="btn ghost sm" onClick={onCancel}>انصراف</button>
      </div>
      {confirming ? (
        <ConfirmDialog
          title="ثبت پروفایل"
          summary={`ساخت سرویس‌های جدید با پروفایل «${form.label.trim()}» روی گروه «${chosen?.name ?? ""}» انجام می‌شود. سرویس‌های فعلی کاربران تغییر نمی‌کنند.`}
          confirmLabel="ثبت"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirming(false); action.clear(); }}
        />
      ) : null}
    </form>
  );
}

export default function Providers() {
  const { api, profile } = useAdmin();
  const [showArchived, setShowArchived] = useState(false);
  const connections = useLoad<Connection[]>(`/api/admin/providers/connections${showArchived ? "?include_archived=true" : ""}`);
  const slots = useLoad<SecretSlot[]>("/api/admin/providers/secret-slots");
  const [acting, setActing] = useState<{ connection: Connection; action: ConnectionAction } | null>(null);
  const profiles = useLoad<Profile[]>("/api/admin/provisioning-profiles");
  const compatibility = useLoad<Compatibility[]>("/api/admin/providers/compatibility");
  const [groups, setGroups] = useState<Group[]>([]);
  const [editing, setEditing] = useState<Profile | "new" | null>(null);
  const [connectionEditing, setConnectionEditing] = useState<Connection | "new" | null>(null);
  const canManage = profile.permissions.includes("providers.manage");
  const removedGroups = new Set((compatibility.data ?? []).flatMap((item) => item.removed_groups.map((group) => group.id)));

  const loadGroups = useCallback(async (items: Connection[]) => {
    const lists = await Promise.all(items.map((item) => api<Group[]>(`/api/admin/providers/connections/${item.id}/groups?limit=200`)));
    setGroups(lists.flatMap((result) => (result.ok ? result.data : [])));
  }, [api]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- groups depend on the loaded connections
    if (connections.data) void loadGroups(connections.data);
  }, [connections.data, loadGroups]);

  return (
    <>
      <h1>سرویس‌دهنده (پاسارگارد)</h1>
      <LoadGate status={connections.status === "ready" && !connections.data ? "loading" : connections.status} onRetry={connections.reload}>
        <div className="stack">
          {connections.data && profiles.data ? (
            <SetupPath connections={connections.data} groups={groups} profiles={profiles.data} canManage={canManage} onConnect={() => setConnectionEditing("new")} />
          ) : null}
          {connections.data?.length === 0 && !canManage ? <Notice tone="warn">اتصال سرویس‌دهنده‌ای تنظیم نشده است. ادمین دارای دسترسی «مدیریت سرویس‌دهنده» آن را اضافه می‌کند.</Notice> : null}
          {connectionEditing ? (
            <Panel onClose={() => setConnectionEditing(null)}>
              <ConnectionEditor
                key={connectionEditing === "new" ? "new" : connectionEditing.id}
                initial={connectionEditing === "new" ? undefined : connectionEditing}
                others={(connections.data ?? []).filter((item) => connectionEditing === "new" || item.id !== connectionEditing.id)}
                slots={slots.data ?? []}
                onSaved={() => { setConnectionEditing(null); connections.reload(); }}
                onCancel={() => setConnectionEditing(null)}
              />
            </Panel>
          ) : null}
          {canManage && connectionEditing === null && connections.data?.length ? (
            <div className="row">
              <button type="button" className="btn ghost sm" onClick={() => setConnectionEditing("new")}>افزودن اتصال دیگر (پنل جدید)</button>
              <label className="check"><input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} /> نمایش اتصال‌های بایگانی</label>
            </div>
          ) : null}
          {acting?.action === "endpoint" ? (
            <EndpointDialog connection={acting.connection} slots={slots.data ?? []} onDone={() => { setActing(null); connections.reload(); }} onCancel={() => setActing(null)} />
          ) : null}
          {acting?.action === "primary" ? (
            <PrimaryDialog connection={acting.connection} onDone={() => { setActing(null); connections.reload(); }} onCancel={() => setActing(null)} />
          ) : null}
          {acting?.action === "copy" && profiles.data ? (
            <PlanCopyDialog connection={acting.connection} profiles={profiles.data} onCancel={() => setActing(null)} />
          ) : null}
          {acting?.action === "remove" ? (
            <RemoveDialog
              title={`حذف اتصال «${acting.connection.name}»`}
              subject="حذف هیچ تغییری روی پنل یا کاربران آن نمی‌دهد و کلید روی سرور می‌ماند. اتصال بدون سابقه حذف و اتصال دارای سرویس بایگانی می‌شود."
              planPath={`/api/admin/providers/connections/${acting.connection.id}/removal`}
              removePath={`/api/admin/providers/connections/${acting.connection.id}/remove`}
              confirmText={(plan) => archivePhrase(plan.outcome, plan.counts.manageable_services ?? 0)}
              onDone={() => { setActing(null); connections.reload(); }}
              onCancel={() => setActing(null)}
            />
          ) : null}
          {acting?.action === "restore" ? (
            <RestoreDialog
              title={`بازیابی اتصال «${acting.connection.name}»`}
              summary="اتصال روشن و فقط برای مدیریت سرویس‌های قبلی خودش برمی‌گردد (بدون فروش یا تمدید)."
              path={`/api/admin/providers/connections/${acting.connection.id}/restore`}
              onDone={() => { setActing(null); connections.reload(); }}
              onCancel={() => setActing(null)}
            />
          ) : null}
          {connections.data?.map((connection) => (
            <GroupsBlock
              key={connection.id}
              connection={connection}
              groups={groups.filter((group) => group.provider_connection_id === connection.id)}
              compat={compatibility.data?.find((item) => item.connection_id === connection.id)}
              canManage={canManage}
              onRefreshed={() => { if (connections.data) void loadGroups(connections.data); compatibility.reload(); }}
              onEdit={() => setConnectionEditing(connection)}
              onAction={(action) => setActing({ connection, action })}
            />
          ))}
          {canManage ? <CutoverHolds canDecide={profile.permissions.includes("subscriptions.manage")} /> : null}
          <section className="card stack">
            <div className="section-head">
              <h2>پروفایل‌های ساخت سرویس</h2>
              {canManage && connections.data?.length ? <button type="button" className="btn sm" onClick={() => setEditing("new")}>پروفایل جدید</button> : null}
            </div>
            <LoadGate status={profiles.status === "ready" && !profiles.data ? "loading" : profiles.status} onRetry={profiles.reload}>
              <ul className="list-plain">
                {profiles.data?.map((item) => {
                  const group = groups.find((entry) => entry.id === item.provider_group_id);
                  return (
                    <li key={item.id} className="row">
                      <strong>{item.label}</strong>
                      <span className="muted">{group ? group.name : "بدون گروه"}</span>
                      {group && removedGroups.has(group.id) ? <Badge tone="warn">گروه در پنل حذف شده</Badge> : null}
                      <Badge tone={item.enabled ? "good" : "warn"}>{item.enabled ? "فعال" : "غیرفعال"}</Badge>
                      {canManage ? <button type="button" className="btn ghost sm" onClick={() => setEditing(item)}>ویرایش</button> : null}
                    </li>
                  );
                })}
              </ul>
              {profiles.data?.length === 0 ? <p className="muted">پروفایلی ساخته نشده است.</p> : null}
            </LoadGate>
          </section>
          <UncertainOperations />
          {editing && connections.data ? (
            <Panel onClose={() => setEditing(null)}>
            <ProfileForm
              key={editing === "new" ? "new" : editing.id}
              initial={editing === "new" ? undefined : editing}
              connections={connections.data}
              groups={groups}
              onSaved={() => { setEditing(null); profiles.reload(); }}
              onCancel={() => setEditing(null)}
            />
            </Panel>
          ) : null}
        </div>
      </LoadGate>
    </>
  );
}
