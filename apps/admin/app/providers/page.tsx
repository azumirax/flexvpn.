"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { DotGlyph, EmptyLine, Facts, Fig, Ledger, Masthead, Pill, Region, Row } from "../../components/console";
import { useAction, useLoad } from "../../components/hooks";
import { Icon } from "../../components/icons";
import { Panel } from "../../components/layers";
import { CutoverHolds, EndpointDialog, PlanCopyDialog, PrimaryDialog, type CutoverConnection } from "../../components/provider-cutover";
import { ProviderOperations } from "../../components/provider-operations";
import { RemoveDialog, RestoreDialog } from "../../components/remove-dialog";
import { useAdmin } from "../../components/session";
import { useDirtyGuard } from "../../components/studio";
import { Badge, ConfirmDialog, Field, LoadGate, Notice } from "../../components/ui";
import { dateTime, isStale } from "../../lib/format";
import { nonNegativeInt } from "../../lib/money";
import { archivePhrase, capabilityLabel, compatDetail, compatibilityHeadline, connectionPayload, connectionProblem, connectionState, groupsSnapshot, inboundReason, PROVIDER_NAMES, readStatus, setupSteps, subscriptionBaseProblem, writeStatus, type Compatibility, type ConnectionForm, type ProviderType, type SecretSlot } from "../../lib/providers";

type Connection = CutoverConnection & { provider_type?: ProviderType };

function isXui(connection: Connection): boolean {
  return connection.provider_type === "xui";
}

interface Inbound { inbound_id: number; name: string; protocol: string; port: number; enabled: boolean; clients: number; sellable: boolean; reason: string | null }
interface InboundPage { total: number; offset: number; items: Inbound[] }

// Issue #101: the X-UI panel's inbounds as they are now (read-only, paged), with why one cannot
// take new sales. Only synchronized, sellable inbounds can be chosen as a product's destination.
function InboundsPanel({ connection }: { connection: Connection }) {
  const [offset, setOffset] = useState(0);
  const page = useLoad<InboundPage>(`/api/admin/providers/connections/${connection.id}/inbounds?offset=${offset}&limit=20`);
  return (
    <Region
      title="اینباندهای پنل X-UI"
      help={{ title: "اینباندهای پنل", text: "فهرست فعلی اینباندهای پنل (فقط خواندنی). برای فروش مستقل فقط اینباند Shadowsocks روشن با رمزنگاری aes-256-gcm، انتقال TCP ساده و بدون حجم، تاریخ پایان یا ریست دوره‌ای برای کل اینباند قابل انتخاب است. هر سرویس یک کاربر جدا با رمز خودش دارد." }}
    >
      <LoadGate status={page.status === "ready" && !page.data ? "loading" : page.status} onRetry={page.reload}>
        {page.data?.items.length ? (
          <Ledger label="اینباندهای پنل X-UI">
            {page.data.items.map((item) => (
              <Row
                key={item.inbound_id}
                lead={<DotGlyph name={item.sellable ? "check" : "dot"} size={14} />}
                title={<>{item.name} <bdi dir="ltr" className="muted">#{item.inbound_id}</bdi></>}
                sub={<><bdi dir="ltr">{item.protocol}</bdi> · پورت <bdi dir="ltr">{item.port}</bdi> · {item.clients.toLocaleString("fa-IR-u-nu-latn")} کاربر · {item.enabled ? "روشن" : "خاموش"}</>}
                status={<Pill tone={item.sellable ? "good" : "warn"}>{inboundReason(item.reason)}</Pill>}
              />
            ))}
          </Ledger>
        ) : (
          <EmptyLine glyph="dot">اینباندی در پنل نیست.</EmptyLine>
        )}
        {page.data && page.data.total > 20 ? (
          <div className="row">
            <button type="button" className="btn ghost sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 20))}>قبلی</button>
            <button type="button" className="btn ghost sm" disabled={offset + 20 >= page.data.total} onClick={() => setOffset(offset + 20)}>بعدی</button>
          </div>
        ) : null}
      </LoadGate>
    </Region>
  );
}

// Issue #110: the addresses that recognize this connection's subscription links when a customer adds
// a service bought outside the bot. Detection only: the bot never requests these addresses and they
// are not used for new services or delivery. HTTP and HTTPS of the same address are equivalent.
function SubscriptionBases({ connection, canManage, onSaved }: { connection: Connection; canManage: boolean; onSaved: () => void }) {
  const action = useAction();
  const [draft, setDraft] = useState("");
  const bases = connection.subscription_bases ?? [];
  const problem = draft.trim() ? subscriptionBaseProblem(draft) : null;
  const save = async (next: string[]) => {
    const result = await action.run("POST", `/api/admin/providers/connections/${connection.id}/subscription-bases`, { bases: next });
    if (result.ok) { setDraft(""); onSaved(); }
  };
  const example = isXui(connection) ? "https://sub.example.com:2096/sub/" : "https://panel.example.com/sub/";
  return (
    <Region
      title="آدرس‌های شناسایی لینک اشتراک"
      help={{ title: "آدرس‌های شناسایی لینک اشتراک", text: "وقتی مشتری با «افزودن سرویس قبلی» لینک اشتراک سرویسی را که قبلاً خارج از ربات خریده می‌فرستد، ربات با این نشانی‌ها پنل همان لینک را تشخیص می‌دهد؛ بخش بعد از نشانی، شناسهٔ اشتراک است. فقط برای تشخیص است: ربات به این نشانی‌ها درخواستی نمی‌فرستد و برای سرویس جدید یا تحویل لینک از آن‌ها استفاده نمی‌شود. HTTP و HTTPS یک نشانی یکسان حساب می‌شوند. برای دامنهٔ قدیمی می‌توانید چند نشانی ثبت کنید. کانفیگ ss:// بدون این تنظیم به پنل X-UI می‌رسد." }}
    >
      <div className="stack">
        {bases.length ? (
          <Ledger label="آدرس‌های شناسایی لینک اشتراک">
            {bases.map((base) => (
              <Row
                key={base}
                lead={<DotGlyph name="check" size={14} />}
                title={<bdi dir="ltr">{base}</bdi>}
                status={canManage && !connection.archived_at ? <button type="button" className="btn ghost sm" disabled={action.busy} onClick={() => void save(bases.filter((item) => item !== base))}>حذف نشانی</button> : null}
              />
            ))}
          </Ledger>
        ) : (
          <EmptyLine glyph="dot">هنوز نشانی‌ای ثبت نشده است؛ تا ثبت نشانی، لینک اشتراک این پنل در «افزودن سرویس قبلی» شناخته نمی‌شود.</EmptyLine>
        )}
        {canManage && !connection.archived_at && bases.length < 10 ? (
          <form className="row" onSubmit={(event) => { event.preventDefault(); if (draft.trim() && !problem) void save([...bases, draft.trim()]); }}>
            <input dir="ltr" inputMode="url" autoComplete="off" placeholder={example} value={draft} maxLength={2048} onChange={(e) => setDraft(e.target.value)} aria-label="نشانی پایهٔ اشتراک" />
            <button type="submit" className="btn sm" disabled={action.busy || !draft.trim() || Boolean(problem)}>افزودن نشانی</button>
          </form>
        ) : null}
        {problem ? <Notice tone="warn">{problem}</Notice> : null}
        {action.error ? <Notice>{action.error}</Notice> : null}
      </div>
    </Region>
  );
}

interface Group { id: string; provider_connection_id: string; external_id: string; name: string; enabled: boolean; verified_at: string | null }
interface Profile { id: string; label: string; enabled: boolean; provider_connection_id: string; provider_group_id: string | null; display_order: number }

function host(endpoint: string): string {
  try {
    return new URL(endpoint).host;
  } catch {
    return "—";
  }
}

type ConnectionAction = "endpoint" | "primary" | "copy" | "remove" | "restore";

// Issue #83: what this connection's panel was last observed to support. The version is metadata;
// each read is judged by its own validated response. Writes are sent normally; only a capability
// with a real recorded failure on this panel is held, and only its own plans stop selling.
function CompatibilityPanel({ connection, view, canManage, onChecked }: { connection: Connection; view: Compatibility | undefined; canManage: boolean; onChecked: () => void }) {
  const action = useAction();
  const type = connection.provider_type ?? "pasarguard";
  const [clearing, setClearing] = useState<string | null>(null);
  const headline = compatibilityHeadline(view);
  const restricted = (view?.writes ?? []).filter((item) => item.status === "restricted");
  const check = async () => {
    const result = await action.run("POST", `/api/admin/providers/connections/${connection.id}/compatibility/check`, {});
    if (result.ok) onChecked();
  };
  const clear = async (capability: string) => {
    const result = await action.run("POST", `/api/admin/providers/connections/${connection.id}/compatibility/${capability}/clear`, {});
    if (result.ok) { setClearing(null); onChecked(); }
  };
  return (
    <Region
      title="بررسی سازگاری API"
      help={{ title: "بررسی سازگاری API", text: type === "xui" ? "فقط چند درخواست خواندنی (ورود، تنظیمات لینک اشتراک، فهرست اینباندها، یک اینباند و در صورت وجود یک کاربر ساخته‌شده توسط همین ربات) فرستاده می‌شود؛ هیچ کاربری ساخته یا تغییر داده نمی‌شود و تنظیمات پنل هم تغییر نمی‌کند." : "فقط چند درخواست خواندنی (نسخه، صفحهٔ اول گروه‌ها، یک گروه از همان فهرست و در صورت وجود یک حساب ساخته‌شده توسط همین ربات) فرستاده می‌شود؛ هیچ کاربری ساخته یا تغییر داده نمی‌شود و فهرست ذخیره‌شدهٔ گروه‌ها هم تغییر نمی‌کند. بررسی خودکار جداگانه برای هر اتصال، با فاصله و پس از تغییر نسخه یا کلید زودتر انجام می‌شود." }}
      aside={
        canManage && connection.enabled ? (
          <button type="button" className="btn ghost sm" onClick={() => void check()} disabled={action.busy} aria-busy={action.busy || undefined}>
            {action.busy ? "در حال بررسی…" : "بررسی سازگاری API"}
          </button>
        ) : null
      }
    >
      <div className="stack">
        <div className="idband-pills">
          <Pill tone={headline.tone}>{headline.text}</Pill>
          {view?.observed_version ? <Pill>نسخهٔ گزارش‌شده <bdi dir="ltr">{view.observed_version}</bdi></Pill> : null}
          {view?.stale ? <Pill tone="warn">قدیمی</Pill> : null}
          <span className="muted" style={{ fontSize: 12.5 }}>آخرین تلاش: {dateTime(view?.checked_at)} · آخرین بررسی بدون خطا: {dateTime(view?.completed_at)}</span>
        </div>
        {view?.version_changed_at ? (
          <Notice tone="warn">نسخهٔ پنل از <bdi dir="ltr">{view.previous_version ?? "—"}</bdi> به <bdi dir="ltr">{view.observed_version ?? "—"}</bdi> تغییر کرد ({dateTime(view.version_changed_at)}). این فقط اطلاع است و خرید و تمدید را متوقف نمی‌کند؛ نتایج قبل از این زمان قدیمی حساب می‌شوند.</Notice>
        ) : null}
        {restricted.length ? (
          <Notice tone="warn">فقط عملیات زیر روی همین پنل پس از خطای واقعی متوقف است؛ درخواست تکراری فرستاده نمی‌شود. سفارش‌های پرداخت‌شده در صف می‌مانند و پول دوباره کسر نمی‌شود؛ سایر عملیات، پلن‌ها و پنل‌ها عادی کار می‌کنند.</Notice>
        ) : null}
        {action.error ? <Notice>{action.error}</Notice> : null}
        <div className="compat-cols">
          <div>
            <h3>خواندن</h3>
            <Ledger label="توانایی‌های خواندن">
              {(view?.reads ?? []).map((item) => (
                <Row
                  key={item.capability}
                  lead={<DotGlyph name={item.status === "compatible" ? "check" : item.status === "not_tested" ? "wait" : "alert"} size={14} />}
                  title={capabilityLabel(item.capability, type)}
                  sub={[compatDetail(item.error_code), item.checked_at ? `تلاش: ${dateTime(item.checked_at)}` : "", item.last_success_at ? `موفق: ${dateTime(item.last_success_at)}` : ""].filter(Boolean).join(" · ")}
                  status={<Pill tone={readStatus(item.status).tone}>{readStatus(item.status).text}</Pill>}
                />
              ))}
            </Ledger>
          </div>
          <div>
            <h3>نوشتن</h3>
            <Ledger label="توانایی‌های نوشتن">
              {(view?.writes ?? []).map((item) => (
                <Row
                  key={item.capability}
                  tone={item.status === "restricted" ? "attention" : undefined}
                  lead={<DotGlyph name={item.status === "restricted" ? "alert" : "check"} size={14} />}
                  title={capabilityLabel(item.capability, type)}
                  sub={
                    <>
                      {[item.status === "restricted" ? compatDetail(item.error_code) : "", item.restricted_at ? `از: ${dateTime(item.restricted_at)}` : "", item.last_success_at ? `موفق: ${dateTime(item.last_success_at)}` : ""].filter(Boolean).join(" · ")}
                      {item.status === "restricted" && item.restricted_plans.length ? <><br />پلن مشکل‌دار: {item.restricted_plans.join("، ")} (سایر پلن‌های همان گروه فروخته می‌شوند)</> : null}
                      {item.blocked_plans.length ? <><br />فروش این پلن‌ها روی این پنل متوقف است: {item.blocked_plans.join("، ")}</> : null}
                    </>
                  }
                  status={<Pill tone={writeStatus(item.status).tone}>{writeStatus(item.status).text}</Pill>}
                  trail={canManage && item.status === "restricted" ? <button type="button" className="btn ghost sm" onClick={() => setClearing(item.capability)}>رفع محدودیت</button> : null}
                />
              ))}
            </Ledger>
          </div>
        </div>
        <p className="muted" style={{ margin: 0, fontSize: 12.5 }}>نسخهٔ پنل هیچ عملیاتی را متوقف نمی‌کند. هر عملیات نوشتنی با محافظ‌های همیشگی (شناسهٔ ثابت، قفل، جلوگیری از تکرار و بررسی نتیجه با خواندن دوباره) انجام می‌شود و فقط خطای واقعی همان عملیات روی همین پنل آن را موقتاً متوقف می‌کند.</p>
      </div>
      {clearing ? (
        <ConfirmDialog
          title={`رفع محدودیت «${capabilityLabel(clearing)}»`}
          summary="اکنون درخواستی به پنل فرستاده نمی‌شود؛ عملیات بعدی یک بار عادی تلاش می‌شود. اگر پنل دوباره رد کند چیزی ساخته یا تغییر داده نمی‌شود و همین عملیات دوباره متوقف می‌شود."
          confirmLabel="رفع محدودیت"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void clear(clearing)}
          onCancel={() => { setClearing(null); action.clear(); }}
        />
      ) : null}
    </Region>
  );
}

function GroupsBlock({ connection, groups, compat, canManage, onRefreshed, onConnectionChanged, onEdit, onAction }: { connection: Connection; groups: Group[]; compat: Compatibility | undefined; canManage: boolean; onRefreshed: () => void; onConnectionChanged: () => void; onEdit: () => void; onAction: (action: ConnectionAction) => void }) {
  const action = useAction();
  const snapshot = groupsSnapshot(compat);
  const removed = compat?.removed_groups ?? [];
  const removedIds = new Set(removed.map((group) => group.id));
  const active = groups.filter((group) => !removedIds.has(group.id));
  // Before the first recorded sync (older data), fall back to the newest stored verification.
  const latest = snapshot.refreshedAt ?? active.map((group) => group.verified_at).filter(Boolean).sort().at(-1) ?? null;
  const syncError = compat?.sync.error_code ?? null;
  const refresh = async () => {
    await action.run("POST", `/api/admin/providers/connections/${connection.id}/groups/refresh`, {});
    // A failed sync is recorded with its own time and error; reload either way so the stored state is labeled.
    onRefreshed();
  };
  const state = connectionState(connection.state);
  const xui = isXui(connection);
  const unit = xui ? "اینباند" : "گروه";
  return (
    <section className="stack" role="tabpanel" aria-label={connection.name}>
      <div className="bank-head">
        <h2>{connection.name} <code dir="ltr">{host(connection.endpoint)}</code></h2>
        <div className="idband-pills">
          <Pill tone={state.tone}>{state.text}</Pill>
          <Pill>{PROVIDER_NAMES[connection.provider_type ?? "pasarguard"]}</Pill>
          {connection.slot && !xui ? <Pill tone={connection.slot_configured ? "neutral" : "warn"}>اسلات کلید <bdi dir="ltr">{connection.slot}</bdi>{connection.slot_configured ? "" : " (تنظیم‌نشده روی سرور)"}</Pill> : null}
        </div>
        {canManage ? (
          <div className="form-actions">
            {connection.archived_at ? (
              <button type="button" className="btn ghost sm" onClick={() => onAction("restore")}>بازیابی</button>
            ) : (
              <>
                {connection.enabled && !connection.new_services ? <button type="button" className="btn sm" onClick={() => onAction("primary")}>انتخاب برای سرویس‌های جدید</button> : null}
                <button type="button" className="btn ghost sm" onClick={onEdit}>ویرایش اتصال</button>
                {connection.enabled ? <button type="button" className="btn ghost sm" onClick={() => onAction("endpoint")}>تغییر آدرس پنل</button> : null}
                {connection.enabled && !xui ? <button type="button" className="btn ghost sm" onClick={() => onAction("copy")}>کپی پلن‌ها به این پنل</button> : null}
                <button type="button" className="btn sm risk" onClick={() => onAction("remove")}>حذف</button>
              </>
            )}
          </div>
        ) : null}
      </div>
      <Facts
        columns={4}
        items={[
          ["سرویس مشتری روی این پنل", <Fig key="s">{connection.services ?? 0}</Fig>],
          [xui ? "اینباند Shadowsocks در پنل" : "گروه در پنل", compat?.sync.count != null && !syncError ? <Fig key="g">{compat.sync.count}</Fig> : "—"],
          ["آخرین همگام‌سازی موفق", dateTime(latest)],
          ["آخرین بررسی API", dateTime(compat?.checked_at)],
        ]}
      />
      {connection.state === "legacy" ? <Notice tone="warn">این پنل دیگر سرویس جدید نمی‌گیرد و سرویس‌هایش تمدید نمی‌شوند؛ لینک، مصرف و مدیریت مجاز سرویس‌های فعلی‌اش از ربات ادامه دارد.</Notice> : null}
      {connection.slot_origin_mismatch ? (
        <Notice tone="warn">آدرس پنل در تنظیمات سرور با این اتصال یکی نیست؛ تا «تغییر آدرس پنل» انجام نشود مدیریت سرویس‌ها از ربات خطا می‌دهد (VPN مشتریان قطع نمی‌شود).</Notice>
      ) : null}
      {xui && !connection.slot_configured ? <Notice tone="warn">اطلاعات ورود این پنل روی سرور تنظیم نشده است؛ با فرمان <code dir="ltr">config set-xui</code> در مدیر سرور نشانی کامل پنل، نام کاربری و رمز را وارد کنید.</Notice> : null}
      {connection.enabled && !connection.archived_at ? <CompatibilityPanel connection={connection} view={compat} canManage={canManage} onChecked={onRefreshed} /> : null}
      {xui && connection.enabled && !connection.archived_at ? <InboundsPanel connection={connection} /> : null}
      {!connection.archived_at ? <SubscriptionBases connection={connection} canManage={canManage} onSaved={onConnectionChanged} /> : null}
      <Region
        title={xui ? "همگام‌سازی اینباندها" : "همگام‌سازی گروه‌ها"}
        help={{ title: "همگام‌سازی گروه‌ها", text: "همهٔ صفحه‌های فهرست گروه‌ها از پنل گرفته، اعتبارسنجی و فقط در صورت کامل بودن یک‌جا ذخیره می‌شود. اگر ناموفق باشد گروه‌های ذخیره‌شده دست‌نخورده می‌مانند. گروهی که در همگام‌سازی کامل دیگر نیست از فهرست و انتخابگرها حذف و فقط پلن‌های همان گروه از فروش خارج می‌شوند؛ سابقه، سرویس‌ها و سفارش‌ها حفظ می‌شوند. نسخهٔ پنل فقط ثبت می‌شود." }}
        aside={
          canManage && connection.enabled ? (
            <button type="button" className="btn ghost sm" onClick={() => void refresh()} disabled={action.busy} aria-busy={action.busy || undefined}>
              {action.busy ? "در حال همگام‌سازی…" : xui ? "همگام‌سازی اینباندها" : "همگام‌سازی گروه‌ها"}
            </button>
          ) : null
        }
      >
        <div className="stack">
          <div className="idband-pills">
            <span className="muted" style={{ fontSize: 12.5 }}>آخرین همگام‌سازی کامل و موفق: {dateTime(latest)}</span>
            {isStale(latest) ? <Pill tone="warn">قدیمی</Pill> : null}
            {snapshot.attemptAt ? <span className="muted" style={{ fontSize: 12.5 }}>آخرین تلاش: {dateTime(snapshot.attemptAt)}</span> : null}
            {syncError ? <Pill tone="bad">ناموفق</Pill> : null}
          </div>
          {syncError ? <Notice>{compatDetail(syncError) ?? "همگام‌سازی ناموفق بود."} {unit}‌های ذخیره‌شده تغییری نکرد.</Notice> : null}
          {action.error ? <Notice>{action.error} داده‌های ذخیره‌شده تغییری نکرد.</Notice> : null}
          {snapshot.note && active.length ? <Notice tone="warn">{snapshot.note}</Notice> : null}
          {!connection.enabled ? <EmptyLine glyph="dot">اتصال غیرفعال است؛ برای دریافت {unit}‌ها و ساخت سرویس ابتدا آن را فعال کنید.</EmptyLine> : null}
          {active.length ? (
            <Ledger label={`${unit}‌های ${connection.name}`}>
              {active.map((group) => (
                <Row
                  key={group.id}
                  lead={<Icon name="providers" size={18} />}
                  title={group.name}
                  sub={<bdi dir="ltr">#{group.external_id}</bdi>}
                  status={<Pill tone={group.enabled ? (snapshot.confirmed ? "good" : "neutral") : "warn"}>{group.enabled ? (snapshot.confirmed ? (xui ? "قابل فروش" : "فعال") : "فعال (ذخیره‌شده، تأییدنشده)") : xui ? "غیرقابل فروش" : "غیرفعال در پنل"}</Pill>}
                />
              ))}
            </Ledger>
          ) : (
            <EmptyLine glyph="dot">{xui ? (snapshot.confirmed ? "پنل اینباند Shadowsocks ندارد." : "هنوز اینباندی دریافت نشده است. «همگام‌سازی اینباندها» را بزنید.") : snapshot.confirmed ? "پنل هیچ گروهی برای این کلید برنگرداند." : "هنوز گروهی دریافت نشده است. «همگام‌سازی گروه‌ها» را بزنید."}</EmptyLine>
          )}
        </div>
      </Region>
      {removed.length ? (
        <Region title="حذف‌شده از پنل" aside={<Pill tone="warn"><bdi dir="ltr">{removed.length}</bdi> گروه</Pill>}>
          <Ledger label="گروه‌های حذف‌شده از پنل">
            {removed.map((group) => (
              <Row
                key={group.id}
                tone="quiet"
                lead={<DotGlyph name="alert" size={14} className="accent" />}
                title={<>{group.name} <bdi dir="ltr" className="muted">#{group.external_id}</bdi></>}
                sub={<>از {dateTime(group.removed_at)} · {group.plans.length ? `دیگر قابل فروش نیست چون این گروه در پنل حذف شده: ${group.plans.join("، ")}` : "پلن فعالی به این گروه وصل نیست."}</>}
              />
            ))}
          </Ledger>
        </Region>
      ) : null}
    </section>
  );
}

function ConnectionEditor({ initial, others, slots, onSaved, onCancel }: { initial?: Connection; others: Connection[]; slots: SecretSlot[]; onSaved: () => void; onCancel: () => void }) {
  const action = useAction();
  const startType: ProviderType = initial?.provider_type ?? "pasarguard";
  const ofType = (type: ProviderType) => slots.filter((slot) => (slot.provider_type ?? "pasarguard") === type);
  const free = ofType(startType).find((slot) => slot.configured && !slot.connection_id) ?? ofType(startType)[0];
  const [form, setForm] = useState<ConnectionForm>({
    type: startType,
    name: initial?.name ?? PROVIDER_NAMES[startType],
    endpoint: initial?.endpoint ?? free?.origin ?? "",
    enabled: initial?.enabled ?? true,
    slot: initial?.slot ?? free?.slot ?? 1,
  });
  const [confirming, setConfirming] = useState(false);
  useDirtyGuard(form);
  const type = form.type ?? "pasarguard";
  const xui = type === "xui";
  const typeSlots = ofType(type);
  const problem = connectionProblem(form);
  // Issue #78: one enabled connection per server secret slot (one slot per panel).
  const blocking = form.enabled ? others.find((item) => item.enabled && (item.provider_type ?? "pasarguard") === type && (item.slot ?? 1) === form.slot) : undefined;
  const chosen = typeSlots.find((slot) => slot.slot === form.slot);
  const changesTarget = Boolean(initial) && (initial?.endpoint !== form.endpoint.trim() || initial?.enabled !== form.enabled);
  const command = xui ? "config set-xui" : `config set-pasarguard --slot ${chosen?.slot ?? form.slot ?? 1}`;
  // The server tool's commands are shown without its own name (spec §1.6).
  const submit = async () => {
    if (problem || blocking) return;
    const result = await action.run("POST", initial ? `/api/admin/providers/connections/${initial.id}/details` : "/api/admin/providers/connections", connectionPayload(form));
    if (result.ok) onSaved();
  };
  const chooseType = (next: ProviderType) => {
    const slot = ofType(next).find((item) => item.configured && !item.connection_id) ?? ofType(next)[0];
    setForm({ ...form, type: next, name: PROVIDER_NAMES[next], slot: slot?.slot ?? 1, endpoint: slot?.origin ?? "" });
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); if (!problem && !blocking) setConfirming(true); }}>
      <h2>{initial ? `ویرایش اتصال «${initial.name}»` : "اتصال پنل جدید"}</h2>
      <p className="muted">
        {xui
          ? "نام کاربری و رمز پنل X-UI در این صفحه وارد نمی‌شود و به مرورگر نمی‌رسد؛ با فرمان "
          : "کلید API در این صفحه وارد نمی‌شود و به مرورگر نمی‌رسد. هر پنل یک اسلات کلید روی سرور دارد که با فرمان "}
        <code dir="ltr">{command}</code>
        {xui
          ? " در مدیر سرور ذخیره می‌شود. نشانی پنل باید دقیقاً همان نشانی کامل (همراه مسیر پنل) ثبت‌شده در سرور باشد. یک پنل پاسارگارد و یک پنل X-UI هم‌زمان و مستقل سرویس می‌فروشند."
          : " در مدیر سرور تنظیم می‌شود و این اتصال فقط مرجع امن همان اسلات را نگه می‌دارد. نشانی پنل باید دقیقاً همان نشانی ثبت‌شده در سرور باشد. پنل تازه تا «انتخاب برای سرویس‌های جدید» فقط آماده می‌شود و سرویس جدیدی نمی‌سازد."}
      </p>
      <div className="field-grid">
        <Field label="نوع پنل">
          <select value={type} disabled={Boolean(initial)} onChange={(e) => chooseType(e.target.value as ProviderType)}>
            <option value="pasarguard">{PROVIDER_NAMES.pasarguard}</option>
            <option value="xui">{PROVIDER_NAMES.xui}</option>
          </select>
        </Field>
        {xui ? null : (
          <Field label="اسلات کلید روی سرور">
            <select value={form.slot} disabled={Boolean(initial)} onChange={(e) => {
              const slot = typeSlots.find((item) => item.slot === Number(e.target.value));
              setForm({ ...form, slot: Number(e.target.value), endpoint: slot?.origin ?? form.endpoint });
            }}>
              {typeSlots.map((slot) => (
                <option key={slot.slot} value={slot.slot}>
                  اسلات {slot.slot.toLocaleString("fa-IR-u-nu-latn")} — {slot.configured ? (slot.origin ?? "") : "تنظیم‌نشده"}{slot.connection_id && slot.connection_id !== initial?.id ? " (در حال استفاده)" : ""}
                </option>
              ))}
            </select>
          </Field>
        )}
        <Field label="نام اتصال"><input value={form.name} maxLength={200} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
        <Field label="نشانی پنل (HTTPS)" help={{ title: "نشانی پنل", text: xui ? "نشانی کامل پنل X-UI همراه مسیر پنل، مثلاً https://panel.example.com:2053/abc — بدون نام کاربری، رمز یا پارامتر." : "نشانی کامل پنل پاسارگارد، مثلاً https://panel.example.com:8443 — بدون نام کاربری، رمز یا پارامتر." }}>
          <input dir="ltr" inputMode="url" autoComplete="off" placeholder={xui ? "https://panel.example.com:2053/abc" : "https://panel.example.com:8443"} value={form.endpoint} maxLength={2048} onChange={(e) => setForm({ ...form, endpoint: e.target.value })} />
        </Field>
      </div>
      <label className="check"><input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} /> فعال</label>
      {form.endpoint && problem ? <Notice tone="warn">{problem}</Notice> : null}
      {blocking ? <Notice tone="warn">{xui ? `پنل X-UI دیگری («${blocking.name}») فعال است؛ فعلاً یک پنل X-UI برای فروش کافی است.` : `اسلات این کلید را اتصال فعال «${blocking.name}» استفاده می‌کند؛ برای پنل دیگر اسلات دیگری روی سرور تنظیم و انتخاب کنید.`}</Notice> : null}
      {chosen && !chosen.configured ? <Notice tone="warn">{xui ? "اطلاعات ورود X-UI" : "این اسلات"} روی سرور تنظیم نشده است؛ پیش از استفاده با فرمان <code dir="ltr">{command}</code> در مدیر سرور آن را تنظیم کنید.</Notice> : null}
      {initial ? <p className="muted">نشانی اتصالی که سرویس یا {xui ? "اینباند" : "گروه"} دارد از اینجا تغییر نمی‌کند؛ از «تغییر آدرس پنل» استفاده کنید.</p> : null}
      <div className="row">
        <button type="submit" className="btn sm" disabled={action.busy || Boolean(problem) || Boolean(blocking)}>ذخیره</button>
        <button type="button" className="btn ghost sm" onClick={onCancel}>انصراف</button>
      </div>
      {confirming ? (
        <ConfirmDialog
          title={initial ? "ذخیرهٔ تغییرات اتصال" : `ثبت اتصال ${PROVIDER_NAMES[type]}`}
          summary={
            initial && changesTarget
              ? `اتصال «${form.name.trim()}» ${form.enabled ? "به" : "غیرفعال می‌شود؛ نشانی"} ${form.endpoint.trim()} ${form.enabled ? "اشاره می‌کند" : "حفظ می‌شود"}. ساخت، تمدید و همگام‌سازی سرویس‌ها از این پس با همین تنظیم انجام می‌شود؛ پس از ذخیره، ${xui ? "اینباندها" : "گروه‌ها"} را دوباره بررسی کنید.`
              : `اتصال «${form.name.trim()}» به ${form.endpoint.trim()} ${initial ? "ذخیره" : "ثبت"} می‌شود. ساخت و تغییر کاربران پنل تا بررسی موفق اتصال و همگام‌سازی ${xui ? "اینباندها" : "گروه‌ها"} انجام نمی‌شود.`
          }
          confirmLabel="ذخیره"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirming(false); action.clear(); }}
        />
      ) : null}
    </form>
  );
}

function SetupPath({ connections, groups, profiles, canManage, onConnect }: { connections: Connection[]; groups: Group[]; profiles: Profile[]; canManage: boolean; onConnect: () => void }) {
  const steps = setupSteps({ connections, groups, profiles });
  if (steps.every((step) => step.done)) return null;
  const text = {
    connection: "اتصال فعال به پنل پاسارگارد یا X-UI",
    groups: "بررسی اتصال و دریافت گروه‌ها یا اینباندها از پنل",
    profile: "پروفایل فعال ساخت سرویس با یک گروه یا اینباند",
  } as const;
  return (
    <section className="card stack" aria-labelledby="setup-path">
      <h2 id="setup-path">مسیر راه‌اندازی سرویس‌دهنده</h2>
      <ol className="list-plain">
        {steps.map((step, index) => (
          <li key={step.key} className="row">
            <Badge tone={step.done ? "good" : "warn"}>{step.done ? "انجام شده" : "لازم"}</Badge>
            <span>{(index + 1).toLocaleString("fa-IR-u-nu-latn")}. {text[step.key]}</span>
          </li>
        ))}
        <li className="row">
          <Badge>بعد</Badge>
          <span>4. انتخاب پروفایل در <Link href="/catalog">نسخهٔ پلن</Link> یا <Link href="/test-offers">پلن تست</Link></span>
        </li>
      </ol>
      {!steps[0].done && canManage ? <div className="row"><button type="button" className="btn sm" onClick={onConnect}>افزودن اتصال</button></div> : null}
    </section>
  );
}


function ProfileForm({ initial, connections, groups, onSaved, onCancel }: { initial?: Profile; connections: Connection[]; groups: Group[]; onSaved: () => void; onCancel: () => void }) {
  const action = useAction();
  const [form, setForm] = useState({
    label: initial?.label ?? "",
    connection: initial?.provider_connection_id ?? connections[0]?.id ?? "",
    group: initial?.provider_group_id ?? "",
    enabled: initial?.enabled ?? true,
    order: String(initial?.display_order ?? 0),
  });
  const [confirming, setConfirming] = useState(false);
  useDirtyGuard(form);
  // Removed (Issue #83: disabled by the sync) and panel-disabled groups are never offered.
  const available = groups.filter((group) => group.provider_connection_id === form.connection && group.enabled);
  const order = nonNegativeInt(form.order, 1_000_000);
  const chosen = groups.find((group) => group.id === form.group);
  const submit = async () => {
    if (order === null || !form.label.trim() || !form.group) return;
    const body = { label: form.label.trim(), enabled: form.enabled, provider_connection_id: form.connection, provider_group_id: form.group, display_order: order };
    const result = await action.run(initial ? "PUT" : "POST", initial ? `/api/admin/provisioning-profiles/${initial.id}` : "/api/admin/provisioning-profiles", body);
    if (result.ok) onSaved();
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); setConfirming(true); }}>
      <h2>{initial ? "ویرایش پروفایل" : "پروفایل جدید"}</h2>
      <Field label="نام پروفایل" help={{ title: "پروفایل ساخت سرویس", text: "پروفایل مشخص می‌کند سرویس‌های جدید روی کدام اتصال و گروه سرویس‌دهنده ساخته شوند." }}>
        <input value={form.label} maxLength={200} onChange={(e) => setForm({ ...form, label: e.target.value })} />
      </Field>
      <Field label="اتصال سرویس‌دهنده">
        <select value={form.connection} onChange={(e) => setForm({ ...form, connection: e.target.value, group: "" })}>
          {connections.map((connection) => <option key={connection.id} value={connection.id}>{connection.name}</option>)}
        </select>
      </Field>
      <Field label="گروه یا اینباند" help={{ title: "گروه یا اینباند", text: "گروه پاسارگارد یا اینباند X-UI فقط از فهرست دریافت‌شده از پنل انتخاب می‌شود و دستی نوشته نمی‌شود. موارد غیرفعال یا غیرقابل فروش قابل انتخاب نیستند." }}>
        <select value={form.group} onChange={(e) => setForm({ ...form, group: e.target.value })}>
          <option value="">انتخاب کنید…</option>
          {available.map((group) => <option key={group.id} value={group.id}>{group.name}{isStale(group.verified_at) ? " (تأیید قدیمی)" : ""}</option>)}
        </select>
      </Field>
      <label className="check"><input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} /> فعال برای ساخت سرویس جدید</label>
      <Field label="ترتیب نمایش"><input dir="ltr" inputMode="numeric" value={form.order} onChange={(e) => setForm({ ...form, order: e.target.value })} /></Field>
      <div className="row">
        <button type="submit" className="btn sm" disabled={action.busy || !form.label.trim() || !form.group || order === null}>ذخیره</button>
        <button type="button" className="btn ghost sm" onClick={onCancel}>انصراف</button>
      </div>
      {confirming ? (
        <ConfirmDialog
          title="ثبت پروفایل"
          summary={`ساخت سرویس‌های جدید با پروفایل «${form.label.trim()}» روی گروه «${chosen?.name ?? ""}» انجام می‌شود. سرویس‌های فعلی کاربران تغییر نمی‌کنند.`}
          confirmLabel="ثبت"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirming(false); action.clear(); }}
        />
      ) : null}
    </form>
  );
}

export default function Providers() {
  const { api, profile } = useAdmin();
  const [showArchived, setShowArchived] = useState(false);
  const connections = useLoad<Connection[]>(`/api/admin/providers/connections${showArchived ? "?include_archived=true" : ""}`);
  const slots = useLoad<SecretSlot[]>("/api/admin/providers/secret-slots");
  const [acting, setActing] = useState<{ connection: Connection; action: ConnectionAction } | null>(null);
  const profiles = useLoad<Profile[]>("/api/admin/provisioning-profiles");
  const compatibility = useLoad<Compatibility[]>("/api/admin/providers/compatibility");
  const [groups, setGroups] = useState<Group[]>([]);
  const [editing, setEditing] = useState<Profile | "new" | null>(null);
  const [connectionEditing, setConnectionEditing] = useState<Connection | "new" | null>(null);
  const canManage = profile.permissions.includes("providers.manage");
  const [selected, setSelected] = useState<string | null>(null);
  const current = connections.data?.find((item) => item.id === selected) ?? connections.data?.find((item) => item.state === "primary") ?? connections.data?.[0];
  const removedGroups = new Set((compatibility.data ?? []).flatMap((item) => item.removed_groups.map((group) => group.id)));

  const loadGroups = useCallback(async (items: Connection[]) => {
    const lists = await Promise.all(items.map((item) => api<Group[]>(`/api/admin/providers/connections/${item.id}/groups?limit=200`)));
    setGroups(lists.flatMap((result) => (result.ok ? result.data : [])));
  }, [api]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- groups depend on the loaded connections
    if (connections.data) void loadGroups(connections.data);
  }, [connections.data, loadGroups]);

  return (
    <>
      <Masthead
        title="سرویس‌دهنده‌ها (پاسارگارد و X-UI)"
        lede="پنل‌های پاسارگارد و X-UI، سازگاری API، گروه‌ها و اینباندهای هر پنل، پروفایل‌های ساخت سرویس و عملیات روی پنل. کلید، نام کاربری و رمز پنل هرگز در این صفحه وارد یا نمایش داده نمی‌شوند."
        actions={canManage && connectionEditing === null && connections.data?.length ? (
          <>
            <label className="check"><input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} /> نمایش اتصال‌های بایگانی</label>
            <button type="button" className="btn" onClick={() => setConnectionEditing("new")}><Icon name="plus" size={18} />افزودن اتصال دیگر (پنل جدید)</button>
          </>
        ) : null}
      />
      <LoadGate status={connections.status === "ready" && !connections.data ? "loading" : connections.status} onRetry={connections.reload}>
        <div className="stack">
          {connections.data && profiles.data ? (
            <SetupPath connections={connections.data} groups={groups} profiles={profiles.data} canManage={canManage} onConnect={() => setConnectionEditing("new")} />
          ) : null}
          {connections.data?.length === 0 && !canManage ? <Notice tone="warn">اتصال سرویس‌دهنده‌ای تنظیم نشده است. ادمین دارای دسترسی «مدیریت سرویس‌دهنده» آن را اضافه می‌کند.</Notice> : null}
          {connectionEditing ? (
            <Panel onClose={() => setConnectionEditing(null)}>
              <ConnectionEditor
                key={connectionEditing === "new" ? "new" : connectionEditing.id}
                initial={connectionEditing === "new" ? undefined : connectionEditing}
                others={(connections.data ?? []).filter((item) => connectionEditing === "new" || item.id !== connectionEditing.id)}
                slots={slots.data ?? []}
                onSaved={() => { setConnectionEditing(null); connections.reload(); }}
                onCancel={() => setConnectionEditing(null)}
              />
            </Panel>
          ) : null}
          {acting?.action === "endpoint" ? (
            <EndpointDialog connection={acting.connection} slots={slots.data ?? []} onDone={() => { setActing(null); connections.reload(); }} onCancel={() => setActing(null)} />
          ) : null}
          {acting?.action === "primary" ? (
            <PrimaryDialog connection={acting.connection} onDone={() => { setActing(null); connections.reload(); }} onCancel={() => setActing(null)} />
          ) : null}
          {acting?.action === "copy" && profiles.data ? (
            <PlanCopyDialog connection={acting.connection} profiles={profiles.data} onCancel={() => setActing(null)} />
          ) : null}
          {acting?.action === "remove" ? (
            <RemoveDialog
              title={`حذف اتصال «${acting.connection.name}»`}
              subject="حذف هیچ تغییری روی پنل یا کاربران آن نمی‌دهد و کلید روی سرور می‌ماند. اتصال بدون سابقه حذف و اتصال دارای سرویس بایگانی می‌شود."
              planPath={`/api/admin/providers/connections/${acting.connection.id}/removal`}
              removePath={`/api/admin/providers/connections/${acting.connection.id}/remove`}
              confirmText={(plan) => archivePhrase(plan.outcome, plan.counts.manageable_services ?? 0)}
              onDone={() => { setActing(null); connections.reload(); }}
              onCancel={() => setActing(null)}
            />
          ) : null}
          {acting?.action === "restore" ? (
            <RestoreDialog
              title={`بازیابی اتصال «${acting.connection.name}»`}
              summary="اتصال روشن و فقط برای مدیریت سرویس‌های قبلی خودش برمی‌گردد (بدون فروش یا تمدید)."
              path={`/api/admin/providers/connections/${acting.connection.id}/restore`}
              onDone={() => { setActing(null); connections.reload(); }}
              onCancel={() => setActing(null)}
            />
          ) : null}
          {current ? (
            <div className="bankdesk">
              <div className="bank-index" role="tablist" aria-label="پنل‌ها">
                {(connections.data ?? []).map((connection) => (
                  <button key={connection.id} type="button" role="tab" className="bank-tab" aria-selected={connection.id === current.id} onClick={() => setSelected(connection.id)}>
                    <strong><span className={`state-dot${connection.state === "primary" ? "" : " off"}`} aria-hidden="true" />{connection.name}</strong>
                    <small>{PROVIDER_NAMES[connection.provider_type ?? "pasarguard"]} · {connectionState(connection.state).text}</small>
                  </button>
                ))}
              </div>
            <GroupsBlock
              key={current.id}
              connection={current}
              groups={groups.filter((group) => group.provider_connection_id === current.id)}
              compat={compatibility.data?.find((item) => item.connection_id === current.id)}
              canManage={canManage}
              onRefreshed={() => { if (connections.data) void loadGroups(connections.data); compatibility.reload(); }}
              onConnectionChanged={connections.reload}
              onEdit={() => setConnectionEditing(current)}
              onAction={(action) => setActing({ connection: current, action })}
            />
            </div>
          ) : null}
          {canManage ? <CutoverHolds canDecide={profile.permissions.includes("subscriptions.manage")} /> : null}
          <Region title="پروفایل‌های ساخت سرویس" aside={canManage && connections.data?.length ? <button type="button" className="btn sm" onClick={() => setEditing("new")}>پروفایل جدید</button> : null}>
            <LoadGate status={profiles.status === "ready" && !profiles.data ? "loading" : profiles.status} onRetry={profiles.reload}>
              {profiles.data?.length ? (
                <Ledger label="پروفایل‌های ساخت سرویس">
                  {profiles.data.map((item) => {
                    const group = groups.find((entry) => entry.id === item.provider_group_id);
                    const panel = connections.data?.find((entry) => entry.id === item.provider_connection_id);
                    return (
                      <Row
                        key={item.id}
                        lead={<Icon name="services" size={18} />}
                        title={item.label}
                        sub={`${panel ? `${panel.name} · ` : ""}${group ? group.name : "بدون گروه"}`}
                        status={
                          <>
                            {group && removedGroups.has(group.id) ? <Pill tone="warn">گروه در پنل حذف شده</Pill> : null}
                            <Pill tone={item.enabled ? "good" : "warn"}>{item.enabled ? "فعال" : "غیرفعال"}</Pill>
                          </>
                        }
                        trail={canManage ? <button type="button" className="btn ghost sm" onClick={() => setEditing(item)}>ویرایش</button> : null}
                      />
                    );
                  })}
                </Ledger>
              ) : null}
              {profiles.data?.length === 0 ? <EmptyLine glyph="dot">پروفایلی ساخته نشده است.</EmptyLine> : null}
            </LoadGate>
          </Region>
          <ProviderOperations
            id="operations"
            title="عملیات روی پنل"
            help={{ title: "عملیات نامطمئن", text: "هر عملیات روی پنل (ساخت، تمدید، غیرفعال/فعال‌سازی، تعویض لینک) با وضعیتش. نتیجهٔ عملیات «نامطمئن» روی پنل معلوم نیست؛ تا بررسی و تطبیق تکرار نمی‌شود و سرویس در همان وضعیت قبلی می‌ماند. «سابقهٔ رویدادها» مراحل هر عملیات را نشان می‌دهد." }}
          />
          {editing && connections.data ? (
            <Panel onClose={() => setEditing(null)}>
            <ProfileForm
              key={editing === "new" ? "new" : editing.id}
              initial={editing === "new" ? undefined : editing}
              connections={connections.data}
              groups={groups}
              onSaved={() => { setEditing(null); profiles.reload(); }}
              onCancel={() => setEditing(null)}
            />
            </Panel>
          ) : null}
        </div>
      </LoadGate>
    </>
  );
}
