"use client";

import type { ReactNode } from "react";
import SettingsNav from "../../components/settings/settings-nav";

const SETTINGS_TITLE = "设置";

export default function SettingsLayout({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-7">
      <header className="min-w-0">
        <div className="pb-4">
          <h1 className="m-0 text-28 font-(--weight-title) leading-[1.15] tracking-[-0.025em]">{SETTINGS_TITLE}</h1>
        </div>
        <SettingsNav />
      </header>
      <div className="min-w-0">{children}</div>
    </div>
  );
}
