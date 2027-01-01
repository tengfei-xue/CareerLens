"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import Icon from "../ui/icon";
import { cn } from "../ui/lib/utils";
import TaskReminders from "./task-reminders";
import PrimaryNav from "./primary-nav";
import AccountMenu from "./account-menu";
import AuthGate, { GateErrorPanel, SignedOutPanel, useWorkspaceGate } from "./auth-gate";
import AdminShell from "./admin-shell";
import { PendingPlanNav } from "./pending-plan-nav";
import { getBreadcrumb } from "./breadcrumb";
import { isListQueryOwned, listQueryKey, shouldForgetListQuery } from "../../lib/list-return";

/* 顶级入口已在侧栏常驻，设置页还自带子导航；这两类父级不必再重复一行返回入口。 */
const NO_TRAIL_PARENTS = new Set(["/", "/settings", "/sources"]);

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? "/";
  if (pathname === "/auth") return <>{children}</>;
  return <WorkspaceShell pathname={pathname}>{children}</WorkspaceShell>;
}

function WorkspaceShell({ children, pathname }: { children: React.ReactNode; pathname: string }) {
  /* 首页、我的背景、目标岗位、岗位匹配与开始准备使用浅冷灰画布。
     我的资料是白底平面文档流：画布与内容同色，只靠 1px 细线与留白分层，不套卡片。 */
  const isHome = pathname === "/" || pathname === "/profile" || pathname === "/roles" || pathname === "/diagnostics";
  const isPreparationStart = pathname === "/research/new";
  const isTaskWorkspace = /^\/research\/[^/]+$/.test(pathname);
  const isSources = pathname === "/sources" || pathname.startsWith("/sources/");
  const [gate, recheckGate] = useWorkspaceGate();
  const breadcrumb = pathname === "/" ? [] : getBreadcrumb(pathname);
  const [navOpen, setNavOpen] = useState(false);
  const [pendingPlanPath, setPendingPlanPath] = useState<string | null>(null);
  /* 列表页把自己的筛选状态写在地址栏里；返回入口必须带上它，
     否则用户点进详情再回来，看到的是一份被清空筛选的列表。
     用 sessionStorage 记下每个列表页最近一次的查询串，返回时拼回去。 */
  // 侧栏已经标出当前位置；只有父级不是常驻顶级入口的二级页面，才需要返回上级的入口。
  const trail = breadcrumb.length > 1 && !NO_TRAIL_PARENTS.has(breadcrumb[0]!.href) ? breadcrumb.slice(0, -1) : [];
  const parentHref = trail.length ? trail[trail.length - 1]!.href : null;
  const [returnQuery, setReturnQuery] = useState("");
  const restored = useRef(false);
  /* 离开列表页前记下位置：只挂在点击事件上，不在每次滚动时写存储。 */
  useEffect(() => {
    const remember = (event: MouseEvent) => {
      const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
      if (!link || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      try { window.sessionStorage.setItem(`careerlens:list-query:${pathname}:scroll`, String(Math.round(window.scrollY))); }
      catch { /* 存储不可用时返回入口只能回到列表顶部 */ }
    };
    document.addEventListener("click", remember, true);
    return () => document.removeEventListener("click", remember, true);
  }, [pathname]);
  useEffect(() => {
    const search = window.location.search;
    const key = listQueryKey;
    try {
      // 只有列表页自己的查询串才算数；详情页可能带 ?from=… 之类的参数，
      // 记下来会让返回入口带上一个用户没选过的筛选。
      // 记下当前页的查询串；列表页自己改地址栏时由页面自己同步（见 rememberListQuery）。
      if (search && parentHref !== pathname) window.sessionStorage.setItem(key(pathname), search);
      else if (shouldForgetListQuery(pathname, search, parentHref, isListQueryOwned(pathname))) {
        window.sessionStorage.removeItem(key(pathname));
      }
      setReturnQuery(parentHref ? window.sessionStorage.getItem(key(parentHref)) ?? "" : "");
    } catch {
      setReturnQuery("");
    }
  }, [pathname, parentHref]);
  /* 浏览器后退自己会恢复滚动位置；只有点「返回」链接进来时，
     才由我们把用户放回离开时的位置。 */
  useEffect(() => {
    if (!parentHref || restored.current) return;
    restored.current = true;
    const nav = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined;
    if (nav?.type === "back_forward") return;
    try {
      const saved = window.sessionStorage.getItem(`careerlens:list-query:${parentHref}:scroll`);
      if (!saved) return;
      const top = Number(saved);
      if (!Number.isFinite(top) || top <= 0) return;
      // 列表是异步读取的，等内容出来再滚，否则滚到的是一个空页面。
      const timer = window.setInterval(() => {
        if (document.querySelector("main ul li")) { window.scrollTo(0, top); window.clearInterval(timer); }
      }, 150);
      window.setTimeout(() => window.clearInterval(timer), 8000);
    } catch { /* 存储不可用时不恢复滚动 */ }
  }, [parentHref]);
  const returnHref = parentHref && returnQuery ? parentHref + returnQuery : parentHref ?? "/";

  useEffect(() => {
    setNavOpen(false);
  }, [pathname]);

  /* 弹出式菜单（管理、更多、添加资料、导出）原先只能再点一次标题才收起：
     按 Esc 没反应，点菜单外面也没反应，菜单会一直盖在页面上。
     只处理弹出层：子元素是绝对定位的 details 才是菜单，行内展开（查看具体做法、
     历史版本）保持浏览器默认行为，不受影响。 */
  useEffect(() => {
    const popupOf = (details: Element) =>
      [...details.children].find((child) => child instanceof HTMLElement && getComputedStyle(child).position === "absolute");
    const openMenus = () => [...document.querySelectorAll("details[open]")].filter((details) => popupOf(details));
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      for (const details of openMenus()) {
        details.removeAttribute("open");
        details.querySelector("summary")?.focus();
      }
    };
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target instanceof Node ? event.target : null;
      for (const details of openMenus()) {
        if (target && details.contains(target)) continue;
        details.removeAttribute("open");
      }
    };
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onPointerDown, true);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onPointerDown, true);
    };
  }, []);

  if (pathname === "/admin" || pathname.startsWith("/admin/")) return <AuthGate><AdminShell>{children}</AdminShell></AuthGate>;

  /* 未登录时内容区整块换成登录入口，侧栏里那些入口点了也只会再回到这页。
     这时把导航一起收起来，页面只留一件事：登录。 */
  if (gate === "signed_out") return (
    <main className="grid min-h-screen place-items-center bg-canvas px-6 py-16" id="workspace-content" tabIndex={-1}>
      <div className="w-full max-w-[520px]">
        <div className="flex items-center gap-2.5">
          <span className="grid size-8 place-items-center rounded-[9px] bg-action text-12 font-semibold tracking-tight text-white" aria-hidden="true">CL</span>
          <span className="text-14 font-(--weight-section) text-ink">CareerLens 面试准备</span>
        </div>
        <div className="mt-8"><SignedOutPanel /></div>
      </div>
    </main>
  );

  return (
    <div className="min-h-screen md:grid md:grid-cols-[var(--rail-width)_minmax(0,1fr)] md:gap-0">
      <a className="absolute left-4 -top-15 z-40 rounded-control border border-action bg-paper px-3 py-2 text-13 font-(--weight-control) text-action-text transition-[top] duration-120 focus:top-3" href="#workspace-content">
        跳到主要内容
      </a>

      <div className="relative isolate z-20 bg-sidebar max-md:contents">
      <aside className="sticky top-0 flex h-screen w-full flex-col overflow-hidden bg-sidebar px-4 pb-4 pt-5 text-sidebar-ink [@media(max-height:800px)]:pb-3 [@media(max-height:800px)]:pt-4 max-md:fixed max-md:inset-x-0 max-md:top-(--topbar-height) max-md:z-30 max-md:h-auto max-md:max-h-[calc(100vh-var(--topbar-height))] max-md:hidden max-md:data-[open=true]:flex max-md:items-start max-md:border-b max-md:border-sidebar-line max-md:px-4 max-md:pb-5 max-md:pt-3 max-md:shadow-(--shadow-float)" id="workspace-rail" data-open={navOpen ? "true" : "false"} aria-label="工作区侧栏">
        <Link className="mb-5 flex min-h-10 flex-none items-center gap-2.5 px-1 no-underline [@media(max-height:800px)]:mb-3 max-md:justify-start" href="/">
          <span className="grid size-8 flex-none place-items-center rounded-control bg-action text-[12px] font-semibold tracking-tight text-white">CL</span>
          <span className="flex min-w-0 flex-col leading-[1.2]">
            <span className="block whitespace-nowrap text-15 font-(--weight-section) text-ink">CareerLens</span>
            <span className="block whitespace-nowrap text-11 text-sidebar-muted">面试准备</span>
          </span>
        </Link>
        <PrimaryNav pathname={pathname} pendingPlanPath={pendingPlanPath} onNavigate={() => setNavOpen(false)} />
        <div className="mt-3 flex flex-none items-center justify-between gap-2 border-t border-sidebar-line pt-3 [@media(max-height:800px)]:mt-2 [@media(max-height:800px)]:pt-2">
          <AccountMenu compact />
        </div>
      </aside>
      </div>

      <div className="flex min-h-screen min-w-0 flex-col bg-canvas">
        <header className="sticky top-0 z-10 flex h-(--topbar-height) items-center justify-between gap-4 border-b border-line-quiet bg-surface-topbar px-4 backdrop-blur-md md:hidden">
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

        <main className={cn("flex min-h-screen w-full flex-col outline-none focus:outline-none", isHome || isPreparationStart || isTaskWorkspace ? "bg-[#f5f6f8]" : isSources ? "bg-white" : "bg-canvas")} id="workspace-content" tabIndex={-1}>
          <div
            className={cn(
              "mx-auto flex w-full flex-1 flex-col px-(--content-pad) pb-16 pt-10 max-md:px-5 max-md:pb-10 max-md:pt-5",
              isPreparationStart || isTaskWorkspace ? "max-w-[780px] pt-8 pb-16 max-md:pt-5"
              : isHome
                ? pathname === "/roles" || pathname === "/diagnostics" ? "max-w-[1260px]" : "max-w-[1200px]"
                : isSources ? "max-w-[960px] pt-8 pb-[72px]"
                : "max-w-(--content-max)",
            )}
          >
            {trail.length ? (
              <nav className="mb-4 min-w-0 text-13 text-ink-muted" aria-label="页面路径">
                {/* 纯文字链接只有 20px 高，离 WCAG 2.5.8 的 24px 下限还差一截，
                    鼠标要点中得靠运气。给到 28px，不改变它在页面里的位置。 */}
                <Link className="inline-flex min-h-7 min-w-0 items-center gap-1.5 text-13 text-ink-muted no-underline transition-colors hover:text-action-hover" href={returnHref}>
                  <span aria-hidden="true">←</span>
                  <span className="overflow-hidden text-ellipsis whitespace-nowrap">{trail[trail.length - 1]!.label}</span>
                </Link>
              </nav>
            ) : null}
            {/* 登录确认期间外壳照常渲染，只把内容区换成状态说明；不能让整页变成空白。 */}
            {gate === "signed_in" ? <TaskReminders pathname={pathname} /> : null}
            <PendingPlanNav.Provider value={setPendingPlanPath}>
              {gate === "signed_in" ? children
                : gate === "checking" ? <p className="m-0 py-10 text-14 text-ink-secondary" role="status">正在确认登录状态…</p>
                : <GateErrorPanel onRetry={recheckGate} />}
            </PendingPlanNav.Provider>
          </div>
        </main>
      </div>
    </div>
  );
}
