"use client";

import { type FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import PlanEditor from "../../../components/research/plan-editor";
import PageHeader from "../../../components/ui/page-header";
import { TextAreaField } from "../../../components/ui/form";
import { clearSessionTaskId, saveSessionTaskId } from "../../../lib/task-session";
import { recordTask } from "../../../lib/task-ledger";
import { ApiError, createResearchTask, resolveRequestIdentity } from "../../../lib/research-api";

const STEPS = ["设定目标", "选择范围", "确认计划", "开始研究"];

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
    const previous = taskId && submittedGoal && submittedSources
      ? { taskId, goal: submittedGoal, sourceUrls: submittedSources }
      : null;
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
      recordTask({ taskId: created.task_id, kind: "task", goal: goal.trim() });
      router.push(`/research/${created.task_id}`);
    } catch (reason) {
      setError(messageFor(reason));
      setBusy(false);
    }
  }

  const selectedSources = sourceUrls.map((url) => url.trim()).filter(Boolean);
  const sourcesChanged = Boolean(submittedSources) && JSON.stringify(selectedSources) !== JSON.stringify(submittedSources);
  const goalChanged = Boolean(submittedGoal) && submittedGoal !== goal.trim();
  const locked = busy || (Boolean(taskId) && Boolean(error));
  void clearSessionTaskId;
  void sourcesChanged;
  void goalChanged;
  void locked;

  return (
    <>
      <PageHeader
        title="新建研究"
        subtitle="通过四步向导，设定研究目标并生成个性化研究计划"
      />

      <ol className="stepper" aria-label="研究步骤">
        {STEPS.map((label, index) => (
          <li key={label} className={index === 0 ? "is-active" : undefined}>
            <span className="step-index" aria-hidden="true">{index + 1}</span>
            <span>{label}</span>
            {index < STEPS.length - 1 ? <span className="step-line" aria-hidden="true" /> : null}
          </li>
        ))}
      </ol>

      <PlanEditor
        onTrack={(id) => {
          saveSessionTaskId(id);
          recordTask({ taskId: id, kind: "task", goal: null });
          router.push(`/research/${id}`);
        }}
        onCreated={(id) => {
          recordTask({ taskId: id, kind: "plan", goal: null });
          router.push(`/research/${id}/plan`);
        }}
        resume={false}
      />

      <details className="disclosure plain-disclosure">
        <summary>只有目标和来源时，可以直接排队（不生成计划）</summary>
        <form onSubmit={submit} className="alt-path-body">
          <TextAreaField
            id="goal"
            label="研究目标"
            hint={`${goal.length} / 4000`}
            value={goal}
            maxLength={4000}
            placeholder="描述你想研究的岗位、技术或问题"
            required
            disabled={locked}
            onChange={(event) => setGoal(event.target.value)}
          />
          <fieldset className="field-set" disabled={locked}>
            <legend className="field-label">来源地址（1–3 个）</legend>
            <p className="field-hint">目前只支持 langchain-ai/langgraph 仓库固定 commit 的 Markdown（.md）文件地址。</p>
            {sourceUrls.map((url, index) => (
              <div className="source-line" key={index}>
                <label className="visually-hidden" htmlFor={`source-${index}`}>来源 {index + 1}</label>
                <input
                  id={`source-${index}`}
                  className="control"
                  type="url"
                  value={url}
                  maxLength={2048}
                  placeholder="https://raw.githubusercontent.com/langchain-ai/langgraph/{commit}/README.md"
                  onChange={(event) => setSourceUrls((values) => values.map((item, i) => (i === index ? event.target.value : item)))}
                  style={{ fontFamily: "var(--font-mono)", fontSize: 13 }}
                />
                {sourceUrls.length > 1 ? (
                  <button
                    className="link-action is-danger"
                    type="button"
                    onClick={() => setSourceUrls((values) => values.filter((_, i) => i !== index))}
                  >
                    移除
                  </button>
                ) : null}
              </div>
            ))}
            {sourceUrls.length < 3 ? (
              <button className="btn btn-secondary btn-sm" type="button" onClick={() => setSourceUrls((values) => [...values, ""])}>
                添加来源
              </button>
            ) : null}
          </fieldset>
          <div className="wizard-footer">
            <span className="tiny muted">提交后立即进入执行队列，不会生成待确认计划。</span>
            <button className="btn btn-secondary" type="submit" disabled={busy || !goal.trim()}>直接排队</button>
          </div>
          {error ? <p className="field-error" role="alert">{error}</p> : null}
        </form>
      </details>
    </>
  );
}
