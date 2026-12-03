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
    <nav className="min-w-0 lg:border-r lg:border-line lg:pr-6" aria-label="设置分类">
      <div className="flex gap-1 overflow-x-auto border-b border-line lg:flex-col lg:gap-0.5 lg:border-b-0 lg:overflow-visible">
        {ITEMS.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            aria-current={active(item.href) ? "page" : undefined}
            className={cn(
              "-mb-px block whitespace-nowrap border-b-2 px-3 py-2.5 text-13 no-underline transition-colors",
              "lg:mb-0 lg:rounded-control lg:border-b-0 lg:px-3 lg:py-2",
              active(item.href)
                ? "border-action font-(--weight-section) text-ink lg:bg-action-tint lg:text-action"
                : "border-transparent text-ink-secondary hover:border-line-strong hover:text-ink lg:hover:bg-surface-row lg:hover:text-ink",
            )}
          >
            {item.label}
          </Link>
        ))}
      </div>
    </nav>
  );
}
