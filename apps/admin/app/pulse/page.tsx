"use client";

import { useEffect, type ReactNode } from "react";

import { useLoad } from "../../components/hooks";
import { useOverview } from "../../components/overview";
import { useAdmin } from "../../components/session";
import { Icon } from "../../components/icons";
import { PageHeader, Skeleton, StateCard } from "../../components/ui";
import { DEVICE_HEALTH } from "../../lib/finance";
import { dateTime } from "../../lib/format";
import {
  ago,
  countLabel,
  outboxStatus,
  providerStatus,
  PROVIDER_LABELS,
  PULSE_LABELS,
  pulseTone,
  readinessStatus,
  smsStatus,
  snapshotStale,
  type PulseStatus,
} from "../../lib/operations";
import { routeFor } from "../../lib/routes";

function Row({ title, status, detail, labels = PULSE_LABELS }: { title: string; status: PulseStatus; detail: ReactNode; labels?: Record<PulseStatus, string> }) {
  const tone = pulseTone(status);
  return (
    <div className="pulse-row">
      <span className={`pulse-dot ${tone}`} aria-hidden="true" />
      <span className="pr-text">
        <strong>{title}</strong>
        <span>{detail}</span>
      </span>
      <span className={`chip ${tone}`}>{labels[status]}</span>
    </div>
  );
}

interface ChatCleanup { categories: Record<string, Record<string, number>>; due_now: number; failures: Record<string, number> }

// P5 chat hygiene (counts only): routine bot messages waiting for removal and failed removals.
function ChatCleanupRow() {
  const { profile } = useAdmin();
  const allowed = profile.is_owner || profile.permissions.includes("audit.read");
  const cleanup = useLoad<ChatCleanup>(allowed ? "/api/admin/operations/chat-cleanup" : null);
  // An older backend (or any unexpected body) simply hides the row; it never breaks Pulse.
  const valid = typeof cleanup.data?.categories === "object" && cleanup.data.categories !== null && typeof cleanup.data.failures === "object" && cleanup.data.failures !== null && typeof cleanup.data.due_now === "number";
  if (!allowed || !cleanup.data || !valid) return null;
  const pending = Object.values(cleanup.data.categories).reduce((sum, row) => sum + (row.pending ?? 0), 0);
  const failed = Object.values(cleanup.data.failures).reduce((sum, value) => sum + value, 0);
  const status: PulseStatus = failed > 0 ? "warning" : "healthy";
  return (
    <Row
      title="پاک‌سازی پیام‌های روزمرهٔ ربات"
      status={status}
      detail={`در انتظار: ${pending.toLocaleString("fa-IR-u-nu-latn")} · موعد رسیده: ${cleanup.data.due_now.toLocaleString("fa-IR-u-nu-latn")} · ناموفق (7 روز اخیر): ${failed.toLocaleString("fa-IR-u-nu-latn")}`}
    />
  );
}

export default function Pulse() {
  const { status, data, fetchedAt, refresh, refreshIfOlder } = useOverview();
  const help = routeFor("/pulse")?.help;
  useEffect(() => {
    refreshIfOlder(30_000);
  }, [refreshIfOlder]);
  const stale = snapshotStale(fetchedAt);
  const readiness = data?.readiness ?? undefined;
  return (
    <>
      <PageHeader
        title="وضعیت سامانه"
        help={help}
        subtitle={
          data ? (
            <>
              زمان مشاهدهٔ سرور: <time dateTime={data.observed_at}>{dateTime(data.observed_at)}</time>
              {stale ? " · این نما قدیمی است؛ به‌روزرسانی کنید." : ""}
            </>
          ) : undefined
        }
        actions={
          <button type="button" className="button ghost small" onClick={refresh} disabled={status === "loading"}>
            <Icon name="refresh" size={18} /> به‌روزرسانی
          </button>
        }
      />
      {status === "error" ? (
        <StateCard icon="alert" title="دریافت وضعیت انجام نشد" text={data ? "آخرین مشاهده در زیر باقی مانده و ممکن است قدیمی باشد." : "دوباره تلاش کنید."} action={{ label: "تلاش دوباره", onClick: refresh }} />
      ) : null}
      {!data && status === "loading" ? <section className="card"><Skeleton lines={5} /></section> : null}
      {data ? (
        <div className="stack">
          <div className="pulse-grid">
            <Row title="پایگاه داده" status={readinessStatus(readiness?.database)} detail="اتصال سرور به پایگاه داده در لحظهٔ مشاهده" />
            <Row title="نسخهٔ ساختار داده" status={readinessStatus(readiness?.schema)} detail="هم‌خوانی مهاجرت‌های پایگاه داده با نسخهٔ برنامه" />
            <Row title="Redis (صف و کش)" status={readinessStatus(readiness?.redis)} detail="پاسخ Redis به درخواست سلامت" />
            {data.sms_devices ? (
              <Row
                title="گوشی‌های پیامک بانکی"
                status={smsStatus(data.sms_devices)}
                detail={
                  data.sms_devices.total === 0
                    ? "گوشی‌ای ثبت نشده است."
                    : `${Object.entries(data.sms_devices.health).filter(([, count]) => count > 0).map(([key, count]) => `${DEVICE_HEALTH[key] ?? key}: ${count.toLocaleString("fa-IR-u-nu-latn")}`).join("، ")} · آخرین ضربان ${ago(data.sms_devices.last_heartbeat_at)}`
                }
              />
            ) : null}
            {data.providers ? (
              <Row
                title="تأیید گروه‌های PasarGuard"
                labels={PROVIDER_LABELS}
                status={providerStatus(data.providers)}
                detail={`${data.providers.enabled_connections.toLocaleString("fa-IR-u-nu-latn")} اتصال فعال · آخرین تأیید گروه‌ها ${ago(data.providers.latest_group_verified_at)}. این زمان آخرین بررسی ثبت‌شده است، نه سلامت زندهٔ پنل.`}
              />
            ) : null}
            {data.outbox ? (
              <Row
                title="صف پردازش پس‌زمینه"
                status={outboxStatus(data.outbox)}
                detail={`در صف: ${countLabel(data.outbox.pending)} (قدیمی‌ترین ${ago(data.outbox.pending.oldest_at)}) · ناموفق: ${countLabel(data.outbox.failed)}`}
              />
            ) : null}
            <ChatCleanupRow />
          </div>
          <section className="card soft">
            <h2>آنچه این صفحه نشان نمی‌دهد</h2>
            <p className="muted">
              ترافیک شبکه، پینگ، مصرف پردازنده، زمان کارکرد، تعداد کاربران متصل و سلامت زندهٔ سرورهای پنل در این سامانه اندازه‌گیری نمی‌شوند و
              به همین دلیل نمایش داده نمی‌شوند. بخش‌هایی که به آن‌ها دسترسی ندارید نیز پنهان هستند.
            </p>
          </section>
        </div>
      ) : null}
    </>
  );
}
