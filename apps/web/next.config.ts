import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // 为 Web Docker 镜像生成 standalone 独立服务端产物。
  output: "standalone",
  // 不在 HTTP 响应头中暴露框架标识。
  poweredByHeader: false,
  // 隐藏页面界面中的开发状态指示器。
  devIndicators: false,
  // 可选的独立构建目录，主要用于本地验证构建。
  ...(process.env.CR_NEXT_DIST_DIR ? { distDir: process.env.CR_NEXT_DIST_DIR } : {}),
};
export default nextConfig;
