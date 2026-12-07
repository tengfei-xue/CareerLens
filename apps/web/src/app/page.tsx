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

function pendingNote(row: OverviewTask): string {
  if (row.pending_action === "confirmation") return "方案已生成，确认后才会开始执行。";
  if (row.pending_action === "review_questions") return "补充后系统会重新生成方案，首版报告仍可回看。";
  return "补充后系统才会继续准备。";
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

// 同一目标的多版成果合并成一条，版本作为可单独打开的入口，避免同一标题重复占行。
function groupResults(results: OverviewTask[]) {
  const byGoal = new Map<string, (OverviewTask & { version: number })[]>();
  for (const row of [...results].sort((a, b) => Date.parse(a.updated_at) - Date.parse(b.updated_at))) {
    const key = row.goal.trim();
    const list = byGoal.get(key) ?? [];
    list.push({ ...row, version: list.length + 1 });
    byGoal.set(key, list);
  }
  return [...byGoal.entries()]
    .map(([goal, rows]) => ({ goal, rows: [...rows].reverse() }))
    .sort((a, b) => Date.parse(b.rows[0]!.updated_at) - Date.parse(a.rows[0]!.updated_at));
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
  const waitingAll = overview?.waiting ?? [];
  const waitingOpen = dedupeWaiting(waitingAll, current?.task_id);
  const waiting = waitingOpen.slice(0, 3);
  const waitingRest = Math.max(0, waitingOpen.length - waiting.length);
  const results = overview?.results ?? [];
  const resultGroups = groupResults(results);
  const today = new Date().toISOString().slice(0, 10);
  return (
    <div className="flex w-full min-w-0 flex-1 flex-col pb-6">
      <header className="flex min-w-0 flex-wrap items-end justify-between gap-x-10 gap-y-3 pb-7">
        <div className="min-w-0">
          <h1 className="m-0 text-30 leading-[1.1] font-(--weight-title) tracking-[-0.03em] text-ink">工作台</h1>
          <p className="m-0 mt-2.5 max-w-[52ch] text-15 leading-[1.55] text-ink-secondary">
            {!overview && !error
              ? "正在同步你的准备任务与日程。"
              : waitingOpen.length
                ? `${waitingOpen.length} 件事等你决定，其余时间留给今天的练习。`
                : "没有待决定的事项，可以从目标岗位开始一项新的准备。"}
          </p>
        </div>
        <p className="m-0 flex flex-none items-center gap-2 text-12 tabular-nums text-ink-muted">
          <span>{today}</span>
          {current ? <><span aria-hidden="true">·</span><span>更新于 {when(current.updated_at).slice(5)}</span></> : null}
        </p>
      </header>

      {error ? <ErrorNotice title="暂时无法读取准备任务" actions={
        <Button variant="secondary" type="button" onClick={() => { setError(false); setRefresh((value) => value + 1); }}>重新读取</Button>
      }>请检查连接后重试。</ErrorNotice> : null}

      {!overview && !error ? <LoadingRegion label="正在读取准备任务…" /> : null}

      {overview ? (
        <div className="flex min-w-0 flex-col gap-9">
          <section className="min-w-0" aria-labelledby="overview-inbox-heading">
            <SectionHead
              id="overview-inbox-heading"
              title="等你决定"
              count={waitingOpen.length || undefined}
              action={<Link className="inline-flex flex-none items-center gap-1 text-12 text-ink-muted no-underline hover:text-action" href="/research/history">全部任务<Icon name="chevron" size={11} /></Link>}
            />
            {waiting.length ? (
              <>
                <ul className="m-0 list-none p-0">
                  {waiting.map((row, index) => {
                    const action = primaryAction(row);
                    return (
                      <li className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-start gap-x-8 gap-y-2 border-b border-line py-3.5 first:pt-0 last:border-b-0" key={row.task_id}>
                        <div className="min-w-0">
                          <p className="m-0 flex flex-wrap items-center gap-x-2 gap-y-1 text-12 tabular-nums text-ink-muted">
                            <span className="font-(--weight-control) text-warning">{pendingLabel(row)}</span>
                            <span aria-hidden="true">·</span>
                            <span>{when(row.updated_at).slice(5)}</span>
                          </p>
                          <p className="m-0 mt-1 text-16 leading-[1.45] font-(--weight-control) text-ink [overflow-wrap:anywhere]">{row.goal}</p>
                          <p className="m-0 mt-0.5 max-w-[64ch] text-13 leading-[1.6] text-ink-muted">{pendingNote(row)}</p>
                        </div>
                        <Button asChild variant={index === 0 ? "default" : "secondary"} className="mt-0.5">
                          <Link href={action.href}>{action.label}<Icon name="chevron" size={12} /></Link>
                        </Button>
                      </li>
                    );
                  })}
                </ul>
                {waitingRest ? <p className="m-0 mt-3 text-12 text-ink-muted">另有 {waitingRest} 项待处理，见全部任务。</p> : null}
              </>
            ) : (
              <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-6 gap-y-3 py-3">
                <p className="m-0 max-w-[64ch] text-13 leading-[1.6] text-ink-secondary">没有待决定的事。可以从目标岗位开始一项新的准备，整个流程由你确认后才执行。</p>
                <Button asChild><Link href="/roles">选择目标岗位<Icon name="chevron" size={12} /></Link></Button>
              </div>
            )}
          </section>

          <div className="grid min-w-0 gap-x-10 gap-y-9 xl:grid-cols-[minmax(0,1fr)_320px]">
            <section className="min-w-0" aria-labelledby="overview-practice-heading">
              <SectionHead
                id="overview-practice-heading"
                title="今天的练习"
                action={<Link className="inline-flex flex-none items-center gap-1 text-12 text-ink-muted no-underline hover:text-action" href="/preparation">准备计划<Icon name="chevron" size={11} /></Link>}
              />
              <ScheduleOverview />
            </section>

            <aside className="flex min-w-0 flex-col gap-7" aria-label="参考信息">
              <section className="min-w-0" aria-labelledby="overview-results-heading">
                <SectionHead
                  id="overview-results-heading"
                  title="最近成果"
                  action={<Link className="inline-flex flex-none items-center gap-1 text-12 text-ink-muted no-underline hover:text-action" href="/results">全部 {results.length} 份<Icon name="chevron" size={11} /></Link>}
                />
                {resultGroups.length ? (
                  <ul className="m-0 list-none p-0">
                    {resultGroups.map((group) => {
                      const latest = group.rows[0]!;
                      return (
                        <li className="min-w-0 border-b border-line py-3 first:pt-0 last:border-b-0" key={group.goal}>
                          <Link className="block text-14 leading-[1.45] font-(--weight-control) text-ink no-underline hover:text-action [overflow-wrap:anywhere]" href={`/research/${latest.task_id}/report`}>{group.goal}</Link>
                          <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-12 tabular-nums text-ink-muted">
                            <StatusLabel value={latest.status} />
                            <span>{when(latest.updated_at).slice(5, 10)}</span>
                            {group.rows.length > 1 ? <span>{group.rows.length} 个版本</span> : null}
                          </div>
                          {group.rows.length > 1 ? (
                            <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-12">
                              {group.rows.map((row, index) => (
                                <Link
                                  className={index === 0 ? "font-(--weight-control) text-action no-underline hover:underline" : "text-ink-muted no-underline hover:text-action hover:underline"}
                                  href={`/research/${row.task_id}/report`}
                                  key={row.task_id}
                                >第 {row.version} 版</Link>
                              ))}
                            </div>
                          ) : null}
                        </li>
                      );
                    })}
                  </ul>
                ) : (
                  <p className="m-0 py-3 text-13 leading-[1.6] text-ink-muted">完成一次准备后，成果会出现在这里，也可以随时回看引用。</p>
                )}
              </section>

              <TaskRemindersOverview />
              <LearningUpdatesOverview />
            </aside>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function SectionHead({ id, title, count, action }: { id?: string; title: string; count?: number; action?: React.ReactNode }) {
  return (
    <div className="mb-1 flex min-w-0 items-baseline justify-between gap-4 border-b border-line pb-2.5">
      <h2 className="m-0 flex items-baseline gap-2 text-15 leading-[1.35] font-(--weight-section) tracking-[-0.01em] text-ink" id={id}>
        {title}
        {count ? <span className="text-12 font-normal tabular-nums text-ink-muted">{count}</span> : null}
      </h2>
      {action}
    </div>
  );
}
