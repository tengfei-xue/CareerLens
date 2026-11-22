import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  devIndicators: false,
  ...(process.env.CR_NEXT_DIST_DIR ? { distDir: process.env.CR_NEXT_DIST_DIR } : {}),
};
export default nextConfig;
