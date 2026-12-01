"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, fetchTaskInteraction, saveTaskAnswerDraft, submitTaskAnswers } from "../../lib/research-api";
import { answerCommand, answerLabels, type TaskAnswer, type TaskInteraction, type SubmitAnswers } from "../../lib/task-interaction";
import { Button } from "../ui/shadcn";

/* Same reading surface as the task page: the section is the page, not a boxed card. */
const SECTION = "min-w-0";
const INTRO = "flex items-start justify-between gap-4 max-md:flex-col";
const LIST = "mt-4 list-none p-0 [&_li]:border-t [&_li]:border-line-quiet [&_li]:py-5";
const FOOTER = "border-t border-line pt-5 grid gap-3 [&_.page-actions]:items-stretch";

export default function TaskQuestions({ taskId, runId, onContinued, onLoaded, review = false }: {
  taskId: string; runId: string | null; onContinued: () => void; onLoaded: (value: TaskInteraction) => void; review?: boolean;
}) {
  const [view, setView] = useState<TaskInteraction | null>(null);
  const [answers, setAnswers] = useState<TaskAnswer[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [dirty, setDirty] = useState(false);
  const [attempt, setAttempt] = useState<SubmitAnswers | null>(null);
  const lock = useRef(false);
  const active = useRef(true);
  const load = useCallback(async () => {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError("");
    try {
      const data = await fetchTaskInteraction(taskId);
      if (!active.current) return;
      if (data.run_id !== runId) throw new Error("Run changed");
      setView(data); setAnswers(data.interaction?.answers ?? []); setDirty(false);
      onLoaded(data);
      if (data.interaction?.submitted_at) { setAttempt(null); setNotice(review ? "回答已保存，请审阅新版方案。" : "回答已提交，任务已安排继续执行。"); onContinued(); }
    } catch { if (active.current) setError("暂时无法读取补充问题。请重新查询，已有回答不会自动提交。"); }
    finally { lock.current = false; if (active.current) setBusy(false); }
  }, [taskId, runId, onContinued, onLoaded, review]);
  useEffect(() => { active.current = true; void load(); return () => { active.current = false; }; }, [load]);
  useEffect(() => {
    const protect = (event: BeforeUnloadEvent) => { if (dirty || attempt) { event.preventDefault(); event.returnValue = ""; } };
    window.addEventListener("beforeunload", protect);
    return () => window.removeEventListener("beforeunload", protect);
  }, [dirty, attempt]);
  const interaction = view?.interaction;
  const pending = interaction && !interaction.submitted_at;
  const incomplete = interaction?.questions.some(q => {
    const a = answers.find(a => a.question_id === q.id);
    return !a || (a.status === "has_experience" && !a.detail.trim());
  }) ?? true;
  const invalidDraft = answers.some(a => a.status === "has_experience" && !a.detail.trim());
  function change(id: string, values: Partial<TaskAnswer>) {
    setAnswers(previous => {
      const old = previous.find(a => a.question_id === id);
      const next = { question_id: id, status: old?.status ?? "unsure", detail: old?.detail ?? "", ...values };
      if (next.status === "skipped") next.detail = "";
      return [...previous.filter(a => a.question_id !== id), next];
    });
    setDirty(true); setNotice(""); setError("");
  }
  async function save(submit: boolean) {
    if (!view || lock.current) return;
    lock.current = true; setBusy(true); setError(""); setNotice("");
    try {
      if (submit) {
        const command = attempt ?? { ...answerCommand(view, answers), request_id: crypto.randomUUID() };
        setAttempt(command);
        const receipt = await submitTaskAnswers(taskId, command);
        if (!active.current) return;
        setAttempt(null); setDirty(false);
        setView({ ...view, interaction: view.interaction ? {
          ...view.interaction, submitted_at: new Date().toISOString(),
          ...(view.interaction.batch_no === undefined ? {} : { completed_batches: view.interaction.batch_no }),
        } : null });
        if (receipt.continuation === "answer_questions") {
          setNotice(`第 ${receipt.next_batch_no - 1} 批已提交，正在读取第 ${receipt.next_batch_no} 批问题。`);
          try {
            const next = await fetchTaskInteraction(taskId);
            if (next.run_id !== runId || next.interaction?.batch_no !== receipt.next_batch_no) {
              throw new Error("Next batch changed");
            }
            if (!active.current) return;
            setView(next); setAnswers(next.interaction?.answers ?? []); onLoaded(next);
            setNotice(`第 ${receipt.next_batch_no - 1} 批已提交。请继续补充第 ${receipt.next_batch_no} 批经历细节。`);
          } catch {
            if (active.current) setError("本批回答已提交，但下一批问题暂时无法读取。请使用“重新查询补充状态”，不要重复填写本批。");
          }
        } else {
          setNotice(receipt.continuation === "review_plan"
            ? "全部补充回答已保存，请审阅新版方案。"
            : "回答已提交，任务已安排继续执行。");
        }
        onContinued();
      } else {
        const saved = await saveTaskAnswerDraft(taskId, answerCommand(view, answers));
        if (!active.current) return;
        setView(saved); setAnswers(saved.interaction?.answers ?? []); setDirty(false); setNotice("草稿已保存，可稍后回到这项任务继续填写。");
      }
    } catch (reason) {
      if (!active.current) return;
      if (reason instanceof ApiError && [409, 422, 404].includes(reason.status)) {
        setAttempt(null);
        setError(reason.status === 409 ? "任务或回答已发生变化。请先重新查询；当前填写内容仍保留在页面。" : "回答未被接受，请检查内容或重新查询任务。");
      } else setError(submit ? "尚未确认提交结果。可使用原请求核对，或重新查询服务端状态；请勿重复创建任务。" : "尚未确认草稿保存结果。当前填写内容仍保留，请重新查询后核对。");
    } finally { lock.current = false; if (active.current) setBusy(false); }
  }
  const batchProgress = interaction?.batch_no === undefined ? null :
    `第 ${interaction.batch_no} / ${interaction.max_batches} 批 · 已完成 ${interaction.completed_batches} 批`;
  const followUp = interaction?.batch_no !== undefined && interaction.batch_no > 1;
  const submitLabel = batchProgress
    ? interaction?.batch_no === interaction?.max_batches
      ? review ? "提交本批并审阅方案" : "提交回答，继续执行"
      : "提交本批并继续"
    : review ? "提交回答并审阅方案" : "提交回答，继续执行";
  return <section className={SECTION} aria-labelledby="questions-heading" aria-busy={busy}>
    <div className={`questions-intro ${INTRO}`}>
      <div><span className="page-eyebrow">需要你补充</span><h2 id="questions-heading" className="text-18!">{followUp ? "再补充一点经历细节" : "补充一点实际经历，让准备更贴合你"}</h2>
        <p>{followUp ? "系统只追问上一批中你确认有相关经历的项目，最多继续两批。" : "以下岗位要求在个人背景中尚未提到。请选择实际情况，没有相关经历或暂时跳过都可以。"}</p></div>
      {interaction ? <span className="questions-count pt-1! text-ink-muted!">{batchProgress ?? `${answers.filter(a => a.status !== "has_experience" || a.detail.trim()).length} / ${interaction.questions.length} 项已填写`}</span> : null}
    </div>
    {error ? <p className="notice notice-error" role="alert">{error}</p> : null}
    {notice ? <p className="notice" role="status">{notice}</p> : null}
    {!view && busy ? <p className="panel-empty">正在读取本次需要补充的问题…</p> : null}
    {view && !interaction ? <p className="panel-empty">当前没有可填写的补充问题。可重新查询任务状态，或查看任务方案。</p> : null}
    {pending ? <form onSubmit={event => { event.preventDefault(); if (!incomplete) void save(true); }}>
      <ol className={`question-list ${LIST}`}>{interaction.questions.map((q, index) => {
        const answer = answers.find(a => a.question_id === q.id);
        return <li key={q.id}><fieldset disabled={busy || Boolean(attempt)}>
          <legend className="text-14!"><span className="question-number">{String(index + 1).padStart(2, "0")}</span>{q.requirement}</legend>
          <p className="question-prompt">{q.prompt}</p>
          <div className="answer-options gap-x-5">{Object.entries(answerLabels).map(([value, label]) => <label key={value}>
            <input type="radio" name={`answer-${q.id}`} value={value} checked={answer?.status === value}
              onChange={() => change(q.id, { status: value as TaskAnswer["status"] })} />{label}
          </label>)}</div>
          {answer && answer.status !== "skipped" ? <label className="answer-detail">
            {answer.status === "has_experience" ? "你实际做过什么？" : "补充说明（可选）"}
            <textarea rows={4} maxLength={4000} value={answer.detail} required={answer.status === "has_experience"}
              placeholder="可以描述项目背景、你负责的部分和实际结果，无需组织成完整面试回答。"
              onChange={event => change(q.id, { detail: event.target.value })} />
            <span className="tiny muted">{answer.detail.length} / 4000</span>
          </label> : null}
        </fieldset></li>;
      })}</ol>
      <div className={`question-footer ${FOOTER}`}><p>补充只用于当前任务；保存到个人背景前会另行确认。 <Link className="link-action" href="/profile" target="_blank" rel="noreferrer" aria-label="编辑个人背景（在新标签页打开）">编辑个人背景</Link>{review ? " 审阅并确认新版方案后，回答才会发给方案中列出的模型服务。" : ""}{dirty ? " 当前有未保存的修改。" : ""}</p>
        <div className="page-actions">
          <Button variant="secondary" type="button" disabled={busy || invalidDraft || Boolean(attempt)} onClick={() => void save(false)}>保存草稿</Button>
          <Button type="submit" disabled={busy || incomplete}>{busy ? "正在处理…" : attempt ? "使用原请求核对提交结果" : submitLabel}</Button>
        </div>
        {invalidDraft ? <p className="tiny muted">选择“有相关经历”后，请先写下实际经历再保存。</p> : null}
      </div>
    </form> : null}
    <button type="button" className="link-action questions-refresh" disabled={busy} onClick={() => {
      if (!dirty || window.confirm("重新查询会替换当前未保存的回答，是否继续？")) void load();
    }}>重新查询补充状态</button>
  </section>;
}
