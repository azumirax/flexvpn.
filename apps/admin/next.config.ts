import type { NextConfig } from "next";

// Telegram Web embeds Mini Apps in a frame; mobile clients use a native WebView.
const security = [
  { key: "Content-Security-Policy", value: "frame-ancestors 'self' https://web.telegram.org; object-src 'none'; base-uri 'self'" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "no-referrer" },
];

const config: NextConfig = {
  poweredByHeader: false,
  async headers() {
    return [
      { source: "/:path*", headers: security },
      // Private receipt evidence renders sandboxed, never framed or scripted (later rule wins).
      {
        source: "/api/receipts/:path*",
        headers: [{ key: "Content-Security-Policy", value: "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'; sandbox" }],
      },
      // Private support attachments: same sandboxed, never-scripted rendering.
      {
        source: "/api/support/attachments/:path*",
        headers: [{ key: "Content-Security-Policy", value: "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'; sandbox" }],
      },
    ];
  },
};
export default config;
