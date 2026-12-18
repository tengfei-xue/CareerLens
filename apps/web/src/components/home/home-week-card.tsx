"use client";

import Link from "next/link";
import { Button } from "../ui/shadcn";
import { ErrorNotice, Skeleton } from "../ui/states";
import { cn } from "../ui/lib/utils";
import type { HomeWeek } from "../../lib/home-workspace";
import { spaceActivatesLink } from "./space-activates-link";

function dayHref(key: string): string {
  return `/preparation?view=week&date=${key}`;
}

/* 「本周安排」独立成卡：七格横向日历条，每一格都是跳到每日安排对应日期的链接。
   标题本身是进入本周视图的链接。 */
export default function HomeWeekCard({
  week,
  loading,
  failed,
  onRetry,
}: {
  week: HomeWeek | null;
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
}) {
  return (
    <section
      aria-labelledby="home-week-title"
      className="flex min-w-0 flex-col rounded-card bg-paper p-6"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 id="home-week-title" className="m-0 text-17 font-(--weight-section) tracking-[-0.01em] text-ink">
          {week ? (
            <Link
              href="/preparation?view=week"
              onKeyDown={spaceActivatesLink}
              className="text-ink no-underline hover:text-action-hover hover:underline"
            >
              本周安排
            </Link>
          ) : "本周安排"}
        </h2>
        {week ? (
          <span className="text-12 tabular-nums text-ink-muted">
            {week.count} 项 · {week.minutes} 分钟
          </span>
        ) : null}
      </div>
      {week ? (
        <ol className="m-0 mt-3 grid list-none grid-cols-7 gap-1 p-0">
          {week.days.map((day) => (
            <li key={day.key} className="min-w-0">
              <Link
                href={dayHref(day.key)}
                onKeyDown={spaceActivatesLink}
                aria-label={`周${day.label} ${day.key.slice(5).replace("-", "月")}日，${
                  day.isToday ? "今天，" : ""
                }${day.count ? `${day.count} 项，预计 ${day.minutes} 分钟` : "没有安排"}，查看当天安排`}
                title={day.count ? `${day.count} 项 · ${day.minutes} 分钟` : "没有安排"}
                className={cn(
                  "flex min-h-16 min-w-0 cursor-pointer flex-col items-center justify-center gap-0.5 rounded-control border px-1 py-2 no-underline transition-colors",
                  day.isToday
                    ? "border-action bg-action-tint hover:bg-action-tint-strong"
                    : day.count
                      ? "border-line-quiet bg-surface-soft hover:border-line hover:bg-surface-muted"
                      : "border-line-quiet bg-paper hover:border-line hover:bg-surface-row",
                )}
              >
                <span className={cn("text-12", day.isToday ? "font-(--weight-section) text-action-text" : "text-ink-muted")}>
                  {day.isToday ? "今天" : `周${day.label}`}
                </span>
                <span className="text-12 tabular-nums text-ink-secondary">{day.day}</span>
                {day.count ? (
                  <span className="text-12 font-(--weight-control) tabular-nums text-ink">{day.count} 项</span>
                ) : (
                  <span className="flex items-center gap-1 text-12 tabular-nums text-ink-muted">
                    <span aria-hidden="true" className="size-1.5 rounded-full bg-line" />
                    0
                  </span>
                )}
              </Link>
            </li>
          ))}
        </ol>
      ) : null}
      {!week && loading ? (
        <div role="status" aria-live="polite" aria-label="正在读取本周安排" className="mt-3 grid grid-cols-7 gap-1">
          {Array.from({ length: 7 }, (_, index) => (
            <Skeleton key={index} className="h-16" />
          ))}
        </div>
      ) : null}
      {week && !week.count ? (
        <p className="m-0 mt-3 border-t border-line-quiet pt-3 text-12 leading-[1.6] text-ink-muted">
          本周还没有排定练习。点任意一天可以到每日安排里安排时间。
        </p>
      ) : null}
      {!week && !loading && failed ? (
        <ErrorNotice actions={<Button variant="secondary" size="sm" type="button" onClick={onRetry}>重新读取</Button>}>
          本周安排没有读取成功。
        </ErrorNotice>
      ) : null}
    </section>
  );
}
