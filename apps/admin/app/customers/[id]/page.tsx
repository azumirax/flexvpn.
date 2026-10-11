"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type ReactNode } from "react";

import { Money, type Paged } from "../../../components/finance";
import { useAction, useLoad } from "../../../components/hooks";
import { Icon } from "../../../components/icons";
import { Sheet } from "../../../components/layers";
import { ResetPanel } from "../../../components/reset-panel";
import { useAdmin } from "../../../components/session";
import { useToast } from "../../../components/toast";
import { Badge, ConfirmDialog, CopyValue, Field, HelpTip, LoadGate, Notice, StatusChip } from "../../../components/ui";
import type { Customer } from "../../../lib/customers";
import { ORDER_KIND, ORDER_STATUS, orderTone, REFUND_STATES, refundTone } from "../../../lib/finance";
import { dateTime, label, SERVICE_KINDS, SERVICE_STATES, telegramLabel } from "../../../lib/format";
import { stateTone } from "../../../lib/services";
import { CATEGORIES, ticketsPath, EMPTY_FILTERS, type TicketPage } from "../../../lib/support";

interface AdminItem {
  id: string;
  username: string | null;
  telegram_id: number;
  is_active: boolean;
}
interface ServiceRow {
  id: string;
  label: string | null;
  plan_name: string | null;
  kind: string;
  state: string;
  expiry_at: string | null;
}
interface OrderRow { id: string; kind: string; status: string; product_name: string; service_amount_rial: number; created_at: string; gift: boolean }
interface Balance { available_rial: number; held_rial: number }
interface Wallet { cash: Balance; promotional: Balance }
interface RefundRow { id: string; state: string; created_at: string; cash_rial: number; bank_rial: number }
interface ResellerView { reseller_active: boolean }

function BlockControl({ customer, onDone }: { customer: Customer; onDone: () => void }) {
  const action = useAction();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const next = !customer.blocked;
  const submit = async () => {
    if (!reason.trim()) return;
    const result = await action.run("POST", `/api/admin/customer-controls/users/${customer.user_id}/block`, {
      blocked: next,
      reason: reason.trim(),
    });
    if (result.ok) {
      setOpen(false);
      setReason("");
      onDone();
    }
  };
  return (
    <>
      <button type="button" className={`button small${next ? " danger" : ""}`} onClick={() => setOpen(true)}>
        {next ? "مسدودسازی کاربر" : "رفع مسدودی"}
      </button>
      {open ? (
        <ConfirmDialog
          title={next ? "مسدودسازی کاربر" : "رفع مسدودی کاربر"}
          summary={
            next
              ? `کاربر ${telegramLabel(customer.username, customer.telegram_id)} دیگر نمی‌تواند سفارش جدید ثبت کند.`
              : `کاربر ${telegramLabel(customer.username, customer.telegram_id)} دوباره می‌تواند از ربات استفاده کند.`
          }
          confirmLabel={next ? "مسدود شود" : "رفع مسدودی"}
          danger={next}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => {
            setOpen(false);
            action.clear();
          }}
        >
          <Field label="دلیل (لازم)">
            <input value={reason} maxLength={1000} onChange={(event) => setReason(event.target.value)} />
          </Field>
        </ConfirmDialog>
      ) : null}
    </>
  );
}

function AssignmentControl({ customer, onDone }: { customer: Customer; onDone: () => void }) {
  const action = useAction();
  const admins = useLoad<{ items: AdminItem[] }>("/api/admin/admins?page_size=50");
  const [open, setOpen] = useState(false);
  const [choice, setChoice] = useState(customer.assigned_admin_id ?? "");
  const chosen = admins.data?.items.find((admin) => admin.id === choice);
  const submit = async () => {
    const result = await action.run("POST", `/api/admin/customers/${customer.user_id}/assignment`, {
      admin_id: choice || null,
      expected_admin_id: customer.assigned_admin_id,
    });
    if (result.ok) {
      setOpen(false);
      onDone();
    }
  };
  return (
    <>
      <button type="button" className="button ghost small" onClick={() => setOpen(true)}>
        ارجاع به ادمین
      </button>
      {open ? (
        <ConfirmDialog
          title="ارجاع کاربر به ادمین"
          summary={
            choice
              ? `این کاربر فقط برای ${chosen?.username ? `@${chosen.username}` : "ادمین انتخاب‌شده"} (با دسترسی محدود) قابل مشاهده می‌شود.`
              : "ارجاع این کاربر برداشته می‌شود و فقط ادمین‌های با دسترسی کامل او را می‌بینند."
          }
          confirmLabel="ثبت ارجاع"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => {
            setOpen(false);
            action.clear();
          }}
        >
          <Field label="ادمین">
            <select value={choice} onChange={(event) => setChoice(event.target.value)}>
              <option value="">بدون ارجاع</option>
              {admins.data?.items.filter((admin) => admin.is_active).map((admin) => (
                <option key={admin.id} value={admin.id}>
                  {telegramLabel(admin.username, admin.telegram_id)}
                </option>
              ))}
            </select>
          </Field>
        </ConfirmDialog>
      ) : null}
    </>
  );
}

type Tab = "overview" | "services" | "orders" | "wallet" | "refunds" | "tickets" | "tests";

function Section({ title, href, more, children }: { title: string; href?: string; more?: string; children: ReactNode }) {
  return (
    <section className="card list">
      <div className="section-head">
        <h2>{title}</h2>
        {href ? <Link href={href} className="button quiet small">{more ?? "همه"} <Icon name="chevron" size={16} /></Link> : null}
      </div>
      {children}
    </section>
  );
}

function Loading({ status }: { status: string }) {
  if (status === "loading") return <p className="muted" aria-busy="true">در حال دریافت…</p>;
  if (status === "error") return <Notice>دریافت این بخش ممکن نبود.</Notice>;
  if (status === "forbidden") return <p className="muted">برای این بخش دسترسی ندارید.</p>;
  return null;
}

// Flex 360: one workspace over the existing per-domain endpoints. Each section loads only when
// the session holds its permission; the backend still authorizes every request.
export default function CustomerDetail() {
  const { id } = useParams<{ id: string }>();
  const { profile } = useAdmin();
  const toast = useToast();
  const { status, data, reload } = useLoad<Customer>(`/api/admin/customers/${id}`);
  const can = (code: string) => profile.is_owner || profile.permissions.includes(code);
  const globalManage = profile.is_owner || profile.scopes?.["users.manage"] === "global";
  const [tab, setTab] = useState<Tab>("overview");
  const [actionsOpen, setActionsOpen] = useState(false);
  const services = useLoad<Paged<ServiceRow>>(can("subscriptions.read") ? `/api/admin/services?user_id=${id}&page_size=10` : null);
  const orders = useLoad<Paged<OrderRow>>(can("orders.read") ? `/api/admin/orders?user_id=${id}&page_size=10` : null);
  const wallet = useLoad<Wallet>(can("wallet_admin.read") ? `/api/admin/wallets/${id}` : null);
  const refunds = useLoad<RefundRow[]>(can("refunds.read") ? `/api/admin/refunds?user_id=${id}&limit=10` : null);
  const tickets = useLoad<TicketPage>(can("support_tickets.read") ? ticketsPath({ ...EMPTY_FILTERS, queue: "all" }, id) : null);
  const reseller = useLoad<ResellerView>(can("resellers.read") && data ? `/api/admin/resellers/resolve?telegram_id=${data.telegram_id}` : null);

  const tabs = ([
    ["overview", "نمای کلی", true],
    ["services", "سرویس‌ها", can("subscriptions.read")],
    ["orders", "سفارش‌ها", can("orders.read")],
    ["wallet", "کیف پول", can("wallet_admin.read")],
    ["refunds", "بازپرداخت", can("refunds.read")],
    ["tickets", "تیکت‌ها", can("support_tickets.read")],
    ["tests", "تست رایگان", can("trials.read")],
  ] as const).filter(([, , visible]) => visible);

  const done = () => {
    reload();
    toast("تغییر ثبت شد.", "good");
  };
  const actions = data ? (
    <div className="stack tight">
      {can("users.block") ? <BlockControl customer={data} onDone={done} /> : null}
      {globalManage && can("users.manage") ? <AssignmentControl customer={data} onDone={done} /> : null}
      {can("subscriptions.manage") ? <Link className="button ghost small" href="/services/new">ساخت سرویس دستی (بدون کسر از کیف پول)</Link> : null}
      {can("wallet_admin.read") ? <Link className="button ghost small" href={`/wallets/${data.user_id}`}>مدیریت کیف پول</Link> : null}
      {can("resellers.read") ? <Link className="button ghost small" href="/resellers">وضعیت نمایندگی</Link> : null}
      {can("support_tickets.read") && tickets.data?.items.some((ticket) => ticket.status === "open") ? (
        <Link className="button ghost small" href={`/support/${tickets.data.items.find((ticket) => ticket.status === "open")?.id}`}>گفت‌وگوی باز پشتیبانی</Link>
      ) : null}
    </div>
  ) : null;
  const hasActions = Boolean(data && (can("users.block") || (globalManage && can("users.manage")) || can("subscriptions.manage") || can("wallet_admin.read") || can("resellers.read") || Boolean(tickets.data?.items.some((ticket) => ticket.status === "open"))));

  const serviceList = (limit?: number) => (
    <>
      <Loading status={services.status} />
      {services.data && services.data.items.length === 0 ? <p className="muted">سرویسی ندارد.</p> : null}
      <ul>
        {services.data?.items.slice(0, limit).map((service) => (
          <li key={service.id} className="row-item">
            <Link className="item-link" href={`/services/${service.id}`}>
              <strong>{service.label ?? service.plan_name ?? "سرویس"}</strong>
              <span className="muted">{label(SERVICE_KINDS, service.kind)}{service.expiry_at ? ` · انقضا ${dateTime(service.expiry_at)}` : ""}</span>
            </Link>
            <span><Badge tone={stateTone(service.state)}>{label(SERVICE_STATES, service.state)}</Badge></span>
          </li>
        ))}
      </ul>
    </>
  );
  const orderList = (limit?: number) => (
    <>
      <Loading status={orders.status} />
      {orders.data && orders.data.items.length === 0 ? <p className="muted">سفارشی ثبت نکرده است.</p> : null}
      <ul>
        {orders.data?.items.slice(0, limit).map((order) => (
          <li key={order.id} className="row-item">
            <Link className="item-link" href={`/orders/${order.id}`}>
              <strong>{order.product_name}</strong>
              <span className="muted">{label(ORDER_KIND, order.kind)}{order.gift ? " · هدیه" : ""} · {dateTime(order.created_at)}</span>
            </Link>
            <span><Money rial={order.service_amount_rial} /></span>
            <span><Badge tone={orderTone(order.status)}>{label(ORDER_STATUS, order.status)}</Badge></span>
          </li>
        ))}
      </ul>
    </>
  );

  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data ? (
        <div className="c360">
          <div className="c360-main">
            <section className="card">
              <div className="identity">
                <span className="avatar" aria-hidden="true">{(data.username ?? "#").slice(0, 1).toUpperCase()}</span>
                <div>
                  <h1 dir="ltr" style={{ justifyContent: "flex-end" }}>{telegramLabel(data.username, data.telegram_id)}</h1>
                  <div className="chips">
                    {data.blocked ? <StatusChip tone="bad">مسدود</StatusChip> : <StatusChip tone="good">فعال</StatusChip>}
                    {reseller.data?.reseller_active ? <StatusChip tone="info">نماینده</StatusChip> : null}
                    {data.assigned_admin_id ? <StatusChip>ارجاع به {data.assigned_admin_username ? <bdi dir="ltr">@{data.assigned_admin_username}</bdi> : "یک ادمین"}</StatusChip> : null}
                  </div>
                </div>
              </div>
              {hasActions ? (
                <button type="button" className="button block mobile-actions" onClick={() => setActionsOpen(true)} aria-haspopup="dialog">
                  اقدامات مشتری
                </button>
              ) : null}
            </section>

            <div className="tabs" role="tablist" aria-label="بخش‌های مشتری">
              {tabs.map(([key, text]) => (
                <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => setTab(key)}>
                  {text}
                </button>
              ))}
            </div>

            {tab === "overview" ? (
              <>
                <section className="card">
                  <div className="kv">
                    <div><span>شناسهٔ تلگرام</span><strong><CopyValue value={String(data.telegram_id)} label="شناسهٔ تلگرام" /></strong></div>
                    <div><span>عضویت</span><strong>{dateTime(data.created_at)}</strong></div>
                    <div><span>تعداد سرویس</span><strong>{data.service_count.toLocaleString("fa-IR")}</strong></div>
                    {orders.data ? <div><span>سفارش‌ها</span><strong>{orders.data.total.toLocaleString("fa-IR")}</strong></div> : null}
                    {wallet.data ? <div><span>موجودی نقدی قابل‌استفاده</span><strong><Money rial={wallet.data.cash.available_rial} /></strong></div> : null}
                    {wallet.data ? <div><span>اعتبار هدیهٔ قابل‌استفاده</span><strong><Money rial={wallet.data.promotional.available_rial} /></strong></div> : null}
                  </div>
                  <p className="muted" style={{ marginTop: "0.75rem" }}>
                    ارجاع{" "}
                    <HelpTip title="ارجاع" text="ادمین محدود فقط کاربرانی را می‌بیند که به او ارجاع شده‌اند؛ کاربران بدون ارجاع فقط برای ادمین‌های با دسترسی کامل قابل مشاهده‌اند." />
                    : {data.assigned_admin_id ? (data.assigned_admin_username ? <bdi dir="ltr">@{data.assigned_admin_username}</bdi> : "یک ادمین") : "بدون ارجاع"}
                  </p>
                </section>
                {can("subscriptions.read") ? <Section title="سرویس‌های اخیر">{serviceList(3)}</Section> : null}
                {can("orders.read") ? <Section title="سفارش‌های اخیر">{orderList(3)}</Section> : null}
              </>
            ) : null}
            {tab === "services" ? (
              <Section title="سرویس‌های کاربر" href={services.data && services.data.total > services.data.items.length ? "/services" : undefined} more="همهٔ سرویس‌ها">
                {serviceList()}
              </Section>
            ) : null}
            {tab === "orders" ? <Section title="سفارش‌های کاربر">{orderList()}</Section> : null}
            {tab === "wallet" ? (
              <Section title="کیف پول" href={`/wallets/${data.user_id}`} more="جزئیات و تعدیل">
                <Loading status={wallet.status} />
                {wallet.data ? (
                  <div className="kv">
                    <div><span>نقدی قابل‌استفاده</span><strong><Money rial={wallet.data.cash.available_rial} /></strong></div>
                    <div><span>نقدی رزروشده</span><strong><Money rial={wallet.data.cash.held_rial} /></strong></div>
                    <div><span>هدیهٔ قابل‌استفاده</span><strong><Money rial={wallet.data.promotional.available_rial} /></strong></div>
                    <div><span>هدیهٔ رزروشده</span><strong><Money rial={wallet.data.promotional.held_rial} /></strong></div>
                  </div>
                ) : null}
              </Section>
            ) : null}
            {tab === "refunds" ? (
              <Section title="بازپرداخت‌ها">
                <Loading status={refunds.status} />
                {refunds.data && refunds.data.length === 0 ? <p className="muted">درخواست بازپرداختی ندارد.</p> : null}
                <ul>
                  {refunds.data?.map((refund) => (
                    <li key={refund.id} className="row-item">
                      <Link className="item-link" href={`/refunds/${refund.id}`}>
                        <strong>{dateTime(refund.created_at)}</strong>
                        <span className="muted">نقدی <Money rial={refund.cash_rial} /> · بانکی <Money rial={refund.bank_rial} /></span>
                      </Link>
                      <span><Badge tone={refundTone(refund.state)}>{label(REFUND_STATES, refund.state)}</Badge></span>
                    </li>
                  ))}
                </ul>
              </Section>
            ) : null}
            {tab === "tickets" ? (
              <Section title="تیکت‌های پشتیبانی" href={tickets.data && tickets.data.total > tickets.data.items.length ? "/support" : undefined} more="صندوق پشتیبانی">
                <Loading status={tickets.status} />
                {tickets.data && tickets.data.items.length === 0 ? <p className="muted">تیکتی ثبت نکرده است.</p> : null}
                <ul>
                  {tickets.data?.items.map((ticket) => (
                    <li key={ticket.id} className="row-item">
                      <Link className="item-link" href={`/support/${ticket.id}`}>
                        <strong>#{ticket.number.toLocaleString("fa-IR", { useGrouping: false })} · {label(CATEGORIES, ticket.category)}</strong>
                        <span className="muted">{ticket.preview?.text ?? (ticket.preview?.has_attachment ? "فایل پیوست" : "")}</span>
                      </Link>
                      <span className="muted">{dateTime(ticket.last_message_at)}</span>
                      <span>
                        <Badge tone={ticket.status === "closed" ? "neutral" : ticket.awaiting === "admin" ? "warn" : "good"}>
                          {ticket.status === "closed" ? "بسته" : ticket.awaiting === "admin" ? "منتظر پاسخ" : "منتظر مشتری"}
                        </Badge>
                        {ticket.priority === "high" ? <> <Badge tone="bad">فوری</Badge></> : null}
                      </span>
                    </li>
                  ))}
                </ul>
              </Section>
            ) : null}
            {tab === "tests" ? <ResetPanel userId={data.user_id} /> : null}
          </div>
          {hasActions ? (
            <aside className="c360-side desktop-only" aria-label="اقدامات مشتری">
              <section className="card">
                <h2>اقدامات</h2>
                {actions}
              </section>
            </aside>
          ) : null}
          <Sheet open={actionsOpen} title="اقدامات مشتری" onClose={() => setActionsOpen(false)}>
            {actions}
          </Sheet>
        </div>
      ) : null}
    </LoadGate>
  );
}
