"use client";

import type { ReactNode } from "react";
import { usePathname } from "next/navigation";
import SettingsNav, { SETTINGS_SECTIONS } from "../../components/settings/settings-nav";

const SETTINGS_TITLE = "设置";

export default function SettingsLayout({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const section = SETTINGS_SECTIONS.find((item) => item.href === pathname);
  const title = pathname === "/settings" ? SETTINGS_TITLE : (section?.label ?? SETTINGS_TITLE);

  return (
    <div className="flex min-w-0 flex-col gap-6">
      <header className="min-w-0">
        <div className="pb-3">
          <h1 className="m-0 text-28 leading-[1.15] font-(--weight-title) tracking-[-0.025em]">{title}</h1>
        </div>
        <SettingsNav />
      </header>
      <div className="min-w-0">{children}</div>
    </div>
  );
}
