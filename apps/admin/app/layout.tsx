import type { Metadata, Viewport } from "next";
import Script from "next/script";

import { PlatformProvider } from "../components/platform";
import { SessionProvider } from "../components/session";
import { ThemeProvider } from "../components/theme";
import { brandName } from "../lib/brand-server";
import { THEME_BOOT_SCRIPT } from "../lib/theme";
import "./globals.css";

// The installation's own brand (P5-U14), read server-side per request; a backend that is not
// reachable yet falls back to the default name rather than failing the page.
export async function generateMetadata(): Promise<Metadata> {
  const name = await brandName();
  return { title: `${name} · مدیریت`, robots: { index: false, follow: false } };
}
export const viewport: Viewport = { width: "device-width", initialScale: 1, viewportFit: "cover", themeColor: "#f5f9fc", interactiveWidget: "resizes-content" };

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    // suppressHydrationWarning: the boot script sets data-theme on <html> before React hydrates.
    <html lang="fa" dir="rtl" data-theme="light" suppressHydrationWarning>
      <head>
        {/* Applies the saved appearance before first paint (no light/dark flash). */}
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOT_SCRIPT }} />
      </head>
      <body>
        <Script src="https://telegram.org/js/telegram-web-app.js" strategy="beforeInteractive" />
        <PlatformProvider>
          <ThemeProvider>
            <SessionProvider>{children}</SessionProvider>
          </ThemeProvider>
        </PlatformProvider>
      </body>
    </html>
  );
}
