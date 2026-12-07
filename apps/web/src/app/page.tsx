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
  const waitingAll = overview?.waiting ?? [];
  const waitingOpen = dedupeWaiting(waitingAll, current?.task_id);
  const waiting = waitingOpen.slice(0, 4);
  const waitingRest = Math.max(0, waitingOpen.length - waiting.length);
  const results = overview?.results ?? [];
  // 同一目标的多版成果要能分别打开：按目标计算版本号，再按更新时间倒序展示。
  const versionTotals = new Map<string, number>();
  const versionByTask = new Map<string, number>();
  for (const row of [...results].sort((a, b) => Date.parse(a.updated_at) - Date.parse(b.updated_at))) {
    const key = row.goal.trim();
    const nextVersion = (versionTotals.get(key) ?? 0) + 1;
    versionByTask.set(row.task_id, nextVersion);
    versionTotals.set(key, nextVersion);
  }
  const recentResults = [...results]
    .sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at))
    .map((row) => ({ ...row, version: versionByTask.get(row.task_id) ?? 1, versions: versionTotals.get(row.goal.trim()) ?? 1 }));
  const today = new Date().toISOString().slice(0, 10);
  const next = waiting[0];
  const nextAction = next ? primaryAction(next) : null;
  return (
    <div className="flex w-full min-w-0 flex-1 flex-col pb-6">
      <header className="flex min-w-0 flex-wrap items-end justify-between gap-x-10 gap-y-3 pb-8">
        <div className="min-w-0">
          <h1 className="m-0 text-[34px] leading-[1.05] font-(--weight-title) tracking-[-0.035em] text-ink">工作台</h1>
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
        <div className="flex min-w-0 flex-col gap-7">
          <div className="grid min-w-0 divide-y divide-line overflow-hidden rounded-[14px] border border-line bg-paper lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)] lg:divide-x lg:divide-y-0">
            <section className="flex min-w-0 flex-col" aria-labelledby="overview-inbox-heading">
              <div className="flex min-w-0 items-baseline justify-between gap-4 px-5 pb-3 pt-4">
                <h2 className="m-0 flex items-center gap-2 text-13 leading-[1.4] font-(--weight-section) text-ink-secondary" id="overview-inbox-heading">
                  <span className="size-1.5 rounded-full bg-warning" aria-hidden="true" />
                  待你决定{waitingOpen.length ? ` · ${waitingOpen.length} 项` : ""}
                </h2>
                <Link className="inline-flex flex-none items-center gap-1 text-12 text-ink-muted no-underline hover:text-action" href="/research/history">全部任务<Icon name="chevron" size={11} /></Link>
              </div>
              {next && nextAction ? (
                <div className="min-w-0 px-5 pb-4">
                  <div className="min-w-0">
                    <p className="m-0 flex items-center gap-2 text-12 tabular-nums text-ink-muted">
                      <span className="font-(--weight-control) text-warning">{pendingLabel(next)}</span>
                      <span aria-hidden="true">·</span>
                      <span>{when(next.updated_at).slice(5)}</span>
                    </p>
                    <p className="m-0 mt-1.5 text-16 leading-[1.45] font-(--weight-control) text-ink [overflow-wrap:anywhere]">{next.goal}</p>
                    <p className="m-0 mt-1 max-w-[46ch] text-13 leading-[1.6] text-ink-muted">
                      {next.pending_action === "confirmation" ? "方案已生成，确认后才会开始执行。" : "补充后系统会重新生成方案，首版报告仍可回看。"}
                    </p>
                  </div>
                  <div className="mt-4 flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2">
                    <Button asChild><Link href={nextAction.href}>{nextAction.label}<Icon name="chevron" size={12} /></Link></Button>
                    {(waiting.length > 1 || waitingRest > 0) ? <span className="text-12 text-ink-muted">另有 {(waiting.length - 1) + waitingRest} 项待处理</span> : null}
                  </div>
                </div>
              ) : (
                <div className="min-w-0 px-5 pb-4">
                  <p className="m-0 max-w-[42ch] text-13 leading-[1.6] text-ink-secondary">没有待决定的事。可以从目标岗位开始一项新的准备，整个流程由你确认后才执行。</p>
                  <div className="mt-4"><Button asChild variant="secondary"><Link href="/roles">选择目标岗位<Icon name="chevron" size={12} /></Link></Button></div>
                </div>
              )}
            </section>

            <section className="flex min-w-0 flex-col" aria-labelledby="overview-results-heading">
              <div className="flex min-w-0 items-baseline justify-between gap-4 px-5 pb-2 pt-4">
                <h2 className="m-0 text-13 leading-[1.4] font-(--weight-section) text-ink-secondary" id="overview-results-heading">最近成果</h2>
                <Link className="inline-flex flex-none items-center gap-1 text-12 text-ink-muted no-underline hover:text-action" href="/results">全部 {results.length} 份<Icon name="chevron" size={11} /></Link>
              </div>
              {recentResults.length ? (
                <ul className="m-0 grid min-w-0 list-none grid-cols-1 divide-y divide-line-quiet p-0">
                  {recentResults.map((row) => (
                    <li className="min-w-0" key={row.task_id}>
                      <Link className="flex min-w-0 items-start gap-3 px-5 py-3 no-underline transition-colors hover:bg-surface-row" href={`/research/${row.task_id}/report`}>
                        <span className="min-w-0 flex-1">
                          <span className="block text-13 leading-[1.45] font-(--weight-control) text-ink [overflow-wrap:anywhere]">{row.goal}</span>
                          <span className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-12 tabular-nums text-ink-muted">
                            <StatusLabel value={row.status} />
                            <span>{when(row.updated_at).slice(5, 10)}</span>
                            {row.versions > 1 ? <span>第 {row.version} 版 / 共 {row.versions} 版</span> : null}
                          </span>
                        </span>
                        <Icon name="chevron" size={12} className="mt-1 flex-none text-ink-muted" />
                      </Link>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="m-0 px-5 pb-4 text-13 leading-[1.6] text-ink-muted">完成一次准备后，成果会出现在这里，也可以随时回看引用。</p>
              )}
            </section>
          </div>

          <Group title="今天的练习" action={<Link className="inline-flex items-center gap-1 text-13 text-ink-muted no-underline hover:text-action" href="/preparation">准备计划<Icon name="chevron" size={12} /></Link>}>
            <ScheduleOverview />
          </Group>

          <div className="empty:hidden min-w-0">
            <TaskRemindersOverview />
            <LearningUpdatesOverview />
          </div>
        </div>
      ) : null}
    </div>
  );
}

function Group({ title, action, children }: { title: string; action?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="flex min-w-0 flex-col">
      <div className="mb-2 flex min-w-0 items-baseline justify-between gap-4 px-1">
        <h2 className="m-0 text-13 leading-[1.4] font-(--weight-section) text-ink-secondary">{title}</h2>
        {action}
      </div>
      <div className="min-w-0 flex-1 overflow-hidden rounded-[14px] border border-line bg-paper">{children}</div>
    </section>
  );
}
