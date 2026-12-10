"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import Icon from "../ui/icon";
import { cn } from "../ui/lib/utils";
import { currentNavItem, NAV_GROUPS, NEW_PREPARATION, SETTINGS, WORKSPACE, type NavItem } from "./navigation";

export { currentNavItem, PRIMARY_NAV } from "./navigation";

const NAV_LINK = "group relative flex min-h-9 items-center gap-2.5 rounded-[10px] px-2.5 text-13 !text-ink-secondary no-underline transition-colors duration-(--motion-fast) hover:bg-sidebar-hover hover:!text-ink aria-[current=page]:bg-sidebar-active aria-[current=page]:font-(--weight-section) aria-[current=page]:!text-ink max-md:min-h-(--touch-min) max-md:justify-start max-md:px-2.5 [&_svg]:text-ink-muted aria-[current=page]:[&_svg]:text-ink hover:[&_svg]:text-ink";
/* 侧栏的“开始准备”是常驻入口，不是当前页面的主操作。用淡色强调而不是实心绿，
   这样页面自己的主按钮（如“自动排进本周”）仍是每屏唯一的实心主操作。 */
const NEW_LINK = "mb-3 flex min-h-9 items-center gap-2.5 rounded-[10px] border border-action/35 bg-action-tint px-2.5 text-13 font-(--weight-control) !text-action-text no-underline transition-colors duration-(--motion-fast) hover:border-action/60 hover:bg-action-tint-strong hover:!text-action-text max-md:min-h-(--touch-min) max-md:justify-start max-md:px-2.5 [&_svg]:text-action";

export default function PrimaryNav({ pathname, pendingPlanPath, onNavigate }: { pathname: string; pendingPlanPath?: string | null; onNavigate?: () => void }) {
  const active = currentNavItem(pathname, pendingPlanPath)?.href;
  function itemLink(item: NavItem, className?: string, base = NAV_LINK) {
    return (
      <Link key={item.href} className={cn(base, className)} href={item.href} aria-label={item.label}
        title={item.label} aria-current={active === item.href ? "page" : undefined} onClick={onNavigate}>
        <Icon name={item.icon} />
        <span className="whitespace-nowrap">{item.label}</span>
      </Link>
    );
  }
  return (
    <nav className="flex w-full flex-1 flex-col gap-px overflow-y-auto max-md:items-stretch" aria-label="主导航">
      {itemLink(NEW_PREPARATION, undefined, NEW_LINK)}
      <div className="mb-1.5 border-b border-line-quiet" />
      {itemLink(WORKSPACE)}
      {NAV_GROUPS.map((group) => (
        <section className="flex w-full flex-col gap-px" key={group.label} aria-label={group.label}>
          <p className="mx-2.5 mt-5 mb-1 text-11 font-(--weight-section) tracking-[0.06em] text-ink-muted">{group.label}</p>
          {group.items.map((item) => itemLink(item))}
        </section>
      ))}
      <div className="mt-auto border-t border-line-quiet pt-2">{itemLink(SETTINGS)}</div>
    </nav>
  );
}

export function useCurrentNavLabel(): string {
  const pathname = usePathname() ?? "/";
  return currentNavItem(pathname)?.label ?? "工作区";
}
