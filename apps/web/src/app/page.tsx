"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import Icon from "../components/ui/icon";
import StatusLabel from "../components/ui/status";
import { ErrorNotice, LoadingRegion } from "../components/ui/states";
import { fetchTaskOverview, type OverviewTask } from "../lib/task-catalog";
import ScheduleOverview from "../components/schedule-overview";
import TaskRemindersOverview from "../components/task-reminders-overview";
import LearningUpdatesOverview from "../components/learning-updates-overview";
import { Button } from "../components/ui/shadcn";

function primaryAction(row: OverviewTask): { href: string; label: string } {
  const href = `/research/${row.task_id}`;
  if (row.pending_action === "review_questions") return { href: `${href}/plan`, label: "补充准备信息" };
  if (row.pending_action === "questions") return { href, label: "补充准备信息" };
  if (row.pending_action === "confirmation") return { href: `${href}/plan`, label: "确认任务方案" };
  if (row.report_available && (row.status === "succeeded" || row.status === "partial")) {
    return { href: `${href}/report`, label: "查看准备成果" };
  }
  if (["failed", "cancelled", "paused", "reconciling", "retry_wait"].includes(row.status)) {
    return { href: `${href}/recovery`, label: "查看中断原因" };
  }
  return { href, label: "查看任务进展" };
}

function when(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "未记录";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function pendingLabel(row: OverviewTask): string {
  if (row.pending_action === "confirmation") return "等待确认方案";
  if (row.pending_action === "review_questions") return "等待核对补充信息";
  return "需要补充信息";
}

// 同一目标会因重复发起产生多条待办；按目标去重，只保留最近更新的一条。
function dedupeWaiting(rows: OverviewTask[], currentId: string | undefined): OverviewTask[] {
  const seen = new Set<string>();
  const out: OverviewTask[] = [];
  for (const row of [...rows].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at))) {
    if (row.task_id === currentId) continue;
    const key = row.goal.trim();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(row);
  }
  return out;
}

export default function OverviewPage() {
  const [overview, setOverview] = useState<Awaited<ReturnType<typeof fetchTaskOverview>> | null>(null);
  const [error, setError] = useState(false);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    fetchTaskOverview(controller.signal)
      .then((value) => { if (!controller.signal.aborted) setOverview(value); })
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [refresh]);

  const current = overview?.current;
  const action = current ? primaryAction(current) : null;
  const waitingAll = overview?.waiting ?? [];
  const waiting = dedupeWaiting(waitingAll, current?.task_id).slice(0, 5);
  const waitingRest = Math.max(0, dedupeWaiting(waitingAll, current?.task_id).length - waiting.length);
  const results = overview?.results ?? [];

  return (
    <div className="grid min-w-0 gap-6 *:min-w-0">
      <header className="flex min-w-0 items-start justify-between gap-6 border-b border-line pb-5">
        <div className="min-w-0">
          <h1 className="m-0 text-24 leading-[1.3] font-(--weight-title) [overflow-wrap:anywhere]">工作台</h1>
          <p className="mt-1 mb-0 max-w-[58ch] text-14 leading-normal text-ink-secondary">先处理等你决定的任务，再安排今天的准备。</p>
        </div>
        <div className="flex-none pt-1">
          <Button asChild><Link href="/research/new">新建准备</Link></Button>
        </div>
      </header>

      {error ? <ErrorNotice title="暂时无法读取准备任务" actions={
        <Button variant="secondary" type="button" onClick={() => { setError(false); setRefresh((value) => value + 1); }}>重新读取</Button>
      }>请检查连接后重试。</ErrorNotice> : null}

      {!overview && !error ? <LoadingRegion label="正在读取准备任务…" /> : null}

      {overview ? (
        <div className="grid min-w-0 gap-9">
          {current ? (
            <section className="min-w-0 rounded-card border border-line bg-paper px-6 py-5" aria-labelledby="overview-current-heading">
              <div className="flex items-start justify-between gap-8">
                <div className="min-w-0">
                  <h2 className="m-0 text-12 font-(--weight-section) tracking-[0.08em] text-ink-muted" id="overview-current-heading">当前准备</h2>
                  <h3 className="mt-2 mb-3 max-w-[46ch] text-22 leading-[1.35] font-(--weight-title) [overflow-wrap:anywhere]">{current.goal}</h3>
                  <div className="flex flex-wrap items-center gap-3">
                    <StatusLabel value={current.pending_action === "confirmation" ? "pending_confirmation" : current.status} />
                    <span className="text-12 text-ink-muted">最近更新 {when(current.updated_at)}</span>
                  </div>
                </div>
                {action ? <Button className="mt-6 flex-none" asChild><Link href={action.href}>{action.label}<Icon name="chevron" size={14} /></Link></Button> : null}
              </div>
            </section>
          ) : (
            <section className="min-w-0 rounded-card border border-dashed border-line py-10 text-center" aria-labelledby="overview-empty-heading">
              <p className="m-0 mb-1 text-16 font-(--weight-section)">还没有准备任务</p>
              <p className="mx-auto m-0 mb-4 max-w-[48ch] text-13 leading-normal text-ink-secondary">选择一个目标岗位，开始整理面试准备内容。</p>
              <Button variant="secondary" asChild><Link href="/roles">查看目标岗位<Icon name="chevron" size={14} /></Link></Button>
            </section>
          )}

          <div className="grid min-w-0 items-start gap-10 lg:grid-cols-[minmax(0,1fr)_360px]">
            <div className="grid min-w-0 gap-9">
              <section className="min-w-0" aria-labelledby="overview-schedule-heading">
                <div className="mb-3 flex items-baseline justify-between gap-4 border-b border-line pb-2">
                  <h2 className="m-0 text-16 font-(--weight-section)" id="overview-schedule-heading">接下来准备安排</h2>
                  <Link className="inline-flex items-center gap-1 text-12 font-semibold text-action no-underline" href="/preparation">查看计划<Icon name="chevron" size={13} /></Link>
                </div>
                <ScheduleOverview />
              </section>

              <section className="min-w-0" aria-labelledby="overview-results-heading">
                <div className="mb-2 flex items-baseline justify-between gap-4 border-b border-line pb-2">
                  <h2 className="m-0 text-16 font-(--weight-section)" id="overview-results-heading">最近成果</h2>
                  <Link className="inline-flex items-center gap-1 text-12 font-semibold text-action no-underline" href="/results">全部成果<Icon name="chevron" size={13} /></Link>
                </div>
                {results.length ? (
                  <table className="w-full border-collapse text-left">
                    <thead>
                      <tr className="text-12 text-ink-muted [&_th]:h-9 [&_th]:border-b [&_th]:border-line-quiet [&_th]:font-(--weight-section)]">
                        <th scope="col">准备内容</th>
                        <th scope="col" className="w-[120px]">状态</th>
                        <th scope="col" className="w-[120px] text-right">更新时间</th>
                        <th scope="col" className="w-[72px]" />
                      </tr>
                    </thead>
                    <tbody>
                      {results.map((row) => (
                        <tr key={row.task_id} className="text-13 [&_td]:border-b [&_td]:border-line-quiet [&_td]:py-3 [&_td]:align-middle">
                          <td className="pr-4"><Link className="text-ink no-underline hover:text-action hover:underline [overflow-wrap:anywhere]" href={`/research/${row.task_id}/report`}>{row.goal}</Link></td>
                          <td><StatusLabel value={row.status} /></td>
                          <td className="whitespace-nowrap text-right text-12 text-ink-muted">{when(row.updated_at).slice(0, 10)}</td>
                          <td className="text-right"><Link className="text-12 font-semibold text-action no-underline hover:underline" href={`/research/${row.task_id}/report`}>阅读</Link></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : <p className="m-0 py-4 text-12 text-ink-muted">还没有成果</p>}
              </section>
            </div>

            <aside className="grid min-w-0 gap-8 lg:border-l lg:border-line-quiet lg:pl-8" aria-label="待处理与提醒">
              <section className="min-w-0" aria-labelledby="overview-waiting-heading">
                <div className="mb-3 flex items-baseline justify-between gap-3 border-b border-line pb-2">
                  <h2 className="m-0 text-14 font-(--weight-section)" id="overview-waiting-heading">待处理</h2>
                  <span className="text-12 text-ink-muted">{waiting.length + waitingRest} 项</span>
                </div>
                {waiting.length ? (
                  <ul className="m-0 list-none divide-y divide-line-quiet p-0">
                    {waiting.map((row) => (
                      <li key={row.task_id} className="py-3">
                        <strong className="block text-13 leading-[1.45] font-(--weight-section) [overflow-wrap:anywhere]">{row.goal}</strong>
                        <div className="mt-1 flex items-center justify-between gap-3">
                          <small className="text-12 text-ink-muted">{pendingLabel(row)}</small>
                          <Link className="text-12 font-semibold text-action no-underline hover:underline" href={primaryAction(row).href}>去处理</Link>
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : <p className="m-0 py-4 text-12 text-ink-muted">没有待确认事项</p>}
                {waitingRest ? <Link className="mt-2 inline-flex items-center gap-1 text-12 font-semibold text-action no-underline" href="/research/history">还有 {waitingRest} 项，查看全部<Icon name="chevron" size={13} /></Link> : null}
              </section>

              <section className="min-w-0" aria-labelledby="overview-reminders-heading">
                <h2 className="m-0 mb-2 border-b border-line pb-2 text-14 font-(--weight-section)" id="overview-reminders-heading">提醒</h2>
                <div className="divide-y divide-line-quiet">
                  <TaskRemindersOverview />
                  <LearningUpdatesOverview />
                </div>
              </section>
            </aside>
          </div>
        </div>
      ) : null}
    </div>
  );
}
