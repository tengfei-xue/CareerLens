"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import Icon from "../components/ui/icon";
import { ErrorNotice, LoadingRegion } from "../components/ui/states";
import { fetchTaskOverview, type OverviewTask } from "../lib/task-catalog";
import ScheduleOverview from "../components/schedule-overview";
import TaskRemindersOverview from "../components/task-reminders-overview";
import LearningUpdatesOverview from "../components/learning-updates-overview";
import { Button } from "../components/ui/shadcn";
import { Card, CardFooter, CardHeader, CardRow, StatusChip } from "../components/ui/card";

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

// 同一目标上的多个待办合并成一行：最新的一条做主操作，其余作为次要入口，
// 避免同一个标题在页面上重复出现两次。
function groupWaiting(rows: OverviewTask[]): OverviewTask[][] {
  const byGoal = new Map<string, OverviewTask[]>();
  for (const row of rows) {
    const key = row.goal.trim();
    const list = byGoal.get(key) ?? [];
    list.push(row);
    byGoal.set(key, list);
  }
  return [...byGoal.values()]
    .map((list) => [...list].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at)))
    .sort((a, b) => Date.parse(b[0]!.updated_at) - Date.parse(a[0]!.updated_at));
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
  const waitingGroups = groupWaiting(waitingOpen);
  const waiting = waitingGroups.slice(0, 3);
  const waitingRest = Math.max(0, waitingGroups.length - waiting.length);
  const results = overview?.results ?? [];
  const resultGroups = groupResults(results);
  const today = new Date().toISOString().slice(0, 10);
  return (
    <div className="flex w-full min-w-0 flex-1 flex-col pb-6">
      <header className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-8 gap-y-2 pb-6">
        <div className="min-w-0">
          <h1 className="m-0 text-26 leading-[1.15] font-(--weight-title) tracking-[-0.025em] text-ink">工作台</h1>
          <p className="m-0 mt-2 max-w-[52ch] text-13 leading-[1.6] text-ink-secondary">
            {!overview && !error
              ? "正在同步你的准备任务与日程。"
              : waitingOpen.length
                ? `${waitingOpen.length} 件事等你决定，其余时间留给今天的练习。`
                : "没有待决定的事项，可以从目标岗位开始一项新的准备。"}
          </p>
        </div>
        <p className="m-0 flex flex-none items-center gap-1.5 text-11 tabular-nums text-ink-muted">
          <span>{today}</span>
          {current ? <><span aria-hidden="true">·</span><span>更新于 {when(current.updated_at).slice(5)}</span></> : null}
        </p>
      </header>

      {error ? <ErrorNotice title="暂时无法读取准备任务" actions={
        <Button variant="secondary" type="button" onClick={() => { setError(false); setRefresh((value) => value + 1); }}>重新读取</Button>
      }>请检查连接后重试。</ErrorNotice> : null}

      {!overview && !error ? <LoadingRegion label="正在读取准备任务…" /> : null}

      {overview ? (
        <div className="flex min-w-0 flex-col gap-6">
          <Card>
            <CardHeader
              title="等你决定"
              meta={waitingOpen.length || undefined}
              action={<Link className="inline-flex flex-none items-center gap-1 text-12 text-ink-muted no-underline hover:text-action" href="/research/history">全部任务<Icon name="chevron" size={11} /></Link>}
            />
            {waiting.length ? (
              <>
                <ul className="m-0 list-none p-0">
                  {waiting.map((group, index) => {
                    const row = group[0]!;
                    const action = primaryAction(row);
                    const others = group.slice(1);
                    return (
                      <CardRow key={row.task_id} className="gap-5 max-md:flex-col max-md:items-stretch">
                        <div className="min-w-0 flex-1">
                          <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1">
                            <StatusChip tone="warning">{pendingLabel(row)}</StatusChip>
                            <span className="text-11 tabular-nums text-ink-muted">{when(row.updated_at).slice(5)}</span>
                          </div>
                          <p className="m-0 mt-1.5 text-15 leading-[1.45] font-(--weight-control) text-ink [overflow-wrap:anywhere]">{row.goal}</p>
                          <p className="m-0 mt-1 text-12 leading-[1.55] text-ink-muted">{pendingNote(row)}</p>
                        </div>
                        <div className="flex flex-none flex-wrap items-center gap-2 max-md:w-full">
                          {others.map((other) => {
                            const otherAction = primaryAction(other);
                            return (
                              <Button asChild variant="quiet" size="sm" key={other.task_id}>
                                <Link href={otherAction.href}>{otherAction.label}</Link>
                              </Button>
                            );
                          })}
                          <Button asChild variant={index === 0 ? "default" : "secondary"} className="max-md:flex-1">
                            <Link href={action.href}>{action.label}<Icon name="chevron" size={12} /></Link>
                          </Button>
                        </div>
                      </CardRow>
                    );
                  })}
                </ul>
                {waitingRest ? (
                  <CardFooter>
                    <span className="text-12 text-ink-muted">另有 {waitingRest} 项待处理</span>
                    <Link className="text-12 font-(--weight-control) text-action no-underline hover:underline" href="/research/history">查看全部任务</Link>
                  </CardFooter>
                ) : null}
              </>
            ) : (
              <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-6 gap-y-3 px-5 py-5">
                <p className="m-0 max-w-[64ch] text-13 leading-[1.6] text-ink-secondary">没有待决定的事。可以从目标岗位开始一项新的准备，整个流程由你确认后才执行。</p>
                <Button asChild><Link href="/roles">选择目标岗位<Icon name="chevron" size={12} /></Link></Button>
              </div>
            )}
          </Card>

          <Card className="min-w-0">
            <CardHeader
              title="今天的练习"
              action={<Link className="inline-flex flex-none items-center gap-1 text-12 text-ink-muted no-underline hover:text-action" href="/preparation">准备计划<Icon name="chevron" size={11} /></Link>}
            />
            <ScheduleOverview />
          </Card>

          <Card className="min-w-0">
            <CardHeader
              title="最近成果"
              meta={resultGroups.length ? `${results.length} 份` : undefined}
              action={<Link className="inline-flex flex-none items-center gap-1 text-12 text-ink-muted no-underline hover:text-action" href="/results">全部成果<Icon name="chevron" size={11} /></Link>}
            />
            {resultGroups.length ? (
              <ul className="m-0 list-none p-0">
                {resultGroups.map((group) => {
                  const latest = group.rows[0]!;
                  return (
                    <CardRow key={group.goal} className="gap-5">
                      <div className="min-w-0 flex-1">
                        <Link className="block text-14 leading-[1.45] font-(--weight-control) text-ink no-underline hover:text-action [overflow-wrap:anywhere]" href={`/research/${latest.task_id}/report`}>{group.goal}</Link>
                        <div className="mt-1 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
                          <StatusChip tone="success">{statusLabel(latest.status)}</StatusChip>
                          <span className="text-11 tabular-nums text-ink-muted">{when(latest.updated_at).slice(5, 10)}</span>
                        </div>
                      </div>
                      {group.rows.length > 1 ? (
                        <div className="flex flex-none flex-wrap items-center gap-x-4 gap-y-1 text-12">
                          {group.rows.map((row, index) => (
                            <Link
                              className={index === 0 ? "font-(--weight-control) text-action no-underline hover:underline" : "text-ink-muted no-underline hover:text-action hover:underline"}
                              href={`/research/${row.task_id}/report`}
                              key={row.task_id}
                            >第 {row.version} 版</Link>
                          ))}
                        </div>
                      ) : null}
                    </CardRow>
                  );
                })}
              </ul>
            ) : (
              <p className="m-0 px-5 py-4 text-13 leading-[1.6] text-ink-muted">完成一次准备后，成果会出现在这里。</p>
            )}
          </Card>

          <div className="empty:hidden min-w-0 border-t border-line pt-5">
            <TaskRemindersOverview />
            <LearningUpdatesOverview />
          </div>
        </div>
      ) : null}
    </div>
  );
}

function statusLabel(value: string): string {
  return value === "partial" ? "部分完成" : "已完成";
}
