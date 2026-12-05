"use client";

import { usePathname } from "next/navigation";
import { taskResultNavigation } from "../../lib/task-workspace";
import Link from "./task-history-link";
import { segmentedGroupClass, segmentedItemClass } from "../ui/segmented";

const TABS = [
  { suffix: "", label: "任务进展" },
  { suffix: "/plan", label: "任务方案" },
  { suffix: "/report", label: "准备成果" },
  { suffix: "/sources", label: "相关资料" },
];

export default function TaskTabs({ taskId, reportAvailable = false, className = "" }: { taskId: string; reportAvailable?: boolean; className?: string }) {
  const pathname = usePathname() ?? "";
  return (
    <nav className={className} aria-label="任务内导航">
      <div className={segmentedGroupClass} role="tablist" aria-label="任务内导航">
      {TABS.map((tab) => {
        const href = `/research/${taskId}${tab.suffix}`;
        const current = tab.suffix === "" ? pathname === `/research/${taskId}` : pathname === href;
        const resultTab = tab.suffix === "/report" || tab.suffix === "/sources";
        const access = taskResultNavigation(reportAvailable);
        if (resultTab && access.disabled && !current) return <span key={tab.suffix} className={segmentedItemClass(false, "opacity-60")}
          aria-disabled="true" title={access.reason}>{tab.label}</span>;
        return (
          <Link key={tab.suffix || "run"} className={segmentedItemClass(current)} href={href} role="tab" aria-selected={current} aria-current={current ? "page" : undefined}>
            {tab.label}
          </Link>
        );
      })}
      </div>
    </nav>
  );
}
