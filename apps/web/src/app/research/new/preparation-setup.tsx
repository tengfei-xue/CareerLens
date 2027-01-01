"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowRight, Calendar, Check, CheckCircle2, ChevronDown, CircleAlert, FileClock, Search,
} from "lucide-react";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "../../../components/ui/shadcn/dialog";
import { BTN_GHOST, BTN_PRIMARY, SAAS_INPUT } from "../../../components/ui/saas-surface";
import { cn } from "../../../components/ui/lib/utils";
import PreparationMemory from "../../../components/research/preparation-memory";
import { fetchProfile } from "../../../lib/profile-api";
import { fetchSavedResources } from "../../../lib/saved-resources-api";
import {
  draftDateLabel, filterPreparationRoles, matchingPreset, PREPARATION_PRESETS, presetSettings,
} from "../../../lib/preparation-start";
import type { PreparationFields } from "../../../lib/preparation-setup";
import { ApiError, convertPreparationPlan } from "../../../lib/research-api";
import {
  fetchPreparationDrafts, PreparationPlanError, RoleApiError, type PreparationDraftSummary, type RoleRecord,
} from "../../../lib/roles-api";
import { usePreparationDraft, type PreparationRoute } from "./use-preparation-draft";
import { recordTask } from "../../../lib/task-ledger";
import { saveSessionProfilePlanId } from "../../../lib/task-session";

const FOCUS_RING = "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";
const PLACEHOLDER = "留空则按岗位要求全面准备；也可以写下你的顾虑，例如：重点帮我演练高并发缓存一致性、或下周二一面更偏项目深挖…";

function roleInitial(role: Pick<RoleRecord, "title" | "company">): string {
  return Array.from(role.company?.trim() || role.title.trim())[0] ?? "岗";
}

function requestMessage(error: unknown): string {
  // Locally detected mismatches already carry a specific, user-facing reason;
  // showing the connection fallback for them sent people looking at the wrong thing.
  if (error instanceof PreparationPlanError) return error.message;
  if (error instanceof RoleApiError || error instanceof ApiError) {
    if (error.code === "PREPARATION_MODEL_UNAVAILABLE") return "草案已保存。请在模型配置中核对面试模型策略，或使用已有资料。";
    if (error.code === "NO_RELEVANT_PUBLISHED_SOURCE") return "暂时没有可引用的岗位资料。草案已保存，可前往资料库补充后重试。";
    if (error.code === "PREPARATION_BACKGROUND_UNSUPPORTED") return "当前任务无法完整容纳这份个人背景。草案已保留，请先精简重复内容或稍后重试。";
    if (error.code === "MEMORY_SELECTION_BUDGET") return "已选经历总长度超出上限，请减少选择。";
    if (error.code === "MEMORY_SELECTION_STALE") return "所选经历已更新或失效，请重新选择或清除后再试。";
    if (error.code === "MEMORY_REUSE_DISABLED") return "经历带入已关闭，请开启后重试，或清除所选经历。";
    if (error.code === "PREPARATION_BINDING_INVALID") return "这份草案的准备记录与当前岗位不一致，暂时无法生成方案。请回到准备开始页重新保存草案后再试。";
    if (error.code === "PREPARATION_REQUEST_ID_CONFLICT" || error.code === "PREPARATION_PLAN_CONFLICT") return "这次设置与已保存的草案冲突，请重新读取后再试。";
    if (error.status === 404) return "岗位或草案已不可用，请重新选择目标岗位。";
    if (error.status === 409) return "岗位、个人背景或草案版本已变化，请重新读取后再试。";
    if (error.status === 422) return "这份设置暂时无法生成方案，请检查后重试。";
  }
  return "暂时无法连接准备服务，请稍后重试。";
}

export default function PreparationSetup(route: PreparationRoute) {
  const router = useRouter();
  const [drafts, setDrafts] = useState<PreparationDraftSummary[]>([]);
  const [dateOpen, setDateOpen] = useState(false);
  const [roleModalOpen, setRoleModalOpen] = useState(false);
  const [roleQuery, setRoleQuery] = useState("");
  const [profileCount, setProfileCount] = useState<number | null>(null);
  const [resourceCount, setResourceCount] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [needsSources, setNeedsSources] = useState(false);
  const [modelUnavailable, setModelUnavailable] = useState(false);
  const [busyAction, setBusyAction] = useState<"draft" | "generate" | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [draftBarHidden, setDraftBarHidden] = useState(false);
  const busy = useRef(false);
  const mounted = useRef(true);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const showToast = useCallback((message: string) => {
    setToast(message);
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), 3000);
  }, []);

  const {
    roles, context, selectedId, role, original, receipt, fields, savedFocus, allowMemory, backgroundEnabled,
    followupCount, profileMissing, stale, loading, loadError, load, edit, rebase, ensureDraft,
  } = usePreparationDraft(route, showToast);
  const { notes, interviewDate, memory } = fields;
  const preset = matchingPreset(fields);

  useEffect(() => {
    mounted.current = true;
    let active = true;
    void fetchPreparationDrafts().then((result) => {
      if (active) setDrafts(result);
    }).catch(() => { if (active) showToast("最近草案暂时无法读取，可继续设置当前岗位。"); });
    void fetchProfile().then((profile) => {
      const content = profile.content;
      if (active) setProfileCount(content ? content.work.length + content.projects.length + content.learning.length : null);
    }).catch(() => {});
    void fetchSavedResources({ limit: 1 }).then((page) => {
      if (active) setResourceCount(page.total);
    }).catch(() => {});
    return () => {
      active = false;
      mounted.current = false;
      if (toastTimer.current) clearTimeout(toastTimer.current);
    };
  }, [showToast]);

  const unmetCount = context?.comparison.summary.not_mentioned_count ?? null;
  const latestDraft = drafts.find((item) => item.id !== original?.id && item.id !== route.draftId) ?? null;
  const visibleRoles = filterPreparationRoles(roles, roleQuery);
  const disabled = loading || busyAction !== null || !role || !context || profileMissing || stale;

  function change(changes: Partial<PreparationFields>) {
    edit(changes);
    setError(null);
    setNeedsSources(false);
    setModelUnavailable(false);
  }

  async function submit(action: "draft" | "generate", useModel = true) {
    if (busy.current || disabled) return;
    busy.current = true;
    setBusyAction(action);
    setError(null);
    setNeedsSources(false);
    setModelUnavailable(false);
    try {
      const saved = await ensureDraft();
      if (!saved || !mounted.current) return;
      if (action === "draft") {
        showToast("已保存，可在准备记录中管理");
        return;
      }
      const plan = await convertPreparationPlan(saved.id, saved.digest, useModel);
      if (!mounted.current) return;
      saveSessionProfilePlanId(plan.task_id);
      recordTask({ taskId: plan.task_id, kind: "plan", goal: plan.snapshot.request.goal });
      router.push(`/research/${encodeURIComponent(plan.task_id)}`);
    } catch (cause) {
      if (mounted.current) {
        setError(requestMessage(cause));
        setModelUnavailable(cause instanceof ApiError && cause.code === "PREPARATION_MODEL_UNAVAILABLE");
        setNeedsSources(cause instanceof ApiError && cause.code === "NO_RELEVANT_PUBLISHED_SOURCE");
      }
    } finally {
      busy.current = false;
      if (mounted.current) setBusyAction(null);
    }
  }

  return (
    <div className="w-full min-w-0 flex-1 space-y-5">
      <header className="space-y-1.5 px-0.5">
        <h1 className="m-0 text-[24px] leading-tight font-semibold tracking-[-0.025em] text-slate-900">开始新的准备</h1>
        <p className="m-0 text-[14px] leading-[1.55] text-slate-500">选择目标岗位和这次想重点准备的内容。</p>
      </header>

      {latestDraft && !draftBarHidden ? (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-900/[0.08] bg-white px-4 py-2.5 text-[13px] shadow-[0_1px_2px_rgba(15,23,42,0.03)]">
          <div className="flex min-w-0 items-center gap-2 text-slate-600">
            <FileClock className="size-4 shrink-0 text-slate-400" aria-hidden="true" />
            <span className="min-w-0 truncate">上次未完成的草案：<strong className="font-medium text-slate-900">{latestDraft.role_company ? `${latestDraft.role_company} · ` : ""}{latestDraft.role_title}</strong><span className="ml-1 tabular-nums text-slate-400">{draftDateLabel(latestDraft.created_at)}</span></span>
          </div>
          <div className="flex shrink-0 items-center gap-3">
            <Link href={`/research/new?draftId=${encodeURIComponent(latestDraft.id)}`} className={cn("rounded px-1 py-1 font-medium whitespace-nowrap text-[#0066ff] no-underline hover:underline", FOCUS_RING)}>继续填写</Link>
            <button type="button" onClick={() => { setDraftBarHidden(true); showToast("已从本页收起；原草案仍保留在准备记录中。"); }} className={cn("cursor-pointer rounded border-0 bg-transparent px-1 py-1 whitespace-nowrap text-slate-400 hover:text-slate-700", FOCUS_RING)}>收起</button>
          </div>
        </div>
      ) : null}

      {loadError != null ? (
        <div className="flex items-center justify-between gap-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-[13px] text-red-700" role="alert">
          <span>{requestMessage(loadError)}</span>
          <button type="button" className={cn("shrink-0 rounded px-2 py-1 font-medium hover:bg-red-100", FOCUS_RING)} onClick={() => void load()}>重新读取</button>
        </div>
      ) : null}

      <section className="overflow-hidden rounded-[16px] bg-white shadow-[0_2px_6px_rgba(15,23,42,0.03),0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.06)]" aria-label="准备启动台">
        <fieldset className="m-0 min-w-0 border-0 p-0" disabled={loading || busyAction !== null}>
          <div className="space-y-3.5 p-6 sm:p-7">
            <div className="flex items-center justify-between"><span className="text-[13px] font-semibold text-slate-900">目标岗位</span></div>
            {loading && !role ? (
              <div className="h-[70px] animate-pulse rounded-xl border border-slate-900/[0.07] bg-[#fafbfc]" role="status"><span className="sr-only">正在读取目标岗位</span></div>
            ) : role ? (
              <button type="button" onClick={() => { setRoleQuery(""); setRoleModalOpen(true); }} className={cn("flex w-full cursor-pointer items-center justify-between gap-3 rounded-xl border border-slate-900/10 bg-[#fafbfc] px-4 py-3.5 text-left transition-[background,border-color] hover:border-slate-900/[0.18] hover:bg-[#f4f7fb]", FOCUS_RING)} aria-haspopup="dialog">
                <span className="flex min-w-0 items-center gap-3.5">
                  <span className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-[14px] font-semibold text-[#0066ff]">{roleInitial(role)}</span>
                  <span className="min-w-0">
                    <span className="flex flex-wrap items-center gap-2">
                      <span className="truncate text-[15px] font-semibold text-slate-900">{role.title}</span>
                      <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium whitespace-nowrap text-slate-600">{receipt ? "有未完成草案" : context ? "已完成岗位匹配" : "待读取岗位匹配"}</span>
                    </span>
                    <span className="mt-0.5 block truncate text-[12.5px] text-slate-500">{[role.company, role.location, unmetCount !== null ? unmetCount > 0 ? `${unmetCount} 项要求待多准备` : "岗位要求已完成对照" : null].filter(Boolean).join(" · ")}</span>
                  </span>
                </span>
                <span className="flex shrink-0 items-center gap-1 text-[12.5px] font-medium whitespace-nowrap text-slate-500">切换<ChevronDown className="size-4" aria-hidden="true" /></span>
              </button>
            ) : (
              <div className="rounded-xl border border-dashed border-slate-900/[0.14] bg-[#fafbfc] px-5 py-6 text-center">
                <p className="m-0 text-[14px] font-medium text-slate-700">{roles.length ? "请选择一个目标岗位" : "还没有目标岗位"}</p>
                <p className="m-0 mt-1 text-[12.5px] text-slate-500">{roles.length ? "选择后自动读取岗位要求与你的背景对照。" : "先保存一个真实岗位，再开始准备。"}</p>
                {roles.length ? (
                  <button type="button" onClick={() => setRoleModalOpen(true)} className={cn(BTN_PRIMARY, "mt-4 h-9 px-4 text-[13px] font-medium", FOCUS_RING)}>选择目标岗位</button>
                ) : <Link href="/roles" className={cn(BTN_PRIMARY, "mt-4 h-9 px-4 text-[13px] font-medium no-underline", FOCUS_RING)}>前往目标岗位<ArrowRight className="size-3.5" /></Link>}
              </div>
            )}

            {profileMissing ? (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200/80 bg-amber-50/85 px-3.5 py-2.5 text-[12.5px] text-amber-900">
                <span className="inline-flex items-center gap-2"><CircleAlert className="size-4 shrink-0 text-amber-600" />尚未建立个人背景，补充后才能生成匹配方案。</span>
                <Link href="/profile" className={cn("rounded px-1 py-1 font-semibold whitespace-nowrap text-amber-900 underline underline-offset-4", FOCUS_RING)}>去补充背景</Link>
              </div>
            ) : role && context ? (
              <div className="flex flex-wrap items-center justify-between gap-3 pt-1 text-[12.5px]">
                <div className="flex flex-wrap items-center gap-2 text-slate-500">
                  <CheckCircle2 className="size-3.5 shrink-0 text-emerald-500" aria-hidden="true" />
                  <span>{allowMemory ? "个人背景已保存" : "此草案跳过个人背景"}{stale ? <strong className="font-medium text-amber-600">（有新版）</strong> : null}{allowMemory && profileCount !== null ? <> · <strong className="font-medium tabular-nums text-slate-700">{profileCount}</strong> 段经历</> : null}{resourceCount !== null ? <> · <strong className="font-medium tabular-nums text-slate-700">{resourceCount}</strong> 份收藏资料</> : null}</span>
                </div>
                {stale ? <button type="button" onClick={rebase} className={cn("cursor-pointer rounded px-1 py-1 font-medium text-amber-700 underline underline-offset-2 hover:text-amber-900", FOCUS_RING)}>使用新版岗位和背景</button> : null}
              </div>
            ) : null}
            {role && context && allowMemory && backgroundEnabled === true ? (
              <PreparationMemory value={memory} disabled={loading || busyAction !== null} onChange={(next) => change({ memory: next })} />
            ) : allowMemory && memory.length ? (
              <p className="m-0 text-[13px] text-slate-600">草案已选 {memory.length} 条经历。<button type="button" className={cn("text-blue-600", FOCUS_RING)} onClick={() => change({ memory: [] })}>清除</button></p>
            ) : null}
          </div>

          <div className="border-t border-slate-900/[0.06]" />
          <div className="space-y-4 p-6 sm:p-7">
            <div className="flex flex-wrap items-baseline justify-between gap-3">
              <label htmlFor="focus-input" className="text-[13px] font-semibold text-slate-900">这次想重点准备什么 <span className="ml-1 font-normal text-slate-400">选填</span></label>
              {savedFocus && !notes.trim() ? (
                <button type="button" disabled={busyAction !== null} className="cursor-pointer text-[13px] font-medium text-blue-700 hover:underline"
                  onClick={() => {
                    if (savedFocus.length > 1000) { showToast("常用准备重点超过 1000 字，请先在偏好设置中精简。"); return; }
                    change({ notes: savedFocus });
                  }}>填入常用重点</button>
              ) : null}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {PREPARATION_PRESETS.map((item) => (
                <button key={item.id} type="button" aria-pressed={preset === item.id} disabled={!role || busyAction !== null} onClick={() => change(presetSettings(item.id))} className={cn("h-8 cursor-pointer rounded-full border px-3 text-[12.5px] font-medium whitespace-nowrap transition-[background,border-color,color] disabled:cursor-not-allowed disabled:opacity-45", preset === item.id ? "border-[#0066ff]/35 bg-[#eff6ff] font-semibold text-[#0058db]" : "border-slate-900/10 bg-white text-slate-600 hover:border-slate-900/[0.22] hover:bg-[#f8fafc] hover:text-slate-900", FOCUS_RING)}>{item.label}</button>
              ))}
            </div>
            <textarea id="focus-input" value={notes} maxLength={1000} onChange={(event) => change({ notes: event.target.value })} placeholder={PLACEHOLDER} className={cn(SAAS_INPUT, "min-h-[98px] resize-y rounded-xl px-[15px] py-[13px] text-[14px] leading-[1.65]")} />
            <div className="flex flex-wrap items-center gap-3 pt-1 text-[13px]">
              <span className="inline-flex items-center gap-1.5 text-slate-500"><Calendar className="size-3.5 text-slate-400" aria-hidden="true" />面试时间<span className="font-normal text-slate-400">选填</span></span>
              {!dateOpen && !interviewDate ? <button type="button" onClick={() => setDateOpen(true)} className={cn("cursor-pointer rounded border-0 bg-transparent px-1 py-1 text-[12.5px] font-medium text-[#0066ff] hover:underline", FOCUS_RING)}>暂未确定，点击设定</button> : (
                <span className="inline-flex items-center gap-2">
                  <input type="date" aria-label="面试时间" value={interviewDate} onChange={(event) => change({ interviewDate: event.target.value })} className={cn(SAAS_INPUT, "h-8 w-auto rounded-lg px-2.5 text-[12.5px] tabular-nums")} />
                  <button type="button" onClick={() => { setDateOpen(false); change({ interviewDate: "" }); }} className={cn("cursor-pointer rounded border-0 bg-transparent px-1 py-1 text-[12px] text-slate-400 hover:text-slate-700", FOCUS_RING)}>清除</button>
                </span>
              )}
            </div>
            {followupCount ? <p className="m-0 text-[13px] text-slate-600">已保留这份草案中的 {followupCount} 条经历补充。</p>
              : original?.snapshot.followup_answers?.length ? <p className="m-0 text-[13px] text-amber-700">追问与当前岗位版本无法匹配，回答仅保留在原草案。</p> : null}
            {preset === null ? <p className="m-0 text-[13px] text-slate-600">沿用原草案的 {fields.deliverables.length} 项成果和 {fields.timeBudgetSeconds / 60} 分钟上限。</p> : null}
          </div>
        </fieldset>

        {error ? (
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-red-100 bg-red-50/70 px-6 py-3 text-[12.5px] text-red-700 sm:px-7" role="alert">
            <span>{error}</span>{needsSources && role ? <Link href={`/sources?roleId=${encodeURIComponent(role.id)}${receipt ? `&draftId=${encodeURIComponent(receipt.id)}` : ""}`} className="shrink-0 font-medium underline underline-offset-2">查看岗位资料</Link> : null}
            {modelUnavailable && receipt ? (
              <button type="button" disabled={disabled} onClick={() => void submit("generate", false)}
                className={cn("cursor-pointer font-medium underline underline-offset-2", FOCUS_RING)}>
                仅用已有资料生成基础方案
              </button>
            ) : null}
          </div>
        ) : null}
        <div className="flex flex-col justify-between gap-3 border-t border-slate-900/[0.06] bg-[#fafbfc] px-6 py-4 sm:flex-row sm:items-center sm:px-7">
          <p className="m-0 text-[12.5px] leading-[1.55] text-slate-500">生成后可先审阅方案，再确认执行。</p>
          <div className="flex shrink-0 items-center gap-2.5">
            <button type="button" disabled={disabled} onClick={() => void submit("draft")} className={cn(BTN_GHOST, "h-10 px-4 text-[13px] font-medium", FOCUS_RING)}>{busyAction === "draft" ? "正在保存…" : "存为草案"}</button>
            <button type="button" disabled={disabled} onClick={() => void submit("generate")} className={cn(BTN_PRIMARY, "h-10 px-5 text-[13px] font-medium", FOCUS_RING)}>
              {busyAction === "generate" ? <><span className="size-3.5 animate-spin rounded-full border-2 border-current border-r-transparent" aria-hidden="true" />正在生成…</> : <>生成准备方案<ArrowRight className="size-4" aria-hidden="true" /></>}
            </button>
          </div>
        </div>
      </section>
      {disabled && !loading && !error && (stale || profileMissing) ? <p className="m-0 px-1 text-[12px] leading-[1.6] text-slate-500">{stale ? "岗位或背景已更新，请先基于新版重新设置。" : "补充个人背景后即可保存并生成方案。"}</p> : null}

      <Dialog open={roleModalOpen} onOpenChange={setRoleModalOpen}>
        <DialogContent className="max-h-[calc(100dvh-48px)] max-w-[540px] gap-4 overflow-y-auto rounded-[16px] p-6 shadow-[0_24px_52px_-12px_rgba(15,23,42,0.22),0_0_0_1px_rgba(15,23,42,0.07)]" aria-describedby="role-picker-description">
          <DialogTitle className="pr-8 text-[16.5px] font-semibold text-slate-900">选择目标岗位</DialogTitle>
          <DialogDescription id="role-picker-description" className="sr-only">搜索并选择一个已保存的目标岗位。</DialogDescription>
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-3.5 size-4 -translate-y-1/2 text-slate-400" aria-hidden="true" />
            <input type="search" autoFocus value={roleQuery} onChange={(event) => setRoleQuery(event.target.value)} placeholder="搜索岗位或公司…" aria-label="搜索岗位或公司" className={cn(SAAS_INPUT, "h-10 pr-3.5 pl-10")} />
          </div>
          <div className="max-h-[300px] divide-y divide-slate-900/[0.06] overflow-y-auto rounded-xl border border-slate-900/[0.07]">
            {visibleRoles.map((item) => (
              <button key={item.id} type="button" onClick={() => { setRoleModalOpen(false); if (item.id !== selectedId) router.replace(`/research/new?roleId=${encodeURIComponent(item.id)}`, { scroll: false }); }} className={cn("flex w-full cursor-pointer items-center justify-between gap-3 border-0 px-4 py-3.5 text-left transition-colors hover:bg-slate-50", item.id === selectedId ? "bg-blue-50/60" : "bg-white", FOCUS_RING)}>
                <span className="flex min-w-0 items-center gap-3">
                  <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-slate-100 text-[13px] font-semibold text-slate-700">{roleInitial(item)}</span>
                  <span className="min-w-0"><span className="block truncate text-[14px] font-semibold text-slate-900">{item.title}</span><span className="mt-0.5 block truncate text-[12px] text-slate-500">{[item.company, item.location].filter(Boolean).join(" · ") || "未填写公司与城市"}{drafts.some((draft) => draft.role_id === item.id) ? " · 有未完成草案" : ""}</span></span>
                </span>
                {item.id === selectedId ? <Check className="size-4 shrink-0 text-[#0066ff]" aria-hidden="true" /> : null}
              </button>
            ))}
            {!visibleRoles.length ? <div className="py-10 text-center text-[13px] text-slate-400">没有匹配的岗位</div> : null}
          </div>
          <div className="flex items-center justify-end pt-1"><button type="button" onClick={() => setRoleModalOpen(false)} className={cn(BTN_GHOST, "h-9 px-4 text-[13px] font-medium", FOCUS_RING)}>关闭</button></div>
        </DialogContent>
      </Dialog>

      {toast ? <div className="pointer-events-none fixed inset-x-0 bottom-6 z-[80] flex justify-center px-4" role="status" aria-live="polite"><div className="rounded-[9px] bg-[#0f172a] px-4 py-2.5 text-center text-[12.5px] font-medium text-white shadow-[0_10px_26px_rgba(15,23,42,0.22)]">{toast}</div></div> : null}
    </div>
  );
}
