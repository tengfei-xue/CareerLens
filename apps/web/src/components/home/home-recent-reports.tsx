"use client";

import Link from "next/link";
import { ArrowRight, ChevronRight, FileText } from "lucide-react";
import { Button } from "../ui/shadcn";
import { ErrorNotice, Skeleton } from "../ui/states";
import { goalSubject } from "../../lib/goal-label";
import { homeMonthDay, type HomeReport, type HomeOverview } from "../../lib/home-workspace";
import { ICON, SURFACE_CARD } from "./home-surface";

/* 「最近报告」只放真正可读的报告；失败或还没生成报告的记录收在折叠行里，
   不混进这份列表。每行只留岗位名、日期和一个状态，其余信息不占位。 */
export default function HomeRecentReports({
  reports,
  blocked,
  loading,
  failed,
  onRetry,
}: {
  reports: HomeReport[];
  blocked: HomeOverview["blocked"];
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
}) {
  return (
    <section aria-labelledby="home-reports-title" className={`${SURFACE_CARD} min-w-0 overflow-hidden`}>
      <div className="flex items-center justify-between gap-2 border-b border-slate-900/[0.06] px-5 py-3.5">
        <h2 id="home-reports-title" className="flex items-center gap-2 text-[14px] font-semibold tracking-tight text-slate-900">
          <FileText className={`${ICON} text-slate-500`} />
          最近报告
        </h2>
        <Link
          className="inline-flex items-center gap-1 text-[12px] font-medium text-slate-500 no-underline transition-colors hover:text-[#0066ff]"
          href="/results"
        >
          全部报告
          <ArrowRight className="size-3" />
        </Link>
      </div>

      {reports.length ? (
        <ul className="m-0 list-none divide-y divide-slate-900/[0.05] p-0">
          {reports.map((report) => (
            <li key={report.key}>
              <Link
                href="/results"
                className="group flex min-w-0 items-center justify-between gap-3 px-5 py-3.5 text-left no-underline transition-colors hover:bg-slate-50/90"
              >
                <span className="min-w-0">
                  <span className="block truncate text-[13.5px] font-medium text-slate-900 transition-colors group-hover:text-[#0066ff]">
                    {report.title}
                  </span>
                  <span className="mt-0.5 flex items-center gap-2 text-[11.5px] text-slate-500 tabular-nums">
                    <span>{homeMonthDay(report.date)}</span>
                    <span aria-hidden="true" className="text-slate-300">·</span>
                    {/* 一行最多一个状态：只说明这份报告能不能读。 */}
                    {report.partial ? (
                      <span className="font-medium text-amber-600">部分完成</span>
                    ) : (
                      <span className="inline-flex items-center gap-1 font-medium text-emerald-600">
                        <span aria-hidden="true" className="size-1.5 rounded-full bg-emerald-500" />
                        已完成
                      </span>
                    )}
                  </span>
                </span>
                <span className="inline-flex shrink-0 items-center gap-0.5 text-[12px] font-medium text-slate-400 transition-colors group-hover:text-[#0066ff]">
                  查看
                  <ChevronRight className="size-3.5" />
                </span>
              </Link>
            </li>
          ))}
        </ul>
      ) : null}

      {!reports.length && !loading && !failed ? (
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-6 gap-y-3 p-5">
          <p className="m-0 text-[13px] text-slate-600">还没有可读的准备报告。完成一次准备后，报告和引用依据会出现在这里。</p>
          <Link
            className="inline-flex items-center gap-1 text-[12.5px] font-medium text-[#0066ff] no-underline transition-colors hover:text-[#0052cc]"
            href="/research/new"
          >
            开始准备
            <ArrowRight className="size-3.5" />
          </Link>
        </div>
      ) : null}

      {!reports.length && loading ? (
        <div role="status" aria-live="polite" aria-label="正在读取最近报告" className="grid gap-2.5 p-5">
          <Skeleton className="h-4 w-[48%]" />
          <Skeleton className="h-3.5 w-[28%]" />
        </div>
      ) : null}

      {!reports.length && !loading && failed ? (
        <div className="px-5 pb-2">
          <ErrorNotice actions={<Button variant="secondary" size="sm" type="button" onClick={onRetry}>重新读取</Button>}>
            最近报告没有读取成功。
          </ErrorNotice>
        </div>
      ) : null}

      {blocked.length ? (
        <details className="disclosure-row min-w-0 border-t border-slate-900/[0.06] px-5">
          <summary className="flex items-center justify-between gap-4 py-1 text-12 font-(--weight-control) text-action-text hover:text-action-hover">
            <span>没有生成准备报告的记录</span>
            <span className="tabular-nums">{blocked.length} 项</span>
          </summary>
          <ul className="m-0 list-none p-0">
            {blocked.slice(0, 3).map((row) => (
              <li key={row.task_id} className="flex min-w-0 items-center gap-4 border-b border-line-quiet py-2.5">
                <span className="min-w-0 flex-1 truncate text-13 text-ink-secondary">{goalSubject(row.goal)}</span>
                <Link
                  className="flex-none text-12 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline"
                  href={`/research/${row.task_id}/recovery`}
                >
                  查看原因
                </Link>
              </li>
            ))}
            <li className="py-2.5">
              <Link
                className="text-12 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline"
                href="/research/history"
              >
                去准备记录查看全部
              </Link>
            </li>
          </ul>
        </details>
      ) : null}
    </section>
  );
}
