"use client";

import { useAdmin } from "../../components/session";
import { ThemeSwitcher } from "../../components/theme";

export default function Profile() {
  const { profile } = useAdmin();
  const expires = new Date(profile.session_expires_at);
  return (
    <>
      <h1>حساب من</h1>
      <section className="card">
        <dl className="facts">
          <dt>نقش</dt>
          <dd>{profile.is_owner ? "مالک" : "ادمین"}</dd>
          <dt>نام کاربری تلگرام</dt>
          <dd dir="ltr">{profile.username ? `@${profile.username}` : "ثبت نشده"}</dd>
          <dt>پایان نشست</dt>
          <dd>{Number.isNaN(expires.valueOf()) ? "—" : expires.toLocaleString("fa-IR-u-nu-latn")}</dd>
          <dt>تعداد دسترسی‌های فعال</dt>
          <dd>{profile.permissions.length.toLocaleString("fa-IR-u-nu-latn")}</dd>
        </dl>
      </section>
      <section className="card" style={{ marginTop: "1rem" }}>
        <ThemeSwitcher />
        <p className="muted">انتخاب فقط روی همین دستگاه و مرورگر ذخیره می‌شود.</p>
      </section>
    </>
  );
}
