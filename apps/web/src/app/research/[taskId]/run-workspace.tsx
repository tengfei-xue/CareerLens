"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import ModelPlanView from "../../../lib/model-plan-view";
import TaskNotice, { statusLabel } from "../../../lib/task-notice";
import { fetchTaskProgress, isCurrentGeneration, isTerminalStatus, shouldResumePolling } from "../../../lib/task-polling";
import { normalizeTaskId, saveSessionTaskId } from "../../../lib/task-session";
import { summarizeStatus } from "../../../lib/task-summary";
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
      setError("链接里的任务 ID 不完整或格式不对。请检查链接，或回到工作台按任务 ID 打开。");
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
  const summary = status ? summarizeStatus(status.status) : null;
  return <main className="page run-page">
    <Link className="back-link" href="/">← 工作台</Link>
    {!validId && <section className="run-state" aria-labelledby="run-title">
      <h1 id="run-title">找不到这项研究</h1>
      <p role="alert">{error}</p>
      <Link href="/">返回工作台</Link>
    </section>}

    {validId && <>
      <header className="run-head">
        {status ? <p className="run-goal">{status.goal}</p> : null}
        <h1 id="run-title">{summary ? summary.headline : error ? "暂时无法读取研究状态" : "正在读取研究状态…"}</h1>
        {summary && <p className="lede">{summary.detail}</p>}
      </header>

      {error && <p className="notice" role="alert">{error}</p>}
      <TaskNotice status={status} />

      {reportAvailable && <p className="run-report-link"><Link className="button-link" href={`/research/${validId}/report`}>阅读报告</Link></p>}

      {status && !terminal && <div className="run-live" role="status">
        {pollingPaused ? "页面回到前台后继续自动刷新。" : busy ? <><span className="run-pulse" aria-hidden="true" />自动刷新中</> : "已停止自动刷新。"}
        {!busy && validId && <button className="text-button" type="button" onClick={() => startPolling(validId)}>继续查询</button>}
      </div>}
      {!status && !busy && validId && <button className="secondary" type="button" onClick={() => startPolling(validId)}>继续查询</button>}

      {status && <p className="run-hint muted">{reportAvailable ? "报告保存在本任务中，随时可以通过任务 ID 回来阅读。"
        : terminal ? "可以回到新建研究重新开始，或保留任务 ID 交给维护者核查。"
        : "可以离开本页，稍后在工作台或通过任务 ID 回来查看。"}</p>}

      {modelPlan && <details className="disclosure">
        <summary>模型处理计划（只读）</summary>
        <ModelPlanView plan={modelPlan} />
      </details>}
      {planState === "error" && <p className="muted">{planError}</p>}

      <details className="disclosure">
        <summary>技术信息</summary>
        <dl className="meta-grid">
          <dt>任务 ID</dt><dd>{taskId}</dd>
          {status?.current_run_id && <><dt>运行 ID</dt><dd>{status.current_run_id}</dd></>}
          {status && <><dt>任务状态</dt><dd>{statusLabel(status.status)}</dd></>}
          {status && <><dt>运行状态</dt><dd>{status.run_status ? statusLabel(status.run_status) : "未返回"}</dd></>}
          {status && <><dt>任务版本</dt><dd>{status.version}</dd></>}
          {status && <><dt>代次</dt><dd>{status.generation}</dd></>}
        </dl>
      </details>
    </>}
  </main>;
}
