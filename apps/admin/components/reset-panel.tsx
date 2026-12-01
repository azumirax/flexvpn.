"use client";

import { useEffect, useState } from "react";

import { EmptyLine, Ledger, Pill, Region, Row } from "./console";
import { useAction, useLoad } from "./hooks";
import { Icon } from "./icons";
import { useAdmin } from "./session";
import { ConfirmDialog, LoadGate, Notice, Skeleton } from "./ui";
import { dateTime } from "../lib/format";
import { formatBytes } from "../lib/money";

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
  const [generation, setGeneration] = useState(0);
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
      setGeneration((value) => value + 1);
      setDone(target === "all" ? "همهٔ پلن‌های تست برای این کاربر دوباره فعال شد." : `پلن «${target.name}» دوباره برای کاربر فعال شد.`);
      close();
    }
  };

  const names = new Map((offers ?? []).map((offer) => [offer.id, offer.name]));
  return (
    <div className="stack">
      <Region
        title="فعال‌سازی مجدد تست رایگان"
        help={{ title: "فعال‌سازی مجدد تست رایگان", text: "با این گزینه مشتری می‌تواند دوباره از پلن تست انتخاب‌شده استفاده کند. سابقهٔ تست‌های قبلی حفظ می‌شود." }}
        aside={canManage && offers && offers.length > 1 ? <button type="button" className="btn ghost sm" onClick={() => setTarget("all")}>فعال‌سازی مجدد همهٔ تست‌های رایگان</button> : null}
      >
        {done ? <Notice tone="good">{done}</Notice> : null}
        {failed ? <Notice>دریافت پلن‌های تست ممکن نبود.</Notice> : offers === null ? <Skeleton lines={2} /> : offers.length === 0 ? (
          <EmptyLine glyph="dot">هنوز پلن تستی تعریف نشده است.</EmptyLine>
        ) : (
          <Ledger label="پلن‌های تست">
            {offers.map((offer) => (
              <Row
                key={offer.id}
                lead={<Icon name="test" size={18} />}
                title={offer.name}
                status={offer.enabled ? <Pill tone="good">فعال</Pill> : <Pill>غیرفعال</Pill>}
                trail={canManage ? <button type="button" className="btn ghost sm" onClick={() => setTarget(offer)}>فعال‌سازی مجدد</button> : null}
              />
            ))}
          </Ledger>
        )}
      </Region>
      <TrialHistory key={generation} userId={userId} names={names} />
      {target ? (
        <ConfirmDialog
          title={target === "all" ? "فعال‌سازی مجدد همهٔ تست‌های رایگان این مشتری" : `فعال‌سازی مجدد تست «${target.name}»`}
          summary={
            target === "all"
              ? "کاربر می‌تواند دوباره از همهٔ پلن‌های تست استفاده کند."
              : `کاربر می‌تواند دوباره از پلن تست «${target.name}» استفاده کند.`
          }
          confirmLabel="فعال‌سازی مجدد شود"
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
    </div>
  );
}

interface TestGrant {
  id: string;
  offer_id: string;
  traffic_bytes: number;
  duration_seconds: number;
  reset_generation: number;
  created_at: string;
}
interface TestReset { id: string; offer_id: string | null; actor_admin_id: string; reason: string; created_at: string }

// G8: read-only history next to the reset actions — every test grant the customer received and
// every reset an admin recorded (GET test-grants?user_id, GET test-offer-resets/{user}).
function TrialHistory({ userId, names }: { userId: string; names: Map<string, string> }) {
  const grants = useLoad<TestGrant[]>(`/api/admin/test-grants?user_id=${userId}&limit=100`);
  const resets = useLoad<TestReset[]>(`/api/admin/test-offer-resets/${userId}?limit=100`);
  const offer = (id: string | null) => (id ? (names.get(id) ?? "پلن تست") : "همهٔ پلن‌های تست");
  return (
    <>
      <Region title="سابقهٔ تست‌های دریافتی" aside={<span>فقط‌خواندنی</span>}>
        <LoadGate status={grants.status === "ready" && !grants.data ? "loading" : grants.status} onRetry={grants.reload}>
          {grants.data?.length === 0 ? <EmptyLine glyph="dot">این کاربر هنوز سرویس تستی دریافت نکرده است.</EmptyLine> : null}
          {grants.data?.length ? (
            <Ledger label="تست‌های دریافتی">
              {grants.data.map((grant) => (
                <Row
                  key={grant.id}
                  lead={<Icon name="test" size={18} />}
                  title={offer(grant.offer_id)}
                  sub={<><bdi dir="ltr">{formatBytes(grant.traffic_bytes)}</bdi> · {durationText(grant.duration_seconds)} · {dateTime(grant.created_at)}</>}
                  status={<Pill>دفعهٔ فعال‌سازی مجدد <bdi dir="ltr">{grant.reset_generation}</bdi></Pill>}
                />
              ))}
            </Ledger>
          ) : null}
        </LoadGate>
      </Region>
      <Region title="سابقهٔ فعال‌سازی مجدد تست رایگان" aside={<span>فقط‌خواندنی</span>}>
        <LoadGate status={resets.status === "ready" && !resets.data ? "loading" : resets.status} onRetry={resets.reload}>
          {resets.data?.length === 0 ? <EmptyLine glyph="dot">برای این مشتری فعال‌سازی مجددی ثبت نشده است.</EmptyLine> : null}
          {resets.data?.length ? (
            <Ledger label="فعال‌سازی‌های مجدد تست رایگان">
              {resets.data.map((reset) => (
                <Row
                  key={reset.id}
                  lead={<Icon name="refresh" size={18} />}
                  title={`فعال‌سازی مجدد ${offer(reset.offer_id)}`}
                  sub={`${reset.reason} · ${dateTime(reset.created_at)}`}
                  status={<Pill>ادمین <bdi dir="ltr">{reset.actor_admin_id.slice(0, 8)}</bdi></Pill>}
                />
              ))}
            </Ledger>
          ) : null}
        </LoadGate>
      </Region>
    </>
  );
}

function durationText(seconds: number): string {
  if (seconds % 86_400 === 0) return `${(seconds / 86_400).toLocaleString("fa-IR-u-nu-latn")} روز`;
  if (seconds % 3600 === 0) return `${(seconds / 3600).toLocaleString("fa-IR-u-nu-latn")} ساعت`;
  return `${Math.round(seconds / 60).toLocaleString("fa-IR-u-nu-latn")} دقیقه`;
}
