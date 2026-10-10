"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { useAction, useLoad } from "../../../components/hooks";
import { ResetPanel } from "../../../components/reset-panel";
import { useAdmin } from "../../../components/session";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice } from "../../../components/ui";
import type { Customer } from "../../../lib/customers";
import { dateTime, label, SERVICE_KINDS, SERVICE_STATES, telegramLabel } from "../../../lib/format";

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
}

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

export default function CustomerDetail() {
  const { id } = useParams<{ id: string }>();
  const { profile } = useAdmin();
  const { status, data, reload } = useLoad<Customer>(`/api/admin/customers/${id}`);
  const can = (code: string) => profile.is_owner || profile.permissions.includes(code);
  const globalManage = profile.is_owner || profile.scopes?.["users.manage"] === "global";
  const services = useLoad<{ items: ServiceRow[]; total: number }>(
    can("subscriptions.read") ? `/api/admin/services?user_id=${id}&page_size=10` : null,
  );

  return (
    <>
      <p><Link href="/customers" className="muted">→ بازگشت به کاربران</Link></p>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data ? (
          <div className="stack">
            <h1 dir="ltr">{telegramLabel(data.username, data.telegram_id)}</h1>
            <section className="card">
              <dl className="facts">
                <dt>شناسهٔ تلگرام</dt><dd dir="ltr">{data.telegram_id}</dd>
                <dt>عضویت</dt><dd>{dateTime(data.created_at)}</dd>
                <dt>وضعیت</dt><dd>{data.blocked ? <Badge tone="bad">مسدود</Badge> : <Badge tone="good">فعال</Badge>}</dd>
                <dt>تعداد سرویس</dt><dd>{data.service_count.toLocaleString("fa-IR")}</dd>
                <dt>
                  ارجاع <HelpTip title="ارجاع" text="ادمین محدود فقط کاربرانی را می‌بیند که به او ارجاع شده‌اند؛ کاربران بدون ارجاع فقط برای ادمین‌های با دسترسی کامل قابل مشاهده‌اند." />
                </dt>
                <dd>{data.assigned_admin_id ? (data.assigned_admin_username ? `@${data.assigned_admin_username}` : "یک ادمین") : "بدون ارجاع"}</dd>
              </dl>
              <div className="row">
                {can("users.block") ? <BlockControl customer={data} onDone={reload} /> : null}
                {globalManage && can("users.manage") ? <AssignmentControl customer={data} onDone={reload} /> : null}
                {can("subscriptions.manage") ? <Link className="button ghost small" href="/services/new">ساخت سرویس دستی</Link> : null}
              </div>
            </section>
            {can("subscriptions.read") ? (
              <section className="card list">
                <h2>سرویس‌های کاربر</h2>
                {services.status === "error" ? <Notice>دریافت سرویس‌ها ممکن نبود.</Notice> : null}
                {services.data && services.data.items.length === 0 ? <p className="muted">سرویسی ندارد.</p> : null}
                <ul>
                  {services.data?.items.map((service) => (
                    <li key={service.id} className="row-item">
                      <Link className="item-link" href={`/services/${service.id}`}>
                        <strong>{service.label ?? service.plan_name ?? "سرویس"}</strong>
                        <span className="muted">{label(SERVICE_KINDS, service.kind)}</span>
                      </Link>
                      <Badge>{label(SERVICE_STATES, service.state)}</Badge>
                    </li>
                  ))}
                </ul>
                {services.data && services.data.total > services.data.items.length ? (
                  <Link className="muted" href="/services">مشاهدهٔ همهٔ سرویس‌ها</Link>
                ) : null}
              </section>
            ) : null}
            {can("trials.read") ? <ResetPanel userId={data.user_id} /> : null}
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}
