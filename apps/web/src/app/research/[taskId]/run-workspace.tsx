"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import ModelPlanView from "../../../lib/model-plan-view";
import TaskNotice from "../../../lib/task-notice";
import { fetchTaskProgress, isTerminalStatus, shouldResumePolling } from "../../../lib/task-polling";
import { normalizeTaskId, saveSessionTaskId } from "../../../lib/task-session";
import { summarizeStatus } from "../../../lib/task-summary";
import { recordTask } from "../../../lib/task-ledger";
import { taskPlanState } from "../../../lib/task-workspace";
import {
  ApiError, fetchModelPlan, fetchProfilePlan, fetchResearchStatus,
  type ModelPlan, type ProfilePlan, type ResearchStatus,
} from "../../../lib/research-api";
import Icon from "../../../components/ui/icon";
import StatusLabel, { CapabilityGap } from "../../../components/ui/status";
import { ErrorNotice } from "../../../components/ui/states";
import { Panel } from "../../../components/ui/page-header";
import TaskTabs from "../../../components/research/task-tabs";

const POLL_INTERVAL_MS = 2500;
const MAX_POLLS = 120;

type Observation = { at: string; status: string; runStatus: string | null; generation: number | null; version: number };

function failureMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return "任务暂不可用，请核对链接或任务 ID。";
    if (error.status === 403) return "请求未通过本地来源保护，请从本地工作台打开。";
    if (error.status >= 500) return "任务服务暂时不可用；本页没有创建或重放任务。";
  }
  return "网络连接暂时不可用；请保留任务 ID 后重试。";
}

type Stage = { key: string; title: string; note: string; state: "done" | "current" | "blocked" | "failed" | "upcoming" };

function stagesFor(status: ResearchStatus | null, reportAvailable: boolean, planState: ReturnType<typeof taskPlanState>): Stage[] {
  const value = status?.status ?? "";
  const confirmed = planState === "confirmed";
  const queued = ["queued", "running", "retry_wait", "reconciling", "succeeded", "partial", "failed", "cancelled", "paused"].includes(value);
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
      note: running ? (status?.run_status ? `运行状态 ${status.run_status}。` : "执行进程正在工作。") : value === "reconciling" ? "模型结果待核对，系统不会自动重放。" : reportAvailable ? "执行已结束。" : failed ? "执行未完成。" : "等待执行开始。",
      state: running ? "current" : value === "reconciling" ? "blocked" : reportAvailable ? "done" : failed ? "failed" : "upcoming",
    },
    {
      key: "report",
      title: "整理准备成果",
      note: reportAvailable ? (value === "partial" ? "准备成果已生成，但只覆盖可用资料。" : "准备成果与引用出处已生成。") : failed ? "本次没有生成准备成果。" : "准备成果只在完成或部分完成时生成。",
      state: reportAvailable ? "done" : failed ? "failed" : "upcoming",
    },
  ];
}

export default function RunWorkspace({ taskId }: { taskId: string }) {
  const [status, setStatus] = useState<ResearchStatus | null>(null);
  const [plan, setPlan] = useState<ProfilePlan | null>(null);
  const [modelPlan, setModelPlan] = useState<ModelPlan | null>(null);
  const [planState, setPlanState] = useState<"idle" | "loading" | "available" | "unavailable" | "error">("idle");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const [pollingPaused, setPollingPaused] = useState(false);
  const [observations, setObservations] = useState<Observation[]>([]);
  const generation = useRef(0);
  const polls = useRef(0);
  const planAttempted = useRef<string | null>(null);
  const lastObserved = useRef<string | null>(null);
  const validId = normalizeTaskId(taskId);

  const observe = useCallback((next: ResearchStatus) => {
    const key = `${next.status}|${next.run_status ?? ""}|${next.generation ?? ""}|${next.version}`;
    if (lastObserved.current === key) return;
    lastObserved.current = key;
    setObservations((items) => [
      {
        at: new Date().toISOString(),
        status: next.status,
        runStatus: next.run_status ?? null,
        generation: next.generation ?? null,
        version: next.version,
      },
      ...items,
    ].slice(0, 20));
  }, []);

  const poll = useCallback(async (id: string, current: number) => {
    while (generation.current === current && !document.hidden && polls.current < MAX_POLLS) {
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
        observe(progress.status);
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
          return;
        }
      } catch (reason) {
        if (generation.current !== current) return;
        setError(failureMessage(reason));
        setBusy(false);
        return;
      }
      await new Promise((resolve) => window.setTimeout(resolve, POLL_INTERVAL_MS));
    }
    if (generation.current === current) setBusy(false);
  }, [observe]);

  const startPolling = useCallback((id: string) => {
    const current = ++generation.current;
    polls.current = 0;
    setBusy(true);
    setPollingPaused(document.hidden);
    void poll(id, current);
  }, [poll]);

  useEffect(() => {
    let active = true;
    if (!validId) {
      setBusy(false);
      setError("链接里的任务 ID 不完整或格式不对。请检查链接，或回到准备任务列表按任务 ID 打开。");
      return;
    }
    saveSessionTaskId(validId);
    recordTask({ taskId: validId, kind: "task", goal: null });
    void fetchProfilePlan(validId).then((value) => {
      if (active && value.task_id === validId) setPlan(value);
    }).catch(() => { if (active) setPlan(null); });
    startPolling(validId);
    return () => { active = false; generation.current += 1; };
  }, [startPolling, validId]);

  useEffect(() => {
    if (!validId) return;
    const onVisibility = () => {
      if (document.hidden) {
        generation.current += 1;
        setBusy(false);
        setPollingPaused(true);
      } else if (shouldResumePolling(pollingPaused, status)) {
        startPolling(validId);
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, [pollingPaused, startPolling, status, validId]);

  if (!validId) {
    return (
      <>
        <ErrorNotice title="找不到这项任务">{error}</ErrorNotice>
        <Link className="btn btn-secondary" href="/research/history">回到准备任务</Link>
      </>
    );
  }

  const terminal = status ? isTerminalStatus(status.status) : false;
  const reportAvailable = terminal && Boolean(status) && (status!.status === "succeeded" || status!.status === "partial");
  const currentPlan = taskPlanState(validId, plan, modelPlan);
  const needsDecision = status?.status === "waiting_user" && currentPlan === "pending_confirmation";
  const summary = status ? needsDecision ? { ...summarizeStatus(status.status),
    headline: "方案等待你确认", detail: "审阅当前任务方案，明确确认后才会开始执行。" } : summarizeStatus(status.status) : null;
  const stages = stagesFor(status, reportAvailable, currentPlan);

  return (
    <>
      <Link className="back-link" href="/research/history"><Icon name="arrowLeft" size={14} />准备任务</Link>
      <TaskTabs taskId={validId} reportAvailable={reportAvailable} />

      <div className="run-head">
        <div>
          <span className="page-eyebrow">任务进展</span>
          <h1 className="page-title">{summary ? summary.headline : error ? "暂时无法读取任务状态" : "正在读取任务状态…"}</h1>
          {status ? <p className="run-goal">{status.goal}</p> : null}
          {summary ? <p className="page-subtitle">{summary.detail}</p> : null}
        </div>
        <div className="page-actions">
          {status ? <StatusLabel value={status.status} /> : null}
          {reportAvailable ? <Link className="btn btn-primary" href={`/research/${validId}/report`}>查看准备成果</Link> : null}
          {needsDecision ? <Link className="btn btn-primary" href={`/research/${validId}/plan`}>审阅并确认计划</Link> : null}
          {terminal && !reportAvailable ? <Link className="btn btn-secondary" href={`/research/${validId}/recovery`}>失败与恢复</Link> : null}
        </div>
      </div>

      {error ? <ErrorNotice title="状态读取没有完成">{error}</ErrorNotice> : null}
      {status ? <TaskNotice status={status} /> : null}

      {status && !terminal ? (
        <div className="live-strip" role="status">
          <span className={`live-dot${busy && !pollingPaused ? " is-pulsing" : ""}`} aria-hidden="true" />
          <span>{pollingPaused ? "页面回到前台后继续自动刷新。" : busy ? "每 2.5 秒向服务端读取一次状态" : "已停止自动刷新"}</span>
          <span className="tiny muted">最多 {MAX_POLLS} 次；离开页面不会取消任务。</span>
          {!busy ? <button className="btn btn-secondary btn-sm" type="button" onClick={() => startPolling(validId)}>继续查询</button> : null}
        </div>
      ) : null}

      {!status && !busy ? (
        <button className="btn btn-secondary" type="button" onClick={() => startPolling(validId)}>继续查询</button>
      ) : null}

      <div className="run-layout">
        <div className="run-main">
          <Panel title="本次准备" caption="任务目标与已保存的方案范围">
            <p className="run-scope-goal">{status?.goal ?? "正在读取准备目标…"}</p>
            <div className="run-scope-grid">
              <div><span>任务方案</span><strong>{currentPlan === "unknown" ? "暂未核对" : `第 ${plan?.snapshot.plan.revision ?? modelPlan?.revision} 版 · ${currentPlan === "pending_confirmation" ? "待确认" : currentPlan === "confirmed" ? "已确认" : "已取消"}`}</strong></div>
              <div><span>资料数量</span><strong>{plan ? plan.snapshot.request.source_urls.filter((url) => url.trim()).length : "未知"}</strong></div>
              <div><span>结果上限</span><strong>{plan ? plan.snapshot.request.budget.max_results : "未知"}</strong></div>
              <div><span>任务时长上限</span><strong>{plan ? `${Math.round(plan.snapshot.request.budget.timeout_seconds / 60)} 分钟` : "未知"}</strong></div>
            </div>
            <div className="run-next-actions">
              {needsDecision ? <Link className="btn btn-secondary btn-sm" href={`/research/${validId}/plan`}>审阅并确认方案</Link> : null}
              {reportAvailable ? <Link className="btn btn-primary btn-sm" href={`/research/${validId}/report`}>查看准备成果</Link> : null}
              {reportAvailable ? <Link className="btn btn-secondary btn-sm" href={`/research/${validId}/sources`}>核对引用出处</Link> : null}
              {terminal && !reportAvailable ? <Link className="btn btn-secondary btn-sm" href={`/research/${validId}/recovery`}>查看中断与恢复</Link> : null}
              <Link className="link-action" href="/research/new">设置另一项准备</Link>
            </div>
          </Panel>

          {status?.status === "waiting_user" && !needsDecision ? <div className="notice" role="status">
            当前任务需要你的处理，尚未核对到待确认方案。本页不会猜测需要补充的内容。
            <Link className="link-action" href={`/research/${validId}/plan`}>查看任务方案</Link>
          </div> : null}

          <Panel title="执行阶段" caption="按服务端状态推导，不是事件流">
            <div className="stage-trail">
              {stages.map((stage) => (
                <div className="stage" data-state={stage.state} key={stage.key}>
                  <span className="stage-dot" aria-hidden="true" />
                  <h4>{stage.title}</h4>
                  <p>{stage.note}</p>
                </div>
              ))}
            </div>
          </Panel>

          <Panel title="状态更新" caption="仅记录此页面本次读取到的服务端状态，不代表完整操作日志">
            {observations.length ? (
              <ol className="observation-list">
                {observations.map((item, index) => (
                  <li key={`${item.at}-${index}`}>
                    <span className="observation-time mono">{new Date(item.at).toLocaleTimeString("zh-CN")}</span>
                    <span className="observation-body">
                      <StatusLabel value={item.status} />
                      {item.runStatus ? <span className="tag tag-outline">运行 {item.runStatus}</span> : null}
                      <span className="tiny muted">版本 {item.version}{item.generation === null ? "" : ` · 代次 ${item.generation}`}</span>
                    </span>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="panel-empty">还没有读到状态变化；下一次轮询会记录第一条。</p>
            )}
            <CapabilityGap>
              当前服务端未提供完整任务活动记录；离开页面后，本地观察记录不会保留。
            </CapabilityGap>
          </Panel>

          {modelPlan ? (
            <details className="disclosure plan-details">
              <summary>模型处理计划（只读）</summary>
              <ModelPlanView plan={modelPlan} />
            </details>
          ) : null}
          {planState === "error" ? <p className="panel-empty">v2 模型计划暂不可用；任务状态读取保持独立。</p> : null}

          <details className="disclosure plan-details">
            <summary>技术信息</summary>
            <dl className="meta-grid">
              <div><dt>任务 ID</dt><dd>{validId}</dd></div>
              {status?.current_run_id ? <div><dt>运行 ID</dt><dd>{status.current_run_id}</dd></div> : null}
              {status ? <div><dt>任务状态</dt><dd>{status.status}</dd></div> : null}
              {status ? <div><dt>运行状态</dt><dd>{status.run_status ?? "未返回"}</dd></div> : null}
              {status ? <div><dt>任务版本</dt><dd>{status.version}</dd></div> : null}
              {status ? <div><dt>代次</dt><dd>{status.generation ?? "未返回"}</dd></div> : null}
              {status ? <div><dt>错误分类</dt><dd>{status.error_code ?? "无"}</dd></div> : null}
            </dl>
          </details>
        </div>

      </div>
    </>
  );
}
