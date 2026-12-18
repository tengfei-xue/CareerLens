"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowRight, CalendarDays } from "lucide-react";
import { Button } from "../ui/shadcn";
import { ErrorNotice, Skeleton } from "../ui/states";
import { cn } from "../ui/lib/utils";
import type { HomeWeek } from "../../lib/home-workspace";
import { ICON, SURFACE_CARD } from "./home-surface";
import { spaceActivatesLink } from "./space-activates-link";

function dayHref(key: string): string {
  return `/preparation?view=week&date=${key}`;
}

function shortDate(key: string): string {
  return key.slice(5).replace("-", "/");
}

/* 极简本周视图：没有任务的日子只留星期和日期，不写「0」；有任务的日子点一个蓝点，
   已完成的日子点绿点，今天用蓝色圆底。每一天都是独立链接，带日期参数跳进每日安排。 */
export default function HomeWeekCard({
  week,
  progress,
  loading,
  failed,
  onRetry,
}: {
  week: HomeWeek | null;
  progress: { minutes: number; completedMinutes: number; completedDays: Set<string> } | null;
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
}) {
  const todayIndex = week ? week.days.findIndex((day) => day.isToday) : -1;
  const [selected, setSelected] = useState(todayIndex < 0 ? 0 : todayIndex);
  // 本周数据换了一份（重新读取或日期跨周）就回到今天，不留一个指向旧周的选中格。
  useEffect(() => {
    if (todayIndex >= 0) setSelected(todayIndex);
  }, [week?.start, todayIndex]);
  const active = week?.days[selected] ?? null;
  return (
    <section aria-labelledby="home-week-title" className={`${SURFACE_CARD} space-y-4 p-5`}>
      <div className="flex items-center justify-between gap-2">
        <h2 id="home-week-title" className="m-0">
          <Link
            href="/preparation?view=week"
            onKeyDown={spaceActivatesLink}
            className="group flex items-center gap-2 text-[14px] font-semibold tracking-tight text-slate-900 no-underline transition-colors hover:text-[#0066ff]"
          >
            <CalendarDays className={`${ICON} text-slate-500 transition-colors group-hover:text-[#0066ff]`} />
            本周安排
          </Link>
        </h2>
        {week ? (
          <span className="text-[12px] font-medium text-slate-500 tabular-nums">
            {week.count} 项 · {week.minutes} min
          </span>
        ) : null}
      </div>

      {week ? (
        /* 只压住上边距：写成 m-0 会连 space-y-4 给的下边距一起覆盖，日历条和摘要条就贴死了。 */
        <ol className="mt-0 grid list-none grid-cols-7 gap-1 p-0" aria-label="本周日历">
          {week.days.map((day, index) => (
            <li key={day.key} className="min-w-0">
              <Link
                href={dayHref(day.key)}
                onKeyDown={spaceActivatesLink}
                onFocus={() => setSelected(index)}
                onMouseEnter={() => setSelected(index)}
                aria-label={`周${day.label} ${day.key.slice(5).replace("-", "月")}日，${
                  day.isToday ? "今天，" : ""
                }${day.count ? `${day.count} 项，预计 ${day.minutes} 分钟` : "没有安排"}，查看当天安排`}
                title={day.count ? `${day.count} 项 · ${day.minutes} 分钟` : "没有安排"}
                className={cn(
                  "flex min-w-0 cursor-pointer flex-col items-center gap-[5px] rounded-[10px] border border-transparent bg-transparent px-1 py-2 no-underline transition-colors hover:bg-[#f1f5f9]",
                  index === selected && "border-slate-900/[0.12] bg-[#f8fafc]",
                )}
              >
                <span className={cn("text-[11px] font-medium", day.isToday ? "text-[#0066ff]" : "text-slate-400")}>
                  {day.label}
                </span>
                <span
                  className={cn(
                    "grid size-7 place-items-center rounded-full text-[13px] font-semibold tabular-nums",
                    day.isToday
                      ? "bg-[#0066ff] text-white shadow-[0_2px_8px_rgba(0,102,255,0.35)]"
                      : day.count
                        ? "text-slate-900"
                        : "text-slate-500",
                  )}
                >
                  {day.day}
                </span>
                {/* 没有任务的日子不占位：有任务才点一个点，行高才不会跟着抖。 */}
                <span aria-hidden="true" className="grid size-1.5 place-items-center">
                  {day.count ? (
                    <span
                      className={cn(
                        "size-1.5 rounded-full",
                        progress?.completedDays.has(day.key) ? "bg-emerald-500" : "bg-[#0066ff]",
                      )}
                    />
                  ) : null}
                </span>
              </Link>
            </li>
          ))}
        </ol>
      ) : null}

      {active ? (
        <div className="flex items-center justify-between gap-2 rounded-xl bg-[#f8fafc] p-3 ring-1 ring-slate-900/[0.05]">
          <div className="min-w-0">
            <div className="text-[12px] font-semibold text-slate-800">
              周{active.label} {shortDate(active.key)}
              {active.isToday ? " · 今天" : ""}
            </div>
            <div className="mt-0.5 text-[11.5px] text-slate-500 tabular-nums">
              {active.count
                ? `${active.count} 项练习 · 预计 ${active.minutes} 分钟`
                : "暂无排定练习 · 可点击排入"}
            </div>
          </div>
          <Link
            href={dayHref(active.key)}
            onKeyDown={spaceActivatesLink}
            aria-label={`进入周${active.label}的安排`}
            className="grid size-7 shrink-0 place-items-center rounded-lg bg-white text-slate-500 no-underline ring-1 ring-slate-900/[0.08] transition-colors hover:text-[#0066ff] hover:ring-blue-200"
          >
            <ArrowRight className="size-3.5" />
          </Link>
        </div>
      ) : null}

      {week ? (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-[11.5px]">
            <span className="text-slate-500">本周完成进度</span>
            <span className="font-medium text-slate-700 tabular-nums">
              {progress?.completedMinutes ?? 0} / {progress?.minutes ?? week.minutes} min
            </span>
          </div>
          <div className="h-1.5 overflow-hidden rounded-full bg-slate-100">
            <div
              className="h-full rounded-full bg-[#0066ff] transition-[width] duration-300"
              style={{
                width: `${progress && progress.minutes
                  ? Math.max(4, Math.round((progress.completedMinutes / progress.minutes) * 100))
                  : 0}%`,
              }}
            />
          </div>
        </div>
      ) : null}

      {!week && loading ? (
        <div role="status" aria-live="polite" aria-label="正在读取本周安排" className="grid grid-cols-7 gap-1">
          {Array.from({ length: 7 }, (_, index) => (
            <Skeleton key={index} className="h-16 rounded-[10px]" />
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
