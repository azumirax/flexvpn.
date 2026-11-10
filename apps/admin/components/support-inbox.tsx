"use client";

// Support Inbox over /api/admin/support/*: queues, full chronological conversations, replies with
// private attachments and ticket management. Everything is re-authorized by the backend; this
// screen never shows typing/read/online indicators because the backend has none.

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";

import { Masthead } from "./console";
import { useCan } from "./finance";
import { linkedValue, useLoad, usePersistedState } from "./hooks";
import { Icon } from "./icons";
import { Sheet } from "./layers";
import { usePlatform } from "./platform";
import { useAdmin, type ApiResult } from "./session";
import { useToast } from "./toast";
import { Badge, ConfirmDialog, Notice, Pager, Skeleton, StateCard, STATES, StatusChip } from "./ui";
import { formatTomanExact } from "../lib/money";
import { dateTime, label, ratio, SERVICE_STATES, telegramLabel } from "../lib/format";
import { ORDER_STATUS } from "../lib/finance";
import { ago } from "../lib/operations";
import { errorMessage } from "../lib/permissions";
import { formatBytes } from "../lib/money";
import {
  ATTACHMENT_ACCEPT,
  attachmentUrl,
  AWAITING,
  CATEGORIES,
  draftKey,
  EMPTY_FILTERS,
  eventText,
  isImage,
  MAX_BODY,
  mergeMessages,
  PAGE_SIZE,
  PRIORITIES,
  QUEUE_KEYS,
  QUEUES,
  queueCount,
  replyProblem,
  SUPPORT_ERRORS,
  ticketsPath,
  timeline,
  type Assignee,
  type Message,
  type MessagePage,
  type SupportSummary,
  type TicketDetail,
  type TicketFilters,
  type TicketItem,
  type TicketPage,
  type TicketState,
} from "../lib/support";

function supportError(result: ApiResult<unknown>): string {
  if (result.ok) return "";
  if (result.reason === "conflict" && result.code && SUPPORT_ERRORS[result.code]) return SUPPORT_ERRORS[result.code];
  if (result.reason === "conflict") return errorMessage(result.code);
  if (result.reason === "unavailable") return "ارتباط برقرار نشد. اتصال را بررسی و دوباره تلاش کنید؛ درخواست تکراری ثبت نمی‌شود.";
  return errorMessage(result.reason);
}

function customerName(customer: { username: string | null; telegram_id: number | null }): string {
  return telegramLabel(customer.username, customer.telegram_id);
}

// ------------------------------------------------------------------ queue list

function useSummary(enabled: boolean) {
  return useLoad<SupportSummary>(enabled ? "/api/admin/support/summary" : null);
}

function TicketRow({ ticket, active, queue }: { ticket: TicketItem; active: boolean; queue: string }) {
  const waiting = ticket.status === "open" && ticket.awaiting === "admin";
  return (
    <li>
      <Link href={`/support/${ticket.id}`} className="ticket-row" aria-current={active ? "page" : undefined} data-waiting={waiting || undefined}>
        <span className="tr-top">
          <strong>#{ticket.number.toLocaleString("fa-IR-u-nu-latn", { useGrouping: false })}</strong>
          <bdi dir="ltr" className="tr-who">{customerName(ticket.customer)}</bdi>
          <time dateTime={ticket.last_message_at} title={dateTime(ticket.last_message_at)}>{ago(ticket.last_message_at)}</time>
        </span>
        <span className="tr-preview">
          {ticket.preview ? (
            <>
              {ticket.preview.author === "admin" ? <span className="muted">پاسخ: </span> : null}
              {ticket.preview.has_attachment ? <Icon name="attach" size={14} /> : null}
              {ticket.preview.text ?? (ticket.preview.has_attachment ? "فایل پیوست" : "")}
            </>
          ) : null}
        </span>
        <span className="tr-chips">
          {ticket.priority === "high" ? <Badge tone="bad">فوری</Badge> : null}
          {queue === "closed" || ticket.status === "closed" ? <Badge>بسته</Badge> : waiting ? <Badge tone="warn">منتظر پاسخ</Badge> : <Badge tone="good">منتظر مشتری</Badge>}
          <Badge>{label(CATEGORIES, ticket.category)}</Badge>
          {ticket.assignee ? <span className="muted">مسئول: <bdi dir="ltr">{ticket.assignee.label}</bdi></span> : <span className="muted">بدون مسئول</span>}
        </span>
      </Link>
    </li>
  );
}

function TicketList({ activeId }: { activeId: string | null }) {
  const [filters, setFilters] = usePersistedState<TicketFilters>("support-filters", EMPTY_FILTERS, linkedValue("queue", QUEUE_KEYS));
  const [search, setSearch] = useState(filters.search);
  const [showFilters, setShowFilters] = useState(Boolean(filters.category || filters.priority));
  const summary = useSummary(true);
  const list = useLoad<TicketPage>(ticketsPath(filters));
  const reload = () => {
    summary.reload();
    list.reload();
  };
  // Refresh on return to the tab or network recovery (no background polling).
  useEffect(() => {
    const visible = () => document.visibilityState === "visible" && reload();
    window.addEventListener("online", reload);
    document.addEventListener("visibilitychange", visible);
    return () => {
      window.removeEventListener("online", reload);
      document.removeEventListener("visibilitychange", visible);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reload functions are stable
  }, []);
  const submitSearch = (event: FormEvent) => {
    event.preventDefault();
    setFilters({ ...filters, search: search.trim(), page: 1, queue: search.trim() ? "all" : filters.queue === "all" ? "waiting" : filters.queue });
  };
  const queue = QUEUES.find((item) => item.key === filters.queue);
  return (
    <section className="inbox-list" aria-label="فهرست تیکت‌ها">
      <div className="inbox-head">
        <div className="tabs queue-tabs" role="tablist" aria-label="صف‌های پشتیبانی">
          {QUEUES.map((item) => {
            const count = queueCount(summary.data, item.key);
            return (
              <button
                key={item.key}
                type="button"
                role="tab"
                aria-selected={filters.queue === item.key}
                onClick={() => {
                  setSearch("");
                  setFilters({ ...filters, queue: item.key, page: 1, search: "" });
                }}
              >
                {item.short}
                {count !== null ? <span className="tab-count" aria-label={`${count.toLocaleString("fa-IR-u-nu-latn")} تیکت`}>{count.toLocaleString("fa-IR-u-nu-latn")}</span> : null}
              </button>
            );
          })}
        </div>
        <form className="inbox-search" role="search" onSubmit={submitSearch}>
          <input
            type="search"
            inputMode="search"
            enterKeyHint="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="شمارهٔ تیکت، شناسهٔ تلگرام یا ‎@username"
            aria-label="جست‌وجوی دقیق تیکت"
            maxLength={64}
          />
          <button type="submit" className="icon-button boxed" aria-label="جست‌وجو"><Icon name="search" size={18} /></button>
          <button type="button" className="icon-button boxed" aria-label="فیلترها" aria-expanded={showFilters} onClick={() => setShowFilters(!showFilters)}>
            <Icon name="menu" size={18} />
          </button>
          <button type="button" className="icon-button boxed" aria-label="به‌روزرسانی فهرست" onClick={reload} disabled={list.status === "loading"}>
            <Icon name="refresh" size={18} />
          </button>
        </form>
        {showFilters ? (
          <div className="inbox-filters">
            <label>
              دسته
              <select value={filters.category} onChange={(event) => setFilters({ ...filters, category: event.target.value as TicketFilters["category"], page: 1 })}>
                <option value="">همه</option>
                {Object.entries(CATEGORIES).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
              </select>
            </label>
            <label>
              اولویت
              <select value={filters.priority} onChange={(event) => setFilters({ ...filters, priority: event.target.value as TicketFilters["priority"], page: 1 })}>
                <option value="">همه</option>
                {Object.entries(PRIORITIES).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
              </select>
            </label>
          </div>
        ) : null}
        {filters.search ? (
          <p className="muted inbox-note">
            نتیجهٔ جست‌وجوی دقیق «<bdi dir="ltr">{filters.search}</bdi>» در همهٔ تیکت‌ها.{" "}
            <button type="button" className="btn quiet sm" onClick={() => { setSearch(""); setFilters({ ...EMPTY_FILTERS }); }}>پاک کردن</button>
          </p>
        ) : null}
        {summary.data ? (
          <p className="muted inbox-note">
            {summary.data.waiting_high ? `${summary.data.waiting_high.toLocaleString("fa-IR-u-nu-latn")} تیکت فوری منتظر پاسخ · ` : ""}
            {summary.data.waiting.oldest_at ? `قدیمی‌ترین انتظار ${ago(summary.data.waiting.oldest_at)} · ` : ""}
            به‌روزشده {ago(summary.data.observed_at)}
          </p>
        ) : null}
      </div>
      {list.status === "forbidden" ? <StateCard {...STATES.forbidden} /> : null}
      {list.status === "error" ? (
        <StateCard icon="alert" title="دریافت تیکت‌ها انجام نشد" text={list.data ? "فهرست زیر ممکن است قدیمی باشد." : "اتصال را بررسی کنید و دوباره تلاش کنید."} action={{ label: "تلاش دوباره", onClick: reload }} />
      ) : null}
      {list.status === "loading" && !list.data ? (
        <div className="card" aria-busy="true"><Skeleton lines={5} /></div>
      ) : null}
      {list.data ? (
        list.data.items.length === 0 ? (
          <div className="card state compact" role="status">
            <span className="state-icon"><Icon name="check" size={26} /></span>
            <h2>{filters.search ? "تیکتی پیدا نشد" : "صف خالی است"}</h2>
            <p>{filters.search ? "جست‌وجو فقط شمارهٔ تیکت، شناسهٔ تلگرام یا نام کاربری دقیق را پیدا می‌کند." : queue?.empty}</p>
          </div>
        ) : (
          <>
            <ul className="ticket-list" aria-busy={list.status === "loading" || undefined}>
              {list.data.items.map((ticket) => <TicketRow key={ticket.id} ticket={ticket} active={ticket.id === activeId} queue={filters.queue} />)}
            </ul>
            {list.data.total > PAGE_SIZE ? <Pager page={filters.page} total={list.data.total} pageSize={PAGE_SIZE} busy={list.status === "loading"} onPage={(page) => setFilters({ ...filters, page })} /> : null}
          </>
        )
      ) : null}
    </section>
  );
}

// ------------------------------------------------------------------ conversation

function AttachmentView({ ticketId, message, onOpen, onMedia }: { ticketId: string; message: Message; onOpen: (url: string, name: string) => void; onMedia?: () => void }) {
  const file = message.attachment;
  if (!file) return null;
  const url = attachmentUrl(ticketId, message.id);
  if (isImage(file.content_type)) {
    return (
      <button type="button" className="bubble-image" onClick={() => onOpen(url, file.filename)} aria-label={`نمایش تصویر ${file.filename}`}>
        {/* eslint-disable-next-line @next/next/no-img-element -- private, authorized, no-store relay */}
        <img src={url} alt={file.filename} loading="lazy" decoding="async" onLoad={onMedia} />
      </button>
    );
  }
  return (
    <a className="bubble-file" href={url} download rel="noopener">
      <Icon name="file" size={20} />
      <span><bdi>{file.filename}</bdi><small>{formatBytes(file.byte_size)} · دانلود PDF</small></span>
    </a>
  );
}

function Bubble({ ticketId, message, onOpen, onMedia }: { ticketId: string; message: Message; onOpen: (url: string, name: string) => void; onMedia?: () => void }) {
  const mine = message.author === "admin";
  return (
    <div className={`bubble ${mine ? "admin" : "customer"}`}>
      <span className="bubble-who">{mine ? <bdi dir="ltr">{message.admin?.label ?? "ادمین"}</bdi> : "مشتری"}</span>
      <AttachmentView ticketId={ticketId} message={message} onOpen={onOpen} onMedia={onMedia} />
      {message.body ? <p className="bubble-text" dir="auto">{message.body}</p> : null}
      <time dateTime={message.created_at} title={dateTime(message.created_at)}>
        {new Date(message.created_at).toLocaleTimeString("fa-IR-u-nu-latn", { hour: "2-digit", minute: "2-digit" })}
      </time>
    </div>
  );
}

function useDraft(ticketId: string): [string, (value: string) => void] {
  const [value, setValue] = useState("");
  useEffect(() => {
    try {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- restore this tab's unsent draft
      setValue(sessionStorage.getItem(draftKey(ticketId)) ?? "");
    } catch {
      setValue("");
    }
  }, [ticketId]);
  const update = useCallback(
    (next: string) => {
      setValue(next);
      try {
        if (next) sessionStorage.setItem(draftKey(ticketId), next.slice(0, MAX_BODY + 100));
        else sessionStorage.removeItem(draftKey(ticketId));
      } catch {
        // Storage unavailable: the draft lives only in memory.
      }
    },
    [ticketId],
  );
  return [value, update];
}

interface Pending { body: string; fileName: string | null }

function Composer({
  ticketId,
  version,
  disabled,
  onSent,
  onStale,
}: {
  ticketId: string;
  version: number;
  disabled: boolean;
  onSent: (state: TicketState) => void;
  onStale: () => void;
}) {
  const { request } = useAdmin();
  const toast = useToast();
  const { haptic } = usePlatform();
  const [body, setBody] = useDraft(ticketId);
  const [file, setFile] = useState<File | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const [error, setError] = useState<string | null>(null);
  const keyRef = useRef<{ fingerprint: string; key: string } | null>(null);
  // A ref, not state: a double tap can fire twice before React re-renders the disabled button.
  const inflight = useRef(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const hint = useId();
  const problem = replyProblem(body, file);

  const send = async () => {
    if (inflight.current || disabled || problem) {
      if (problem && !inflight.current) setError(problem);
      return;
    }
    inflight.current = true;
    const text = body.trim();
    const fingerprint = `${ticketId}:${version}:${text}:${file ? `${file.name}:${file.size}:${file.lastModified}` : ""}`;
    if (keyRef.current?.fingerprint !== fingerprint) keyRef.current = { fingerprint, key: crypto.randomUUID() };
    setPending({ body: text, fileName: file?.name ?? null });
    setError(null);
    let result: ApiResult<TicketState>;
    if (file) {
      const form = new FormData();
      form.set("expected_version", String(version));
      if (text) form.set("body", text);
      form.set("file", file, file.name);
      try {
        const response = await fetch(`/api/support/tickets/${ticketId}/attachment-reply`, {
          method: "POST",
          headers: { "Idempotency-Key": keyRef.current.key },
          body: form,
          cache: "no-store",
        });
        if (response.ok) result = { ok: true, data: (await response.json()) as TicketState };
        else if (response.status === 409) {
          const detail = (await response.json().catch(() => null)) as { code?: string } | null;
          result = { ok: false, reason: "conflict", code: detail?.code };
        } else if (response.status === 401) result = { ok: false, reason: "unauthenticated" };
        else if (response.status === 403) result = { ok: false, reason: "forbidden" };
        else if (response.status === 404) result = { ok: false, reason: "not_found" };
        else if (response.status === 400) result = { ok: false, reason: "invalid" };
        else result = { ok: false, reason: "unavailable" };
      } catch {
        result = { ok: false, reason: "unavailable" };
      }
    } else {
      result = await request<TicketState>("POST", `/api/admin/support/tickets/${ticketId}/reply`, { expected_version: version, body: text }, keyRef.current.key);
    }
    setPending(null);
    inflight.current = false;
    if (result.ok) {
      keyRef.current = null;
      setBody("");
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
      haptic("success");
      toast("پاسخ ثبت شد و برای مشتری در صف ارسال تلگرام قرار گرفت.", "good");
      onSent(result.data);
      return;
    }
    // Only an ambiguous network failure keeps the key, so an identical retry cannot duplicate.
    if (result.reason !== "unavailable") keyRef.current = null;
    setError(supportError(result));
    if (result.reason === "conflict" && (result.code === "stale" || result.code === "ticket_closed")) onStale();
  };

  return (
    <form
      className="composer"
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
      aria-label="نوشتن پاسخ"
    >
      {pending ? (
        <div className="bubble admin pending" role="status">
          <span className="bubble-who">در حال ارسال…</span>
          {pending.fileName ? <span className="muted"><Icon name="attach" size={14} /> <bdi>{pending.fileName}</bdi></span> : null}
          {pending.body ? <p className="bubble-text" dir="auto">{pending.body}</p> : null}
        </div>
      ) : null}
      {error ? (
        <Notice>
          {error}
          {!pending && !error.startsWith("این تیکت") ? (
            <button type="button" className="btn quiet sm" onClick={() => void send()}>تلاش دوباره</button>
          ) : null}
        </Notice>
      ) : null}
      {file ? (
        <div className="file-chip">
          <Icon name={file.type === "application/pdf" ? "file" : "attach"} size={16} />
          <bdi>{file.name}</bdi>
          <span className="muted">{formatBytes(file.size)}</span>
          <button type="button" className="icon-button" aria-label="حذف فایل" onClick={() => { setFile(null); if (fileInput.current) fileInput.current.value = ""; }} disabled={Boolean(pending)}>
            <Icon name="close" size={16} />
          </button>
        </div>
      ) : null}
      <div className="composer-row">
        <label className="icon-button boxed composer-attach" aria-label="پیوست فایل" title="پیوست تصویر یا PDF (حداکثر 10 مگابایت)">
          <Icon name="attach" />
          <input
            ref={fileInput}
            type="file"
            accept={ATTACHMENT_ACCEPT}
            className="visually-hidden"
            disabled={disabled || Boolean(pending)}
            onChange={(event) => {
              const chosen = event.target.files?.[0] ?? null;
              setError(chosen ? replyProblem("x", chosen) : null);
              setFile(chosen);
            }}
          />
        </label>
        <textarea
          value={body}
          onChange={(event) => {
            setBody(event.target.value);
            if (error) setError(null);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
              event.preventDefault();
              void send();
            }
          }}
          rows={2}
          maxLength={MAX_BODY + 50}
          placeholder={disabled ? "پاسخ‌دادن برای این تیکت ممکن نیست" : "پاسخ به مشتری…"}
          aria-label="متن پاسخ"
          aria-describedby={hint}
          disabled={disabled || Boolean(pending)}
          dir="auto"
          enterKeyHint="enter"
        />
        <button type="submit" className="btn composer-send" disabled={disabled || Boolean(pending) || Boolean(problem)} aria-busy={pending ? true : undefined} aria-label="ارسال پاسخ">
          {pending ? <span className="spinner" aria-hidden="true" /> : <Icon name="send" size={20} />}
        </button>
      </div>
      <span id={hint} className="composer-hint muted">
        {body.length > MAX_BODY - 300 ? `${ratio(body.length, MAX_BODY)} · ` : ""}
        پیش‌نویس فقط در همین زبانه نگه داشته می‌شود · Ctrl+Enter برای ارسال
      </span>
    </form>
  );
}

function ContextPanel({ detail }: { detail: TicketDetail }) {
  const can = useCan();
  const { customer } = detail;
  return (
    <div className="stack tight">
      <div className="kv">
        <div><span>مشتری</span><strong><bdi dir="ltr">{customerName(customer)}</bdi></strong></div>
        <div><span>شناسهٔ تلگرام</span><strong><bdi dir="ltr">{customer.telegram_id ?? "—"}</bdi></strong></div>
        <div><span>وضعیت حساب</span><strong>{customer.blocked ? "مسدود" : customer.active ? "فعال" : "غیرفعال"}</strong></div>
        <div><span>تیکت‌های باز مشتری</span><strong>{customer.open_tickets.toLocaleString("fa-IR-u-nu-latn")} از 3</strong></div>
      </div>
      {customer.can_open_profile ? (
        <Link className="btn ghost sm" href={`/customers/${customer.user_id}`}><Icon name="user" size={16} /> پروفایل کامل مشتری (نمای 360)</Link>
      ) : null}
      {detail.services ? (
        <section>
          <h3>سرویس‌ها</h3>
          {detail.services.length === 0 ? <p className="muted">سرویسی ندارد.</p> : (
            <ul className="list-plain">
              {detail.services.map((service) => (
                <li key={service.id}>
                  <Link href={`/services/${service.id}`}>{service.label ?? "سرویس"}</Link> <Badge>{label(SERVICE_STATES, service.state)}</Badge>
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}
      {detail.orders ? (
        <section>
          <h3>سفارش‌های اخیر</h3>
          {detail.orders.length === 0 ? <p className="muted">سفارشی ندارد.</p> : (
            <ul className="list-plain">
              {detail.orders.map((order) => (
                <li key={order.id}>
                  <Link href={`/orders/${order.id}`}>{order.plan ?? "سفارش"}</Link> · <span className="money">{formatTomanExact(order.amount_rial)}</span> <Badge>{label(ORDER_STATUS, order.status)}</Badge>
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}
      {detail.wallet ? (
        <section>
          <h3>کیف پول</h3>
          <p>نقدی <span className="money">{formatTomanExact(detail.wallet.cash_rial)}</span> · هدیه <span className="money">{formatTomanExact(detail.wallet.promotional_rial)}</span></p>
          {can("wallet_admin.read") ? <Link href={`/wallets/${customer.user_id}`}>جزئیات کیف پول</Link> : null}
        </section>
      ) : null}
      <p className="muted">اطلاعات مالی و سرویس فقط با دسترسی جداگانهٔ همان بخش نمایش داده می‌شود.</p>
    </div>
  );
}

function ManagePanel({ detail, onChanged, onStale }: { detail: TicketDetail; onChanged: (state: TicketState, message: string) => void; onStale: () => void }) {
  const { request } = useAdmin();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<"close" | "reopen" | null>(null);
  const [assigning, setAssigning] = useState(false);
  const assignees = useLoad<Assignee[]>(assigning ? "/api/admin/support/assignees" : null);
  const keys = useRef(new Map<string, string>());
  const inflight = useRef(false);
  const { ticket } = detail;

  const act = async (action: string, body: Record<string, unknown>, done: string) => {
    if (inflight.current) return;
    inflight.current = true;
    const fingerprint = `${action}:${ticket.version}:${JSON.stringify(body)}`;
    const key = keys.current.get(fingerprint) ?? crypto.randomUUID();
    keys.current.set(fingerprint, key);
    setBusy(action);
    setError(null);
    const result = await request<TicketState>("POST", `/api/admin/support/tickets/${ticket.id}/${action}`, { expected_version: ticket.version, ...body }, key);
    inflight.current = false;
    setBusy(null);
    if (result.ok) {
      keys.current.clear();
      setConfirm(null);
      setAssigning(false);
      onChanged(result.data, done);
      return;
    }
    if (result.reason !== "unavailable") keys.current.delete(fingerprint);
    setError(supportError(result));
    if (result.reason === "conflict" && result.code === "stale") onStale();
  };

  const self = assignees.data?.find((item) => item.is_self);
  return (
    <div className="stack tight manage-panel">
      {error ? <Notice>{error}</Notice> : null}
      <div className="row">
        {ticket.status === "open" ? (
          <>
            <button type="button" className="btn ghost sm" onClick={() => setAssigning(true)} disabled={Boolean(busy)}>
              <Icon name="user_plus" size={16} /> {ticket.assignee ? "تغییر مسئول" : "واگذاری"}
            </button>
            <button
              type="button"
              className="btn ghost sm"
              disabled={Boolean(busy)}
              aria-busy={busy === "priority" || undefined}
              onClick={() => void act("priority", { priority: ticket.priority === "high" ? "normal" : "high" }, ticket.priority === "high" ? "اولویت عادی شد." : "تیکت فوری شد.")}
            >
              <Icon name="flag" size={16} /> {ticket.priority === "high" ? "اولویت عادی" : "علامت فوری"}
            </button>
            <button type="button" className="btn ghost sm" onClick={() => setConfirm("close")} disabled={Boolean(busy)}>
              <Icon name="check" size={16} /> بستن تیکت
            </button>
          </>
        ) : (
          <button type="button" className="btn sm" onClick={() => setConfirm("reopen")} disabled={Boolean(busy)}>
            <Icon name="refresh" size={16} /> باز کردن دوباره
          </button>
        )}
      </div>
      {confirm === "close" ? (
        <ConfirmDialog
          title={`بستن تیکت #${ticket.number}`}
          summary={<>تیکت بسته می‌شود و پیام «بسته شدن تیکت» برای مشتری در صف ارسال قرار می‌گیرد. مشتری تا 7 روز بعد می‌تواند آن را دوباره باز کند.</>}
          confirmLabel="بستن تیکت"
          busy={busy === "close"}
          error={error}
          onConfirm={() => void act("close", {}, "تیکت بسته شد.")}
          onCancel={() => setConfirm(null)}
        />
      ) : null}
      {confirm === "reopen" ? (
        <ConfirmDialog
          title={`باز کردن دوباره تیکت #${ticket.number}`}
          summary="تیکت دوباره باز و در صف «در انتظار پاسخ مدیریت» قرار می‌گیرد."
          confirmLabel="باز کردن"
          busy={busy === "reopen"}
          error={error}
          onConfirm={() => void act("reopen", {}, "تیکت دوباره باز شد.")}
          onCancel={() => setConfirm(null)}
        />
      ) : null}
      <Sheet open={assigning} title="واگذاری تیکت" onClose={() => setAssigning(false)} busy={busy === "assign"}>
        {assignees.status === "loading" ? <Skeleton lines={3} /> : null}
        {assignees.status === "error" ? <Notice>فهرست ادمین‌ها دریافت نشد.</Notice> : null}
        {error && assigning ? <Notice>{error}</Notice> : null}
        {assignees.data ? (
          <div className="stack tight">
            <p className="muted">فقط ادمین‌های فعال با دسترسی مشاهدهٔ تیکت قابل انتخاب‌اند.</p>
            {self && ticket.assignee?.id !== self.id ? (
              <button type="button" className="btn block" disabled={Boolean(busy)} onClick={() => void act("assign", { assignee_admin_id: self.id }, "تیکت به شما سپرده شد.")}>
                سپردن به خودم
              </button>
            ) : null}
            <ul className="choice-list">
              {assignees.data.filter((item) => !item.is_self).map((item) => (
                <li key={item.id}>
                  <button type="button" className="choice-button" aria-pressed={ticket.assignee?.id === item.id} disabled={Boolean(busy) || ticket.assignee?.id === item.id} onClick={() => void act("assign", { assignee_admin_id: item.id }, `تیکت به ${item.label} سپرده شد.`)}>
                    <bdi dir="ltr">{item.label}</bdi>
                    {ticket.assignee?.id === item.id ? <Badge tone="good">مسئول فعلی</Badge> : null}
                  </button>
                </li>
              ))}
            </ul>
            {ticket.assignee ? (
              <button type="button" className="btn ghost block" disabled={Boolean(busy)} onClick={() => void act("assign", { assignee_admin_id: null }, "مسئول تیکت برداشته شد.")}>
                برداشتن مسئول
              </button>
            ) : null}
          </div>
        ) : null}
      </Sheet>
    </div>
  );
}

function Conversation({ ticketId }: { ticketId: string }) {
  const { api } = useAdmin();
  const toast = useToast();
  const [detail, setDetail] = useState<{ status: "loading" | "ready" | "error" | "forbidden" | "missing"; data: TicketDetail | null }>({ status: "loading", data: null });
  const [messages, setMessages] = useState<Message[]>([]);
  // True once the first message of the ticket has been loaded.
  const [complete, setComplete] = useState(true);
  const hasMore = !complete;
  const [older, setOlder] = useState<"idle" | "loading" | "error">("idle");
  const [refreshing, setRefreshing] = useState(false);
  const [panel, setPanel] = useState(false);
  const [viewer, setViewer] = useState<{ url: string; name: string } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const thread = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const anchor = useRef<{ height: number; top: number } | null>(null);
  const live = useRef(ticketId);

  const toBottom = () => {
    const node = thread.current;
    if (node) node.scrollTop = node.scrollHeight;
  };

  // Newest page plus any gap back to the messages already shown: after a long offline period or
  // many new replies, nothing between the loaded history and the newest page is skipped.
  const known = useRef(new Set<string>());
  const refresh = useCallback(async (scroll = false) => {
    setRefreshing(true);
    const [info, page] = await Promise.all([
      api<TicketDetail>(`/api/admin/support/tickets/${ticketId}`),
      api<MessagePage>(`/api/admin/support/tickets/${ticketId}/messages`),
    ]);
    if (live.current !== ticketId) return;
    if (!info.ok) {
      setRefreshing(false);
      if (info.reason === "unauthenticated") return;
      setDetail((previous) => {
        if (previous.data && info.reason === "unavailable") return previous;
        return { status: info.reason === "forbidden" ? "forbidden" : info.reason === "not_found" ? "missing" : "error", data: previous.data };
      });
      setNotice("به‌روزرسانی انجام نشد؛ آخرین اطلاعات دریافت‌شده نمایش داده می‌شود.");
      return;
    }
    let incoming: Message[] = [];
    let more = false;
    if (page.ok) {
      incoming = page.data.items;
      more = page.data.has_more;
      const first = known.current.size === 0;
      for (let guard = 0; !first && more && incoming.length && !known.current.has(incoming[0].id) && guard < 20; guard += 1) {
        const gap = await api<MessagePage>(`/api/admin/support/tickets/${ticketId}/messages?before=${incoming[0].id}`);
        if (!gap.ok || live.current !== ticketId) break;
        incoming = [...gap.data.items, ...incoming];
        more = gap.data.has_more;
      }
      if (first) setComplete(!more);
    }
    setRefreshing(false);
    setNotice(page.ok ? null : "پیام‌ها به‌روز نشدند؛ دوباره تلاش کنید.");
    if (scroll) stick.current = true;
    setDetail({ status: "ready", data: info.data });
    if (incoming.length) {
      for (const message of incoming) known.current.add(message.id);
      setMessages((current) => mergeMessages(current, incoming));
      if (scroll || stick.current) requestAnimationFrame(toBottom);
    }
  }, [api, ticketId]);

  useEffect(() => {
    live.current = ticketId;
    stick.current = true;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reset when switching tickets
    setMessages([]);
    known.current = new Set();
    setComplete(true);
    setDetail({ status: "loading", data: null });
    void refresh(true);
    const visible = () => document.visibilityState === "visible" && void refresh();
    const online = () => void refresh();
    document.addEventListener("visibilitychange", visible);
    window.addEventListener("online", online);
    return () => {
      document.removeEventListener("visibilitychange", visible);
      window.removeEventListener("online", online);
    };
  }, [ticketId, refresh]);

  // Keep the reading position when older messages are prepended; otherwise follow the newest
  // message while the admin is at the bottom.
  useLayoutEffect(() => {
    const node = thread.current;
    if (!node) return;
    if (anchor.current) {
      node.scrollTop = node.scrollHeight - anchor.current.height + anchor.current.top;
      anchor.current = null;
    } else if (stick.current) {
      node.scrollTop = node.scrollHeight;
    }
  }, [messages, detail.data]);

  const loadOlder = async () => {
    const first = messages[0];
    if (!first || older === "loading") return;
    setOlder("loading");
    const page = await api<MessagePage>(`/api/admin/support/tickets/${ticketId}/messages?before=${first.id}`);
    if (live.current !== ticketId) return;
    if (!page.ok) {
      setOlder("error");
      return;
    }
    const node = thread.current;
    if (node) anchor.current = { height: node.scrollHeight, top: node.scrollTop };
    for (const message of page.data.items) known.current.add(message.id);
    setMessages((current) => mergeMessages(current, page.data.items));
    setComplete(!page.data.has_more);
    setOlder("idle");
  };

  const rows = useMemo(() => timeline(messages, detail.data?.events ?? [], !hasMore), [messages, detail.data, hasMore]);

  if (detail.status === "forbidden") return <StateCard {...STATES.forbidden} />;
  if (detail.status === "missing") return <StateCard title="تیکت پیدا نشد" text="این تیکت وجود ندارد یا دیگر در دسترس شما نیست." />;
  if (detail.status === "error" && !detail.data) {
    return <StateCard icon="alert" title="دریافت گفت‌وگو انجام نشد" text="اتصال را بررسی کنید و دوباره تلاش کنید." action={{ label: "تلاش دوباره", onClick: () => void refresh(true) }} />;
  }
  const data = detail.data;
  if (!data) return <div className="card conversation" aria-busy="true"><Skeleton lines={6} /></div>;
  const { ticket } = data;
  const closed = ticket.status === "closed";
  const changed = (state: TicketState, text: string) => {
    if (text) toast(text, "good");
    stick.current = true;
    void refresh(true);
    setDetail((previous) => (previous.data ? { ...previous, data: { ...previous.data, ticket: { ...previous.data.ticket, ...state, preview: previous.data.ticket.preview } } } : previous));
  };
  const stale = () => {
    void refresh(true);
  };

  const info: ReactNode = (
    <>
      <ContextPanel detail={data} />
      {data.can_manage ? (
        <>
          <h3>مدیریت تیکت</h3>
          <ManagePanel detail={data} onChanged={changed} onStale={stale} />
        </>
      ) : (
        <p className="muted">دسترسی شما فقط مشاهده است؛ پاسخ و تغییر وضعیت تیکت برای این نقش فعال نیست.</p>
      )}
    </>
  );

  return (
    <section className="conversation" aria-label={`گفت‌وگوی تیکت ${ticket.number}`}>
      <header className="conv-head">
        <div className="conv-title">
          <h1>
            تیکت #{ticket.number.toLocaleString("fa-IR-u-nu-latn", { useGrouping: false })}
            <span className="conv-who"><bdi dir="ltr">{customerName(data.customer)}</bdi></span>
          </h1>
          <div className="row conv-chips">
            <StatusChip tone={closed ? "neutral" : ticket.awaiting === "admin" ? "warn" : "good"}>{closed ? "بسته" : label(AWAITING, ticket.awaiting)}</StatusChip>
            {ticket.priority === "high" ? <StatusChip tone="bad">فوری</StatusChip> : null}
            <Badge>{label(CATEGORIES, ticket.category)}</Badge>
            <span className="muted">مسئول: {ticket.assignee ? <bdi dir="ltr">{ticket.assignee.label}</bdi> : "ندارد"}</span>
          </div>
        </div>
        <div className="conv-tools">
          <button type="button" className="icon-button" aria-label="به‌روزرسانی گفت‌وگو" onClick={() => void refresh()} disabled={refreshing}>
            {refreshing ? <span className="spinner" aria-hidden="true" /> : <Icon name="refresh" />}
          </button>
          <button type="button" className="icon-button conv-info-button" aria-label="جزئیات و اقدامات" aria-haspopup="dialog" onClick={() => setPanel(true)}>
            <Icon name="info" />
          </button>
        </div>
      </header>
      {notice ? <Notice tone="warn">{notice}</Notice> : null}
      <div className="conv-body">
        <div
          className="thread"
          ref={thread}
          onScroll={(event) => {
            const node = event.currentTarget;
            stick.current = node.scrollHeight - node.scrollTop - node.clientHeight < 80;
          }}
          aria-live="polite"
          aria-relevant="additions"
        >
          {hasMore ? (
            <div className="thread-more">
              <button type="button" className="btn ghost sm" onClick={() => void loadOlder()} disabled={older === "loading"} aria-busy={older === "loading" || undefined}>
                {older === "loading" ? "در حال دریافت…" : "نمایش پیام‌های قدیمی‌تر"}
              </button>
              {older === "error" ? <span className="muted" role="alert">دریافت انجام نشد؛ دوباره تلاش کنید.</span> : null}
            </div>
          ) : (
            <p className="thread-start muted">ابتدای گفت‌وگو · {data.message_count.toLocaleString("fa-IR-u-nu-latn")} پیام</p>
          )}
          {rows.map((row) =>
            row.kind === "day" ? (
              <p key={row.key} className="thread-day"><span>{row.label}</span></p>
            ) : row.kind === "event" ? (
              <p key={row.key} className="thread-event">
                {eventText(row.event)} · <time dateTime={row.event.created_at}>{new Date(row.event.created_at).toLocaleTimeString("fa-IR-u-nu-latn", { hour: "2-digit", minute: "2-digit" })}</time>
              </p>
            ) : (
              <Bubble key={row.key} ticketId={ticket.id} message={row.message} onOpen={(url, name) => setViewer({ url, name })} onMedia={() => stick.current && toBottom()} />
            ),
          )}
        </div>
        <aside className="conv-side" aria-label="جزئیات تیکت">{info}</aside>
      </div>
      {data.can_manage ? (
        closed ? (
          <div className="composer closed-note">
            <p className="muted">
              این تیکت بسته است{ticket.closed_by === "customer" ? " (توسط مشتری)" : ""}.
              {data.customer_reopen_until ? ` مشتری تا ${dateTime(data.customer_reopen_until)} می‌تواند آن را دوباره باز کند.` : ""} برای پاسخ، آن را از «جزئیات و اقدامات» دوباره باز کنید.
            </p>
          </div>
        ) : (
          <Composer ticketId={ticket.id} version={ticket.version} disabled={false} onSent={(state) => changed(state, "")} onStale={stale} />
        )
      ) : (
        <div className="composer closed-note"><p className="muted">فقط مشاهده — برای پاسخ‌دادن دسترسی «مدیریت تیکت‌ها» لازم است.</p></div>
      )}
      <Sheet open={panel} title={`جزئیات تیکت #${ticket.number}`} onClose={() => setPanel(false)}>
        {info}
      </Sheet>
      <Sheet open={viewer !== null} title={viewer?.name ?? "پیوست"} onClose={() => setViewer(null)} full>
        {viewer ? (
          <div className="receipt-frame">
            {/* eslint-disable-next-line @next/next/no-img-element -- private, authorized, no-store relay */}
            <img src={viewer.url} alt={viewer.name} />
            <a className="btn ghost sm" href={viewer.url} download>دانلود فایل</a>
          </div>
        ) : null}
      </Sheet>
    </section>
  );
}

export function SupportWorkspace({ ticketId }: { ticketId: string | null }) {
  const router = useRouter();
  const can = useCan();
  useEffect(() => {
    if (ticketId === null) return;
    // Keyboard: Escape returns from a conversation to the list on desktop.
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !document.documentElement.classList.contains("scroll-locked") && !(event.target as HTMLElement | null)?.closest?.("textarea, input")) router.push("/support");
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, [ticketId, router]);
  if (!can("support_tickets.read")) return <StateCard {...STATES.forbidden} />;
  return (
    <>
      {ticketId ? null : (
        <Masthead title="صندوق پشتیبانی" lede="تیکت‌های مشتری‌ها به ترتیب صف. یک تیکت را باز کنید؛ گفت‌وگو، سابقه و اقدامات آن کنار فهرست نمایش داده می‌شود." />
      )}
      <div className="inbox" data-open={ticketId ? "conversation" : "list"}>
        <TicketList activeId={ticketId} />
        {ticketId ? (
          <Conversation key={ticketId} ticketId={ticketId} />
        ) : (
          <div className="inbox-empty desktop-only statebox" role="status">
            <span className="statebox-icon"><Icon name="chat" size={24} /></span>
            <div className="statebox-text">
              <h2>یک تیکت را انتخاب کنید</h2>
              <p>گفت‌وگو، سابقه و اقدامات تیکت اینجا نمایش داده می‌شود.</p>
            </div>
          </div>
        )}
      </div>
    </>
  );
}
