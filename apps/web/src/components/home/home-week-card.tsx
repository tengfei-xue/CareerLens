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

/* 极简本周视图：没有任务的日子只留星期和日期，不画空盒子、不写「0」；
   有任务的日子在日期下点一个蓝点，今天用蓝色圆底标出。每一天仍是独立链接，
   带日期参数跳进每日安排的对应日程。 */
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
      /* 与左栏行动区的首行对齐，而不是在右栏里垂直居中留出一段空档。 */
      className="flex min-w-0 flex-col lg:pt-7"
    >
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <h2 id="home-week-title" className="m-0 text-13 font-(--weight-control) text-ink-secondary">
          {week ? (
            <Link
              href="/preparation?view=week"
              onKeyDown={spaceActivatesLink}
              className="text-ink-secondary no-underline hover:text-action-hover hover:underline"
            >
              本周
            </Link>
          ) : "本周"}
        </h2>
        {week ? (
          <span className="text-13 tabular-nums text-ink-muted">
            {week.count ? `· ${week.count} 项（${week.minutes} 分钟）` : "· 还没有安排"}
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
                  "flex min-h-16 min-w-0 cursor-pointer flex-col items-center justify-center gap-1 rounded-control px-1 py-2 no-underline transition-colors",
                  day.count ? "text-ink hover:bg-surface-soft" : "text-ink-muted hover:bg-surface-soft",
                )}
              >
                <span className={cn("text-12", day.isToday ? "font-(--weight-control) text-action-text" : "text-ink-muted")}>
                  {day.label}
                </span>
                <span
                  className={cn(
                    "grid size-7 place-items-center rounded-full text-13 tabular-nums",
                    day.isToday
                      ? "bg-action font-(--weight-section) text-white"
                      : day.count
                        ? "font-(--weight-section) text-ink"
                        : "text-ink-secondary",
                  )}
                >
                  {day.day}
                </span>
                {/* 没有任务的日子不占位：有任务才点一个蓝点，行高才不会跟着抖。 */}
                <span aria-hidden="true" className="grid h-1.5 place-items-center">
                  {day.count ? <span className="size-1.5 rounded-full bg-action" /> : null}
                </span>
              </Link>
            </li>
          ))}
        </ol>
      ) : null}
      {!week && loading ? (
        <div role="status" aria-live="polite" aria-label="正在读取本周安排" className="mt-3 grid grid-cols-7 gap-1">
          {Array.from({ length: 7 }, (_, index) => (
            <Skeleton key={index} className="h-16 rounded-control" />
          ))}
        </div>
      ) : null}
      {!week && !loading && failed ? (
        <ErrorNotice actions={<Button variant="secondary" size="sm" type="button" onClick={onRetry}>重新读取</Button>}>
          本周安排没有读取成功。
        </ErrorNotice>
      ) : null}
    </section>
  );
}
