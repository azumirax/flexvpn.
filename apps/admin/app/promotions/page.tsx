"use client";

import Link from "next/link";
import { useState } from "react";

import { Tabs, useCan } from "../../components/finance";
import { useAction, useLoad, usePersistedState } from "../../components/hooks";
import { Panel } from "../../components/layers";
import { useDirtyGuard } from "../../components/studio";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice, StateCard } from "../../components/ui";
import { buildDiscount, type DiscountForm } from "../../lib/finance";
import { dateTime } from "../../lib/format";
import { bpsToPercent, formatTomanExact } from "../../lib/money";

interface Settings {
  code: string; kind: "percentage" | "fixed"; value: number; product_ids: string[];
  order_kind: "purchase" | "renewal" | "both"; new_user_only: boolean; starts_at: string | null; ends_at: string | null;
  max_total_uses: number | null; max_uses_per_user: number | null; enabled: boolean;
}
interface Code { id: string; code: string; enabled: boolean; revision: number; settings: Settings; updated_at: string; redemptions: number }
interface Category { id: string; name: string }
interface Product { id: string; name: string; state: string }

const ORDER_KINDS = { both: "خرید و تمدید", purchase: "فقط خرید", renewal: "فقط تمدید" } as const;

function local(iso: string | null): string {
  if (!iso) return "";
  const date = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function toForm(code?: Code): DiscountForm {
  const s = code?.settings;
  return {
    code: s?.code ?? "", kind: s?.kind ?? "percentage",
    value: s ? (s.kind === "percentage" ? bpsToPercent(s.value) : String(s.value / 10)) : "",
    productIds: s?.product_ids ?? [], orderKind: s?.order_kind ?? "both", newUserOnly: s?.new_user_only ?? false,
    startsAt: local(s?.starts_at ?? null), endsAt: local(s?.ends_at ?? null),
    maxTotal: s?.max_total_uses ? String(s.max_total_uses) : "", maxPerUser: s?.max_uses_per_user ? String(s.max_uses_per_user) : "",
    enabled: s?.enabled ?? true,
  };
}

function ProductPicker({ selected, onChange }: { selected: string[]; onChange: (ids: string[]) => void }) {
  const categories = useLoad<Category[]>("/api/admin/catalog/categories?include_unavailable=true");
  const [category, setCategory] = useState("");
  const products = useLoad<Product[]>(category ? `/api/admin/catalog/categories/${category}/products?include_unavailable=true` : null);
  return (
    <div className="stack">
      <Field label="دسته برای انتخاب پلن">
        <select value={category} onChange={(e) => setCategory(e.target.value)}>
          <option value="">انتخاب دسته</option>
          {categories.data?.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </Field>
      {category && products.data ? (
        <div className="list-plain">
          {products.data.map((product) => (
            <label key={product.id} className="check">
              <input
                type="checkbox"
                checked={selected.includes(product.id)}
                onChange={(e) => onChange(e.target.checked ? [...selected, product.id] : selected.filter((id) => id !== product.id))}
              />
              {product.name}
            </label>
          ))}
        </div>
      ) : null}
      <p className="muted">{selected.length ? `${selected.length.toLocaleString("fa-IR-u-nu-latn")} پلن انتخاب شده است.` : "بدون انتخاب: برای همهٔ پلن‌ها معتبر است."}</p>
      {selected.length ? <button type="button" className="button ghost small" onClick={() => onChange([])}>همهٔ پلن‌ها</button> : null}
    </div>
  );
}

function DiscountEditor({ code, onDone, onCancel }: { code?: Code; onDone: () => void; onCancel: () => void }) {
  const can = useCan();
  const action = useAction();
  const [form, setForm] = useState<DiscountForm>(() => toForm(code));
  const [confirm, setConfirm] = useState(false);
  useDirtyGuard(form);
  const [problem, setProblem] = useState<string | null>(null);
  const set = (patch: Partial<DiscountForm>) => setForm({ ...form, ...patch });
  const open = () => {
    const built = buildDiscount(form);
    if (!built.ok) return setProblem(built.error);
    setProblem(null);
    setConfirm(true);
  };
  const submit = async () => {
    const built = buildDiscount(form);
    if (!built.ok) return;
    const result = await action.run("POST", "/api/admin/customer-controls/discounts", built.payload);
    if (result.ok) {
      setConfirm(false);
      onDone();
    }
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); open(); }}>
      <h2>{code ? `ویرایش ${code.code}` : "کد تخفیف جدید"}</h2>
      <div className="field-grid">
        <Field label="کد" help={{ title: "کد تخفیف", text: "حروف بزرگ انگلیسی، عدد، - یا _. ذخیرهٔ دوباره با همین کد، نسخهٔ جدید تنظیمات را می‌سازد." }}>
          <input dir="ltr" value={form.code} maxLength={64} disabled={Boolean(code)} onChange={(e) => set({ code: e.target.value.toUpperCase() })} />
        </Field>
        <Field label="نوع">
          <select value={form.kind} onChange={(e) => set({ kind: e.target.value as DiscountForm["kind"], value: "" })}>
            <option value="percentage">درصدی</option>
            <option value="fixed">مبلغ ثابت</option>
          </select>
        </Field>
        <Field label={form.kind === "percentage" ? "درصد (تا دو رقم اعشار)" : "مبلغ (تومان)"} help={form.kind === "fixed" ? { title: "مبلغ ثابت", text: "تخفیف هرگز از قیمت پلن بیشتر نمی‌شود." } : undefined}>
          <input dir="ltr" inputMode="decimal" value={form.value} onChange={(e) => set({ value: e.target.value })} />
        </Field>
        <Field label="کاربرد">
          <select value={form.orderKind} onChange={(e) => set({ orderKind: e.target.value as DiscountForm["orderKind"] })}>
            {Object.entries(ORDER_KINDS).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
          </select>
        </Field>
        <Field label="شروع (اختیاری)"><input type="datetime-local" value={form.startsAt} onChange={(e) => set({ startsAt: e.target.value })} /></Field>
        <Field label="پایان (اختیاری)"><input type="datetime-local" value={form.endsAt} onChange={(e) => set({ endsAt: e.target.value })} /></Field>
        <Field label="سقف کل استفاده (اختیاری)"><input dir="ltr" inputMode="numeric" value={form.maxTotal} onChange={(e) => set({ maxTotal: e.target.value })} /></Field>
        <Field label="سقف استفادهٔ هر خریدار (اختیاری)"><input dir="ltr" inputMode="numeric" value={form.maxPerUser} onChange={(e) => set({ maxPerUser: e.target.value })} /></Field>
      </div>
      <label className="check">
        <input type="checkbox" checked={form.newUserOnly} onChange={(e) => set({ newUserOnly: e.target.checked })} /> فقط خریدار جدید
        <HelpTip title="خریدار جدید" text="فقط کسی که هنوز هیچ خرید پرداخت‌شده‌ای ندارد؛ ملاک زمان عضویت نیست." />
      </label>
      <label className="check"><input type="checkbox" checked={form.enabled} onChange={(e) => set({ enabled: e.target.checked })} /> فعال</label>
      {can("catalog.read") ? <ProductPicker selected={form.productIds} onChange={(productIds) => set({ productIds })} /> : <p className="muted">برای محدودکردن به پلن خاص، دسترسی مشاهدهٔ پلن‌ها لازم است.</p>}
      {problem ? <Notice>{problem}</Notice> : null}
      <div className="row">
        <button type="submit" className="button small" disabled={action.busy}>ذخیره</button>
        <button type="button" className="button ghost small" onClick={onCancel}>انصراف</button>
      </div>
      {confirm ? (
        <ConfirmDialog
          title="ذخیرهٔ کد تخفیف"
          summary="تنظیمات جدید فقط روی سفارش‌هایی اثر دارد که از این پس کد را اعمال می‌کنند؛ سفارش‌های قبلی تخفیف ثبت‌شدهٔ خود را حفظ می‌کنند."
          confirmLabel="ذخیره"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirm(false); action.clear(); }}
        />
      ) : null}
    </form>
  );
}

function Discounts() {
  const can = useCan();
  const { status, data, reload } = useLoad<Code[]>("/api/admin/discount-codes");
  const [editing, setEditing] = useState<Code | "new" | null>(null);
  const manage = can("discounts.manage");
  return (
    <>
      {manage && editing === null ? <div className="row"><button type="button" className="button small" onClick={() => setEditing("new")}>کد تخفیف جدید</button></div> : null}
      {editing ? (
        <Panel onClose={() => setEditing(null)}>
          <DiscountEditor
            key={editing === "new" ? "new" : editing.id}
            code={editing === "new" ? undefined : editing}
            onDone={() => { setEditing(null); reload(); }}
            onCancel={() => setEditing(null)}
          />
        </Panel>
      ) : null}
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.length === 0 ? <StateCard title="کد تخفیفی تعریف نشده" /> : (
          <section className="card list">
            <ul>
              {data?.map((code) => (
                <li key={code.id} className="row-item">
                  <span className="item-link">
                    <strong dir="ltr">{code.code}</strong>
                    <span className="muted">
                      {code.settings.kind === "percentage" ? `${bpsToPercent(code.settings.value)}٪` : formatTomanExact(code.settings.value)} · {ORDER_KINDS[code.settings.order_kind]}
                      {code.settings.product_ids.length ? ` · ${code.settings.product_ids.length.toLocaleString("fa-IR-u-nu-latn")} پلن` : " · همهٔ پلن‌ها"}
                    </span>
                  </span>
                  <span className="muted">
                    استفاده: {code.redemptions.toLocaleString("fa-IR-u-nu-latn")}{code.settings.max_total_uses ? ` از ${code.settings.max_total_uses.toLocaleString("fa-IR-u-nu-latn")}` : ""}
                  </span>
                  <span className="muted">{code.settings.ends_at ? `تا ${dateTime(code.settings.ends_at)}` : "بدون پایان"} · نسخهٔ {code.revision.toLocaleString("fa-IR-u-nu-latn")}</span>
                  <span className="row">
                    <Badge tone={code.enabled ? "good" : "neutral"}>{code.enabled ? "فعال" : "غیرفعال"}</Badge>
                    {manage ? <button type="button" className="button ghost small" onClick={() => setEditing(code)}>ویرایش</button> : null}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </LoadGate>
    </>
  );
}

function Grants() {
  const can = useCan();
  return (
    <section className="card stack">
      <h2>اعتبار هدیه</h2>
      <p>اعتبار هدیه برای هر کاربر جداگانه با مبلغ، منشأ و انقضای اختیاری اعطا می‌شود و قبل از کیف پول نقدی مصرف می‌شود. مشاهده و اعطای آن در صفحهٔ کیف پول همان کاربر انجام می‌شود.</p>
      {can("wallet_admin.read") ? <Link className="button small" href="/wallets">رفتن به کیف پول کاربران</Link> : <Notice tone="warn">برای باز کردن کیف پول کاربر، دسترسی «مشاهدهٔ کیف پول» لازم است.</Notice>}
    </section>
  );
}

export default function Promotions() {
  const can = useCan();
  const tabs = ([["discounts", "کدهای تخفیف", "discounts.read"], ["grants", "اعتبار هدیه", "promotional.read"]] as const)
    .filter(([, , permission]) => can(permission))
    .map(([key, text]) => [key, text] as const);
  const [chosen, setTab] = usePersistedState<"discounts" | "grants">("promotions-tab", "discounts");
  const tab = tabs.some(([key]) => key === chosen) ? chosen : tabs[0]?.[0];
  return (
    <>
      <h1>
        تخفیف‌ها و اعتبار هدیه{" "}
        <HelpTip title="ترتیب محاسبه" text="قیمت پلن ← تخفیف ← اعتبار هدیه ← کیف پول نقدی ← باقی‌ماندهٔ بانکی. تخفیف فقط با تسویهٔ واقعی سفارش مصرف‌شده حساب می‌شود." />
      </h1>
      {tabs.length > 1 ? <Tabs tabs={tabs} value={tab ?? "discounts"} onChange={setTab} /> : null}
      {tab === "discounts" ? <Discounts /> : tab === "grants" ? <Grants /> : null}
    </>
  );
}
