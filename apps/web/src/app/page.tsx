"use client";

import { useCallback, useMemo } from "react";
import HomeFlowStrip, { HomeProgressSummary } from "../components/home/home-flow-strip";
import HomeNextAction from "../components/home/home-next-action";
import HomeRecentReports from "../components/home/home-recent-reports";
import HomeTodayPractice from "../components/home/home-today-practice";
import HomeWeekCard from "../components/home/home-week-card";
import { useHomeResource } from "../components/home/use-home-resource";
import { fetchDiagnosticSessions } from "../lib/diagnostic-api";
import {
  homeProgress,
  homeReports,
  homeSteps,
  homeToday,
  homeWeek,
  nextAction,
  type HomeOverview,
  type HomeSetup,
} from "../lib/home-workspace";
import { fetchSchedule, type Schedule } from "../lib/preparation-schedule-api";
import { fetchProfile } from "../lib/profile-api";
import { fetchRoles } from "../lib/roles-api";
import { retryAfterSessionRace } from "../lib/session-retry";
import { fetchTaskOverview } from "../lib/task-catalog";

/* 背景、岗位与岗位匹配只是"有没有内容"的判断：三项各自读取，任何一项失败都不影响其他项，
   读不到的那一项保持未知，不冒充"已完成"或"未开始"。 */
async function loadSetup(signal: AbortSignal): Promise<HomeSetup> {
  const [profile, roles, diagnostics] = await Promise.allSettled([
    retryAfterSessionRace(() => fetchProfile()),
    retryAfterSessionRace(() => fetchRoles()),
    retryAfterSessionRace(() => fetchDiagnosticSessions()),
  ]);
  if (signal.aborted) throw new Error("aborted");
  const content = profile.status === "fulfilled" ? profile.value.content : null;
  return {
    hasProfile: profile.status === "rejected"
      ? null
      : Boolean(content && (content.basics.summary.trim() || content.basics.target.trim()
        || content.work.length || content.projects.length || content.learning.length)),
    hasRoles: roles.status === "rejected" ? null : roles.value.length > 0,
    rolesCount: roles.status === "rejected" ? null : roles.value.length,
    diagnostics: diagnostics.status === "rejected" ? null : diagnostics.value,
  };
}

export default function OverviewPage() {
  const overview = useHomeResource<HomeOverview>(
    useCallback((signal: AbortSignal) => retryAfterSessionRace(() => fetchTaskOverview(signal)), []),
  );
  const schedule = useHomeResource<Schedule>(
    useCallback(() => retryAfterSessionRace(fetchSchedule), []),
  );
  const setup = useHomeResource<HomeSetup>(useCallback(loadSetup, []));

  const steps = useMemo(
    () => homeSteps({ setup: setup.data, overview: overview.data, schedule: schedule.data }),
    [setup.data, overview.data, schedule.data],
  );
  const progress = useMemo(
    () => homeProgress({ setup: setup.data, overview: overview.data, schedule: schedule.data }),
    [setup.data, overview.data, schedule.data],
  );
  const week = useMemo(() => (schedule.data ? homeWeek(schedule.data) : null), [schedule.data]);
  const today = useMemo(() => (schedule.data ? homeToday(schedule.data) : null), [schedule.data]);
  const reports = useMemo(() => homeReports(overview.data?.results ?? []), [overview.data]);
  const focus = useMemo(() => nextAction({
    overview: overview.data,
    schedule: schedule.data,
    hasProfile: setup.data?.hasProfile ?? null,
    hasRoles: setup.data?.hasRoles ?? null,
  }), [overview.data, schedule.data, setup.data]);

  return (
    <div className="flex w-full min-w-0 flex-1 flex-col pb-20">
      <header className="flex min-w-0 flex-col gap-1">
        <h1 className="m-0 text-28 leading-[1.1] font-(--weight-title) tracking-[-0.03em] text-ink">求职工作台</h1>
        <p className="m-0 text-15 leading-[1.6] text-ink-secondary">
          基于你的背景与目标岗位，生成有依据的面试报告与每日练习。
        </p>
        {/* 老用户五步都有数据时不再摆流程条：页头下一行字交代手里有什么就够。 */}
        {progress.complete ? <HomeProgressSummary items={progress.items} /> : null}
      </header>

      {/* 新用户才需要看懂系统怎么走：一条只高亮当前步骤的引导，位置紧跟页头。 */}
      {progress.complete ? null : (
        <div className="mt-8 border-t border-line-subtle pt-6">
          <HomeFlowStrip steps={steps} />
        </div>
      )}

      {/* 首屏唯一重心：左栏是"现在最该做的一件事"，右栏是一周概览；窄屏塌成单列。 */}
      <div className="mt-8 grid min-w-0 items-stretch gap-x-10 gap-y-8 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <HomeNextAction
          action={focus}
          loading={overview.loading || schedule.loading}
          failed={overview.failed || schedule.failed}
          onRetry={() => { overview.reload(); schedule.reload(); }}
        />
        <HomeWeekCard
          week={week}
          loading={schedule.loading}
          failed={schedule.failed}
          onRetry={schedule.reload}
        />
      </div>

      <div className="mt-8 border-t border-line-subtle pt-6">
        <HomeTodayPractice
          schedule={schedule.data}
          today={today}
          loading={schedule.loading}
          failed={schedule.failed}
          onRetry={schedule.reload}
          onSchedule={schedule.setData}
        />
      </div>

      <div className="mt-8 border-t border-line-subtle pt-6">
        <HomeRecentReports
          reports={reports}
          blocked={overview.data?.blocked ?? []}
          loading={overview.loading}
          failed={overview.failed}
          onRetry={overview.reload}
        />
      </div>
    </div>
  );
}
