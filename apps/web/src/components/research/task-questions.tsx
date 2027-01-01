"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, fetchTaskInteraction, saveTaskAnswerDraft, submitTaskAnswers } from "../../lib/research-api";
import { answerCommand, answerLabels, type TaskAnswer, type TaskInteraction, type SubmitAnswers } from "../../lib/task-interaction";
import { answerGap, answerGapMessage } from "../../lib/answer-gap";
import { useConfirm } from "../ui/use-confirm";
import { Button, Textarea } from "../ui/shadcn";

/* Same reading surface as the task page: the section is the page, not a boxed card. */
const SECTION = "flex min-w-0 flex-1 flex-col gap-4";
/* 标题与按钮并排时，主栏一窄按钮就把标题挤成竖排；改为按容器宽度决定是否并排。 */
const INTRO = "@container grid min-w-0 grid-cols-1 items-start gap-x-8 gap-y-3 @min-[44rem]:grid-cols-[minmax(0,1fr)_auto] [&>p]:m-0 [&>p]:text-14 [&>p]:leading-[1.7] [&>p]:text-ink-secondary";
const LIST = "m-0 flex min-w-0 flex-1 flex-col list-none p-0 [&>li]:border-t [&>li]:border-line-quiet [&>li]:py-5 [&>li]:first:border-t-0 [&>li]:first:pt-1";
const FOOTER = "grid min-w-0 gap-2";
/* 每个选项都是一个看得见的控件：白底、描边、圆角，选中时整块变色并加粗。
   此前它们是 13px 的原生单选圈配纯文字，和正文没有任何区别，用户看不出可以点。 */
const CHOICES = "mt-4 mb-0 grid grid-cols-4 gap-2 max-w-[760px] max-md:grid-cols-2";
const CHOICE = "flex min-h-(--control-h-lg) cursor-pointer items-center justify-center rounded-control border border-line-strong bg-paper px-3 py-2 text-center text-14 text-ink-secondary transition-colors duration-(--motion-fast) hover:border-action hover:text-ink has-checked:border-action has-checked:bg-action-tint has-checked:font-(--weight-control) has-checked:text-action-text has-[:focus-visible]:ring-[3px] has-[:focus-visible]:ring-(--focus-ring-color)/25 has-disabled:cursor-not-allowed has-disabled:opacity-60";
const CHOICE_INPUT = "sr-only";
/* 填写框必须是看得见的输入框：此前是裸 textarea，没有边框也没有底色。 */
const DETAIL = "mt-4 grid max-w-[800px] gap-2 text-14 font-medium text-ink";

/* 去掉服务端追问里与题目标题重复的前缀；同批措辞一致时只保留第一题的说明。 */
function promptLine(question: { requirement: string; prompt: string }): string {
  const prefix = `关于「${question.requirement}」，`;
  return question.prompt.startsWith(prefix) ? question.prompt.slice(prefix.length) : question.prompt;
}

export default function TaskQuestions({ taskId, runId, onContinued, onLoaded, review = false }: {
  taskId: string; runId: string | null; onContinued: () => void; onLoaded?: (value: TaskInteraction) => void; review?: boolean;
}) {
  const [view, setView] = useState<TaskInteraction | null>(null);
  const [answers, setAnswers] = useState<TaskAnswer[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [dirty, setDirty] = useState(false);
  const [attempt, setAttempt] = useState<SubmitAnswers | null>(null);
  const { confirm, dialog: confirmDialog } = useConfirm();
  const [showErrors, setShowErrors] = useState(false);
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
      onLoaded?.(data);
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
  const gap = interaction ? answerGap(interaction.questions, answers) : null;
  const invalidDraft = answers.some(a => a.status === "has_experience" && !a.detail.trim());
  const missingDetail = (id: string) => {
    const a = answers.find(a => a.question_id === id);
    return a?.status === "has_experience" && !a.detail.trim();
  };
  /* 提交被拦下时，未作答的题目要自己在页面上标出来，不能只靠顶部一句提示。 */
  const unanswered = (id: string) => showErrors && !answers.some(a => a.question_id === id);
  function requestSubmit() {
    if (gap === null || gap.kind !== "none") {
      setShowErrors(true);
      setError(gap === null ? "补充问题还没有读取完成，请稍候再提交。" : answerGapMessage(gap));
      if (gap !== null) {
        const detail = document.getElementById(`answer-detail-${gap.question.id}`);
        if (detail) detail.focus();
        else document.querySelector<HTMLInputElement>(`input[name="answer-${gap.question.id}"]`)?.focus();
      }
      return;
    }
    void save(true);
  }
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
            setView(next); setAnswers(next.interaction?.answers ?? []); onLoaded?.(next);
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
    <div className={INTRO}>
      <div className="min-w-0"><h2 id="questions-heading" className="m-0 mb-2 text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em] text-ink">{followUp ? "再补充一点经历细节" : "补充你的实际经历"}</h2>
        <p>{followUp ? "会继续追问你上一批里确认做过的相关项目，最多再问两轮。" : "以下岗位要求在个人背景中尚未提到。请选择实际情况，没有相关经历或暂时跳过都可以。"}</p>
        {interaction ? <span className="mt-2 block text-13 text-ink-muted tabular-nums">{batchProgress ?? `${answers.filter(a => a.status !== "has_experience" || a.detail.trim()).length} / ${interaction.questions.length} 项已填写`}</span> : null}</div>
      {pending ? <div className="flex shrink-0 flex-wrap items-center gap-2 @min-[44rem]:justify-end">
        <Button variant="secondary" type="button" disabled={busy || invalidDraft || Boolean(attempt)} onClick={() => void save(false)}>保存草稿</Button>
        <Button type="submit" form="task-questions-form" disabled={busy}>{busy ? "正在处理…" : attempt ? "使用原请求核对提交结果" : submitLabel}</Button>
      </div> : null}
    </div>
    {error ? <p className="m-0 rounded-control bg-danger-tint px-4 py-3 text-13 leading-normal text-(--color-notice-danger-ink)" role="alert">{error}</p> : null}
    {notice ? <p className="m-0 rounded-control bg-surface-row px-4 py-3 text-13 leading-normal text-ink-secondary" role="status">{notice}</p> : null}
    {!view && busy ? <p className="m-0 py-5 text-13 text-ink-secondary">正在读取本次需要补充的问题…</p> : null}
    {view && !interaction ? <p className="m-0 py-5 text-13 text-ink-secondary">当前没有可填写的补充问题。可重新查询任务状态，或查看方案。</p> : null}
    {pending ? <form id="task-questions-form" noValidate className="flex min-w-0 flex-1 flex-col" onSubmit={event => { event.preventDefault(); requestSubmit(); }}>
      <ol className={LIST}>{interaction.questions.map((q, index) => {
        const answer = answers.find(a => a.question_id === q.id);
        return <li key={q.id}><fieldset className="m-0 min-w-0 border-0 p-0" disabled={busy || Boolean(attempt)}>
          <legend className="text-14 font-semibold leading-[1.6] [overflow-wrap:anywhere]"><span className="mr-3 text-13 text-ink-muted tabular-nums">{String(index + 1).padStart(2, "0")}</span>{q.requirement}</legend>
          {unanswered(q.id) ? <p className="m-0 mt-2 text-12 text-(--color-notice-danger-ink)">这一题还没有选择。</p> : null}
          {/* 同批问题的追问措辞完全相同，逐题重复只会让页面变成四段一样的话；
              统一写在每批开头一次，题目本身保持干净。 */}
          {index === 0 ? <p className="my-3 max-w-[76ch] text-14 leading-[1.7] text-ink-secondary [overflow-wrap:anywhere]">{promptLine(q)}</p> : null}
          <div className={CHOICES} role="radiogroup" aria-label={`${q.requirement} 的实际情况`}>{Object.entries(answerLabels).map(([value, label]) => <label key={value} className={CHOICE}>
            <input className={CHOICE_INPUT} type="radio" name={`answer-${q.id}`} value={value} checked={answer?.status === value}
              onChange={() => change(q.id, { status: value as TaskAnswer["status"] })} /><span>{label}</span>
          </label>)}</div>
          {answer && answer.status !== "skipped" ? <div className={DETAIL}>
            <label className="text-14 font-(--weight-control) text-ink" htmlFor={`answer-detail-${q.id}`}>{answer.status === "has_experience" ? "你实际做过什么？" : "补充说明（可选）"}</label>
            <Textarea id={`answer-detail-${q.id}`} rows={4} maxLength={4000} value={answer.detail}
              aria-invalid={showErrors && missingDetail(q.id)} aria-describedby={`answer-hint-${q.id}`}
              placeholder="可以描述项目背景、你负责的部分和实际结果，无需组织成完整面试回答。"
              onChange={event => change(q.id, { detail: event.target.value })} />
            <span className="flex items-baseline justify-between gap-3 text-12">
              <span id={`answer-hint-${q.id}`} className={showErrors && missingDetail(q.id) ? "text-(--color-notice-danger-ink)" : "text-ink-muted"}>
                {showErrors && missingDetail(q.id) ? "请写下实际经历，或改选其他选项。" : answer.status === "has_experience" ? "建议写清你负责的部分和实际结果。" : ""}
              </span>
              <span className="text-ink-muted tabular-nums">{answer.detail.length} / 4000</span>
            </span>
          </div> : null}
        </fieldset></li>;
      })}</ol>
      <div className={FOOTER}><p className="m-0 text-13 leading-[1.6] text-ink-secondary">补充只用于当前任务；保存到个人背景前会另行确认。 <Link className="border-0 bg-none px-0 py-1 min-h-0 text-action-text text-12 font-semibold hover:text-action-hover hover:underline hover:underline-offset-3" href="/profile" target="_blank" rel="noreferrer" aria-label="编辑个人背景（在新标签页打开）">编辑个人背景</Link>{review ? " 审阅并确认新版方案后，回答才会发给方案中列出的模型服务。" : ""}{dirty ? " 当前有未保存的修改。" : ""}</p>
        {invalidDraft ? <p className="m-0 text-12 text-ink-muted">选择“有相关经历”的题目需要写下实际经历；也可以直接改为“暂无相关经历”或“暂时跳过”。</p> : null}
      </div>
    </form> : null}
    <button type="button" className="mt-4 min-h-(--touch-min) self-start border-0 bg-none px-0 py-1 text-left text-action-text text-12 font-semibold hover:text-action-hover hover:underline hover:underline-offset-3" disabled={busy} onClick={() => {
      void (async () => {
        if (dirty && !(await confirm({
          title: "重新读取补充问题？",
          description: "当前未保存的回答会被服务端内容替换。",
          confirmLabel: "放弃回答并重新读取",
        }))) return;
        void load();
      })();
    }}>重新读取问题</button>
    {confirmDialog}
  </section>;
}
