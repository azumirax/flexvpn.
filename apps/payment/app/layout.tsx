import type { Metadata, Viewport } from "next";
import Script from "next/script";
import { brandName } from "./brand";
import "./globals.css";

export async function generateMetadata(): Promise<Metadata> {
  return { title: `پرداخت ${await brandName()}` };
}
export const viewport: Viewport = { width: "device-width", initialScale: 1, viewportFit: "cover", themeColor: "#164B69" };

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="fa" dir="rtl">
      <body>
        {children}
        <Script src="https://telegram.org/js/telegram-web-app.js" strategy="beforeInteractive" />
      </body>
    </html>
  );
}
