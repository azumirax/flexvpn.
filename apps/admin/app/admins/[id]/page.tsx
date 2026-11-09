"use client";

import { useParams } from "next/navigation";
import { useState } from "react";

import { BackLink } from "../../../components/finance";
import { useAction, useLoad } from "../../../components/hooks";
import { RemoveDialog } from "../../../components/remove-dialog";
import { useUnsavedGuard } from "../../../components/studio";
import { useAdmin } from "../../../components/session";
import { Badge, ConfirmDialog, HelpTip, LoadGate, Notice } from "../../../components/ui";
import { telegramLabel } from "../../../lib/format";
import { permissionLabel, scopeLabel } from "../../../lib/permissions";

interface Detail {
  id: string;
  telegram_id: number;
  username: string | null;
  is_active: boolean;
  is_owner: boolean;
  roles: { id: string; name: string }[];
  permissions: { code: string; scope: string }[];
  assigned_customers: number;
  removed_at?: string | null;
}
interface Role { id: string; name: string; is_system: boolean }

export default function AdminDetail() {
  const { id } = useParams<{ id: string }>();
  const { profile } = useAdmin();
  const { status, data, reload } = useLoad<Detail>(`/api/admin/admins/${id}`);
  const roles = useLoad<Role[]>(profile.permissions.includes("roles.read") ? "/api/admin/roles" : null);
  const active = useAction();
  const assign = useAction();
  const [toggle, setToggle] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [removedNow, setRemovedNow] = useState(false);
  const [draft, setDraft] = useState<string[] | null>(null);
  const [confirming, setConfirming] = useState(false);
  const canManage = profile.permissions.includes("admins.manage");
  const current = data?.roles.map((role) => role.id).sort().join() ?? "";
  useUnsavedGuard(draft !== null && [...draft].sort().join() !== current);

  const flip = async () => {
    if (!data) return;
    const result = await active.run("POST", `/api/admin/admins/${id}/active`, { active: !data.is_active });
    if (result.ok) {
      setToggle(false);
      reload();
    }
  };
  const saveRoles = async () => {
    if (!data || !draft) return;
    const result = await assign.run("POST", `/api/admin/admins/${id}/roles`, {
      role_ids: draft,
      expected_role_ids: data.roles.map((role) => role.id),
    });
    if (result.ok) {
      setConfirming(false);
      setDraft(null);
      reload();
    } else if (result.reason === "conflict" && result.code === "stale") {
      setConfirming(false);
      reload();
    }
  };
  const selected = draft ?? data?.roles.map((role) => role.id) ?? [];
  const dropped = data?.roles.filter((role) => !selected.includes(role.id)) ?? [];

  return (
    <>
      <BackLink href="/admins">بازگشت به ادمین‌ها</BackLink>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data ? (
          <div className="stack">
            <h1 dir="ltr">{telegramLabel(data.username, data.telegram_id)}</h1>
            <section className="card">
              <dl className="facts">
                <dt>شناسهٔ تلگرام</dt><dd dir="ltr">{data.telegram_id}</dd>
                <dt>وضعیت</dt><dd>{data.removed_at ? <Badge>حذف‌شده</Badge> : data.is_active ? <Badge tone="good">فعال</Badge> : <Badge tone="bad">غیرفعال</Badge>} {data.is_owner ? <Badge tone="warn">مالک سامانه</Badge> : null}</dd>
                <dt>کاربران ارجاع‌شده</dt><dd>{data.assigned_customers.toLocaleString("fa-IR-u-nu-latn")}</dd>
              </dl>
              {data.is_owner ? <Notice tone="warn">حساب مالک سامانه محافظت‌شده است و از اینجا قابل تغییر نیست.</Notice> : null}
              {removedNow ? <Notice tone="good">ادمین حذف شد؛ دسترسی‌ها، نقش‌ها و نشست‌هایش باطل و مشتریان و تیکت‌هایش آزاد شدند.</Notice> : null}
              {data.removed_at ? <Notice tone="warn">این ادمین حذف شده است. برای برگرداندن، او را از «افزودن ادمین» دوباره اضافه کنید؛ نقش‌های قبلی برنمی‌گردند.</Notice> : null}
              {canManage && !data.is_owner && !data.removed_at ? (
                <div className="row">
                  <button type="button" className={`button small${data.is_active ? " danger" : ""}`} onClick={() => setToggle(true)}>
                    {data.is_active ? "غیرفعال‌سازی ادمین" : "فعال‌سازی ادمین"}
                  </button>
                  {/* The backend blocks removing oneself, the owner or a stronger admin; the dialog says so. */}
                  <button type="button" className="button ghost small danger" onClick={() => setRemoving(true)}>حذف ادمین</button>
                </div>
              ) : null}
            </section>
            <section className="card stack">
              <h2>نقش‌ها</h2>
              {roles.data && canManage && !data.is_owner && !data.removed_at ? (
                <>
                  {roles.data.filter((role) => !role.is_system).map((role) => (
                    <label key={role.id} className="check">
                      <input
                        type="checkbox"
                        checked={selected.includes(role.id)}
                        onChange={(e) => setDraft(e.target.checked ? [...selected, role.id] : selected.filter((entry) => entry !== role.id))}
                      />
                      {role.name}
                    </label>
                  ))}
                  <button type="button" className="button small" disabled={draft === null} onClick={() => setConfirming(true)}>ذخیرهٔ نقش‌ها</button>
                </>
              ) : (
                <p>{data.roles.map((role) => role.name).join("، ") || "بدون نقش"}</p>
              )}
              {assign.error && !confirming ? <Notice>{assign.error}</Notice> : null}
            </section>
            <section className="card list">
              <h2>دسترسی‌های مؤثر <HelpTip title="دسترسی مؤثر" text="مجموع دسترسی همهٔ نقش‌ها. اگر یک دسترسی هم «فقط کاربران من» و هم «همهٔ کاربران» داشته باشد، «همهٔ کاربران» معتبر است." /></h2>
              <ul>
                {data.permissions.map((grant) => (
                  <li key={grant.code} className="row">
                    <span>{permissionLabel(grant.code)}</span>
                    {grant.scope === "own" ? <Badge tone="warn">{scopeLabel("own")}</Badge> : null}
                  </li>
                ))}
              </ul>
              {data.permissions.length === 0 ? <p className="muted">دسترسی فعالی ندارد.</p> : null}
            </section>
          </div>
        ) : null}
      </LoadGate>
      {toggle && data ? (
        <ConfirmDialog
          title={data.is_active ? "غیرفعال‌سازی ادمین" : "فعال‌سازی ادمین"}
          summary={
            data.is_active
              ? `ادمین ${telegramLabel(data.username, data.telegram_id)} بلافاصله همهٔ دسترسی‌ها و نشست‌های باز خود را از دست می‌دهد.`
              : `ادمین ${telegramLabel(data.username, data.telegram_id)} با نقش‌های فعلی دوباره می‌تواند وارد شود.`
          }
          confirmLabel={data.is_active ? "غیرفعال شود" : "فعال شود"}
          danger={data.is_active}
          busy={active.busy}
          error={active.error}
          onConfirm={() => void flip()}
          onCancel={() => { setToggle(false); active.clear(); }}
        />
      ) : null}
      {removing && data ? (
        <RemoveDialog
          title="حذف ادمین"
          subject={`${telegramLabel(data.username, data.telegram_id)} (${data.telegram_id})`}
          planPath={`/api/admin/admins/${data.id}/removal`}
          removePath={`/api/admin/admins/${data.id}/remove`}
          onDone={() => { setRemoving(false); setRemovedNow(true); reload(); }}
          onCancel={() => setRemoving(false)}
        />
      ) : null}
      {confirming && data ? (
        <ConfirmDialog
          title="تغییر نقش‌های ادمین"
          summary={
            dropped.length > 0
              ? `نقش‌های حذف‌شده: ${dropped.map((role) => role.name).join("، ")}. دسترسی‌های مربوط بلافاصله از ${telegramLabel(data.username, data.telegram_id)} گرفته می‌شود.`
              : `نقش‌های ${telegramLabel(data.username, data.telegram_id)} به‌روزرسانی می‌شود.`
          }
          confirmLabel="ذخیره"
          danger={dropped.length > 0}
          busy={assign.busy}
          error={assign.error}
          onConfirm={() => void saveRoles()}
          onCancel={() => { setConfirming(false); assign.clear(); }}
        />
      ) : null}
    </>
  );
}
