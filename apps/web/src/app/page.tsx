"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { useEffect, useState } from "react";
import Icon from "../components/ui/icon";
import { ErrorNotice, LoadingRegion } from "../components/ui/states";
import { dropSupersededWaiting, fetchTaskOverview, type OverviewTask } from "../lib/task-catalog";
import { goalSubject } from "../lib/goal-label";
import ScheduleOverview from "../components/schedule-overview";
import { Button } from "../components/ui/shadcn";
import { StatusChip } from "../components/ui/card";
import { SectionHead } from "../components/ui/page-header";

function primaryAction(row: OverviewTask): { href: string; label: string } {
  const href = `/research/${row.task_id}`;
  if (row.pending_action === "review_questions") return { href: `${href}/plan`, label: "补充信息" };
  if (row.pending_action === "questions") return { href, label: "补充信息" };
  if (row.pending_action === "confirmation") return { href: `${href}/plan`, label: "确认并开始" };
  if (row.report_available && (row.status === "succeeded" || row.status === "partial")) {
    return { href: `${href}/report`, label: "查看报告" };
  }
  if (["failed", "cancelled", "paused", "reconciling", "retry_wait"].includes(row.status)) {
    return { href: `${href}/recovery`, label: "查看原因" };
  }
  return { href, label: "查看进度" };
}

function when(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "未记录";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function pendingLabel(row: OverviewTask): string {
  if (row.pending_action === "confirmation") return "待确认";
  if (row.pending_action === "review_questions") return "待核对";
  return "待补充";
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
  const waitingGroups = groupWaiting(
    dropSupersededWaiting(dedupeWaiting(overview?.waiting ?? [], current?.task_id), overview?.results ?? []),
  );
  const resultGroups = groupResults(overview?.results ?? []);
  const now = new Date();
  const dateLabel = new Intl.DateTimeFormat("zh-CN", { month: "long", day: "numeric", weekday: "long" }).format(now);
  const greeting = now.getHours() < 6 ? "夜深了" : now.getHours() < 12 ? "早上好" : now.getHours() < 18 ? "下午好" : "晚上好";
  const lead = waitingGroups[0]?.[0];
  const rest = waitingGroups.slice(1);

  return (
    <div className="mx-auto flex w-full min-w-0 max-w-[1120px] flex-1 flex-col pb-12">
      <header className="flex min-w-0 flex-wrap items-baseline gap-x-4 gap-y-1 pb-6">
        <h1 className="m-0 text-26 leading-[1.15] font-(--weight-title) tracking-[-0.03em] text-ink">{greeting}</h1>
        <p className="m-0 text-12 leading-[1.5] tabular-nums text-ink-muted">{dateLabel}</p>
      </header>

      {error ? <ErrorNotice title="无法读取面试准备" actions={
        <Button variant="secondary" type="button" onClick={() => { setError(false); setRefresh((value) => value + 1); }}>重新读取</Button>
      }>请确认服务已启动后重试。</ErrorNotice> : null}

      {!overview && !error ? <div className="pt-8"><LoadingRegion label="正在读取面试准备…" /></div> : null}

      {overview ? (
        <div className="flex min-w-0 flex-col gap-8">
          <div className="flex min-w-0 flex-col gap-8">
            {lead ? (
              <section className="min-w-0 overflow-hidden rounded-card bg-paper ring-1 ring-black/[0.04]">
                <div className="flex min-w-0 flex-col gap-5 p-6">
                  <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
                    <h2 className="m-0 text-15 leading-[1.4] font-(--weight-section) tracking-[-0.01em] text-ink">
                      待你处理
                      {waitingGroups.length ? <span className="ml-2 text-13 font-normal tabular-nums text-ink-muted">{waitingGroups.length} 项</span> : null}
                    </h2>
                    <Link className="text-12 text-ink-muted no-underline hover:text-action" href="/research/history">全部面试准备</Link>
                  </div>
                  <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-end gap-x-8 gap-y-4 max-sm:grid-cols-1">
                    <div className="min-w-0">
                      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5">
                        <StatusChip tone="warning">{pendingLabel(lead)}</StatusChip>
                        <span className="text-12 tabular-nums text-ink-muted">更新于 {when(lead.updated_at)}</span>
                      </div>
                      <h3 className="m-0 mt-2.5 text-20 leading-[1.32] font-(--weight-title) tracking-[-0.02em] text-ink [overflow-wrap:anywhere]">{goalSubject(lead.goal)}</h3>
                    </div>
                    <Button asChild className="shrink-0 max-sm:justify-self-start"><Link href={primaryAction(lead).href}>{primaryAction(lead).label}</Link></Button>
                  </div>
                  {rest.length ? (
                    <ul className="m-0 list-none border-t border-line-quiet p-0">
                      {rest.slice(0, 3).map((group) => {
                        const row = group[0]!;
                        return (
                          <li key={row.task_id} className="[&+&]:border-t [&+&]:border-line-quiet">
                            <Link className="flex min-w-0 items-center gap-x-4 py-2.5 no-underline transition-colors hover:text-action" href={primaryAction(row).href}>
                              <span className="flex-none text-12 text-ink-muted">{pendingLabel(row)}</span>
                              <span className="min-w-0 flex-1 truncate text-13 text-ink-secondary">{goalSubject(row.goal)}</span>
                              <span className="flex-none text-12 tabular-nums text-ink-muted">{when(row.updated_at).slice(5, 10)}</span>
                              <Icon name="chevron" size={13} className="text-ink-muted" />
                            </Link>
                          </li>
                        );
                      })}
                    </ul>
                  ) : null}
                </div>
              </section>
            ) : (
              <section className="flex min-w-0 flex-wrap items-center justify-between gap-x-6 gap-y-3 border-b border-line pb-4">
                <p className="m-0 text-14 leading-[1.5] text-ink-secondary">没有待你处理的事项</p>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                  <Link className="text-12 text-ink-muted no-underline hover:text-action" href="/research/history">全部面试准备</Link>
                </div>
              </section>
            )}

          </div>

          <div className="grid min-w-0 grid-cols-1 items-start gap-x-12 gap-y-8 lg:grid-cols-[minmax(0,1.45fr)_minmax(0,1fr)]">
            <section className="min-w-0">
              <SectionHead title="今天的练习" className="mt-0" action={
                <div className="flex items-baseline gap-x-5">
                  <Link className="text-12 text-ink-muted no-underline hover:text-action" href="/preparation?view=week">本周计划</Link>
                  <Link className="text-12 text-ink-muted no-underline hover:text-action" href="/preparation">调整安排</Link>
                </div>
              } />
              <div className="border-t border-line">
                <ScheduleOverview part="items" compact />
              </div>
            </section>

            <section className="min-w-0">
              <SectionHead title="最近报告" className="mt-0" action={<Link className="text-12 text-ink-muted no-underline hover:text-action" href="/results">全部报告</Link>} />
              {resultGroups.length ? (
                <ul className="m-0 list-none border-t border-line p-0">
                  {resultGroups.slice(0, 5).map((group) => {
                    const latest = group.rows[0]!;
                    return (
                      <li key={group.goal}>
                        <Link className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-5 border-b border-line-quiet py-3.5 no-underline transition-colors hover:text-action" href={`/research/${latest.task_id}/report`}>
                          <span className="min-w-0 truncate text-14 text-ink [overflow-wrap:anywhere]">{goalSubject(group.goal)}</span>
                          <span className="flex items-center justify-end gap-2 whitespace-nowrap text-12 text-ink-muted">
                            <span>{latest.status === "partial" ? "部分完成" : "已完成"}</span>
                            <span aria-hidden="true">·</span>
                            <span className="tabular-nums">{when(latest.updated_at).slice(5, 10)}</span>
                            {group.rows.length > 1 ? <span className="tabular-nums">{group.rows.length} 版</span> : null}
                            <Icon name="chevron" size={13} />
                          </span>
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              ) : (
                <p className="m-0 border-t border-line py-4 text-13 leading-[1.6] text-ink-muted">完成一次面试准备后，报告会出现在这里。</p>
              )}
            </section>
          </div>

          <section className="min-w-0 border-t border-line pt-5">
            <SectionHead title="本周安排" className="mt-0" action={
              <Link className="text-12 text-ink-muted no-underline hover:text-action" href="/preparation?view=week">打开练习计划</Link>
            } />
            <ScheduleOverview part="week" />
          </section>
        </div>
      ) : null}
    </div>
  );
}
