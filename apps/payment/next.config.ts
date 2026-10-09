import type { NextConfig } from "next";

const config: NextConfig = {
  poweredByHeader: false,
  // Next's CLI checker can lose captured `tsc --showConfig` output on this Node runtime.
  // The official compiler-API path preserves build-time type checking.
  experimental: { useTypeScriptCli: false },
};
export default config;
