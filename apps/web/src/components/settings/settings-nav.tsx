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
  const active = (id: string) => pathname === "/settings/" + id;
  const destination = (id: string) => pathname === "/settings" ? "#" + id : "/settings#" + id;

  return (
    <nav className="flex min-w-0 flex-wrap items-stretch gap-x-6 gap-y-0 max-lg:gap-x-5" aria-label="设置分类">
      {SETTINGS_SECTIONS.map((item) => (
        <Link
          key={item.id}
          href={destination(item.id)}
          aria-current={active(item.id) ? "page" : undefined}
          className={cn(
            "flex min-h-10 items-center border-b-2 px-0.5 text-13 no-underline transition-colors",
            "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-action",
            active(item.id)
              ? "border-action font-(--weight-section) text-ink"
              : "border-transparent text-ink-secondary hover:text-ink",
          )}
        >
          {item.label}
        </Link>
      ))}
    </nav>
  );
}
