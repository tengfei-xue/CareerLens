"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

const NAV_LINK = "inline-flex min-h-(--control-h) items-center rounded-pill px-4 text-14 font-(--weight-control) text-ink-secondary hover:bg-surface-row hover:text-ink hover:no-underline aria-[current=page]:bg-action-tint aria-[current=page]:text-action-text max-md:min-h-(--touch-min)";

export default function SettingsLayout({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const preferencesPath = pathname === "/settings" || pathname === "/settings/preferences";
  const accountPath = pathname === "/settings/account";
  return <div className="w-full min-w-0">
    <div className="grid min-w-0 grid-cols-1 items-start gap-6 max-[720px]:gap-5">
      <nav className="flex flex-wrap gap-1 border-b border-line-quiet pb-4" aria-label="设置分类">
        <Link className={NAV_LINK} href="/settings/preferences" aria-current={preferencesPath ? "page" : undefined}>使用偏好</Link>
        <Link className={NAV_LINK} href="/settings/privacy" aria-current={pathname === "/settings/privacy" ? "page" : undefined}>数据与隐私</Link>
        <Link className={NAV_LINK} href="/settings/account" aria-current={accountPath ? "page" : undefined}>账户与安全</Link>
      </nav>
      <div className="min-w-0 [&_.page-head]:mb-0 [&_.page-head]:border-b [&_.page-head]:border-line-quiet [&_.page-head]:pb-5 [&_.page-actions]:flex-wrap [&_.page-actions]:items-center [&_.page-actions]:gap-2 max-[720px]:[&_.page-actions]:w-full max-[720px]:[&_.page-actions_.btn]:flex-1">{children}</div>
    </div>
  </div>;
}
