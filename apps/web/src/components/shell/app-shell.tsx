"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import Icon from "../ui/icon";
import PrimaryNav from "./primary-nav";
import AccountMenu from "./account-menu";
import AdminShell from "./admin-shell";
import { PendingPlanNav } from "./pending-plan-nav";
import { getBreadcrumb } from "./breadcrumb";

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? "/";
  const breadcrumb = pathname === "/" ? [] : getBreadcrumb(pathname);
  const [navOpen, setNavOpen] = useState(false);
  const [pendingPlanPath, setPendingPlanPath] = useState<string | null>(null);
  const mainRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    setNavOpen(false);
  }, [pathname]);

  if (pathname === "/admin" || pathname.startsWith("/admin/")) return <AdminShell>{children}</AdminShell>;

  return (
    <div className="min-h-screen">
      <a className="absolute left-4 -top-15 z-40 rounded-control border border-action bg-paper px-3 py-2 text-13 font-(--weight-control) text-action transition-[top] duration-120 focus:top-3" href="#workspace-content">
        跳到主要内容
      </a>

      <aside className="fixed inset-y-0 left-0 z-20 flex max-h-screen w-(--rail-width) flex-col overflow-y-auto border-r border-sidebar-line bg-sidebar px-3 pb-4 pt-4 text-sidebar-ink max-lg:w-(--rail-width-compact) max-lg:items-center max-lg:px-2 max-lg:pb-3 max-md:inset-x-0 max-md:top-(--topbar-height) max-md:hidden max-md:h-auto max-md:data-[open=true]:flex max-md:items-start max-md:border-b max-md:border-line max-md:px-4 max-md:pb-5 max-md:pt-3 max-md:shadow-(--shadow-float)" id="workspace-rail" data-open={navOpen ? "true" : "false"} aria-label="工作区侧栏">
        <Link className="mb-6 flex min-h-9 flex-none items-center gap-2.5 px-2 max-lg:justify-center max-lg:px-0 max-md:justify-start max-md:px-1" href="/">
          <span className="grid size-6 flex-none place-items-center rounded-[3px] bg-ink text-[11px] font-semibold tracking-tight text-white max-lg:size-7">CR</span>
          <span className="block whitespace-nowrap text-13 font-(--weight-section) leading-[1.2] text-ink max-lg:hidden">
            个人工作区
          </span>
        </Link>
        <PrimaryNav pathname={pathname} pendingPlanPath={pendingPlanPath} onNavigate={() => setNavOpen(false)} />
      </aside>

      <div className="ml-(--rail-width) flex min-h-screen flex-col max-lg:ml-(--rail-width-compact) max-md:ml-0">
        <header className="sticky top-0 z-10 border-b border-line bg-surface-topbar backdrop-blur-sm">
        <div className="mx-auto flex h-(--topbar-height) w-full max-w-(--measure-page) items-center justify-between gap-5 px-(--content-pad) max-md:px-4">
          <nav className="min-w-0 flex-1 overflow-x-hidden text-12 text-ink-muted max-md:flex-none" aria-label="页面路径">
            {breadcrumb.length > 1 ? breadcrumb.map((item, index) => {
              const isLast = index === breadcrumb.length - 1;
              return (
                <span className="inline-flex min-w-0 items-center gap-2 max-md:flex-none" key={`${item.href}-${item.label}`}>
                  {index > 0 ? <span className="text-ink-muted" aria-hidden="true">/</span> : null}
                  {isLast ? <strong className="overflow-hidden text-ellipsis whitespace-nowrap text-12 font-(--weight-section) text-ink">{item.label}</strong> : <Link className="min-w-0 overflow-hidden text-ellipsis text-ink-muted no-underline hover:text-action" href={item.href}>{item.label}</Link>}
                </span>
              );
            }) : null}
          </nav>
          <div className="flex flex-none items-center gap-3">
            <button
              className="inline-flex size-9 shrink-0 items-center justify-center rounded-control border border-transparent bg-transparent text-ink-secondary outline-none transition-colors duration-(--motion-fast) focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25 hover:bg-surface-muted hover:text-ink md:hidden"
              type="button"
              aria-expanded={navOpen}
              aria-controls="workspace-rail"
              aria-label={navOpen ? "收起导航" : "展开导航"}
              onClick={() => setNavOpen((open) => !open)}
            >
              <Icon name={navOpen ? "close" : "menu"} />
            </button>
            <AccountMenu />
          </div>
        </div>
        </header>

        <main className="mx-auto w-full max-w-(--measure-page) flex-1 px-(--content-pad) pb-8 pt-6 outline-none focus:outline-none max-md:px-4 max-md:pb-8 max-md:pt-5" id="workspace-content" tabIndex={-1} ref={mainRef}>
          <PendingPlanNav.Provider value={setPendingPlanPath}>{children}</PendingPlanNav.Provider>
        </main>
      </div>
    </div>
  );
}
