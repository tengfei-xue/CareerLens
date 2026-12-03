import type { ReactNode } from "react";
import SettingsNav from "../../components/settings/settings-nav";

export default function SettingsLayout({ children }: { children: ReactNode }) {
  return (
    <div className="grid min-w-0 items-start gap-8 lg:grid-cols-[196px_minmax(0,1fr)] lg:gap-12">
      <SettingsNav />
      <div className="min-w-0">{children}</div>
    </div>
  );
}
