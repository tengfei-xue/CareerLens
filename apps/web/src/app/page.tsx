"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import Icon from "../components/ui/icon";
import { ErrorNotice, LoadingRegion } from "../components/ui/states";
import { dropSupersededWaiting, fetchTaskOverview, type OverviewTask } from "../lib/task-catalog";
import { goalSubject } from "../lib/goal-label";
import ScheduleOverview from "../components/schedule-overview";
import { practiceLine } from "../lib/practice-label";
import { fetchSchedule, scheduleWeek, type Schedule } from "../lib/preparation-schedule-api";
import { Button } from "../components/ui/shadcn";
import { Card, CardHeader, StatusChip } from "../components/ui/card";
const quietLink = "text-12 text-ink-muted no-underline hover:text-action";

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
function dedupeWaiting(rows: OverviewTask[]): OverviewTask[] {
  const seen = new Set<string>();
  const out: OverviewTask[] = [];
  for (const row of [...rows].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at))) {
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
  const [schedule, setSchedule] = useState<Schedule | null>(null);
  const [scheduleFailed, setScheduleFailed] = useState(false);
  const [error, setError] = useState(false);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    fetchTaskOverview(controller.signal)
      .then((value) => { if (!controller.signal.aborted) setOverview(value); })
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [refresh]);

  // 首页的“今天 / 本周 / 待安排”是同一份排期的三个切面，
  // 只取一次，避免三块各自加载、各自报错、各自刷新。
  useEffect(() => {
    let active = true;
    fetchSchedule()
      .then((value) => { if (active) { setSchedule(value); setScheduleFailed(false); } })
      .catch(() => { if (active) setScheduleFailed(true); });
    return () => { active = false; };
  }, [refresh]);

  // 当前任务本身是待办时也要出现在“待你处理”里：它是当前任务不代表用户已经看到了它。
  const current = overview?.current;
  const waiting = overview?.waiting ?? [];
  const pendingRows = current?.pending_action && !waiting.some((row) => row.task_id === current.task_id)
    ? [current, ...waiting]
    : waiting;
  const waitingGroups = groupWaiting(dropSupersededWaiting(dedupeWaiting(pendingRows), overview?.results ?? []));
  const resultGroups = groupResults(overview?.results ?? []);
  const blocked = overview?.blocked ?? [];
  const now = new Date();
  const dateLabel = new Intl.DateTimeFormat("zh-CN", { month: "long", day: "numeric", weekday: "long" }).format(now);
  const lead = waitingGroups[0]?.[0];
  const rest = waitingGroups.slice(1);
  const week = schedule ? scheduleWeek(schedule.today) : null;
  const weekDays = (() => {
    if (!schedule || !week) return [];
    const base = new Date(`${week.start}T00:00:00Z`);
    return Array.from({ length: 7 }, (_, index) => {
      const date = new Date(base);
      date.setUTCDate(base.getUTCDate() + index);
      const key = date.toISOString().slice(0, 10);
      const items = schedule.items.filter((item) => item.scheduled_date === key && item.status !== "skipped");
      return {
        key,
        label: ["一", "二", "三", "四", "五", "六", "日"][index]!,
        count: items.length,
        minutes: items.reduce((sum, item) => sum + item.estimated_minutes, 0),
        isToday: key === schedule.today,
      };
    });
  })();
  const weekCount = weekDays.reduce((sum, day) => sum + day.count, 0);
  const weekMinutes = weekDays.reduce((sum, day) => sum + day.minutes, 0);
  const pendingCount = schedule
    ? schedule.items.filter((item) => (!item.scheduled_date || item.scheduled_date < schedule.today) && !["completed", "skipped"].includes(item.status)).length
    : 0;
  const pendingItems = schedule
    ? schedule.items
        .filter((item) => (!item.scheduled_date || item.scheduled_date < schedule.today) && !["completed", "skipped"].includes(item.status))
        .sort((a, b) => a.priority - b.priority)
    : [];

  return (
    <div className="mx-auto flex w-full min-w-0 max-w-[1120px] flex-1 flex-col pb-10">
      <header className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-6 gap-y-2 pb-6">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-4 gap-y-1">
        <h1 className="m-0 text-26 leading-[1.15] font-(--weight-title) tracking-[-0.03em] text-ink">今天</h1>
        <p className="m-0 text-12 leading-[1.5] tabular-nums text-ink-muted">{dateLabel}</p>
        </div>
        <Button variant="quiet" size="sm" asChild><Link href="/research/new">开始准备</Link></Button>
      </header>

      {error ? <ErrorNotice title="无法读取待办与报告" actions={
        <Button variant="secondary" type="button" onClick={() => { setError(false); setRefresh((value) => value + 1); }}>重新读取</Button>
      }>请稍后重试。</ErrorNotice> : null}

      {!overview && !error ? <div className="pt-8"><LoadingRegion label="正在读取…" /></div> : null}

      {overview ? (
        <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_300px] items-start gap-x-8 gap-y-6 max-xl:grid-cols-1">
          <div className="flex min-w-0 flex-col gap-6">
          <Card>
            <CardHeader title="待你处理" meta={lead ? `${waitingGroups.length} 项` : undefined} action={
              lead ? <Link className={quietLink} href="/research/history">全部准备</Link> : undefined
            } />
            {lead ? (
              <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-8 gap-y-4 px-5 pt-2 pb-4">
                <div className="min-w-0">
                  <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5">
                    <StatusChip tone="warning">{pendingLabel(lead)}</StatusChip>
                    <span className="text-12 tabular-nums text-ink-muted">更新于 {when(lead.updated_at)}</span>
                  </div>
                  <h3 className="m-0 mt-2.5 text-20 leading-[1.32] font-(--weight-title) tracking-[-0.02em] text-ink [overflow-wrap:anywhere]">{goalSubject(lead.goal)}</h3>
                </div>
                <Button asChild className="shrink-0"><Link href={primaryAction(lead).href}>{primaryAction(lead).label}</Link></Button>
              </div>
            ) : (
              <p className="m-0 px-5 pt-1 pb-5 text-13 text-ink-secondary">现在没有等你处理的事项。</p>
            )}
            {rest.length ? (
              <ul className="m-0 list-none border-t border-line-quiet p-0">
                {rest.slice(0, 3).map((group) => {
                  const row = group[0]!;
                  return (
                    <li key={row.task_id} className="[&+&]:border-t [&+&]:border-line-quiet">
                      <Link className="flex min-w-0 items-center gap-x-4 px-5 py-2.5 no-underline transition-colors hover:bg-surface-row" href={primaryAction(row).href}>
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
          </Card>

          {blocked.length ? (
            <Card>
              <CardHeader title="没有返回结果的准备" meta={`${blocked.length} 项`} />
              <ul className="m-0 list-none p-0">
                {blocked.map((row) => (
                  <li key={row.task_id} className="[&+&]:border-t [&+&]:border-line-quiet">
                    <div className="flex min-w-0 items-center gap-x-4 px-5 py-3">
                      <span className="min-w-0 flex-1 truncate text-13 text-ink-secondary">{goalSubject(row.goal)}</span>
                      <span className="flex-none text-12 text-ink-muted">{row.status === "retry_wait" ? "等待恢复" : "结果未返回"}</span>
                      <Button variant="secondary" size="sm" asChild className="shrink-0">
                        <Link href={`/research/${row.task_id}/recovery`}>查看原因</Link>
                      </Button>
                    </div>
                  </li>
                ))}
              </ul>
            </Card>
          ) : null}

          <Card>
            <CardHeader title="今日练习" action={<Link className={quietLink} href="/preparation">查看计划</Link>} />
            {scheduleFailed && !schedule ? <p role="alert" className="m-0 px-5 pt-1 pb-5 text-13 text-ink-secondary">练习安排暂时没有读到。<Link className="text-action" href="/preparation">在练习安排里重试</Link></p> : null}
            {!schedule && !scheduleFailed ? <div className="pt-2"><LoadingRegion label="正在读取练习安排…" /></div> : null}
            {schedule ? <div className="min-w-0 pt-1">
              <ScheduleOverview part="items" compact schedule={schedule} onSchedule={setSchedule} />
              <div className="mt-1 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-line-quiet px-5 py-3">
                <span className="text-12 text-ink-secondary">
                  {pendingCount ? `另有 ${pendingCount} 项待安排` : "本周练习都已排定"}
                </span>
                <Link className="inline-flex items-center gap-1 text-12 text-action no-underline hover:underline" href={pendingCount ? "/preparation?view=pending" : "/preparation?view=week"}>
                  {pendingCount ? "安排时间" : "查看本周"}<Icon name="chevron" size={12} />
                </Link>
              </div>
            </div> : null}
          </Card>

          {pendingItems.length ? (
            <Card>
              <CardHeader title="待安排" meta={`${pendingItems.length} 项`} action={<Link className={quietLink} href="/preparation?view=pending">安排时间</Link>} />
              <ul className="m-0 list-none p-0">
                {pendingItems.slice(0, 5).map((item) => (
                  <li key={item.id} className="flex min-w-0 items-baseline gap-4 px-5 py-2.5 [&+&]:border-t [&+&]:border-line-quiet">
                    <span className="min-w-0 flex-1 truncate text-13 text-ink-secondary">{practiceLine(item)}</span>
                    <span className="flex-none text-12 tabular-nums text-ink-muted">{item.estimated_minutes} 分钟</span>
                  </li>
                ))}
              </ul>
            </Card>
          ) : null}
          </div>

          <aside className="flex min-w-0 flex-col gap-6">
            <Card>
              <CardHeader title="本周" action={<Link className={quietLink} href="/preparation?view=week">完整安排</Link>} />
              {schedule ? (
                <div className="px-5 pt-1 pb-4">
                  <p className="m-0 text-12 tabular-nums text-ink-secondary">
                    已排 <span className="text-13 font-(--weight-control) text-ink">{weekCount}</span> 项 · {weekMinutes} 分钟
                  </p>
                  <ol className="m-0 mt-3 grid list-none grid-cols-7 gap-1 p-0">
                    {weekDays.map((day) => (
                      <li key={day.key} className={`flex min-w-0 flex-col items-center gap-1 rounded-[8px] py-1.5 text-11 ${day.isToday ? "bg-action-tint text-action-text" : "text-ink-muted"}`} title={`${day.count ? `${day.count} 项 ${day.minutes} 分钟` : "未安排"}`}>
                        <span>{day.isToday ? "今天" : `周${day.label}`}</span>
                        <span className={`tabular-nums ${day.count ? "font-(--weight-control) text-ink" : ""}`}>{day.count || "—"}</span>
                      </li>
                    ))}
                  </ol>
                  <p className="m-0 mt-3 text-12 text-ink-muted">可投入 {schedule.availability ? `${schedule.availability.weekly_minutes} 分钟` : "未设置"}</p>
                </div>
              ) : <div className="px-5 pb-4"><LoadingRegion label="正在读取…" /></div>}
            </Card>

            <Card>
              <CardHeader title="最近报告" action={<Link className={quietLink} href="/results">全部</Link>} />
              {resultGroups.length ? (
                <ul className="m-0 list-none p-0">
                  {resultGroups.slice(0, 4).map((group) => {
                    const latest = group.rows[0]!;
                    return (
                      <li key={group.goal} className="[&+&]:border-t [&+&]:border-line-quiet">
                        <Link className="flex min-w-0 flex-col gap-0.5 px-5 py-2.5 no-underline hover:bg-surface-row" href={`/research/${latest.task_id}/report`}>
                          <span className="truncate text-13 text-ink">{goalSubject(group.goal)}</span>
                          <span className="text-11 tabular-nums text-ink-muted">{when(latest.updated_at)}</span>
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              ) : <p className="m-0 px-5 pb-4 text-12 text-ink-muted">完成一次准备后，报告会出现在这里。</p>}
            </Card>
          </aside>
        </div>
      ) : null}
    </div>
  );
}
