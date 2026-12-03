import type { ReactNode } from "react";
import SettingsNav from "../../components/settings/settings-nav";

export default function SettingsLayout({ children }: { children: ReactNode }) {
  return (
    <div className="grid min-w-0 gap-6 lg:grid-cols-[168px_minmax(0,1fr)] lg:gap-10">
      <div className="min-w-0 lg:pt-2">
        <SettingsNav />
      </div>
      <div className="min-w-0">{children}</div>
    </div>
  );
}
