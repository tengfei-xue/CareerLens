"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import Icon from "../components/ui/icon";
import { ErrorNotice, LoadingRegion } from "../components/ui/states";
import { dropSupersededWaiting, fetchTaskOverview, type OverviewTask } from "../lib/task-catalog";
import { goalSubject } from "../lib/goal-label";
import ScheduleOverview from "../components/schedule-overview";
import { fetchSchedule, scheduleWeek, scheduleWeekItems, type Schedule } from "../lib/preparation-schedule-api";
import { fetchProfile } from "../lib/profile-api";
import { fetchRoles } from "../lib/roles-api";
import { Button } from "../components/ui/shadcn";
import { StatusChip } from "../components/ui/card";
const quietLink = "inline-flex min-h-7 items-center text-12 text-ink-muted no-underline hover:text-action";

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

function waitingActionLabel(row: OverviewTask): string {
  if (row.pending_action === "confirmation") return "确认后开始";
  if (row.pending_action === "review_questions") return "核对补充内容";
  return "补充信息";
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

// 同一目标的多份报告合并成一条，每份报告作为可单独打开的入口，避免同一标题重复占行。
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
  const [setup, setSetup] = useState<{ hasProfile: boolean; hasRoles: boolean } | null>(null);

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

  useEffect(() => {
    let active = true;
    Promise.allSettled([fetchProfile(), fetchRoles()]).then(([profile, roles]) => {
      if (!active) return;
      if (profile.status === "rejected" && roles.status === "rejected") return;
      const content = profile.status === "fulfilled" ? profile.value.content : null;
      setSetup({
        hasProfile: Boolean(content && (content.basics.summary.trim() || content.work.length || content.projects.length || content.learning.length)),
        hasRoles: roles.status === "fulfilled" ? roles.value.length > 0 : true,
      });
    });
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
  const week = schedule ? scheduleWeek(schedule.today) : null;
  const weekDays = (() => {
    if (!schedule || !week) return [];
    const weekItems = scheduleWeekItems(schedule);
    const base = new Date(`${week.start}T00:00:00Z`);
    return Array.from({ length: 7 }, (_, index) => {
      const date = new Date(base);
      date.setUTCDate(base.getUTCDate() + index);
      const key = date.toISOString().slice(0, 10);
      const items = weekItems.filter((item) => item.scheduled_date === key);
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
  const todayItems = schedule ? schedule.items.filter((item) => item.scheduled_date === schedule.today && item.status !== "skipped") : [];
  const todayMinutes = todayItems.reduce((sum, item) => sum + item.estimated_minutes, 0);
  const needsSetup = setup !== null && (!setup.hasProfile || !setup.hasRoles);
  const flowSteps = [
    { index: 1, title: "导入简历", note: "让系统了解你的背景", href: "/profile", done: setup?.hasProfile ?? false },
    { index: 2, title: "选定目标岗位", note: "推荐岗位或粘贴招聘信息", href: "/roles", done: setup?.hasRoles ?? false },
    { index: 3, title: "生成面试准备", note: "对照差距，产出报告和练习", href: "/research/new", done: resultGroups.length > 0 },
    { index: 4, title: "每天练习，面试前看报告", note: "练习按天排，报告随时回看", href: "/preparation", done: false },
  ];
  const firstOpenStep = flowSteps.find((step) => !step.done && step.index < 4) ?? flowSteps[2]!;

  return (
    <div className="mx-auto flex w-full min-w-0 max-w-[1080px] flex-1 flex-col gap-6 pb-16">
      <header className="flex min-w-0 flex-col gap-1.5 pb-1">
        <p className="m-0 text-13 leading-[1.5] tabular-nums font-(--weight-control) text-ink-muted">{dateLabel}</p>
        <h1 className="m-0 text-34 leading-[1.1] font-(--weight-title) tracking-[-0.03em] text-ink">{needsSetup ? "开始求职准备" : "今天"}</h1>
      </header>

      {error ? <ErrorNotice title="无法读取待办与报告" actions={
        <Button variant="secondary" type="button" onClick={() => { setError(false); setRefresh((value) => value + 1); }}>重新读取</Button>
      }>请稍后重试。</ErrorNotice> : null}

      {!overview && !error ? <LoadingRegion label="正在读取…" /> : null}

      {needsSetup ? (
        <section className="min-w-0 overflow-hidden rounded-card bg-paper" aria-labelledby="setup-title">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2 px-5 pt-4 pb-2">
            <h2 id="setup-title" className="m-0 text-16 font-(--weight-section) text-ink">从这里开始</h2>
            <Button size="sm" asChild><Link href={firstOpenStep.href}>{firstOpenStep.index === 1 ? "导入简历" : firstOpenStep.index === 2 ? "去选岗位" : "新建面试准备"}</Link></Button>
          </div>
          <ol className="m-0 grid list-none gap-0 p-0">
            {flowSteps.map((step) => (
              <li key={step.index} className="border-t border-line-quiet first:border-t-0">
                <Link className="group flex min-w-0 items-center gap-x-4 px-5 py-3 no-underline hover:bg-surface-row" href={step.href}>
                  <span className={`flex size-6 flex-none items-center justify-center rounded-full text-12 tabular-nums ${step.done ? "bg-action-tint text-action-text" : "bg-surface-muted text-ink-secondary"}`}>{step.done ? <Icon name="check" size={12} /> : step.index}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block text-14 font-(--weight-control) text-ink group-hover:text-action">{step.title}</span>
                    <span className="mt-0.5 block text-12 text-ink-muted">{step.note}</span>
                  </span>
                  {step.done ? <span className="flex-none text-12 text-ink-muted">已完成</span> : null}
                  <Icon name="chevron" size={12} className="flex-none text-ink-muted" />
                </Link>
              </li>
            ))}
          </ol>
        </section>
      ) : null}

      {overview ? (
        <>
          {waitingGroups.length ? (
            <section className="min-w-0 overflow-hidden rounded-card bg-paper" aria-labelledby="waiting-title">
              <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-5 pt-4 pb-2">
                <h2 id="waiting-title" className="m-0 flex items-baseline gap-2 text-16 font-(--weight-section) text-ink">
                  现在需要你处理
                  <span className="text-12 font-normal tabular-nums text-ink-muted">{waitingGroups.length} 项</span>
                </h2>
                <Link className={quietLink} href="/research/history">查看全部</Link>
              </div>
              <ul className="m-0 list-none p-0">
                {waitingGroups.slice(0, 3).map((group) => {
                  const row = group[0]!;
                  const action = primaryAction(row);
                  return (
                    <li key={row.task_id} className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-4 gap-y-2 border-b border-line-quiet px-5 py-3.5 last:border-b-0 max-md:grid-cols-[auto_minmax(0,1fr)]">
                      <StatusChip tone="warning">{pendingLabel(row)}</StatusChip>
                      <span className="min-w-0">
                        <span className="block min-w-0 text-14 leading-[1.45] font-(--weight-control) text-ink [overflow-wrap:anywhere]">{goalSubject(row.goal)}</span>
                        <span className="mt-0.5 block text-12 text-ink-muted">{waitingActionLabel(row)} · {when(row.updated_at)}</span>
                      </span>
                      <Button size="sm" asChild className="flex-none max-md:col-start-2 max-md:justify-self-start">
                        <Link href={action.href}>{action.label}</Link>
                      </Button>
                    </li>
                  );
                })}
              </ul>
            </section>
          ) : null}

          <div className="grid min-w-0 gap-6 lg:grid-cols-[minmax(0,1fr)_300px] lg:items-start">
          <div className="flex min-w-0 flex-col gap-5">
          <section className="min-w-0 overflow-hidden rounded-card bg-paper">
            <div className="flex items-baseline justify-between gap-4 px-5 pt-5 pb-2">
              <div className="min-w-0">
                <h2 className="m-0 text-20 leading-[1.3] font-(--weight-section) tracking-[-0.015em] text-ink">今天的练习</h2>
                {schedule ? <p className="mt-1 mb-0 text-13 tabular-nums text-ink-secondary">{todayItems.length ? `今天 ${todayItems.length} 项 · ${todayMinutes} 分钟` : "今天没有安排练习"}</p> : null}
              </div>
              <Link className={quietLink} href="/preparation">打开每日练习</Link>
            </div>
            {scheduleFailed && !schedule ? <p role="alert" className="m-0 px-5 pb-4 text-13 text-ink-secondary">每日练习暂时没有读到。<Link className="text-action" href="/preparation">在每日练习里重试</Link></p> : null}
            {!schedule && !scheduleFailed ? <div className="px-5 pb-4"><LoadingRegion label="正在读取每日练习…" /></div> : null}
            {schedule ? <div className="min-w-0 pt-0.5">
              <ScheduleOverview part="items" compact schedule={schedule} onSchedule={setSchedule} />
              {week ? (
                <div className="px-5 pt-4 pb-3">
                  <div className="flex items-baseline justify-between gap-4 pb-1.5">
                    <span className="text-11 font-(--weight-control) tracking-[0.04em] text-ink-muted">本周安排</span>
                    <span className="text-12 tabular-nums text-ink-muted">{weekCount} 项 · {weekMinutes} 分钟</span>
                  </div>
                  <ol className="m-0 flex min-w-0 list-none items-stretch gap-1 p-0">
                    {weekDays.map((day) => (
                      <li key={day.key} className="flex min-w-0 flex-1">
                        <Link href={`/preparation?view=week&date=${day.key}`} title={`${day.count ? `${day.count} 项 ${day.minutes} 分钟` : "未安排"}，点击查看当天安排`}
                          className={`flex min-w-0 flex-1 flex-col items-center gap-1 rounded-[8px] py-1.5 text-11 no-underline transition-colors hover:bg-surface-muted ${day.isToday ? "bg-action-tint text-action-text" : day.count ? "bg-surface-soft text-ink-secondary" : "text-ink-muted"}`}>
                          <span>{day.isToday ? "今天" : `周${day.label}`}</span>
                          <span className={`tabular-nums ${day.count ? "font-(--weight-control) text-ink" : ""}`}>{day.count ? `${day.count} 项` : "—"}</span>
                        </Link>
                      </li>
                    ))}
                  </ol>
                </div>
              ) : null}
              <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 bg-surface-row px-5 py-3">
                <span className="text-13 text-ink-secondary">{pendingCount ? `还有 ${pendingCount} 项练习没有排时间` : weekCount ? "本周练习都已排定" : "本周还没有练习，完成一次面试准备后可以排进来"}</span>
                <Link className="inline-flex min-h-7 items-center gap-1 text-13 font-(--weight-control) text-action no-underline hover:underline" href={pendingCount ? "/preparation?view=pending" : "/preparation?view=week"}>
                  {pendingCount ? "安排时间" : weekCount ? "查看本周" : "去安排"}<Icon name="chevron" size={12} />
                </Link>
              </div>
            </div> : null}
          </section>

          </div>

          <aside className="flex min-w-0 flex-col gap-6">
            <section className="min-w-0 rounded-card bg-paper p-4" aria-labelledby="recent-reports-title">
              <div className="flex items-baseline justify-between gap-4 pb-1.5">
                <h2 id="recent-reports-title" className="m-0 text-16 font-(--weight-section) text-ink">最近生成的报告</h2>
                <Link className={quietLink} href="/results">全部报告</Link>
              </div>
              {resultGroups.length ? (
                <ul className="m-0 list-none p-0">
                  {resultGroups.slice(0, 3).map((group) => {
                    const latest = group.rows[0]!;
                    return (
                      <li key={group.goal} className="border-b border-line-quiet last:border-b-0">
                        <Link className="-mx-2 flex min-w-0 items-start gap-x-3 rounded-[6px] px-2 py-3 no-underline hover:bg-surface-row hover:text-action" href={`/research/${latest.task_id}/report`}>
                          <span className="min-w-0 flex-1">
                            <span className="block text-13 leading-[1.45] font-(--weight-control) text-ink [overflow-wrap:anywhere]">{goalSubject(group.goal)}</span>
                            <span className="mt-1 flex items-baseline gap-x-2 text-11 tabular-nums text-ink-muted">
                              <span>{when(latest.updated_at)}</span>
                            </span>
                          </span>
                          <Icon name="chevron" size={12} className="mt-1 flex-none text-ink-muted" />
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              ) : <p className="m-0 py-4 text-12 text-ink-muted">完成一次准备后，报告会出现在这里。</p>}
            </section>

            <nav className="min-w-0 overflow-hidden rounded-card bg-paper" aria-label="接下来">
                <Link className="flex min-w-0 items-baseline justify-between gap-4 border-b border-line-quiet px-4 py-3 text-13 text-ink no-underline last:border-b-0 hover:bg-surface-row" href={pendingCount ? "/preparation?view=pending" : "/preparation?view=week"}>
                  <span className="min-w-0 truncate">{pendingCount ? "把练习排进本周" : "查看本周练习安排"}</span>
                  <Icon name="chevron" size={12} className="flex-none text-ink-muted" />
                </Link>
                <Link className="flex min-w-0 items-baseline justify-between gap-4 border-b border-line-quiet px-4 py-3 text-13 text-ink no-underline last:border-b-0 hover:bg-surface-row" href="/sources">
                  <span className="min-w-0 truncate">为岗位补充资料</span>
                  <Icon name="chevron" size={12} className="flex-none text-ink-muted" />
                </Link>
                <Link className="flex min-w-0 items-baseline justify-between gap-4 border-b border-line-quiet px-4 py-3 text-13 text-ink no-underline last:border-b-0 hover:bg-surface-row" href="/profile">
                  <span className="min-w-0 truncate">核对个人背景</span>
                  <Icon name="chevron" size={12} className="flex-none text-ink-muted" />
                </Link>
            </nav>

            {blocked.length ? (
              <details className="min-w-0 rounded-card bg-paper p-4">
                <summary className="flex cursor-pointer list-none items-baseline justify-between gap-4 py-1 marker:content-none [&::-webkit-details-marker]:hidden">
                  <span className="text-13 font-(--weight-section) text-ink">没有完成的准备</span>
                  <span className="text-12 tabular-nums text-ink-muted">{blocked.length} 项</span>
                </summary>
                <ul className="m-0 list-none border-t border-line-quiet p-0">
                  {blocked.map((row) => (
                    <li key={row.task_id} className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2 border-b border-line-quiet py-2.5 last:border-b-0">
                      <span className="min-w-0 flex-1 truncate text-13 text-ink-secondary">{goalSubject(row.goal)}</span>
                      <span className="flex-none text-12 text-ink-muted">{row.status === "retry_wait" ? "等待恢复" : "没有生成报告"}</span>
                      <Button variant="quiet" size="sm" asChild className="flex-none">
                        <Link href={`/research/${row.task_id}/recovery`}>查看原因</Link>
                      </Button>
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </aside>
          </div>
        </>
      ) : null}
    </div>
  );
}
