"use client";

import Link from "next/link";
import { useEffect } from "react";

import { useCan } from "../components/finance";
import { Icon, type Glyph } from "../components/icons";
import { useOverview } from "../components/overview";
import { SupportCards } from "../components/support-summary";
import { useAdmin } from "../components/session";
import { EmptyState, SkeletonCards, StateCard } from "../components/ui";
import { dateTime } from "../lib/format";
import {
  actionItems,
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
} from "../lib/operations";
import { workspaces } from "../lib/routes";

const SIGNAL_ICONS: Record<string, Glyph> = {
  payment_reviews_pending: "payments", refunds_pending_review: "refund", refunds_payout_pending: "bank",
  fulfillment_manual_review: "orders", fulfillment_delayed: "clock", services_error: "services",
  provider_operations_uncertain: "providers", sms_unprocessed: "sms",
};

// Frequently used destinations, shown only when the matching page is visible to this admin.
const QUICK: readonly { href: string; icon: Glyph; text: string; permission: string }[] = [
  { href: "/payments", icon: "payments", text: "صف بررسی پرداخت", permission: "payment_review.read" },
  { href: "/customers", icon: "users", text: "مشتریان", permission: "users.read" },
  { href: "/orders", icon: "orders", text: "سفارش‌ها", permission: "orders.read" },
  { href: "/services", icon: "services", text: "سرویس‌ها", permission: "subscriptions.read" },
  { href: "/services/new", icon: "plus", text: "ساخت سرویس دستی", permission: "subscriptions.manage" },
  { href: "/wallets", icon: "wallet", text: "کیف پول کاربران", permission: "wallet_admin.read" },
  { href: "/resellers", icon: "reseller", text: "نمایندگان", permission: "resellers.read" },
  { href: "/catalog", icon: "catalog", text: "پلن‌ها و قیمت", permission: "catalog.read" },
  { href: "/support", icon: "inbox", text: "صندوق پشتیبانی", permission: "support_tickets.read" },
  { href: "/broadcasts", icon: "broadcast", text: "ارسال همگانی", permission: "broadcasts.manage" },
];

function greeting(): string {
  const hour = new Date().getHours();
  return hour < 5 ? "شب بخیر" : hour < 12 ? "صبح بخیر" : hour < 17 ? "روز بخیر" : "عصر بخیر";
}

export default function MissionControl() {
  const { profile } = useAdmin();
  const can = useCan();
  const { status, data, fetchedAt, refresh, refreshIfOlder } = useOverview();
  const items = actionItems(data);
  const open = items.filter((item) => item.urgency !== "clear");
  const clear = items.filter((item) => item.urgency === "clear");
  const stale = snapshotStale(fetchedAt);
  const quick = QUICK.filter((entry) => can(entry.permission));
  const spaces = workspaces(profile.permissions);
  const support = can("support_tickets.read");

  useEffect(() => {
    refreshIfOlder(60_000);
  }, [refreshIfOlder]);

  const pulse: { label: string; status: PulseStatus; labels?: Record<PulseStatus, string> }[] = data
    ? [
        { label: "پایگاه داده", status: readinessStatus(data.readiness?.database) },
        { label: "صف و کش (Redis)", status: readinessStatus(data.readiness?.redis) },
        ...(data.sms_devices ? [{ label: "گوشی‌های پیامک", status: smsStatus(data.sms_devices) }] : []),
        ...(data.providers ? [{ label: "تأیید گروه‌های سرویس‌دهنده", status: providerStatus(data.providers), labels: PROVIDER_LABELS }] : []),
        ...(data.outbox ? [{ label: "صف پردازش", status: outboxStatus(data.outbox) }] : []),
      ]
    : [];
  const worst = pulse.find((entry) => entry.status === "error") ?? pulse.find((entry) => entry.status !== "healthy");

  return (
    <>
      <section className="hero">
        <h1>{greeting()}</h1>
        <p>
          {profile.permissions.length === 0
            ? "هنوز دسترسی عملیاتی به این حساب داده نشده است؛ از مالک سامانه بخواهید نقش مناسب را تعیین کند."
            : "کارهایی که همین حالا به تصمیم شما نیاز دارند، بر اساس دسترسی‌تان."}
        </p>
      </section>

      {status === "forbidden" && support ? null : (
      <div className="section-title">
        <h2>نیازمند اقدام</h2>
        <span className="stamp">
          {fetchedAt ? (
            <>
              <Icon name="clock" size={14} />
              <time dateTime={data?.observed_at} title={dateTime(data?.observed_at)}>به‌روزشده {ago(data?.observed_at)}</time>
              {stale ? <span className="chip warn">قدیمی</span> : null}
            </>
          ) : null}
          {status === "forbidden" ? null : (
            <button type="button" className="icon-button" aria-label="به‌روزرسانی" onClick={refresh} disabled={status === "loading"}>
              <Icon name="refresh" size={18} />
            </button>
          )}
        </span>
      </div>
      )}

      {status === "error" ? (
        <StateCard
          icon="alert"
          title={data ? "به‌روزرسانی انجام نشد" : "دریافت وضعیت انجام نشد"}
          text={data ? "آخرین داده‌های دریافت‌شده در زیر نمایش داده می‌شود و ممکن است قدیمی باشد." : "اتصال به سامانه برقرار نشد. دوباره تلاش کنید."}
          action={{ label: "تلاش دوباره", onClick: refresh }}
        />
      ) : null}
      {status === "loading" && !data ? <SkeletonCards count={3} /> : null}
      {(status === "forbidden" && !support) || (data && items.length === 0 && !support) ? (
        <section className="card state compact">
          <p>برای نقش شما صف عملیاتی تعریف نشده است. از جست‌وجو یا فضاهای کاری استفاده کنید.</p>
        </section>
      ) : null}
      {data && items.length > 0 && open.length === 0 ? (
        <EmptyState title="همه‌چیز مرتب است" text="در صف‌هایی که به آن‌ها دسترسی دارید، موردی منتظر نیست." />
      ) : null}
      {open.length > 0 ? (
        <div className="grid-cards">
          {open.map((item) => (
            <Link key={item.key} href={item.meta.href} className="action-card" data-urgency={item.urgency}>
              <span className="ac-icon"><Icon name={SIGNAL_ICONS[item.key] ?? "info"} /></span>
              <span className="ac-text">
                <strong>{item.meta.title}</strong>
                <span>
                  {item.oldest_at ? `قدیمی‌ترین: ${ago(item.oldest_at)}` : item.meta.hint}
                  {item.urgency === "urgent" ? " · فوری" : ""}
                </span>
              </span>
              <span className="ac-count" aria-label={`${countLabel(item)} مورد`}>{countLabel(item)}</span>
            </Link>
          ))}
        </div>
      ) : null}
      {clear.length > 0 ? (
        <div className="grid-cards" style={{ marginTop: open.length ? "0.75rem" : 0 }}>
          {clear.map((item) => (
            <Link key={item.key} href={item.meta.href} className="action-card" data-urgency="clear">
              <span className="ac-icon"><Icon name={SIGNAL_ICONS[item.key] ?? "info"} /></span>
              <span className="ac-text">
                <strong>{item.meta.title}</strong>
                <span>موردی در انتظار نیست</span>
              </span>
              <span className="ac-count">۰</span>
            </Link>
          ))}
        </div>
      ) : null}

      {support ? <SupportCards /> : null}

      {data ? (
        <>
          <div className="section-title">
            <h2>وضعیت سامانه</h2>
            <Link href="/pulse" className="button quiet small">جزئیات <Icon name="chevron" size={16} /></Link>
          </div>
          <Link href="/pulse" className="action-card" data-urgency={worst ? (worst.status === "error" ? "urgent" : "attention") : "clear"}>
            <span className="ac-icon"><Icon name="pulse" /></span>
            <span className="ac-text">
              <strong>{worst ? `${worst.label}: ${(worst.labels ?? PULSE_LABELS)[worst.status]}` : "در نشانه‌های بررسی‌شده مشکلی دیده نشد"}</strong>
              <span>{pulse.map((entry) => `${entry.label} ${entry.status === "healthy" ? "✓" : "•"}`).join("  ")}</span>
            </span>
            <span className={`chip ${pulseTone(worst?.status ?? "healthy")}`}>{worst ? (worst.labels ?? PULSE_LABELS)[worst.status] : "بدون مشکل مشاهده‌شده"}</span>
          </Link>
        </>
      ) : null}

      {quick.length > 0 ? (
        <>
          <div className="section-title"><h2>دسترسی سریع</h2></div>
          <div className="quick-grid">
            {quick.map((entry) => (
              <Link key={entry.href} href={entry.href} className="quick-link">
                <Icon name={entry.icon} size={20} />
                <span>{entry.text}</span>
              </Link>
            ))}
          </div>
        </>
      ) : null}

      <div className="section-title"><h2>فضاهای کاری</h2></div>
      <div className="quick-grid">
        {spaces.filter((space) => space.key !== "operations").map((space) => (
          <Link key={space.key} href={space.routes[0].path} className="quick-link">
            <Icon name={space.icon} size={20} />
            <span>{space.title} <span className="muted">({space.routes.length.toLocaleString("fa-IR")})</span></span>
          </Link>
        ))}
      </div>
    </>
  );
}
