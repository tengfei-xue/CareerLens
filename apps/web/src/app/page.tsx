"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import ProfilePlanForm from "./profile-plan-form";
import ModelPlanView from "../lib/model-plan-view";
import ReportView from "../lib/report-view";
import TaskNotice from "../lib/task-notice";
import { fetchTaskProgress, isCurrentGeneration, isTerminalStatus, shouldResumePolling } from "../lib/task-polling";
import { canSubmitRecoveryTask, clearSessionTaskId, normalizeTaskId, readSessionTaskId, saveSessionTaskId } from "../lib/task-session";
import {
  ApiError,
  createResearchTask,
  fetchModelPlan,
  fetchResearchReport,
  fetchResearchStatus,
  resolveRequestIdentity,
  type ModelPlan,
  type ResearchReport,
  type ResearchStatus,
} from "../lib/research-api";

const POLL_INTERVAL_MS = 2500;
const MAX_POLLS = 120;
function taskIdError(value: string) {
  return normalizeTaskId(value) ? null : "请输入有效的任务 ID。";
}

function messageFor(error: unknown) {
  if (error instanceof ApiError) {
    if (error.status === 404) return "任务或报告暂不可用，请稍后重试。";
    if (error.status === 409) return "任务标识冲突，请重新提交目标。";
    if (error.status === 422) return "研究目标无效，请检查后重试。";
    if (error.status === 403) return "请求未通过本地来源保护，请确认从受控本地工作台访问。";
    if (error.status >= 500) return "研究服务暂时不可用，请稍后重试。";
  }
  return "网络连接暂时不可用，请重试。";
}

export default function Home() {
  const [goal, setGoal] = useState("");
  const [sourceUrls, setSourceUrls] = useState([""]);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [submittedGoal, setSubmittedGoal] = useState<string | null>(null);
  const [submittedSources, setSubmittedSources] = useState<string[] | null>(null);
  const [status, setStatus] = useState<ResearchStatus | null>(null);
  const [report, setReport] = useState<ResearchReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pollingPaused, setPollingPaused] = useState(false);
  const [modelPlan, setModelPlan] = useState<ModelPlan | null>(null);
  const [planState, setPlanState] = useState<"idle" | "loading" | "available" | "unavailable" | "error">("idle");
  const [planError, setPlanError] = useState<string | null>(null);
  const generation = useRef(0);
  const polls = useRef(0);
  const planAttempted = useRef<string | null>(null);
  const [recoveryId, setRecoveryId] = useState("");
  const [recoveryError, setRecoveryError] = useState<string | null>(null);
  const [hydrated, setHydrated] = useState(false);

  const poll = useCallback(async (id: string, current: number) => {
    while (generation.current === current && !document.hidden && polls.current < MAX_POLLS) {
      polls.current += 1;
      try {
        const includePlan = planAttempted.current !== id;
        if (includePlan) setPlanState("loading");
        const progress = await fetchTaskProgress(id, {
          loadStatus: fetchResearchStatus,
          loadPlan: fetchModelPlan,
          loadReport: fetchResearchReport,
          includePlan,
        });
        if (generation.current !== current) return;
        if (includePlan) planAttempted.current = id;
        setStatus(progress.status);
        setError(progress.error ? messageFor(progress.error) : null);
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
          setPlanError("v2 计划暂不可用；任务状态与报告读取仍保持独立。");
        }
        if (progress.report) setReport(progress.report);
        if (progress.terminal) {
          setBusy(false);
          return;
        }
      } catch (reason) {
        if (generation.current !== current) return;
        setError(messageFor(reason));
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

  const resetModelPlan = useCallback(() => {
    planAttempted.current = null;
    setModelPlan(null);
    setPlanState("idle");
    setPlanError(null);
  }, []);

  // The manual retry is the only report read outside the poll loop, so it needs
  // the same generation fence: a response that lands after a restore, a new task
  // or a clear must not overwrite the report/error of the current task.
  const retryReport = useCallback((id: string) => {
    const current = ++generation.current;
    void fetchResearchReport(id)
      .then((value) => {
        if (!isCurrentGeneration(generation.current, current)) return;
        setReport(value);
      })
      .catch((reason) => {
        if (!isCurrentGeneration(generation.current, current)) return;
        setError(messageFor(reason));
      });
  }, []);

  const restoreTask = useCallback((id: string) => {
    setRecoveryError(null);
    setRecoveryId(id);
    setTaskId(id);
    setSubmittedGoal(null);
    setSubmittedSources(null);
    setStatus(null);
    setReport(null);
    setError(null);
    resetModelPlan();
    saveSessionTaskId(id);
    startPolling(id);
  }, [resetModelPlan, startPolling]);

  useEffect(() => {
    setHydrated(true);
    const stored = readSessionTaskId();
    if (stored) restoreTask(stored);
    return () => { generation.current += 1; };
  }, [restoreTask]);

  useEffect(() => {
    if (!taskId) return;
    const onVisibility = () => {
      if (document.hidden) {
        generation.current += 1;
        setBusy(false);
        setPollingPaused(true);
      } else if (shouldResumePolling(pollingPaused, status)) {
        startPolling(taskId);
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, [pollingPaused, startPolling, status?.status, taskId]);

  function recover(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!hydrated || busy) return;
    const id = normalizeTaskId(recoveryId);
    if (!id) {
      setRecoveryError(taskIdError(recoveryId));
      return;
    }
    restoreTask(id);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!goal.trim() || busy) return;
    const selectedSources = sourceUrls.map((url) => url.trim()).filter(Boolean);
    const previous = taskId && submittedGoal && submittedSources ? { taskId, goal: submittedGoal, sourceUrls: submittedSources } : null;
    const identity = resolveRequestIdentity(previous, goal.trim(), selectedSources, () => crypto.randomUUID(),
      terminal ? "new" : "retry");
    const id = identity.taskId;
    setRecoveryId("");
    setRecoveryError(null);
    setSubmittedGoal(identity.goal);
    setSubmittedSources(identity.sourceUrls);
    setTaskId(id);
    saveSessionTaskId(id);
    setStatus(null);
    setReport(null);
    setError(null);
    resetModelPlan();
    setBusy(true);
    const current = ++generation.current;
    try {
      const created = await createResearchTask(id, goal.trim(), selectedSources);
      if (generation.current !== current) return;
      setStatus({ id: created.task_id, goal: goal.trim(), status: "queued", current_run_id: created.run_id,
        version: 1, cancel_requested: false, pause_requested: false, generation: created.generation,
        run_status: "queued", error_code: null });
      polls.current = 0;
      void poll(id, current);
    } catch (reason) {
      if (generation.current !== current) return;
      setError(messageFor(reason));
      setBusy(false);
    }
  }

  const terminal = status ? isTerminalStatus(status.status) : null;
  const selectedSources = sourceUrls.map((url) => url.trim()).filter(Boolean);
  const sourcesChanged = !!submittedSources && JSON.stringify(selectedSources) !== JSON.stringify(submittedSources);

  return (
    <main>
      <header className="topbar"><span className="brand">CR <i>/</i> PERSONAL AGENT</span><span className="local-mark">本地研究</span></header>
      <ProfilePlanForm onTrack={(id) => { saveSessionTaskId(id); setRecoveryId(""); setRecoveryError(null); resetModelPlan(); setTaskId(id); setSubmittedGoal(null); setSubmittedSources(null); setReport(null); setStatus(null); setError(null); startPolling(id); }} />
      <section className="workspace" aria-labelledby="page-title">
        <div className="section-heading"><div><p className="eyebrow">研究工作台</p><h1 id="page-title">新的研究任务</h1></div></div>
        <form onSubmit={recover} className="task-form" aria-label="恢复已有任务"
          aria-busy={!hydrated} data-hydrated={hydrated ? "true" : "false"}>
          <div className="source-row">
            <label htmlFor="recovery-task-id">任务 ID</label>
            <input id="recovery-task-id" type="text" value={recoveryId} maxLength={36}
              onChange={(event) => { setRecoveryId(event.target.value); setRecoveryError(null); }}
              placeholder="粘贴已创建任务的任务 ID" autoComplete="off" disabled={!hydrated || busy} />
          </div>
          {recoveryError && <p className="notice" role="alert">{recoveryError}</p>}
          <div className="form-footer"><span className="muted">仅读取已有任务，不会创建或改写任务。</span>
            <button className="secondary" type="submit"
              disabled={!canSubmitRecoveryTask(hydrated, busy, recoveryId)}>恢复任务</button>
          </div>
        </form>
        <form onSubmit={submit} className="task-form">
          <label htmlFor="goal">研究目标</label>
          <textarea id="goal" value={goal} onChange={(event) => setGoal(event.target.value)} maxLength={4000}
            placeholder="描述你想研究的岗位、技术或问题" required disabled={busy || (!!taskId && !!error && !terminal)} />
          <fieldset className="source-fields" disabled={busy || (!!taskId && !!error && !terminal)}>
            <legend>公开 Markdown 来源（必填 1–3 个）</legend>
            <p className="muted">仅接受 langchain-ai/langgraph 仓库的固定 commit `.md` HTTPS 地址；不接受分支、任意网址或私有地址。</p>
            {sourceUrls.map((url, index) => <div className="source-row" key={index}>
              <label htmlFor={`source-${index}`}>来源 {index + 1}</label>
              <input id={`source-${index}`} type="url" value={url} onChange={(event) => setSourceUrls((values) => values.map((item, i) => i === index ? event.target.value : item))}
                maxLength={2048} placeholder="https://raw.githubusercontent.com/langchain-ai/langgraph/{commit}/{path}.md" />
              {sourceUrls.length > 1 && <button className="icon-button" type="button" aria-label={`移除来源 ${index + 1}`} onClick={() => setSourceUrls((values) => values.filter((_, i) => i !== index))}>×</button>}
            </div>)}
            {sourceUrls.length < 3 && <button className="secondary" type="button" onClick={() => setSourceUrls((values) => [...values, ""])}>添加来源</button>}
          </fieldset>
          <div className="form-footer"><span className="muted">{goal.length} / 4000</span>
            <button type="submit" disabled={busy || !goal.trim() || !sourceUrls.some((url) => url.trim())}>{busy ? "处理中…" : terminal || sourcesChanged || (taskId && submittedGoal !== goal.trim()) ? "创建新任务" : taskId && error ? "重试同一任务" : "开始研究"}</button>
          </div>
        </form>
      </section>

      {taskId && <section className="task-section" aria-labelledby="task-heading">
        <div className="section-heading"><div><p className="eyebrow">任务状态</p><h2 id="task-heading">当前任务</h2></div>
          {status && <span className={`status status-${status.status}`}>{statusLabel(status.status)}</span>}
        </div>
        <dl className="task-meta"><div><dt>任务 ID</dt><dd>{taskId}</dd></div>
          {status?.current_run_id && <div><dt>运行 ID</dt><dd>{status.current_run_id}</dd></div>}
          {status?.generation != null && <div><dt>代次</dt><dd>{status.generation}</dd></div>}
        </dl>
        <TaskNotice status={status} />
        {error && <p className="notice" role="alert">{error}</p>}
        {planState === "loading" && <p className="muted" role="status">正在读取 v2 计划…</p>}
        {planState === "unavailable" && <p className="muted">此任务没有可读的 v2 模型计划；任务状态与报告读取仍按原流程工作。</p>}
        {planState === "error" && <p className="notice" role="alert">{planError}</p>}
        {modelPlan && <ModelPlanView plan={modelPlan} />}
        {!terminal && <p className="muted" role="status">{pollingPaused ? "页面重新显示后继续查询。" : busy ? "正在查询任务状态…" : "轮询已暂停。"}</p>}
        {!busy && !terminal && <button className="secondary" type="button" onClick={() => startPolling(taskId)}>继续查询</button>}
        {!busy && terminal && status && ["succeeded", "partial"].includes(status.status) && !report &&
          <button className="secondary" type="button" onClick={() => retryReport(taskId)}>重试读取报告</button>}
        {error && taskId && <button className="text-button" type="button" onClick={() => { generation.current += 1; clearSessionTaskId(); setTaskId(null); setRecoveryId(""); setSubmittedGoal(null); setSubmittedSources(null); setStatus(null); setReport(null); setError(null); setRecoveryError(null); resetModelPlan(); }}>创建新任务</button>}
        {terminal && <button className="text-button" type="button" onClick={() => { generation.current += 1; clearSessionTaskId(); setTaskId(null); setRecoveryId(""); setSubmittedGoal(null); setSubmittedSources(null); setStatus(null); setReport(null); setError(null); setRecoveryError(null); resetModelPlan(); setGoal(""); setSourceUrls([""]); }}>清除当前结果</button>}
      </section>}

      {report && <ReportView report={report} />}
      <footer className="footnote">本地受控研究 · 报告当前由已核验原文确定性整理，不代表模型综合结论</footer>
    </main>
  );
}

function statusLabel(value: string) {
  const labels: Record<string, string> = { waiting_user: "待用户确认", queued: "排队中", running: "运行中", reconciling: "结果待核对", paused: "已暂停", succeeded: "已完成", partial: "部分完成", failed: "失败", cancelled: "已取消" };
  return labels[value] ?? "状态不可识别";
}
