"use client";

import { useState } from "react";

import { CustomerName, Money, Tabs, useCan, type Paged } from "../../components/finance";
import { useAction, useLoad, usePersistedState } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice, Pager, StateCard } from "../../components/ui";
import { pageQuery } from "../../lib/finance";
import { dateTime, label } from "../../lib/format";
import { exactTomanToRials, formatBytes, formatDuration, formatTomanExact, normalizeDigits } from "../../lib/money";
import { errorMessage } from "../../lib/permissions";
import { buildResellerPrice, PRICE_POLICY, rialToTomanInput, savingPercent } from "../../lib/resellers";
import { routeFor } from "../../lib/routes";

interface ResellerRow {
  user_id: string;
  telegram_id: number | null;
  username: string | null;
  customer_active: boolean;
  reseller_active: boolean;
  revision: number;
  updated_at: string | null;
}
interface PriceRevision { id: string; revision: number; price_rial: number | null; list_price_rial: number; is_current: boolean; created_at: string }
interface PlanPrice {
  product_id: string; product_name: string; category_name: string; selectable: boolean;
  version_id: string; version_number: number; traffic_bytes: number; duration_days: number;
  list_price_rial: number; reseller: PriceRevision | null;
}
interface HistoryRow extends PriceRevision { version_id: string; version_number: number }
interface Preview {
  version_id: string | null; available: boolean; reseller_active: boolean;
  reseller_price_rial: number | null; list_price_rial: number | null; price_rial: number | null; policy: string | null;
}

type Tab = "resellers" | "prices" | "preview";
const TABS = [["resellers", "نمایندگان"], ["prices", "قیمت ویژهٔ پلن‌ها"], ["preview", "پیش‌نمایش قیمت"]] as const;

// Exact Telegram numeric ID or @username; returns the backend query, or null if malformed.
function lookupQuery(input: string): string | null {
  const text = normalizeDigits(input.trim());
  if (/^\d{1,19}$/.test(text)) return `telegram_id=${text}`;
  const name = text.replace(/^@/, "");
  return /^[A-Za-z0-9_]{1,32}$/.test(name) ? `username=${name}` : null;
}

function useResolve() {
  const { api } = useAdmin();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const resolve = async (input: string): Promise<ResellerRow | null> => {
    const query = lookupQuery(input);
    if (!query) {
      setProblem("شناسهٔ عددی تلگرام یا نام کاربری را دقیق وارد کنید.");
      return null;
    }
    setBusy(true);
    setProblem(null);
    const result = await api<ResellerRow>(`/api/admin/resellers/resolve?${query}`);
    setBusy(false);
    if (result.ok) return result.data;
    setProblem(result.reason === "not_found" ? "کاربری با این مشخصات در ربات پیدا نشد." : errorMessage(result.reason === "forbidden" ? "forbidden" : undefined));
    return null;
  };
  return { busy, problem, resolve };
}

function StatusBadge({ row }: { row: ResellerRow }) {
  if (row.reseller_active) return <Badge tone="good">نماینده فعال</Badge>;
  return <Badge>{row.revision ? "نمایندگی لغوشده" : "مشتری عادی"}</Badge>;
}

function EligibilityButton({ row, onDone }: { row: ResellerRow; onDone: (row: ResellerRow) => void }) {
  const action = useAction();
  const [open, setOpen] = useState(false);
  const enable = !row.reseller_active;
  if (enable && !row.customer_active) return <span className="muted">حساب کاربر فعال نیست</span>;
  const submit = async () => {
    const result = await action.run<ResellerRow>("POST", `/api/admin/resellers/${row.user_id}`, {
      active: enable, expected_revision: row.revision,
    });
    if (result.ok) {
      setOpen(false);
      onDone(result.data);
    }
  };
  return (
    <>
      <button type="button" className={`button small${enable ? "" : " ghost"}`} onClick={() => setOpen(true)}>
        {enable ? "فعال‌کردن نمایندگی" : "لغو نمایندگی"}
      </button>
      {open ? (
        <ConfirmDialog
          title={enable ? "فعال‌کردن نمایندگی" : "لغو نمایندگی"}
          summary={
            enable
              ? "از این پس سفارش‌های جدیدی که این کاربر می‌سازد (خرید، تمدید، هدیه و تمدید خودکار) با قیمت نمایندهٔ هر پلن محاسبه می‌شود. کاربر هیچ دسترسی ادمینی نمی‌گیرد."
              : "سفارش‌های جدید این کاربر با قیمت عادی محاسبه می‌شود. سفارش‌ها، پرداخت‌ها و سوابق قبلی بدون تغییر می‌مانند."
          }
          confirmLabel={enable ? "فعال شود" : "لغو شود"}
          danger={!enable}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setOpen(false); action.clear(); }}
        />
      ) : null}
    </>
  );
}

function Resellers() {
  const can = useCan();
  const manage = can("resellers.manage");
  const [filters, setFilters] = usePersistedState("resellers", { status: "active", page: 1 });
  const { status, data, reload } = useLoad<Paged<ResellerRow>>(`/api/admin/resellers?${pageQuery(filters.page, { status: filters.status })}`);
  const lookup = useResolve();
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<ResellerRow | null>(null);
  const changed = (row: ResellerRow) => {
    setFound(row);
    reload();
  };
  return (
    <div className="stack">
      <form className="card stack" onSubmit={(event) => { event.preventDefault(); void lookup.resolve(query).then(setFound); }}>
        <h2>
          جست‌وجوی مشتری <HelpTip title="انتخاب نماینده" text="فقط کاربری که قبلاً ربات را شروع کرده و حساب فعال دارد قابل انتخاب است. نام کاربری فقط برای پیدا کردن است؛ ملاک هویت، شناسهٔ عددی تلگرام است." />
        </h2>
        <div className="row">
          <Field label="شناسهٔ عددی تلگرام یا ‎@username">
            <input dir="ltr" value={query} maxLength={40} onChange={(e) => setQuery(e.target.value)} />
          </Field>
          <button type="submit" className="button" disabled={lookup.busy}>{lookup.busy ? "در حال جست‌وجو…" : "جست‌وجو"}</button>
        </div>
        {lookup.problem ? <Notice>{lookup.problem}</Notice> : null}
        {found ? (
          <div className="row-item">
            <span><CustomerName customer={found} /></span>
            <StatusBadge row={found} />
            {manage ? <EligibilityButton key={`${found.user_id}:${found.revision}`} row={found} onDone={changed} /> : null}
          </div>
        ) : null}
      </form>
      <Tabs
        tabs={[["active", "نمایندگان فعال"], ["revoked", "لغوشده"]] as const}
        value={filters.status as "active" | "revoked"}
        onChange={(value) => setFilters({ status: value, page: 1 })}
      />
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.items.length === 0 ? (
          <StateCard title={filters.status === "active" ? "هنوز نماینده‌ای فعال نشده" : "نمایندگی لغوشده‌ای وجود ندارد"} text="برای فعال‌کردن، مشتری را با شناسهٔ تلگرام جست‌وجو کنید." />
        ) : data ? (
          <section className="card list" aria-busy={status === "loading"}>
            <ul>
              {data.items.map((row) => (
                <li key={row.user_id} className="row-item">
                  <span><CustomerName customer={row} /></span>
                  <StatusBadge row={row} />
                  <span className="muted">آخرین تغییر: {dateTime(row.updated_at)}</span>
                  {manage ? <EligibilityButton key={`${row.user_id}:${row.revision}`} row={row} onDone={changed} /> : null}
                </li>
              ))}
            </ul>
            <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={(page) => setFilters({ ...filters, page })} />
          </section>
        ) : null}
      </LoadGate>
    </div>
  );
}

function PriceEditor({ plan, clear, onDone, onCancel }: { plan: PlanPrice; clear: boolean; onDone: () => void; onCancel: () => void }) {
  const action = useAction();
  const current = plan.reseller?.price_rial ?? null;
  const [toman, setToman] = useState(current ? rialToTomanInput(current) : "");
  const [confirm, setConfirm] = useState(clear);
  const [problem, setProblem] = useState<string | null>(null);
  const form = { versionId: plan.version_id, revision: plan.reseller?.revision ?? 0, listPriceRial: plan.list_price_rial, toman, clear };
  const typed = exactTomanToRials(toman);
  const open = () => {
    const built = buildResellerPrice(form);
    if (!built.ok) return setProblem(built.error);
    setProblem(null);
    setConfirm(true);
  };
  const submit = async () => {
    const built = buildResellerPrice(form);
    if (!built.ok) return;
    const result = await action.run("POST", `/api/admin/reseller-prices/${plan.product_id}`, built.payload);
    if (result.ok) onDone();
  };
  const summary = clear
    ? `قیمت ویژهٔ نسخهٔ ${plan.version_number.toLocaleString("fa-IR-u-nu-latn")} حذف می‌شود و نمایندگان از این پس قیمت عادی (${formatTomanExact(plan.list_price_rial)}) می‌پردازند.`
    : `قیمت نماینده برای نسخهٔ ${plan.version_number.toLocaleString("fa-IR-u-nu-latn")} از ${current ? formatTomanExact(current) : "«بدون قیمت ویژه»"} به ${typed ? formatTomanExact(typed) : "—"} (${typed ? typed.toLocaleString("fa-IR-u-nu-latn") : "—"} ریال) تغییر می‌کند.`;
  return (
    <form className="stack" onSubmit={(event) => { event.preventDefault(); open(); }}>
      {clear ? null : (
        <>
          <Field label="قیمت نماینده (تومان)" help={{ title: "قیمت نماینده", text: "قیمت به تومان؛ برای مبلغ غیررُند حداکثر یک رقم اعشار (یک ریال) مجاز است. نمی‌تواند از قیمت عادی بیشتر باشد." }}>
            <input dir="ltr" inputMode="decimal" value={toman} onChange={(e) => setToman(e.target.value)} />
          </Field>
          <p className="muted">
            {typed ? <>معادل {typed.toLocaleString("fa-IR-u-nu-latn")} ریال · قیمت عادی {formatTomanExact(plan.list_price_rial)} · کاهش {savingPercent(plan.list_price_rial, typed)}</> : "مبلغ معتبر وارد نشده است."}
          </p>
          {problem ? <Notice>{problem}</Notice> : null}
          <div className="row">
            <button type="submit" className="button small" disabled={action.busy}>ذخیره</button>
            <button type="button" className="button ghost small" onClick={onCancel}>انصراف</button>
          </div>
        </>
      )}
      {confirm ? (
        <ConfirmDialog
          title={clear ? "حذف قیمت ویژه" : "ثبت قیمت نماینده"}
          summary={<>{summary} فقط سفارش‌های جدید اثر می‌گیرند؛ سفارش‌ها، رزروها، پرداخت‌ها و بازپرداخت‌های قبلی قیمت ثبت‌شدهٔ خود را حفظ می‌کنند.</>}
          confirmLabel={clear ? "حذف شود" : "ثبت شود"}
          danger={clear}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirm(false); action.clear(); if (clear) onCancel(); }}
        />
      ) : null}
    </form>
  );
}

function History({ productId }: { productId: string }) {
  const { status, data, reload } = useLoad<HistoryRow[]>(`/api/admin/reseller-prices/${productId}`);
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data && data.length === 0 ? <p className="muted">هنوز قیمت ویژه‌ای برای این پلن ثبت نشده است.</p> : null}
      {data && data.length ? (
        <ul className="list-plain">
          {data.map((row) => (
            <li key={row.id} className="muted">
              نسخهٔ {row.version_number.toLocaleString("fa-IR-u-nu-latn")} · بازنگری {row.revision.toLocaleString("fa-IR-u-nu-latn")} ·{" "}
              {row.price_rial === null ? "حذف قیمت ویژه" : <Money rial={row.price_rial} />} · {dateTime(row.created_at)}
              {row.is_current ? " · جاری" : ""}
            </li>
          ))}
        </ul>
      ) : null}
    </LoadGate>
  );
}

function PlanCard({ plan, manage, onChanged }: { plan: PlanPrice; manage: boolean; onChanged: () => void }) {
  const [mode, setMode] = useState<"view" | "edit" | "clear" | "history">("view");
  const price = plan.reseller?.price_rial ?? null;
  const done = () => {
    setMode("view");
    onChanged();
  };
  return (
    <li className="stack">
      <div className="section-head">
        <strong>{plan.product_name}</strong>
        <span className="row">
          <Badge>{plan.category_name}</Badge>
          <Badge>نسخهٔ {plan.version_number.toLocaleString("fa-IR-u-nu-latn")}</Badge>
          {plan.selectable ? null : <Badge tone="warn">فعلاً قابل خرید نیست</Badge>}
        </span>
      </div>
      <dl className="facts">
        <dt>حجم و مدت</dt><dd>{formatBytes(plan.traffic_bytes)} · {formatDuration(plan.duration_days * 86400)}</dd>
        <dt>قیمت عادی</dt><dd><Money rial={plan.list_price_rial} /> <span className="muted">({plan.list_price_rial.toLocaleString("fa-IR-u-nu-latn")} ریال)</span></dd>
        <dt>قیمت نماینده</dt>
        <dd>
          {price === null ? (
            <span className="muted">تعیین نشده — نمایندگان قیمت عادی را می‌پردازند</span>
          ) : (
            <><Money rial={price} /> <span className="muted">({price.toLocaleString("fa-IR-u-nu-latn")} ریال · کاهش {savingPercent(plan.list_price_rial, price)})</span></>
          )}
        </dd>
      </dl>
      {mode === "edit" || mode === "clear" ? (
        <PriceEditor key={`${plan.version_id}:${plan.reseller?.revision ?? 0}`} plan={plan} clear={mode === "clear"} onDone={done} onCancel={() => setMode("view")} />
      ) : (
        <div className="row">
          {manage ? <button type="button" className="button small" onClick={() => setMode("edit")}>{price === null ? "تعیین قیمت نماینده" : "ویرایش قیمت"}</button> : null}
          {manage && price !== null ? <button type="button" className="button ghost small" onClick={() => setMode("clear")}>حذف قیمت ویژه</button> : null}
          <button type="button" className="button ghost small" aria-expanded={mode === "history"} onClick={() => setMode(mode === "history" ? "view" : "history")}>تاریخچه</button>
        </div>
      )}
      {mode === "history" ? <History productId={plan.product_id} /> : null}
    </li>
  );
}

function Prices() {
  const can = useCan();
  const [page, setPage] = usePersistedState("reseller-prices", 1);
  const { status, data, reload } = useLoad<Paged<PlanPrice>>(`/api/admin/reseller-prices?${pageQuery(page)}`);
  return (
    <div className="stack">
      <Notice tone="warn">
        قیمت نماینده به نسخهٔ فعلی هر پلن بسته است. با انتشار نسخهٔ جدید پلن، قیمت ویژه منتقل نمی‌شود و تا تعیین دوباره، قیمت عادی اعمال می‌شود. کد تخفیف روی قیمت نماینده اعمال نمی‌شود.
      </Notice>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.items.length === 0 ? (
          <StateCard title="پلنی منتشر نشده است" text="ابتدا در «پلن‌ها و قیمت» نسخه‌ای از پلن منتشر کنید." />
        ) : data ? (
          <section className="card list" aria-busy={status === "loading"}>
            <ul>
              {data.items.map((plan) => (
                <PlanCard key={`${plan.version_id}:${plan.reseller?.revision ?? 0}`} plan={plan} manage={can("resellers.manage")} onChanged={reload} />
              ))}
            </ul>
            <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={setPage} />
          </section>
        ) : null}
      </LoadGate>
    </div>
  );
}

function PreviewTab() {
  const { api } = useAdmin();
  const lookup = useResolve();
  const [query, setQuery] = useState("");
  const [customer, setCustomer] = useState<ResellerRow | null>(null);
  const [productId, setProductId] = useState("");
  const plans = useLoad<Paged<PlanPrice>>("/api/admin/reseller-prices?page=1&page_size=50");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const run = async () => {
    if (!customer || !productId) return;
    setProblem(null);
    const result = await api<Preview>(`/api/admin/resellers/preview?user_id=${customer.user_id}&product_id=${productId}`);
    if (result.ok) setPreview(result.data);
    else setProblem(errorMessage(result.reason === "not_found" ? "not_found" : undefined));
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); void run(); }}>
      <h2>
        پیش‌نمایش قیمت <HelpTip title="پیش‌نمایش" text="قیمتی که اگر این کاربر همین حالا سفارش جدیدی بسازد اعمال می‌شود. هیچ سفارش، رزرو یا تغییری در کیف پول ایجاد نمی‌شود." />
      </h2>
      <div className="row">
        <Field label="خریدار (شناسهٔ تلگرام یا ‎@username)">
          <input dir="ltr" value={query} maxLength={40} onChange={(e) => { setQuery(e.target.value); setCustomer(null); setPreview(null); }} />
        </Field>
        <button type="button" className="button ghost" disabled={lookup.busy} onClick={() => void lookup.resolve(query).then(setCustomer)}>یافتن</button>
      </div>
      {lookup.problem ? <Notice>{lookup.problem}</Notice> : null}
      {customer ? <p className="row"><CustomerName customer={customer} /> <StatusBadge row={customer} /></p> : null}
      <Field label="پلن">
        <select value={productId} onChange={(e) => { setProductId(e.target.value); setPreview(null); }}>
          <option value="">انتخاب پلن</option>
          {plans.data?.items.map((plan) => <option key={plan.product_id} value={plan.product_id}>{plan.category_name} · {plan.product_name}</option>)}
        </select>
      </Field>
      <div className="row"><button type="submit" className="button" disabled={!customer || !productId}>محاسبهٔ قیمت</button></div>
      {problem ? <Notice>{problem}</Notice> : null}
      {preview ? (
        preview.available && preview.price_rial !== null ? (
          <dl className="facts">
            <dt>قیمت عادی</dt><dd><Money rial={preview.list_price_rial} /></dd>
            <dt>قیمت نماینده</dt><dd>{preview.reseller_price_rial === null ? "تعیین نشده" : <Money rial={preview.reseller_price_rial} />}</dd>
            <dt>قیمت قابل پرداخت</dt><dd><strong><Money rial={preview.price_rial} /></strong> · <Badge tone={preview.policy === "reseller_price" ? "good" : "neutral"}>{label(PRICE_POLICY, preview.policy)}</Badge></dd>
            <dt>توضیح</dt>
            <dd className="muted">
              {preview.policy === "reseller_price"
                ? "خریدار نمایندهٔ فعال است و این پلن قیمت ویژه دارد. کد تخفیف روی این سفارش پذیرفته نمی‌شود."
                : preview.reseller_active
                  ? "خریدار نماینده است اما برای نسخهٔ فعلی این پلن قیمت ویژه تعیین نشده؛ قیمت عادی اعمال می‌شود."
                  : "خریدار نمایندهٔ فعال نیست؛ قیمت عادی اعمال می‌شود. وضعیت گیرندهٔ هدیه در قیمت اثری ندارد."}
            </dd>
          </dl>
        ) : (
          <Notice tone="warn">این پلن در حال حاضر قابل خرید نیست.</Notice>
        )
      ) : null}
    </form>
  );
}

export default function ResellersPage() {
  const [tab, setTab] = usePersistedState<Tab>("resellers-tab", "resellers");
  const help = routeFor("/resellers")?.help;
  return (
    <>
      <h1>نمایندگان {help ? <HelpTip title={help.title} text={help.text} /> : null}</h1>
      <Tabs tabs={TABS} value={tab} onChange={setTab} />
      {tab === "resellers" ? <Resellers /> : tab === "prices" ? <Prices /> : <PreviewTab />}
    </>
  );
}
