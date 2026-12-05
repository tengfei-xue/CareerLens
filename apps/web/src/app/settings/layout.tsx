import type { ReactNode } from "react";
import SettingsNav from "../../components/settings/settings-nav";

export default function SettingsLayout({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-6">
      <header className="min-w-0 border-b border-line">
        <div className="pb-4">
          <h1 className="m-0 text-24 leading-[1.2] font-(--weight-title) tracking-[-0.022em]">设置</h1>
          <p className="mt-1 mb-0 max-w-[70ch] text-13 leading-[1.55] text-ink-secondary">决定每次准备如何开始，以及你的资料如何被使用。</p>
        </div>
        <SettingsNav />
      </header>
      <div className="min-w-0 max-w-[1000px]">{children}</div>
    </div>
  );
}
