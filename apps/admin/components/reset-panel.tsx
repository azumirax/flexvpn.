"use client";

import { useEffect, useState } from "react";

import { useAction } from "./hooks";
import { useAdmin } from "./session";
import { ConfirmDialog, HelpTip, Notice, Skeleton } from "./ui";

interface Offer {
  id: string;
  enabled: boolean;
}
interface Terms {
  display_name: string;
}
interface OfferRow {
  id: string;
  name: string;
  enabled: boolean;
}

// «ریست کانفیگ تست کاربر»: lets the customer claim the chosen test plan again. The backend
// keeps the earlier grants and appends a reset record; nothing is deleted.
export function ResetPanel({ userId }: { userId: string }) {
  const { api, profile } = useAdmin();
  const action = useAction();
  const [offers, setOffers] = useState<OfferRow[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [target, setTarget] = useState<OfferRow | "all" | null>(null);
  const [reason, setReason] = useState("");
  const [done, setDone] = useState<string | null>(null);
  const canManage = profile.is_owner || profile.permissions.includes("trials.manage");

  useEffect(() => {
    let live = true;
    void (async () => {
      const list = await api<Offer[]>("/api/admin/test-offers");
      if (!live) return;
      if (!list.ok) return void setFailed(true);
      const rows = await Promise.all(
        list.data.map(async (offer) => {
          const detail = await api<{ terms: Terms | null }>(`/api/admin/test-offers/${offer.id}`);
          return { id: offer.id, enabled: offer.enabled, name: detail.ok ? (detail.data.terms?.display_name ?? "—") : "—" };
        }),
      );
      if (live) setOffers(rows);
    })();
    return () => {
      live = false;
    };
  }, [api]);

  const close = () => {
    setTarget(null);
    setReason("");
    action.clear();
  };
  const confirm = async () => {
    if (!target || !reason.trim()) return;
    const path =
      target === "all"
        ? `/api/admin/test-offers/users/${userId}/reset-all`
        : `/api/admin/test-offers/${target.id}/users/${userId}/reset`;
    const result = await action.run("POST", path, { reason: reason.trim() });
    if (result.ok) {
      setDone(target === "all" ? "همهٔ پلن‌های تست برای این کاربر دوباره فعال شد." : `پلن «${target.name}» دوباره برای کاربر فعال شد.`);
      close();
    }
  };

  return (
    <section className="card stack">
      <h2>
        ریست کانفیگ تست کاربر
        <HelpTip title="ریست کانفیگ تست" text="با این گزینه کاربر می‌تواند دوباره از پلن تست انتخاب‌شده استفاده کند. سابقهٔ تست‌های قبلی حفظ می‌شود." />
      </h2>
      {done ? <Notice tone="good">{done}</Notice> : null}
      {failed ? <Notice>دریافت پلن‌های تست ممکن نبود.</Notice> : offers === null ? <Skeleton lines={2} /> : offers.length === 0 ? (
        <p className="muted">هنوز پلن تستی تعریف نشده است.</p>
      ) : (
        <ul className="list-plain">
          {offers.map((offer) => (
            <li key={offer.id} className="row">
              <span>{offer.name}</span>
              {canManage ? <button type="button" className="button ghost small" onClick={() => setTarget(offer)}>ریست</button> : null}
            </li>
          ))}
        </ul>
      )}
      {canManage && offers && offers.length > 1 ? (
        <button type="button" className="button ghost small" onClick={() => setTarget("all")}>ریست همهٔ تست‌ها</button>
      ) : null}
      {target ? (
        <ConfirmDialog
          title={target === "all" ? "ریست همهٔ تست‌های کاربر" : `ریست تست «${target.name}»`}
          summary={
            target === "all"
              ? "کاربر می‌تواند دوباره از همهٔ پلن‌های تست استفاده کند."
              : `کاربر می‌تواند دوباره از پلن تست «${target.name}» استفاده کند.`
          }
          confirmLabel="ریست انجام شود"
          danger={target === "all"}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void confirm()}
          onCancel={close}
        >
          <label className="field">
            <span className="field-label">دلیل (لازم)</span>
            <input value={reason} maxLength={1000} onChange={(event) => setReason(event.target.value)} />
          </label>
        </ConfirmDialog>
      ) : null}
    </section>
  );
}
