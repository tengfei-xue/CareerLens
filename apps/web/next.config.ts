import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // 为 Web Docker 镜像生成 standalone 独立服务端产物。
  output: "standalone",
  // 不在 HTTP 响应头中暴露框架标识。
  poweredByHeader: false,
  // 隐藏页面界面中的开发状态指示器。
  devIndicators: false,
  // 将小写本地配置映射为浏览器运行时代码中的固定标识。
  env: {
    next_public_api_origin: process.env.next_public_api_origin ?? "",
    next_public_auth_mode: process.env.next_public_auth_mode ?? "",
    next_public_allow_insecure_loopback: process.env.next_public_allow_insecure_loopback ?? "",
  },
  // 可选的独立构建目录，主要用于本地验证构建。
  ...(process.env.next_dist_dir ? { distDir: process.env.next_dist_dir } : {}),
};
export default nextConfig;
