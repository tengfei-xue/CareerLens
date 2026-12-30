import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Docker standalone 产物
  output: "standalone",
  // 隐藏框架标识
  poweredByHeader: false,
  // 隐藏开发状态指示器
  devIndicators: false,
  // 将小写本地配置映射为浏览器构建变量
  env: {
    next_public_api_origin: process.env.next_public_api_origin ?? "",
  },
};
export default nextConfig;
