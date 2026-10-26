"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import ProfilePlanForm from "./profile-plan-form";
import TaskNotice from "../lib/task-notice";
import {
  ApiError,
  createResearchTask,
  fetchResearchReport,
  fetchResearchStatus,
  resolveRequestIdentity,
  type ResearchReport,
  type ResearchStatus,
} from "../lib/research-api";

const POLL_INTERVAL_MS = 2500;
const MAX_POLLS = 120;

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
  const generation = useRef(0);
  const polls = useRef(0);

  const poll = useCallback(async (id: string, current: number) => {
    while (generation.current === current && !document.hidden && polls.current < MAX_POLLS) {
      polls.current += 1;
      try {
        const next = await fetchResearchStatus(id);
        if (generation.current !== current) return;
        setStatus(next);
        setError(null);
        if (["succeeded", "partial", "failed", "cancelled", "paused", "reconciling"].includes(next.status)) {
          if (next.status === "succeeded" || next.status === "partial") {
            try {
              setReport(await fetchResearchReport(id));
            } catch (reason) {
              if (generation.current === current) setError(messageFor(reason));
            }
          }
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
    setPollingPaused(false);
    void poll(id, current);
  }, [poll]);

  useEffect(() => {
    if (!taskId) return;
    const onVisibility = () => {
      if (document.hidden) {
        generation.current += 1;
        setBusy(false);
        setPollingPaused(true);
      } else if (pollingPaused && !status?.status.match(/^(succeeded|partial|failed|cancelled|paused|reconciling)$/)) {
        startPolling(taskId);
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, [pollingPaused, startPolling, status?.status, taskId]);

  useEffect(() => () => { generation.current += 1; }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!goal.trim() || busy) return;
    const selectedSources = sourceUrls.map((url) => url.trim()).filter(Boolean);
    const previous = taskId && submittedGoal && submittedSources ? { taskId, goal: submittedGoal, sourceUrls: submittedSources } : null;
    const identity = resolveRequestIdentity(previous, goal.trim(), selectedSources, () => crypto.randomUUID(),
      terminal ? "new" : "retry");
    const id = identity.taskId;
    setSubmittedGoal(identity.goal);
    setSubmittedSources(identity.sourceUrls);
    setTaskId(id);
    setStatus(null);
    setReport(null);
    setError(null);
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

  const terminal = status && ["succeeded", "partial", "failed", "cancelled", "paused", "reconciling"].includes(status.status);
  const selectedSources = sourceUrls.map((url) => url.trim()).filter(Boolean);
  const sourcesChanged = !!submittedSources && JSON.stringify(selectedSources) !== JSON.stringify(submittedSources);

  return (
    <main>
      <header className="topbar"><span className="brand">CR <i>/</i> PERSONAL AGENT</span><span className="local-mark">本地研究</span></header>
      <ProfilePlanForm onTrack={(id) => { setTaskId(id); setSubmittedGoal(null); setSubmittedSources(null); setReport(null); setStatus(null); setError(null); startPolling(id); }} />
      <section className="workspace" aria-labelledby="page-title">
        <div className="section-heading"><div><p className="eyebrow">研究工作台</p><h1 id="page-title">新的研究任务</h1></div></div>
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
        {!terminal && <p className="muted" role="status">{pollingPaused ? "页面重新显示后继续查询。" : busy ? "正在查询任务状态…" : "轮询已暂停。"}</p>}
        {!busy && !terminal && <button className="secondary" type="button" onClick={() => startPolling(taskId)}>继续查询</button>}
        {!busy && terminal && status && ["succeeded", "partial"].includes(status.status) && !report &&
          <button className="secondary" type="button" onClick={() => void fetchResearchReport(taskId).then(setReport).catch((reason) => setError(messageFor(reason)))}>重试读取报告</button>}
        {error && taskId && <button className="text-button" type="button" onClick={() => { setTaskId(null); setSubmittedGoal(null); setSubmittedSources(null); setStatus(null); setReport(null); setError(null); }}>创建新任务</button>}
        {terminal && <button className="text-button" type="button" onClick={() => { setTaskId(null); setSubmittedGoal(null); setSubmittedSources(null); setStatus(null); setReport(null); setError(null); setGoal(""); setSourceUrls([""]); }}>清除当前结果</button>}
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

function ReportView({ report }: { report: ResearchReport }) {
  return <section className="report-section" aria-labelledby="report-heading">
    <div className="section-heading"><div><p className="eyebrow">研究结果</p><h2 id="report-heading">报告与引用</h2></div>
      <span className="muted">{report.body_json.adapter === "deterministic-copy-v1" ? "原文整理" : "研究报告"}</span></div>
    <p className="report-goal">{report.body_json.goal}</p>
    {report.body_json.claims.length === 0 && <p className="notice">没有可核验的资料命中，当前结论未知。</p>}
    <div className="claims">{report.body_json.claims.map((claim) => <article className="claim" key={claim.id}>
      <div className="claim-heading"><span>{claim.type === "unknown" ? "未知" : claim.type === "inference" ? "推断" : "资料事实"}</span><span className={`review review-${claim.review_status}`}>{reviewLabel(claim.review_status)}</span></div>
      <p>{claim.text}</p>
      {report.citations.filter((citation) => claim.citation_ids.includes(citation.chunk_id)).map((citation) => <blockquote key={`${citation.chunk_id}-${citation.ordinal}`}>
        <p>{citation.quote}</p><dl><div><dt>来源</dt><dd>{citation.source_id}</dd></div><div><dt>版本</dt><dd>{citation.source_version_id}</dd></div>
          <div><dt>定位</dt><dd>{formatLocator(citation.locator_json)}</dd></div></dl>
      </blockquote>)}
    </article>)}</div>
    {report.body_json.unknowns.length > 0 && <div className="unknowns"><h3>尚未确认</h3><ul>{report.body_json.unknowns.map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}</ul></div>}
  </section>;
}

function reviewLabel(value: string) { return value === "verified" ? "已核验" : value === "unverified" ? "未核验" : "未知"; }
function formatLocator(value: Record<string, unknown>) {
  const start = value.line_start;
  const end = value.line_end;
  const lines = typeof start === "number" && typeof end === "number" ? `行 ${start}-${end}` : null;
  const snapshot = typeof value.snapshot_sha256 === "string" ? `快照 ${value.snapshot_sha256.slice(0, 12)}` : null;
  const source = value.source && typeof value.source === "object" ? `来源定位 ${JSON.stringify(value.source)}` : null;
  return [lines, snapshot, source].filter(Boolean).join(" · ") || JSON.stringify(value) || "未提供";
}
