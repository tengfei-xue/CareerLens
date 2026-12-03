"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import Icon from "../ui/icon";
import { cn } from "../ui/lib/utils";
import { currentNavItem, NAV_GROUPS, NEW_PREPARATION, SETTINGS, WORKSPACE, type NavItem } from "./navigation";

export { currentNavItem, PRIMARY_NAV } from "./navigation";

const NAV_LINK = "flex min-h-8 items-center gap-2.5 rounded-[4px] px-2.5 text-14 !text-sidebar-ink font-(--weight-control) no-underline transition-colors hover:bg-sidebar-hover hover:!text-ink aria-[current=page]:bg-sidebar-active aria-[current=page]:!text-ink aria-[current=page]:font-(--weight-section) max-lg:min-h-9 max-lg:justify-center max-lg:px-0 max-lg:aria-[current=page]:bg-transparent max-lg:aria-[current=page]:shadow-[inset_0_-2px_var(--ink)] max-md:min-h-(--touch-min) max-md:justify-start max-md:px-2 max-lg:max-md:aria-[current=page]:bg-sidebar-active max-lg:max-md:aria-[current=page]:shadow-none";
const NEW_LINK = "mb-1 flex min-h-9 items-center gap-2.5 rounded-[4px] px-2.5 text-13 font-(--weight-control) no-underline bg-ink text-white transition-colors hover:bg-action hover:text-white aria-[current=page]:bg-action max-lg:min-h-9 max-lg:justify-center max-lg:px-0 max-md:min-h-(--touch-min) max-md:justify-start max-md:px-2";

export default function PrimaryNav({ pathname, pendingPlanPath, onNavigate }: { pathname: string; pendingPlanPath?: string | null; onNavigate?: () => void }) {
  const active = currentNavItem(pathname, pendingPlanPath)?.href;
  function itemLink(item: NavItem, className?: string, base = NAV_LINK) {
    return (
      <Link key={item.href} className={cn(base, className)} href={item.href} aria-label={item.label}
        title={item.label} aria-current={active === item.href ? "page" : undefined} onClick={onNavigate}>
        <Icon name={item.icon} />
        <span>{item.label}</span>
      </Link>
    );
  }
  return (
    <nav className="flex w-full flex-1 flex-col gap-px max-lg:items-center max-md:w-auto max-md:items-stretch" aria-label="主导航">
      {itemLink(NEW_PREPARATION, "mb-4", NEW_LINK)}
      {itemLink(WORKSPACE)}
      {NAV_GROUPS.map((group) => (
        <section className="flex w-full flex-col gap-px max-lg:w-auto" key={group.label} aria-label={group.label}>
          <p className="mx-2.5 mt-6 mb-2 text-[11px] font-(--weight-section) tracking-[0.08em] text-sidebar-muted uppercase max-lg:hidden max-md:block">{group.label}</p>
          {group.items.map((item) => itemLink(item))}
        </section>
      ))}
      <div className="mt-auto pt-3 border-t border-sidebar-line">{itemLink(SETTINGS)}</div>
    </nav>
  );
}

export function useCurrentNavLabel(): string {
  const pathname = usePathname() ?? "/";
  return currentNavItem(pathname)?.label ?? "工作区";
}
