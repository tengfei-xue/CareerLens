"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import PreparationSteps from "../../../components/research/preparation-steps";
import PreparationMemory from "../../../components/research/preparation-memory";
import PageHeader, { Surface, SurfaceHead } from "../../../components/ui/page-header";
import Icon from "../../../components/ui/icon";
import { Button } from "../../../components/ui/shadcn";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import { fetchPreferences } from "../../../lib/preferences-api";
import { clearSetupDraft, PREPARATION_OUTPUTS, readSetupDraft, resolvePreparationRequest, saveSetupDraft, updatePendingSetupDuration, type SetupDraft } from "../../../lib/preparation-setup";
import { ApiError, convertPreparationPlan } from "../../../lib/research-api";
import { saveSessionProfilePlanId } from "../../../lib/task-session";
import type { MemoryReference } from "../../../lib/memory-api";
import { recordTask } from "../../../lib/task-ledger";
import { createPreparationPlan, fetchPreparationPlan, fetchRolePreparationContext, fetchRoles, preparationMemoryReferences, RoleApiError,
  type PreparationDeliverable, type PreparationPlanReceipt, type RolePreparationContext, type RoleRecord } from "../../../lib/roles-api";

const FLOW = "flex w-full min-w-0 flex-1 flex-col gap-4 *:min-w-0";
const FIELDSET = "m-0 min-w-0 border-0 p-0 pb-5 border-b border-line disabled:opacity-60";
const LEGEND = "flex items-baseline gap-2 p-0 text-14 font-(--weight-section) text-ink";
const HINT = "mb-2 mt-0.5 text-12 leading-[1.55] text-ink-muted";
const CHOICE_GRID = "mt-1 grid grid-cols-1";
const CHOICE = "flex min-w-0 cursor-pointer items-start gap-3 border-b border-line-quiet px-0 py-3 has-checked:text-ink hover:bg-surface-row max-md:min-h-(--touch-min) max-md:items-center";
const CHOICE_TEXT = "flex min-w-0 flex-1 flex-col gap-0.5";
const CHOICE_INPUT = "mt-0.5 size-4 flex-none accent-action";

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
  const [roleChoices, setRoleChoices] = useState<RoleRecord[] | null>(null);
  const [showAllRoles, setShowAllRoles] = useState(false);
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

  useEffect(() => {
    if (roleId) return;
    let active = true;
    void fetchRoles().then((items) => {
      if (!active) return;
      setRoleChoices(items);
      const only = items.filter((item) => !item.archived);
      if (only.length === 1) {
        const query = new URLSearchParams({ roleId: only[0].id });
        if (draftId) query.set("draftId", draftId);
        router.replace(`/research/new?${query.toString()}`);
      }
    })
      .catch(() => { if (active) setRoleChoices([]); });
    return () => { active = false; };
  }, [draftId, roleId, router]);

  const role = receipt?.snapshot.role ?? context?.role;
  const preparationRole = role?.id ?? roleId;
  const activeRoles = (roleChoices ?? []).filter((item) => !item.archived);
  const soleRole = activeRoles.length === 1 ? activeRoles[0] : null;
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

  return <div className={FLOW}>
    <PageHeader
      title="设置本次面试准备"
      subtitle="选择本次想要的产出，以及任务的时间上限；确认方案后才会开始执行。"
      actions={!loading && loadError === "missing_role" && soleRole ? <Button asChild>
        <Link href={`/research/new?roleId=${encodeURIComponent(soleRole.id)}`}>用「{soleRole.title}」开始设置</Link>
      </Button> : !loading && !loadError && role && (receipt || stale) ? <Button variant="secondary" asChild>
        <Link href={`/research/new?roleId=${encodeURIComponent(role.id)}&new=1`}>重新读取并修改设置</Link>
      </Button> : null} />
    <PreparationSteps current={1} />
    {loading ? <LoadingRegion label="正在读取准备重点…" detail="已保存的草案将按原始版本恢复" /> : null}
    {!loading && loadError === "missing_role" ? <div className="flex min-w-0 flex-1 flex-col gap-5">
      <Surface labelledBy="setup-pick-role" className="min-w-0">
        <SurfaceHead id="setup-pick-role" title="选择一个目标岗位" note={activeRoles.length ? `${activeRoles.length} 个可用岗位，选定后开始设置本次准备` : "岗位是这次准备的依据"}
          action={<Link className="text-12 font-(--weight-control) text-ink-secondary underline-offset-3 hover:text-action" href="/roles">管理目标岗位</Link>} />
        {roleChoices === null ? <div className="py-4"><LoadingRegion label="正在读取目标岗位…" /></div> : null}
        {activeRoles.length ? <ul className="m-0 grid list-none p-0">
          {activeRoles.slice(0, showAllRoles ? undefined : 6).map((item) => <li key={item.id} className="flex min-w-0 items-center gap-4 border-b border-line-quiet py-3.5 last:border-b-0">
            <div className="min-w-0 flex-1">
              <strong className="block truncate text-14 font-(--weight-control) text-ink">{item.title}</strong>
              <span className="mt-0.5 block truncate text-12 text-ink-muted">{[item.company, item.location].filter(Boolean).join(" · ") || "未填写公司与地点"}</span>
              <span className="mt-1 block truncate text-12 leading-[1.5] text-ink-secondary">{item.description.replace(/\s+/g, " ").trim()}</span>
            </div>
            <Button variant="secondary" size="sm" asChild><Link href={`/research/new?roleId=${encodeURIComponent(item.id)}`}>选择</Link></Button>
          </li>)}
        </ul> : null}
        {activeRoles.length > 6 && !showAllRoles ? <div className="py-3"><Button variant="link" size="sm" type="button" onClick={() => setShowAllRoles(true)}>展开全部 {activeRoles.length} 个岗位</Button></div> : null}
        {roleChoices && !activeRoles.length ? <div className="grid gap-x-10 gap-y-5 py-6 md:grid-cols-[minmax(0,1fr)_auto] md:items-center">
          <div className="max-w-[54ch]">
            <h2 className="m-0 text-16 leading-[1.3] font-(--weight-title) tracking-[-0.01em] text-ink">先保存一个目标岗位</h2>
            <p className="m-0 mt-2 text-13 leading-[1.7] text-ink-secondary">岗位要求是这次准备的依据。保存后，系统会把它拆成一条条要求，与你的个人背景逐条对照。</p>
          </div>
          <Button asChild><Link href="/roles">添加目标岗位</Link></Button>
        </div> : null}
      </Surface>
      {activeRoles.length ? <p className="m-0 max-w-[80ch] text-12 leading-[1.7] text-ink-muted">
        选好岗位后：确认产出与时长 → 核对数据范围与费用上限 → 确认后才会开始执行。
      </p> : null}
    </div> : null}
    {!loading && loadError === "profile" ? <EmptyState title="先完善个人背景" actions={<Button asChild><Link href={profileHref}>完善个人背景</Link></Button>}>保存个人经历后，系统就能整理与岗位相关的准备重点。</EmptyState> : null}
    {!loading && loadError === "role" ? <ErrorNotice title="岗位或草案暂不可用" actions={<Button variant="secondary" asChild><Link href="/roles">返回目标岗位</Link></Button>}>请重新选择目标岗位；其他已保存内容不受影响。</ErrorNotice> : null}
    {!loading && loadError === "service" ? <ErrorNotice title="无法读取准备重点" actions={<Button variant="secondary" onClick={() => void load(recoveryId.current)}>重新读取</Button>}>{error ?? "服务暂时不可用，请稍后重试。"}</ErrorNotice> : null}
    {!loading && !loadError && role ? <>
      <div className="grid min-w-0 items-start gap-x-10 gap-y-8 lg:grid-cols-[minmax(0,1fr)_288px]">
      <div className="flex min-w-0 flex-col gap-4">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-line pb-3">
        <Link href={`/roles/${encodeURIComponent(role.id)}`} className="min-w-0 text-14 leading-[1.4] font-(--weight-section) text-ink underline-offset-3 hover:text-action [overflow-wrap:anywhere]">{role.title}</Link>
        {role.company ? <span className="text-12 text-ink-muted">{role.company}</span> : null}
        <span className="text-12 text-ink-muted">· 准备重点 {focus.length} 条</span>
        <div className="ml-auto flex flex-wrap items-center gap-x-4 gap-y-1 text-12">
          <Link href={profileHref} className="text-ink-secondary underline-offset-3 hover:text-action">查看个人背景</Link>
          <Link href={sourcesHref} className="text-ink-secondary underline-offset-3 hover:text-action">岗位学习资料</Link>
        </div>
      </div>
      <Surface labelledBy="setup-options-heading" className="flex min-w-0 flex-col">
      <SurfaceHead id="setup-options-heading" title="本次准备设置" note="先选产出与时长；下一步再核对数据范围与费用上限。" />
      <div className="flex min-w-0 flex-1 flex-col gap-4 py-4">
      {receipt?.snapshot.followup_answers?.length ? <p className="m-0 border-l-2 border-l-action pl-3 text-12 leading-[1.6] text-ink-secondary" role="status">
        新版草案包含 {receipt.snapshot.followup_answers.length} 条经历补充。生成方案后可核对内容，再确认执行。
      </p> : null}
      <div className="grid min-w-0 max-w-[640px] gap-y-5">
      <fieldset className={`${FIELDSET} min-w-0`} disabled={saving || Boolean(receipt)}>
        <legend className={LEGEND}>需要哪些产出</legend><p className={HINT}>可多选，至少选择一项。</p>
        <div className={CHOICE_GRID}>{PREPARATION_OUTPUTS.map((item) => <label className={CHOICE} key={item.id}>
          <input className={CHOICE_INPUT} type="checkbox" checked={selected.includes(item.id)} onChange={() => changeDeliverable(item.id)} />
          <span className={CHOICE_TEXT}><strong className="text-13 font-(--weight-section) text-ink">{item.title}</strong><small className="text-12 leading-[1.45] text-ink-muted">{item.detail}</small></span></label>)}</div>
        {!selected.length ? <p className="m-0 mt-2 text-12 text-danger" role="alert">请至少选择一项产出。</p> : null}
      </fieldset>
      <fieldset className={`${FIELDSET} min-w-0`} disabled={saving || Boolean(receipt)}>
        <legend className={LEGEND}>本次任务时长上限</legend><p className={HINT}>单次任务的执行时间上限。</p>
        <div className="mt-1 grid grid-cols-2 gap-x-6 max-md:grid-cols-1">{([600, 1200] as const).map((seconds) => <label className={CHOICE} key={seconds}>
          <input className={CHOICE_INPUT} type="radio" name="duration" checked={duration === seconds} onChange={() => {
            durationChosen.current = true; identity.current = null; setDuration(seconds); setError(null); remember(selected, seconds, null);
          }} /><span className={CHOICE_TEXT}><strong className="text-13 font-(--weight-section) text-ink">{seconds / 60} 分钟</strong><small className="text-12 leading-[1.45] text-ink-muted">{seconds === 600 ? "较短任务" : "较长任务"}</small></span></label>)}</div>
        {preferenceWarning ? <p className="m-0 text-12 text-ink-muted" role="status">默认时长读取失败，请确认当前选择。</p> : null}
      </fieldset>
      </div>
      {receipt ? memory.length > 0 ? <p className="m-0 text-12 text-ink-muted">本次草案选用了 {memory.length} 条长期记忆。</p> : null :
        <PreparationMemory value={memory} disabled={saving} onChange={(refs) => {
          identity.current = null; setMemory(refs); setError(null); remember(selected, duration, null, refs);
        }} />}
      </div>
      <div className="flex min-w-0 flex-col gap-3 border-t border-line pt-4">
        <p className="m-0 flex items-start gap-2 text-12 leading-[1.6] text-ink-muted"><Icon name="info" size={14} className="mt-1" />系统将结合个人背景、岗位要求与已选资料生成面试准备建议。下一步可审阅数据使用范围与费用上限，确认后才会执行。</p>
        {error ? <ErrorNotice title={stale ? "需要更新准备重点" : "方案生成未完成"}
          actions={needsSources ? <Button variant="secondary" asChild><Link href={sourcesHref}>查看岗位学习资料</Link></Button> : null}>{error}</ErrorNotice> : null}
        {receipt ? <p className="m-0 flex flex-wrap items-center gap-2 text-13 text-action" role="status"><Icon name="check" size={14} />草案已保存，尚未开始执行。
          <Link className="ml-auto" href={`/research/new?draftId=${encodeURIComponent(receipt.id)}`}>恢复此草案</Link></p> : null}
        <div className="mt-1 flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
          <span className="text-12 tabular-nums text-ink-muted">
            已选 {selected.length} 项产出 · 时长上限 {duration / 60} 分钟
          </span>
          <Button type="button" disabled={!selected.length || saving || stale || !focus.length} onClick={() => void save()}>
            {saving ? <><span className="spinner" aria-hidden="true" />正在生成方案…</> : receipt ? "重试生成任务方案" : "生成任务方案"}
          </Button>
        </div>
      </div>
      </Surface>
      </div>

        <aside className="flex min-w-0 flex-col gap-2 border-t border-line pt-4 lg:border-t-0 lg:border-l lg:border-line lg:pl-7 lg:pt-0" aria-labelledby="setup-focus-heading">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <h2 className="m-0 text-13 font-(--weight-section) text-ink" id="setup-focus-heading">本次准备重点</h2>
          <span className="text-11 tabular-nums text-ink-muted">{focus.length} 条</span>
        </div>
        <p className="m-0 text-11 leading-[1.55] text-ink-muted">来自岗位要求，与背景逐条对照。</p>
        <ul className="m-0 grid list-none gap-0 border-t border-line-quiet p-0">
          {focus.map((item) => <li key={item.line} className="grid min-w-0 grid-cols-1 content-start gap-1 border-b border-line-quiet py-2.5 leading-[1.55] text-ink-secondary last:border-b-0 [overflow-wrap:anywhere]">
            <span className="min-w-0 text-12">{item.text}</span>
            {item.selfReport === "has_experience" || item.selfReport === "no_experience" || item.selfReport === "unsure" || item.status !== "related_background" ? (
              <small className={`text-11 ${item.status === "related_background" ? "text-ink-muted" : "text-warning"}`}>
                {item.selfReport === "has_experience" ? "已补充相关经历"
                  : item.selfReport === "no_experience" ? "标记为暂未做过"
                  : item.selfReport === "unsure" ? "标记为暂不确定"
                  : "个人背景待补充"}
              </small>
            ) : null}
          </li>)}
        </ul>
        <p className="m-0 text-11 text-ink-muted">岗位版本 {role.revision} · 背景版本 {profileRevision}</p>
      </aside>
      </div>
    </> : null}
  </div>;
}
