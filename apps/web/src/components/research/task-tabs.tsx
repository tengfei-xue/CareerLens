"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const TABS = [
  { suffix: "", label: "任务进展" },
  { suffix: "/plan", label: "任务方案" },
  { suffix: "/report", label: "准备成果" },
  { suffix: "/sources", label: "引用出处" },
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
