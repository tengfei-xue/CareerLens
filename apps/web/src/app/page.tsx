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
  // 当前任务也保留在成果栏里：它往往是用户最想回看的那一份。
  const recentResults = results.reduce<Array<OverviewTask & { versions: number }>>((out, row) => {
    const key = row.goal.trim();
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
  const today = new Date().toISOString().slice(0, 10);
  const next = waiting[0];
  const nextAction = next ? primaryAction(next) : null;
  const restWaiting = waitingGroups.filter((group) => group.rows[0]!.task_id !== next?.task_id);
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
        <div className="flex min-w-0 flex-col">
          <Group
            title="需要你处理"
            action={waitingOpen.length > 5 ? <Link className="inline-flex items-center gap-1 text-13 text-ink-muted no-underline hover:text-action" href="/research/history">全部任务<Icon name="chevron" size={12} /></Link> : null}
          >
            {next && nextAction ? (
              <>
                <div className="flex min-w-0 flex-wrap items-start gap-x-8 gap-y-3 px-5 py-4">
                  <div className="min-w-0 flex-1 basis-[min(100%,30rem)]">
                    <p className="m-0 flex flex-wrap items-center gap-x-2 gap-y-1 text-12 text-ink-muted">
                      <span className="inline-flex items-center gap-1.5 font-(--weight-control) text-warning">
                        <span className="size-1.5 rounded-full bg-warning" aria-hidden="true" />
                        {pendingLabel(next)}
                      </span>
                      <span aria-hidden="true">·</span>
                      <span className="tabular-nums">{when(next.updated_at).slice(5)}</span>
                    </p>
                    <h3 className="m-0 mt-1.5 text-16 leading-[1.4] font-(--weight-control) tracking-[-0.01em] text-ink [overflow-wrap:anywhere]">{next.goal}</h3>
                    <p className="m-0 mt-1 text-13 leading-[1.55] text-ink-muted">
                      {next.pending_action === "confirmation" ? "方案已生成，确认后才会开始执行。" : "补充后系统会重新生成方案，首版报告仍可回看。"}
                    </p>
                  </div>
                  <Button asChild className="flex-none"><Link href={nextAction.href}>{nextAction.label}</Link></Button>
                </div>
                {restWaiting.length ? (
                  <ul className="m-0 list-none divide-y divide-line-quiet border-t border-line-quiet p-0">
                    {restWaiting.map((group) => {
                      const row = group.rows[0]!;
                      const action = primaryAction(row);
                      return (
                        <li className="min-w-0" key={row.task_id}>
                          <div className="flex min-w-0 flex-wrap items-center gap-x-6 gap-y-1 px-5 py-3.5">
                            <div className="min-w-0 flex-1 basis-[min(100%,26rem)]">
                              <p className="m-0 text-14 leading-[1.45] font-(--weight-control) text-ink [overflow-wrap:anywhere]">{group.goal}</p>
                              <p className="m-0 mt-0.5 text-12 text-ink-muted">{pendingLabel(row)} · {when(row.updated_at).slice(5)}</p>
                            </div>
                            <Link className="inline-flex flex-none items-center gap-1 text-13 font-(--weight-control) text-action no-underline hover:underline" href={action.href}>{action.label}<Icon name="chevron" size={12} /></Link>
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                ) : null}
                {waitingRest ? (
                  <p className="m-0 border-t border-line-quiet px-5 py-2.5 text-12 text-ink-muted">另有 {waitingRest} 项在准备任务里</p>
                ) : null}
              </>
            ) : (
              <div className="flex min-w-0 flex-wrap items-center gap-x-8 gap-y-3 px-5 py-4">
                <p className="m-0 min-w-0 flex-1 basis-[min(100%,30rem)] text-14 leading-[1.55] text-ink-secondary">没有待决定的事。可以从目标岗位开始一项新的准备，整个流程由你确认后才执行。</p>
                <Button asChild variant="secondary" className="flex-none"><Link href="/roles">选择目标岗位<Icon name="chevron" size={12} /></Link></Button>
              </div>
            )}
          </Group>

          <Group title="今天的练习" action={<Link className="inline-flex items-center gap-1 text-13 text-ink-muted no-underline hover:text-action" href="/preparation">准备计划<Icon name="chevron" size={12} /></Link>}>
            <ScheduleOverview />
          </Group>

          <Group title="最近成果" action={<Link className="inline-flex items-center gap-1 text-13 text-ink-muted no-underline hover:text-action" href="/results">全部 {results.length} 份<Icon name="chevron" size={12} /></Link>}>
            {recentResults.length ? (
              <ul className="m-0 grid min-w-0 list-none grid-cols-1 divide-y divide-line-quiet p-0">
                {recentResults.slice(0, 4).map((row) => (
                  <li className="min-w-0" key={row.task_id}>
                    <Link className="flex min-w-0 items-center gap-6 px-5 py-3.5 no-underline transition-colors hover:bg-surface-row" href={`/research/${row.task_id}/report`}>
                      <span className="min-w-0 flex-1 text-14 leading-[1.5] font-(--weight-control) text-ink [overflow-wrap:anywhere]">{row.goal}</span>
                      <span className="flex flex-none items-center gap-2.5 text-12 tabular-nums text-ink-muted">
                        <StatusLabel value={row.status} />
                        <span>{when(row.updated_at).slice(5, 10)}</span>
                        {row.versions > 1 ? <span>共 {row.versions} 版</span> : null}
                      </span>
                      <Icon name="chevron" size={12} className="flex-none text-ink-muted" />
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="m-0 px-5 py-4 text-13 leading-[1.55] text-ink-muted">完成一次准备后，成果会出现在这里，也可以随时回看引用。</p>
            )}
          </Group>

          <div className="empty:hidden">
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
    <section className="mb-7 min-w-0 last:mb-0">
      <div className="mb-2 flex min-w-0 items-baseline justify-between gap-4 px-1">
        <h2 className="m-0 text-13 leading-[1.4] font-(--weight-section) text-ink-secondary">{title}</h2>
        {action}
      </div>
      <div className="min-w-0 overflow-hidden rounded-[14px] border border-line bg-paper">{children}</div>
    </section>
  );
}
