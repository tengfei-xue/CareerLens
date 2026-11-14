"use client";

import { type FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import PlanEditor from "../../../components/research/plan-editor";
import PageHeader, { Panel } from "../../../components/ui/page-header";
import Icon from "../../../components/ui/icon";
import { ErrorNotice } from "../../../components/ui/states";
import { TextAreaField } from "../../../components/ui/form";
import RecoveryForm from "../../recovery-form";
import { clearSessionTaskId, saveSessionTaskId } from "../../../lib/task-session";
import { recordTask } from "../../../lib/task-ledger";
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

  return (
    <>
      <PageHeader
        eyebrow="新建研究"
        title="先描述问题，再决定要不要执行"
        subtitle="默认路径会先生成一份研究计划：你看清要回答的问题和要读的来源，确认后才开始检索。只有目标和来源时，也可以直接排队。"
      />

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

      <div className="alt-paths">
        <Panel title="另一条创建路径：只有目标和来源，直接排队" caption="不填写背景和岗位，也不生成计划；提交后立即进入执行队列。">
          <details className="disclosure alt-path" id="task-path">
            <summary>展开填写目标与来源</summary>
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
                      style={{ fontFamily: "var(--font-mono)", fontSize: 12 }}
                    />
                    {sourceUrls.length > 1 ? (
                      <button
                        className="link-action is-danger"
                        type="button"
                        aria-label={`移除来源 ${index + 1}`}
                        onClick={() => setSourceUrls((values) => values.filter((_, i) => i !== index))}
                      >
                        移除
                      </button>
                    ) : null}
                  </div>
                ))}
                {sourceUrls.length < 3 ? (
                  <button className="btn btn-secondary btn-sm" type="button" onClick={() => setSourceUrls((values) => [...values, ""])}>
                    <Icon name="plus" size={13} />添加来源
                  </button>
                ) : null}
              </fieldset>
              {error ? <ErrorNotice title="创建任务没有完成">{error}</ErrorNotice> : null}
              <div className="row">
                <button className="btn btn-primary" type="submit" disabled={busy || !goal.trim() || !sourceUrls.some((url) => url.trim())}>
                  {busy ? <><span className="spinner" aria-hidden="true" />处理中…</> : sourcesChanged || goalChanged ? "创建新任务" : error && taskId ? "重试同一任务" : "开始研究"}
                </button>
                {error && taskId ? (
                  <button
                    className="link-action"
                    type="button"
                    onClick={() => {
                      clearSessionTaskId();
                      setTaskId(null);
                      setSubmittedGoal(null);
                      setSubmittedSources(null);
                      setError(null);
                    }}
                  >
                    清除失败任务
                  </button>
                ) : null}
              </div>
            </form>
          </details>
        </Panel>

        <Panel title="已经创建过任务？" caption="按任务 ID 打开，只读取，不会创建或改写任务。">
          <div id="recover" className="alt-path-plain">
            <RecoveryForm busy={busy} />
          </div>
        </Panel>
      </div>
    </>
  );
}
