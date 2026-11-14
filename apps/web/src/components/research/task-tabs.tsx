"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const TABS = [
  { suffix: "", label: "研究进展" },
  { suffix: "/plan", label: "研究计划" },
  { suffix: "/report", label: "研究报告" },
  { suffix: "/sources", label: "研究资料" },
];

export default function TaskTabs({ taskId }: { taskId: string }) {
  const pathname = usePathname() ?? "";
  return (
    <nav className="tabs" aria-label="任务内导航">
      {TABS.map((tab) => {
        const href = `/research/${taskId}${tab.suffix}`;
        const current = tab.suffix === "" ? pathname === `/research/${taskId}` : pathname === href;
        return (
          <Link key={tab.suffix || "run"} className="tab" href={href} aria-current={current ? "page" : undefined}>
            {tab.label}
          </Link>
        );
      })}
    </nav>
  );
}
