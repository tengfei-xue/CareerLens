"use client";

import Link from "next/link";
import { Button, buttonVariants } from "../ui/shadcn";
import { ErrorNotice, Skeleton } from "../ui/states";
import { cn } from "../ui/lib/utils";
import { goalSubject } from "../../lib/goal-label";
import type { HomeReport, HomeOverview } from "../../lib/home-workspace";

/* 「最近报告」只放真正可读的报告；失败或还没生成报告的记录收在折叠行里，
   不混进这份列表。 */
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
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 pb-2.5">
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
        <ul className="m-0 list-none overflow-hidden rounded-card bg-paper p-0">
          {reports.map((report) => (
            <li key={report.key} className="[&+&]:border-t [&+&]:border-line-quiet">
              <Link
                href="/results"
                className="flex min-w-0 items-center justify-between gap-x-6 gap-y-2 px-6 py-3.5 no-underline transition-colors hover:bg-surface-row"
              >
                <span className="min-w-0">
                  <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
                    <span className="min-w-0 truncate text-15 text-ink">{report.title}</span>
                    {report.latest ? (
                      <span className="rounded-tag bg-surface-muted px-1.5 py-0.5 text-12 font-(--weight-control) text-ink-secondary">
                        最新
                      </span>
                    ) : null}
                    {report.versions > 1 ? (
                      <span className="rounded-tag bg-surface-muted px-1.5 py-0.5 text-12 tabular-nums text-ink-secondary">
                        共 {report.versions} 版
                      </span>
                    ) : null}
                    {report.partial ? (
                      <span className="rounded-tag bg-warning-tint px-1.5 py-0.5 text-12 font-semibold text-warning">
                        部分完成
                      </span>
                    ) : (
                      <span className="rounded-tag bg-success-tint px-1.5 py-0.5 text-12 font-semibold text-success">
                        可读报告
                      </span>
                    )}
                  </span>
                  <span className="mt-0.5 block text-12 tabular-nums text-ink-muted">生成于 {report.date}</span>
                </span>
                <span className={cn(buttonVariants({ variant: "secondary", size: "sm" }), "flex-none")}>查看报告</span>
              </Link>
            </li>
          ))}
        </ul>
      ) : null}

      {!reports.length && !loading && !failed ? (
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-6 gap-y-3 rounded-card bg-paper px-6 py-5">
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
        <div role="status" aria-live="polite" aria-label="正在读取最近报告" className="grid gap-2.5 rounded-card bg-paper px-6 py-5">
          <Skeleton className="h-4 w-[48%]" />
          <Skeleton className="h-3.5 w-[28%]" />
        </div>
      ) : null}

      {!reports.length && !loading && failed ? (
        <div className="rounded-card bg-paper px-6 py-2">
          <ErrorNotice actions={<Button variant="secondary" size="sm" type="button" onClick={onRetry}>重新读取</Button>}>
            最近报告没有读取成功。
          </ErrorNotice>
        </div>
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
