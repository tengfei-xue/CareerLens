"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import ModelPlanView from "../../../lib/model-plan-view";
import TaskNotice, { statusLabel } from "../../../lib/task-notice";
import { fetchTaskProgress, isCurrentGeneration, isTerminalStatus, shouldResumePolling } from "../../../lib/task-polling";
import { normalizeTaskId, saveSessionTaskId, clearSessionTaskId } from "../../../lib/task-session";
import {
  ApiError,
  fetchModelPlan,
  fetchResearchStatus,
  type ModelPlan,
  type ResearchStatus,
} from "../../../lib/research-api";

const POLL_INTERVAL_MS = 2500;
const MAX_POLLS = 120;

function failureMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return "任务暂不可用，请核对链接或任务 ID。";
    if (error.status === 403) return "请求未通过本地来源保护，请从本地工作台打开。";
    if (error.status >= 500) return "研究服务暂时不可用；本页没有创建或重放任务。";
  }
  return "网络连接暂时不可用；请保留任务 ID 后重试。";
}

export default function RunWorkspace({ taskId }: { taskId: string }) {
  const [status, setStatus] = useState<ResearchStatus | null>(null);
  const [modelPlan, setModelPlan] = useState<ModelPlan | null>(null);
  const [planState, setPlanState] = useState<"idle" | "loading" | "available" | "unavailable" | "error">("idle");
  const [planError, setPlanError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const [pollingPaused, setPollingPaused] = useState(false);
  const generation = useRef(0);
  const polls = useRef(0);
  const planAttempted = useRef<string | null>(null);
  const validId = normalizeTaskId(taskId);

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
        setError(progress.error ? failureMessage(progress.error) : null);
        if (progress.plan?.kind === "available") {
          setModelPlan(progress.plan.plan);
          setPlanState("available");
          setPlanError(null);
        } else if (progress.plan?.kind === "unavailable") {
          setModelPlan(null);
          setPlanState("unavailable");
          setPlanError(null);
        } else if (progress.plan?.kind === "failed") {
          setModelPlan(null);
          setPlanState("error");
          setPlanError("v2 计划暂不可用；任务状态读取保持独立。");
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
  }, []);

  const startPolling = useCallback((id: string) => {
    const current = ++generation.current;
    polls.current = 0;
    setBusy(true);
    setPollingPaused(document.hidden);
    void poll(id, current);
  }, [poll]);

  useEffect(() => {
    if (!validId) {
      setBusy(false);
      setError("任务链接无效；本页不会创建新任务。");
      return;
    }
    saveSessionTaskId(validId);
    startPolling(validId);
    return () => { generation.current += 1; };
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

  const terminal = status ? isTerminalStatus(status.status) : false;
  const reportAvailable = terminal && !!status && (status.status === "succeeded" || status.status === "partial");
  return <main className="run-page">
    <header className="topbar">
      <span className="brand">CR / 运行工作区</span>
      <Link href="/" onClick={() => clearSessionTaskId()}>新建研究</Link>
    </header>

    <section className="run-masthead" aria-labelledby="run-title">
      <p className="eyebrow">运行 / 已持久化状态</p>
      <div className="run-masthead-row">
        <div>
          <h1 id="run-title">任务进展</h1>
          <p className="run-lead">状态来自已持久化任务记录。这里不推断执行节点，也不把排队当作运行成功。</p>
        </div>
        {status && <span className={`status status-${status.status}`}>{statusLabel(status.status)}</span>}
      </div>
    </section>

    {!validId && <section className="run-state run-state-error" aria-labelledby="run-error-heading">
      <h2 id="run-error-heading">任务暂不可读</h2>
      <p role="alert">{error}</p>
      <Link className="text-button" href="/">返回研究工作台</Link>
    </section>}

    {validId && <div className="run-layout">
      <section className="run-primary" aria-labelledby="run-status-heading">
        <div className="section-heading">
          <div><h2 id="run-status-heading">当前状态</h2></div>
          {status && <span className="muted">版本 {status.version}</span>}
        </div>
        {error && <p className="notice" role="alert">{error}</p>}
        {!status && busy && <p className="muted" role="status">正在读取任务状态…</p>}
        <TaskNotice status={status} />
        {status && <dl className="task-meta run-meta">
          <div><dt>任务状态</dt><dd>{statusLabel(status.status)}</dd></div>
          <div><dt>运行状态</dt><dd>{status.run_status ? statusLabel(status.run_status) : "未返回"}</dd></div>
          <div><dt>最后代次</dt><dd>{status.generation}</dd></div>
        </dl>}
        {!terminal && <p className="muted" role="status">{pollingPaused ? "页面重新显示后继续查询。" : busy ? "正在查询任务状态…" : "轮询已暂停。"}</p>}
        {!busy && !terminal && validId && <button className="secondary" type="button" onClick={() => startPolling(validId)}>继续查询</button>}
        {reportAvailable && <p className="run-report-link"><Link href={`/research/${validId}/report`}>打开报告与引用</Link></p>}
        <details className="run-technical">
          <summary>技术信息</summary>
          <dl className="task-meta">
            <div><dt>任务 ID</dt><dd>{taskId}</dd></div>
            {status?.current_run_id && <div><dt>运行 ID</dt><dd>{status.current_run_id}</dd></div>}
            {status && <div><dt>任务版本</dt><dd>{status.version}</dd></div>}
          </dl>
        </details>
      </section>

      <aside className="run-plan" aria-labelledby="run-plan-heading">
        <div className="section-heading"><div><p className="eyebrow">模型计划</p><h2 id="run-plan-heading">只读计划</h2></div></div>
        <p className="muted">读取既有 v2 计划；打开本页不构成模型同意或执行授权。</p>
        {planState === "loading" && <p className="muted" role="status">正在读取 v2 计划…</p>}
        {planState === "unavailable" && <p className="muted">此任务没有可读的 v2 模型计划。</p>}
        {planState === "error" && <p className="notice" role="alert">{planError}</p>}
        {modelPlan && <ModelPlanView plan={modelPlan} />}
      </aside>
    </div>}

    <footer className="footnote">本地受控研究 · 状态与计划只读展示，不提供未实现的暂停、取消或事件流。</footer>
  </main>;
}
