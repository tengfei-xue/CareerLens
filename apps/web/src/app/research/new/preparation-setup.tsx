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

const FLOW = "grid min-w-0 gap-4 *:min-w-0";
const FIELDSET = "m-0 min-w-0 border-0 p-0 pb-5 border-b border-line disabled:opacity-60";
const LEGEND = "flex items-baseline gap-2 p-0 text-14 font-(--weight-section) text-ink";
const HINT = "mb-2 mt-0.5 text-12 leading-[1.55] text-ink-muted";
const CHOICE_GRID = "mt-3 grid grid-cols-2 gap-2 max-md:grid-cols-1";
const CHOICE = "flex min-w-0 cursor-pointer items-start gap-3 rounded-control border border-line bg-paper px-3 py-2.5 has-checked:border-action has-checked:bg-action-tint max-md:min-h-(--touch-min) max-md:items-center";
const CHOICE_TEXT = "flex min-w-0 flex-col gap-1";
const CHOICE_INPUT = "mt-1 size-4 flex-none accent-action";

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
    void fetchRoles().then((items) => { if (active) setRoleChoices(items); })
      .catch(() => { if (active) setRoleChoices([]); });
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

  return <div className={FLOW}>
    <PageHeader
      title="设置本次面试准备"
      subtitle={<><Link href={roleId ? `/roles/${encodeURIComponent(roleId)}` : "/roles"}>返回目标岗位</Link> · 选择想要的产出，以及本次准备的时间上限。</>}
      actions={!loading && !loadError && role ? <>
        {receipt || stale ? <Button variant="secondary" asChild><Link href={`/research/new?roleId=${encodeURIComponent(role.id)}&new=1`}>重新读取并修改设置</Link></Button> : null}
        <Button type="button" disabled={!selected.length || saving || stale || !focus.length} onClick={() => void save()}>
          {saving ? <><span className="spinner" aria-hidden="true" />正在生成方案…</> : receipt ? "重试生成任务方案" : "生成任务方案"}</Button>
      </> : null} />
    <PreparationSteps current={1} />
    {loading ? <LoadingRegion label="正在读取准备重点…" detail="已保存的草案将按原始版本恢复" /> : null}
    {!loading && loadError === "missing_role" ? <div className="grid min-w-0 gap-5">
      <Surface labelledBy="setup-pick-role" className="min-w-0">
        <SurfaceHead id="setup-pick-role" title="选择一个目标岗位" note={roleChoices && roleChoices.filter((item) => !item.archived).length ? `${roleChoices.filter((item) => !item.archived).length} 个可用岗位，选定后开始设置本次准备` : "岗位是这次准备的依据"}
          action={<Link className="text-12 font-(--weight-control) text-ink-secondary underline-offset-3 hover:text-action" href="/roles">管理目标岗位</Link>} />
        {roleChoices === null ? <div className="px-5 py-4"><LoadingRegion label="正在读取目标岗位…" /></div> : null}
        {roleChoices && roleChoices.filter((item) => !item.archived).length ? <ul className="m-0 grid list-none p-0">
          {roleChoices.filter((item) => !item.archived).slice(0, showAllRoles ? undefined : 6).map((item) => <li key={item.id} className="group min-w-0 border-b border-line-quiet last:border-b-0">
            <Link className="flex min-w-0 items-center justify-between gap-4 px-5 py-3.5 no-underline transition-colors hover:bg-surface-row max-md:px-4" href={`/research/new?roleId=${encodeURIComponent(item.id)}`}>
              <span className="min-w-0">
                <strong className="block truncate text-14 font-(--weight-control) text-ink group-hover:text-action">{item.title}</strong>
                <span className="mt-0.5 block truncate text-12 text-ink-muted">{[item.company, item.location].filter(Boolean).join(" · ") || "未填写公司与地点"}</span>
                <span className="mt-1 block truncate text-12 leading-[1.5] text-ink-secondary">{item.description.replace(/\s+/g, " ").trim()}</span>
              </span>
              <Icon name="chevron" size={14} className="flex-none text-ink-muted" />
            </Link>
          </li>)}
        </ul> : null}
        {roleChoices && roleChoices.filter((item) => !item.archived).length > 6 && !showAllRoles ? <div className="px-5 py-3"><Button variant="link" size="sm" type="button" onClick={() => setShowAllRoles(true)}>展开全部 {roleChoices.filter((item) => !item.archived).length} 个岗位</Button></div> : null}
        {roleChoices && !roleChoices.filter((item) => !item.archived).length ? <div className="grid gap-x-10 gap-y-5 px-6 py-6 md:grid-cols-[minmax(0,1fr)_auto] md:items-center">
          <div className="max-w-[54ch]">
            <h2 className="m-0 text-16 leading-[1.3] font-(--weight-title) tracking-[-0.01em] text-ink">先保存一个目标岗位</h2>
            <p className="m-0 mt-2 text-13 leading-[1.7] text-ink-secondary">岗位要求是这次准备的依据。保存后，系统会把它拆成一条条要求，与你的个人背景逐条对照。</p>
          </div>
          <Button asChild><Link href="/roles">添加目标岗位</Link></Button>
        </div> : null}
      </Surface>
      <section aria-labelledby="setup-after-pick-heading" className="min-w-0">
        <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 border-b border-line-quiet pb-2">
          <h2 className="m-0 text-12 font-(--weight-section) tracking-[0.06em] text-ink-muted uppercase" id="setup-after-pick-heading">选好岗位之后</h2>
          <p className="m-0 text-12 text-ink-muted">一共三步，确认后才开始执行。需要一份已保存的 <Link className="text-ink-secondary underline-offset-3 hover:text-action hover:underline" href="/profile">个人背景</Link>。</p>
        </div>
        <ol className="m-0 grid list-none gap-x-10 gap-y-3 p-0 pt-4 md:grid-cols-3">
          {[
            { step: "1", title: "设置产出与时间", detail: "勾选需要的成果，并选定单次任务的时间上限。" },
            { step: "2", title: "确认任务方案", detail: "核对数据范围、引用的资料和费用上限。" },
            { step: "3", title: "开始执行", detail: "方案确认后才开始执行，期间可以离开页面。" },
          ].map((item) => (
            <li className="flex min-w-0 gap-2.5" key={item.step}>
              <span className="mt-px grid size-5 flex-none place-items-center rounded-full bg-surface-muted text-11 tabular-nums text-ink-secondary" aria-hidden="true">{item.step}</span>
              <span className="min-w-0">
                <strong className="block text-13 font-(--weight-control) text-ink">{item.title}</strong>
                <span className="mt-0.5 block text-12 leading-[1.6] text-ink-secondary">{item.detail}</span>
              </span>
            </li>
          ))}
        </ol>
      </section>
      <section aria-labelledby="setup-outputs-heading" className="min-w-0">
        <div className="border-b border-line-quiet pb-2">
          <h2 className="m-0 text-12 font-(--weight-section) tracking-[0.06em] text-ink-muted uppercase" id="setup-outputs-heading">这一步可以拿到</h2>
        </div>
        <ul className="m-0 grid list-none gap-x-10 gap-y-3 p-0 pt-4 md:grid-cols-3">
          {PREPARATION_OUTPUTS.map((item) => (
            <li className="min-w-0" key={item.id}>
              <strong className="block text-13 font-(--weight-control) text-ink">{item.title}</strong>
              <span className="mt-0.5 block text-12 leading-[1.6] text-ink-secondary">{item.detail}</span>
            </li>
          ))}
        </ul>
      </section>
    </div> : null}
    {!loading && loadError === "profile" ? <EmptyState title="先完善个人背景" actions={<Button asChild><Link href={profileHref}>完善个人背景</Link></Button>}>保存个人经历后，系统就能整理与岗位相关的准备重点。</EmptyState> : null}
    {!loading && loadError === "role" ? <ErrorNotice title="岗位或草案暂不可用" actions={<Button variant="secondary" asChild><Link href="/roles">返回目标岗位</Link></Button>}>请重新选择目标岗位；其他已保存内容不受影响。</ErrorNotice> : null}
    {!loading && loadError === "service" ? <ErrorNotice title="无法读取准备重点" actions={<Button variant="secondary" onClick={() => void load(recoveryId.current)}>重新读取</Button>}>{error ?? "服务暂时不可用，请稍后重试。"}</ErrorNotice> : null}
    {!loading && !loadError && role ? <>
      <div className="mt-4 grid items-start gap-x-10 gap-y-4 min-lg:grid-cols-[minmax(0,1fr)_minmax(0,380px)]">
      <Surface labelledBy="setup-options-heading" className="self-start">
      <SurfaceHead id="setup-options-heading" title="本次准备设置" note="先选产出与时长；下一步再核对数据范围与费用上限。" />
      <div className="grid min-w-0 gap-4 px-5 py-4 max-md:px-4">
      {receipt?.snapshot.followup_answers?.length ? <p className="m-0 border-l-2 border-l-action pl-3 text-12 leading-[1.6] text-ink-secondary" role="status">
        新版草案包含 {receipt.snapshot.followup_answers.length} 条经历补充。生成方案后可核对内容，再确认执行。
      </p> : null}
      <fieldset className={FIELDSET} disabled={saving || Boolean(receipt)}>
        <legend className={LEGEND}>需要哪些产出</legend><p className={HINT}>可多选，至少选择一项。</p>
        <div className={CHOICE_GRID}>{PREPARATION_OUTPUTS.map((item) => <label className={CHOICE} key={item.id}>
          <input className={CHOICE_INPUT} type="checkbox" checked={selected.includes(item.id)} onChange={() => changeDeliverable(item.id)} />
          <span className={CHOICE_TEXT}><strong className="text-13 font-(--weight-section) text-ink">{item.title}</strong><small className="text-12 leading-[1.45] text-ink-muted">{item.detail}</small></span></label>)}</div>
        {!selected.length ? <p className="m-0 mt-2 text-12 text-danger" role="alert">请至少选择一项产出。</p> : null}
      </fieldset>
      <fieldset className={`${FIELDSET} min-w-0`} disabled={saving || Boolean(receipt)}>
        <legend className={LEGEND}>本次任务时长上限</legend><p className={HINT}>单次任务的执行时间上限。</p>
        <div className={CHOICE_GRID}>{([600, 1200] as const).map((seconds) => <label className={CHOICE} key={seconds}>
          <input className={CHOICE_INPUT} type="radio" name="duration" checked={duration === seconds} onChange={() => {
            durationChosen.current = true; identity.current = null; setDuration(seconds); setError(null); remember(selected, seconds, null);
          }} /><span className={CHOICE_TEXT}><strong className="text-13 font-(--weight-section) text-ink">{seconds / 60} 分钟</strong><small className="text-12 leading-[1.45] text-ink-muted">{seconds === 600 ? "较短任务" : "较长任务"}</small></span></label>)}</div>
        {preferenceWarning ? <p className="m-0 text-12 text-ink-muted" role="status">默认时长读取失败，请确认当前选择。</p> : null}
      </fieldset>
      {receipt ? memory.length > 0 ? <p className="m-0 text-12 text-ink-muted">本次草案选用了 {memory.length} 条长期记忆。</p> : null :
        <PreparationMemory value={memory} disabled={saving} onChange={(refs) => {
          identity.current = null; setMemory(refs); setError(null); remember(selected, duration, null, refs);
        }} />}
      <p className="m-0 flex items-start gap-2 border-t border-line-quiet pt-4 text-12 leading-[1.6] text-ink-secondary"><Icon name="info" size={14} className="mt-1" />系统将结合个人背景、岗位要求与已选资料生成面试准备建议。下一步可审阅数据使用范围与费用上限，确认后才会执行。</p>
      {error ? <ErrorNotice title={stale ? "需要更新准备重点" : "方案生成未完成"}
        actions={needsSources ? <Button variant="secondary" asChild><Link href={sourcesHref}>查看岗位学习资料</Link></Button> : null}>{error}</ErrorNotice> : null}
      {receipt ? <p className="m-0 flex flex-wrap items-center gap-2 text-13 text-action" role="status"><Icon name="check" size={14} />草案已保存，尚未开始执行。
        <Link className="ml-auto" href={`/research/new?draftId=${encodeURIComponent(receipt.id)}`}>恢复此草案</Link></p> : null}
      </div>
      </Surface>
      <aside className="grid min-w-0 items-start gap-4 self-start min-lg:sticky min-lg:top-[calc(var(--topbar-height)+24px)] [overflow-wrap:anywhere]" aria-label="当前岗位与准备重点">
        <Surface labelledBy="setup-role-heading">
          <SurfaceHead id="setup-role-heading" title="目标岗位" action={<Link className="text-12 text-ink-secondary underline-offset-3 hover:text-action" href={`/roles/${encodeURIComponent(role.id)}`}>岗位对照</Link>} />
          <div className="grid min-w-0 gap-0.5 px-5 py-3 max-md:px-4"><strong className="text-14 font-(--weight-section) leading-snug [overflow-wrap:anywhere]">{role.title}</strong>{role.company ? <span className="text-12 text-ink-secondary">{role.company}</span> : null}</div>
          <div className="flex flex-wrap gap-x-4 gap-y-1 border-t border-line-quiet px-5 py-2 text-12 text-ink-secondary max-md:px-4"><Link href={profileHref}>查看个人背景</Link><Link href={sourcesHref}>岗位学习资料</Link></div>
          <details className="border-t border-line-quiet text-12 text-ink-muted [&>summary]:w-fit [&>summary]:cursor-pointer">
            <summary className="mx-5 my-2 max-md:mx-4">数据版本</summary>
            <p className="mx-5 mb-3 mt-0 max-md:mx-4">岗位版本 {role.revision} · 背景版本 {profileRevision}</p>
          </details>
        </Surface>
        <Surface labelledBy="setup-focus-heading">
          <SurfaceHead id="setup-focus-heading" title="本次准备重点" note={`共 ${focus.length} 条岗位要求`} />
          {focus.length ? <ul className="m-0 grid list-none gap-0 px-5 max-md:px-4">{focus.slice(0, 4).map((item) => <li key={item.line} className="grid min-w-0 grid-cols-1 gap-0.5 border-b border-line-quiet py-2.5 text-13 leading-normal text-ink-secondary last:border-b-0 [overflow-wrap:anywhere]">
            <span className="min-w-0">{item.text}</span>
            <small className="text-12 text-ink-muted">{item.selfReport === "has_experience" ? "已补充相关经历"
              : item.selfReport === "no_experience" ? "标记为暂未做过"
              : item.selfReport === "unsure" ? "标记为暂不确定"
              : item.status === "related_background" ? "个人背景有提及" : "个人背景待补充"}</small>
          </li>)}</ul> : <p className="mx-5 my-3 text-13 text-ink-muted max-md:mx-4">请先在目标岗位补充岗位要求。</p>}
        </Surface>
      </aside>
      </div>
    </> : null}
  </div>;
}
