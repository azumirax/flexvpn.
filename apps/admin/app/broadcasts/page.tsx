"use client";

import Link from "next/link";
import { useId, useRef, useState } from "react";

import { Tabs } from "../../components/finance";
import { linkedValue, useLoad, usePersistedState } from "../../components/hooks";
import { Icon } from "../../components/icons";
import { useLayers } from "../../components/layers";
import { closeToBot, usePlatform } from "../../components/platform";
import { useAdmin, type ApiResult } from "../../components/session";
import { EditorLayout, FieldError, useUnsavedGuard } from "../../components/studio";
import { useToast } from "../../components/toast";
import { Progress, phaseTone } from "../../components/broadcast";
import { Badge, ConfirmDialog, LoadGate, Notice, PageHeader, Pager, StatusChip } from "../../components/ui";
import {
  AUDIENCES,
  broadcastPhase,
  broadcastProblem,
  codePoints,
  CONTENT_KINDS,
  MAX_BROADCAST,
  PHASE_LABELS,
  resolvedShare,
  type Audience,
  type Audiences,
  type BroadcastPage,
} from "../../lib/communications";
import { dateTime } from "../../lib/format";
import { ago } from "../../lib/operations";
import { errorMessage } from "../../lib/permissions";
import { routeFor } from "../../lib/routes";

const PAGE = 10;

function History() {
  const [page, setPage] = useState(1);
  const list = useLoad<BroadcastPage>(`/api/admin/broadcasts?page=${page}&page_size=${PAGE}`);
  return (
    <section className="stack">
      <div className="section-head">
        <h2>ارسال‌های اخیر</h2>
        <button type="button" className="button ghost small" onClick={list.reload} disabled={list.status === "loading"}>
          <Icon name="refresh" size={16} /> به‌روزرسانی
        </button>
      </div>
      <p className="muted">اعداد از رکوردهای واقعی صف و تحویل خوانده می‌شوند. «در صف» یعنی هنوز ارسال نشده است؛ «نامشخص» یعنی پاسخ تلگرام دریافت نشد و برای جلوگیری از پیام تکراری دوباره ارسال نمی‌شود.</p>
      <LoadGate status={list.status === "ready" && !list.data ? "loading" : list.status} onRetry={list.reload}>
        {list.data && list.data.items.length === 0 ? (
          <section className="card state compact"><p>هنوز پیام همگانی‌ای ثبت نشده است.</p></section>
        ) : null}
        <ul className="ticket-list">
          {list.data?.items.map((item) => {
            const share = resolvedShare(item);
            return (
              <li key={item.id}>
                <Link href={`/broadcasts/${item.id}`} className="ticket-row">
                  <span className="tr-top">
                    <strong>{AUDIENCES[item.audience]?.title ?? item.audience}</strong>
                    <span className="tr-who">{CONTENT_KINDS[item.content_kind] ?? item.content_kind}{item.actor_label ? <> · <bdi dir="ltr">{item.actor_label}</bdi></> : null}</span>
                    <time dateTime={item.created_at} title={dateTime(item.created_at)}>{ago(item.created_at)}</time>
                  </span>
                  {item.preview ? <span className="tr-preview" dir="auto">{item.preview}</span> : <span className="tr-preview muted">پیام از چت ربات (کپی یا فوروارد)</span>}
                  <Progress item={item} />
                  <span className="tr-chips">
                    <StatusChip tone={phaseTone(item)}>{PHASE_LABELS[broadcastPhase(item)]}</StatusChip>
                    <span className="muted">
                      ارسال‌شده {item.sent.toLocaleString("fa-IR-u-nu-latn")} · ناموفق {item.failed.toLocaleString("fa-IR-u-nu-latn")}
                      {item.uncertain ? ` · نامشخص ${item.uncertain.toLocaleString("fa-IR-u-nu-latn")}` : ""} · ردشده {item.skipped.toLocaleString("fa-IR-u-nu-latn")} · در صف {item.pending.toLocaleString("fa-IR-u-nu-latn")}
                      {share !== null ? ` · ${Math.round(share * 100).toLocaleString("fa-IR-u-nu-latn")}٪ نهایی‌شده` : ""}
                    </span>
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
        {list.data && list.data.total > PAGE ? <Pager page={page} total={list.data.total} pageSize={PAGE} busy={list.status === "loading"} onPage={setPage} /> : null}
      </LoadGate>
    </section>
  );
}

function Handoff() {
  const { inTelegram } = usePlatform();
  return (
    <section className="card soft handoff">
      <h2><Icon name="telegram" size={18} /> کپی یا فوروارد پیام از تلگرام</h2>
      <p className="muted">
        ارسال تصویر، فایل یا فوروارد اصل یک پیام فقط از چت خصوصی خود شما با ربات ممکن است تا منبع پیام توسط تلگرام تأیید شود. پنل وب شناسهٔ پیام تلگرام نمی‌سازد و فوروارد را بی‌صدا به کپی تبدیل نمی‌کند؛ محتوای محافظت‌شده هم پذیرفته نمی‌شود.
      </p>
      <ol>
        <li>در ربات: «پنل مدیریت» ← «بیشتر» ← «📢 پیام همگانی».</li>
        <li>مخاطبان را انتخاب و پیام را در همان چت بفرستید یا فوروارد کنید.</li>
        <li>پیش‌نمایش را بررسی و «کپی» یا «فوروارد اصل پیام» را تأیید کنید. پیشرفت همین‌جا در «سابقهٔ ارسال» دیده می‌شود.</li>
      </ol>
      {inTelegram ? (
        <button type="button" className="button ghost small" onClick={() => closeToBot()}>
          <Icon name="telegram" size={16} /> بازگشت به چت ربات
        </button>
      ) : null}
    </section>
  );
}

function Composer({ onCreated }: { onCreated: (id: string) => void }) {
  const { request } = useAdmin();
  const toast = useToast();
  const [audience, setAudience] = useState<Audience>("all");
  const [message, setMessage] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [key, setKey] = useState<{ fingerprint: string; value: string } | null>(null);
  const inflight = useRef(false);
  const counts = useLoad<Audiences>("/api/admin/broadcasts/audiences");
  const problem = broadcastProblem(message);
  const errorId = useId();
  useUnsavedGuard(message.trim().length > 0 && !busy, "متن پیام همگانی ارسال نشده است. از این صفحه خارج می‌شوید؟");
  const length = codePoints(message);
  const count = counts.data?.[audience] ?? null;

  const submit = async () => {
    if (inflight.current || problem) return;
    inflight.current = true;
    const fingerprint = `${audience}:${message}`;
    const idempotency = key?.fingerprint === fingerprint ? key.value : crypto.randomUUID();
    setKey({ fingerprint, value: idempotency });
    setBusy(true);
    setError(null);
    const result: ApiResult<{ id: string }> = await request("POST", "/api/admin/customer-controls/broadcasts", { audience, message }, idempotency);
    inflight.current = false;
    setBusy(false);
    if (result.ok) {
      setKey(null);
      setConfirming(false);
      setMessage("");
      toast("پیام همگانی ثبت شد و به‌تدریج ارسال می‌شود.", "good");
      onCreated(result.data.id);
      return;
    }
    if (result.reason !== "unavailable") setKey(null);
    setError(
      result.reason === "unavailable"
        ? "پاسخ سرور دریافت نشد. «ثبت ارسال» را دوباره بزنید؛ با همان شناسه ارسال می‌شود و پیام تکراری ساخته نمی‌شود."
        : errorMessage(result.reason === "conflict" ? result.code : result.reason),
    );
  };

  const form = (
    <form
      className="stack"
      onSubmit={(event) => {
        event.preventDefault();
        if (!problem) setConfirming(true);
      }}
    >
      <fieldset className="stack tight" style={{ border: 0, padding: 0, margin: 0 }}>
        <legend className="field-label">مخاطبان</legend>
        <div className="audience-grid">
          {(Object.keys(AUDIENCES) as Audience[]).map((key) => (
            <label key={key} className="audience" data-selected={audience === key}>
              <input type="radio" name="audience" value={key} checked={audience === key} onChange={() => setAudience(key)} />
              <span>
                <strong>{AUDIENCES[key].title}</strong>
                <span className="muted">{AUDIENCES[key].text}</span>
              </span>
              <span className="count" aria-label="تعداد فعلی">{counts.data ? counts.data[key].toLocaleString("fa-IR-u-nu-latn") : counts.status === "error" ? "—" : "…"}</span>
            </label>
          ))}
        </div>
        <p className="muted">
          {counts.data ? `شمارش در ${ago(counts.data.observed_at)}؛ ` : ""}
          تعداد نهایی هنگام ثبت ثابت می‌شود و کاربران مسدود یا غیرمجاز هنگام ارسال کنار گذاشته می‌شوند.
          {counts.status === "error" ? " شمارش دریافت نشد." : ""}{" "}
          <button type="button" className="button quiet small" onClick={counts.reload}>شمارش دوباره</button>
        </p>
      </fieldset>
      <div className="field">
        <label className="field-body">
          <span className="field-label">متن پیام</span>
          <textarea
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            rows={7}
            dir="auto"
            aria-invalid={message.length > 0 && Boolean(problem)}
            aria-describedby={errorId}
            placeholder="متن اطلاعیه…"
          />
        </label>
        <span className="counter" data-over={length > MAX_BROADCAST}>{length.toLocaleString("fa-IR-u-nu-latn")} / {MAX_BROADCAST.toLocaleString("fa-IR-u-nu-latn")}</span>
        <FieldError id={errorId} message={message.length > 0 ? problem : null} />
        <span className="muted">متن ساده ارسال می‌شود؛ قالب‌بندی (پررنگ، لینک‌دار و …) و رسانه از اینجا پشتیبانی نمی‌شود. نشانی‌های اینترنتی را تلگرام خودش قابل‌کلیک می‌کند.</span>
      </div>
      {error && !confirming ? <Notice>{error}</Notice> : null}
      <div className="row end">
        <button type="submit" className="button" disabled={Boolean(problem) || busy}>
          <Icon name="send" size={18} /> بررسی و ارسال
        </button>
      </div>
    </form>
  );

  return (
    <>
      <EditorLayout
        form={form}
        previewLabel="پیش‌نمایش در تلگرام"
        preview={
          <div className="tg-preview">
            <div className={`tg-message${message.trim() ? "" : " empty"}`} dir="auto">{message.trim() ? message : "متن پیام اینجا نمایش داده می‌شود."}</div>
          </div>
        }
      />
      {confirming ? (
        <ConfirmDialog
          title="تأیید ارسال همگانی"
          summary={
            <>
              <p>
                این پیام برای <strong>{AUDIENCES[audience].title}</strong>
                {count !== null ? <> (حدود <strong>{count.toLocaleString("fa-IR-u-nu-latn")}</strong> نفر در آخرین شمارش)</> : null} ارسال می‌شود.
              </p>
              <div className="tg-preview"><div className="tg-message" dir="auto">{message.length > 600 ? `${message.slice(0, 600)}…` : message}</div></div>
              <p className="muted">ارسال در پس‌زمینه و با رعایت محدودیت تلگرام انجام می‌شود و پس از ثبت قابل لغو نیست.</p>
            </>
          }
          confirmLabel="ثبت ارسال"
          busy={busy}
          error={error}
          onConfirm={() => void submit()}
          onCancel={() => {
            setConfirming(false);
            setError(null);
          }}
        />
      ) : null}
    </>
  );
}

type Tab = "compose" | "history";

export default function Broadcasts() {
  const layers = useLayers();
  const [state, setState] = usePersistedState<{ tab: Tab }>("broadcast-tab", { tab: "compose" }, linkedValue("tab", ["compose", "history"] as const));
  const help = routeFor("/broadcasts")?.help;
  return (
    <>
      <PageHeader title="ارسال همگانی" help={help} subtitle="پیام متنی برای همهٔ کاربران یا خریداران، با شمارش واقعی مخاطبان و پیگیری تحویل." />
      <Tabs tabs={[["compose", "پیام جدید"], ["history", "سابقهٔ ارسال"]] as const} value={state.tab} onChange={(tab) => setState({ tab })} />
      {state.tab === "compose" ? (
        <div className="stack">
          <Composer onCreated={(id) => layers.navigate(`/broadcasts/${id}`, { force: true })} />
          <Handoff />
        </div>
      ) : (
        <History />
      )}
      <p className="muted" style={{ marginTop: "1rem" }}>
        <Badge>راهنما</Badge> «خریداران» یعنی خرید یا تمدید موفق در گذشته؛ بخش‌بندی دیگری (مکان، نمایندگی، مبلغ خرید و …) تأیید نشده و وجود ندارد.
      </p>
    </>
  );
}
