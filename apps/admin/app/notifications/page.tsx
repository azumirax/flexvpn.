"use client";

import Link from "next/link";
import { useMemo, useState } from "react";

import { AlertThresholds } from "../../components/alert-thresholds";
import { ServiceEndSettingsEditor } from "../../components/service-end-settings";
import { Tabs, useCan } from "../../components/finance";
import { linkedValue, useLoad, usePersistedState } from "../../components/hooks";
import { Icon } from "../../components/icons";
import { Badge, LoadGate, Notice, PageHeader } from "../../components/ui";
import { groupRows, templateRows, type TemplateCatalog } from "../../lib/communications";
import { dateTime } from "../../lib/format";
import { foldText } from "../../lib/spotlight";
import { routeFor } from "../../lib/routes";

type Tab = "templates" | "thresholds" | "service_end";

function Catalog() {
  const can = useCan();
  const load = useLoad<TemplateCatalog>("/api/admin/customer-controls/notification-templates");
  const [filter, setFilter] = useState("");
  const rows = useMemo(() => (load.data ? templateRows(load.data) : []), [load.data]);
  const query = foldText(filter);
  const shown = query ? rows.filter((row) => foldText(`${row.info.title} ${row.info.help} ${row.effective}`).includes(query) || row.key.includes(query)) : rows;
  const groups = groupRows(shown);
  const customized = rows.filter((row) => row.customized || !row.enabled).length;
  return (
    <LoadGate status={load.status === "ready" && !load.data ? "loading" : load.status} onRetry={load.reload}>
      {load.data ? (
        <div className="stack">
          <div className="row between">
            <p className="muted">
              {rows.length.toLocaleString("fa-IR-u-nu-latn")} اعلان ثبت‌شده در سامانه · {customized.toLocaleString("fa-IR-u-nu-latn")} مورد تغییر یافته
              {load.data.updated_at ? ` · آخرین ذخیره ${dateTime(load.data.updated_at)}` : " · همه با متن پیش‌فرض"}
            </p>
            <input
              className="input"
              style={{ maxWidth: "18rem" }}
              type="search"
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              placeholder="جست‌وجو در اعلان‌ها"
              aria-label="جست‌وجو در اعلان‌ها"
            />
          </div>
          {!can("notification_settings.manage") ? <Notice tone="warn">دسترسی شما فقط مشاهده است.</Notice> : null}
          {groups.length === 0 ? <p className="muted">اعلانی با این عبارت پیدا نشد.</p> : null}
          {groups.map(({ group, rows: items }) => (
            <section key={group.key} className="stack tight" aria-labelledby={`g-${group.key}`}>
              <h2 id={`g-${group.key}`}>{group.title}</h2>
              <div className="grid-cards">
                {items.map((row) => (
                  <Link key={row.key} href={`/notifications/${row.key}`} className="template-row">
                    <span className="row between">
                      <strong>{row.info.title}</strong>
                      <span className="row" style={{ gap: "0.25rem" }}>
                        {row.entry.mandatory ? <Badge tone="warn">اجباری</Badge> : null}
                        {!row.enabled ? <Badge tone="bad">خاموش</Badge> : null}
                        {row.customized ? <Badge tone="good">متن سفارشی</Badge> : <Badge>پیش‌فرض</Badge>}
                      </span>
                    </span>
                    <span className="excerpt" dir="auto">{row.effective}</span>
                  </Link>
                ))}
              </div>
            </section>
          ))}
        </div>
      ) : null}
    </LoadGate>
  );
}

export default function NotificationStudio() {
  const [state, setState] = usePersistedState<{ tab: Tab }>("notifications-tab", { tab: "templates" }, linkedValue("tab", ["templates", "thresholds", "service_end"] as const));
  const help = routeFor("/notifications")?.help;
  return (
    <>
      <PageHeader
        title="استودیوی اعلان‌ها"
        help={help}
        subtitle="متن پیام‌های خودکار ربات، زمان هشدارهای مصرف و انقضا، و یادآوری و حذف سرویس‌های پایان‌یافته. فهرست اعلان‌ها مستقیماً از سرور خوانده می‌شود."
        actions={<span className="muted"><Icon name="bell" size={16} /> فقط اعلان‌های واقعی سامانه</span>}
      />
      <Tabs tabs={[["templates", "متن اعلان‌ها"], ["thresholds", "آستانهٔ هشدارها"], ["service_end", "پایان سرویس"]] as const} value={state.tab} onChange={(tab) => setState({ tab })} />
      {state.tab === "templates" ? <Catalog /> : state.tab === "thresholds" ? <AlertThresholds /> : <ServiceEndSettingsEditor />}
    </>
  );
}
