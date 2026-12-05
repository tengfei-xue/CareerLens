"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "../../../components/research/task-history-link";
import ModelPlanView from "../../../lib/model-plan-view";
import TaskNotice from "../../../lib/task-notice";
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
import { Panel } from "../../../components/ui/page-header";
import { Button } from "../../../components/ui/shadcn";
import TaskTabs from "../../../components/research/task-tabs";
import TaskActivity from "../../../components/research/task-activity";
import TaskControls from "../../../components/research/task-controls";
import TaskQuestions from "../../../components/research/task-questions";

const POLL_INTERVAL_MS = 2500;
const MAX_POLLS = 120;
const MAX_CONSECUTIVE_FAILURES = 3;
const FLOW = "flex w-full min-w-0 flex-1 flex-col gap-5 *:min-w-0";
const META_GRID = "grid grid-cols-[max-content_minmax(0,1fr)] gap-x-5 gap-y-1 items-baseline";
const META_DT = "text-12 text-ink-muted whitespace-nowrap";
const META_DD = "m-0 font-mono text-12 text-ink-secondary [overflow-wrap:anywhere]";

function failureMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return "任务暂不可用，请核对链接或任务 ID。";
    if (error.status === 403) return "请求未通过本地来源保护，请从本地工作台打开。";
    if (error.status >= 500) return "任务服务暂时不可用；本页没有创建或重放任务。";
  }
  return "网络连接暂时不可用；请保留任务 ID 后重试。";
}

type Stage = { key: string; title: string; note: string; state: "done" | "current" | "blocked" | "failed" | "upcoming" };

function stagesFor(status: ResearchStatus | null, reportAvailable: boolean, planState: ReturnType<typeof taskPlanState>, questionsPending = false): Stage[] {
  const value = status?.status ?? "";
  const confirmed = planState === "confirmed";
  const queued = questionsPending || ["queued", "running", "retry_wait", "reconciling", "succeeded", "partial", "failed", "cancelled", "paused"].includes(value);
  const running = ["running", "retry_wait"].includes(value);
  const waiting = value === "waiting_user";
  const failed = value === "failed" || value === "cancelled";
  return [
    {
      key: "plan",
      title: "计划确认",
      note: planState === "pending_confirmation" ? "当前已保存方案待审阅，明确确认后才会执行。" : confirmed ? "已读取到明确确认的方案版本。" : planState === "rejected" ? "当前方案已取消。" : "尚未核对到方案，不根据任务状态推断已确认。",
      state: planState === "pending_confirmation" ? "blocked" : confirmed ? "done" : "upcoming",
    },
    {
      key: "queue",
      title: "排队",
      note: queued ? "任务已进入执行队列。" : "确认计划后进入队列。",
      state: queued ? "done" : waiting ? "upcoming" : "upcoming",
    },
    {
      key: "run",
      title: "查阅资料与整理内容",
      note: questionsPending ? "等待你补充相关经历，提交后继续整理。" : running ? (status?.run_status ? `运行状态 ${status.run_status}。` : "执行进程正在工作。") : value === "reconciling" ? "模型结果待核对，系统不会自动重放。" : reportAvailable ? "执行已结束。" : failed ? "执行未完成。" : "等待执行开始。",
      state: questionsPending ? "blocked" : running ? "current" : value === "reconciling" ? "blocked" : reportAvailable ? "done" : failed ? "failed" : "upcoming",
    },
    {
      key: "report",
      title: "整理准备成果",
      note: reportAvailable ? (value === "partial" ? "准备成果已生成，但只覆盖可用资料。" : "准备成果与相关资料已生成。") : failed ? "本次没有生成准备成果。" : "准备成果只在完成或部分完成时生成。",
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
      setError("链接里的任务 ID 不完整或格式不对。请检查链接，或回到准备任务列表按任务 ID 打开。");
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
        <ErrorNotice title="找不到这项任务">{error}</ErrorNotice>
        <Button variant="secondary" asChild><Link href="/research/history">回到准备任务</Link></Button>
      </div>
    );
  }

  const terminal = status ? isTerminalStatus(status.status) : false;
  const reportAvailable = terminal && Boolean(status) && (status!.status === "succeeded" || status!.status === "partial");
  const currentPlan = taskPlanState(validId, plan, modelPlan);
  const needsDecision = status?.status === "waiting_user" && currentPlan === "pending_confirmation";
  const questionsPending = hasPendingTaskQuestions(validId, status, interaction);
  const summary = status ? needsDecision ? { ...summarizeStatus(status.status),
    headline: "方案等待你确认", detail: "审阅当前任务方案，明确确认后才会开始执行。" } : questionsPending ? { ...summarizeStatus(status.status),
      headline: "等待你补充相关经历", detail: "完成下方问题后继续准备；也可以先保存草稿，稍后回来填写。" } : summarizeStatus(status.status) : null;
  const stages = stagesFor(status, reportAvailable, currentPlan, questionsPending);
  const showProgressFirst = status?.status === "running";
  const scope = (
    <Panel title="本次准备" caption="已保存的方案范围与执行约束">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-12">
        <span className="text-ink-muted">任务方案</span>
        <strong className="font-normal text-ink [overflow-wrap:anywhere]">{currentPlan === "unknown" ? "暂未核对" : `第 ${plan?.snapshot.plan.revision ?? modelPlan?.revision} 版 · ${currentPlan === "pending_confirmation" ? "待确认" : currentPlan === "confirmed" ? "已确认" : "已取消"}`}</strong>
        {plan ? <span className="text-ink-muted">{plan.snapshot.request.source_urls.filter((url) => url.trim()).length} 份资料 · 上限 {plan.snapshot.request.budget.max_results} 条结果 · {Math.round(plan.snapshot.request.budget.timeout_seconds / 60)} 分钟</span> : null}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2 max-md:[&>a]:flex-1 max-md:[&>a]:text-center">
        {reportAvailable ? <Button variant="secondary" size="sm" asChild><Link href={`/research/${validId}/sources`}>查看相关资料</Link></Button> : null}
        <Link className="border-0 bg-none px-0 py-1 min-h-0 text-action text-12 font-semibold" href="/research/new">设置另一项准备</Link>
      </div>
    </Panel>
  );

  return (
    <div className={FLOW}>
      <div className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-6 border-b border-line pb-5 max-md:grid-cols-1 max-md:gap-3">
        <div>
          <p className="m-0 mb-2 text-12 font-(--weight-control) text-ink-muted">任务进展</p>
          <h1 className="m-0 text-32 leading-[1.2] font-(--weight-title) [overflow-wrap:anywhere] max-md:text-24">{summary ? summary.headline : error ? "暂时无法读取任务状态" : "正在读取任务状态…"}</h1>
          {status ? <p className="mt-2 mb-0 max-w-[70ch] text-14 leading-relaxed text-ink [overflow-wrap:anywhere]">{status.goal}</p> : null}
          {summary ? <p className="mt-1.5 mb-0 max-w-[62ch] text-13 leading-relaxed text-ink-secondary">{summary.detail}</p> : null}
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2 pt-1 max-md:w-full max-md:pt-0">
          {status ? <StatusLabel value={status.status} label={questionsPending ? "等待你补充" : undefined} /> : null}
          {reportAvailable ? <Button asChild className="max-md:flex-1"><Link href={`/research/${validId}/report`}>查看准备成果</Link></Button> : null}
          {needsDecision ? <Button asChild className="max-md:flex-1"><Link href={`/research/${validId}/plan`}>审阅并确认计划</Link></Button> : null}
          {terminal && !reportAvailable ? <Button variant="secondary" asChild className="max-md:flex-1"><Link href={`/research/${validId}/recovery`}>失败与恢复</Link></Button> : null}
        </div>
      </div>

      <TaskTabs taskId={validId} reportAvailable={reportAvailable} />

      {error ? <ErrorNotice title="状态读取没有完成">{error}</ErrorNotice> : null}
      {status ? <TaskNotice status={status} /> : null}
      {status ? <TaskControls key={validId} status={status} resumeAvailable={plan?.task_id === validId && plan.run_id === status.current_run_id && currentPlan === "confirmed" && !modelPlan} onRefresh={() => startPolling(validId)} /> : null}

      {status && !terminal ? (
        <div className="flex flex-wrap items-center gap-3 text-12 text-ink-secondary" role="status">
          <span className={`h-[7px] w-[7px] flex-none rounded-full bg-action${busy && !pollingPaused ? " animate-pulse" : ""}`} aria-hidden="true" />
          <span>{pollingPaused ? "页面回到前台后继续自动刷新。" : busy ? "每 2.5 秒向服务端读取一次状态" : "已停止自动刷新"}</span>
          <span className="text-12 text-ink-muted">最多 {MAX_POLLS} 次；离开页面不会取消任务。</span>
          {!busy ? <Button variant="secondary" size="sm" className="ml-auto max-md:ml-0" type="button" onClick={() => startPolling(validId)}>继续查询</Button> : null}
        </div>
      ) : null}

      {!status && !busy ? (
        <Button variant="secondary" type="button" onClick={() => startPolling(validId)}>继续查询</Button>
      ) : null}

      <div className="grid min-w-0 flex-1 gap-x-10 gap-y-6 xl:grid-cols-[minmax(0,1fr)_320px] xl:items-start">
        <div className="flex min-w-0 flex-col gap-4">
          {status?.status === "waiting_user" && !needsDecision ?
            <div className="flex-none"><TaskQuestions key={`${validId}:${status.current_run_id}`} taskId={validId}
              runId={status.current_run_id} onContinued={onAnswersContinued} onLoaded={setInteraction} /></div> : null}
          <TaskActivity key={validId} taskId={validId} version={status?.version ?? null} />
        </div>

        <aside className="flex min-w-0 flex-col gap-5 border-t border-line pt-5 xl:border-t-0 xl:pt-0">
          {scope}

          <section aria-labelledby="stage-heading" className="min-w-0">
            <div className="flex items-baseline justify-between gap-3 border-b border-line-quiet pb-2">
              <h2 id="stage-heading" className="m-0 text-13 font-(--weight-section) text-ink">执行阶段</h2>
              <span className="text-11 text-ink-muted">按服务端状态推导</span>
            </div>
            <ol className="m-0 flex min-w-0 list-none flex-col p-0">
              {stages.map((stage) => {
                const done = stage.state === "done";
                const active = stage.state === "current";
                const blocked = stage.state === "blocked" || stage.state === "failed";
                return (
                  <li className="grid min-w-0 grid-cols-[8px_minmax(0,1fr)_auto] items-baseline gap-x-2.5 border-b border-line-quiet py-2 last:border-b-0" data-state={stage.state} key={stage.key}>
                    <span className={`size-1.5 rounded-full ${done ? "bg-action" : active ? "bg-warning" : blocked ? "bg-danger" : "bg-line-strong"}`} aria-hidden="true" />
                    <div className="min-w-0">
                      <h3 className="m-0 text-13 leading-[1.5] text-ink">{stage.title}</h3>
                      <p className="m-0 mt-0.5 text-11 leading-[1.55] text-ink-muted [overflow-wrap:anywhere]">{stage.note}</p>
                    </div>
                    <span className="flex-none text-11 text-ink-muted">{done ? "已完成" : active ? "进行中" : blocked ? "待处理" : "未开始"}</span>
                  </li>
                );
              })}
            </ol>
          </section>

          {modelPlan ? (
            <details className="mt-0 rounded-card border border-line bg-paper pt-4 pb-4 open:pb-5 [&>summary]:w-fit [&>summary]:cursor-pointer [&>summary]:text-12 [&>summary]:text-ink-muted hover:[&>summary]:text-ink open:[&>summary]:mb-3">
              <summary>模型处理计划（只读）</summary>
              <ModelPlanView plan={modelPlan} />
            </details>
          ) : null}
          {planState === "error" ? <p className="m-0 py-2 text-12 leading-[1.6] text-ink-muted">v2 模型计划暂不可用；任务状态读取保持独立。</p> : null}

          <details className="mt-0 rounded-card border border-line bg-paper pt-4 pb-4 open:pb-5 [&>summary]:w-fit [&>summary]:cursor-pointer [&>summary]:text-12 [&>summary]:text-ink-muted hover:[&>summary]:text-ink open:[&>summary]:mb-3 [&>dl]:mt-3">
            <summary>技术信息</summary>
            <dl className={META_GRID}>
              <div><dt className={META_DT}>任务 ID</dt><dd className={META_DD}>{validId}</dd></div>
              {status?.current_run_id ? <div><dt className={META_DT}>运行 ID</dt><dd className={META_DD}>{status.current_run_id}</dd></div> : null}
              {status ? <div><dt className={META_DT}>任务状态</dt><dd className={META_DD}>{status.status}</dd></div> : null}
              {status ? <div><dt className={META_DT}>运行状态</dt><dd className={META_DD}>{status.run_status ?? "未返回"}</dd></div> : null}
              {status ? <div><dt className={META_DT}>任务版本</dt><dd className={META_DD}>{status.version}</dd></div> : null}
              {status ? <div><dt className={META_DT}>代次</dt><dd className={META_DD}>{status.generation ?? "未返回"}</dd></div> : null}
              {status ? <div><dt className={META_DT}>错误分类</dt><dd className={META_DD}>{status.error_code ?? "无"}</dd></div> : null}
            </dl>
          </details>
        </aside>
      </div>
    </div>
  );
}
