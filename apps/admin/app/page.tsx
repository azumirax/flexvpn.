"use client";

import { useAdmin } from "../components/session";

export default function Dashboard() {
  const { profile } = useAdmin();
  return (
    <>
      <h1>خوش آمدید</h1>
      <section className="card">
        <p>
          ورود شما از طریق تلگرام تأیید شد و پنل مدیریت آمادهٔ استفاده است.
          {profile.permissions.length === 0
            ? " هنوز دسترسی عملیاتی به این حساب داده نشده است؛ از مالک سامانه بخواهید نقش مناسب را تعیین کند."
            : " بخش‌های در دسترس شما در منوی کناری نمایش داده می‌شود."}
        </p>
      </section>
    </>
  );
}
