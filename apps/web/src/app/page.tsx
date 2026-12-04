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

// 同一目标会因重复发起产生多条待办；同一待办类型只保留最近更新的一条。
function dedupeWaiting(rows: OverviewTask[], currentId: string | undefined): OverviewTask[] {
  const seen = new Set<string>();
  const out: OverviewTask[] = [];
  for (const row of [...rows].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at))) {
    if (row.task_id === currentId) continue;
    const key = `${row.goal.trim()}|${row.pending_action ?? row.status}`;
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
  const waitingOpen = dedupeWaiting(waitingAll, current?.task_id);
  const waiting = waitingOpen.slice(0, 5);
  const waitingRest = Math.max(0, waitingOpen.length - waiting.length);
  const waitingGroups = waiting.reduce<Array<{ goal: string; rows: OverviewTask[] }>>((out, row) => {
    const key = row.goal.trim();
    const existing = out.find((group) => group.goal === key);
    if (existing) existing.rows.push(row);
    else out.push({ goal: key, rows: [row] });
    return out;
  }, []);
  const results = overview?.results ?? [];
  // 同一目标会生成多版成果；按目标聚合，只展示最新一版并标出版本数。
  const recentResults = results.reduce<Array<OverviewTask & { versions: number }>>((out, row) => {
    if (row.task_id === current?.task_id) return out;
    const key = row.goal.trim();
    // 当前任务可能以不同 task_id 重复出现在成果列表里，按目标去重避免主栏与侧栏重复。
    if (current && key === current.goal.trim()) return out;
    const existing = out.find((item) => item.goal.trim() === key);
    if (existing) {
      existing.versions += 1;
      if (Date.parse(row.updated_at) > Date.parse(existing.updated_at)) {
        existing.task_id = row.task_id;
        existing.updated_at = row.updated_at;
        existing.status = row.status;
      }
      return out;
    }
    out.push({ ...row, versions: 1 });
    return out;
  }, []).sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at)).slice(0, 4);
  return (
    <div className="grid w-full min-w-0 gap-7 *:min-w-0">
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
        <div className="grid min-w-0 gap-x-10 gap-y-8 xl:grid-cols-[minmax(0,1fr)_300px] xl:items-start">
          <div className="grid min-w-0 gap-8">
            {current ? (
              <section aria-labelledby="overview-current-heading" className="min-w-0 border-b border-line pb-5">
                <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5">
                  <h2 className="m-0 text-12 font-(--weight-control) tracking-[0.04em] text-ink-muted" id="overview-current-heading">
                    {current.status === "succeeded" || current.status === "partial" ? "最近一次准备" : "正在准备"}
                  </h2>
                  <StatusLabel value={current.pending_action === "confirmation" ? "pending_confirmation" : current.status} />
                  <span className="text-12 tabular-nums text-ink-muted">更新于 {when(current.updated_at)}</span>
                </div>
                <div className="mt-2 flex min-w-0 flex-wrap items-end justify-between gap-x-8 gap-y-3">
                  <p className="m-0 min-w-0 flex-1 text-20 leading-[1.4] font-(--weight-title) tracking-[-0.01em] text-ink [overflow-wrap:anywhere]">{current.goal}</p>
                  {action ? <Button asChild className="flex-none"><Link href={action.href}>{action.label}<Icon name="chevron" size={14} /></Link></Button> : null}
                </div>
              </section>
            ) : (
              <section aria-labelledby="overview-empty-heading" className="min-w-0 border-b border-line pb-5">
                <h2 className="m-0 text-20 font-(--weight-title)" id="overview-empty-heading">还没有准备任务</h2>
                <p className="m-0 mt-1.5 max-w-[70ch] text-13 leading-[1.65] text-ink-secondary">先选一个目标岗位，系统会按岗位要求整理能力差距、学习资料和面试练习。整个流程由你确认后才开始执行。</p>
                <Button asChild className="mt-4"><Link href="/roles">选择目标岗位<Icon name="chevron" size={14} /></Link></Button>
              </section>
            )}

            {waiting.length || waitingRest ? <section className="min-w-0" aria-labelledby="overview-inbox-heading">
              <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 border-b border-line pb-2.5">
                <h2 className="m-0 text-15 font-(--weight-section) text-ink" id="overview-inbox-heading">等你决定</h2>
                <p className="m-0 text-12 text-ink-muted">{waiting.length + waitingRest} 项等待你的确认或补充。</p>
                <Link className="inline-flex items-center gap-1 text-12 font-(--weight-control) text-ink-secondary no-underline hover:text-action" href="/research/history">全部任务<Icon name="chevron" size={13} /></Link>
              </div>
              <ul className="m-0 list-none p-0">
                {waitingGroups.map((group) => (
                  <li key={group.rows[0]!.task_id} className="group border-b border-line-quiet last:border-b-0">
                    <div className="flex min-w-0 items-baseline gap-6 pt-3">
                      <strong className="min-w-0 flex-1 text-14 leading-[1.45] font-(--weight-control) text-ink [overflow-wrap:anywhere]">{group.goal}</strong>
                      <span className="w-28 flex-none text-right text-12 tabular-nums text-ink-muted">{when(group.rows[0]!.updated_at).slice(5)}</span>
                    </div>
                    <ul className="m-0 mt-1.5 list-none p-0 pb-3">
                      {group.rows.map((row) => (
                        <li key={row.task_id}>
                          <Link className="flex min-w-0 items-center gap-3 py-1 no-underline" href={primaryAction(row).href}>
                            <span className="flex min-w-0 flex-1 items-center gap-1.5 text-12 text-warning"><span className="size-1.5 flex-none rounded-full bg-warning" aria-hidden="true" />{pendingLabel(row)}</span>
                            <span className="inline-flex flex-none items-center gap-1 text-12 font-(--weight-control) text-action">{primaryAction(row).label}<Icon name="chevron" size={13} /></span>
                          </Link>
                        </li>
                      ))}
                    </ul>
                  </li>
                ))}
              </ul>
              {waitingRest ? <p className="m-0 border-t border-line-quiet py-2.5 text-12 text-ink-muted">另有 {waitingRest} 项在准备任务里。</p> : null}
              <div className="grid gap-0.5 border-t border-line-quiet py-2 empty:hidden empty:border-0 empty:p-0">
                <TaskRemindersOverview />
                <LearningUpdatesOverview />
              </div>
            </section> : null}

            <section className="min-w-0" aria-labelledby="overview-schedule-heading">
              <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 border-b border-line pb-2.5">
                <h2 className="m-0 text-15 font-(--weight-section) text-ink" id="overview-schedule-heading">接下来准备安排</h2>
                <p className="m-0 text-12 text-ink-muted">今天与本周的练习节奏，接受后才会写入计划。</p>
                <Link className="inline-flex items-center gap-1 text-12 font-(--weight-control) text-ink-secondary no-underline hover:text-action" href="/preparation">查看计划<Icon name="chevron" size={13} /></Link>
              </div>
              <div className="pt-1"><ScheduleOverview /></div>
            </section>
          </div>

          <aside className="grid min-w-0 gap-7">
            {recentResults.length ? <section className="min-w-0" aria-labelledby="overview-results-heading">
              <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b border-line pb-2">
                <h2 className="m-0 text-13 font-(--weight-section) text-ink" id="overview-results-heading">最近成果</h2>
                <Link className="inline-flex items-center gap-1 text-12 text-ink-secondary no-underline hover:text-action" href="/results">全部<Icon name="chevron" size={12} /></Link>
              </div>
              <ul className="m-0 list-none p-0">
                {recentResults.slice(0, 3).map((row) => (
                  <li className="border-b border-line-quiet last:border-b-0" key={row.task_id}>
                    <Link className="block min-w-0 py-2.5 no-underline" href={`/research/${row.task_id}/report`}>
                      <span className="block text-13 leading-[1.45] text-ink hover:text-action [overflow-wrap:anywhere]">{row.goal}</span>
                      <span className="mt-1 flex items-baseline gap-2 text-11 tabular-nums text-ink-muted">
                        <StatusLabel value={row.status} />
                        <span>{when(row.updated_at).slice(0, 10)}</span>
                        {row.versions > 1 ? <span>共 {row.versions} 版</span> : null}
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            </section> : null}

            <section className="min-w-0" aria-labelledby="overview-shortcuts-heading">
              <h2 className="m-0 border-b border-line pb-2 text-13 font-(--weight-section) text-ink" id="overview-shortcuts-heading">常用入口</h2>
              <ul className="m-0 list-none p-0">
                {[
                  ["/preparation", "准备计划", "排每天练什么"],
                  ["/research/history", "准备任务", "查看执行进度"],
                  ["/roles", "目标岗位", "换一个方向"],
                  ["/diagnostics", "岗位诊断", "对照岗位要求"],
                ].map(([href, label, hint]) => (
                  <li className="border-b border-line-quiet last:border-b-0" key={href}>
                    <Link className="flex items-baseline justify-between gap-3 py-2.5 text-13 text-ink no-underline hover:text-action" href={href}>
                      {label}<span className="text-11 text-ink-muted">{hint}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          </aside>
        </div>
      ) : null}
    </div>
  );
}
