"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ErrorNotice, LoadingRegion } from "../components/ui/states";
import { dropSupersededWaiting, fetchTaskOverview, type OverviewTask } from "../lib/task-catalog";
import { goalSubject } from "../lib/goal-label";
import ScheduleOverview from "../components/schedule-overview";
import Icon from "../components/ui/icon";
import { fetchSchedule, scheduleWeek, scheduleWeekItems, type Schedule } from "../lib/preparation-schedule-api";
import { fetchProfile } from "../lib/profile-api";
import { fetchRoles } from "../lib/roles-api";
import { retryAfterSessionRace } from "../lib/session-retry";
import { Button } from "../components/ui/shadcn";
const quietLink = "inline-flex min-h-7 items-center text-14 text-action-text no-underline hover:text-action-hover hover:underline";

function primaryAction(row: OverviewTask): { href: string; label: string } {
  const href = `/research/${row.task_id}`;
  if (row.pending_action === "review_questions") return { href: `${href}/plan`, label: "确认方案并补充" };
  if (row.pending_action === "questions") return { href, label: "补充信息" };
  if (row.pending_action === "confirmation") return { href: `${href}/plan`, label: "确认并开始" };
  if (row.report_available && (row.status === "succeeded" || row.status === "partial")) {
    return { href: `${href}/report`, label: "查看报告" };
  }
  if (["failed", "cancelled", "paused", "reconciling", "retry_wait"].includes(row.status)) {
    return { href: `${href}/recovery`, label: "查看中断原因" };
  }
  return { href, label: "查看进度" };
}

function when(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "未记录";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function dayText(value: string): string {
  const date = new Date(`${value}T00:00:00`);
  if (Number.isNaN(date.getTime())) return "";
  return `${date.getMonth() + 1}月${date.getDate()}日 周${"日一二三四五六"[date.getDay()]}`;
}

function pendingLabel(row: OverviewTask): string {
  if (row.pending_action === "confirmation") return "待确认";
  if (row.pending_action === "review_questions") return "待确认并补充";
  return "待补充";
}

/* 「待确认 · 2026-12-16 13:46」只说了状态和时间，用户不知道要确认什么、为什么要确认。
   这里把卡在哪一步、要做什么写清楚。 */
function waitingNote(row: OverviewTask): string {
  if (row.pending_action === "confirmation") return "准备方案已经生成，等你确认后才会开始分析。确认前可以先调整方案。";
  /* 方案还没确认时也会有未答的追问；这时只说「整理了几项补充内容，等你核对」
     与实际要做的两件事不符，用户点进去才发现还要确认方案。 */
  if (row.pending_action === "review_questions") return "准备方案已经生成，还有几道关于你经历的追问没回答；确认方案并答完才会开始分析。";
  if (row.pending_action === "questions") return "还有几道关于你经历的追问没回答，答完才能继续分析。";
  return "这项准备还缺一些信息，补齐后继续。";
}

function waitingActionLabel(row: OverviewTask): string {
  if (row.pending_action === "confirmation") return "确认后开始";
  if (row.pending_action === "review_questions") return "确认方案并补充";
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
    retryAfterSessionRace(() => fetchTaskOverview(controller.signal))
      .then((value) => { if (!controller.signal.aborted) setOverview(value); })
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [refresh]);

  // 首页的“今天 / 本周 / 待安排”是同一份排期的三个切面，
  // 只取一次，避免三块各自加载、各自报错、各自刷新。
  useEffect(() => {
    let active = true;
    retryAfterSessionRace(fetchSchedule)
      .then((value) => { if (active) { setSchedule(value); setScheduleFailed(false); } })
      .catch(() => { if (active) setScheduleFailed(true); });
    return () => { active = false; };
  }, [refresh]);

  useEffect(() => {
    let active = true;
    Promise.allSettled([
      retryAfterSessionRace(fetchProfile),
      retryAfterSessionRace(() => fetchRoles()),
    ]).then(([profile, roles]) => {
      if (!active) return;
      if (profile.status === "rejected" && roles.status === "rejected") return;
      const content = profile.status === "fulfilled" ? profile.value.content : null;
      setSetup({
        hasProfile: Boolean(content && (content.basics.summary.trim() || content.basics.target.trim() ||
          content.work.length || content.projects.length || content.learning.length)),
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
  const needsSetup = setup !== null && (!setup.hasProfile || (!setup.hasRoles && !overview?.results.length));
  const firstWaiting = waitingGroups[0]?.[0];
  const latestResult = resultGroups[0]?.rows[0];
  const focus: {
    eyebrow: string;
    title: string;
    note: string;
    action: { href: string; label: string };
    secondary?: { href: string; label: string };
  } = (() => {
    if (needsSetup) {
      if (setup && !setup.hasProfile) {
        return {
          eyebrow: "下一步",
          title: "先补全个人背景",
          note: "导入简历或手动写一段经历，系统才能判断岗位要求与你的匹配度。",
          action: { href: "/profile", label: "完善个人背景" },
        };
      }
      return {
        eyebrow: "下一步",
        title: "添加一个目标岗位",
        note: "从牛客公开岗位里挑一个，或粘贴招聘链接。",
        action: { href: "/roles", label: "去找岗位" },
      };
    }
    if (firstWaiting) {
      return {
        eyebrow: waitingGroups.length > 1 ? `${waitingGroups.length} 项待处理` : "下一步",
        title: goalSubject(firstWaiting.goal),
        note: `${pendingLabel(firstWaiting)} · ${when(firstWaiting.updated_at)}。${waitingNote(firstWaiting)}`,
        action: primaryAction(firstWaiting),
        secondary: waitingGroups.length > 1 ? { href: "/research/history", label: "查看全部" } : undefined,
      };
    }
    if (todayItems.length) {
      return {
        eyebrow: "下一步",
        title: `今天有 ${todayItems.length} 项安排`,
        note: `共 ${todayMinutes} 分钟，完成后逐项记录进展。`,
        action: { href: "/preparation?view=today", label: "开始今天的安排" },
      };
    }
    if (pendingCount) {
      return {
        eyebrow: "下一步",
        title: `还有 ${pendingCount} 项没排进日程`,
        note: "在每日安排里给它们挑一个时间。",
        action: { href: "/preparation?view=pending", label: "安排时间" },
      };
    }
    if (latestResult) {
      return {
        eyebrow: "下一步",
        title: "开始下一轮面试准备",
        note: `上次报告：${goalSubject(latestResult.goal)} · ${when(latestResult.updated_at).slice(0, 10)}`,
        action: { href: "/research/new", label: "开始准备" },
        secondary: { href: `/research/${latestResult.task_id}/report`, label: "查看上次报告" },
      };
    }
    return {
      eyebrow: "下一步",
      title: "开始第一次面试准备",
      note: "选定岗位后，系统会对照要求整理面试重点、练习安排和可引用资料。",
      action: { href: "/research/new", label: "开始准备" },
    };
  })();
  const todayLabel = schedule?.today ? dayText(schedule.today) : null;
  /* The product's four steps, shown as one strip. A first-time visitor has no
     way to learn what this app does from a single "next step" card; the strip
     names the steps, marks which ones already have content, and links each one
     to the page that owns it. */
  const steps = [
    { href: "/profile", label: "我的背景", detail: setup?.hasProfile ? "已填写" : "待填写", done: Boolean(setup?.hasProfile) },
    { href: "/roles", label: "目标岗位", detail: setup?.hasRoles ? "已添加" : "待添加", done: Boolean(setup?.hasRoles) },
    { href: "/research/new", label: "开始准备", detail: overview?.results.length ? "已完成过" : "待开始", done: Boolean(overview?.results.length) },
    { href: "/results", label: "查看报告", detail: resultGroups.length ? `${resultGroups.length} 份` : "暂无", done: Boolean(resultGroups.length) },
  ];
  /* 第一个还没完成的步骤才是"下一步"。之前四步全部同色，用户看不出自己
     站在流程的哪一步，也看不出哪些已经做完了。 */
  const nextStepIndex = steps.findIndex((step) => !step.done);

  return (
    <div className="mx-auto flex w-full min-w-0 flex-1 flex-col gap-8 pb-20">
      <header className="flex min-w-0 flex-col gap-1 pt-2">
        <h1 className="m-0 text-28 leading-[1.1] font-(--weight-title) tracking-[-0.03em] text-ink">求职准备</h1>
        <p className="m-0 text-15 leading-[1.6] text-ink-secondary">补齐背景、选定岗位，系统对照岗位要求整理面试重点和可引用的资料。</p>
      </header>

      {/* 四步流程条只在还有步骤没完成时出现：四步全部做完时，它和侧栏的四个入口
          一一重复，页面顶部却多占一整块白面，把真正要做的事往下挤。
          已完成的步骤在侧栏里随时能到，这里不需要再列一遍。 */}
      {setup && nextStepIndex !== -1 ? (
        <nav aria-label="准备流程" className="min-w-0 rounded-card bg-paper px-2 py-1">
          {/* Steps sit at their natural width with a chevron between them; an
              equal-width grid stretched four short labels across the whole
              page and left them looking like four unrelated links. */}
          <ol className="m-0 flex list-none flex-wrap items-center gap-x-1 gap-y-1 p-0">
            {steps.map((step, index) => (
              <li key={step.href} className="flex min-w-0 items-center gap-x-1">
                <Link href={step.href} className="flex min-w-0 items-center gap-3 rounded-control px-4 py-3.5 no-underline transition-colors hover:bg-surface-row">
                  {/* 三种状态靠形状区分，不只靠颜色：已完成打勾，当前步骤实心编号，
                      之后未开始的步骤空心描边。 */}
                  <span aria-hidden="true" className={`grid size-6 flex-none place-items-center rounded-full text-12 font-(--weight-section) tabular-nums ${step.done
                    ? "bg-surface-muted text-ink-secondary"
                    : index === nextStepIndex
                      ? "bg-action text-white"
                      : "border border-line-strong bg-paper text-ink-muted"}`}>
                    {step.done ? <Icon name="check" size={13} /> : index + 1}
                  </span>
                  <span className="min-w-0">
                    <span className="block truncate text-15 font-(--weight-control) text-ink">{step.label}</span>
                    <span className={`block truncate text-13 ${step.done ? "text-ink-muted" : index === nextStepIndex ? "font-(--weight-control) text-ink-secondary" : "text-ink-muted"}`}>{step.detail}</span>
                  </span>
                </Link>
                {index < steps.length - 1 ? <Icon name="chevron" size={14} className="flex-none text-line-strong" /> : null}
              </li>
            ))}
          </ol>
        </nav>
      ) : null}

      {error ? <ErrorNotice title="无法读取待办与报告" actions={
        <Button variant="secondary" type="button" onClick={() => { setError(false); setRefresh((value) => value + 1); }}>重新读取</Button>
      }>请稍后重试。</ErrorNotice> : null}
      {scheduleFailed && !schedule ? <p className="m-0 text-12 text-ink-muted" role="alert">
        练习安排暂时没有读到。<Link className="text-action-text" href="/preparation">去每日安排查看</Link>
      </p> : null}
      {!overview && !error ? <LoadingRegion label="正在读取…" /> : null}

      {overview && !error ? (
        <section aria-labelledby="focus-title" className="min-w-0 rounded-card bg-paper px-6 py-6 md:px-8 md:py-7">
          <p className="m-0 text-13 font-(--weight-control) text-ink-muted">{focus.eyebrow}</p>
          {/* 与下方「今天的练习」「最近报告」同为这一页的区块标题，字号统一；
              之前比它们大一档，看起来像另一层内容。 */}
          <h2 id="focus-title" className="m-0 mt-1.5 text-20 leading-[1.3] font-(--weight-section) tracking-[-0.015em] text-ink [overflow-wrap:anywhere]">{focus.title}</h2>
          <p className="m-0 mt-2 max-w-[60ch] text-15 leading-[1.65] text-ink-secondary">{focus.note}</p>
          <div className="mt-6 flex flex-wrap items-center gap-x-6 gap-y-3">
            <Button asChild><Link href={focus.action.href}>{focus.action.label}</Link></Button>
            {focus.secondary ? <Link className="text-15 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline" href={focus.secondary.href}>{focus.secondary.label}</Link> : null}
          </div>
          {waitingGroups.length > 1 ? (
            <ul className="m-0 mt-6 list-none border-t border-line-quiet p-0">
              {waitingGroups.slice(1, 4).map((group) => {
                const row = group[0]!;
                const action = primaryAction(row);
                return (
                  <li key={row.task_id} className="flex min-w-0 items-center gap-4 border-b border-line-quiet py-3 last:border-b-0">
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-13 font-(--weight-control) text-ink">{goalSubject(row.goal)}</span>
                      <span className="mt-0.5 block text-11 text-ink-muted">{pendingLabel(row)} · {waitingActionLabel(row)}</span>
                    </span>
                    <Link className="flex-none text-12 text-action-text no-underline hover:underline" href={action.href}>{action.label}</Link>
                  </li>
                );
              })}
            </ul>
          ) : null}
          {!needsSetup && week && weekCount ? (
            <div className="mt-6 border-t border-line-quiet pt-3">
              <div className="flex items-baseline justify-between gap-4 pb-2">
                <span className="text-11 font-(--weight-control) tracking-[0.04em] text-ink-muted">本周</span>
                <span className="text-11 tabular-nums text-ink-muted">{weekCount} 项 · {weekMinutes} 分钟</span>
              </div>
              <ol className="m-0 flex list-none gap-1 p-0">
                {weekDays.map((day) => (
                  <li key={day.key} className="min-w-0 flex-1">
                    <Link href={`/preparation?view=week&date=${day.key}`} title={`${day.count ? `${day.count} 项 ${day.minutes} 分钟` : "未安排"}，点击查看当天安排`}
                      className={`flex min-h-11 flex-col items-center justify-center gap-0.5 rounded-[8px] text-11 no-underline transition-colors hover:bg-surface-muted ${day.isToday ? "bg-action-tint text-action-text" : day.count ? "bg-surface-soft text-ink-secondary" : "text-ink-muted"}`}>
                      <span>{day.isToday ? "今天" : `周${day.label}`}</span>
                      <span className={`tabular-nums ${day.count ? "font-(--weight-control) text-ink" : ""}`}>{day.count ? `${day.count} 项` : "—"}</span>
                    </Link>
                  </li>
                ))}
              </ol>
            </div>
          ) : null}
        </section>
      ) : null}

      {todayItems.length > 0 && schedule ? (
        <section aria-labelledby="today-practice-title" className="min-w-0">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 pb-2.5">
            <h2 id="today-practice-title" className="m-0 text-20 font-(--weight-section) text-ink">今天的练习</h2>
            <Link className={quietLink} href="/preparation?view=today">全部练习</Link>
          </div>
          <div className="rounded-card bg-paper pt-1 pb-2">
            <ScheduleOverview part="items" compact schedule={schedule} onSchedule={setSchedule} />
          </div>
        </section>
      ) : null}

      {resultGroups.length ? (
        <section aria-labelledby="recent-reports-title" className="min-w-0">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 pb-2.5">
            <h2 id="recent-reports-title" className="m-0 text-20 font-(--weight-section) text-ink">最近报告</h2>
            <Link className={quietLink} href="/results">全部报告</Link>
          </div>
          <ul className="m-0 list-none rounded-card bg-paper px-6 py-1">
            {resultGroups.slice(0, 3).map((group) => {
              const latest = group.rows[0]!;
              return (
                <li key={group.goal}>
                  {/* 整行可点但看起来和静态文字一样，用户不会知道这里能进报告：
                      和上面的「全部报告」一样给出蓝色入口文字。 */}
                  <Link className="flex min-w-0 items-baseline justify-between gap-4 border-b border-line-quiet py-3.5 no-underline transition-colors last:border-b-0" href={`/research/${latest.task_id}/report`}>
                    <span className="min-w-0 truncate text-15 text-ink">{goalSubject(group.goal)}</span>
                    <span className="flex flex-none items-baseline gap-4">
                      <span className="text-13 tabular-nums text-ink-muted">{when(latest.updated_at).slice(0, 10)}</span>
                      <span className="text-13 font-(--weight-control) text-action-text">查看报告</span>
                    </span>
                  </Link>
                </li>
              );
            })}
          </ul>
        </section>
      ) : null}

      {blocked.length ? (
        <details className="min-w-0">
          <summary className="flex cursor-pointer list-none items-baseline justify-between gap-4 py-1 text-12 font-(--weight-control) text-action-text marker:content-none hover:text-action-hover [&::-webkit-details-marker]:hidden">
            <span>没有生成报告的记录</span>
            <span className="tabular-nums">{blocked.length} 项</span>
          </summary>
          <ul className="m-0 list-none p-0">
            {blocked.slice(0, 3).map((row) => (
              <li key={row.task_id} className="flex min-w-0 items-center gap-4 border-b border-line-quiet py-2.5">
                <span className="min-w-0 flex-1 truncate text-13 text-ink-secondary">{goalSubject(row.goal)}</span>
                <Link className="flex-none text-12 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline" href={`/research/${row.task_id}/recovery`}>查看原因</Link>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}
