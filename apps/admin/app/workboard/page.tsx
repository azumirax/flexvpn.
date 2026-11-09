"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import { useCan, type CustomerRef, type Paged } from "../../components/finance";
import { useLoad } from "../../components/hooks";
import { Icon } from "../../components/icons";
import { useOverview } from "../../components/overview";
import { PageHeader, Skeleton } from "../../components/ui";
import { ORDER_KIND, ORDER_STATUS, REFUND_STATES } from "../../lib/finance";
import { dateTime, label, SERVICE_STATES, telegramLabel } from "../../lib/format";
import { formatTomanExact } from "../../lib/money";
import { ago, countLabel } from "../../lib/operations";
import { routeFor } from "../../lib/routes";
import { CATEGORIES, type TicketPage } from "../../lib/support";

// Read-only view of the EXISTING lifecycle states: order (pending → reserved → paid), payment
// review, fulfillment and the resulting service. Lanes are links; nothing can be dragged, and
// every decision stays in its original screen with its own permission, idempotency and audit.

interface OrderRow { id: string; kind: string; product_name: string; purchaser: CustomerRef; service_amount_rial: number; created_at: string }
interface ReviewRow { id: string; customer: CustomerRef; expected_amount_rial: number; created_at: string }
interface ServiceRow { id: string; label: string | null; plan_name: string | null; telegram_id: number | null; username: string | null; created_at: string }
interface RefundRow { id: string; state: string; created_at: string }

function Lane({
  step,
  title,
  count,
  href,
  status,
  children,
  note,
}: {
  step: string;
  title: string;
  count: string | null;
  href: string;
  status: "loading" | "ready" | "error" | "forbidden" | "missing";
  children: ReactNode;
  note?: ReactNode;
}) {
  return (
    <section className="flow-lane" aria-label={title}>
      <header>
        <span>
          <span className="flow-step">{step}</span>
          <br />
          <strong>{title}</strong>
        </span>
        <span className="flow-count">{status === "ready" && count !== null ? count : status === "loading" ? "…" : "—"}</span>
      </header>
      {status === "loading" ? <Skeleton lines={2} /> : null}
      {status === "error" ? <p className="muted" role="alert">دریافت این ستون انجام نشد.</p> : null}
      {status === "forbidden" ? <p className="muted">برای این ستون دسترسی ندارید.</p> : null}
      {status === "ready" ? children : null}
      {note}
      <Link href={href} className="button ghost small">
        مشاهدهٔ صف <Icon name="chevron" size={16} />
      </Link>
    </section>
  );
}

function OrderLane({ step, status: orderStatus, hint }: { step: string; status: string; hint: string }) {
  const load = useLoad<Paged<OrderRow>>(`/api/admin/orders?page=1&page_size=5&status=${orderStatus}`);
  return (
    <Lane step={step} title={label(ORDER_STATUS, orderStatus)} count={load.data ? load.data.total.toLocaleString("fa-IR-u-nu-latn") : null} href={`/orders?status=${orderStatus}`} status={load.status === "ready" && !load.data ? "loading" : load.status}>
      {load.data?.items.length ? (
        load.data.items.map((order) => (
          <Link key={order.id} href={`/orders/${order.id}`} className="flow-item">
            <strong>{order.product_name}</strong>
            <span className="muted">
              {label(ORDER_KIND, order.kind)} · <bdi dir="ltr">{telegramLabel(order.purchaser.username, order.purchaser.telegram_id)}</bdi> · {ago(order.created_at)}
            </span>
          </Link>
        ))
      ) : (
        <p className="muted">{hint}</p>
      )}
    </Lane>
  );
}

function ServiceLane({ step, state }: { step: string; state: string }) {
  const load = useLoad<Paged<ServiceRow>>(`/api/admin/services?page=1&page_size=5&state=${state}`);
  return (
    <Lane step={step} title={`سرویس‌های ${label(SERVICE_STATES, state)}`} count={load.data ? load.data.total.toLocaleString("fa-IR-u-nu-latn") : null} href={`/services?state=${state}`} status={load.status === "ready" && !load.data ? "loading" : load.status}>
      {load.data?.items.length ? (
        load.data.items.map((service) => (
          <Link key={service.id} href={`/services/${service.id}`} className="flow-item">
            <strong>{service.label ?? service.plan_name ?? "سرویس"}</strong>
            <span className="muted"><bdi dir="ltr">{telegramLabel(service.username, service.telegram_id)}</bdi> · {ago(service.created_at)}</span>
          </Link>
        ))
      ) : (
        <p className="muted">موردی نیست.</p>
      )}
    </Lane>
  );
}

function ReviewLane() {
  const load = useLoad<Paged<ReviewRow>>("/api/admin/payments/reviews?page=1&page_size=5&state=pending");
  return (
    <Lane step="3 · تصمیم ادمین" title="بررسی پرداخت" count={load.data ? load.data.total.toLocaleString("fa-IR-u-nu-latn") : null} href="/payments" status={load.status === "ready" && !load.data ? "loading" : load.status}>
      {load.data?.items.length ? (
        load.data.items.map((review) => (
          <Link key={review.id} href={`/payments/${review.id}`} className="flow-item">
            <strong className="money">{formatTomanExact(review.expected_amount_rial)}</strong>
            <span className="muted"><bdi dir="ltr">{telegramLabel(review.customer.username, review.customer.telegram_id)}</bdi> · {ago(review.created_at)}</span>
          </Link>
        ))
      ) : (
        <p className="muted">رسیدی در انتظار بررسی نیست.</p>
      )}
    </Lane>
  );
}

function RefundLane() {
  const load = useLoad<RefundRow[]>("/api/admin/refunds?state=PENDING_REVIEW&limit=5&offset=0");
  const { data } = useOverview();
  const signal = data?.signals.find((item) => item.key === "refunds_pending_review");
  return (
    <Lane step="پس از تسویه" title="درخواست بازپرداخت" count={signal ? countLabel(signal) : load.data ? `${load.data.length.toLocaleString("fa-IR-u-nu-latn")}${load.data.length === 5 ? "+" : ""}` : null} href="/refunds?state=PENDING_REVIEW" status={load.status === "ready" && !load.data ? "loading" : load.status}>
      {load.data?.length ? (
        load.data.map((refund) => (
          <Link key={refund.id} href={`/refunds/${refund.id}`} className="flow-item">
            <strong>{label(REFUND_STATES, refund.state)}</strong>
            <span className="muted">{dateTime(refund.created_at)}</span>
          </Link>
        ))
      ) : (
        <p className="muted">درخواستی در انتظار نیست.</p>
      )}
    </Lane>
  );
}

// Read-only: the oldest tickets waiting for an admin; replying/closing happens in the inbox only.
function SupportLane() {
  const load = useLoad<TicketPage>("/api/admin/support/tickets?queue=waiting&page=1&page_size=5");
  return (
    <Lane step="پشتیبانی" title="تیکت‌های در انتظار پاسخ" count={load.data ? load.data.total.toLocaleString("fa-IR-u-nu-latn") : null} href="/support?queue=waiting" status={load.status === "ready" && !load.data ? "loading" : load.status}>
      {load.data?.items.length ? (
        load.data.items.map((ticket) => (
          <Link key={ticket.id} href={`/support/${ticket.id}`} className="flow-item">
            <strong>#{ticket.number.toLocaleString("fa-IR-u-nu-latn", { useGrouping: false })} · {label(CATEGORIES, ticket.category)}{ticket.priority === "high" ? " · فوری" : ""}</strong>
            <span className="muted"><bdi dir="ltr">{telegramLabel(ticket.customer.username, ticket.customer.telegram_id)}</bdi> · {ago(ticket.last_message_at)}</span>
          </Link>
        ))
      ) : (
        <p className="muted">تیکتی منتظر پاسخ نیست.</p>
      )}
    </Lane>
  );
}

function FulfillmentNote() {
  const { data } = useOverview();
  const manual = data?.signals.find((item) => item.key === "fulfillment_manual_review");
  const delayed = data?.signals.find((item) => item.key === "fulfillment_delayed");
  if (!manual && !delayed) return null;
  return (
    <div className="stack tight">
      <Link href="/orders?fulfillment=manual_review" className="flow-item">
        <strong>تحویل نیازمند بررسی: {manual ? countLabel(manual) : "—"}</strong>
        <span className="muted">{manual?.oldest_at ? `قدیمی‌ترین ${ago(manual.oldest_at)}` : "موردی نیست"}</span>
      </Link>
      <Link href="/orders?fulfillment=delayed" className="flow-item">
        <strong>تحویل با تأخیر: {delayed ? countLabel(delayed) : "—"}</strong>
        <span className="muted">{delayed?.oldest_at ? `اولین خطا ${ago(delayed.oldest_at)}` : "موردی نیست"}</span>
      </Link>
    </div>
  );
}

export default function Workboard() {
  const can = useCan();
  const help = routeFor("/workboard")?.help;
  const orders = can("orders.read");
  return (
    <>
      <PageHeader title="کارتابل" help={help} subtitle="مسیر واقعی سفارش تا سرویس و صف پشتیبانی، بر اساس وضعیت‌های ثبت‌شده در سرور. برای اقدام، مورد را باز کنید." />
      <div className="flow">
        {orders ? <OrderLane step="1 · ثبت سفارش" status="pending" hint="سفارشی در انتظار تأمین نیست." /> : null}
        {orders ? <OrderLane step="2 · کارت‌به‌کارت" status="reserved" hint="سفارشی در انتظار پرداخت نیست." /> : null}
        {can("payment_review.read") ? <ReviewLane /> : null}
        {orders ? (
          <section className="flow-lane" aria-label="تسویه و تحویل">
            <header>
              <span>
                <span className="flow-step">4 · تسویه و تحویل</span>
                <br />
                <strong>پرداخت‌شده</strong>
              </span>
            </header>
            <FulfillmentNote />
            <p className="muted">سفارش پرداخت‌شده پس از تسویه برای ساخت یا تمدید سرویس به سرویس‌دهنده ارسال می‌شود.</p>
            <Link href="/orders?status=paid" className="button ghost small">سفارش‌های پرداخت‌شده <Icon name="chevron" size={16} /></Link>
          </section>
        ) : null}
        {can("subscriptions.read") ? <ServiceLane step="5 · ساخت سرویس" state="provisioning" /> : null}
        {can("subscriptions.read") ? <ServiceLane step="نیازمند پیگیری" state="error" /> : null}
        {can("refunds.read") ? <RefundLane /> : null}
        {can("support_tickets.read") ? <SupportLane /> : null}
      </div>
    </>
  );
}
