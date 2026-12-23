import type { ReactNode } from "react";

/* 标题、三个下划线 Tab 与单栏容器都由 SettingsWorkspace 统一渲染，
   布局只负责把页面铺开，避免标题和页签在两层各画一次。 */
export default function SettingsLayout({ children }: { children: ReactNode }) {
  return <div className="min-w-0">{children}</div>;
}
