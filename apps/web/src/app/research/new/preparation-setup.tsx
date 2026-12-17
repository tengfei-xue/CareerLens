"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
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
import { coverageLabel } from "../../../lib/role-coverage";
import { setupFocusFromContext, setupFocusFromReceipt, setupFocusPending } from "../../../lib/setup-focus";

const FLOW = "flex w-full min-w-0 flex-1 flex-col gap-4 *:min-w-0";
const FIELDSET = "m-0 min-w-0 border-0 p-0 disabled:opacity-60";
const LEGEND = "flex items-baseline gap-2 p-0 text-14 font-(--weight-section) text-ink";
const CHOICE_GRID = "mt-1 grid grid-cols-1";
const CHOICE = "flex min-w-0 cursor-pointer items-start gap-3 border-b border-line-quiet px-0 py-3 last:border-b-0 has-checked:text-ink hover:bg-surface-row max-md:min-h-(--touch-min) max-md:items-center";
const DURATION_CHOICE = "flex min-w-0 cursor-pointer items-center gap-3 rounded-control px-3 py-2.5 has-checked:bg-action-tint hover:bg-surface-row max-md:min-h-(--touch-min)";
const CHOICE_TEXT = "flex min-w-0 flex-1 flex-col gap-0.5";
const CHOICE_INPUT = "mt-0.5 size-4 flex-none accent-action";

function requestMessage(error: unknown): string {
  if (error instanceof RoleApiError || error instanceof ApiError) {
    if (error.code === "PREPARATION_MODEL_UNAVAILABLE") return "模型服务暂未就绪，准备草案与选择已保存。请稍后重试生成方案。";
    if (error.code === "NO_RELEVANT_PUBLISHED_SOURCE") return "暂时没有可引用的岗位资料。可以前往资料库查看可用于准备的内容，之后返回这份草案继续。";
    if (error.code === "PREPARATION_BACKGROUND_UNSUPPORTED") return "当前任务处理范围无法完整容纳这份个人背景。草案已保留，请先精简重复内容或稍后重试。";
    if (error.code === "MEMORY_REUSE_DISABLED") return "我的经历自动带入已关闭。请清除本次经历选择后重试，或前往我的经历重新开启。";
    if (error.code === "MEMORY_SELECTION_STALE") return "所选经历已经更新、失效或过期，请重新选择或清除选择后重试。";
    if (error.code === "MEMORY_SELECTION_BUDGET") return "所选经历的内容超出本次输入上限，请减少选择后重试。";
    if (error.status === 404) return "岗位或草案已不可用，请返回目标岗位重新选择。";
    if (error.status === 409) return "岗位、个人背景或草案版本已变化。请重新读取最新准备重点，原草案仍保留。";
    if (error.status === 422) return "这份设置暂时无法生成方案。草案和选择已保留，请检查后重试。";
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
  const [duration, setDuration] = useState<600 | 1200 | 1800>(600);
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
  const sourcesHref = role ? "/sources?" + new URLSearchParams({
    roleId: role.id, ...(receipt ? { draftId: receipt.id } : {}),
  }) : "/sources";
  /* 右栏和岗位详情页列的是同一批要求，必须用同一套判定和同一句说明；
     原来这里按数组下标取自述状态，还把「只提到一部分」当成已有对应，两页数字就对不上。 */
  const focus = receipt ? setupFocusFromReceipt(receipt) : context ? setupFocusFromContext(context) : [];
  const pendingBackground = setupFocusPending(focus).length > 0;

  function remember(choices: PreparationDeliverable[], seconds: 600 | 1200 | 1800, saved = receipt, refs = memory) {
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
      title="开始准备"
      /* 页面标题原本只有四个字，用户进来不知道这一页要做什么、为什么要选岗位。
         一句话说明这一步的产出，下面的岗位列表才有意义。 */
      note={!loading && loadError === "missing_role"
        ? "选定一个目标岗位后，系统会逐条对照你的经历，整理出这次要准备的内容和还需要补充的经历。"
        : "确认准备内容和时长后，系统会生成一版方案给你审阅；确认无误才开始执行。"}
      actions={!loading && loadError === "missing_role" && soleRole ? <Button asChild>
        <Link href={`/research/new?roleId=${encodeURIComponent(soleRole.id)}`}>用「{soleRole.title}」开始设置</Link>
      </Button> : !loading && !loadError && role ? <div className="flex flex-wrap items-center gap-2">
        {receipt || stale ? <Button variant="secondary" asChild>
          <Link href={`/research/new?roleId=${encodeURIComponent(role.id)}&new=1`}>修改设置</Link>
        </Button> : null}
        <Button type="button" disabled={!selected.length || saving || stale || !focus.length} onClick={() => void save()}>
          {saving ? <><span className="w-3 h-3 rounded-full border-2 border-current border-r-transparent animate-spin" aria-hidden="true" />正在生成方案…</> : receipt ? "继续生成方案" : "生成方案"}
        </Button>
      </div> : null} />
    {loading ? <LoadingRegion label="正在读取准备重点…" detail="已保存的草案将按原始版本恢复" /> : null}
    {!loading && loadError === "missing_role" ? <div className="flex min-w-0 flex-1 flex-col gap-4">
      <Surface labelledBy="setup-pick-role" className="min-w-0">
        <SurfaceHead id="setup-pick-role" title="选择一个目标岗位"
          action={activeRoles.length ? <Link className="inline-flex min-h-7 items-center text-12 font-(--weight-control) text-action-text underline-offset-3 hover:text-action-hover hover:underline" href="/roles">管理目标岗位</Link> : undefined} />
        {roleChoices === null ? <div className="py-4"><LoadingRegion label="正在读取目标岗位…" /></div> : null}
        {activeRoles.length ? <ul className="m-0 grid list-none p-0">
          {activeRoles.slice(0, showAllRoles ? undefined : 6).map((item) => <li key={item.id} className="border-b border-line-quiet last:border-b-0">
            <Link className="group flex min-w-0 items-center gap-x-3 py-3.5 no-underline hover:bg-surface-row" href={`/research/new?roleId=${encodeURIComponent(item.id)}`}>
              <strong className="min-w-0 truncate text-15 font-(--weight-control) text-ink group-hover:text-action-hover">{item.title}</strong>
              <span className="min-w-0 shrink-0 text-12 text-ink-muted">{[item.company, item.location].filter(Boolean).join(" · ") || "未填写公司与地点"}</span>
              {/* 整行可点时，行尾这句是给用户看的操作提示，不能是全行最弱的一处文字：
                  灰字会让「这一行可以选」看不出来。 */}
              <span aria-hidden="true" className="ms-auto flex-none text-13 font-(--weight-control) text-action-text group-hover:text-action-hover">选择 →</span>
            </Link>
          </li>)}
        </ul> : null}
        {activeRoles.length > 6 && !showAllRoles ? <div className="py-3"><Button variant="link" size="sm" type="button" onClick={() => setShowAllRoles(true)}>展开全部 {activeRoles.length} 个岗位</Button></div> : null}
      </Surface>
      {!activeRoles.length ? <div className="flex flex-wrap items-center gap-4">
        <Button asChild><Link href="/roles">添加目标岗位</Link></Button>
        <span className="text-12 text-ink-muted">保存岗位后即可开始。</span>
      </div> : null}
    </div> : null}
    {!loading && loadError === "profile" ? <EmptyState level={2} title="先完善个人背景" actions={<Button asChild><Link href={profileHref}>前往个人背景</Link></Button>}>保存个人经历后，系统就能整理与岗位相关的准备重点。</EmptyState> : null}
    {!loading && loadError === "role" ? <ErrorNotice title="岗位或草案暂不可用" actions={<Button variant="secondary" asChild><Link href="/roles">返回目标岗位</Link></Button>}>请重新选择目标岗位；其他已保存内容不受影响。</ErrorNotice> : null}
    {!loading && loadError === "service" ? <ErrorNotice title="无法读取准备重点" actions={<Button variant="secondary" onClick={() => void load(recoveryId.current)}>重新读取</Button>}>{error ?? "服务暂时不可用，请稍后重试。"}</ErrorNotice> : null}
    {!loading && !loadError && role ? <>
      <div className="grid min-w-0 items-start gap-x-10 gap-y-8 lg:grid-cols-[minmax(0,1fr)_288px]">
      <div className="flex min-w-0 flex-col gap-4">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <Link href={`/roles/${encodeURIComponent(role.id)}`} className="inline-flex min-h-7 min-w-0 items-center text-14 leading-[1.4] font-(--weight-section) text-ink underline-offset-3 hover:text-action-hover [overflow-wrap:anywhere]">{role.title}</Link>
        {role.company ? <span className="text-12 text-ink-muted">{role.company}</span> : null}
      </div>
      <Surface labelledBy="setup-options-heading" className="flex min-w-0 flex-col">
      <div className="flex min-w-0 flex-1 flex-col gap-4">
      {receipt?.snapshot.followup_answers?.length ? <p className="m-0 rounded-control bg-surface-row px-3 py-2.5 text-12 leading-[1.6] text-ink-secondary" role="status">
        新版草案包含 {receipt.snapshot.followup_answers.length} 条经历补充。生成方案后可核对内容，再确认执行。
      </p> : null}
      <div className="grid min-w-0 max-w-[640px] gap-y-5">
      {/* 锁定时两个 fieldset 一起变灰；只说「草案已保存」不足以解释，
          在这一组上方点明原因和出路，灰掉的控件才不显得像坏了。 */}
      {receipt ? <p className="m-0 text-12 leading-[1.6] text-ink-muted">这份草案已经保存，下面两项已锁定。要调整内容或时长，先点右上角「修改设置」。</p> : null}
      <fieldset className={`${FIELDSET} min-w-0`} disabled={saving || Boolean(receipt)}>
        <legend className={LEGEND}>需要准备的内容</legend>
        <div className={CHOICE_GRID}>{PREPARATION_OUTPUTS.map((item) => <label className={CHOICE} key={item.id}>
          <input className={CHOICE_INPUT} type="checkbox" checked={selected.includes(item.id)} onChange={() => changeDeliverable(item.id)} />
          <span className={CHOICE_TEXT}><strong className="text-13 font-(--weight-section) text-ink">{item.title}</strong><small className="text-12 leading-[1.45] text-ink-muted">{item.detail}</small></span></label>)}</div>
        {!selected.length ? <p className="m-0 mt-2 text-12 text-danger" role="alert">请至少选择一项内容。</p> : null}
      </fieldset>
      <fieldset className={`${FIELDSET} min-w-0`} disabled={saving || Boolean(receipt)}>
        <legend className={LEGEND}>本次任务时长上限</legend>
        <div className="mt-1 grid grid-cols-3 gap-2 max-md:grid-cols-1">{([600, 1200, 1800] as const).map((seconds) => <label className={DURATION_CHOICE} key={seconds}>
          <input className={CHOICE_INPUT} type="radio" name="duration" checked={duration === seconds} onChange={() => {
            durationChosen.current = true; identity.current = null; setDuration(seconds); setError(null); remember(selected, seconds, null);
          }} /><strong className="flex-none whitespace-nowrap text-13 font-(--weight-section) text-ink">{seconds / 60} 分钟</strong></label>)}</div>
        {preferenceWarning ? <p className="m-0 text-12 text-ink-muted" role="status">默认时长读取失败，请确认当前选择。</p> : null}
      </fieldset>
      </div>
      {receipt ? memory.length > 0 ? <p className="m-0 text-12 text-ink-muted">已带入 {memory.length} 条经历。</p> : null :
        <PreparationMemory value={memory} disabled={saving} onChange={(refs) => {
          identity.current = null; setMemory(refs); setError(null); remember(selected, duration, null, refs);
        }} />}
      </div>
      <div className="flex min-w-0 flex-col gap-3">
        {error ? <ErrorNotice title={stale ? "需要更新准备重点" : "方案生成未完成"}
          actions={needsSources ? <Button variant="secondary" asChild><Link href={sourcesHref}>查看岗位资料</Link></Button> : null}>{error}</ErrorNotice> : null}
        {/* 原因和出路已经写在设置区上方，这一行只保留保存结果本身，不重复出入口。
            蓝色在这个产品里只表示「可以点」，一句状态说明用蓝色会被当成链接；
            而且它原先紧贴上面的时长选项（0 间距），读起来像是选项的一部分。 */}
        {receipt ? <p className="m-0 mt-2 flex flex-wrap items-center gap-2 text-13 text-ink-secondary" role="status"><Icon name="check" size={14} className="text-success" />草案已保存，尚未开始执行。</p> : null}
        {stale ? <p className="m-0 text-12 text-warning">准备重点已更新，请先重新读取设置。</p> : null}
      </div>
      </Surface>
      </div>

        <aside className="flex min-w-0 flex-col gap-2 rounded-card bg-paper p-5" aria-labelledby="setup-focus-heading">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <h2 className="m-0 text-ink text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em]" id="setup-focus-heading">本次准备重点</h2>
          <span className="text-11 tabular-nums text-ink-muted">{focus.length} 条</span>
        </div>
        <ul className="m-0 grid list-none gap-0 p-0">
            {focus.map((item) => <li key={item.line} className="grid min-w-0 grid-cols-1 content-start gap-1 border-b border-line-quiet py-2.5 leading-[1.55] text-ink-secondary last:border-b-0 [overflow-wrap:anywhere]">
            <span className="flex min-w-0 items-baseline gap-2">
              <span className="flex-none text-11 tabular-nums text-ink-muted">{String(item.line).padStart(2, "0")}</span>
              <span className="min-w-0 text-12">{item.text}</span>
            </span>
            {/* 状态用颜色加文字一起表达，不能只靠颜色；措辞与岗位详情页逐条一致。 */}
            <small className={`flex items-center gap-1.5 pl-6 text-11 ${item.coverage === "covered" ? "text-ink-muted" : "text-ink-secondary"}`}>
              <span className={`size-1.5 flex-none rounded-full ${item.coverage === "covered" ? "bg-success" : "bg-warning"}`} aria-hidden="true" />
              {coverageLabel(item.coverage, item.selfReport, item.mentioned)}
            </small>
          </li>)}
        </ul>
        {pendingBackground ? <Link href={profileHref} className="mt-1 inline-flex min-h-7 w-fit items-center text-12 font-(--weight-control) text-action-text underline-offset-3 hover:text-action-hover hover:underline">补充个人背景</Link> : null}
      </aside>
      </div>
    </> : null}
  </div>;
}
