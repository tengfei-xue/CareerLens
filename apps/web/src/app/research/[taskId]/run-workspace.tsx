"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, Check, ChevronDown, ChevronRight, LoaderCircle, Pause, X } from "lucide-react";
import Link from "../../../components/research/task-history-link";
import PlanEditor from "../../../components/research/plan-editor";
import PreparationPlanReview from "../../../components/research/preparation-plan-review";
import TaskQuestions from "../../../components/research/task-questions";
import TaskRunActions from "../../../components/research/task-run-actions";
import ModelPublicationRecovery from "../../../components/research/model-recovery";
import { ErrorNotice } from "../../../components/ui/states";
import { BTN_PRIMARY } from "../../../components/ui/saas-surface";
import { cn } from "../../../components/ui/lib/utils";
import { ApiError, fetchResearchPlan, fetchResearchStatus, fetchTaskActivity, isModelPlan, type ModelPlan, type ProfilePlan, type ResearchStatus } from "../../../lib/research-api";
import { ACTIVITY_LABELS, type TaskActivityEvent } from "../../../lib/task-activity";
import { isTerminalStatus, startTaskPolling, taskPollAfterMs } from "../../../lib/task-polling";
import { normalizeTaskId, saveSessionTaskId } from "../../../lib/task-session";
import { recordTask } from "../../../lib/task-ledger";
import { taskPlanState } from "../../../lib/task-workspace";
import { elapsedLabel, milestones, taskExplanation, taskView, timeLabel, type TaskView } from "../../../lib/task-run-view";
import ModelPlanView from "../../../lib/model-plan-view";
import type { PreparationPlanReceipt } from "../../../lib/roles-api";

const FOCUS_RING = "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";

function failureMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return "任务暂不可用，请核对链接或任务 ID。";
    if (error.status === 403) return "请求未通过本地来源保护，请从本地工作台打开。";
    if (error.status >= 500) return "任务服务暂时不可用；本页没有创建或重放任务。";
  }
  return "网络连接暂时不可用；请保留任务 ID 后重试。";
}

const VIEW_META: Record<TaskView, { label: string; badge: string; dot: string }> = {
  plan: { label: "待确认方案", badge: "bg-slate-100 text-slate-700", dot: "bg-slate-400" },
  running: { label: "执行中", badge: "bg-blue-50 text-[#0058db]", dot: "bg-[#0066ff]" },
  paused: { label: "已暂停", badge: "bg-amber-50 text-amber-800", dot: "bg-amber-500" },
  recovery: { label: "等待处理", badge: "bg-amber-50 text-amber-800", dot: "bg-amber-500" },
  failed: { label: "执行中断", badge: "bg-rose-50 text-rose-700", dot: "bg-rose-500" },
  completed: { label: "已完成", badge: "bg-emerald-50 text-emerald-700", dot: "bg-emerald-500" },
};

function StageBar({ view }: { view: TaskView }) {
  const active = view === "plan" ? 0 : view === "completed" ? 2 : 1;
  return <ol className="m-0 flex list-none items-center gap-2 overflow-x-auto border-b border-slate-900/[0.06] px-6 py-3.5 text-[12.5px] sm:gap-4 sm:px-7" aria-label="准备阶段">
    {["确认方案", "生成报告", "报告就绪"].map((label, index) => {
      const done = index < active;
      const current = index === active;
      const ready = view === "completed" && index === 2;
      const failed = view === "failed" && index === 1;
      return <li key={label} className="contents">
        <div className={cn("inline-flex shrink-0 items-center gap-2", ready ? "font-semibold text-emerald-700" : failed ? "font-semibold text-rose-600" : current ? "font-semibold text-slate-900" : done ? "font-medium text-emerald-600" : "text-slate-400")}>
          <span className={cn("flex size-5 items-center justify-center rounded-full text-[11px] font-semibold", ready ? "bg-emerald-600 text-white" : failed ? "border border-rose-200 bg-rose-50 text-rose-600" : done ? "bg-emerald-50 text-emerald-600" : current ? "bg-[#0066ff] text-white" : "bg-slate-100 text-slate-400")}>{done ? <Check className="size-3" /> : failed ? "!" : index + 1}</span>
          <span className="whitespace-nowrap">{label}</span>
        </div>
        {index < 2 ? <span className={cn("h-px min-w-5 flex-1", done ? "bg-emerald-200" : "bg-slate-200")} aria-hidden="true" /> : null}
      </li>;
    })}
  </ol>;
}

function MilestoneIcon({ state }: { state: ReturnType<typeof milestones>[number]["state"] }) {
  const style = state === "done" ? "bg-emerald-50 text-emerald-600" : state === "active" ? "bg-blue-50 text-[#0066ff]" : state === "paused" ? "bg-amber-50 text-amber-600" : state === "failed" ? "bg-rose-50 text-rose-600" : "border border-slate-200 bg-white";
  return <span className={cn("flex size-5 shrink-0 items-center justify-center rounded-full", style)}>{state === "done" ? <Check className="size-3.5" /> : state === "active" ? <LoaderCircle className="size-3.5 animate-spin" /> : state === "paused" ? <Pause className="size-3" /> : state === "failed" ? <X className="size-3.5" /> : null}</span>;
}

export default function RunWorkspace({ taskId }: { taskId: string }) {
  const validId = normalizeTaskId(taskId);
  const [status, setStatus] = useState<ResearchStatus | null>(null);
  const [plan, setPlan] = useState<ProfilePlan | ModelPlan | null>(null);
  const [events, setEvents] = useState<TaskActivityEvent[]>([]);
  const [draft, setDraft] = useState<PreparationPlanReceipt | null>(null);
  const [stale, setStale] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [planOpen, setPlanOpen] = useState(false);
  const [activityOpen, setActivityOpen] = useState(false);
  const [planError, setPlanError] = useState(false);
  const [activityError, setActivityError] = useState(false);
  const [questionsKey, setQuestionsKey] = useState(0);
  const generation = useRef(0);
  const request = useRef<AbortController | null>(null);
  const planKey = useRef<string | null>(null);

  const load = useCallback(async (reset = false) => {
    if (!validId) return;
    const epoch = generation.current + 1;
    generation.current = epoch;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    if (reset) { setLoading(true); setError(null); }
    try {
      const nextStatus = await fetchResearchStatus(validId, controller.signal);
      if (generation.current !== epoch) return;
      setStatus(nextStatus);
      setError(null);
      setLoading(false);

      const nextPlanKey = `${nextStatus.current_run_id ?? ""}:${nextStatus.version}`;
      const shouldReadPlan = reset || planKey.current !== nextPlanKey;
      const [planResult, activityResult] = await Promise.allSettled([
        shouldReadPlan ? fetchResearchPlan(validId, controller.signal) : Promise.resolve(null),
        fetchTaskActivity(validId, undefined, controller.signal),
      ]);
      if (generation.current !== epoch) return;
      if (planResult.status === "fulfilled") {
        const nextPlan = planResult.value;
        if (nextPlan) {
          planKey.current = nextPlanKey;
          setPlan((current) => current !== null && current.digest === nextPlan.digest && current.task_status === nextPlan.task_status && current.run_id === nextPlan.run_id ? current : nextPlan);
        }
        setPlanError(false);
      } else {
        setPlanError(true);
      }
      if (activityResult.status === "fulfilled") {
        setEvents(activityResult.value.items);
        setActivityError(false);
      } else {
        setActivityError(true);
      }
    } catch (cause) {
      if (generation.current === epoch && !controller.signal.aborted) setError(failureMessage(cause));
    } finally {
      if (generation.current === epoch) {
        setLoading(false);
        if (request.current === controller) request.current = null;
      }
    }
  }, [validId]);

  useEffect(() => {
    if (!validId) { setLoading(false); setError("链接里的任务编号不完整。请从准备记录重新打开这项任务。"); return; }
    saveSessionTaskId(validId);
    recordTask({ taskId: validId, kind: "task", goal: null });
    void load(true);
    return () => {
      generation.current += 1;
      request.current?.abort();
      request.current = null;
    };
  }, [load, validId]);

  useEffect(() => {
    if (!status || isTerminalStatus(status) || !validId) return;
    const delayMs = taskPollAfterMs(status);
    if (delayMs === null) return;
    return startTaskPolling({
      delayMs,
      load: () => load(),
      isHidden: () => document.hidden,
    });
  }, [load, status?.is_terminal, status?.poll_after_ms, status?.status, validId]);

  const onDraftLoaded = useCallback((value: PreparationPlanReceipt | null, backgroundStale: boolean) => {
    setDraft(value); setStale(backgroundStale);
  }, []);
  const onChanged = useCallback(() => { void load(true); }, [load]);
  const onAnswersSaved = useCallback(() => { setQuestionsKey((value) => value + 1); void load(); }, [load]);

  if (!validId) return <ErrorNotice title="这个任务链接打不开">{error}</ErrorNotice>;

  const view = taskView(status, plan);
  const meta = VIEW_META[view];
  const explanation = taskExplanation(status);
  const preparation = plan?.snapshot.preparation;
  const title = plan?.snapshot.request.job.title || status?.goal || "准备任务";
  const company = draft?.snapshot.role.company;
  const actions = status?.available_actions;
  const reportAvailable = actions ? actions.includes("view_report") : status?.status === "succeeded" || status?.status === "partial";
  const recoveryVisible = actions ? actions.includes("open_recovery") : Boolean(status && ["failed", "reconciling", "retry_wait"].includes(status.status));
  const resumeAvailable = Boolean(status && plan && plan.task_id === status.id && plan.run_id === status.current_run_id && taskPlanState(validId, plan, null) === "confirmed");
  const currentEvent = events.find((event) => event.run_id === status?.current_run_id && ["paused", "failed", "cancelled", "succeeded", "partial"].includes(event.event_type));
  const elapsed = elapsedLabel(events, status?.current_run_id ?? null);
  const footerTime = currentEvent ? `${view === "completed" ? "完成于" : view === "paused" ? "暂停于" : view === "failed" ? "中断于" : "更新于"} ${timeLabel(currentEvent.created_at)}` : null;

  return <div className="flex w-full min-w-0 flex-1 flex-col">
    <Link href="/research/history" className={cn("mb-6 inline-flex min-h-7 w-fit items-center text-[13px] text-slate-500 no-underline hover:text-slate-900", FOCUS_RING)}>← 返回准备记录</Link>
    <header className="mb-5">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="m-0 text-[23px] font-semibold leading-tight tracking-[-0.025em] text-slate-900 [overflow-wrap:anywhere]">{title}</h1>
        <span className={cn("inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11.5px] font-medium", meta.badge)}><span className={cn("size-1.5 rounded-full", meta.dot)} />{meta.label}</span>
      </div>
      <p className="m-0 mt-2 text-[13.5px] leading-relaxed text-slate-500">{[company, plan ? `依据：${plan.snapshot.request.profile.length} 段背景、${plan.snapshot.request.source_urls.filter(Boolean).length} 份资料` : null].filter(Boolean).join(" · ") || "正在核对本次准备依据"}</p>
    </header>

    {error ? <div className="mb-4"><ErrorNotice title={status ? "状态暂未更新" : "任务暂时打不开"} actions={<button type="button" className={cn("rounded px-2 py-1 text-[#0066ff]", FOCUS_RING)} onClick={() => void load(true)}>重新读取</button>}>{error}</ErrorNotice></div> : null}

    <section className="overflow-hidden rounded-[16px] bg-white shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.06)]" aria-busy={loading && !status}>
      <StageBar view={view} />
      {view === "plan" && preparation ? <>
        {stale ? <div className="mx-6 mt-6 rounded-xl border border-amber-200/80 bg-amber-50/90 px-4 py-2.5 text-[12.5px] text-amber-900 sm:mx-7">你的个人背景或目标岗位在方案生成后有更新，确认前请通过「修改设置」按最新内容重新生成方案。</div> : null}
        <div className="p-6 pb-0 sm:p-7 sm:pb-0"><PreparationPlanReview key={`${plan!.task_id}:${plan!.digest}`} initialPlan={plan!} embedded onTrack={onChanged} onAnswersSaved={onAnswersSaved} onDraftLoaded={onDraftLoaded} /></div>
      </> : view === "plan" && plan && isModelPlan(plan) ? <div className="p-6 sm:p-7"><ModelPlanView plan={plan} /></div>
      : view === "plan" && plan ? <div className="p-6 sm:p-7"><PlanEditor reviewOnly initialTaskId={validId} onTrack={onChanged} /></div>
      : status ? <>
        <div className="space-y-5 p-6 sm:p-7">
          <div className="space-y-1.5"><h2 className="m-0 text-[17px] font-semibold text-slate-900">{explanation.title}</h2><p className="m-0 text-[13.5px] leading-relaxed text-slate-500">{explanation.detail}</p></div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100" role="progressbar" aria-label={explanation.title} aria-valuetext={meta.label}><div className={cn("h-full rounded-full", view === "completed" ? "w-full bg-emerald-500" : view === "running" ? "w-2/5 animate-pulse bg-[#0066ff]" : view === "failed" ? "w-1/3 bg-rose-400" : "w-1/3 bg-amber-400")} /></div>
          <ol className="m-0 list-none divide-y divide-slate-900/[0.06] overflow-hidden rounded-xl border border-slate-900/[0.07] p-0">{milestones(view).map((item) => <li key={item.title} className="flex items-center gap-3 bg-white px-4 py-3.5"><MilestoneIcon state={item.state} /><div className="min-w-0"><div className={cn("text-[13.5px] font-medium", item.state === "todo" ? "text-slate-400" : "text-slate-900")}>{item.title}</div><div className="mt-0.5 text-[12px] text-slate-500">{item.detail}</div></div></li>)}</ol>

          {status.status === "waiting_user" && !preparation ? <TaskQuestions key={`${validId}:${status.current_run_id}:${questionsKey}`} taskId={validId} runId={status.current_run_id} onContinued={onAnswersSaved} onLoaded={() => {}} /> : null}
          <div className="flex flex-wrap items-center gap-5 pt-0.5 text-[12.5px] text-slate-500">
            <button type="button" aria-expanded={planOpen} onClick={() => setPlanOpen((value) => !value)} className={cn("inline-flex cursor-pointer items-center gap-1 rounded border-0 bg-transparent p-0 hover:text-slate-900", FOCUS_RING)}>{planOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}查看原方案</button>
            <button type="button" aria-expanded={activityOpen} onClick={() => setActivityOpen((value) => !value)} className={cn("inline-flex cursor-pointer items-center gap-1 rounded border-0 bg-transparent p-0 hover:text-slate-900", FOCUS_RING)}>{activityOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}查看详细动态</button>
          </div>
          {planOpen && !plan && planError ? <p className="m-0 text-[12px] text-rose-600" role="status">方案暂时无法读取，任务状态仍会继续更新。</p> : null}
          {planOpen && plan ? <div className="rounded-xl border border-slate-900/[0.06] bg-[#fafbfc] p-3.5 text-[12.5px] leading-[1.65] text-slate-600">
            {preparation && draft ? <ul className="m-0 grid list-disc gap-2 pl-5">{draft.snapshot.deliverables.map((item) => <li key={item}>{item === "gap_report" ? "核心岗位要求逐项对照" : item === "skill_recommendations" ? "学习重点与资料建议" : "可加入每日安排的练习清单"}</li>)}</ul> : null}
            {draft?.snapshot.followup_answers?.length ? <div className={preparation ? "mt-3 border-t border-slate-900/[0.06] pt-3" : ""}><strong className="font-medium text-slate-800">已提交的补充说明</strong><ol className="m-0 mt-2 grid gap-2 pl-5">{draft.snapshot.followup_answers.map((answer) => <li key={answer.line}>{answer.answer}</li>)}</ol></div> : null}
            <details className="mt-3"><summary className="cursor-pointer text-slate-500">查看研究问题</summary><ul className="mb-0 mt-2 grid list-disc gap-1.5 pl-5">{plan.snapshot.plan.content.research_questions.map((question) => <li key={question}>{question}</li>)}</ul></details>
          </div> : null}
          {activityOpen ? <div className="rounded-xl border border-slate-900/[0.06] bg-[#fafbfc] p-3.5">{activityError ? <p className="m-0 text-[12px] text-rose-600" role="status">执行动态暂时无法读取，任务状态仍会继续更新。</p> : events.length ? <ol className="m-0 grid list-none gap-1.5 p-0 text-[12px] tabular-nums text-slate-500">{[...events].reverse().map((event) => <li key={event.seq}>{timeLabel(event.created_at)} · {ACTIVITY_LABELS[event.event_type]}</li>)}</ol> : <p className="m-0 text-[12px] text-slate-500">暂无执行动态。</p>}</div> : null}
          {recoveryVisible ? <div className="border-t border-slate-900/[0.06] pt-1 text-[12.5px] leading-[1.65] text-slate-600 [&_h3]:text-[13.5px] [&_section]:mb-0"><ModelPublicationRecovery taskId={status.id} version={status.version} runId={status.current_run_id} unavailable={false} onRefresh={onChanged} /></div> : null}
        </div>
        <div className="flex flex-col justify-between gap-3 border-t border-slate-900/[0.06] bg-[#fafbfc] px-6 py-4 sm:flex-row sm:items-center sm:px-7">
          <span className="text-[12px] tabular-nums text-slate-400">{[footerTime, elapsed ? `共用时 ${elapsed}` : view === "running" ? "状态自动更新" : null].filter(Boolean).join(" · ")}</span>
          <div className="flex flex-wrap items-center justify-end gap-2.5">
            {view === "failed" ? <Link href="/research/new" className={cn("inline-flex h-9 items-center rounded-lg border border-slate-900/10 bg-white px-4 text-[13px] font-medium text-slate-700 no-underline hover:bg-slate-50", FOCUS_RING)}>重新发起</Link> : null}
            <TaskRunActions status={status} resumeAvailable={resumeAvailable} onRefresh={onChanged} />
            {reportAvailable ? <Link href={`/research/${validId}/report`} className={cn(BTN_PRIMARY, "h-10 px-6 text-[13px] font-medium no-underline", FOCUS_RING)}>查看面试报告<ArrowRight className="size-3.5" /></Link> : null}
          </div>
        </div>
      </> : <div className="p-7 text-[13px] text-slate-500" role="status">{loading ? "正在读取方案与执行状态…" : "暂时无法读取任务。"}</div>}
    </section>
  </div>;
}
