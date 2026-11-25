"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import "./settings.css";

export default function SettingsLayout({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const preferencesPath = pathname === "/settings" || pathname === "/settings/preferences";
  const accountPath = pathname === "/settings/account";
  return <div className="settings-workspace">
    <p className="settings-breadcrumb">设置 <span aria-hidden="true">/</span> {accountPath ? "账户与安全" : pathname === "/settings/privacy" ? "数据与隐私" : "使用偏好"}</p>
    <div className="settings-columns">
      <nav className="settings-nav" aria-label="设置分类">
        <Link href="/settings/preferences" aria-current={preferencesPath ? "page" : undefined}>使用偏好</Link>
        <Link href="/settings/privacy" aria-current={pathname === "/settings/privacy" ? "page" : undefined}>数据与隐私</Link>
        <Link href="/settings/account" aria-current={accountPath ? "page" : undefined}>账户与安全</Link>
      </nav>
      <div className="settings-sheet">{children}</div>
    </div>
  </div>;
}
