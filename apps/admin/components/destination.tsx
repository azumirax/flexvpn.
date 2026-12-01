"use client";

import { useCallback, useEffect, useState } from "react";

import { useAction } from "./hooks";
import { useAdmin } from "./session";
import { Field, HelpTip, Notice } from "./ui";
import { PROVIDER_NAMES, type ProviderType } from "../lib/providers";

interface Connection { id: string; name: string; state: string; provider_type?: ProviderType }
interface Group { id: string; name: string; enabled: boolean; verified_at: string | null }
interface Choice { id: string; label: string }

// Issue #101: where a product's NEW sales are created — a PasarGuard Group or an X-UI Inbound of
// the panel taking new services. The same backend path as the Telegram admin; earlier orders,
// services, renewals and tests keep their recorded destination.
export function DestinationCard({ productId, onChanged }: { productId: string; onChanged: () => void }) {
  const { api } = useAdmin();
  const action = useAction();
  const [choices, setChoices] = useState<Choice[] | null>(null);
  const [chosen, setChosen] = useState("");
  const [done, setDone] = useState<string | null>(null);
  const load = useCallback(async () => {
    const connections = await api<Connection[]>("/api/admin/providers/connections");
    if (!connections.ok) {
      setChoices([]);
      return;
    }
    const primary = connections.data.filter((item) => item.state === "primary");
    const lists = await Promise.all(primary.map((item) => api<Group[]>(`/api/admin/providers/connections/${item.id}/groups?limit=200`)));
    setChoices(
      primary.flatMap((connection, index) => {
        const result = lists[index];
        const groups = result.ok ? result.data : [];
        return groups
          .filter((group) => group.enabled && group.verified_at)
          .map((group) => ({ id: group.id, label: `${PROVIDER_NAMES[connection.provider_type ?? "pasarguard"]} — ${group.name}` }));
      }),
    );
  }, [api]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- choices come from two loads
    void load();
  }, [load]);
  const save = async () => {
    if (!chosen) return;
    const result = await action.run("POST", `/api/admin/catalog/products/${productId}/destination`, { provider_group_id: chosen });
    if (result.ok) {
      setDone(choices?.find((item) => item.id === chosen)?.label ?? null);
      setChosen("");
      onChanged();
    }
  };
  return (
    <section className="card stack">
      <h2>
        مقصد فروش{" "}
        <HelpTip title="مقصد فروش" text="گروه پاسارگارد یا اینباند X-UI که سرویس‌های جدید این محصول روی آن ساخته می‌شوند. با تغییر مقصد، همین حجم، مدت و قیمت با مقصد تازه به‌صورت نسخهٔ جدید منتشر می‌شود؛ سفارش‌ها، سرویس‌ها و تمدیدهای قبلی روی مقصد قبلی خود می‌مانند." />
      </h2>
      <Field label="گروه یا اینباند جدید">
        <select value={chosen} onChange={(e) => setChosen(e.target.value)}>
          <option value="">انتخاب کنید…</option>
          {(choices ?? []).map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
        </select>
      </Field>
      {choices && choices.length === 0 ? <Notice tone="warn">مقصد قابل فروشی نیست؛ در صفحهٔ سرویس‌دهنده‌ها گروه‌ها یا اینباندها را همگام‌سازی کنید.</Notice> : null}
      {done ? <Notice tone="good">فروش‌های جدید این محصول از این پس روی «{done}» ساخته می‌شوند.</Notice> : null}
      {action.error ? <Notice>{action.error}</Notice> : null}
      <div className="row">
        <button type="button" className="btn sm" disabled={!chosen || action.busy} onClick={() => void save()}>ذخیرهٔ مقصد</button>
      </div>
    </section>
  );
}
