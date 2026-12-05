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
  const trail = breadcrumb.slice(0, -1);

  useEffect(() => {
    setNavOpen(false);
  }, [pathname]);

  if (pathname === "/admin" || pathname.startsWith("/admin/")) return <AdminShell>{children}</AdminShell>;

  return (
    <div className="min-h-screen">
      <a className="absolute left-4 -top-15 z-40 rounded-control border border-action bg-paper px-3 py-2 text-13 font-(--weight-control) text-action transition-[top] duration-120 focus:top-3" href="#workspace-content">
        跳到主要内容
      </a>

      <aside className="fixed inset-y-0 left-0 z-20 flex max-h-screen w-(--rail-width) flex-col overflow-y-auto border-r border-line bg-sidebar px-3 pb-4 pt-4 text-sidebar-ink max-lg:w-(--rail-width-compact) max-lg:items-center max-lg:px-2 max-lg:pb-3 max-md:inset-x-0 max-md:top-(--topbar-height) max-md:hidden max-md:h-auto max-md:data-[open=true]:flex max-md:items-start max-md:border-b max-md:border-line max-md:px-4 max-md:pb-5 max-md:pt-3 max-md:shadow-(--shadow-float)" id="workspace-rail" data-open={navOpen ? "true" : "false"} aria-label="工作区侧栏">
        <Link className="mb-5 flex min-h-9 flex-none items-center gap-2.5 px-2 max-lg:justify-center max-lg:px-0 max-md:justify-start max-md:px-1" href="/">
          <span className="grid size-6 flex-none place-items-center rounded-[3px] bg-ink text-[11px] font-semibold tracking-tight text-white max-lg:size-7">CR</span>
          <span className="block whitespace-nowrap text-13 font-(--weight-section) leading-[1.2] text-ink max-lg:hidden">
            个人工作区
          </span>
        </Link>
        <PrimaryNav pathname={pathname} pendingPlanPath={pendingPlanPath} onNavigate={() => setNavOpen(false)} />
        <div className="mt-3 flex flex-none items-center justify-between gap-2 border-t border-sidebar-line pt-3 max-lg:justify-center">
          <AccountMenu compact />
        </div>
      </aside>

      <div className="ml-(--rail-width) flex min-h-screen flex-col bg-canvas max-lg:ml-(--rail-width-compact) max-md:ml-0">
        <header className="sticky top-0 z-10 flex h-(--topbar-height) items-center justify-between gap-4 border-b border-line bg-surface-topbar px-4 backdrop-blur-sm md:hidden">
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

        <main className="mx-auto flex w-full max-w-(--measure-page) flex-col px-(--content-pad) pb-16 pt-6 outline-none focus:outline-none max-md:px-3 max-md:pb-8 max-md:pt-3" id="workspace-content" tabIndex={-1} ref={mainRef}>
          <div className="flex flex-col rounded-[10px] border border-line bg-paper px-8 pb-9 pt-7 shadow-[0_1px_2px_rgb(20_23_26/4%)] max-md:rounded-none max-md:border-0 max-md:px-4 max-md:pb-6 max-md:pt-5 max-md:shadow-none">
            {trail.length ? (
              <nav className="mb-3 min-w-0 text-12 text-ink-muted" aria-label="页面路径">
                <Link className="inline-flex min-w-0 items-center gap-1.5 text-12 text-ink-secondary no-underline transition-colors hover:text-action" href={trail[trail.length - 1]!.href}>
                  <span aria-hidden="true" className="text-ink-muted">←</span>
                  <span className="overflow-hidden text-ellipsis whitespace-nowrap">{trail[trail.length - 1]!.label}</span>
                </Link>
              </nav>
            ) : null}
            <PendingPlanNav.Provider value={setPendingPlanPath}>{children}</PendingPlanNav.Provider>
          </div>
        </main>
      </div>
    </div>
  );
}
