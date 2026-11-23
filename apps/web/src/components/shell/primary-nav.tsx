"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import Icon from "../ui/icon";
import { currentNavItem, NAV_GROUPS, NEW_PREPARATION, SETTINGS, type NavItem } from "./navigation";

export { currentNavItem, PRIMARY_NAV } from "./navigation";

export default function PrimaryNav({ pathname, pendingPlanPath, onNavigate }: { pathname: string; pendingPlanPath?: string | null; onNavigate?: () => void }) {
  const active = currentNavItem(pathname, pendingPlanPath)?.href;
  function itemLink(item: NavItem, className = "nav-link") {
    return (
      <Link key={item.href} className={className} href={item.href} aria-label={item.label}
        title={item.label} aria-current={active === item.href ? "page" : undefined} onClick={onNavigate}>
        <Icon className="nav-icon" name={item.icon} />
        <span>{item.label}</span>
      </Link>
    );
  }
  return (
    <nav className="rail-nav" aria-label="主导航">
      {itemLink(NEW_PREPARATION, "nav-link nav-create")}
      {NAV_GROUPS.map((group) => (
        <section className="nav-group" key={group.label} aria-label={group.label}>
          <p className="nav-group-label">{group.label}</p>
          {group.items.map((item) => itemLink(item))}
        </section>
      ))}
      <div className="nav-settings">{itemLink(SETTINGS)}</div>
    </nav>
  );
}

export function useCurrentNavLabel(): string {
  const pathname = usePathname() ?? "/";
  return currentNavItem(pathname)?.label ?? "工作区";
}
