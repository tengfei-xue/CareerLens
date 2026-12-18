"use client";

import Link from "next/link";
import { Button } from "../ui/shadcn";
import { Skeleton } from "../ui/states";
import type { NextAction } from "../../lib/home-workspace";

/* 「下一步」只聚焦当前优先级最高的一件事。数据读不到时如实显示读取失败，
   不拿一个可能已经完成的步骤来顶替。 */
export default function HomeNextAction({
  action,
  loading,
  failed,
  onRetry,
}: {
  action: NextAction | null;
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
}) {
  return (
    <section
      aria-labelledby="home-next-title"
      className="flex min-w-0 flex-col rounded-card bg-paper p-6"
    >
      <p className="m-0 text-12 font-(--weight-control) tracking-[0.04em] text-ink-muted">下一步</p>
      {action ? (
        <>
          {action.tag ? (
            <span className="mt-3 inline-flex w-fit items-center gap-1.5 rounded-tag bg-warning-tint px-2 py-1 text-12 font-semibold text-warning">
              <span aria-hidden="true" className="size-1.5 rounded-full bg-current" />
              {action.tag}
            </span>
          ) : null}
          <h2
            id="home-next-title"
            className="m-0 mt-3 text-22 leading-[1.3] font-(--weight-section) tracking-[-0.015em] text-ink [overflow-wrap:anywhere]"
          >
            {action.title}
          </h2>
          {action.meta ? <p className="m-0 mt-1.5 text-13 tabular-nums text-ink-muted">{action.meta}</p> : null}
          <p className="m-0 mt-2 max-w-[52ch] text-14 leading-[1.6] text-ink-secondary">{action.note}</p>
          <div className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-3">
            <Button asChild>
              <Link href={action.primary.href}>{action.primary.label}</Link>
            </Button>
            {action.secondary ? (
              <Link
                className="inline-flex min-h-7 items-center text-14 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline"
                href={action.secondary.href}
              >
                {action.secondary.label}
              </Link>
            ) : null}
          </div>
          {action.more > 0 ? (
            <p className="m-0 mt-4 border-t border-line-quiet pt-3 text-12 text-ink-muted">
              另有 {action.more} 项待处理，
              <Link className="text-action-text no-underline hover:underline" href="/research/history">
                去准备记录查看
              </Link>
              。
            </p>
          ) : null}
        </>
      ) : null}
      {!action && loading ? (
        <div role="status" aria-live="polite" aria-label="正在读取下一步" className="mt-3 grid gap-2.5">
          <Skeleton className="h-6 w-[56%]" />
          <Skeleton className="h-3.5 w-[34%]" />
          <Skeleton className="h-3.5 w-[72%]" />
          <Skeleton className="mt-2 h-9 w-32" />
        </div>
      ) : null}
      {!action && !loading && failed ? (
        <div role="alert" className="mt-3">
          <h2 id="home-next-title" className="m-0 text-17 font-(--weight-section) text-ink">
            下一步暂时读不到
          </h2>
          <p className="m-0 mt-1.5 text-13 leading-[1.6] text-ink-secondary">
            准备任务或练习安排没有读取成功，其他区块不受影响。
          </p>
          <Button variant="secondary" size="sm" className="mt-4" type="button" onClick={onRetry}>
            重新读取
          </Button>
        </div>
      ) : null}
    </section>
  );
}
