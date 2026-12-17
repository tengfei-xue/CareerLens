"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import Icon from "../ui/icon";
import { cn } from "../ui/lib/utils";
import { listQueryKey, navHrefWithListQuery } from "../../lib/list-return";
import { currentNavItem, NAV_GROUPS, NEW_PREPARATION, SETTINGS, WORKSPACE, type NavItem } from "./navigation";

export { currentNavItem, PRIMARY_NAV } from "./navigation";

const NAV_LINK = "group relative flex min-h-9 items-center gap-2.5 rounded-control px-2.5 text-13 !text-ink-secondary no-underline transition-colors duration-(--motion-fast) hover:bg-sidebar-hover hover:!text-ink aria-[current=page]:bg-sidebar-active aria-[current=page]:font-(--weight-section) aria-[current=page]:!text-ink max-md:min-h-(--touch-min) max-md:justify-start max-md:px-2.5 [@media(max-height:800px)]:min-h-8 [&_svg]:text-ink-muted aria-[current=page]:[&_svg]:text-ink hover:[&_svg]:text-ink";
/* 侧栏是导航区，不该有实心主按钮：每页内容区都有自己的唯一主操作，
   侧栏再来一个实心蓝，页面上就同时出现两个“最重要的事”，用户不知道该点哪个。
   这里降为描边入口——仍然是醒目的动作，但把实心蓝留给当前页面的主操作。 */
const NEW_LINK = "mb-5 flex min-h-9 items-center justify-center gap-2 rounded-control border border-line-strong bg-paper px-3 text-13 font-(--weight-control) !text-action-text no-underline transition-colors duration-(--motion-fast) hover:border-action/40 hover:bg-action-tint hover:!text-action-text max-md:min-h-(--touch-min) [@media(max-height:800px)]:mb-3 [@media(max-height:800px)]:min-h-8 [&_svg]:text-action-text";
const GROUP_LABEL = "px-2.5 pb-1 text-11 font-(--weight-control) tracking-[0.04em] text-sidebar-muted";

export default function PrimaryNav({ pathname, pendingPlanPath, onNavigate }: { pathname: string; pendingPlanPath?: string | null; onNavigate?: () => void }) {
  const active = currentNavItem(pathname, pendingPlanPath)?.href;
  /* 从筛选后的列表点进详情，再点侧栏回到列表，筛选不能丢。
     列表页自己把查询串记在 sessionStorage 里，这里读出来拼到链接上。 */
  const [remembered, setRemembered] = useState<Record<string, string>>({});
  useEffect(() => {
    try {
      const next: Record<string, string> = {};
      for (const href of ["/research/history", "/results", "/roles"]) {
        const value = window.sessionStorage.getItem(listQueryKey(href));
        if (value) next[href] = value;
      }
      setRemembered(next);
    } catch { /* 存储不可用时侧栏回到默认列表 */ }
  }, [pathname]);
  function itemLink(item: NavItem, className?: string, base = NAV_LINK) {
    return (
      <Link key={item.href} className={cn(base, className)} href={navHrefWithListQuery(item.href, remembered[item.href])} aria-label={item.label}
        title={item.label} aria-current={active === item.href ? "page" : undefined} onClick={onNavigate}>
        <Icon name={item.icon} />
        <span className="whitespace-nowrap">{item.label}</span>
      </Link>
    );
  }
  return (
    <nav className="flex w-full flex-1 flex-col gap-px overflow-y-auto max-md:items-stretch" aria-label="主导航">
      {itemLink(NEW_PREPARATION, undefined, NEW_LINK)}
      {itemLink(WORKSPACE)}
      {NAV_GROUPS.map((group, index) => (
        <section className={cn("flex w-full flex-col gap-px", index >= 0 && "mt-6 [@media(max-height:800px)]:mt-4")} key={group.label} aria-label={group.label}>
          <p className={GROUP_LABEL} aria-hidden="true">{group.label}</p>
          {group.items.map((item) => itemLink(item))}
        </section>
      ))}
      <div className="mt-auto pt-6 [@media(max-height:800px)]:pt-3">{itemLink(SETTINGS)}</div>
    </nav>
  );
}

export function useCurrentNavLabel(): string {
  const pathname = usePathname() ?? "/";
  return currentNavItem(pathname)?.label ?? "工作区";
}
