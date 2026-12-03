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
    <nav className="min-w-0" aria-label="设置分类">
      <div className={`${segmentedGroupClass} max-w-full overflow-x-auto`}>
        {ITEMS.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            aria-current={active(item.href) ? "page" : undefined}
            className={segmentedItemClass(active(item.href))}
          >
            {item.label}
          </Link>
        ))}
      </div>
    </nav>
  );
}
