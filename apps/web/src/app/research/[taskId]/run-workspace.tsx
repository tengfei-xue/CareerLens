"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import ModelPlanView from "../../../lib/model-plan-view";
import TaskNotice from "../../../lib/task-notice";
import { fetchTaskProgress, isTerminalStatus, shouldResumePolling } from "../../../lib/task-polling";
import { normalizeTaskId, saveSessionTaskId } from "../../../lib/task-session";
import { summarizeStatus } from "../../../lib/task-summary";
import { recordTask } from "../../../lib/task-ledger";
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
    if (error.status >= 500) return "研究服务暂时不可用；本页没有创建或重放任务。";
  }
  return "网络连接暂时不可用；请保留任务 ID 后重试。";
}

type Stage = { key: string; title: string; note: string; state: "done" | "current" | "blocked" | "failed" | "upcoming" };

// Long raw URLs are unreadable in a 300px rail; the full value stays in href and title.
function shortenSource(url: string): string {
  const flat = url.replace(/^https?:\/\//, "");
  const parts = flat.split("/");
  if (flat.length <= 46) return flat;
  return `…/${parts.slice(-2).join("/")}`;
}

function stagesFor(status: ResearchStatus | null, reportAvailable: boolean): Stage[] {
  const value = status?.status ?? "";
  const confirmed = Boolean(status) && value !== "waiting_user";
  const queued = ["queued", "running", "retry_wait", "reconciling", "succeeded", "partial", "failed", "cancelled", "paused"].includes(value);
  const running = ["running", "retry_wait"].includes(value);
  const waiting = value === "waiting_user";
  const failed = value === "failed" || value === "cancelled";
  return [
    {
      key: "plan",
      title: "计划确认",
      note: waiting ? "服务端状态为等待用户：先审阅计划，确认后才会执行。" : confirmed ? "计划已确认（服务端状态已不是等待用户）。" : "尚未读到任务状态。",
      state: waiting ? "blocked" : confirmed ? "done" : "upcoming",
    },
    {
      key: "queue",
      title: "排队",
      note: queued ? "任务已进入执行队列。" : "确认计划后进入队列。",
      state: queued ? "done" : waiting ? "upcoming" : "upcoming",
    },
    {
      key: "run",
      title: "读取来源与整理证据",
      note: running ? (status?.run_status ? `运行状态 ${status.run_status}。` : "执行进程正在工作。") : value === "reconciling" ? "模型结果待核对，系统不会自动重放。" : reportAvailable ? "执行已结束。" : failed ? "执行未完成。" : "等待执行开始。",
      state: running ? "current" : value === "reconciling" ? "blocked" : reportAvailable ? "done" : failed ? "failed" : "upcoming",
    },
    {
      key: "report",
      title: "生成报告",
      note: reportAvailable ? (value === "partial" ? "报告已生成，但只覆盖可用来源。" : "报告与引用已生成。") : failed ? "本次没有生成报告。" : "报告只在完成或部分完成时生成。",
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
    if (!validId) {
      setBusy(false);
      setError("链接里的任务 ID 不完整或格式不对。请检查链接，或回到研究历史按任务 ID 打开。");
      return;
    }
    saveSessionTaskId(validId);
    recordTask({ taskId: validId, kind: "task", goal: null });
    void fetchProfilePlan(validId).then(setPlan).catch(() => setPlan(null));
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

  if (!validId) {
    return (
      <>
        <ErrorNotice title="找不到这项研究">{error}</ErrorNotice>
        <Link className="btn btn-secondary" href="/research/history">回到研究历史</Link>
      </>
    );
  }

  const terminal = status ? isTerminalStatus(status.status) : false;
  const reportAvailable = terminal && Boolean(status) && (status!.status === "succeeded" || status!.status === "partial");
  const summary = status ? summarizeStatus(status.status) : null;
  const stages = stagesFor(status, reportAvailable);
  const needsDecision = status?.status === "waiting_user";

  return (
    <>
      <Link className="back-link" href="/research/history"><Icon name="arrowLeft" size={14} />研究历史</Link>
      <TaskTabs taskId={validId} />

      <div className="run-head">
        <div>
          <span className="page-eyebrow">研究进展</span>
          <h1 className="page-title">{summary ? summary.headline : error ? "暂时无法读取研究状态" : "正在读取研究状态…"}</h1>
          {status ? <p className="run-goal">{status.goal}</p> : null}
          {summary ? <p className="page-subtitle">{summary.detail}</p> : null}
        </div>
        <div className="page-actions">
          {status ? <StatusLabel value={status.status} /> : null}
          {reportAvailable ? <Link className="btn btn-primary" href={`/research/${validId}/report`}>阅读报告</Link> : null}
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

          <Panel title="状态观察记录" caption="本页每次读到新状态时追加；只记录本浏览器本次观察">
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
              后端没有任务事件流或运行日志接口，这里只能显示本页面亲自读到的状态。完整活动记录需要后端事件契约。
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

        <aside className="reader-rail">
          <Panel title="本任务的范围" caption="来自任务状态与计划快照">
            <div className="summary-line"><span>研究目标</span><strong className="is-wrap">{status?.goal ?? "读取中"}</strong></div>
            <div className="summary-line">
              <span>计划</span>
              <strong>{plan ? `第 ${plan.snapshot.plan.revision} 版 · ${plan.snapshot.plan.status === "pending_confirmation" ? "待确认" : plan.snapshot.plan.status === "confirmed" ? "已确认" : "已拒绝"}` : "没有计划快照"}</strong>
            </div>
            <div className="summary-line"><span>来源数</span><strong>{plan ? plan.snapshot.request.source_urls.filter((url) => url.trim()).length : "未知"}</strong></div>
            <div className="summary-line"><span>结果上限</span><strong>{plan ? plan.snapshot.request.budget.max_results : "未知"}</strong></div>
            <div className="summary-line"><span>超时</span><strong>{plan ? `${plan.snapshot.request.budget.timeout_seconds} 秒` : "未知"}</strong></div>
            <div className="summary-line"><span>费用</span><strong className="muted">未接入估算</strong></div>
            {plan ? (
              <ul className="source-list">
                {plan.snapshot.request.source_urls.filter((url) => url.trim()).map((url) => (
                  <li key={url}>
                    <a href={url} target="_blank" rel="noopener noreferrer" title={url}>
                      {shortenSource(url)}
                      <Icon name="external" size={11} />
                    </a>
                  </li>
                ))}
              </ul>
            ) : null}
          </Panel>

          <Panel title="下一步" caption="按当前服务端状态">
            <ul className="quick-list">
              {needsDecision ? <li><Link href={`/research/${validId}/plan`}><strong>审阅并确认计划</strong><span>确认具体版本后才开始执行。</span></Link></li> : null}
              {reportAvailable ? <li><Link href={`/research/${validId}/report`}><strong>阅读报告</strong><span>查看带原文引用的结论与证据。</span></Link></li> : null}
              {reportAvailable ? <li><Link href={`/research/${validId}/sources`}><strong>核对来源</strong><span>按来源查看被引用的原文片段。</span></Link></li> : null}
              {terminal && !reportAvailable ? <li><Link href={`/research/${validId}/recovery`}><strong>失败与恢复</strong><span>先核对状态，再决定是否新建研究。</span></Link></li> : null}
              <li><Link href="/research/new"><strong>新建另一项研究</strong><span>新任务与原任务互不影响。</span></Link></li>
            </ul>
          </Panel>
        </aside>
      </div>
    </>
  );
}
