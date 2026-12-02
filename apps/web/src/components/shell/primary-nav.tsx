"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import Icon from "../ui/icon";
import { cn } from "../ui/lib/utils";
import { currentNavItem, NAV_GROUPS, NEW_PREPARATION, SETTINGS, WORKSPACE, type NavItem } from "./navigation";

export { currentNavItem, PRIMARY_NAV } from "./navigation";

const NAV_LINK = "flex min-h-(--control-h-lg) items-center gap-3 rounded-control px-3 py-2 text-14 !text-sidebar-ink font-(--weight-body) no-underline hover:bg-sidebar-hover hover:!text-sidebar-ink aria-[current=page]:bg-sidebar-active aria-[current=page]:font-(--weight-section) max-lg:min-h-(--control-h) max-lg:justify-center max-lg:px-0 max-lg:aria-[current=page]:shadow-[inset_0_-3px_var(--action)] max-md:min-h-(--touch-min) max-md:justify-start max-md:px-2 max-lg:max-md:aria-[current=page]:shadow-none";

export default function PrimaryNav({ pathname, pendingPlanPath, onNavigate }: { pathname: string; pendingPlanPath?: string | null; onNavigate?: () => void }) {
  const active = currentNavItem(pathname, pendingPlanPath)?.href;
  function itemLink(item: NavItem, className?: string) {
    return (
      <Link key={item.href} className={cn(NAV_LINK, className)} href={item.href} aria-label={item.label}
        title={item.label} aria-current={active === item.href ? "page" : undefined} onClick={onNavigate}>
        <Icon name={item.icon} />
        <span>{item.label}</span>
      </Link>
    );
  }
  return (
    <nav className="flex w-full min-h-[600px] flex-1 flex-col gap-2 max-lg:items-center max-md:w-auto max-md:items-stretch" aria-label="主导航">
      {itemLink(NEW_PREPARATION, "mb-1 border border-sidebar-line")}
      {itemLink(WORKSPACE)}
      {NAV_GROUPS.map((group) => (
        <section className="flex w-full flex-col gap-1 max-lg:w-auto" key={group.label} aria-label={group.label}>
          <p className="mx-3 mt-4 mb-2 text-12 text-sidebar-muted max-lg:hidden max-md:block">{group.label}</p>
          {group.items.map((item) => itemLink(item))}
        </section>
      ))}
      <div className="mt-auto pt-4 border-t border-sidebar-line">{itemLink(SETTINGS)}</div>
    </nav>
  );
}

export function useCurrentNavLabel(): string {
  const pathname = usePathname() ?? "/";
  return currentNavItem(pathname)?.label ?? "工作区";
}
