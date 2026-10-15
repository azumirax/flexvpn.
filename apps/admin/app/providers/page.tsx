"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { useAction, useLoad } from "../../components/hooks";
import { Panel } from "../../components/layers";
import { useAdmin } from "../../components/session";
import { useDirtyGuard } from "../../components/studio";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice } from "../../components/ui";
import { dateTime, isStale } from "../../lib/format";
import { nonNegativeInt } from "../../lib/money";
import { connectionPayload, connectionProblem, PASARGUARD_SECRET_REF, setupSteps, type ConnectionForm } from "../../lib/providers";

interface Connection { id: string; name: string; endpoint: string; enabled: boolean }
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

function GroupsBlock({ connection, groups, canManage, onRefreshed, onEdit }: { connection: Connection; groups: Group[]; canManage: boolean; onRefreshed: () => void; onEdit: () => void }) {
  const action = useAction();
  const latest = groups.map((group) => group.verified_at).filter(Boolean).sort().at(-1) ?? null;
  const refresh = async () => {
    const result = await action.run("POST", `/api/admin/providers/connections/${connection.id}/groups/refresh`, {});
    if (result.ok) onRefreshed();
  };
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>{connection.name}</h2>
        <span className="row">
          <Badge tone={connection.enabled ? "good" : "bad"}>{connection.enabled ? "فعال" : "غیرفعال"}</Badge>
          {canManage ? <button type="button" className="button ghost small" onClick={onEdit}>ویرایش اتصال</button> : null}
        </span>
      </div>
      <p className="muted" dir="ltr">{host(connection.endpoint)}</p>
      <div className="row">
        <span className="muted">آخرین به‌روزرسانی گروه‌ها: {dateTime(latest)} {isStale(latest) ? <Badge tone="warn">قدیمی</Badge> : null}</span>
        {canManage && connection.enabled ? (
          <button type="button" className="button ghost small" onClick={() => void refresh()} disabled={action.busy} aria-busy={action.busy || undefined}>
            {action.busy ? "در حال بررسی اتصال…" : "بررسی اتصال و به‌روزرسانی گروه‌ها"}
          </button>
        ) : null}
        <HelpTip title="به‌روزرسانی گروه‌ها" text="فهرست گروه‌ها مستقیم از پنل سرویس‌دهنده گرفته می‌شود. داده‌های قدیمی فقط نمایش داده می‌شوند و پیش از هر ساخت سرویس دوباره تأیید می‌شوند." />
      </div>
      {action.error ? <Notice>{action.error} داده‌های ذخیره‌شده تغییری نکرد.</Notice> : null}
      {!connection.enabled ? <p className="muted">اتصال غیرفعال است؛ برای دریافت گروه‌ها و ساخت سرویس ابتدا آن را فعال کنید.</p> : null}
      <ul className="list-plain">
        {groups.map((group) => (
          <li key={group.id} className="row">
            <strong>{group.name}</strong>
            <span className="muted" dir="ltr">#{group.external_id}</span>
            <Badge tone={group.enabled ? "good" : "warn"}>{group.enabled ? "فعال" : "غیرفعال در پنل"}</Badge>
          </li>
        ))}
      </ul>
      {groups.length === 0 ? <p className="muted">هنوز گروهی دریافت نشده است. «به‌روزرسانی گروه‌ها» را بزنید.</p> : null}
    </section>
  );
}

function ConnectionEditor({ initial, others, onSaved, onCancel }: { initial?: Connection; others: Connection[]; onSaved: () => void; onCancel: () => void }) {
  const action = useAction();
  const [form, setForm] = useState<ConnectionForm>({ name: initial?.name ?? "PasarGuard", endpoint: initial?.endpoint ?? "", enabled: initial?.enabled ?? true });
  const [confirming, setConfirming] = useState(false);
  useDirtyGuard(form);
  const problem = connectionProblem(form);
  // The database allows one enabled PasarGuard connection (one master panel).
  const blocking = form.enabled ? others.find((item) => item.enabled) : undefined;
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
        کلید API در این صفحه وارد نمی‌شود و به مرورگر نمی‌رسد. روی سرور با <code dir="ltr">sudo flexvpn config set-pasarguard</code> تنظیم می‌شود
        و این اتصال از مرجع امن <code dir="ltr">{PASARGUARD_SECRET_REF}</code> استفاده می‌کند. نشانی پنل باید دقیقاً همان نشانی ثبت‌شده در سرور باشد.
      </p>
      <div className="field-grid">
        <Field label="نام اتصال"><input value={form.name} maxLength={200} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
        <Field label="نشانی پنل (HTTPS)" help={{ title: "نشانی پنل", text: "نشانی کامل پنل پاسارگارد، مثلاً https://panel.example.com:8443 — بدون نام کاربری، رمز یا پارامتر." }}>
          <input dir="ltr" inputMode="url" autoComplete="off" placeholder="https://panel.example.com:8443" value={form.endpoint} maxLength={2048} onChange={(e) => setForm({ ...form, endpoint: e.target.value })} />
        </Field>
      </div>
      <label className="check"><input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} /> فعال</label>
      {form.endpoint && problem ? <Notice tone="warn">{problem}</Notice> : null}
      {blocking ? <Notice tone="warn">فقط یک اتصال فعال پاسارگارد مجاز است؛ ابتدا «{blocking.name}» را غیرفعال کنید یا این اتصال را غیرفعال ذخیره کنید.</Notice> : null}
      <div className="row">
        <button type="submit" className="button small" disabled={action.busy || Boolean(problem) || Boolean(blocking)}>ذخیره</button>
        <button type="button" className="button ghost small" onClick={onCancel}>انصراف</button>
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
            <span>{(index + 1).toLocaleString("fa-IR")}. {text[step.key]}</span>
          </li>
        ))}
        <li className="row">
          <Badge>بعد</Badge>
          <span>۴. انتخاب پروفایل در <Link href="/catalog">نسخهٔ پلن</Link> یا <Link href="/test-offers">پلن تست</Link></span>
        </li>
      </ol>
      {!steps[0].done && canManage ? <div className="row"><button type="button" className="button small" onClick={onConnect}>افزودن اتصال</button></div> : null}
    </section>
  );
}

function UncertainOperations() {
  const { status, data, reload } = useLoad<Operation[]>("/api/admin/providers/operations?status=uncertain&limit=50");
  return (
    <section className="card list" id="operations" aria-labelledby="ops-title">
      <div className="section-head">
        <h2 id="ops-title">عملیات نامطمئن روی پنل <HelpTip title="عملیات نامطمئن" text="نتیجهٔ این عملیات روی پنل معلوم نیست؛ تا بررسی و تطبیق، تکرار نمی‌شوند و سرویس در همان وضعیت قبلی می‌ماند." /></h2>
        <button type="button" className="button ghost small" onClick={reload} disabled={status === "loading"}>تازه‌سازی</button>
      </div>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.length === 0 ? <p className="muted">عملیات نامطمئنی وجود ندارد.</p> : (
          <ul>
            {data?.map((operation) => (
              <li key={operation.id} className="row-item">
                <Link className="item-link" href={`/services/${operation.subscription_id}`}>
                  <strong>{OPERATION_TYPES[operation.operation_type] ?? operation.operation_type}</strong>
                  <span className="muted">سرویس مربوط</span>
                </Link>
                <span className="muted">{dateTime(operation.created_at)}</span>
                {operation.error_code ? <code dir="ltr">{operation.error_code}</code> : null}
              </li>
            ))}
          </ul>
        )}
      </LoadGate>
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
        <button type="submit" className="button small" disabled={action.busy || !form.label.trim() || !form.group || order === null}>ذخیره</button>
        <button type="button" className="button ghost small" onClick={onCancel}>انصراف</button>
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
  const connections = useLoad<Connection[]>("/api/admin/providers/connections");
  const profiles = useLoad<Profile[]>("/api/admin/provisioning-profiles");
  const [groups, setGroups] = useState<Group[]>([]);
  const [editing, setEditing] = useState<Profile | "new" | null>(null);
  const [connectionEditing, setConnectionEditing] = useState<Connection | "new" | null>(null);
  const canManage = profile.permissions.includes("providers.manage");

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
                onSaved={() => { setConnectionEditing(null); connections.reload(); }}
                onCancel={() => setConnectionEditing(null)}
              />
            </Panel>
          ) : null}
          {canManage && connectionEditing === null && connections.data?.length ? (
            <div className="row"><button type="button" className="button ghost small" onClick={() => setConnectionEditing("new")}>افزودن اتصال دیگر</button></div>
          ) : null}
          {connections.data?.map((connection) => (
            <GroupsBlock
              key={connection.id}
              connection={connection}
              groups={groups.filter((group) => group.provider_connection_id === connection.id)}
              canManage={canManage}
              onRefreshed={() => connections.data && void loadGroups(connections.data)}
              onEdit={() => setConnectionEditing(connection)}
            />
          ))}
          <section className="card stack">
            <div className="section-head">
              <h2>پروفایل‌های ساخت سرویس</h2>
              {canManage && connections.data?.length ? <button type="button" className="button small" onClick={() => setEditing("new")}>پروفایل جدید</button> : null}
            </div>
            <LoadGate status={profiles.status === "ready" && !profiles.data ? "loading" : profiles.status} onRetry={profiles.reload}>
              <ul className="list-plain">
                {profiles.data?.map((item) => {
                  const group = groups.find((entry) => entry.id === item.provider_group_id);
                  return (
                    <li key={item.id} className="row">
                      <strong>{item.label}</strong>
                      <span className="muted">{group ? group.name : "بدون گروه"}</span>
                      <Badge tone={item.enabled ? "good" : "warn"}>{item.enabled ? "فعال" : "غیرفعال"}</Badge>
                      {canManage ? <button type="button" className="button ghost small" onClick={() => setEditing(item)}>ویرایش</button> : null}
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
