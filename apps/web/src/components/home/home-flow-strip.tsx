"use client";

import Link from "next/link";
import Icon from "../ui/icon";
import { cn } from "../ui/lib/utils";
import type { HomeProgressItem, HomeStep } from "../../lib/home-workspace";
import { spaceActivatesLink } from "./space-activates-link";

/* 新用户引导：五步横排成一行，只把当前唯一要做的那一步标出来，其余一律弱化。
   不套底色、不画圆圈，整项可点。 */
export default function HomeFlowStrip({ steps }: { steps: HomeStep[] }) {
  if (!steps.length) return null;
  return (
    <nav aria-label="求职流程" className="min-w-0">
      <ol className="m-0 flex list-none flex-wrap items-center gap-x-2 gap-y-1 p-0">
        {steps.map((step, index) => (
          <li key={step.key} className="flex min-w-0 items-center gap-x-2">
            <Link
              href={step.href}
              aria-current={step.current ? "step" : undefined}
              onKeyDown={spaceActivatesLink}
              className={cn(
                "inline-flex min-h-(--control-h-inline) min-w-0 items-center gap-1.5 text-13 no-underline transition-colors",
                step.current
                  ? "font-(--weight-section) text-action-text"
                  : "text-ink-muted hover:text-action-hover",
              )}
            >
              {/* 当前步骤用一个小蓝点定位，其余步骤只有序号和名字。 */}
              {step.current ? <span aria-hidden="true" className="size-1.5 flex-none rounded-full bg-action" /> : null}
              <span className="truncate">
                <span aria-hidden="true" className="tabular-nums">{index + 1}</span>
                {" "}
                {step.label}
              </span>
              <span className="sr-only">
                {step.status === "done" ? "（已完成）" : step.current ? "（当前步骤）" : step.status === "todo" ? "（未开始）" : "（状态未读取）"}
              </span>
            </Link>
            {index < steps.length - 1 ? <Icon name="chevron" size={13} className="flex-none text-line" /> : null}
          </li>
        ))}
      </ol>
    </nav>
  );
}

/* 老用户进度摘要：一行纯文本，说明手里已经有什么。每一项都是入口，
   平时是灰字，悬停或聚焦才变蓝；不占高度，把首屏第一眼让给「今天要做什么」。 */
export function HomeProgressSummary({ items }: { items: HomeProgressItem[] }) {
  if (!items.length) return null;
  return (
    <p className="m-0 flex flex-wrap items-center gap-x-2 gap-y-1 text-13 text-ink-muted">
      {items.map((item, index) => (
        <span key={item.key} className="inline-flex min-w-0 items-center gap-x-2">
          {index > 0 ? <span aria-hidden="true">·</span> : null}
          <Link
            href={item.href}
            onKeyDown={spaceActivatesLink}
            className="inline-flex min-h-(--control-h-inline) items-center text-ink-muted no-underline transition-colors hover:text-action-hover"
          >
            {item.label}
          </Link>
        </span>
      ))}
    </p>
  );
}
