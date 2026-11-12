"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const links = [
  { href: "/", label: "工作台" },
  { href: "/research/new", label: "新建研究" },
  { href: "/memory", label: "背景资料" },
];

export default function SiteHeader() {
  const pathname = usePathname();
  return <header className="site-header">
    <div className="site-header-inner">
      <Link className="brand" href="/">CR 求职研究</Link>
      <nav className="site-nav" aria-label="主导航">
        {links.map((link) => <Link key={link.href} href={link.href}
          aria-current={pathname === link.href ? "page" : undefined}>{link.label}</Link>)}
      </nav>
    </div>
  </header>;
}
