"use client";

import Link from "next/link";
import { useEffect } from "react";

import { DotCount, DotGlyph, EmptyLine, Ledger, Masthead, Pill, Region, Row } from "../components/console";
import { useCan } from "../components/finance";
import { Icon, type Glyph } from "../components/icons";
import { useOverview } from "../components/overview";
import { SupportQueue } from "../components/support-summary";
import { useAdmin } from "../components/session";
import { StateCard } from "../components/ui";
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
import Pulse from "../components/pages/pulse";
import Workboard from "../components/pages/workboard";
import { Sections, useSection } from "../components/sections";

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

const n = (value: number) => value.toLocaleString("fa-IR-u-nu-latn");

function greeting(): string {
  const hour = new Date().getHours();
  return hour < 5 ? "شب بخیر" : hour < 12 ? "صبح بخیر" : hour < 17 ? "روز بخیر" : "عصر بخیر";
}

function Summary() {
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
  const waiting = open.reduce((total, item) => total + item.count, 0);
  const capped = open.some((item) => item.capped);
  const lead = open[0];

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
  const showQueues = !(status === "forbidden" && support);
  const total = `${n(waiting)}${capped ? "+" : ""}`;

  return (
    <div className="mc">
      <div className="mc-head">
        <Masthead
          title={greeting()}
          lede={
            profile.permissions.length === 0
              ? "هنوز دسترسی عملیاتی به این حساب داده نشده است؛ از مالک سامانه بخواهید نقش مناسب را تعیین کند."
              : "کارهایی که همین حالا به تصمیم شما نیاز دارند، بر اساس دسترسی‌تان."
          }
          actions={
            showQueues && status !== "forbidden" ? (
              <>
                {fetchedAt ? (
                  <span className="stamp-line muted">
                    <time dateTime={data?.observed_at} title={dateTime(data?.observed_at)}>به‌روزشده {ago(data?.observed_at)}</time>
                    {stale ? <Pill tone="warn">قدیمی</Pill> : null}
                  </span>
                ) : null}
                <button type="button" className="icon-btn" aria-label="به‌روزرسانی" onClick={refresh} disabled={status === "loading"}>
                  <Icon name="refresh" size={18} />
                </button>
              </>
            ) : null
          }
        />
      </div>

      <div className="mc-main">
        {status === "error" ? (
          <StateCard
            icon="alert"
            title={data ? "به‌روزرسانی انجام نشد" : "دریافت وضعیت انجام نشد"}
            text={data ? "آخرین داده‌های دریافت‌شده در زیر نمایش داده می‌شود و ممکن است قدیمی باشد." : "اتصال به سامانه برقرار نشد. دوباره تلاش کنید."}
            action={{ label: "تلاش دوباره", onClick: refresh }}
          />
        ) : null}
        {status === "loading" && !data ? <div className="mc-slab" aria-busy="true" style={{ minHeight: 180 }} /> : null}
        {(status === "forbidden" && !support) || (data && items.length === 0 && !support) ? (
          <EmptyLine glyph="dot">برای نقش شما صف عملیاتی تعریف نشده است. از جست‌وجو یا فضاهای کاری استفاده کنید.</EmptyLine>
        ) : null}

        {data && items.length > 0 ? (
          <section className={`mc-slab${open.length ? "" : " calm"}`} aria-labelledby="mc-slab-title">
            <div className="mc-slab-top">
              <div className="mc-slab-label">
                <span id="mc-slab-title">{open.length ? "منتظر تصمیم شما" : "همه‌چیز مرتب است"}</span>
                <strong>
                  {open.length ? `${n(open.length)} صف با مورد باز` : "در صف‌هایی که به آن‌ها دسترسی دارید، موردی منتظر نیست."}
                </strong>
              </div>
              <DotCount value={total} label={`${total} مورد در انتظار`} />
            </div>
            <div className="mc-slab-dots" aria-hidden="true">
              {items.map((item) => <i key={item.key} data-u={item.urgency} />)}
            </div>
            {lead ? (
              <div className="mc-slab-foot">
                <span>
                  {lead.urgency === "urgent" ? "فوری‌ترین: " : "اول: "}
                  <strong>{lead.meta.title}</strong>
                  {lead.oldest_at ? ` · قدیمی‌ترین ${ago(lead.oldest_at)}` : ""}
                </span>
                <Link href={lead.meta.href} className="btn sm">
                  شروع
                  <Icon name="chevron" size={16} />
                </Link>
              </div>
            ) : null}
          </section>
        ) : null}

        {open.length > 0 ? (
          <Region title="صف‌های باز" aside={<span>به ترتیب فوریت</span>}>
            <Ledger label="صف‌های باز">
              {open.map((item) => (
                <Row
                  key={item.key}
                  href={item.meta.href}
                  tone={item.urgency === "urgent" ? "urgent" : "attention"}
                  lead={<Icon name={SIGNAL_ICONS[item.key] ?? "info"} size={19} />}
                  title={item.meta.title}
                  sub={item.oldest_at ? `قدیمی‌ترین: ${ago(item.oldest_at)}` : item.meta.hint}
                  figure={<span aria-label={`${countLabel(item)} مورد`}>{countLabel(item)}</span>}
                  status={item.urgency === "urgent" ? <Pill tone="bad">فوری</Pill> : <Pill tone="warn">در انتظار</Pill>}
                />
              ))}
            </Ledger>
          </Region>
        ) : null}
        {clear.length > 0 ? (
          <nav className="mc-calm" aria-label="صف‌های بدون مورد">
            {clear.map((item) => (
              <Link key={item.key} href={item.meta.href}>
                <DotGlyph name="check" size={12} />
                {item.meta.title}
                <span className="fig">0</span>
              </Link>
            ))}
          </nav>
        ) : null}

        {support ? <SupportQueue /> : null}
      </div>

      <aside className="mc-side" aria-label="وضعیت و میان‌برها">
        {data ? (
          <Region title="وضعیت سامانه" aside={<Link href="/#pulse" className="btn quiet sm">جزئیات <Icon name="chevron" size={14} /></Link>}>
            <ul className="health">
              {pulse.map((entry) => {
                const tone = pulseTone(entry.status);
                return (
                  <li key={entry.label} data-s={tone}>
                    <DotGlyph name={tone === "good" ? "dot" : tone === "neutral" ? "wait" : "alert"} size={16} />
                    <span>{entry.label}</span>
                    <small>{(entry.labels ?? PULSE_LABELS)[entry.status]}</small>
                  </li>
                );
              })}
            </ul>
          </Region>
        ) : null}

        {quick.length > 0 ? (
          <Region title="دسترسی سریع">
            <div className="shortcuts">
              {quick.map((entry) => (
                <Link key={entry.href} href={entry.href}>
                  <Icon name={entry.icon} size={18} />
                  <span>{entry.text}</span>
                </Link>
              ))}
            </div>
          </Region>
        ) : null}

        <Region title="فضاهای کاری">
          <Ledger label="فضاهای کاری">
            {spaces.filter((space) => space.key !== "operations").map((space) => (
              <Row
                key={space.key}
                href={space.routes[0].path}
                tone="quiet"
                lead={<Icon name={space.icon} size={18} />}
                title={space.title}
                figure={<span className="fig">{n(space.routes.length)}</span>}
              />
            ))}
          </Ledger>
        </Region>
      </aside>
    </div>
  );
}

export default function Operations() {
  const allowed = useSection();
  return (
    <Sections
      sections={[
        { key: "summary", title: "خلاصه", allowed: true, render: () => <Summary /> },
        { key: "workboard", title: "کارتابل", allowed: allowed("/workboard"), render: () => <Workboard /> },
        { key: "pulse", title: "وضعیت سامانه", allowed: allowed("/pulse"), render: () => <Pulse /> },
      ]}
    />
  );
}
