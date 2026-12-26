import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Build a standalone server bundle for the Web Docker image.
  output: "standalone",
  // Omit the framework-identification response header.
  poweredByHeader: false,
  // Hide the development overlay indicator from the page chrome.
  devIndicators: false,
  // Optional isolated build directory, mainly for local verification runs.
  ...(process.env.CR_NEXT_DIST_DIR ? { distDir: process.env.CR_NEXT_DIST_DIR } : {}),
};
export default nextConfig;
