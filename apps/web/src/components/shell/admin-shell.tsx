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
    <a className="absolute left-4 -top-15 z-40 rounded-control border border-action bg-paper px-3 py-2 text-13 font-(--weight-control) text-action transition-[top] duration-120 focus:top-3" href="#workspace-content">跳到主要内容</a>
    <aside className="fixed inset-y-0 left-0 z-20 flex w-(--rail-width) flex-col bg-sidebar px-3 py-6 text-sidebar-ink max-lg:w-(--rail-width-compact) max-lg:items-center max-lg:px-2 max-lg:py-4 max-md:hidden" aria-label="管理员侧栏">
      <Link className="flex flex-col px-4 text-sidebar-ink no-underline max-lg:px-0" href="/admin/operations"><strong className="text-32 leading-[1.2] tracking-[-0.04em]">CR</strong><span className="mt-2 text-12 text-sidebar-muted max-lg:hidden">ADMIN CONSOLE</span></Link>
      <p className="mx-4 mb-3 mt-10 text-12 text-sidebar-muted max-lg:hidden">系统管理</p><nav className="flex flex-col gap-1 w-full" aria-label="管理员导航">{links}</nav>
      <Link className="mx-3 mt-auto flex items-center gap-2 border-t border-sidebar-hover py-5 pb-0 pl-0 pr-0 text-14 text-sidebar-muted no-underline max-lg:hidden" href="/"><Icon name="arrowLeft" size={17} />返回个人工作区</Link>
    </aside>
    <div className="ml-(--rail-width) flex min-h-screen flex-col max-lg:ml-(--rail-width-compact) max-md:ml-0"><header className="sticky top-0 z-10 flex min-h-(--topbar-height) items-center justify-between gap-5 border-b border-line-quiet bg-surface-topbar px-(--content-pad) max-md:mx-4 max-md:gap-2 max-md:px-0">
      <details className="relative hidden max-md:block" ref={mobile}>
        <summary aria-label="管理员导航菜单" className="flex cursor-pointer list-none items-center gap-2 py-2 outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25 [&::-webkit-details-marker]:hidden"><Icon name="menu" />导航</summary>
        <nav className="absolute left-0 top-full z-25 w-55 rounded-control bg-sidebar p-2 text-sidebar-ink shadow-(--shadow-float)" aria-label="管理员移动导航">{links}<Link className="flex min-h-(--touch-min) items-center gap-3 rounded-control px-2 py-2 no-underline hover:bg-sidebar-hover" href="/">返回个人工作区</Link></nav>
      </details>
      <div className="flex items-center gap-2 text-14 max-md:gap-1 max-md:text-12"><Link className="text-inherit no-underline max-md:hidden" href="/admin/operations">管理员控制台</Link><span className="text-ink-muted max-md:hidden" aria-hidden="true">/</span><span>{current}</span></div>
      <span className="text-13 text-ink-secondary max-md:hidden">当前工作区</span>
    </header><main className="mx-auto flex w-full max-w-(--measure-admin-page) flex-col px-(--content-pad) pb-12 pt-6 max-lg:px-6 max-md:px-3 max-md:pb-8 max-md:pt-3" id="workspace-content" tabIndex={-1}>
      <div className="flex flex-col rounded-[10px] border border-line bg-paper px-8 pb-9 pt-7 shadow-[0_1px_2px_rgb(20_23_26/4%)] max-md:rounded-none max-md:border-0 max-md:px-4 max-md:pb-6 max-md:pt-5 max-md:shadow-none">{children}</div>
    </main></div>
  </div>;
}
