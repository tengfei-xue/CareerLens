"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { clearSessionProfilePlanId, clearSessionTaskId } from "../lib/task-session";

const links = [
  { href: "/", label: "工作台" },
  { href: "/research/new", label: "新建研究" },
  { href: "/memory", label: "背景资料" },
];

export default function SiteHeader() {
  const pathname = usePathname();
  const startNew = () => {
    clearSessionTaskId();
    clearSessionProfilePlanId();
  };
  return <header className="site-header">
    <Link className="brand" href="/">CR <i>/</i> PERSONAL AGENT</Link>
    <nav aria-label="主导航">
      {links.map((link) => {
        const active = link.href === "/" ? pathname === "/" : pathname === link.href;
        return <Link key={link.href} href={link.href} aria-current={active ? "page" : undefined}
          onClick={link.href === "/research/new" ? startNew : undefined}>{link.label}</Link>;
      })}
    </nav>
    <span className="local-mark">本地研究</span>
  </header>;
}
