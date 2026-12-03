"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "../ui/lib/utils";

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
    <nav className="min-w-0 lg:sticky lg:top-[calc(var(--topbar-height)+28px)]" aria-label="设置分类">
      <div className="flex gap-1 overflow-x-auto border-b border-line pb-2 lg:flex-col lg:gap-0.5 lg:border-b-0 lg:border-l lg:pb-0 lg:pl-3">
        {ITEMS.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            aria-current={active(item.href) ? "page" : undefined}
            className={cn(
              "block min-w-[132px] rounded-control px-3 py-2 text-13 no-underline transition-colors lg:min-w-0",
              active(item.href)
                ? "bg-action-tint font-(--weight-section) text-action-text"
                : "text-ink-secondary hover:bg-surface-muted hover:text-ink",
            )}
          >
            {item.label}
          </Link>
        ))}
      </div>
    </nav>
  );
}
