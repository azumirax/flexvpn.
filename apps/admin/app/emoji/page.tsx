"use client";

import { useAction, useLoad } from "../../components/hooks";
import { useToast } from "../../components/toast";
import { Badge, ConfirmDialog, LoadGate, Notice, PageHeader, StatusChip } from "../../components/ui";
import { routeFor } from "../../lib/routes";
import { useState } from "react";

interface EmojiItem {
  key: string; fallback: string; description: string | null; has_custom: boolean; custom_emoji_id: string | null;
  enabled: boolean; message_available: boolean; button_available: boolean; display_order: number; updated_at: string | null;
}
interface Registry { premium_enabled: boolean; items: EmojiItem[] }

function Row({ item, onChanged }: { item: EmojiItem; onChanged: () => void }) {
  const action = useAction();
  const save = async (patch: Partial<Pick<EmojiItem, "enabled" | "message_available" | "button_available">> & { remove_custom?: boolean }) => {
    const result = await action.run("POST", `/api/admin/bot-appearance/emoji/${item.key}`, {
      enabled: item.enabled, message_available: item.message_available, button_available: item.button_available, ...patch,
    });
    if (result.ok) onChanged();
  };
  const reset = async () => {
    const result = await action.run("POST", `/api/admin/bot-appearance/emoji/${item.key}/reset`);
    if (result.ok) onChanged();
  };
  const unseeded = item.updated_at === null;
  return (
    <li className="stack tight">
      <div className="row between">
        <span className="row"><strong style={{ fontSize: "1.3rem" }}>{item.fallback}</strong><span>{item.description ?? item.key}</span><bdi dir="ltr" className="muted">{item.key}</bdi></span>
        {item.has_custom ? <Badge tone="good">ایموجی پرمیوم تنظیم شده</Badge> : <Badge>فقط ایموجی معمولی</Badge>}
      </div>
      {unseeded ? <span className="muted">این کلید هنوز در جدول تنظیمات ثبت نشده و با مقدار پیش‌فرض کار می‌کند.</span> : (
        <div className="row">
          <label className="check"><input type="checkbox" checked={item.enabled} disabled={action.busy} onChange={(e) => void save({ enabled: e.target.checked })} />فعال</label>
          <label className="check"><input type="checkbox" checked={item.message_available} disabled={action.busy} onChange={(e) => void save({ message_available: e.target.checked })} />در متن پیام‌ها</label>
          <label className="check"><input type="checkbox" checked={item.button_available} disabled={action.busy} onChange={(e) => void save({ button_available: e.target.checked })} />روی دکمه‌ها</label>
          {item.has_custom ? <button type="button" className="button ghost" disabled={action.busy} onClick={() => void save({ remove_custom: true })}>حذف ایموجی پرمیوم</button> : null}
          <button type="button" className="button ghost" disabled={action.busy} onClick={() => void reset()}>بازگردانی پیش‌فرض</button>
        </div>
      )}
      {action.error ? <Notice>{action.error}</Notice> : null}
    </li>
  );
}

export default function Emoji() {
  const load = useLoad<Registry>("/api/admin/bot-appearance/emoji");
  const action = useAction();
  const toast = useToast();
  const [confirm, setConfirm] = useState<boolean | null>(null);
  const master = async (enabled: boolean) => {
    const result = await action.run("POST", "/api/admin/bot-appearance/master", { enabled });
    if (result.ok) {
      setConfirm(null);
      toast(enabled ? "ایموجی پرمیوم روشن شد." : "ایموجی پرمیوم خاموش شد؛ همه‌جا ایموجی معمولی نمایش داده می‌شود.", "good");
      load.reload();
    }
  };
  return (
    <>
      <PageHeader title="ایموجی‌های ربات" help={routeFor("/emoji")?.help} subtitle="یک فهرست مرکزی برای همهٔ صفحه‌های ربات. خاموش بودن یا نبود ایموجی پرمیوم هیچ پیام یا دکمه‌ای را خراب نمی‌کند؛ ایموجی معمولی جایگزین می‌شود." />
      <LoadGate status={load.status === "ready" && !load.data ? "loading" : load.status} onRetry={load.reload}>
        {load.data ? (
          <div className="stack">
            <section className="card stack">
              <div className="section-head">
                <h2>استفاده از ایموجی‌های پرمیوم در ربات</h2>
                <StatusChip tone={load.data.premium_enabled ? "good" : "neutral"}>{load.data.premium_enabled ? "روشن" : "خاموش"}</StatusChip>
              </div>
              <p className="muted">
                شناسهٔ ایموجی پرمیوم از وب قابل ورود نیست چون اینجا نمی‌توان معتبر بودنش را بررسی کرد. برای تنظیم یا تغییر آن در ربات تلگرام
                «پنل مدیریت ← ظاهر ربات ← ایموجی‌ها» را باز کنید و خود ایموجی را بفرستید. نمایش نهایی به نسخهٔ تلگرام کاربر و پشتیبانی Bot API بستگی دارد.
              </p>
              <div className="row"><button type="button" className="button" disabled={action.busy} onClick={() => setConfirm(!load.data?.premium_enabled)}>{load.data.premium_enabled ? "خاموش کردن" : "روشن کردن"}</button></div>
            </section>
            <section className="card list"><ul>{load.data.items.map((item) => <Row key={item.key} item={item} onChanged={load.reload} />)}</ul></section>
            {confirm !== null ? (
              <ConfirmDialog
                title={confirm ? "روشن کردن ایموجی پرمیوم" : "خاموش کردن ایموجی پرمیوم"}
                busy={action.busy}
                error={action.error}
                confirmLabel="تأیید"
                onCancel={() => setConfirm(null)}
                onConfirm={() => void master(confirm)}
                summary={<p>{confirm ? "ایموجی‌هایی که شناسهٔ پرمیوم دارند در پیام‌ها و دکمه‌های مجاز با نسخهٔ پرمیوم نمایش داده می‌شوند." : "در همهٔ ربات فقط ایموجی معمولی نمایش داده می‌شود؛ تنظیم‌های هر ایموجی حفظ می‌شوند."}</p>}
              />
            ) : null}
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}
