import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";
import Script from "next/script";
import { brandName } from "./brand";
import { paymentTitle } from "./brand-name";
import "./globals.css";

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

// Before first paint: pick light/dark from the theme Telegram passes in the launch URL, so the
// page never flashes the wrong scheme. The page then follows WebApp.colorScheme live.
const THEME_BOOT = `try{var m=/[#&]tgWebAppThemeParams=([^&]*)/.exec(location.hash);if(m){var c=JSON.parse(decodeURIComponent(m[1])).bg_color;if(/^#[0-9a-f]{6}$/i.test(c)){var n=parseInt(c.slice(1),16);document.documentElement.dataset.theme=(0.299*(n>>16)+0.587*((n>>8)&255)+0.114*(n&255))<128?"dark":"light"}}}catch(e){}`;

export async function generateMetadata(): Promise<Metadata> {
  return { title: paymentTitle(await brandName()) };
}
export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  colorScheme: "light dark",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#FAF9F6" },
    { media: "(prefers-color-scheme: dark)", color: "#151515" },
  ],
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="fa" dir="rtl" className={vazirmatn.variable} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOT }} />
      </head>
      <body>
        {children}
        <Script src="https://telegram.org/js/telegram-web-app.js" strategy="beforeInteractive" />
      </body>
    </html>
  );
}
