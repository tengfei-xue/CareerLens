"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import Icon from "../ui/icon";
import PrimaryNav from "./primary-nav";
import AccountMenu from "./account-menu";
import AuthGate from "./auth-gate";
import AdminShell from "./admin-shell";
import { PendingPlanNav } from "./pending-plan-nav";
import { getBreadcrumb } from "./breadcrumb";

/* 顶级入口已在侧栏常驻，设置页还自带子导航；这两类父级不必再重复一行返回入口。 */
const NO_TRAIL_PARENTS = new Set(["/", "/settings", "/sources"]);

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? "/";
  const breadcrumb = pathname === "/" ? [] : getBreadcrumb(pathname);
  const [navOpen, setNavOpen] = useState(false);
  const [pendingPlanPath, setPendingPlanPath] = useState<string | null>(null);
  // 侧栏已经标出当前位置；只有父级不是常驻顶级入口的二级页面，才需要返回上级的入口。
  const trail = breadcrumb.length > 1 && !NO_TRAIL_PARENTS.has(breadcrumb[0]!.href) ? breadcrumb.slice(0, -1) : [];

  useEffect(() => {
    setNavOpen(false);
  }, [pathname]);

  if (pathname === "/admin" || pathname.startsWith("/admin/")) return <AuthGate><AdminShell>{children}</AdminShell></AuthGate>;

  return (
    <AuthGate>
    <div className="min-h-screen md:grid md:grid-cols-[var(--rail-width)_minmax(0,1fr)]">
      <a className="absolute left-4 -top-15 z-40 rounded-control border border-action bg-paper px-3 py-2 text-13 font-(--weight-control) text-action transition-[top] duration-120 focus:top-3" href="#workspace-content">
        跳到主要内容
      </a>

      <div className="relative z-20 bg-sidebar max-md:contents">
      <aside className="sticky top-0 flex h-screen w-full flex-col overflow-hidden border-r border-sidebar-line bg-sidebar px-3 pb-3 pt-4 text-sidebar-ink max-md:fixed max-md:inset-x-0 max-md:top-(--topbar-height) max-md:z-30 max-md:h-auto max-md:max-h-[calc(100vh-var(--topbar-height))] max-md:hidden max-md:data-[open=true]:flex max-md:items-start max-md:border-b max-md:border-sidebar-line max-md:px-4 max-md:pb-5 max-md:pt-3 max-md:shadow-(--shadow-float)" id="workspace-rail" data-open={navOpen ? "true" : "false"} aria-label="工作区侧栏">
        <Link className="mb-4 flex min-h-10 flex-none items-center gap-2.5 px-2 no-underline max-md:justify-start max-md:px-1" href="/">
          <span className="grid size-8 flex-none place-items-center rounded-[9px] bg-action text-[12px] font-semibold tracking-tight text-white">CR</span>
          <span className="block whitespace-nowrap text-14 font-(--weight-section) leading-[1.2] text-ink">
            求职助手
          </span>
        </Link>
        <PrimaryNav pathname={pathname} pendingPlanPath={pendingPlanPath} onNavigate={() => setNavOpen(false)} />
        <div className="mt-2 flex flex-none items-center justify-between gap-2 border-t border-sidebar-line pt-3">
          <AccountMenu compact />
        </div>
      </aside>
      </div>

      <div className="flex min-h-screen min-w-0 flex-col bg-canvas">
        <header className="sticky top-0 z-10 flex h-(--topbar-height) items-center justify-between gap-4 border-b border-line-quiet bg-surface-topbar px-4 backdrop-blur-sm md:hidden">
          <button
            className="inline-flex size-9 shrink-0 items-center justify-center rounded-control border border-transparent bg-transparent text-ink-secondary outline-none transition-colors duration-(--motion-fast) focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25 hover:bg-surface-muted hover:text-ink"
            type="button"
            aria-expanded={navOpen}
            aria-controls="workspace-rail"
            aria-label={navOpen ? "收起导航" : "展开导航"}
            onClick={() => setNavOpen((open) => !open)}
          >
            <Icon name={navOpen ? "close" : "menu"} />
          </button>
          <AccountMenu compact />
        </header>

        <main className="flex min-h-screen w-full flex-col bg-canvas outline-none focus:outline-none" id="workspace-content" tabIndex={-1}>
          <div className="mx-auto flex w-full max-w-[1040px] flex-1 flex-col px-10 pb-16 pt-10 max-xl:max-w-[980px] max-md:px-4 max-md:pb-10 max-md:pt-5">
            {trail.length ? (
              <nav className="mb-3 min-w-0 text-12 text-ink-muted" aria-label="页面路径">
                <Link className="inline-flex min-w-0 items-center gap-1.5 text-12 text-ink-muted no-underline transition-colors hover:text-action" href={trail[trail.length - 1]!.href}>
                  <span aria-hidden="true">←</span>
                  <span className="overflow-hidden text-ellipsis whitespace-nowrap">{trail[trail.length - 1]!.label}</span>
                </Link>
              </nav>
            ) : null}
            <PendingPlanNav.Provider value={setPendingPlanPath}>{children}</PendingPlanNav.Provider>
          </div>
        </main>
      </div>
    </div>
    </AuthGate>
  );
}
