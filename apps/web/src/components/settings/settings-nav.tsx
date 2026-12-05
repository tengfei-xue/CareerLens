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
    <nav className="-mb-px flex min-w-0 flex-wrap items-stretch gap-x-6 gap-y-0 max-lg:gap-x-5" aria-label="设置分类">
      {ITEMS.map((item) => (
        <Link
          key={item.href}
          href={item.href}
          aria-current={active(item.href) ? "page" : undefined}
          className={cn(
            "flex min-h-10 items-center border-b-2 px-0.5 text-13 no-underline transition-colors",
            "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-action",
            active(item.href)
              ? "border-action font-(--weight-section) text-ink"
              : "border-transparent text-ink-secondary hover:border-line-strong hover:text-ink",
          )}
        >
          {item.label}
        </Link>
      ))}
    </nav>
  );
}
