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
    <nav className="grid min-w-0 content-start gap-0.5 max-lg:flex max-lg:flex-wrap max-lg:gap-x-5 max-lg:gap-y-1" aria-label="设置分类">
      {ITEMS.map((item) => (
        <Link
          key={item.href}
          href={item.href}
          aria-current={active(item.href) ? "page" : undefined}
          className={cn(
            "flex min-h-8 items-center rounded-[4px] px-2 text-13 no-underline transition-colors max-lg:px-0",
            "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-action",
            active(item.href)
              ? "bg-surface-muted font-(--weight-section) text-ink"
              : "text-ink-secondary hover:bg-surface-muted/70 hover:text-ink",
          )}
        >
          {item.label}
        </Link>
      ))}
    </nav>
  );
}
