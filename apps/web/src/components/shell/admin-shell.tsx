"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useRef } from "react";
import Icon from "../ui/icon";

export const ADMIN_VIEWS = [
  { href: "/admin/operations", label: "运行管理", icon: "overview" },
  { href: "/admin/operations/services", label: "服务与队列", icon: "database" },
  { href: "/admin/operations/connections", label: "采集连接", icon: "external" },
  { href: "/admin/operations/exceptions", label: "异常记录", icon: "warning" },
  { href: "/admin/operations/audit", label: "访问审计", icon: "lock" },
];
export default function AdminShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const mobile = useRef<HTMLDetailsElement>(null);
  const current = ADMIN_VIEWS.find((item) => item.href === pathname)?.label ?? "运行管理";
  const links = ADMIN_VIEWS.map((item) => <Link key={item.href} href={item.href}
    className="flex min-h-(--touch-min) items-center gap-3 rounded-control px-2 py-2 text-sidebar-ink no-underline max-lg:justify-center max-lg:gap-0 max-md:justify-start max-md:gap-3 hover:bg-sidebar-hover aria-[current=page]:bg-sidebar-active aria-[current=page]:font-(--weight-section)"
    aria-current={item.href === pathname ? "page" : undefined}
    onClick={() => { if (mobile.current) mobile.current.open = false; }}>
    <Icon name={item.icon} size={19} /><span className="max-md:block">{item.label}</span></Link>);
  return <div className="min-h-screen">
    <a className="absolute left-4 -top-15 z-40 rounded-control border border-action bg-paper px-3 py-2 text-13 font-(--weight-control) text-action-text transition-[top] duration-120 focus:top-3" href="#workspace-content">跳到主要内容</a>
    <aside className="fixed inset-y-0 left-0 z-20 flex w-(--rail-width) flex-col bg-sidebar px-4 pb-4 pt-5 text-sidebar-ink max-lg:w-(--rail-width-compact) max-lg:items-center max-lg:px-2 max-lg:py-4 max-md:hidden" aria-label="管理员侧栏">
      <Link className="mb-5 flex min-h-10 flex-none items-center gap-2.5 px-1 no-underline max-lg:px-0" href="/admin/operations">
        <span className="grid size-8 flex-none place-items-center rounded-control bg-action text-[12px] font-semibold tracking-tight text-white">CL</span>
        <span className="flex min-w-0 flex-col leading-[1.2] max-lg:hidden">
          <span className="block whitespace-nowrap text-15 font-(--weight-section) text-ink">CareerLens</span>
          <span className="block whitespace-nowrap text-11 text-sidebar-muted">管理员控制台</span>
        </span>
      </Link>
      <p className="px-2.5 pb-1 text-11 font-(--weight-control) tracking-[0.04em] text-sidebar-muted max-lg:hidden">系统管理</p><nav className="flex w-full flex-col gap-px" aria-label="管理员导航">{links}</nav>
      <Link className="mx-3 mt-auto flex items-center gap-2 border-t border-sidebar-hover py-5 pb-0 pl-0 pr-0 text-14 text-sidebar-muted no-underline max-lg:hidden" href="/"><Icon name="arrowLeft" size={17} />返回个人工作区</Link>
    </aside>
    <div className="ml-(--rail-width) flex min-h-screen flex-col bg-canvas max-lg:ml-(--rail-width-compact) max-md:ml-0"><header className="sticky top-0 z-10 flex min-h-(--topbar-height) items-center justify-between gap-5 border-b border-line-quiet bg-surface-topbar px-(--content-pad) max-md:mx-4 max-md:gap-2 max-md:px-0">
      <details className="relative hidden max-md:block" ref={mobile}>
        <summary aria-label="管理员导航菜单" className="flex cursor-pointer list-none items-center gap-2 py-2 outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25 [&::-webkit-details-marker]:hidden"><Icon name="menu" />导航</summary>
        <nav className="absolute left-0 top-full z-25 w-55 rounded-control bg-sidebar p-2 text-sidebar-ink shadow-(--shadow-float)" aria-label="管理员移动导航">{links}<Link className="flex min-h-(--touch-min) items-center gap-3 rounded-control px-2 py-2 no-underline hover:bg-sidebar-hover" href="/">返回个人工作区</Link></nav>
      </details>
      <div className="flex items-center gap-2 text-14 max-md:gap-1 max-md:text-12"><Link className="text-inherit no-underline max-md:hidden" href="/admin/operations">管理员控制台</Link><span className="text-ink-muted max-md:hidden" aria-hidden="true">/</span><span>{current}</span></div>
      <span className="text-13 text-ink-secondary max-md:hidden">当前工作区</span>
    </header><main className="mx-auto flex w-full max-w-(--measure-admin-page) flex-col px-(--content-pad) pb-16 pt-10 max-lg:px-6 max-md:px-5 max-md:pb-10 max-md:pt-5" id="workspace-content" tabIndex={-1}>
      {/* 页面直接落在画布上，各面板靠色调区分；不再把整页再套一层带边框和阴影的卡片。 */}
      {children}
    </main></div>
  </div>;
}
