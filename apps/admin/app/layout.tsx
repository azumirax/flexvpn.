import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";
import Script from "next/script";

import { LatinDigits } from "../components/latin-digits";
import { PlatformProvider } from "../components/platform";
import { SessionProvider } from "../components/session";
import { ThemeProvider } from "../components/theme";
import { adminTitle, brandName } from "../lib/brand-server";
import { THEME_BOOT_SCRIPT } from "../lib/theme";
import "./globals.css";
import "./console.css";

// Vazirmatn UI (SIL OFL 1.1, fonts/OFL.txt), served from this app; no font CDN at runtime.
const vazirmatn = localFont({
  src: [
    { path: "./fonts/Vazirmatn-UI-Regular.woff2", weight: "400", style: "normal" },
    { path: "./fonts/Vazirmatn-UI-Medium.woff2", weight: "500", style: "normal" },
    { path: "./fonts/Vazirmatn-UI-SemiBold.woff2", weight: "600", style: "normal" },
    { path: "./fonts/Vazirmatn-UI-Bold.woff2", weight: "700", style: "normal" },
  ],
  variable: "--font-ui",
  display: "swap",
  fallback: ["Tahoma", "Segoe UI", "sans-serif"],
});

// The installation's own brand (P5-U14), read server-side per request; without a showable brand
// (not configured, unreachable backend, or the project's internal name) the title is «مدیریت».
export async function generateMetadata(): Promise<Metadata> {
  return { title: adminTitle(await brandName()), robots: { index: false, follow: false } };
}
export const viewport: Viewport = { width: "device-width", initialScale: 1, viewportFit: "cover", themeColor: "#FAF9F6", interactiveWidget: "resizes-content" };

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    // suppressHydrationWarning: the boot script sets data-theme on <html> before React hydrates.
    <html lang="fa" dir="rtl" data-theme="light" className={vazirmatn.variable} suppressHydrationWarning>
      <head>
        {/* Applies the saved appearance before first paint (no light/dark flash). */}
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOT_SCRIPT }} />
      </head>
      <body>
        <Script src="https://telegram.org/js/telegram-web-app.js" strategy="beforeInteractive" />
        <PlatformProvider>
          <ThemeProvider>
            <SessionProvider>{children}</SessionProvider>
            <LatinDigits />
          </ThemeProvider>
        </PlatformProvider>
      </body>
    </html>
  );
}
