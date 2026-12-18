"use client";

import { useCallback, useMemo } from "react";
import Link from "next/link";
import { Calendar, ScanSearch } from "lucide-react";
import HomeKpiStrip, { type HomeKpi } from "../components/home/home-kpi";
import HomeNextAction, { type HomeTrackStep } from "../components/home/home-next-action";
import HomeRecentReports from "../components/home/home-recent-reports";
import HomeTodayPractice from "../components/home/home-today-practice";
import HomeWeekCard from "../components/home/home-week-card";
import { useHomeResource } from "../components/home/use-home-resource";
import { BTN_GHOST } from "../components/home/home-surface";
import { fetchDiagnosticSessions } from "../lib/diagnostic-api";
import {
  homeReports,
  homeSteps,
  homeToday,
  homeWeek,
  nextAction,
  type HomeOverview,
  type HomeSetup,
} from "../lib/home-workspace";
import {
  fetchSchedule,
  scheduleWeekItems,
  type Schedule,
} from "../lib/preparation-schedule-api";
import { fetchProfile } from "../lib/profile-api";
import { fetchRoles } from "../lib/roles-api";
import { retryAfterSessionRace } from "../lib/session-retry";
import { fetchTaskOverview } from "../lib/task-catalog";

/* 背景、岗位与岗位匹配只是"有没有内容"的判断：三项各自读取，任何一项失败都不影响其他项，
   读不到的那一项保持未知，不冒充"已完成"或"未开始"。
   首页另要两个计数（岗位数、经历段数）用于概览条：与上面的判断同源，读不到时保持 null，
   概览条显示短横而不是 0。 */
type HomeState = HomeSetup & { rolesCount: number | null; experiences: number | null };

async function loadSetup(signal: AbortSignal): Promise<HomeState> {
  const [profile, roles, diagnostics] = await Promise.allSettled([
    retryAfterSessionRace(() => fetchProfile()),
    retryAfterSessionRace(() => fetchRoles()),
    retryAfterSessionRace(() => fetchDiagnosticSessions()),
  ]);
  if (signal.aborted) throw new Error("aborted");
  const content = profile.status === "fulfilled" ? profile.value.content : null;
  const hasProfile = profile.status === "rejected"
    ? null
    : Boolean(content && (content.basics.summary.trim() || content.basics.target.trim()
      || content.work.length || content.projects.length || content.learning.length));
  return {
    hasProfile,
    hasRoles: roles.status === "rejected" ? null : roles.value.length > 0,
    rolesCount: roles.status === "rejected" ? null : roles.value.length,
    experiences: profile.status === "rejected" || !content
      ? null
      : content.work.length + content.projects.length + content.learning.length,
    diagnostics: diagnostics.status === "rejected" ? null : diagnostics.value,
  };
}

/* 页头的时段问候只按本机时间取小时，不参与任何业务判断。 */
function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 6) return "凌晨好";
  if (hour < 12) return "早上好";
  if (hour < 18) return "下午好";
  return "晚上好";
}

/* Hero 卡底部的四步轨道：把「流程走到哪一步」收成一行，状态沿用 homeSteps 的真实判定。
   有待确认或待补充的方案时，第三步「确认方案」就是当前步骤，入口直接指向那份方案。 */
function trackSteps(
  steps: ReturnType<typeof homeSteps>,
  focus: ReturnType<typeof nextAction>,
): HomeTrackStep[] {
  const profile = steps.find((step) => step.key === "profile");
  const roles = steps.find((step) => step.key === "roles");
  const reports = steps.find((step) => step.key === "reports");
  const confirming = focus?.kind === "confirm";
  /* 「每日练习」是流程最后一步：有排定练习只说明这一步有数据，不说明它已经走到。
     还卡在「确认方案」时，练习按"已经有内容、但流程还没走到这里"处理，
     不给绿勾——绿勾只留给当前步骤之前的步骤。 */
  const practice = steps.find((step) => step.key === "practice");
  const practiceAhead = confirming && practice?.status === "done";
  const order = [
    { key: "profile", label: profile?.label ?? "完善背景", href: "/profile", done: profile?.status === "done" },
    { key: "roles", label: roles?.label ?? "选定岗位", href: "/roles", done: roles?.status === "done" },
    {
      key: "confirm",
      label: "确认方案",
      href: confirming ? focus.primary.href : "/results",
      done: !confirming && reports?.status === "done",
    },
    { key: "practice", label: practice?.label ?? "每日练习", href: "/preparation", done: !practiceAhead && practice?.status === "done" },
  ];
  const next = order.findIndex((step) => !step.done);
  return order.map((step, index) => ({
    key: step.key,
    label: step.label,
    href: step.href,
    status: step.done ? "done" : index === next ? "current" : step.key === "practice" && practiceAhead ? "ahead" : "todo",
  }));
}

export default function OverviewPage() {
  const overview = useHomeResource<HomeOverview>(
    useCallback((signal: AbortSignal) => retryAfterSessionRace(() => fetchTaskOverview(signal)), []),
  );
  const schedule = useHomeResource<Schedule>(
    useCallback(() => retryAfterSessionRace(fetchSchedule), []),
  );
  const setup = useHomeResource<HomeState>(useCallback(loadSetup, []));

  const steps = useMemo(
    () => homeSteps({ setup: setup.data, overview: overview.data, schedule: schedule.data }),
    [setup.data, overview.data, schedule.data],
  );
  const week = useMemo(() => (schedule.data ? homeWeek(schedule.data) : null), [schedule.data]);
  /* 进度条与日历上的绿点都要区分「已完成」和「还没做」，这里按本周口径各算一次。 */
  const weekProgress = useMemo(() => {
    if (!schedule.data) return null;
    const items = scheduleWeekItems(schedule.data);
    const minutes = items.reduce((sum, item) => sum + item.estimated_minutes, 0);
    const completedMinutes = items
      .filter((item) => item.status === "completed")
      .reduce((sum, item) => sum + item.estimated_minutes, 0);
    const completedDays = new Set(
      items.filter((item) => item.status === "completed" && item.scheduled_date).map((item) => item.scheduled_date!),
    );
    return { minutes, completedMinutes, completedDays };
  }, [schedule.data]);
  const today = useMemo(() => (schedule.data ? homeToday(schedule.data) : null), [schedule.data]);
  const reports = useMemo(() => homeReports(overview.data?.results ?? []), [overview.data]);
  const focus = useMemo(() => nextAction({
    overview: overview.data,
    schedule: schedule.data,
    hasProfile: setup.data?.hasProfile ?? null,
    hasRoles: setup.data?.hasRoles ?? null,
  }), [overview.data, schedule.data, setup.data]);
  const track = useMemo(() => trackSteps(steps, focus), [steps, focus]);

  /* 概览条的四个数各自来自已经读到的数据；没读到的那一项显示短横，不冒充 0。 */
  const kpi = useMemo<HomeKpi>(() => ({
    profile: {
      filled: setup.data?.hasProfile ?? null,
      experiences: setup.data?.hasProfile ? (setup.data?.experiences ?? null) : null,
    },
    roles: setup.data?.rolesCount ?? null,
    reports: overview.data ? overview.data.results.length : null,
    week: week ? { count: week.count, minutes: week.minutes } : null,
  }), [setup.data, overview.data, week]);

  return (
    <div className="flex w-full min-w-0 flex-1 flex-col gap-5 pb-16">
      <header className="flex flex-col justify-between gap-3 sm:flex-row sm:items-end">
        <div className="min-w-0">
          <h1 className="m-0 text-[22px] leading-tight font-semibold tracking-[-0.025em] text-slate-900 sm:text-[24px]">
            {greeting()}，继续你的面试准备
          </h1>
          <p className="m-0 mt-1 text-[13px] text-slate-500">
            基于个人背景与目标岗位，集中处理今天的重点任务与最近报告。
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Link href="/diagnostics" className={`${BTN_GHOST} h-8 px-3 text-[12.5px] font-medium text-slate-700 no-underline`}>
            <ScanSearch className="size-3.5 text-slate-500" />
            岗位匹配
          </Link>
          <Link href="/preparation" className={`${BTN_GHOST} h-8 px-3 text-[12.5px] font-medium text-slate-700 no-underline`}>
            <Calendar className="size-3.5 text-slate-500" />
            日程
          </Link>
        </div>
      </header>

      <HomeKpiStrip kpi={kpi} />

      {/* 非对称双栏：左栏是主焦点与今天的练习，右栏是本周与最近报告；窄屏塌成单列。 */}
      <div className="grid min-w-0 grid-cols-1 items-start gap-4 lg:grid-cols-12">
        <div className="min-w-0 space-y-4 lg:col-span-8">
          <HomeNextAction
            action={focus}
            track={track}
            loading={overview.loading || schedule.loading}
            failed={overview.failed || schedule.failed}
            onRetry={() => { overview.reload(); schedule.reload(); }}
          />
          <HomeTodayPractice
            schedule={schedule.data}
            today={today}
            loading={schedule.loading}
            failed={schedule.failed}
            onRetry={schedule.reload}
            onSchedule={schedule.setData}
          />
        </div>
        <div className="min-w-0 space-y-4 lg:col-span-4">
          <HomeWeekCard
            week={week}
            progress={weekProgress}
            loading={schedule.loading}
            failed={schedule.failed}
            onRetry={schedule.reload}
          />
          <HomeRecentReports
            reports={reports}
            blocked={overview.data?.blocked ?? []}
            loading={overview.loading}
            failed={overview.failed}
            onRetry={overview.reload}
          />
        </div>
      </div>
    </div>
  );
}
