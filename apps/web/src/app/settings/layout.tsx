"use client";

import type { ReactNode } from "react";
import { usePathname } from "next/navigation";
import SettingsNav, { SETTINGS_SECTIONS } from "../../components/settings/settings-nav";

const SETTINGS_TITLE = "设置";

export default function SettingsLayout({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const section = SETTINGS_SECTIONS.find((item) => item.href === pathname);
  const title = pathname === "/settings" ? SETTINGS_TITLE : (section?.label ?? SETTINGS_TITLE);
  // 子页的导航里已经用激活态标出当前分类，再挂一个同文案的大标题只是重复。
  const isOverview = pathname === "/settings";

  return (
    <div className="flex min-w-0 flex-col gap-6">
      <header className="min-w-0">
        <div className="pb-3">
          {isOverview ? (
            <h1 className="m-0 text-28 font-(--weight-title) leading-[1.15] tracking-[-0.025em]">{title}</h1>
          ) : (
            <h1 className="sr-only text-28 font-(--weight-title) leading-[1.15] tracking-[-0.025em]">{title}</h1>
          )}
        </div>
        <SettingsNav />
      </header>
      <div className="min-w-0">{children}</div>
    </div>
  );
}
