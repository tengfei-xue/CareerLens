import type { ReactNode } from "react";
import SettingsNav from "../../components/settings/settings-nav";

export default function SettingsLayout({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-6">
      <header className="min-w-0 border-b border-line">
        <div className="pb-4">
          <h1 className="m-0 text-26 leading-[1.15] font-(--weight-title) tracking-[-0.026em]">设置</h1>
        </div>
        <SettingsNav />
      </header>
      <div className="min-w-0">{children}</div>
    </div>
  );
}
