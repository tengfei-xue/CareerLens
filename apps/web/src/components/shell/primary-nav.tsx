"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import Icon from "../ui/icon";
import { cn } from "../ui/lib/utils";
import { currentNavItem, NAV_GROUPS, NEW_PREPARATION, SETTINGS, WORKSPACE, type NavItem } from "./navigation";

export { currentNavItem, PRIMARY_NAV } from "./navigation";

const NAV_LINK = "group relative flex min-h-9 items-center gap-2.5 rounded-[6px] px-2.5 text-13 !text-[#dde4df] no-underline transition-colors hover:bg-sidebar-hover hover:!text-white aria-[current=page]:bg-sidebar-active aria-[current=page]:font-(--weight-section) aria-[current=page]:!text-white max-lg:min-h-9 max-lg:justify-center max-lg:px-0 max-md:min-h-(--touch-min) max-md:justify-start max-md:px-2.5 [&_svg]:text-[#a7b1aa] aria-[current=page]:[&_svg]:text-[#6fd3a8] hover:[&_svg]:text-white";
const NEW_LINK = "mb-3 flex min-h-9 items-center gap-2.5 rounded-[6px] bg-[#1f7a58] px-3 text-13 font-(--weight-control) !text-white no-underline transition-colors hover:bg-[#258c65] hover:!text-white aria-[current=page]:bg-[#166346] max-lg:justify-center max-lg:px-0 max-md:min-h-(--touch-min) max-md:justify-start max-md:px-2.5 [&_svg]:text-white";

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
    <nav className="flex w-full flex-1 flex-col gap-px overflow-y-auto max-lg:items-center max-md:w-auto max-md:items-stretch" aria-label="主导航">
      {itemLink(NEW_PREPARATION, undefined, NEW_LINK)}
      <div className="mb-2 border-b border-sidebar-line max-lg:mb-2" />
      {itemLink(WORKSPACE)}
      {NAV_GROUPS.map((group) => (
        <section className="flex w-full flex-col gap-px max-lg:w-auto" key={group.label} aria-label={group.label}>
          <p className="mx-2.5 mt-4 mb-1 text-11 font-(--weight-control) tracking-[0.08em] text-[#98a29c] max-lg:hidden max-md:block">{group.label}</p>
          {group.items.map((item) => itemLink(item))}
        </section>
      ))}
      <div className="mt-auto border-t border-sidebar-line pt-2">{itemLink(SETTINGS)}</div>
    </nav>
  );
}

export function useCurrentNavLabel(): string {
  const pathname = usePathname() ?? "/";
  return currentNavItem(pathname)?.label ?? "工作区";
}
