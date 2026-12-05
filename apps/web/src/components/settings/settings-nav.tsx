"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { segmentedGroupClass, segmentedItemClass } from "../ui/segmented";

const ITEMS = [
  { href: "/settings/preferences", label: "使用偏好" },
  { href: "/settings/privacy", label: "数据与隐私" },
  { href: "/settings/account", label: "账户与安全" },
] as const;

export default function SettingsNav() {
  const pathname = usePathname();
  const active = (href: string) => href === "/settings/preferences"
    ? pathname === "/settings" || pathname === "/settings/preferences"
    : pathname === href;

  return (
    <div className="grid min-w-0 gap-4">
      <header className="min-w-0">
        <h1 className="m-0 text-30 leading-[1.12] font-(--weight-title) tracking-[-0.03em]">设置</h1>
        <p className="mt-2 mb-0 max-w-[70ch] text-14 leading-[1.6] text-ink-secondary">决定每次准备如何开始，以及你的资料如何被使用。</p>
      </header>
      <nav className="min-w-0" aria-label="设置分类">
        <div className={segmentedGroupClass} role="tablist" aria-label="设置分类">
          {ITEMS.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              role="tab"
              aria-selected={active(item.href)}
              aria-current={active(item.href) ? "page" : undefined}
              className={segmentedItemClass(active(item.href))}
            >
              {item.label}
            </Link>
          ))}
        </div>
      </nav>
    </div>
  );
}
