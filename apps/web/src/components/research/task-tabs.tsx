"use client";

import { usePathname } from "next/navigation";
import { taskResultNavigation } from "../../lib/task-workspace";
import Link from "./task-history-link";

const TABS = [
  { suffix: "", label: "任务进展" },
  { suffix: "/plan", label: "任务方案" },
  { suffix: "/report", label: "准备成果" },
  { suffix: "/sources", label: "相关资料" },
];

export default function TaskTabs({ taskId, reportAvailable = false, className = "" }: { taskId: string; reportAvailable?: boolean; className?: string }) {
  const pathname = usePathname() ?? "";
  return (
    <nav className={`mb-4 flex items-center gap-5 border-b border-line-quiet ${className}`} aria-label="任务内导航">
      {TABS.map((tab) => {
        const href = `/research/${taskId}${tab.suffix}`;
        const current = tab.suffix === "" ? pathname === `/research/${taskId}` : pathname === href;
        const resultTab = tab.suffix === "/report" || tab.suffix === "/sources";
        const access = taskResultNavigation(reportAvailable);
        if (resultTab && access.disabled && !current) return <span key={tab.suffix} className="-mb-px inline-flex h-9 items-center justify-center border-b-2 border-transparent text-13 text-ink-muted opacity-60"
          aria-disabled="true" title={access.reason}>{tab.label}</span>;
        return (
          <Link key={tab.suffix || "run"} className={`-mb-px inline-flex h-9 items-center justify-center border-b-2 text-13 no-underline transition-colors ${current ? "border-ink font-(--weight-section) text-ink" : "border-transparent text-ink-muted hover:text-ink"}`} href={href} aria-current={current ? "page" : undefined}>
            {tab.label}
          </Link>
        );
      })}
    </nav>
  );
}
