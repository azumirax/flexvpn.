"use client";

import { useState } from "react";

import { clearGrants, grantableScope, permissionLabel, SCOPE_HELP, scopeLabel, selectAllGrants, selectedCount } from "../lib/permissions";
import { useAction, useLoad } from "./hooks";
import { useLayers } from "./layers";
import { useUnsavedGuard } from "./studio";
import { useAdmin } from "./session";
import { ConfirmDialog, Field, HelpTip, LoadGate, Notice } from "./ui";

interface Registry { code: string; scopable: boolean }
interface Grant { code: string; scope: string }
export interface RoleData { id: string; name: string; version: number; is_system: boolean; permissions: Grant[]; archived_at?: string | null }

const GROUPS: Record<string, string> = {
  users: "کاربران", subscriptions: "سرویس‌ها", catalog: "پلن‌ها", pricing: "قیمت‌گذاری", inventory: "موجودی",
  providers: "سرویس‌دهنده", trials: "پلن‌های تست", admins: "ادمین‌ها", roles: "نقش‌ها", audit: "لاگ",
  orders: "سفارش‌ها", resellers: "نمایندگان", payment_review: "بررسی پرداخت", sms: "پیامک بانکی",
  parsers: "قالب پیامک", payments: "پرداخت و کارت‌ها", wallet_admin: "کیف پول", refunds: "بازپرداخت",
  discounts: "تخفیف‌ها", promotional: "اعتبار هدیه", referral: "معرفی و پورسانت", broadcasts: "پیام همگانی",
  channels: "کانال‌ها", guides: "راهنماها", support: "پشتیبانی", support_tickets: "تیکت‌ها", gifts: "هدیه‌ها",
  auto_renew: "تمدید خودکار", notification_settings: "اعلان‌ها", bot_appearance: "ظاهر ربات",
};

export function RoleEditor({ role }: { role: RoleData | null }) {
  const layers = useLayers();
  const { profile } = useAdmin();
  const registry = useLoad<Registry[]>("/api/admin/permissions");
  const action = useAction();
  const [name, setName] = useState(role?.name ?? "");
  const [picked, setPicked] = useState<Record<string, string>>(Object.fromEntries((role?.permissions ?? []).map((g) => [g.code, g.scope])));
  const [confirming, setConfirming] = useState(false);
  const owned = (code: string) => profile.is_owner || profile.permissions.includes(code);
  const globalOk = (code: string) => profile.is_owner || profile.scopes?.[code] === "global";
  const all = registry.data ?? [];
  // R10: select all / clear all, for the whole list and per group, within the admin's authority.
  const bulk = (items: Registry[], select: boolean) => setPicked(select ? selectAllGrants(profile, items, picked) : clearGrants(items, picked));
  const bulkButtons = (items: Registry[], scope: string) => readOnly ? null : (
    <span className="row">
      <button type="button" className="button ghost small" aria-label={`انتخاب همهٔ ${scope}`} onClick={() => bulk(items, true)}>انتخاب همه</button>
      <button type="button" className="button ghost small" aria-label={`لغو همهٔ ${scope}`} onClick={() => bulk(items, false)}>لغو همه</button>
    </span>
  );
  const readOnly = Boolean(role?.is_system) || Boolean(role?.archived_at) || !profile.permissions.includes("roles.manage");
  const byGroup = new Map<string, Registry[]>();
  for (const item of registry.data ?? []) {
    const group = item.code.split(".")[0];
    byGroup.set(group, [...(byGroup.get(group) ?? []), item]);
  }
  const removed = (role?.permissions ?? []).filter((g) => !(g.code in picked));
  const widened = Object.entries(picked).filter(([code, scope]) => scope === "global" && role?.permissions.find((g) => g.code === code)?.scope === "own");

  const submit = async () => {
    const permissions = Object.entries(picked).map(([code, scope]) => ({ code, scope }));
    const result = role
      ? await action.run("POST", `/api/admin/roles/${role.id}`, { name: name.trim(), permissions, expected_version: role.version })
      : await action.run("POST", "/api/admin/roles", { name: name.trim(), permissions });
    if (result.ok) layers.navigate("/roles", { force: true });
  };
  const initial = JSON.stringify(Object.fromEntries((role?.permissions ?? []).map((g) => [g.code, g.scope])));
  const sortedPicked = JSON.stringify(Object.fromEntries(Object.entries(picked).sort(([a], [b]) => a.localeCompare(b))));
  const sortedInitial = JSON.stringify(Object.fromEntries(Object.entries(JSON.parse(initial) as Record<string, string>).sort(([a], [b]) => a.localeCompare(b))));
  useUnsavedGuard(!readOnly && (name.trim() !== (role?.name ?? "").trim() || sortedPicked !== sortedInitial), "تغییرات این نقش ذخیره نشده است. بدون ذخیره خارج می‌شوید؟");

  return (
    <form className="stack" onSubmit={(event) => { event.preventDefault(); setConfirming(true); }}>
      {role?.is_system ? <Notice tone="warn">نقش مالک سامانه محافظت‌شده است و قابل ویرایش نیست.</Notice> : null}
      {role?.archived_at ? <Notice tone="warn">این نقش بایگانی است و قابل ویرایش نیست؛ برای استفادهٔ دوباره، آن را از فهرست نقش‌ها بازیابی کنید.</Notice> : null}
      <section className="card stack">
        <Field label="نام نقش"><input value={name} maxLength={64} disabled={readOnly} onChange={(e) => setName(e.target.value)} /></Field>
        <p className="muted">
          دامنهٔ دسترسی <HelpTip title="همه یا فقط کاربران من" text={SCOPE_HELP} />
        </p>
        <div className="section-head">
          <strong>{selectedCount(picked, all)}</strong>
          {bulkButtons(all, "مجوزها")}
        </div>
        {!readOnly ? <p className="muted">«انتخاب همه» فقط مجوزهایی را برمی‌گزیند که خودتان دارید، با همان دامنه‌ای که دارید (همهٔ کاربران یا فقط کاربران من).</p> : null}
      </section>
      <LoadGate status={registry.status === "ready" && !registry.data ? "loading" : registry.status} onRetry={registry.reload}>
        {[...byGroup.entries()].map(([group, items]) => (
          <section key={group} className="card perm-grid">
            <div className="section-head">
              <h2>{GROUPS[group] ?? group}</h2>
              {bulkButtons(items, GROUPS[group] ?? group)}
            </div>
            {items.map((item) => {
              const checked = item.code in picked;
              const allowed = owned(item.code) || checked;
              return (
                <div key={item.code} className="perm-row">
                  <label className="check">
                    <input
                      type="checkbox"
                      checked={checked}
                      disabled={readOnly || !allowed}
                      onChange={(e) => {
                        const next = { ...picked };
                        // R10 bug fix: a single tick uses the scope this admin may grant (own
                        // when they hold the code only for their own customers), never "global".
                        if (e.target.checked) next[item.code] = grantableScope(profile, item) ?? "own";
                        else delete next[item.code];
                        setPicked(next);
                      }}
                    />
                    {permissionLabel(item.code)}
                  </label>
                  {item.scopable && checked ? (
                    <select
                      aria-label={`دامنهٔ ${permissionLabel(item.code)}`}
                      value={picked[item.code]}
                      disabled={readOnly}
                      onChange={(e) => setPicked({ ...picked, [item.code]: e.target.value })}
                    >
                      <option value="global" disabled={!globalOk(item.code) && picked[item.code] !== "global"}>{scopeLabel("global")}</option>
                      <option value="own">{scopeLabel("own")}</option>
                    </select>
                  ) : null}
                </div>
              );
            })}
          </section>
        ))}
      </LoadGate>
      {action.error && !confirming ? <Notice>{action.error}</Notice> : null}
      {!readOnly ? (
        <div className="row">
          <button type="submit" className="button" disabled={!name.trim() || action.busy}>{role ? "ذخیرهٔ تغییرات" : "ایجاد نقش"}</button>
        </div>
      ) : null}
      {confirming ? (
        <ConfirmDialog
          title={role ? `ذخیرهٔ نقش «${role.name}»` : "ایجاد نقش جدید"}
          summary={
            <>
              <p>این نقش {Object.keys(picked).length.toLocaleString("fa-IR-u-nu-latn")} دسترسی خواهد داشت.</p>
              {removed.length > 0 ? <p className="warn">حذف می‌شود: {removed.map((g) => permissionLabel(g.code)).join("، ")}. ادمین‌هایی که این نقش را دارند بلافاصله آن دسترسی‌ها را از دست می‌دهند.</p> : null}
              {widened.length > 0 ? <p className="warn">دامنه به «همهٔ کاربران» گسترش می‌یابد: {widened.map(([code]) => permissionLabel(code)).join("، ")}.</p> : null}
            </>
          }
          confirmLabel={role ? "ذخیره" : "ایجاد"}
          danger={removed.length > 0 || widened.length > 0}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirming(false); action.clear(); }}
        />
      ) : null}
    </form>
  );
}
