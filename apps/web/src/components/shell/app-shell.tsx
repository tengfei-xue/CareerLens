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
  const breadcrumb = getBreadcrumb(pathname);
  const [navOpen, setNavOpen] = useState(false);
  const [pendingPlanPath, setPendingPlanPath] = useState<string | null>(null);
  const mainRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    setNavOpen(false);
  }, [pathname]);

  if (pathname === "/admin" || pathname.startsWith("/admin/")) return <AdminShell>{children}</AdminShell>;

  return (
    <div className="app-shell" data-nav-open={navOpen ? "true" : "false"}>
      <a className="skip-link" href="#workspace-content">
        跳到主要内容
      </a>

      <aside className="rail" id="workspace-rail" data-open={navOpen ? "true" : "false"} aria-label="工作区侧栏">
        <Link className="rail-brand" href="/">
          <span className="rail-wordmark">
            CR /
            <small>Personal Agent</small>
          </span>
        </Link>
        <PrimaryNav pathname={pathname} pendingPlanPath={pendingPlanPath} onNavigate={() => setNavOpen(false)} />
      </aside>

      <div className="main-column">
        <header className="topbar">
          <nav className="crumbs" aria-label="页面路径">
            {breadcrumb.map((item, index) => {
              const isLast = index === breadcrumb.length - 1;
              return (
                <span className="crumbs-part" key={`${item.href}-${item.label}`}>
                  {index > 0 ? <span className="crumb-slash" aria-hidden="true">/</span> : null}
                  {isLast ? <strong>{item.label}</strong> : <Link href={item.href}>{item.label}</Link>}
                </span>
              );
            })}
          </nav>
          <div className="top-actions">
            <button
              className="btn btn-icon mobile-nav-toggle"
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
        </header>

        <main className="content" id="workspace-content" tabIndex={-1} ref={mainRef}>
          <PendingPlanNav.Provider value={setPendingPlanPath}>{children}</PendingPlanNav.Provider>
        </main>
      </div>
    </div>
  );
}
