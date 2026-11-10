"use client";

import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import ProfilePlanForm from "../../profile-plan-form";
import { canSubmitRecoveryTask, clearSessionTaskId, normalizeTaskId, saveSessionTaskId } from "../../../lib/task-session";
import { ApiError, createResearchTask, resolveRequestIdentity } from "../../../lib/research-api";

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

export default function NewResearchPage() {
  const router = useRouter();
  const [goal, setGoal] = useState("");
  const [sourceUrls, setSourceUrls] = useState([""]);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [submittedGoal, setSubmittedGoal] = useState<string | null>(null);
  const [submittedSources, setSubmittedSources] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [recoveryId, setRecoveryId] = useState("");
  const [recoveryError, setRecoveryError] = useState<string | null>(null);
  const [hydrated, setHydrated] = useState(false);

  useEffect(() => { setHydrated(true); }, []);

  function recover(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!hydrated || busy) return;
    const id = normalizeTaskId(recoveryId);
    if (!id) {
      setRecoveryError(taskIdError(recoveryId));
      return;
    }
    saveSessionTaskId(id);
    router.push(`/research/${id}`);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const selectedSources = sourceUrls.map((url) => url.trim()).filter(Boolean);
    if (!goal.trim() || busy) return;
    const previous = taskId && submittedGoal && submittedSources ? { taskId, goal: submittedGoal, sourceUrls: submittedSources } : null;
    const identity = resolveRequestIdentity(previous, goal.trim(), selectedSources, () => crypto.randomUUID(), error ? "retry" : "new");
    setRecoveryId("");
    setRecoveryError(null);
    setSubmittedGoal(identity.goal);
    setSubmittedSources(identity.sourceUrls);
    setTaskId(identity.taskId);
    saveSessionTaskId(identity.taskId);
    setError(null);
    setBusy(true);
    try {
      const created = await createResearchTask(identity.taskId, goal.trim(), selectedSources);
      saveSessionTaskId(created.task_id);
      router.push(`/research/${created.task_id}`);
    } catch (reason) {
      setError(messageFor(reason));
      setBusy(false);
    }
  }

  const selectedSources = sourceUrls.map((url) => url.trim()).filter(Boolean);
  const sourcesChanged = !!submittedSources && JSON.stringify(selectedSources) !== JSON.stringify(submittedSources);
  const goalChanged = !!submittedGoal && submittedGoal !== goal.trim();
  return <main className="new-page">
    <section className="new-intro" aria-labelledby="new-title">
      <p className="eyebrow">新建研究 / 本地</p>
      <h1 id="new-title">选择一条研究路径</h1>
      <p className="new-lead">两条路径不会合并：路径 A 先审阅计划并明确确认；路径 B 只提交目标与固定来源，立即排队。</p>
      <nav className="new-jump" aria-label="创建路径">
        <a href="#plan-path">路径 A · 资料与计划</a>
        <a href="#task-path">路径 B · 直接创建</a>
      </nav>
    </section>

    <div id="plan-path">
      <ProfilePlanForm
        embedded
        onTrack={(id) => { saveSessionTaskId(id); setRecoveryId(""); setRecoveryError(null); router.push(`/research/${id}`); }}
        onCreated={(id) => router.push(`/research/${id}/plan`)}
        resume={false}
      />
    </div>

    <section id="task-path" className="workspace" aria-labelledby="task-title">
      <div className="section-heading"><div><p className="eyebrow">路径 B / 直接创建</p><h2 id="task-title">目标与固定来源</h2></div></div>
      <form onSubmit={submit} className="task-form">
        <label htmlFor="goal">研究目标</label>
        <textarea id="goal" value={goal} onChange={(event) => setGoal(event.target.value)} maxLength={4000}
          placeholder="描述你想研究的岗位、技术或问题" required disabled={busy || (!!taskId && !!error)} />
        <fieldset className="source-fields" disabled={busy || (!!taskId && !!error)}>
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
          <button type="submit" disabled={busy || !goal.trim() || !sourceUrls.some((url) => url.trim())}>{busy ? "处理中…" : sourcesChanged || goalChanged ? "创建新任务" : error && taskId ? "重试同一任务" : "开始研究"}</button>
        </div>
        {error && <p className="notice" role="alert">{error}</p>}
        {error && taskId && <button className="text-button" type="button" onClick={() => { clearSessionTaskId(); setTaskId(null); setSubmittedGoal(null); setSubmittedSources(null); setError(null); }}>清除失败任务</button>}
      </form>
    </section>

    <section id="recover" className="workspace new-recovery" aria-labelledby="recover-title">
      <div className="section-heading"><div><p className="eyebrow">已有任务</p><h2 id="recover-title">按任务 ID 恢复</h2></div></div>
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
          <button className="secondary" type="submit" disabled={!canSubmitRecoveryTask(hydrated, busy, recoveryId)}>恢复任务</button>
        </div>
      </form>
    </section>

    <footer className="footnote">本地受控研究 · 创建后进入独立运行页；不在此页轮询或展示报告</footer>
  </main>;
}
