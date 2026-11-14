"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import Icon, { type IconName } from "../ui/icon";

type NavItem = { href: string; label: string; icon: IconName; match: (pathname: string) => boolean };

// design/ui-redesign/design-system.md: eight primary items in this exact order.
export const PRIMARY_NAV: NavItem[] = [
  { href: "/", label: "总览", icon: "overview", match: (p) => p === "/" },
  { href: "/research/new", label: "新建研究", icon: "plus", match: (p) => p === "/research/new" },
  { href: "/profile", label: "个人背景", icon: "person", match: (p) => p.startsWith("/profile") },
  { href: "/roles", label: "目标岗位", icon: "briefcase", match: (p) => p.startsWith("/roles") },
  {
    href: "/research/history",
    label: "研究历史",
    icon: "clock",
    match: (p) => p.startsWith("/research/") && p !== "/research/new",
  },
  { href: "/sources", label: "研究资料", icon: "folder", match: (p) => p.startsWith("/sources") },
  { href: "/memory", label: "长期记忆", icon: "database", match: (p) => p.startsWith("/memory") },
  { href: "/settings", label: "设置与隐私", icon: "gear", match: (p) => p.startsWith("/settings") },
];

export function currentNavItem(pathname: string): NavItem | undefined {
  return PRIMARY_NAV.find((item) => item.match(pathname));
}

export default function PrimaryNav({ pathname, onNavigate }: { pathname: string; onNavigate?: () => void }) {
  return (
    <nav className="rail-nav" aria-label="主导航">
      {PRIMARY_NAV.map((item) => (
        <Link
          key={item.href}
          className="nav-link"
          href={item.href}
          aria-current={item.match(pathname) ? "page" : undefined}
          onClick={onNavigate}
        >
          <Icon className="nav-icon" name={item.icon} />
          <span>{item.label}</span>
        </Link>
      ))}
    </nav>
  );
}

export function useCurrentNavLabel(): string {
  const pathname = usePathname() ?? "/";
  return currentNavItem(pathname)?.label ?? "工作区";
}
