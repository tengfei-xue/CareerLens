"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "../../../components/research/task-history-link";
import TaskNotice, { hasTaskNotice } from "../../../lib/task-notice";
import { fetchTaskProgress, isTerminalStatus } from "../../../lib/task-polling";
import { normalizeTaskId, saveSessionTaskId } from "../../../lib/task-session";
import { summarizeStatus } from "../../../lib/task-summary";
import { recordTask } from "../../../lib/task-ledger";
import { hasPendingTaskQuestions, taskPlanState } from "../../../lib/task-workspace";
import type { TaskInteraction } from "../../../lib/task-interaction";
import {
  ApiError, fetchModelPlan, fetchResearchPlan, fetchResearchStatus,
  type ModelPlan, type ProfilePlan, type ResearchStatus,
} from "../../../lib/research-api";
import Icon from "../../../components/ui/icon";
import StatusLabel from "../../../components/ui/status";
import { ErrorNotice } from "../../../components/ui/states";
import PageHeader, { Panel } from "../../../components/ui/page-header";
import { Button } from "../../../components/ui/shadcn";
import TaskActivity from "../../../components/research/task-activity";
import TaskControls from "../../../components/research/task-controls";
import TaskQuestions from "../../../components/research/task-questions";

const POLL_INTERVAL_MS = 2500;
const MAX_POLLS = 120;
const MAX_CONSECUTIVE_FAILURES = 3;
const FLOW = "flex w-full min-w-0 flex-1 flex-col gap-5 *:min-w-0";

function failureMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return "任务暂不可用，请核对链接或任务 ID。";
    if (error.status === 403) return "请求未通过本地来源保护，请从本地工作台打开。";
    if (error.status >= 500) return "任务服务暂时不可用；本页没有创建或重放任务。";
  }
  return "网络连接暂时不可用；请保留任务 ID 后重试。";
}

type Stage = { key: string; title: string; note?: string; state: "done" | "current" | "blocked" | "failed" | "upcoming" };

/* 阶段行只说用户需要知道或需要做的事：状态由右侧词与圆点表达，说明只在
   它带来额外信息时出现，不重复状态词、不解释系统内部如何推断。 */
function stagesFor(status: ResearchStatus | null, reportAvailable: boolean, planState: ReturnType<typeof taskPlanState>, questionsPending = false): Stage[] {
  const value = status?.status ?? "";
  const confirmed = planState === "confirmed";
  const queued = questionsPending || ["queued", "running", "retry_wait", "reconciling", "succeeded", "partial", "failed", "cancelled", "paused"].includes(value);
  const running = ["running", "retry_wait"].includes(value);
  const failed = value === "failed" || value === "cancelled";
  return [
    {
      key: "plan",
      title: "计划确认",
      note: planState === "pending_confirmation" ? "方案已保存，确认后才会执行。" : confirmed ? undefined : planState === "rejected" ? "方案已取消。" : undefined,
      state: planState === "pending_confirmation" ? "blocked" : confirmed ? "done" : "upcoming",
    },
    {
      key: "queue",
      title: "开始执行",
      note: queued ? "已进入执行队列。" : undefined,
      state: queued ? "done" : "upcoming",
    },
    {
      key: "run",
      title: "查阅资料与整理内容",
      note: questionsPending ? "等你补充经历后继续。" : running ? "正在查阅资料并整理内容。" : value === "reconciling" ? "这次结果没有返回，不会生成报告。" : reportAvailable ? undefined : failed ? "执行未完成。" : undefined,
      state: questionsPending ? "blocked" : running ? "current" : value === "reconciling" ? "blocked" : reportAvailable ? "done" : failed ? "failed" : "upcoming",
    },
    {
      key: "report",
      title: "整理报告",
      note: reportAvailable ? (value === "partial" ? "报告已生成，只覆盖可用资料。" : "报告已生成，请到报告页核对。") : failed ? "本次没有生成报告。" : undefined,
      state: reportAvailable ? "done" : failed ? "failed" : "upcoming",
    },
  ];
}

export default function RunWorkspace({ taskId }: { taskId: string }) {
  const [status, setStatus] = useState<ResearchStatus | null>(null);
  const [interaction, setInteraction] = useState<TaskInteraction | null>(null);
  const [plan, setPlan] = useState<ProfilePlan | ModelPlan | null>(null);
  const [modelPlan, setModelPlan] = useState<ModelPlan | null>(null);
  const [planState, setPlanState] = useState<"idle" | "loading" | "available" | "unavailable" | "error">("idle");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const [pollingPaused, setPollingPaused] = useState(false);
  const generation = useRef(0);
  const polls = useRef(0);
  const looping = useRef(false);
  const planAttempted = useRef<string | null>(null);
  const validId = normalizeTaskId(taskId);

  const poll = useCallback(async (id: string, current: number) => {
    looping.current = true;
    let failures = 0;
    while (generation.current === current && polls.current < MAX_POLLS) {
      if (document.hidden) {
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
        continue;
      }
      polls.current += 1;
      try {
        const includePlan = planAttempted.current !== id;
        if (includePlan) setPlanState("loading");
        const progress = await fetchTaskProgress(id, {
          loadStatus: fetchResearchStatus,
          loadPlan: fetchModelPlan,
          includePlan,
          includeReport: false,
        });
        if (generation.current !== current) return;
        if (includePlan) planAttempted.current = id;
        setStatus(progress.status);
        setError(progress.error ? failureMessage(progress.error) : null);
        if (progress.plan?.kind === "available") {
          setModelPlan(progress.plan.plan);
          setPlanState("available");
        } else if (progress.plan?.kind === "unavailable") {
          setModelPlan(null);
          setPlanState("unavailable");
        } else if (progress.plan?.kind === "failed") {
          setModelPlan(null);
          setPlanState("error");
        }
        if (progress.terminal) {
          setBusy(false);
          setPollingPaused(false);
          looping.current = false;
          return;
        }
        failures = 0;
      } catch (reason) {
        if (generation.current !== current) return;
        failures += 1;
        if (failures >= MAX_CONSECUTIVE_FAILURES) {
          setError(failureMessage(reason));
          setBusy(false);
          looping.current = false;
          return;
        }
      }
      await new Promise((resolve) => window.setTimeout(resolve, POLL_INTERVAL_MS));
    }
    if (generation.current === current) {
      setBusy(false);
      looping.current = false;
    }
  }, []);

  const startPolling = useCallback((id: string) => {
    const current = ++generation.current;
    polls.current = 0;
    setBusy(true);
    setPollingPaused(document.hidden);
    void poll(id, current);
  }, [poll]);
  const onAnswersContinued = useCallback(() => {
    if (validId) startPolling(validId);
  }, [startPolling, validId]);

  useEffect(() => {
    let active = true;
    if (!validId) {
      setBusy(false);
      setError("链接里的任务编号不完整。请从面试准备列表重新打开这项任务。");
      return;
    }
    saveSessionTaskId(validId);
    recordTask({ taskId: validId, kind: "task", goal: null });
    void fetchResearchPlan(validId).then((value) => {
      if (active && value.task_id === validId) setPlan(value);
    }).catch(() => { if (active) setPlan(null); });
    startPolling(validId);
    return () => { active = false; generation.current += 1; };
  }, [startPolling, validId]);

  useEffect(() => {
    if (!validId) return;
    const resume = () => {
      if (document.hidden || isTerminalStatus(status?.status ?? "")) return;
      setPollingPaused(false);
      if (!looping.current) startPolling(validId);
    };
    const onVisibility = () => {
      if (document.hidden) setPollingPaused(true);
      else resume();
    };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("focus", resume);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("focus", resume);
    };
  }, [pollingPaused, startPolling, status, validId]);

  if (!validId) {
    return (
      <div className={FLOW}>
        <PageHeader title="任务进度" />
        <ErrorNotice title="这个任务链接打不开">{error}</ErrorNotice>
        <Button variant="secondary" asChild><Link href="/research/history">回到面试准备</Link></Button>
      </div>
    );
  }

  const terminal = status ? isTerminalStatus(status.status) : false;
  const reportAvailable = terminal && Boolean(status) && (status!.status === "succeeded" || status!.status === "partial");
  const currentPlan = taskPlanState(validId, plan, modelPlan);
  const needsDecision = status?.status === "waiting_user" && currentPlan === "pending_confirmation";
  const questionsPending = hasPendingTaskQuestions(validId, status, interaction);
  const summary = status ? needsDecision ? { ...summarizeStatus(status.status),
    headline: "方案等待你确认", detail: "审阅当前方案，明确确认后才会开始执行。" } : questionsPending ? { ...summarizeStatus(status.status),
      headline: "等待你补充相关经历", detail: "完成下方问题后继续准备；也可以先保存草稿，稍后回来填写。" } : summarizeStatus(status.status) : null;
  const stages = stagesFor(status, reportAvailable, currentPlan, questionsPending);
  const scope = (
    <Panel title="本次准备">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-12">
        <span className="text-ink-muted">方案</span>
        <strong className="font-normal text-ink [overflow-wrap:anywhere]">{currentPlan === "unknown" ? "暂未核对" : currentPlan === "pending_confirmation" ? "待确认" : currentPlan === "confirmed" ? "已确认" : "已取消"}</strong>
        {plan ? <span className="text-ink-muted">本次准备使用 {plan.snapshot.request.source_urls.filter((url) => url.trim()).length} 份资料</span> : null}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 max-md:[&>a]:flex-1 max-md:[&>a]:text-center">
        {currentPlan !== "unknown" && !needsDecision && !reportAvailable ? <Link className="inline-flex min-h-7 items-center text-action-text text-12 font-semibold no-underline hover:underline" href={`/research/${validId}/plan`}>查看方案</Link> : null}
        {reportAvailable ? <Link className="inline-flex min-h-7 items-center text-action-text text-12 font-semibold no-underline hover:underline" href={`/research/${validId}/sources`}>查看相关资料</Link> : null}
      </div>
    </Panel>
  );

  return (
    <div className={FLOW}>
      <div className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-6 max-md:grid-cols-1 max-md:gap-3">
        <div>
          <h1 className="m-0 [overflow-wrap:anywhere] max-md:text-20 text-28 font-(--weight-title) leading-[1.15] tracking-[-0.025em]">{summary ? summary.headline : error ? "暂时无法读取任务状态" : "正在读取任务状态…"}</h1>
          {status ? <p className="mt-2 mb-0 max-w-[70ch] text-14 leading-relaxed text-ink [overflow-wrap:anywhere]">{status.goal}</p> : null}
          {summary && !reportAvailable && !hasTaskNotice(status) ? <p className="mt-1.5 mb-0 max-w-[62ch] text-13 leading-relaxed text-ink-secondary">{summary.detail}</p> : null}
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2 pt-1 max-md:w-full max-md:pt-0">
          {status ? <StatusLabel value={status.status} label={questionsPending ? "等待你补充" : undefined} /> : null}
          {reportAvailable ? <Button asChild className="max-md:flex-1"><Link href={`/research/${validId}/report`}>查看报告</Link></Button> : null}
          {needsDecision ? <Button asChild className="max-md:flex-1"><Link href={`/research/${validId}/plan`}>去确认方案</Link></Button> : null}
          {terminal && !reportAvailable ? <Button variant="secondary" asChild className="max-md:flex-1"><Link href={`/research/${validId}/recovery`}>失败与恢复</Link></Button> : null}
        </div>
      </div>

      {error ? <ErrorNotice title="状态读取没有完成">{error}</ErrorNotice> : null}
      {status ? <TaskNotice status={status} /> : null}
      {status ? <TaskControls key={validId} status={status} resumeAvailable={plan?.task_id === validId && plan.run_id === status.current_run_id && currentPlan === "confirmed" && !modelPlan} onRefresh={() => startPolling(validId)} /> : null}

      {status && !terminal ? (
        <div className="flex flex-wrap items-center gap-3 text-12 text-ink-secondary" role="status">
          {/* 蓝色在本产品里只表示「可以点」。这行说明点不动，圆点用中性色，
              否则会被当成一个入口。 */}
          <span className={`h-[7px] w-[7px] flex-none rounded-full bg-ink-muted${busy && !pollingPaused ? " animate-pulse" : ""}`} aria-hidden="true" />
          {/* 任务在等用户确认或补充时不会自己往前走，这时说「状态会自动更新」是错的，
              用户会一直盯着一个不会变的页面等。 */}
          <span>{needsDecision || questionsPending
            ? "这步在等你处理，处理完才会继续，不需要在这里等待。"
            : pollingPaused ? "页面回到前台后继续自动刷新。" : busy ? "状态会自动更新" : "已停止自动刷新"}</span>
          <span className="sr-only">最多 {MAX_POLLS} 次；离开页面不会取消任务。</span>
          {!busy ? <Button variant="secondary" size="sm" className="ml-auto max-md:ml-0" type="button" onClick={() => startPolling(validId)}>继续查询</Button> : null}
        </div>
      ) : null}

      {!status && !busy ? (
        <Button variant="secondary" type="button" onClick={() => startPolling(validId)}>继续查询</Button>
      ) : null}

      <div className="grid min-w-0 flex-1 gap-x-10 gap-y-6 lg:grid-cols-[minmax(0,1fr)_320px] lg:items-start">
        <div className="flex min-w-0 flex-col gap-4">
          {status?.status === "waiting_user" && !needsDecision ?
            <div className="flex-none"><TaskQuestions key={`${validId}:${status.current_run_id}`} taskId={validId}
              runId={status.current_run_id} onContinued={onAnswersContinued} onLoaded={setInteraction} /></div> : null}
          <TaskActivity key={validId} taskId={validId} version={status?.version ?? null} defaultOpen={terminal} />
        </div>

        <aside className="flex min-w-0 flex-col gap-5">
          {scope}

          {!terminal ? <section aria-labelledby="stage-heading" className="min-w-0 rounded-card bg-paper p-5">
            <div className="flex items-baseline justify-between gap-3 pb-1">
              <h2 id="stage-heading" className="m-0 text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">执行阶段</h2>
            </div>
            <ol className="m-0 flex min-w-0 list-none flex-col p-0">
              {stages.map((stage) => {
                const done = stage.state === "done";
                const active = stage.state === "current";
                const waiting = stage.state === "blocked";
                const failed = stage.state === "failed";
                return (
                  <li className="grid min-w-0 grid-cols-[8px_minmax(0,1fr)_auto] items-baseline gap-x-2.5 py-2" data-state={stage.state} key={stage.key}>
                    {/* 等你确认不是出错：红色在本产品里只留给失败。
                        等你处理用橙点，和页头「等待你确认」的状态标签同一语义。 */}
                    <span className={`size-1.5 rounded-full ${done ? "bg-success" : active ? "bg-action" : waiting ? "bg-warning" : failed ? "bg-danger" : "bg-line-strong"}`} aria-hidden="true" />
                    <div className="min-w-0">
                      <span className="m-0 text-13 leading-[1.5] text-ink">{stage.title}</span>
                      {stage.note ? <p className="m-0 mt-0.5 text-11 leading-[1.55] text-ink-muted [overflow-wrap:anywhere]">{stage.note}</p> : null}
                    </div>
                    <span className="flex-none text-11 text-ink-muted">{done ? "已完成" : active ? "进行中" : waiting ? "待处理" : failed ? "未完成" : "未开始"}</span>
                  </li>
                );
              })}
            </ol>
          </section> : null}
          {planState === "error" ? <p className="m-0 py-2 text-12 leading-[1.6] text-ink-muted">方案内容暂时读不到，任务进度不受影响。</p> : null}

        </aside>
      </div>
    </div>
  );
}
