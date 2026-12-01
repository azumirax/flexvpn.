"use client";

import Link from "next/link";

import { Icon, PageHeader, StateCard } from "../../components/ui";
import { useAdmin } from "../../components/session";
import { canAccess, routeFor, type IconKey } from "../../lib/routes";

interface Destination { href: string; title: string; text: string; icon: IconKey }

// Only settings the backend really persists and applies (docs/ADMIN_SETTINGS_REGISTER.md).
const SECTIONS: readonly { title: string; items: readonly Destination[] }[] = [
  {
    title: "ربات و محتوای مشتری",
    items: [
      { href: "/bot-settings", title: "تنظیمات ربات", text: "حالت نگهداری، تمدید خودکار و شروع اعتبار سرویس", icon: "power" },
      { href: "/channels", title: "کانال‌های اجباری", text: "عضویت لازم پیش از استفاده و پیام دعوت", icon: "channel" },
      { href: "/guides", title: "راهنمای اتصال", text: "برنامه‌های Android، iOS، Windows و macOS", icon: "guide" },
      { href: "/content", title: "متن‌ها و بنرهای ربات", text: "خوش‌آمد، داشبورد، خرید، آموزش، قوانین و حریم خصوصی", icon: "palette" },
      { href: "/emoji", title: "ایموجی‌های ربات", text: "ایموجی پرمیوم و جایگزین معمولی", icon: "spark" },
      { href: "/notifications", title: "استودیوی اعلان‌ها", text: "متن پیام‌های خودکار و آستانهٔ هشدارها", icon: "bell" },
      { href: "/support-settings", title: "تنظیمات پشتیبانی", text: "دکمه، پیام و نشانی تماس", icon: "support" },
    ],
  },
  {
    title: "فروش و پرداخت",
    items: [
      { href: "/finance-settings", title: "تنظیمات مالی", text: "مهلت پرداخت، مبلغ اضافهٔ یکتاسازی، پیامک، بازپرداخت و پورسانت", icon: "settings" },
      { href: "/wallet-settings", title: "تنظیمات کیف پول", text: "شارژ مستقیم، پاداش شارژ، انتقال و مکث پیش از پرداخت", icon: "wallet" },
      { href: "/banks", title: "بانک‌ها و کارت‌ها", text: "مقصدهای واریز و چرخش کارت", icon: "bank" },
      { href: "/bank-icons", title: "آیکون بانک‌ها", text: "تصویر تأییدشدهٔ هر بانک", icon: "image" },
    ],
  },
  {
    title: "سامانه",
    items: [{ href: "/backups", title: "پشتیبان‌گیری و بازیابی", text: "زمان‌بندی، نگه‌داری و دانلود پشتیبان", icon: "backup" }],
  },
];

export default function SettingsHub() {
  const { profile } = useAdmin();
  const granted = profile.permissions;
  const sections = SECTIONS.map((section) => ({
    ...section,
    items: section.items.filter((item) => {
      const route = routeFor(item.href);
      return route ? canAccess(route, granted) : false;
    }),
  })).filter((section) => section.items.length);
  return (
    <>
      <PageHeader title="تنظیمات سامانه" help={routeFor("/settings")?.help} subtitle="هر تنظیم فقط در یک جا ویرایش می‌شود؛ قواعد امنیتی و مالی ثابت (تراز دفتر کل، یکتایی پرداخت، احراز هویت تلگرام) تنظیم‌پذیر نیستند." />
      {sections.length === 0 ? <StateCard title="تنظیمی در دسترس نیست" text="هیچ‌کدام از دسترسی‌های تنظیمات برای حساب شما فعال نیست." /> : null}
      {sections.map((section) => (
        <section key={section.title} className="stack">
          <h2 className="section-title">{section.title}</h2>
          <div className="settings-grid">
            {section.items.map((item) => (
              <Link key={item.href} href={item.href} className="action-card">
                <span className="ac-icon"><Icon name={item.icon} /></span>
                <span className="ac-text"><strong>{item.title}</strong><span>{item.text}</span></span>
                <span />
              </Link>
            ))}
          </div>
        </section>
      ))}
    </>
  );
}
