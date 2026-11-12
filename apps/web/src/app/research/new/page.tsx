"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import ProfilePlanForm from "../../profile-plan-form";
import RecoveryForm from "../../recovery-form";
import { clearSessionTaskId, saveSessionTaskId } from "../../../lib/task-session";
import { ApiError, createResearchTask, resolveRequestIdentity } from "../../../lib/research-api";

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

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const selectedSources = sourceUrls.map((url) => url.trim()).filter(Boolean);
    if (!goal.trim() || busy) return;
    const previous = taskId && submittedGoal && submittedSources ? { taskId, goal: submittedGoal, sourceUrls: submittedSources } : null;
    const identity = resolveRequestIdentity(previous, goal.trim(), selectedSources, () => crypto.randomUUID(), error ? "retry" : "new");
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
  const locked = busy || (!!taskId && !!error);
  return <main className="page new-page">
    <header className="page-head">
      <h1>新建研究</h1>
      <p className="lede">描述你的背景和目标岗位。CR 会先给出研究计划，你确认后才开始从公开资料中检索证据。</p>
    </header>

    <ProfilePlanForm
      onTrack={(id) => { saveSessionTaskId(id); router.push(`/research/${id}`); }}
      onCreated={(id) => router.push(`/research/${id}/plan`)}
      resume={false}
    />

    <section className="alt-paths" aria-label="其他方式">
      <details id="task-path" className="alt-path">
        <summary>
          <span className="alt-path-title">只有研究目标和来源？直接开始</span>
          <span className="hint">不填写背景和岗位，也不生成计划，提交后立即开始研究。</span>
        </summary>
        <form onSubmit={submit} className="alt-path-body">
          <div className="field">
            <label htmlFor="goal">研究目标</label>
            <textarea id="goal" value={goal} onChange={(event) => setGoal(event.target.value)} maxLength={4000}
              placeholder="描述你想研究的岗位、技术或问题" required disabled={locked} />
            <p className="hint">{goal.length} / 4000</p>
          </div>
          <fieldset className="field" disabled={locked}>
            <legend className="label">来源地址（1–3 个）</legend>
            <p className="hint">目前只支持 langchain-ai/langgraph 仓库固定 commit 的 Markdown（.md）文件地址。</p>
            {sourceUrls.map((url, index) => <div className="inline-field source-line" key={index}>
              <label htmlFor={`source-${index}`} className="visually-hidden">来源 {index + 1}</label>
              <input id={`source-${index}`} className="mono" type="url" value={url} maxLength={2048}
                placeholder="https://raw.githubusercontent.com/langchain-ai/langgraph/{commit}/README.md"
                onChange={(event) => setSourceUrls((values) => values.map((item, i) => i === index ? event.target.value : item))} />
              {sourceUrls.length > 1 && <button className="text-button danger-text" type="button" aria-label={`移除来源 ${index + 1}`}
                onClick={() => setSourceUrls((values) => values.filter((_, i) => i !== index))}>移除</button>}
            </div>)}
            {sourceUrls.length < 3 && <button className="text-button" type="button" onClick={() => setSourceUrls((values) => [...values, ""])}>添加来源</button>}
          </fieldset>
          {error && <p className="notice" role="alert">{error}</p>}
          <div className="actions">
            <button type="submit" disabled={busy || !goal.trim() || !sourceUrls.some((url) => url.trim())}>{busy ? "处理中…" : sourcesChanged || goalChanged ? "创建新任务" : error && taskId ? "重试同一任务" : "开始研究"}</button>
            {error && taskId && <button className="text-button" type="button" onClick={() => { clearSessionTaskId(); setTaskId(null); setSubmittedGoal(null); setSubmittedSources(null); setError(null); }}>清除失败任务</button>}
          </div>
        </form>
      </details>

      <div id="recover" className="alt-path alt-path-plain"><RecoveryForm busy={busy} /></div>
    </section>
  </main>;
}
