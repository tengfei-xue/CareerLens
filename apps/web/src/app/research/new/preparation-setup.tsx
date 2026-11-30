"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import PreparationSteps from "../../../components/research/preparation-steps";
import PreparationMemory from "../../../components/research/preparation-memory";
import PageHeader from "../../../components/ui/page-header";
import Icon from "../../../components/ui/icon";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import { fetchPreferences } from "../../../lib/preferences-api";
import { clearSetupDraft, PREPARATION_OUTPUTS, readSetupDraft, resolvePreparationRequest, saveSetupDraft, updatePendingSetupDuration, type SetupDraft } from "../../../lib/preparation-setup";
import { ApiError, convertPreparationPlan } from "../../../lib/research-api";
import { saveSessionProfilePlanId } from "../../../lib/task-session";
import type { MemoryReference } from "../../../lib/memory-api";
import { recordTask } from "../../../lib/task-ledger";
import { createPreparationPlan, fetchPreparationPlan, fetchRolePreparationContext, preparationMemoryReferences, RoleApiError,
  type PreparationDeliverable, type PreparationPlanReceipt, type RolePreparationContext } from "../../../lib/roles-api";
import "../research-flow.css";

function requestMessage(error: unknown): string {
  if (error instanceof RoleApiError || error instanceof ApiError) {
    if (error.code === "PREPARATION_MODEL_UNAVAILABLE") return "模型服务暂未就绪，准备草案与选择已保存。请稍后重试生成方案。";
    if (error.code === "NO_RELEVANT_PUBLISHED_SOURCE") return "暂时没有可引用的岗位资料。可以前往学习资料查看可用于准备的内容，之后返回这份草案继续。";
    if (error.code === "PREPARATION_BACKGROUND_UNSUPPORTED") return "当前任务处理范围无法完整容纳这份个人背景。草案已保留，请先精简重复内容或稍后重试。";
    if (error.code === "MEMORY_REUSE_DISABLED") return "记忆复用未开启。请清除本次记忆选择后重试，或前往长期记忆重新开启。";
    if (error.code === "MEMORY_SELECTION_STALE") return "所选记忆已经更新、失效或过期，请重新选择或清除选择后重试。";
    if (error.code === "MEMORY_SELECTION_BUDGET") return "所选记忆的内容超出本次输入上限，请减少选择后重试。";
    if (error.status === 404) return "岗位或草案已不可用，请返回目标岗位重新选择。";
    if (error.status === 409) return "岗位、个人背景或草案版本已变化。请重新读取最新准备重点，原草案仍保留。";
    if (error.status === 422) return "这份准备设置暂时无法生成任务方案。草案和选择已保留，请检查后重试。";
  }
  return "暂时无法连接准备服务，已保留本次选择。请重试同一请求。";
}

export default function PreparationSetup({ roleId, draftId, newDraft }: { roleId: string | null; draftId: string | null; newDraft: boolean }) {
  const router = useRouter();
  const [context, setContext] = useState<RolePreparationContext | null>(null);
  const [receipt, setReceipt] = useState<PreparationPlanReceipt | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<"missing_role" | "profile" | "role" | "service" | null>(null);
  const [selected, setSelected] = useState<PreparationDeliverable[]>(["gap_report", "interview_checklist"]);
  const [memory, setMemory] = useState<MemoryReference[]>([]);
  const [duration, setDuration] = useState<600 | 1200>(600);
  const [preferenceWarning, setPreferenceWarning] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [needsSources, setNeedsSources] = useState(false);
  const [stale, setStale] = useState(false);
  const durationChosen = useRef(false);
  const busy = useRef(false);
  const identity = useRef<SetupDraft["identity"]>(null);
  const mounted = useRef(true);
  const initial = useRef(false);
  const recoveryId = useRef(draftId);

  const load = useCallback(async (recoverId: string | null) => {
    setLoading(true); setLoadError(null); setError(null); setStale(false); setNeedsSources(false);
    try {
      if (recoverId) {
        const saved = await fetchPreparationPlan(recoverId);
        if (!mounted.current) return;
        if (roleId && saved.snapshot.role.id !== roleId) throw new Error("草案岗位不一致");
        setReceipt(saved); setContext(null); setSelected(saved.snapshot.deliverables);
        setMemory(preparationMemoryReferences(saved.snapshot.memory_selection));
        setDuration(saved.snapshot.time_budget_seconds); durationChosen.current = true;
      } else if (roleId) {
        const current = await fetchRolePreparationContext(roleId);
        if (!mounted.current) return;
        setContext(current); setReceipt(null);
      } else { setLoadError("missing_role"); }
    } catch (cause) {
      if (!mounted.current) return;
      setContext(null);
      setLoadError(cause instanceof RoleApiError && cause.code === "PROFILE_NOT_FOUND" ? "profile" :
        cause instanceof RoleApiError && cause.status === 404 ? "role" : "service");
      setError(requestMessage(cause));
    } finally { if (mounted.current) setLoading(false); }
  }, [roleId]);

  useEffect(() => {
    mounted.current = true;
    if (!initial.current) {
      initial.current = true;
      if (newDraft) {
        const saved = roleId ? readSetupDraft(roleId) : null;
        clearSetupDraft();
        if (saved) saveSetupDraft({ ...saved, identity: null, draftId: null });
        router.replace(roleId ? `/research/new?roleId=${encodeURIComponent(roleId)}` : "/research/new");
      } else {
        const saved = roleId ? readSetupDraft(roleId) : null;
        if (saved) {
          setSelected(saved.selected); setDuration(saved.duration);
          setMemory(saved.memoryReferences ?? []);
          durationChosen.current = true; identity.current = saved.identity;
        }
        recoveryId.current = draftId ?? saved?.draftId ?? null;
        void load(recoveryId.current);
      }
    }
    return () => { mounted.current = false; };
  }, [draftId, load, newDraft, roleId, router]);
  useEffect(() => {
    let active = true;
    void fetchPreferences().then((value) => {
      if (!active || durationChosen.current) return;
      setDuration(value.time_budget_seconds);
      if (roleId) updatePendingSetupDuration(roleId, value.time_budget_seconds);
    }).catch(() => { if (active) setPreferenceWarning(true); });
    return () => { active = false; };
  }, [roleId]);

  const role = receipt?.snapshot.role ?? context?.role;
  const preparationRole = role?.id ?? roleId;
  const profileHref = preparationRole ? "/profile?" + new URLSearchParams({
    preparationRole,
    ...(receipt ? { preparationDraft: receipt.id } : {}),
  }) : "/profile";
  const profileRevision = receipt?.snapshot.profile.revision ?? context?.profile.revision;
  const sourcesHref = role ? "/sources?" + new URLSearchParams({
    roleId: role.id, ...(receipt ? { draftId: receipt.id } : {}),
  }) : "/sources";
  const focus = receipt ? receipt.snapshot.preparation_focus.map((item) => ({
    line: item.line, text: item.role_requirement, status: item.status,
    profile_entries: item.related_background, selfReport: item.self_report_status,
  })) : (context?.comparison.requirements ?? []).map((item, index) => ({
    ...item, selfReport: context?.decisions?.[index]?.status,
  }));

  function remember(choices: PreparationDeliverable[], seconds: 600 | 1200, saved = receipt, refs = memory) {
    if (role) saveSetupDraft({ roleId: role.id, selected: choices, duration: seconds, identity: identity.current,
      draftId: saved?.id ?? null, memoryReferences: refs });
  }
  function changeDeliverable(id: PreparationDeliverable) {
    const next = selected.includes(id) ? selected.filter((value) => value !== id) : [...selected, id];
    identity.current = null; setSelected(next); setError(null); remember(next, duration, null);
  }
  async function save() {
    if (busy.current || saving || !role || !selected.length || (!context && !receipt) || stale) return;
    busy.current = true; durationChosen.current = true; setSaving(true); setError(null); setNeedsSources(false);
    let saved = receipt;
    try {
      if (!saved && context) {
        const payload = { role_id: context.role.id, role_revision: context.role.revision, role_sha256: context.role.content_sha256,
          profile_revision: context.profile.revision, profile_sha256: context.profile.content_sha256,
          deliverables: selected, time_budget_seconds: duration,
          ...(context.decisions_sha256 ? { decisions_sha256: context.decisions_sha256 } : {}),
          ...(memory.length ? { memory_references: memory } : {}) };
        identity.current = resolvePreparationRequest(identity.current, payload);
        remember(selected, duration, null);
        saved = await createPreparationPlan({ ...payload, request_id: identity.current.requestId });
        if (!mounted.current) return;
        setReceipt(saved); remember(selected, duration, saved);
      }
      if (!saved) return;
      const plan = await convertPreparationPlan(saved.id, saved.digest);
      if (!mounted.current) return;
      saveSessionProfilePlanId(plan.task_id);
      recordTask({ taskId: plan.task_id, kind: "plan", goal: plan.snapshot.request.goal });
      router.push(`/research/${encodeURIComponent(plan.task_id)}/plan`);
    } catch (cause) {
      if (mounted.current) {
        setError(requestMessage(cause));
        setNeedsSources(cause instanceof ApiError && cause.code === "NO_RELEVANT_PUBLISHED_SOURCE");
        if ((cause instanceof ApiError || cause instanceof RoleApiError) && cause.status === 409 &&
            (!cause.code?.startsWith("MEMORY_") || Boolean(saved))) setStale(true);
      }
    } finally { busy.current = false; if (mounted.current) setSaving(false); }
  }

  return <div className="preparation-setup research-flow">
    <PageHeader
      title="设置本次面试准备"
      subtitle={<><Link href={roleId ? `/roles/${encodeURIComponent(roleId)}` : "/roles"}>返回目标岗位</Link> · 选择想要的产出，以及本次准备的时间上限。</>}
      actions={!loading && !loadError && role ? <>
        {receipt || stale ? <Link className="btn btn-secondary" href={`/research/new?roleId=${encodeURIComponent(role.id)}&new=1`}>重新读取并修改设置</Link> : null}
        <button className="btn btn-primary" type="button" disabled={!selected.length || saving || stale || !focus.length} onClick={() => void save()}>
          {saving ? <><span className="spinner" aria-hidden="true" />正在生成方案…</> : receipt ? "重试生成任务方案" : "生成任务方案"}</button>
      </> : null} />
    <PreparationSteps current={1} />
    {loading ? <LoadingRegion label="正在读取准备重点…" detail="已保存的草案将按原始版本恢复" /> : null}
    {!loading && loadError === "missing_role" ? <EmptyState title="先选择一个目标岗位" actions={<Link className="btn btn-primary" href="/roles">选择目标岗位</Link>}>面试准备需要对应一份明确的岗位要求。</EmptyState> : null}
    {!loading && loadError === "profile" ? <EmptyState title="先完善个人背景" actions={<Link className="btn btn-primary" href={profileHref}>完善个人背景</Link>}>保存个人经历后，系统就能整理与岗位相关的准备重点。</EmptyState> : null}
    {!loading && loadError === "role" ? <ErrorNotice title="岗位或草案暂不可用" actions={<Link className="btn btn-secondary" href="/roles">返回目标岗位</Link>}>请重新选择目标岗位；其他已保存内容不受影响。</ErrorNotice> : null}
    {!loading && loadError === "service" ? <ErrorNotice title="无法读取准备重点" actions={<button className="btn btn-secondary" onClick={() => void load(recoveryId.current)}>重新读取</button>}>{error ?? "服务暂时不可用，请稍后重试。"}</ErrorNotice> : null}
    {!loading && !loadError && role ? <>
      <div className="setup-workspace layout-duo">
      <section className="setup-form" aria-label="准备设置">
      {receipt?.snapshot.followup_answers?.length ? <p role="status">
        新版草案包含 {receipt.snapshot.followup_answers.length} 条经历补充。生成方案后可核对内容，再确认执行。
      </p> : null}
      <fieldset className="setup-choice-group" disabled={saving || Boolean(receipt)}>
        <legend>需要哪些产出</legend><p className="setup-field-hint">可多选，至少选择一项。</p>
        <div className="setup-deliverables">{PREPARATION_OUTPUTS.map((item) => <label className="setup-deliverable" key={item.id}>
          <input type="checkbox" checked={selected.includes(item.id)} onChange={() => changeDeliverable(item.id)} />
          <span><strong>{item.title}</strong><small>{item.detail}</small></span></label>)}</div>
        {!selected.length ? <p className="setup-validation" role="alert">请至少选择一项产出。</p> : null}
      </fieldset>
      <fieldset className="setup-choice-group setup-duration-group" disabled={saving || Boolean(receipt)}>
        <legend>本次任务时长上限</legend><p className="setup-field-hint">单次任务的执行时间上限。</p>
        <div className="setup-duration-options">{([600, 1200] as const).map((seconds) => <label className="setup-duration-option" key={seconds}>
          <input type="radio" name="duration" checked={duration === seconds} onChange={() => {
            durationChosen.current = true; identity.current = null; setDuration(seconds); setError(null); remember(selected, seconds, null);
          }} /><span><strong>{seconds / 60} 分钟</strong><small>{seconds === 600 ? "较短任务" : "较长任务"}</small></span></label>)}</div>
        {preferenceWarning ? <p className="setup-field-hint" role="status">默认时长读取失败，请确认当前选择。</p> : null}
      </fieldset>
      {receipt ? memory.length > 0 ? <p className="setup-field-hint">本次草案选用了 {memory.length} 条长期记忆。</p> : null :
        <PreparationMemory value={memory} disabled={saving} onChange={(refs) => {
          identity.current = null; setMemory(refs); setError(null); remember(selected, duration, null, refs);
        }} />}
      <p className="setup-capability-note"><Icon name="info" size={14} />系统将结合个人背景、岗位要求与已选资料生成面试准备建议。下一步可审阅数据使用范围与费用上限，确认后才会执行。</p>
      {error ? <ErrorNotice title={stale ? "需要更新准备重点" : "方案生成未完成"}
        actions={needsSources ? <Link className="btn btn-secondary" href={sourcesHref}>查看岗位学习资料</Link> : null}>{error}</ErrorNotice> : null}
      {receipt ? <p className="setup-draft-status" role="status"><Icon name="check" size={14} />草案已保存，尚未开始执行。
        <Link href={`/research/new?draftId=${encodeURIComponent(receipt.id)}`}>恢复此草案</Link></p> : null}
      </section>
      <aside className="setup-context" aria-label="当前岗位与准备重点">
        <h2>本次目标岗位</h2>
        <div className="setup-role-title"><strong>{role.title}</strong>{role.company ? <span>{role.company}</span> : null}</div>
        <div className="setup-context-meta"><span>岗位版本 {role.revision} · 背景版本 {profileRevision}</span><Link href={profileHref}>查看个人背景</Link></div>
        <section aria-labelledby="setup-focus-heading">
          <h2 id="setup-focus-heading">本次准备重点</h2>
          {focus.length ? <ul className="setup-focus-list">{focus.slice(0, 4).map((item) => <li key={item.line}>
            <span>{item.text}</span>
            <small>{item.selfReport === "has_experience" ? "已补充相关经历"
              : item.selfReport === "no_experience" ? "标记为暂未做过"
              : item.selfReport === "unsure" ? "标记为暂不确定"
              : item.status === "related_background" ? "个人背景有提及" : "个人背景待补充"}</small>
          </li>)}</ul> : <p className="setup-focus-empty">请先在目标岗位补充岗位要求。</p>}
          <div className="setup-context-links">
            <Link href={`/roles/${encodeURIComponent(role.id)}`}>查看岗位对照</Link>
            <Link href={sourcesHref}>查看岗位学习资料</Link>
          </div>
        </section>
      </aside>
      </div>
    </> : null}
  </div>;
}
