"use client";

// Issue #78 R9 (spec §6.4): the providers page controls for several PasarGuard panels.
// - «تغییر آدرس پنل» (Operation A): the SAME panel at a new address, after the server proves it.
// - «انتخاب برای سرویس‌های جدید» (Operation B): a NEW panel takes new services from now on.
// - «کپی پلن‌ها به این پنل»: copies bot plans to this panel's profiles (never users).
// - «سفارش‌های منتظر تحویل»: paid orders of the previous panel waiting for one admin delivery.
// API keys never reach the browser: they stay in the server's secret slots.

import Link from "next/link";
import { useState } from "react";

import { useAction, useLoad } from "./hooks";
import { Badge, ConfirmDialog, Field, LoadGate, Notice } from "./ui";
import { formatBytes, formatTomanExact } from "../lib/money";
import { dateTime } from "../lib/format";
import { cutoverLines, HOLD_STATE } from "../lib/providers";
import { reasonProblem } from "../lib/removal";

export interface CutoverConnection {
  id: string;
  name: string;
  endpoint: string;
  enabled: boolean;
  new_services?: boolean;
  state?: string;
  slot?: number | null;
  slot_configured?: boolean;
  slot_origin_mismatch?: boolean;
  services?: number;
  archived_at?: string | null;
  // Issue #110: addresses that recognize this connection's subscription links (detection only).
  subscription_bases?: string[];
}

interface SlotView { slot: number; origin: string | null }

export function EndpointDialog({ connection, slots, onDone, onCancel }: { connection: CutoverConnection; slots: SlotView[]; onDone: () => void; onCancel: () => void }) {
  const action = useAction();
  const origin = slots.find((slot) => slot.slot === (connection.slot ?? 1))?.origin ?? "";
  const [endpoint, setEndpoint] = useState(origin !== connection.endpoint ? origin : "");
  const [reason, setReason] = useState("");
  const valid = Boolean(endpoint.trim()) && endpoint.trim() !== connection.endpoint && reasonProblem(reason, true) === null;
  const submit = async () => {
    if (!valid) return;
    const result = await action.run("POST", `/api/admin/providers/connections/${connection.id}/endpoint`, {
      endpoint: endpoint.trim(), expected_endpoint: connection.endpoint, reason: reason.trim(),
    });
    if (result.ok) onDone();
  };
  return (
    <ConfirmDialog
      title={`تغییر آدرس پنل «${connection.name}»`}
      summary={
        <>
          <p>فقط وقتی همان پنل پاسارگارد به آدرس دیگری رفته است. ابتدا روی سرور آدرس (و در صورت تغییر، کلید) همین اسلات را با فرمان <code dir="ltr">config set-pasarguard --slot {connection.slot ?? 1}</code> در مدیر سرور ذخیره کنید.</p>
          <p>سرور پیش از تغییر بررسی می‌کند که پنل در آدرس جدید همان پنل قبلی است (گروه‌ها و حساب‌های ساخته‌شده). سفارش‌ها، تمدیدها، لینک‌ها و کارهای در صف مثل قبل ادامه پیدا می‌کنند.</p>
          <p className="muted">اگر پنل جدیدی است، از «افزودن اتصال دیگر» و «انتخاب برای سرویس‌های جدید» استفاده کنید.</p>
        </>
      }
      confirmLabel="بررسی و تغییر آدرس"
      busy={action.busy}
      disabled={!valid}
      error={action.error}
      onConfirm={() => void submit()}
      onCancel={onCancel}
    >
      <Field label="آدرس جدید پنل (همان آدرس ذخیره‌شده روی سرور)">
        <input dir="ltr" inputMode="url" value={endpoint} maxLength={2048} placeholder="https://panel.example.com:8443" onChange={(e) => setEndpoint(e.target.value)} />
      </Field>
      {!origin ? <Notice tone="warn">اسلات این اتصال روی سرور تنظیم نشده است.</Notice> : null}
      <Field label="دلیل (الزامی)"><textarea rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
    </ConfirmDialog>
  );
}

interface Preview { current_primary_id: string | null; current_primary_name: string | null; counts: Record<string, number>; blocker: string | null }

const BLOCKERS: Record<string, string> = {
  already_primary: "این اتصال هم‌اکنون برای سرویس‌های جدید انتخاب شده است.",
  connection_unavailable: "این اتصال خاموش یا بایگانی است.",
  secret_slot_unconfigured: "اسلات کلید این پنل روی سرور تنظیم نشده است (فرمان config set-pasarguard --slot N در مدیر سرور).",
  no_sellable_plan: "این پنل هنوز هیچ پلن آمادهٔ فروشی ندارد. ابتدا پلن‌ها را به این پنل کپی و فعال کنید.",
};

export function PrimaryDialog({ connection, onDone, onCancel }: { connection: CutoverConnection; onDone: () => void; onCancel: () => void }) {
  const preview = useLoad<Preview>(`/api/admin/providers/connections/${connection.id}/cutover`);
  const action = useAction();
  const [reason, setReason] = useState("");
  const [typed, setTyped] = useState("");
  const data = preview.status === "ready" ? preview.data : null;
  const ready = Boolean(data) && !data?.blocker && reasonProblem(reason, true) === null && typed.trim() === connection.name;
  const submit = async () => {
    if (!data || !ready) return;
    const result = await action.run("POST", `/api/admin/providers/connections/${connection.id}/primary`, {
      expected_primary_id: data.current_primary_id, reason: reason.trim(),
    });
    if (result.ok) onDone();
    else if (result.reason === "conflict" && result.code === "stale") preview.reload();
  };
  return (
    <ConfirmDialog
      title={`انتخاب «${connection.name}» برای سرویس‌های جدید`}
      summary={
        <>
          <p>از این لحظه خرید جدید، تست، هدیه و سرویس رایگان فقط روی این پنل ساخته می‌شوند{data?.current_primary_name ? ` و «${data.current_primary_name}» فقط برای لینک، مصرف و مدیریت سرویس‌های قبلی خودش می‌ماند` : ""}.</p>
          <p><strong>تمدید سرویس‌های پنل قبلی، حتی تمدید خودکار، دیگر انجام نمی‌شود</strong> و ربات به مشتری می‌گوید «پلن فعلی دیگر قابل تمدید نیست؛ لطفاً از پلن‌های جدید خرید کنید.». هیچ کاربر، سرویس یا کانفیگی جابه‌جا، حذف یا غیرفعال نمی‌شود و VPN مشتریان قطع نمی‌شود.</p>
          {preview.status === "loading" ? <p className="muted">در حال بررسی…</p> : null}
          {data ? <ul className="list-plain">{cutoverLines(data.counts).map((line) => <li key={line}>{line}</li>)}</ul> : null}
          {data?.blocker ? <Notice>{BLOCKERS[data.blocker] ?? "این تغییر اکنون ممکن نیست."}</Notice> : null}
        </>
      }
      confirmLabel="انتخاب برای سرویس‌های جدید"
      danger
      busy={action.busy}
      disabled={!ready}
      error={action.error}
      onConfirm={() => void submit()}
      onCancel={onCancel}
    >
      {data && !data.blocker ? (
        <>
          <Field label="دلیل (الزامی)"><textarea rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          <Field label={`برای تأیید، نام اتصال را دقیقاً بنویسید: ${connection.name}`}><input value={typed} onChange={(e) => setTyped(e.target.value)} /></Field>
        </>
      ) : null}
    </ConfirmDialog>
  );
}

interface Candidate {
  product_id: string; name: string; category: string; version_id: string; traffic_bytes: number; duration_days: number;
  selling_price_rials: number; connection_id: string | null; reseller_prices: number; stock_managed: boolean; copied_to: string[];
}
interface ProfileView { id: string; label: string; enabled: boolean; provider_connection_id: string; provider_group_id: string | null }

export function PlanCopyDialog({ connection, profiles, onCancel }: { connection: CutoverConnection; profiles: ProfileView[]; onCancel: () => void }) {
  const candidates = useLoad<Candidate[]>(`/api/admin/providers/connections/${connection.id}/plan-copies`);
  const action = useAction();
  const usable = profiles.filter((profile) => profile.provider_connection_id === connection.id && profile.enabled && profile.provider_group_id);
  const [profileId, setProfileId] = useState(usable[0]?.id ?? "");
  const [picked, setPicked] = useState<string[]>([]);
  const [results, setResults] = useState<{ source_product_id: string; product_id?: string; error?: string }[] | null>(null);
  const toggle = (id: string, on: boolean) => setPicked(on ? [...picked, id] : picked.filter((item) => item !== id));
  const submit = async () => {
    if (!profileId || picked.length === 0) return;
    const result = await action.run<{ source_product_id: string; product_id?: string; error?: string }[]>("POST", "/api/admin/providers/plan-copies", {
      items: picked.map((product_id) => ({ product_id, profile_id: profileId })),
    });
    if (result.ok) {
      setResults(result.data);
      setPicked([]);
      candidates.reload();
    }
  };
  const name = (id: string) => candidates.data?.find((item) => item.product_id === id)?.name ?? "پلن";
  return (
    <ConfirmDialog
      title={`کپی پلن‌ها به پنل «${connection.name}»`}
      summary={
        <>
          <p>برای هر پلن انتخاب‌شده یک پلن جدید و مستقل در ربات با همان نام، دسته، قیمت، حجم و مدت ساخته و به پروفایل این پنل وصل می‌شود. پلن‌های کپی‌شده غیرفعال ساخته می‌شوند تا پس از بررسی فعالشان کنید.</p>
          <p className="muted">هیچ کاربر یا حسابی روی پاسارگارد ساخته یا منتقل نمی‌شود. موجودی، رزروها و قیمت‌های ویژهٔ نمایندگان کپی نمی‌شوند و باید جداگانه بررسی شوند.</p>
        </>
      }
      confirmLabel="کپی پلن‌های انتخاب‌شده"
      busy={action.busy}
      disabled={!profileId || picked.length === 0}
      error={action.error}
      onConfirm={() => void submit()}
      onCancel={onCancel}
    >
      <Field label="پروفایل مقصد روی این پنل">
        <select value={profileId} onChange={(e) => setProfileId(e.target.value)}>
          {usable.map((profile) => <option key={profile.id} value={profile.id}>{profile.label}</option>)}
        </select>
      </Field>
      {usable.length === 0 ? <Notice tone="warn">این پنل هنوز پروفایل فعالی ندارد؛ ابتدا گروه‌ها را بررسی و یک پروفایل بسازید.</Notice> : null}
      <LoadGate status={candidates.status === "ready" && !candidates.data ? "loading" : candidates.status} onRetry={candidates.reload}>
        {candidates.data?.length === 0 ? <p className="muted">پلنی برای کپی وجود ندارد.</p> : null}
        <ul className="list-plain">
          {candidates.data?.map((item) => {
            const already = item.copied_to.length > 0;
            return (
              <li key={item.product_id} className="stack">
                <label className="check">
                  <input type="checkbox" disabled={already} checked={picked.includes(item.product_id)} onChange={(e) => toggle(item.product_id, e.target.checked)} />
                  <strong>{item.name}</strong> <span className="muted">{item.category}</span>
                </label>
                <span className="muted">{formatBytes(item.traffic_bytes)} · {item.duration_days.toLocaleString("fa-IR-u-nu-latn")} روز · {formatTomanExact(item.selling_price_rials)}</span>
                {already ? <Badge>قبلاً کپی شده: {item.copied_to.join("، ")}</Badge> : null}
                {item.reseller_prices ? <Badge tone="warn">{item.reseller_prices.toLocaleString("fa-IR-u-nu-latn")} قیمت نماینده کپی نمی‌شود</Badge> : null}
                {item.stock_managed ? <Badge tone="warn">موجودی کپی نمی‌شود</Badge> : null}
              </li>
            );
          })}
        </ul>
      </LoadGate>
      {results ? (
        <Notice tone={results.every((item) => item.product_id) ? "good" : "warn"}>
          {results.map((item) => item.product_id ? `«${name(item.source_product_id)}» کپی شد (غیرفعال).` : `«${name(item.source_product_id)}»: ${item.error === "already_copied" ? "قبلاً کپی شده بود" : "کپی نشد"}`).join(" ")}
          {" "}<Link href="/catalog">مشاهده در پلن‌ها</Link>
        </Notice>
      ) : null}
    </ConfirmDialog>
  );
}

interface Hold {
  order_id: string; state: string; kind: string; plan: string; connection: string; traffic_bytes: number; duration_days: number;
  amount_rial: number; order_created_at: string; held_at: string; subscription_id: string | null;
}
interface Option { product_id: string; plan_name: string; category_name: string; traffic_bytes: number; duration_days: number; profile_id: string; profile_label: string }

function HoldDecision({ hold, onDone, onCancel }: { hold: Hold; onDone: () => void; onCancel: () => void }) {
  const options = useLoad<Option[]>("/api/admin/manual-service/options");
  const action = useAction();
  const [choice, setChoice] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [reason, setReason] = useState("");
  const [release, setRelease] = useState(false);
  const option = options.data?.find((item) => `${item.product_id}:${item.profile_id}` === choice) ?? null;
  const weaker = option !== null && (option.traffic_bytes < hold.traffic_bytes || option.duration_days < hold.duration_days);
  const needsConfirmation = weaker || hold.kind !== "purchase";
  const valid = reasonProblem(reason, true) === null && (release || (option !== null && (!needsConfirmation || confirmed)));
  const submit = async () => {
    if (!valid) return;
    const result = release
      ? await action.run("POST", `/api/admin/providers/cutover-holds/${hold.order_id}/release`, { reason: reason.trim() })
      : await action.run("POST", `/api/admin/providers/cutover-holds/${hold.order_id}/deliver`, {
          product_id: option?.product_id, profile_id: option?.profile_id, customer_confirmed: confirmed, reason: reason.trim(),
        });
    if (result.ok) onDone();
  };
  return (
    <ConfirmDialog
      title={`تصمیم دربارهٔ سفارش «${hold.plan}»`}
      summary={
        <>
          <p>این سفارش پیش از تعویض پنل روی «{hold.connection}» ثبت و پرداخت شده ولی تحویل نشده است: {formatBytes(hold.traffic_bytes)} · {hold.duration_days.toLocaleString("fa-IR-u-nu-latn")} روز · {formatTomanExact(hold.amount_rial)}{hold.kind !== "purchase" ? " (تمدید سرویس قبلی)" : ""}.</p>
          <p className="muted">تحویل فقط یک بار و به‌صورت یک سرویس جدید روی پنل فعلی انجام می‌شود؛ پرداخت، قیمت و سوابق سفارش اصلی تغییر نمی‌کنند و هزینهٔ دیگری گرفته نمی‌شود.</p>
        </>
      }
      confirmLabel={release ? "ثبت برای رسیدگی دستی" : "تحویل روی پنل جدید"}
      danger={release}
      busy={action.busy}
      disabled={!valid}
      error={action.error}
      onConfirm={() => void submit()}
      onCancel={onCancel}
    >
      <label className="check"><input type="checkbox" checked={release} onChange={(e) => setRelease(e.target.checked)} /> تحویل ممکن نیست؛ دستی رسیدگی شود (شارژ کیف پول مشتری یا ساخت سرویس رایگان)</label>
      {!release ? (
        <>
          <Field label="پلن و پروفایل پنل جدید">
            <select value={choice} onChange={(e) => setChoice(e.target.value)}>
              <option value="">انتخاب کنید…</option>
              {options.data?.map((item) => (
                <option key={`${item.product_id}:${item.profile_id}`} value={`${item.product_id}:${item.profile_id}`}>
                  {item.category_name} · {item.plan_name} · {formatBytes(item.traffic_bytes)} · {item.duration_days.toLocaleString("fa-IR-u-nu-latn")} روز · {item.profile_label}
                </option>
              ))}
            </select>
          </Field>
          {options.status === "ready" && options.data?.length === 0 ? <Notice tone="warn">پلن فعال قابل‌تحویلی روی پنل جدید نیست؛ ابتدا پلن‌ها را کپی و فعال کنید.</Notice> : null}
          {needsConfirmation && option ? (
            <>
              <Notice tone="warn">{hold.kind !== "purchase" ? "این سفارش تمدید بوده است؛ تحویل آن یک سرویس جدید روی پنل جدید است." : "حجم یا مدت این پلن از سفارش اصلی کمتر است."} پیش از تحویل، رضایت مشتری را بگیرید.</Notice>
              <label className="check"><input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} /> مشتری شرایط جدید را تأیید کرده است</label>
            </>
          ) : null}
        </>
      ) : <p className="muted">پس از ثبت، از صفحهٔ مشتری با «شارژ کیف پول مشتری» یا «ساخت سرویس رایگان» رسیدگی کنید (<Link href={`/orders/${hold.order_id}`}>سفارش</Link>).</p>}
      <Field label="دلیل (الزامی)"><textarea rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
    </ConfirmDialog>
  );
}

export function CutoverHolds({ canDecide }: { canDecide: boolean }) {
  const [state, setState] = useState<"held" | "delivered" | "released">("held");
  const holds = useLoad<Hold[]>(`/api/admin/providers/cutover-holds?state=${state}`);
  const [deciding, setDeciding] = useState<Hold | null>(null);
  if (holds.status === "forbidden") return null;
  return (
    <section className="card stack" id="cutover-holds">
      <div className="section-head">
        <h2>سفارش‌های منتظر تحویل پس از تعویض پنل</h2>
        <Field label="نمایش">
          <select value={state} onChange={(e) => setState(e.target.value as "held" | "delivered" | "released")}>
            {Object.entries(HOLD_STATE).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
          </select>
        </Field>
      </div>
      <p className="muted">سفارش‌های پرداخت‌شدهٔ پنل قبلی که هنگام تعویض پنل تحویل نشده بودند خودکار تحویل نمی‌شوند. این صف با «بررسی پرداخت» یکی نیست: پرداخت آن‌ها قبلاً تأیید شده است.</p>
      <LoadGate status={holds.status === "ready" && !holds.data ? "loading" : holds.status} onRetry={holds.reload}>
        {holds.data?.length === 0 ? <p className="muted">موردی نیست.</p> : null}
        <ul className="list-plain">
          {holds.data?.map((hold) => (
            <li key={hold.order_id} className="row">
              <Link href={`/orders/${hold.order_id}`}><strong>{hold.plan}</strong></Link>
              <span className="muted">{hold.connection} · {formatTomanExact(hold.amount_rial)} · {dateTime(hold.held_at)}</span>
              {hold.kind !== "purchase" ? <Badge tone="warn">تمدید</Badge> : null}
              <Badge tone={hold.state === "held" ? "warn" : "neutral"}>{HOLD_STATE[hold.state] ?? hold.state}</Badge>
              {hold.subscription_id ? <Link href={`/services/${hold.subscription_id}`}>سرویس تحویل‌شده</Link> : null}
              {canDecide && hold.state === "held" ? <button type="button" className="btn sm" onClick={() => setDeciding(hold)}>تصمیم</button> : null}
            </li>
          ))}
        </ul>
      </LoadGate>
      {deciding ? <HoldDecision hold={deciding} onDone={() => { setDeciding(null); holds.reload(); }} onCancel={() => setDeciding(null)} /> : null}
    </section>
  );
}
