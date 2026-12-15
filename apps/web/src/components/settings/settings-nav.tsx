"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "../ui/lib/utils";

export const SETTINGS_SECTIONS = [
  { id: "preferences", label: "使用偏好" },
  { id: "privacy", label: "数据与隐私" },
  { id: "account", label: "账户与身份" },
] as const;

export default function SettingsNav() {
  const pathname = usePathname();
  // /settings and /settings/preferences are the same page; both must light the
  // first tab, otherwise opening settings shows no selected section at all.
  const active = (id: string) => pathname === "/settings/" + id || (id === "preferences" && pathname === "/settings");
  // Every section is its own page. The previous version stacked all three on
  // one 2300px page and used anchors, so the tabs looked like a switch but
  // only scrolled — a reader could not tell where one section ended.
  const destination = (id: string) => "/settings/" + id;

  return (
    <nav className="flex min-w-0 flex-wrap items-stretch gap-x-1 gap-y-0" aria-label="设置分类">
      {SETTINGS_SECTIONS.map((item) => (
        <Link
          key={item.id}
          href={destination(item.id)}
          aria-current={active(item.id) ? "page" : undefined}
          className={cn(
            "flex min-h-9 items-center rounded-control px-3 text-14 no-underline transition-colors",
            "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-action",
            active(item.id)
              ? "bg-surface-muted font-(--weight-section) text-ink"
              : "text-ink-secondary hover:bg-sidebar-hover hover:text-ink",
          )}
        >
          {item.label}
        </Link>
      ))}
    </nav>
  );
}
