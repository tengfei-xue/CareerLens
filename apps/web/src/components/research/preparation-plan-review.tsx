"use client";

import { useEffect, useRef, useState } from "react";
import Link from "./task-history-link";
import TaskQuestions from "./task-questions";
import { usePendingPlanNav } from "../shell/pending-plan-nav";
import { ConfirmDialog } from "../ui/overlays";
import { BTN_GHOST, BTN_PRIMARY } from "../ui/saas-surface";
import { cn } from "../ui/lib/utils";
import { answerLabels, type TaskInteraction } from "../../lib/task-interaction";
import {
  assertPreparationDraft, clearSetupDraft, confirmationStillUnknown, PREPARATION_OUTPUTS,
  saveSetupDraft, type ConfirmationAttempt, type PreparationExecutionPlan,
} from "../../lib/preparation-setup";
import {
  ApiError, decideModelPlan, decideProfilePlan, fetchModelPlan, fetchProfilePlan, rebindModelPlan,
} from "../../lib/research-api";
import { confirmationRejected, preparationPlanErrorMessage } from "../../lib/preparation-plan-error";
import {
  fetchPreparationPlan, fetchRolePreparationContext, preparationMemoryReferences,
  type PreparationPlanReceipt, type RolePreparationContext,
} from "../../lib/roles-api";
import { formatMicroCny, providerLabel } from "../../lib/model-providers";
import { backgroundIsStale } from "../../lib/task-run-view";

const FOCUS_RING = "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";
const REBINDABLE_CODES = new Set(["PLAN_AUTHORIZATION_DENIED", "MODEL_QUOTA_EXCEEDED", "MODEL_CONSENT_INVALID"]);

export default function PreparationPlanReview({
  initialPlan, onTrack, onAnswersSaved, onDraftLoaded, embedded = false,
}: {
  initialPlan: PreparationExecutionPlan;
  onTrack: (id: string) => void;
  onAnswersSaved: () => void;
  onDraftLoaded?: (draft: PreparationPlanReceipt | null, stale: boolean) => void;
  embedded?: boolean;
}) {
  const [plan, setPlan] = useState(initialPlan);
  const [draft, setDraft] = useState<PreparationPlanReceipt | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [consent, setConsent] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [unknown, setUnknown] = useState(false);
  const [rebindable, setRebindable] = useState(false);
  const [disclosure, setDisclosure] = useState(false);
  const [abandoning, setAbandoning] = useState(false);
  const [interaction, setInteraction] = useState<TaskInteraction | null>(null);
  const busyRef = useRef(false);
  const alive = useRef(true);
  const readEpoch = useRef(0);
  const uncertainAttempt = useRef<ConfirmationAttempt | null>(null);
  const dialog = useRef<HTMLDialogElement | null>(null);
  const binding = plan.snapshot.preparation!;
  const modelConsent = plan.snapshot.schema_version === "profile-plan-v2" ? plan.snapshot.plan.model_consent : null;
  const answerRound = plan.snapshot.schema_version === "profile-plan-v2" ? plan.snapshot.answer_round : undefined;
  const answerBatches = plan.snapshot.schema_version === "profile-plan-v2" ? plan.snapshot.answer_batches : undefined;
  const pending = plan.snapshot.plan.status === "pending_confirmation";
  usePendingPlanNav(plan.task_id, pending);
  const destination = "byok_target" in plan ? plan.byok_target : null;
  const destinationChanged = pending && modelConsent?.processing.provider === "custom" && !destination;
  const providerName = modelConsent ? providerLabel(destination?.provider ?? modelConsent.processing.provider) : "";
  const modelName = destination?.model ?? modelConsent?.processing.model;
  const adapterVersion = modelConsent?.processing.adapter_version;
  const checkQuestions = pending && ((adapterVersion === "deepseek-strict-preparation-report-v4" && !answerRound) ||
    (adapterVersion === "deepseek-strict-preparation-report-v5" && !answerBatches));
  const needsQuestions = checkQuestions && interaction?.available !== false;
  const experienceFollowupCount = draft?.snapshot.followup_answers?.length ?? 0;
  const supplementalAnswerCount = answerRound?.answers.length ??
    answerBatches?.reduce((total, batch) => total + batch.answers.length, 0) ?? 0;
  const consentKey = `${plan.snapshot.plan.revision}:${plan.digest}`;
  const editHref = `/research/new?roleId=${encodeURIComponent(binding.role_id)}&draftId=${encodeURIComponent(binding.draft_id)}`;
  const selectedNames = binding.deliverables.map((id) => PREPARATION_OUTPUTS.find((item) => item.id === id)!.title);
  const memory = draft?.snapshot.memory_selection ?? [];
  const hideBackground = draft?.snapshot.privacy?.use_personal_background === false;
  const background = plan.snapshot.request.profile.slice(0, plan.snapshot.request.profile.length - memory.length);
  const backgroundTotal = (binding.background_fragments_total ?? plan.snapshot.request.profile.length) - memory.length;

  async function loadContext(saved: PreparationPlanReceipt): Promise<RolePreparationContext | null> {
    try { return await fetchRolePreparationContext(saved.snapshot.role.id); }
    catch { return null; }
  }

  useEffect(() => {
    alive.current = true;
    const epoch = ++readEpoch.current;
    void fetchPreparationPlan(initialPlan.snapshot.preparation!.draft_id).then(async (value) => {
      assertPreparationDraft(initialPlan, value);
      const context = await loadContext(value);
      if (alive.current && readEpoch.current === epoch) {
        setDraft(value);
        onDraftLoaded?.(value, backgroundIsStale(value, context));
        if (initialPlan.snapshot.plan.status === "pending_confirmation") saveSetupDraft({
          roleId: value.snapshot.role.id, selected: value.snapshot.deliverables, duration: value.snapshot.time_budget_seconds,
          identity: null, draftId: value.id, memoryReferences: preparationMemoryReferences(value.snapshot.memory_selection),
        });
      }
    }).catch(() => {
      if (alive.current && readEpoch.current === epoch) {
        onDraftLoaded?.(null, false);
        setError("未能核对原始准备设置，请重新读取后再确认。");
      }
    }).finally(() => { if (alive.current && readEpoch.current === epoch) setLoading(false); });
    return () => { alive.current = false; readEpoch.current++; onDraftLoaded?.(null, false); };
  }, [initialPlan, onDraftLoaded]);

  useEffect(() => {
    const node = dialog.current;
    if (disclosure && node && !node.open) node.showModal();
    if (!disclosure && node?.open) node.close();
  }, [disclosure]);

  async function readCurrent(trackConfirmed = false) {
    const epoch = ++readEpoch.current;
    const current = await (modelConsent ? fetchModelPlan(plan.task_id) : fetchProfilePlan(plan.task_id));
    if (current.task_id !== plan.task_id || !current.snapshot.preparation) throw new Error("方案身份不一致");
    const saved = await fetchPreparationPlan(current.snapshot.preparation.draft_id);
    assertPreparationDraft(current, saved);
    const context = await loadContext(saved);
    if (!alive.current || readEpoch.current !== epoch) return;
    const unresolved = confirmationStillUnknown(uncertainAttempt.current, current);
    if (!unresolved) uncertainAttempt.current = null;
    setPlan(current); setDraft(saved); setUnknown(unresolved); setConsent(null); setInteraction(null);
    onDraftLoaded?.(saved, backgroundIsStale(saved, context));
    if (unresolved) setError("确认请求尚未有最终结果，请稍后重新读取；核实前不能再次确认。");
    if (trackConfirmed && current.snapshot.plan.status === "confirmed") { clearSetupDraft(); onTrack(current.task_id); }
    return current;
  }

  async function reload() {
    if (busyRef.current) return;
    busyRef.current = true; setLoading(true); setError(null); setConsent(null);
    try { await readCurrent(unknown); }
    catch (cause) { if (alive.current) { setError(preparationPlanErrorMessage(cause)); setUnknown(true); } }
    finally { busyRef.current = false; if (alive.current) setLoading(false); }
  }

  async function rebind() {
    if (busyRef.current || !pending || !modelConsent) return;
    busyRef.current = true; setBusy(true); setError(null); setRebindable(false);
    try {
      const result = await rebindModelPlan(plan.task_id, plan.snapshot.plan.revision, plan.snapshot.plan.content);
      if (draft) assertPreparationDraft(result, draft);
      if (!alive.current) return;
      setPlan(result); setConsent(null); setUnknown(false);
    } catch (cause) {
      if (alive.current) {
        setError(preparationPlanErrorMessage(cause));
        setRebindable(cause instanceof ApiError && REBINDABLE_CODES.has(cause.code ?? ""));
      }
    } finally { busyRef.current = false; if (alive.current) setBusy(false); }
  }

  async function confirm() {
    if (busyRef.current || !pending || !draft || destinationChanged || needsQuestions || consent !== consentKey || unknown || loading) return;
    busyRef.current = true; setBusy(true); setError(null);
    try {
      const decide = modelConsent ? decideModelPlan : decideProfilePlan;
      const result = await decide(plan.task_id, plan.snapshot.plan.revision, plan.digest, "confirmed");
      assertPreparationDraft(result, draft);
      if (result.task_id !== plan.task_id || result.snapshot.plan.revision !== plan.snapshot.plan.revision ||
          result.digest !== plan.digest || result.snapshot.plan.status !== "confirmed") throw new Error("确认结果不一致");
      if (!alive.current) return;
      setPlan(result); clearSetupDraft(); onTrack(result.task_id);
    } catch (cause) {
      if (!alive.current) return;
      const rejected = confirmationRejected(cause);
      uncertainAttempt.current = rejected ? null : { revision: plan.snapshot.plan.revision, digest: plan.digest };
      setConsent(null); setUnknown(!rejected);
      try {
        const latest = await readCurrent(true);
        if (latest && latest.snapshot.plan.status !== "confirmed" && alive.current &&
            !confirmationStillUnknown(uncertainAttempt.current, latest)) {
          setError(preparationPlanErrorMessage(cause));
          setRebindable(cause instanceof ApiError && REBINDABLE_CODES.has(cause.code ?? ""));
        }
      } catch {
        if (alive.current) setError(rejected ? preparationPlanErrorMessage(cause) :
          "确认结果暂时无法核实。请先重新读取当前状态，再决定下一步。");
      }
    } finally { busyRef.current = false; if (alive.current) setBusy(false); }
  }

  async function abandon() {
    if (busyRef.current || !pending || unknown) return;
    busyRef.current = true; setBusy(true); setError(null);
    try {
      const decide = modelConsent ? decideModelPlan : decideProfilePlan;
      const result = await decide(plan.task_id, plan.snapshot.plan.revision, plan.digest, "rejected");
      if (!alive.current) return;
      if (draft) assertPreparationDraft(result, draft);
      setPlan(result); setConsent(null); setAbandoning(false); clearSetupDraft(); onAnswersSaved();
    } catch (cause) {
      if (!alive.current) return;
      setAbandoning(false);
      try {
        const latest = await readCurrent();
        if (latest && latest.snapshot.plan.status !== "rejected" && alive.current) setError(preparationPlanErrorMessage(cause));
      } catch {
        if (alive.current) setError("放弃结果暂时无法核实。请先重新读取当前状态，再决定下一步。");
      }
    } finally { busyRef.current = false; if (alive.current) setBusy(false); }
  }

  const coverage = plan.source_coverage;
  const scopes = selectedNames.map((name, index) => ({
    title: name,
    detail: binding.deliverables[index] === "gap_report" ? "逐项核对岗位要求与个人背景，标出已有经历和需要多准备的项。"
      : binding.deliverables[index] === "skill_recommendations" ? "根据岗位要求与已选资料整理需要补充的学习重点。"
      : "围绕岗位要求整理准备清单与后续可加入每日安排的练习。",
  }));

  return <div className={cn("min-w-0", embedded ? "" : "p-6 sm:p-7")}>
    {error || destinationChanged ? <div className="mb-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-[12.5px] leading-[1.6] text-red-700" role="alert">
      <p className="m-0">{error ?? "已审阅的模型服务已变更，请按当前授权重建方案。"}</p>
      <div className="mt-2 flex flex-wrap gap-3">
        {(rebindable || destinationChanged) && !unknown ? <button type="button" disabled={busy || loading} className={cn("rounded px-1 font-medium underline", FOCUS_RING)} onClick={() => void rebind()}>{busy ? "正在重建…" : "按当前授权重新生成方案"}</button> : null}
        <button type="button" disabled={busy || loading} className={cn("rounded px-1 font-medium underline", FOCUS_RING)} onClick={() => void reload()}>重新读取</button>
      </div>
    </div> : null}

    {needsQuestions ? <TaskQuestions key={`${plan.run_id}:${plan.digest}`} taskId={plan.task_id}
      runId={plan.run_id} review onLoaded={setInteraction} onContinued={onAnswersSaved} /> : <>
      {loading && !draft ? <div className="space-y-3" role="status"><span className="sr-only">正在核对准备方案</span>{[1, 2, 3].map((item) => <div key={item} className="h-[70px] animate-pulse rounded-xl bg-slate-50" />)}</div> : null}
      {draft ? <>
        <h2 className="m-0 text-[15px] font-semibold text-slate-900">接下来会为你准备这些内容</h2>
        <div className="mt-3 space-y-2.5">
          {scopes.map((scope, index) => <div key={scope.title} className="flex items-start gap-3 rounded-xl border border-slate-900/[0.05] bg-[#fafbfc] px-3.5 py-2.5">
            <span className="mt-0.5 text-[12px] font-semibold tabular-nums text-[#0066ff]">{String(index + 1).padStart(2, "0")}</span>
            <div className="min-w-0"><h3 className="m-0 text-[13.5px] font-medium text-slate-900">{scope.title}</h3><p className="m-0 mt-0.5 text-[12.5px] leading-relaxed text-slate-500">{scope.detail}</p></div>
          </div>)}
        </div>
        <div className="mt-5 rounded-xl border border-slate-900/[0.06] bg-[#fafbfc] px-3.5 py-3 text-[12.5px] leading-[1.65] text-slate-600">
          <p className="m-0">覆盖 {draft.snapshot.preparation_focus.length} 项岗位要求 · {binding.source_version_ids.length} 份已选资料 · 本次时间上限 {binding.time_budget_seconds / 60} 分钟</p>
          {coverage && coverage.uncovered_lines.length > 0 ? <p className="m-0 mt-1.5 text-amber-800">{coverage.uncovered_lines.length} 项要求没有匹配到引用资料，报告不会为这些项编造出处。<Link href="/sources" className="ml-1 font-medium text-[#0066ff] underline underline-offset-2">补充资料</Link></p> : null}
        </div>
        {experienceFollowupCount ? <details className="mt-4 rounded-xl bg-slate-50 px-3.5 py-2.5 text-[12.5px] text-slate-600">
          <summary className="cursor-pointer font-medium text-slate-800">查看已补充的 {experienceFollowupCount} 条经历</summary>
          <ol className="m-0 mt-2 grid gap-2 pl-5">{draft.snapshot.followup_answers?.map((entry) => <li key={entry.line}><strong className="font-medium">{draft.snapshot.preparation_focus.find((item) => item.line === entry.line)?.role_requirement}</strong><p className="m-0 mt-1 whitespace-pre-wrap">{entry.answer}</p></li>)}</ol>
        </details> : null}
        {memory.length ? <p className="m-0 mt-3 text-[12px] text-slate-500">本版还包含已保存的 {memory.length} 条经历。</p> : null}
        <details className="mt-4 text-[12.5px] text-slate-600">
          <summary className={cn("w-fit cursor-pointer rounded px-1 py-1 text-slate-500 hover:text-slate-900", FOCUS_RING)}>查看方案中的研究问题与背景片段</summary>
          <div className="mt-2 space-y-3 rounded-xl bg-[#fafbfc] p-3.5 leading-[1.65]">
            <ul className="m-0 list-disc pl-5">{plan.snapshot.plan.content.research_questions.map((item) => <li key={item}>{item}</li>)}</ul>
            {hideBackground ? <p className="m-0">本次未使用已保存的个人背景。</p> : <>
              <p className="m-0">本次提问参考 {backgroundTotal} 段已保存背景中的 {background.length} 段相关内容。</p>
              <ol className="m-0 grid gap-1.5 pl-5">{background.map((fact, index) => <li key={index}>{fact.statement}</li>)}</ol>
            </>}
            {(answerRound || answerBatches?.length) ? <div>
              <strong className="font-medium text-slate-800">已提交的 {supplementalAnswerCount} 条回答</strong>
              <ol className="m-0 mt-2 grid gap-2 pl-5">{(answerBatches ?? [answerRound!]).flatMap((round) => round.questions.map((question, index) => <li key={question.id}><span>{question.requirement}</span><p className="m-0 mt-0.5 text-slate-500">{answerLabels[round.answers[index].status]}{round.answers[index].detail ? `：${round.answers[index].detail}` : ""}</p></li>))}</ol>
            </div> : null}
          </div>
        </details>
        {pending ? <div className="mt-5 flex flex-wrap items-start justify-between gap-3 border-t border-slate-900/[0.06] pt-4">
          <label className="flex items-start gap-2 text-[12px] leading-[1.6] text-slate-700"><input type="checkbox" className="mt-0.5 size-4 shrink-0 accent-[#0066ff]" checked={consent === consentKey} onChange={(event) => setConsent(event.target.checked ? consentKey : null)} disabled={busy || unknown || destinationChanged} /><span>我已阅读并同意本次任务的数据使用说明（<button type="button" className={cn("cursor-pointer rounded border-0 bg-transparent p-0 text-[#0066ff] underline underline-offset-2", FOCUS_RING)} onClick={() => setDisclosure(true)}>查看说明</button>）</span></label>
          <Link href={editHref} className={cn("rounded px-1 py-0.5 text-[12px] text-slate-500 no-underline hover:text-slate-900", FOCUS_RING)}>修改设置</Link>
        </div> : null}
      </> : null}
    </>}

    {pending ? <div className={cn("-mx-6 mt-6 flex flex-col justify-between gap-3 border-t border-slate-900/[0.06] bg-[#fafbfc] px-6 py-4 sm:-mx-7 sm:flex-row sm:items-center sm:px-7", embedded ? "" : "-mb-6 sm:-mb-7")}>
      <span className="min-w-0 break-words text-[12.5px] text-slate-600">
        {modelConsent && !destinationChanged ? <>
          {providerName} · {modelName}{destination && <> · {destination.host}</>}
          <br />{modelConsent.limits.request_limit} 次调用 · {destination ? "折算额度" : "最多"} {formatMicroCny(modelConsent.quota.cost_limit_micro)}
        </> : destinationChanged ? "待核对模型服务" : "仅使用已有资料"}
      </span>
      <div className="flex shrink-0 items-center gap-2.5 self-end sm:self-auto">
        <button type="button" disabled={busy || unknown} onClick={() => setAbandoning(true)} className={cn("h-10 cursor-pointer rounded-lg border-0 bg-transparent px-3.5 text-[13px] font-medium text-slate-500 transition-colors hover:bg-red-50 hover:text-red-600 disabled:cursor-not-allowed disabled:opacity-45", FOCUS_RING)}>放弃方案</button>
        <button type="button" disabled={destinationChanged || consent !== consentKey || busy || unknown || loading || needsQuestions || !draft} onClick={() => void confirm()} className={cn(BTN_PRIMARY, "h-10 px-5 text-[13px] font-medium", FOCUS_RING)}>{busy ? "正在确认…" : "确认并开始执行 →"}</button>
      </div>
    </div> : null}

    <dialog className="m-auto max-h-[calc(100dvh-48px)] w-[min(560px,calc(100%-32px))] overflow-y-auto rounded-[16px] border border-slate-900/10 bg-white p-6 text-slate-900 shadow-[0_24px_52px_-12px_rgba(15,23,42,0.22)] backdrop:bg-slate-900/30" ref={dialog} aria-labelledby="preparation-data-title" onClose={() => setDisclosure(false)} onCancel={() => setDisclosure(false)}>
      <h2 id="preparation-data-title" className="m-0 text-[17px] font-semibold">本次任务的数据使用说明</h2>
      <dl className="mb-0 grid gap-3 text-[13px] leading-[1.65] text-slate-600 [&_dt]:font-medium [&_dt]:text-slate-900 [&_dd]:m-0">
        <div><dt>使用的数据</dt><dd>已保存的岗位描述、{hideBackground ? null : "个人背景片段、"}准备问题、补充回答及选定资料的摘录。</dd></div>
        <div><dt>处理方式</dt><dd className="break-words">
          {modelConsent ? destinationChanged ? "已审阅的目标已变更，请先重建方案。" : <>
            发送至 {providerName}（{modelName}）{destination && <> · {destination.host}</>}，最多调用 {modelConsent.limits.request_limit} 次。
            输入上限 {modelConsent.limits.input_ceiling} token，输出上限 {modelConsent.limits.output_ceiling} token。
            {destination ? <>平台折算额度 {formatMicroCny(modelConsent.quota.cost_limit_micro)}，实际费用以自带服务商账单为准。</>
              : <>费用上限 {formatMicroCny(modelConsent.quota.cost_limit_micro)}。</>}
          </> : "在配置的服务内完成关键词检索与摘录整理，不调用外部大模型。"}
        </dd></div>
        <div><dt>执行范围</dt><dd>本次时间上限 {binding.time_budget_seconds / 60} 分钟。执行可能失败或只得到部分结果。</dd></div>
        {modelConsent ? <div><dt>授权有效期</dt><dd>{new Date(modelConsent.valid_from).toLocaleString("zh-CN")} 至 {new Date(modelConsent.expires_at).toLocaleString("zh-CN")}。</dd></div> : null}
      </dl>
      <button type="button" onClick={() => setDisclosure(false)} className={cn(BTN_GHOST, "mt-5 h-9 px-4 text-[13px]", FOCUS_RING)}>关闭说明</button>
    </dialog>

    <ConfirmDialog open={abandoning} title="放弃这次准备方案？" confirmLabel="确认放弃" cancelLabel="再想想" danger busy={busy} onConfirm={() => void abandon()} onClose={() => { if (!busy) setAbandoning(false); }}>
      <p>放弃后这项准备不会执行，方案与已保存的记录会保留为已取消，不会自动重新执行。</p>
    </ConfirmDialog>
  </div>;
}
