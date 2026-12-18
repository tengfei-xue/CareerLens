"use client";

import Link from "next/link";
import { Button } from "../ui/shadcn";
import { ErrorNotice, Skeleton } from "../ui/states";
import { goalSubject } from "../../lib/goal-label";
import { homeMonthDay, type HomeReport, type HomeOverview } from "../../lib/home-workspace";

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
    <section aria-labelledby="home-reports-title" className="min-w-0">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 id="home-reports-title" className="m-0 text-20 font-(--weight-section) tracking-[-0.015em] text-ink">
          最近报告
        </h2>
        <Link
          className="inline-flex min-h-7 items-center gap-1 text-14 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline"
          href="/results"
        >
          全部报告<span aria-hidden="true">→</span>
        </Link>
      </div>

      {reports.length ? (
        <ul className="m-0 mt-2 list-none p-0">
          {reports.map((report) => (
            <li key={report.key} className="border-b border-line-subtle">
              <Link
                href="/results"
                className="flex min-w-0 items-center justify-between gap-x-6 gap-y-2 py-3.5 no-underline transition-colors hover:bg-surface-row"
              >
                <span className="flex min-w-0 items-baseline gap-x-3">
                  <span className="min-w-0 truncate text-15 font-(--weight-section) text-ink">{report.title}</span>
                  <span className="flex-none text-13 tabular-nums text-ink-muted">
                    {homeMonthDay(report.date)}
                  </span>
                  {/* 一行最多一个状态：只说明这份报告能不能读。 */}
                  {report.partial ? (
                    <span className="flex-none text-13 text-warning">部分完成</span>
                  ) : (
                    <span className="inline-flex flex-none items-center gap-1.5 text-13 text-ink-secondary">
                      <span aria-hidden="true" className="size-1.5 rounded-full bg-success" />
                      已完成
                    </span>
                  )}
                </span>
                <span className="flex-none text-14 font-(--weight-control) text-action-text">
                  查看报告<span aria-hidden="true">→</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      ) : null}

      {!reports.length && !loading && !failed ? (
        <div className="mt-2 flex min-w-0 flex-wrap items-center justify-between gap-x-6 gap-y-3 py-5">
          <p className="m-0 text-14 text-ink-secondary">还没有可读的面试报告。完成一次准备后，报告和引用依据会出现在这里。</p>
          <Link
            className="inline-flex min-h-7 items-center text-14 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline"
            href="/research/new"
          >
            开始准备
          </Link>
        </div>
      ) : null}

      {!reports.length && loading ? (
        <div role="status" aria-live="polite" aria-label="正在读取最近报告" className="mt-2 grid gap-2.5 py-5">
          <Skeleton className="h-4 w-[48%]" />
          <Skeleton className="h-3.5 w-[28%]" />
        </div>
      ) : null}

      {!reports.length && !loading && failed ? (
        <ErrorNotice actions={<Button variant="secondary" size="sm" type="button" onClick={onRetry}>重新读取</Button>}>
          最近报告没有读取成功。
        </ErrorNotice>
      ) : null}

      {blocked.length ? (
        <details className="disclosure-row mt-3 min-w-0">
          <summary className="flex items-center justify-between gap-4 py-1 text-12 font-(--weight-control) text-action-text hover:text-action-hover">
            <span>没有生成报告的记录</span>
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
