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
    aria-current={item.href === pathname ? "page" : undefined}
    onClick={() => { if (mobile.current) mobile.current.open = false; }}>
    <Icon name={item.icon} size={19} /><span>{item.label}</span></Link>);
  return <div className="admin-shell">
    <a className="skip-link" href="#workspace-content">跳到主要内容</a>
    <aside className="admin-rail" aria-label="管理员侧栏">
      <Link className="admin-brand" href="/admin/operations"><strong>CR</strong><span>ADMIN CONSOLE</span></Link>
      <p className="admin-nav-label">系统管理</p><nav className="admin-navigation" aria-label="管理员导航">{links}</nav>
      <Link className="admin-return" href="/"><Icon name="arrowLeft" size={17} />返回个人工作区</Link>
    </aside>
    <div className="admin-main"><header className="admin-topbar">
      <details className="admin-mobile-navigation" ref={mobile}>
        <summary aria-label="管理员导航菜单"><Icon name="menu" />导航</summary>
        <nav className="admin-navigation" aria-label="管理员移动导航">{links}<Link href="/">返回个人工作区</Link></nav>
      </details>
      <div className="admin-breadcrumb"><Link href="/admin/operations">管理员控制台</Link><span aria-hidden="true">/</span><span>{current}</span></div>
      <span className="admin-scope">当前工作区</span>
    </header><main className="admin-content" id="workspace-content" tabIndex={-1}>{children}</main></div>
  </div>;
}
