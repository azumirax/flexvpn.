"use client";

import { useCallback, useEffect, useState } from "react";

import { useAction, useLoad } from "../../components/hooks";
import { Panel } from "../../components/layers";
import { useAdmin } from "../../components/session";
import { useDirtyGuard } from "../../components/studio";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice } from "../../components/ui";
import { dateTime, isStale } from "../../lib/format";
import { nonNegativeInt } from "../../lib/money";

interface Connection { id: string; name: string; endpoint: string; enabled: boolean }
interface Group { id: string; provider_connection_id: string; external_id: string; name: string; enabled: boolean; verified_at: string | null }
interface Profile { id: string; label: string; enabled: boolean; provider_connection_id: string; provider_group_id: string | null; display_order: number }

function host(endpoint: string): string {
  try {
    return new URL(endpoint).host;
  } catch {
    return "—";
  }
}

function GroupsBlock({ connection, groups, canManage, onRefreshed }: { connection: Connection; groups: Group[]; canManage: boolean; onRefreshed: () => void }) {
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
        <Badge tone={connection.enabled ? "good" : "bad"}>{connection.enabled ? "فعال" : "غیرفعال"}</Badge>
      </div>
      <p className="muted" dir="ltr">{host(connection.endpoint)}</p>
      <div className="row">
        <span className="muted">آخرین به‌روزرسانی گروه‌ها: {dateTime(latest)} {isStale(latest) ? <Badge tone="warn">قدیمی</Badge> : null}</span>
        {canManage ? (
          <button type="button" className="button ghost small" onClick={() => void refresh()} disabled={action.busy}>
            {action.busy ? "در حال دریافت…" : "به‌روزرسانی گروه‌ها"}
          </button>
        ) : null}
        <HelpTip title="به‌روزرسانی گروه‌ها" text="فهرست گروه‌ها مستقیم از پنل سرویس‌دهنده گرفته می‌شود. داده‌های قدیمی فقط نمایش داده می‌شوند و پیش از هر ساخت سرویس دوباره تأیید می‌شوند." />
      </div>
      {action.error ? <Notice>اتصال به سرویس‌دهنده برقرار نشد یا مجاز نیست؛ داده‌های ذخیره‌شده تغییری نکرد.</Notice> : null}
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
          {connections.data?.length === 0 ? <Notice tone="warn">اتصال سرویس‌دهنده‌ای تنظیم نشده است. تنظیم اتصال و کلید دسترسی در مسیر امن تنظیمات سرور انجام می‌شود.</Notice> : null}
          {connections.data?.map((connection) => (
            <GroupsBlock
              key={connection.id}
              connection={connection}
              groups={groups.filter((group) => group.provider_connection_id === connection.id)}
              canManage={canManage}
              onRefreshed={() => connections.data && void loadGroups(connections.data)}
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
