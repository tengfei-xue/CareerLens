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
import PageHeader, { Surface, SurfaceHead } from "../components/ui/page-header";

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
  // 同一目标的旧任务也会出现在待处理里，与上方"最近一次准备"重复；按目标一并排除。
  const waitingOpen = dedupeWaiting(waitingAll, current?.task_id)
    .filter((row) => row.goal.trim() !== current?.goal.trim());
  const waiting = waitingOpen.slice(0, 5);
  const waitingRest = Math.max(0, waitingOpen.length - waiting.length);
  const results = overview?.results ?? [];
  // 重复发起会产生同名成果；列表按目标去重，保留最新一条。
  // 最近一次准备已单独占一块，成果列表里不再重复同一条。
  const recentResults = results.filter((row, index) =>
    results.findIndex((other) => other.goal.trim() === row.goal.trim()) === index
    && row.goal.trim() !== current?.goal.trim()).slice(0, 4);

  return (
    <div className="mx-auto grid w-full min-w-0 max-w-[1180px] gap-5 *:min-w-0">
      <PageHeader
        title="工作台"
        subtitle="先处理等你决定的任务，再安排今天的准备。"
        eyebrow={when(new Date().toISOString()).slice(0, 10)}
        className="mb-0"
        actions={<Button variant="secondary" asChild><Link href="/preparation">调整准备节奏</Link></Button>}
      />

      {error ? <ErrorNotice title="暂时无法读取准备任务" actions={
        <Button variant="secondary" type="button" onClick={() => { setError(false); setRefresh((value) => value + 1); }}>重新读取</Button>
      }>请检查连接后重试。</ErrorNotice> : null}

      {!overview && !error ? <LoadingRegion label="正在读取准备任务…" /> : null}

      {overview ? (
        <div className="grid min-w-0 gap-5 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)] lg:items-start">
          <div className="grid min-w-0 gap-5">
          {current ? (
            <Surface labelledBy="overview-current-heading">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line-quiet px-5 py-3 max-md:px-4">
                <h2 className="m-0 text-12 font-(--weight-control) text-ink-muted" id="overview-current-heading">
                  {current.status === "succeeded" || current.status === "partial" ? "最近一次准备" : "正在准备"}
                </h2>
                <StatusLabel value={current.pending_action === "confirmation" ? "pending_confirmation" : current.status} />
                <span className="ml-auto text-12 tabular-nums text-ink-muted">更新于 {when(current.updated_at)}</span>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-x-8 gap-y-3 px-5 py-4 max-md:px-4">
                <h3 className="m-0 min-w-0 max-w-[62ch] flex-1 text-18 leading-[1.4] font-(--weight-title) [overflow-wrap:anywhere]">{current.goal}</h3>
                {action ? <Button asChild><Link href={action.href}>{action.label}<Icon name="chevron" size={14} /></Link></Button> : null}
              </div>
            </Surface>
          ) : (
            <Surface labelledBy="overview-empty-heading">
              <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-8 gap-y-3 px-5 py-5 max-md:px-4">
                <div className="min-w-0 max-w-[62ch]">
                  <h2 className="m-0 text-16 font-(--weight-section)" id="overview-empty-heading">还没有准备任务</h2>
                  <p className="m-0 mt-1 text-13 leading-[1.6] text-ink-secondary">先选一个目标岗位，系统会按岗位要求整理能力差距、学习资料和面试练习。整个流程由你确认后才开始执行。</p>
                </div>
                <Button asChild><Link href="/roles">选择目标岗位<Icon name="chevron" size={14} /></Link></Button>
              </div>
            </Surface>
          )}

            <Surface labelledBy="overview-schedule-heading">
              <SurfaceHead id="overview-schedule-heading" title="接下来准备安排" note="今天与本周的练习节奏，接受后才会写入计划。"
                action={<Link className="inline-flex items-center gap-1 text-12 font-(--weight-control) text-ink-secondary no-underline hover:text-action" href="/preparation">查看计划<Icon name="chevron" size={13} /></Link>} />
              <div className="px-5 py-4 max-md:px-4"><ScheduleOverview /></div>
            </Surface>
          </div>

          <div className="grid min-w-0 gap-5" aria-label="成果与待处理">
              {waiting.length || waitingRest ? <Surface labelledBy="overview-inbox-heading">
                <SurfaceHead id="overview-inbox-heading" title="待处理" note={`${waiting.length + waitingRest} 项等待你决定`} />
                {waiting.length ? (
                  <ul className="m-0 list-none p-0">
                    {waiting.map((row) => (
                      <li key={row.task_id} className="group border-b border-line-quiet last:border-b-0">
                        <Link className="flex min-w-0 items-center gap-3 px-5 py-2.5 no-underline max-md:px-4" href={primaryAction(row).href}>
                          <strong className="min-w-0 flex-1 truncate text-13 font-(--weight-control) text-ink group-hover:text-action">{row.goal}</strong>
                          <span className="flex flex-none items-center gap-1.5 text-12 text-warning"><span className="size-1.5 rounded-full bg-warning" aria-hidden="true" />{pendingLabel(row)}</span>
                          <Icon name="chevron" size={13} className="flex-none text-ink-muted" />
                        </Link>
                      </li>
                    ))}
                  </ul>
                ) : null}
                {waitingRest ? <div className="border-t border-line-quiet px-5 py-2.5 max-md:px-4"><Link className="inline-flex items-center gap-1 text-12 font-(--weight-control) text-ink-secondary no-underline hover:text-action" href="/research/history">还有 {waitingRest} 项，查看全部<Icon name="chevron" size={13} /></Link></div> : null}

                <div className="grid gap-0.5 border-t border-line-quiet px-5 py-2 max-md:px-4 empty:hidden empty:border-0 empty:p-0">
                  <TaskRemindersOverview />
                  <LearningUpdatesOverview />
                </div>
              </Surface> : null}

              {recentResults.length ? <Surface labelledBy="overview-results-heading">
                <SurfaceHead id="overview-results-heading" title="最近成果"
                  action={<Link className="inline-flex items-center gap-1 text-12 font-(--weight-control) text-ink-secondary no-underline hover:text-action" href="/results">全部成果<Icon name="chevron" size={13} /></Link>} />
                <ul className="m-0 list-none p-0">
                  {recentResults.map((row) => (
                    <li className="group border-b border-line-quiet last:border-b-0" key={row.task_id}>
                      <Link className="flex min-w-0 items-center gap-4 px-5 py-3 no-underline max-md:px-4" href={`/research/${row.task_id}/report`}>
                        <span className="min-w-0 flex-1 truncate text-14 font-(--weight-control) text-ink group-hover:text-action">{row.goal}</span>
                        <StatusLabel value={row.status} />
                        <span className="w-20 flex-none text-right text-12 tabular-nums text-ink-muted">{when(row.updated_at).slice(0, 10)}</span>
                      </Link>
                    </li>
                  ))}
                </ul>
              </Surface> : (
                <Surface labelledBy="overview-quick-heading">
                  <SurfaceHead id="overview-quick-heading" title="从这里开始" note="没有待处理的成果时，直接进入常用入口。" />
                  <ul className="m-0 list-none p-0">
                    {[
                      { href: "/roles", title: "目标岗位", note: "挑选岗位，或按方向查找牛客公开岗位" },
                      { href: "/research/new", title: "新建准备", note: "基于岗位要求生成能力差距与面试准备" },
                      { href: "/sources", title: "学习资料", note: "查看成果引用过的资料，按方向查找" },
                      { href: "/memory", title: "长期记忆", note: "把确认过的经历用于后续准备" },
                    ].map((item) => (
                      <li key={item.href} className="border-b border-line-quiet last:border-b-0">
                        <Link className="group flex min-w-0 items-center gap-3 px-5 py-3 no-underline max-md:px-4" href={item.href}>
                          <span className="min-w-0 flex-1">
                            <span className="block text-14 font-(--weight-control) text-ink group-hover:text-action">{item.title}</span>
                            <span className="mt-0.5 block text-12 leading-[1.5] text-ink-muted">{item.note}</span>
                          </span>
                          <Icon name="chevron" size={14} className="flex-none text-ink-muted" />
                        </Link>
                      </li>
                    ))}
                  </ul>
                </Surface>
              )}
          </div>
        </div>
      ) : null}
    </div>
  );
}
