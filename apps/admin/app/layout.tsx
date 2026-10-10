import type { Metadata, Viewport } from "next";
import Script from "next/script";

import { SessionProvider } from "../components/session";
import "./globals.css";

export const metadata: Metadata = { title: "مدیریت فلکس وی‌پی‌ان", robots: { index: false, follow: false } };
export const viewport: Viewport = { width: "device-width", initialScale: 1, viewportFit: "cover", themeColor: "#164b69" };

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="fa" dir="rtl">
      <body>
        <Script src="https://telegram.org/js/telegram-web-app.js" strategy="beforeInteractive" />
        <SessionProvider>{children}</SessionProvider>
      </body>
    </html>
  );
}
