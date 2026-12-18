"use client";

import Link from "next/link";
import Icon from "../ui/icon";
import { cn } from "../ui/lib/utils";
import type { HomeStep } from "../../lib/home-workspace";
import { spaceActivatesLink } from "./space-activates-link";

/* 五步流程条：每个步骤整项可点，按真实数据标出已完成、当前和未开始。
   老用户前几步都完成时只占一行，不抢首屏焦点。 */
export default function HomeFlowStrip({ steps }: { steps: HomeStep[] }) {
  if (!steps.length) return null;
  return (
    <nav aria-label="求职流程" className="min-w-0 rounded-card bg-paper px-2 py-1">
      <ol className="m-0 flex list-none flex-wrap items-center gap-x-1 gap-y-1 p-0">
        {steps.map((step, index) => (
          <li key={step.key} className="flex min-w-0 items-center gap-x-1">
            <Link
              href={step.href}
              aria-current={step.current ? "step" : undefined}
              onKeyDown={spaceActivatesLink}
              className={cn(
                "flex min-h-11 min-w-0 items-center gap-2.5 rounded-control px-3 py-2 no-underline transition-colors hover:bg-surface-row",
                step.current && "bg-action-tint",
              )}
            >
              {/* 三种状态靠形状区分，不只靠颜色：已完成打勾，当前步骤实心编号，
                  之后未开始的步骤空心描边，读不到状态的步骤用虚线描边。 */}
              <span
                aria-hidden="true"
                className={cn(
                  "grid size-6 flex-none place-items-center rounded-full text-12 font-(--weight-section) tabular-nums",
                  step.status === "done" && "bg-surface-muted text-ink-secondary",
                  step.current && "bg-action text-white",
                  step.status === "todo" && !step.current && "border border-line-strong bg-paper text-ink-muted",
                  step.status === "unknown" && "border border-dashed border-line-strong bg-paper text-ink-muted",
                )}
              >
                {step.status === "done" ? <Icon name="check" size={13} /> : index + 1}
              </span>
              <span className="min-w-0">
                <span className="flex min-w-0 items-center gap-1.5">
                  <span className="truncate text-14 font-(--weight-control) text-ink">{step.label}</span>
                  <span className="sr-only">
                    {step.status === "done" ? "（已完成）" : step.current ? "（当前步骤）" : step.status === "todo" ? "（未开始）" : "（状态未读取）"}
                  </span>
                </span>
                <span
                  className={cn(
                    "block truncate text-12",
                    step.current ? "font-(--weight-control) text-ink-secondary" : "text-ink-muted",
                  )}
                >
                  {step.detail}
                </span>
              </span>
            </Link>
            {index < steps.length - 1 ? <Icon name="chevron" size={14} className="flex-none text-line-strong" /> : null}
          </li>
        ))}
      </ol>
    </nav>
  );
}
