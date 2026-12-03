"use client";

import { useEffect, useState, type FormEvent } from "react";

import { useAction, useLoad } from "../hooks";
import { EditorLayout, StickyActions, useUnsavedGuard } from "../studio";
import { useToast } from "../toast";
import { ConfirmDialog, Field, LoadGate, Notice, PageHeader, StatusChip } from "../ui";
import { activeChannels, channelProblems, type Channel, type ChannelConfig } from "../../lib/b3";
import { nonNegativeInt, normalizeDigits } from "../../lib/money";
import { routeFor } from "../../lib/routes";

const PATH = "/api/admin/customer-controls/configuration/channels";
const blank = (order: number): Channel => ({ chat_id: Number.NaN, title: "", join_url: "https://t.me/", enabled: true, archived: false, display_order: order });
const normalize = (config: ChannelConfig): ChannelConfig => ({
  ...config,
  message: config.message.trim(),
  channels: config.channels.map((channel, index) => ({ ...channel, title: channel.title.trim(), join_url: channel.join_url.trim(), display_order: index })),
});

export default function Channels() {
  const load = useLoad<ChannelConfig>(PATH);
  const action = useAction();
  const toast = useToast();
  const [draft, setDraft] = useState<ChannelConfig | null>(null);
  const [ids, setIds] = useState<string[]>([]);
  const [confirming, setConfirming] = useState(false);
  useEffect(() => {
    if (!load.data) return;
    const sorted = [...load.data.channels].sort((a, b) => a.display_order - b.display_order);
    // eslint-disable-next-line react-hooks/set-state-in-effect -- adopt the saved configuration
    setDraft({ ...load.data, channels: sorted });
    setIds(sorted.map((c) => String(c.chat_id)));
  }, [load.data]);
  const next = draft ? normalize({ ...draft, channels: draft.channels.map((c, i) => ({ ...c, chat_id: /^-\d{1,19}$/.test(normalizeDigits(ids[i] ?? "")) ? Number(normalizeDigits(ids[i] ?? "")) : Number.NaN })) }) : null;
  const dirty = Boolean(next && load.data && JSON.stringify(next) !== JSON.stringify(normalize({ ...load.data, channels: [...load.data.channels].sort((a, b) => a.display_order - b.display_order) })));
  useUnsavedGuard(dirty);
  const problems = next ? channelProblems(next) : [];
  const enablingGate = Boolean(next?.enabled && !load.data?.enabled);
  const emptyGate = Boolean(next?.enabled && activeChannels(next) === 0);

  const save = async () => {
    if (!next || problems.length || emptyGate) return;
    const current = await fetch(PATH, { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
    if (current && JSON.stringify(current) !== JSON.stringify(load.data)) {
      toast("ادمین دیگری کانال‌ها را تغییر داده؛ مقدار تازه بارگذاری شد.", "bad");
      setConfirming(false);
      load.reload();
      return;
    }
    const result = await action.run("POST", "/api/admin/customer-controls/channels", next);
    if (result.ok) {
      setConfirming(false);
      toast("کانال‌ها ذخیره شد. بررسی عضویت‌های قبلی با این نسخه دوباره انجام می‌شود.", "good");
      load.reload();
    }
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (enablingGate) setConfirming(true);
    else void save();
  };
  const update = (index: number, patch: Partial<Channel>) => draft && setDraft({ ...draft, channels: draft.channels.map((c, i) => (i === index ? { ...c, ...patch } : c)) });
  const move = (index: number, delta: number) => {
    if (!draft) return;
    const target = index + delta;
    if (target < 0 || target >= draft.channels.length) return;
    const channels = [...draft.channels];
    const order = [...ids];
    [channels[index], channels[target]] = [channels[target], channels[index]];
    [order[index], order[target]] = [order[target], order[index]];
    setDraft({ ...draft, channels });
    setIds(order);
  };

  const form = draft ? (
    <form className="stack" onSubmit={submit}>
      <section className="card stack">
        <label className="toggle-row">
          <span><strong>عضویت اجباری فعال باشد</strong><br /><span className="muted">با روشن بودن، کاربر بدون عضویت در کانال‌های فعال منوی اصلی را نمی‌بیند.</span></span>
          <input type="checkbox" checked={draft.enabled} onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })} />
        </label>
        <Field label="پیام دعوت به عضویت">
          <textarea rows={3} dir="auto" value={draft.message} onChange={(e) => setDraft({ ...draft, message: e.target.value })} />
        </Field>
        <Field label="مدت اعتبار نتیجهٔ بررسی (ثانیه)" hint="0 تا 120. عدد کمتر یعنی بررسی دقیق‌تر ولی درخواست بیشتر به تلگرام.">
          <input inputMode="numeric" dir="ltr" value={Number.isNaN(draft.cache_seconds) ? "" : draft.cache_seconds} onChange={(e) => setDraft({ ...draft, cache_seconds: nonNegativeInt(e.target.value, 999) ?? Number.NaN })} />
        </Field>
      </section>
      {draft.channels.map((channel, index) => (
        <section key={index} className="card stack">
          <div className="section-head">
            <h2>کانال {(index + 1).toLocaleString("fa-IR-u-nu-latn")}</h2>
            <div className="row">
              <button type="button" className="btn ghost" onClick={() => move(index, -1)} disabled={index === 0} aria-label="بالاتر">↑</button>
              <button type="button" className="btn ghost" onClick={() => move(index, 1)} disabled={index === draft.channels.length - 1} aria-label="پایین‌تر">↓</button>
            </div>
          </div>
          <div className="field-grid">
            <Field label="عنوان دکمه"><input value={channel.title} onChange={(e) => update(index, { title: e.target.value })} /></Field>
            <Field label="شناسهٔ عددی کانال" hint="مثل ‎-1001234567890؛ ربات باید در کانال ادمین باشد تا عضویت را بررسی کند.">
              <input dir="ltr" inputMode="numeric" value={ids[index] ?? ""} onChange={(e) => setIds(ids.map((v, i) => (i === index ? e.target.value.trim() : v)))} />
            </Field>
            <Field label="لینک عضویت"><input dir="ltr" type="url" value={channel.join_url} onChange={(e) => update(index, { join_url: e.target.value })} /></Field>
          </div>
          <div className="row">
            <label className="check"><input type="checkbox" checked={channel.enabled} onChange={(e) => update(index, { enabled: e.target.checked })} />فعال</label>
            <label className="check"><input type="checkbox" checked={channel.archived} onChange={(e) => update(index, { archived: e.target.checked })} />بایگانی (دیگر بررسی نمی‌شود)</label>
          </div>
        </section>
      ))}
      <button type="button" className="btn ghost" disabled={draft.channels.length >= 20} onClick={() => { setDraft({ ...draft, channels: [...draft.channels, blank(draft.channels.length)] }); setIds([...ids, ""]); }}>افزودن کانال</button>
      {problems.length ? <Notice tone="warn">{problems.join(" ")}</Notice> : null}
      {emptyGate ? <Notice tone="warn">عضویت اجباری بدون هیچ کانال فعالی ذخیره نمی‌شود؛ یک کانال فعال اضافه کنید یا عضویت اجباری را خاموش کنید.</Notice> : null}
      {action.error ? <Notice>{action.error}</Notice> : null}
      {dirty ? <StickyActions dirty={dirty} busy={action.busy} disabled={problems.length > 0 || emptyGate} onCancel={() => load.reload()} /> : null}
      {confirming ? (
        <ConfirmDialog
          title="روشن کردن عضویت اجباری"
          busy={action.busy}
          error={action.error}
          confirmLabel="روشن شود"
          onCancel={() => setConfirming(false)}
          onConfirm={() => void save()}
          summary={<p>از این لحظه هر کاربر برای دیدن منو باید عضو {activeChannels(next!).toLocaleString("fa-IR-u-nu-latn")} کانال فعال باشد. اگر ربات در کانالی ادمین نباشد، بررسی ناموفق می‌شود و کاربر پشت دروازه می‌ماند (به‌جای عبور بدون بررسی). مطمئن شوید ربات در همهٔ کانال‌ها ادمین است.</p>}
        />
      ) : null}
    </form>
  ) : null;

  const visible = next?.channels.filter((c) => c.enabled && !c.archived) ?? [];
  return (
    <>
      <PageHeader
        title="کانال‌های اجباری"
        help={routeFor("/channels")?.help}
        subtitle="بررسی عضویت در سرور با API تلگرام انجام می‌شود؛ کلیک «عضو شدم» فقط درخواست بررسی دوباره است. در خطای تلگرام دسترسی بسته می‌ماند و یک هشدار عملیاتی (بدون پیام به کاربران) ثبت می‌شود."
        actions={load.data ? <StatusChip tone={load.data.enabled ? "good" : "neutral"}>{load.data.enabled ? "فعال" : "خاموش"}</StatusChip> : null}
      />
      <LoadGate status={load.status === "ready" && !draft ? "loading" : load.status} onRetry={load.reload}>
        <EditorLayout
          form={form}
          previewLabel="پیش‌نمایش دروازهٔ عضویت"
          preview={next ? (
            <div className="tg-preview stack tight">
              <div className="tg-message" dir="auto">{next.message || "—"}</div>
              {visible.map((c) => <span key={c.display_order} className="choice-button">{c.title || "—"}</span>)}
              <span className="choice-button">عضو شدم</span>
            </div>
          ) : null}
        />
      </LoadGate>
    </>
  );
}
