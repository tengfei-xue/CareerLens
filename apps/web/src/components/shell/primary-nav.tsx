"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import Icon from "../ui/icon";
import { cn } from "../ui/lib/utils";
import { currentNavItem, NAV_GROUPS, NEW_PREPARATION, SETTINGS, WORKSPACE, type NavItem } from "./navigation";

export { currentNavItem, PRIMARY_NAV } from "./navigation";

const NAV_LINK = "group relative flex min-h-8 items-center gap-3 rounded-[8px] px-3 text-13 !text-ink-secondary no-underline transition-colors hover:bg-sidebar-hover hover:!text-ink aria-[current=page]:bg-sidebar-active aria-[current=page]:font-(--weight-section) aria-[current=page]:!text-ink aria-[current=page]:shadow-[0_1px_2px_rgb(0_0_0/6%)] max-lg:min-h-8 max-lg:justify-center max-lg:px-0 max-md:min-h-(--touch-min) max-md:justify-start max-md:px-2.5 [&_svg]:text-ink-muted aria-[current=page]:[&_svg]:text-action hover:[&_svg]:text-ink";
const NEW_LINK = "mb-2 flex min-h-8 items-center gap-3 rounded-[8px] bg-action px-3 text-13 font-(--weight-control) !text-white no-underline shadow-[0_1px_2px_rgb(15_107_79/24%)] transition-colors hover:!bg-action-hover hover:!text-white max-lg:justify-center max-lg:px-0 max-md:min-h-(--touch-min) max-md:justify-start max-md:px-2.5 [&_svg]:text-white";

export default function PrimaryNav({ pathname, pendingPlanPath, onNavigate }: { pathname: string; pendingPlanPath?: string | null; onNavigate?: () => void }) {
  const active = currentNavItem(pathname, pendingPlanPath)?.href;
  function itemLink(item: NavItem, className?: string, base = NAV_LINK) {
    return (
      <Link key={item.href} className={cn(base, className)} href={item.href} aria-label={item.label}
        title={item.label} aria-current={active === item.href ? "page" : undefined} onClick={onNavigate}>
        <Icon name={item.icon} />
        <span className="whitespace-nowrap max-lg:hidden">{item.label}</span>
      </Link>
    );
  }
  return (
    <nav className="flex w-full flex-1 flex-col gap-px overflow-y-auto pt-1 max-lg:items-center max-md:w-auto max-md:items-stretch" aria-label="主导航">
      {itemLink(NEW_PREPARATION, undefined, NEW_LINK)}
      <div className="my-2 border-b border-sidebar-line max-lg:mb-2" />
      {itemLink(WORKSPACE)}
      {NAV_GROUPS.map((group) => (
        <section className="flex w-full flex-col gap-px max-lg:w-auto" key={group.label} aria-label={group.label}>
          <p className="mx-3 mt-4 mb-0.5 text-11 font-(--weight-section) tracking-[0.08em] text-ink-muted max-lg:hidden max-md:block">{group.label}</p>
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
