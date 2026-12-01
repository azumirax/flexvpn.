"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type ReactNode } from "react";

import { Money, type Paged } from "../../../components/finance";
import { useAction, useLoad } from "../../../components/hooks";
import { Icon } from "../../../components/icons";
import { EmptyLine, Facts, Fig, Ledger, Pill, Region, Row, Segmented } from "../../../components/console";
import { ResetPanel } from "../../../components/reset-panel";
import { useAdmin } from "../../../components/session";
import { useToast } from "../../../components/toast";
import { ConfirmDialog, CopyValue, Field, HelpTip, LoadGate, Notice } from "../../../components/ui";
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
      <button type="button" className={`btn sm${next ? " risk" : " ghost"}`} onClick={() => setOpen(true)}>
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
      <button type="button" className="btn ghost sm" onClick={() => setOpen(true)}>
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
    <Region title={title} aside={href ? <Link href={href} className="btn quiet sm">{more ?? "همه"} <Icon name="chevron" size={14} /></Link> : null}>
      {children}
    </Region>
  );
}

function Loading({ status }: { status: string }) {
  if (status === "loading") return <EmptyLine glyph="wait">در حال دریافت…</EmptyLine>;
  if (status === "error") return <Notice>دریافت این بخش ممکن نبود.</Notice>;
  if (status === "forbidden") return <EmptyLine glyph="dot">برای این بخش دسترسی ندارید.</EmptyLine>;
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
    <div className="actionstrip" role="group" aria-label="اقدامات مشتری">
      {can("users.block") ? <BlockControl customer={data} onDone={done} /> : null}
      {globalManage && can("users.manage") ? <AssignmentControl customer={data} onDone={done} /> : null}
      {can("subscriptions.manage") ? <Link className="btn ghost sm" href="/services/new">ساخت سرویس رایگان</Link> : null}
      {can("wallet_admin.read") ? <Link className="btn ghost sm" href={`/wallets/${data.user_id}`}>مدیریت کیف پول</Link> : null}
      {can("resellers.read") ? <Link className="btn ghost sm" href="/resellers">وضعیت نمایندگی</Link> : null}
      {can("gifts.read") ? <Link className="btn ghost sm" href={`/orders?purchaser=${data.user_id}#gifts`}>هدیه‌های خریداری‌شده</Link> : null}
      {can("gifts.read") ? <Link className="btn ghost sm" href={`/orders?beneficiary=${data.user_id}#gifts`}>هدیه‌های دریافتی</Link> : null}
      {can("support_tickets.read") && tickets.data?.items.some((ticket) => ticket.status === "open") ? (
        <Link className="btn ghost sm" href={`/support/${tickets.data.items.find((ticket) => ticket.status === "open")?.id}`}>گفت‌وگوی باز پشتیبانی</Link>
      ) : null}
    </div>
  ) : null;
  const hasActions = Boolean(data && (can("users.block") || (globalManage && can("users.manage")) || can("subscriptions.manage") || can("wallet_admin.read") || can("resellers.read") || can("gifts.read") || Boolean(tickets.data?.items.some((ticket) => ticket.status === "open"))));

  const serviceList = (limit?: number) => (
    <>
      <Loading status={services.status} />
      {services.data && services.data.items.length === 0 ? <EmptyLine glyph="dot">سرویسی ندارد.</EmptyLine> : null}
      {services.data?.items.length ? (
        <Ledger label="سرویس‌ها">
          {services.data.items.slice(0, limit).map((service) => (
            <Row
              key={service.id}
              href={`/services/${service.id}`}
              lead={<Icon name="services" size={18} />}
              title={service.label ?? service.plan_name ?? "سرویس"}
              sub={`${label(SERVICE_KINDS, service.kind)}${service.expiry_at ? ` · انقضا ${dateTime(service.expiry_at)}` : ""}`}
              status={<Pill tone={stateTone(service.state)}>{label(SERVICE_STATES, service.state)}</Pill>}
            />
          ))}
        </Ledger>
      ) : null}
    </>
  );
  const orderList = (limit?: number) => (
    <>
      <Loading status={orders.status} />
      {orders.data && orders.data.items.length === 0 ? <EmptyLine glyph="dot">سفارشی ثبت نکرده است.</EmptyLine> : null}
      {orders.data?.items.length ? (
        <Ledger label="سفارش‌ها">
          {orders.data.items.slice(0, limit).map((order) => (
            <Row
              key={order.id}
              href={`/orders/${order.id}`}
              lead={<Icon name="orders" size={18} />}
              title={order.product_name}
              sub={`${label(ORDER_KIND, order.kind)}${order.gift ? " · هدیه" : ""} · ${dateTime(order.created_at)}`}
              figure={<span className="fig-sm"><Money rial={order.service_amount_rial} /></span>}
              status={<Pill tone={orderTone(order.status)}>{label(ORDER_STATUS, order.status)}</Pill>}
            />
          ))}
        </Ledger>
      ) : null}
    </>
  );

  const assigned = data?.assigned_admin_id ? (data.assigned_admin_username ? <bdi dir="ltr">@{data.assigned_admin_username}</bdi> : "یک ادمین") : "بدون ارجاع";
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data ? (
        <div className="profile">
          <header className="idband">
            <span className="monogram" data-blocked={data.blocked} aria-hidden="true">{(data.username ?? "#").slice(0, 1).toUpperCase()}</span>
            <div className="idband-text">
              <h1><bdi dir="ltr">{telegramLabel(data.username, data.telegram_id)}</bdi></h1>
              <div className="idband-pills">
                {data.blocked ? <Pill tone="bad">مسدود</Pill> : <Pill tone="good">فعال</Pill>}
                {reseller.data?.reseller_active ? <Pill tone="info">نماینده</Pill> : null}
                {data.assigned_admin_id ? <Pill>ارجاع به {assigned}</Pill> : null}
              </div>
            </div>
          </header>
          {hasActions ? actions : null}

          <div className="profile-cols">
            <aside className="profile-aside" aria-label="خلاصهٔ مشتری" data-mobile-hidden={tab !== "overview"}>
              {wallet.data ? (
                <div className="balances">
                  <div className="balance slab"><span>نقدی قابل‌استفاده</span><strong><Money rial={wallet.data.cash.available_rial} /></strong></div>
                  <div className="balance"><span>هدیهٔ قابل‌استفاده</span><strong><Money rial={wallet.data.promotional.available_rial} /></strong></div>
                </div>
              ) : null}
              <Facts
                items={[
                  ["شناسهٔ تلگرام", <CopyValue key="t" value={String(data.telegram_id)} label="شناسهٔ تلگرام" />],
                  ["عضویت", dateTime(data.created_at)],
                  ["تعداد سرویس", <Fig key="s">{data.service_count.toLocaleString("fa-IR-u-nu-latn")}</Fig>],
                  orders.data ? ["سفارش‌ها", <Fig key="o">{orders.data.total.toLocaleString("fa-IR-u-nu-latn")}</Fig>] : null,
                ]}
              />
              <p className="muted" style={{ margin: 0, fontSize: 13 }}>
                ارجاع{" "}
                <HelpTip title="ارجاع" text="ادمین محدود فقط کاربرانی را می‌بیند که به او ارجاع شده‌اند؛ کاربران بدون ارجاع فقط برای ادمین‌های با دسترسی کامل قابل مشاهده‌اند." />
                : {assigned}
              </p>
            </aside>

            <div className="profile-body">
              <div className="profile-tabs">
                <Segmented label="بخش‌های مشتری" options={tabs.map(([key, text]) => [key, text] as const)} value={tab} onChange={setTab} />
              </div>

              {tab === "overview" ? (
                <>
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
                    <div className="balances">
                      <div className="balance slab"><span>نقدی قابل‌استفاده</span><strong><Money rial={wallet.data.cash.available_rial} /></strong></div>
                      <div className="balance"><span>نقدی رزروشده</span><strong><Money rial={wallet.data.cash.held_rial} /></strong></div>
                      <div className="balance"><span>هدیهٔ قابل‌استفاده</span><strong><Money rial={wallet.data.promotional.available_rial} /></strong></div>
                      <div className="balance"><span>هدیهٔ رزروشده</span><strong><Money rial={wallet.data.promotional.held_rial} /></strong></div>
                    </div>
                  ) : null}
                </Section>
              ) : null}
              {tab === "refunds" ? (
                <Section title="بازپرداخت‌ها">
                  <Loading status={refunds.status} />
                  {refunds.data && refunds.data.length === 0 ? <EmptyLine glyph="dot">درخواست بازپرداختی ندارد.</EmptyLine> : null}
                  {refunds.data?.length ? (
                    <Ledger label="بازپرداخت‌ها">
                      {refunds.data.map((refund) => (
                        <Row
                          key={refund.id}
                          href={`/refunds/${refund.id}`}
                          lead={<Icon name="refund" size={18} />}
                          title={dateTime(refund.created_at)}
                          sub={<>نقدی <Money rial={refund.cash_rial} /> · بانکی <Money rial={refund.bank_rial} /></>}
                          status={<Pill tone={refundTone(refund.state)}>{label(REFUND_STATES, refund.state)}</Pill>}
                        />
                      ))}
                    </Ledger>
                  ) : null}
                </Section>
              ) : null}
              {tab === "tickets" ? (
                <Section title="تیکت‌های پشتیبانی" href={tickets.data && tickets.data.total > tickets.data.items.length ? "/support" : undefined} more="صندوق پشتیبانی">
                  <Loading status={tickets.status} />
                  {tickets.data && tickets.data.items.length === 0 ? <EmptyLine glyph="dot">تیکتی ثبت نکرده است.</EmptyLine> : null}
                  {tickets.data?.items.length ? (
                    <Ledger label="تیکت‌ها">
                      {tickets.data.items.map((ticket) => (
                        <Row
                          key={ticket.id}
                          href={`/support/${ticket.id}`}
                          lead={<Icon name="inbox" size={18} />}
                          title={<>#{ticket.number.toLocaleString("fa-IR-u-nu-latn", { useGrouping: false })} · {label(CATEGORIES, ticket.category)}</>}
                          sub={<>{ticket.preview?.text ?? (ticket.preview?.has_attachment ? "فایل پیوست" : "")} · {dateTime(ticket.last_message_at)}</>}
                          status={
                            <>
                              <Pill tone={ticket.status === "closed" ? "neutral" : ticket.awaiting === "admin" ? "warn" : "good"}>
                                {ticket.status === "closed" ? "بسته" : ticket.awaiting === "admin" ? "منتظر پاسخ" : "منتظر مشتری"}
                              </Pill>
                              {ticket.priority === "high" ? <Pill tone="bad">فوری</Pill> : null}
                            </>
                          }
                        />
                      ))}
                    </Ledger>
                  ) : null}
                </Section>
              ) : null}
              {tab === "tests" ? <ResetPanel userId={data.user_id} /> : null}
            </div>
          </div>
        </div>
      ) : null}
    </LoadGate>
  );
}
