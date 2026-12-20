"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  Briefcase,
  Check,
  CheckCircle2,
  ChevronRight,
  ClockArrowUp,
  Flame,
  Gauge,
  Grid3x3,
  LayoutDashboard,
  ListPlus,
  Plus,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  UserPen,
  X,
} from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_GHOST, BTN_PRIMARY, SURFACE_CARD } from "../ui/saas-surface";
import { fetchJobIntent, fetchRoles, type JobIntentSuggestion, type RoleRecord } from "../../lib/roles-api";
import { fetchRoleProfileComparison } from "../../lib/roles-api";
import { fetchDiagnosticSessions, type DiagnosticSummary } from "../../lib/diagnostic-api";
import { addScheduleItem, changeScheduleItem, fetchSchedule, ScheduleApiError, type Schedule } from "../../lib/preparation-schedule-api";
import { retryAfterSessionRace } from "../../lib/session-retry";
import { boardColumnOf, readBoard, type BoardColumn } from "../../lib/role-board-store";
import { practiceTitle } from "../../lib/role-view";
import {
  diagnosticGaps,
  diagnosticsKpis,
  dimensionLabel,
  dimensionSummaries,
  gapActionAdvice,
  nextStepAdvice,
  priorityRoles,
  roleDisplayLabels,
  roleDiagnostic,
  snapshotDelta,
  type CellLevel,
  type DiagnosticGap,
  type DiagnosticSnapshot,
  type RoleDiagnostic,
} from "../../lib/diagnostics-aggregate";
import { appendSnapshot, readSnapshots } from "../../lib/diagnostics-snapshots";
import { DimensionChart, TrendChart } from "./diagnostic-charts";
import DiagnosticEvidenceDrawer, { type CellSelection } from "./diagnostic-evidence-drawer";
import DiagnosticToast, { type DiagnosticToastState } from "./diagnostic-toast";

type Tab = "overview" | "matrix" | "history";
type Scope = "all" | "关注中" | "准备中" | "已就绪";
type GapFilter = "all" | "high" | "todo" | "added";

/* 单岗位分析记录的状态文案：这一页只做入口，真正的审阅与执行在 /diagnostics/[sessionId]。 */
const SESSION_STATE_LABEL: Record<DiagnosticSummary["state"], { label: string; className: string }> = {
  draft: { label: "待审阅", className: "bg-amber-50 text-amber-700 ring-amber-600/20" },
  reviewed: { label: "已审阅，待确认", className: "bg-amber-50 text-amber-700 ring-amber-600/20" },
  confirmed: { label: "已确认，待执行", className: "bg-slate-100 text-slate-600 ring-slate-900/[0.06]" },
  executed: { label: "分析完成", className: "bg-emerald-50 text-emerald-700 ring-emerald-600/15" },
};

function sessionActionLabel(state: DiagnosticSummary["state"]): string {
  if (state === "executed") return "查看结果";
  if (state === "confirmed") return "继续分析";
  return "继续审阅";
}

const SCOPES: Array<{ key: Scope; label: string }> = [
  { key: "all", label: "全部目标" },
  { key: "关注中", label: "关注中" },
  { key: "准备中", label: "准备中" },
  { key: "已就绪", label: "已就绪" },
];

const CELL_META: Record<CellLevel, { label: string; className: string; dot: string }> = {
  strong: { label: "强命中", className: "bg-emerald-50 text-emerald-700 ring-emerald-600/15", dot: "bg-emerald-500" },
  partial: { label: "基本匹配", className: "bg-blue-50 text-[#0066ff] ring-blue-600/15", dot: "bg-[#0066ff]" },
  gap: { label: "待补充", className: "bg-amber-50 text-amber-700 ring-amber-600/20", dot: "bg-amber-500" },
  na: { label: "未要求", className: "bg-slate-50 text-slate-400 ring-slate-900/[0.05]", dot: "bg-slate-300" },
};

function scorePillClass(score: number): string {
  if (score >= 88) return "bg-emerald-50 text-emerald-700 ring-emerald-600/20";
  if (score >= 80) return "bg-blue-50 text-[#0066ff] ring-blue-600/15";
  return "bg-amber-50 text-amber-700 ring-amber-600/20";
}

const TIME = new Intl.DateTimeFormat("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
const DATE = new Intl.DateTimeFormat("zh-CN", { month: "numeric", day: "numeric" });

export default function DiagnosticsWorkspace() {
  const [tab, setTab] = useState<Tab>("overview");
  const [scope, setScope] = useState<Scope>("all");
  const [gapFilter, setGapFilter] = useState<GapFilter>("all");

  const [roles, setRoles] = useState<RoleRecord[] | null>(null);
  const [rolesError, setRolesError] = useState<string | null>(null);
  const [intent, setIntent] = useState<JobIntentSuggestion | null>(null);
  const [board, setBoard] = useState<Record<string, BoardColumn>>({});
  const [diagnostics, setDiagnostics] = useState<Record<string, RoleDiagnostic>>({});
  const [loadingComparisons, setLoadingComparisons] = useState(false);
  const [comparisonError, setComparisonError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const [matrixRoleIds, setMatrixRoleIds] = useState<string[]>([]);
  const [selection, setSelection] = useState<CellSelection | null>(null);
  const [addedGapKeys, setAddedGapKeys] = useState<Set<string>>(() => new Set());
  /* 已加入的短板对应每日安排里的哪一条：取消时按 id 真实移除，而不是只改界面。 */
  const [addedItemIds, setAddedItemIds] = useState<Record<string, string>>({});
  const [busyGapKey, setBusyGapKey] = useState<string | null>(null);
  const [sessionsOpen, setSessionsOpen] = useState(false);
  const [snapshots, setSnapshots] = useState<DiagnosticSnapshot[]>([]);
  const [sessions, setSessions] = useState<DiagnosticSummary[] | null>(null);
  const [sessionsError, setSessionsError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const [toast, setToast] = useState<DiagnosticToastState | null>(null);
  const [rerunning, setRerunning] = useState(false);
  const scheduleRef = useRef<Schedule | null>(null);

  const showToast = useCallback((message: string, undo: (() => void) | null = null) => {
    setToast({ key: Date.now(), message, undo });
  }, []);

  /* 岗位列表、求职方向与本机看板状态：都是真实数据源，读不到就如实说明。 */
  useEffect(() => {
    let active = true;
    setRolesError(null);
    void (async () => {
      const [rolesResult, intentResult] = await Promise.allSettled([
        retryAfterSessionRace(() => fetchRoles(false)),
        retryAfterSessionRace(fetchJobIntent),
      ]);
      if (!active) return;
      if (rolesResult.status === "fulfilled") setRoles(rolesResult.value);
      else { setRoles([]); setRolesError("暂时无法读取目标岗位，请检查服务连接后重试。"); }
      setIntent(intentResult.status === "fulfilled" ? intentResult.value : null);
    })();
    setBoard(readBoard());
    setSnapshots(readSnapshots());
    return () => { active = false; };
  }, [reloadToken]);

  /* 单岗位分析记录：真实的 /v1/diagnostics 会话列表，入口不能因为这页重做而消失。 */
  useEffect(() => {
    let active = true;
    setSessionsError(null);
    void (async () => {
      try {
        const list = await retryAfterSessionRace(() => fetchDiagnosticSessions(0));
        if (active) setSessions(list.items);
      } catch {
        if (active) { setSessions([]); setSessionsError("暂时无法读取单岗位分析记录。"); }
      }
    })();
    return () => { active = false; };
  }, [reloadToken]);

  /* 每个已保存岗位的真实对照结果：后端没有跨岗位聚合接口，这里逐个读回来再在前端聚合。 */
  useEffect(() => {
    if (!roles?.length) { setDiagnostics({}); return; }
    let active = true;
    const controller = new AbortController();
    setLoadingComparisons(true);
    setComparisonError(null);
    void (async () => {
      const results = await Promise.allSettled(roles.map((role) => retryAfterSessionRace(() => fetchRoleProfileComparison(role.id))));
      if (!active) return;
      const next: Record<string, RoleDiagnostic> = {};
      let failed = 0;
      roles.forEach((role, index) => {
        const result = results[index]!;
        if (result.status === "fulfilled") {
          next[role.id] = roleDiagnostic({
            roleId: role.id,
            title: role.title,
            company: role.company,
            location: role.location,
            status: boardColumnOf(board, role.id),
            requirements: result.value.requirements,
            comparison: "ready",
          });
        } else {
          failed += 1;
          next[role.id] = roleDiagnostic({
            roleId: role.id, title: role.title, company: role.company, location: role.location,
            status: boardColumnOf(board, role.id), requirements: [], comparison: "failed",
          });
        }
      });
      setDiagnostics(next);
      setLoadingComparisons(false);
      if (failed) setComparisonError(`${failed} 个岗位的对照结果暂时读不到，其余岗位的诊断不受影响。`);
    })();
    return () => { active = false; controller.abort(); };
  }, [roles, board, reloadToken]);

  const allRoles = useMemo(() => Object.values(diagnostics), [diagnostics]);
  const scopedRoles = useMemo(
    () => (scope === "all" ? allRoles : allRoles.filter((role) => role.status === scope)),
    [allRoles, scope],
  );
  const summaries = useMemo(() => dimensionSummaries(scopedRoles), [scopedRoles]);
  const gaps = useMemo(() => diagnosticGaps(scopedRoles), [scopedRoles]);
  const kpis = useMemo(() => diagnosticsKpis(scopedRoles), [scopedRoles]);
  const topRoles = useMemo(() => priorityRoles(scopedRoles), [scopedRoles]);
  const highRoiGaps = useMemo(() => gaps.filter((gap) => gap.priority === "high"), [gaps]);
  const shownGaps = useMemo(() => {
    if (gapFilter === "high") return highRoiGaps;
    if (gapFilter === "todo") return gaps.filter((gap) => !addedGapKeys.has(gap.key));
    if (gapFilter === "added") return gaps.filter((gap) => addedGapKeys.has(gap.key));
    return gaps;
  }, [gaps, highRoiGaps, gapFilter, addedGapKeys]);
  const remainingGaps = useMemo(() => gaps.filter((gap) => !addedGapKeys.has(gap.key)).length, [gaps, addedGapKeys]);
  /* 已排入每日安排的条数按维度聚合，柱状图顶部的「待补 · 已排」随之实时变化。 */
  const scheduledByDimension = useMemo(() => {
    const counts = new Map<string, number>();
    for (const gap of gaps) {
      if (!addedGapKeys.has(gap.key)) continue;
      counts.set(gap.dimension, (counts.get(gap.dimension) ?? 0) + 1);
    }
    return counts;
  }, [gaps, addedGapKeys]);

  /* 矩阵默认对比当前范围内有对照结果的岗位。 */
  useEffect(() => {
    setMatrixRoleIds((current) => {
      const available = scopedRoles.filter((role) => role.comparison === "ready").map((role) => role.roleId);
      const kept = current.filter((id) => available.includes(id));
      return kept.length >= 2 ? kept : available.slice(0, 5);
    });
  }, [scopedRoles]);

  const matrixRoles = useMemo(
    () => matrixRoleIds.map((id) => allRoles.find((role) => role.roleId === id)).filter((role): role is RoleDiagnostic => Boolean(role)),
    [matrixRoleIds, allRoles],
  );
  const roleLabels = useMemo(() => roleDisplayLabels(scopedRoles), [scopedRoles]);

  const latest = snapshots[0] ?? null;
  const previous = snapshots[1] ?? null;
  const delta = useMemo(() => snapshotDelta(latest, previous), [latest, previous]);
  const topPendingGap = useMemo(() => gaps.find((gap) => !addedGapKeys.has(gap.key)) ?? null, [gaps, addedGapKeys]);

  /* 重新运行诊断：重新读取真实对照结果，并把当前范围的结果写成一条本机快照。 */
  const rerun = useCallback(() => {
    if (rerunning) return;
    setRerunning(true);
    setReloadToken((value) => value + 1);
  }, [rerunning]);

  useEffect(() => {
    if (!rerunning || loadingComparisons || !roles) return;
    setRerunning(false);
    const ready = scopedRoles.filter((role) => role.comparison === "ready");
    const scored = ready.filter((role) => role.score !== null);
    const score = scored.length ? Math.round(scored.reduce((sum, role) => sum + (role.score ?? 0), 0) / scored.length) : null;
    const next: DiagnosticSnapshot = {
      id: `${Date.now()}`,
      at: new Date().toISOString(),
      score,
      roles: scopedRoles.length,
      hits: ready.reduce((sum, role) => sum + role.hits, 0),
      gaps: ready.reduce((sum, role) => sum + role.gaps, 0),
      scope: scope === "all" ? "全部目标" : scope,
    };
    setSnapshots((current) => appendSnapshot(current, next));
    setBanner(score === null
      ? "已完成新一轮跨岗位匹配诊断，当前范围内还没有可对照的岗位要求。"
      : `已完成新一轮跨岗位匹配诊断（综合匹配度 ${score}%），快照已写入诊断记录。`);
  }, [rerunning, loadingComparisons, roles, scopedRoles, scope]);

  /* 刷新完成横幅 4 秒自动收起；新的横幅出现时重新计时。 */
  useEffect(() => {
    if (!banner) return;
    const timer = window.setTimeout(() => setBanner(null), 4000);
    return () => window.clearTimeout(timer);
  }, [banner]);

  async function addGapToSchedule(gap: DiagnosticGap) {
    if (busyGapKey) return;
    setBusyGapKey(gap.key);
    try {
      const schedule = scheduleRef.current ?? await fetchSchedule();
      scheduleRef.current = schedule;
      const next = await addScheduleItem(schedule.revision, {
        id: crypto.randomUUID(),
        title: practiceTitle(gap.text),
        estimated_minutes: 30,
        priority: gap.priority === "high" ? 1 : 2,
        scheduled_date: schedule.today,
      });
      scheduleRef.current = next;
      const itemId = next.items.at(-1)?.id;
      if (itemId) setAddedItemIds((current) => ({ ...current, [gap.key]: itemId }));
      setAddedGapKeys((current) => new Set(current).add(gap.key));
      showToast(`已将「${gap.dimensionLabel}」加入每日安排`, () => {
        setAddedItemIds((current) => {
          const rest = { ...current };
          delete rest[gap.key];
          return rest;
        });
        setAddedGapKeys((current) => {
          const next = new Set(current);
          next.delete(gap.key);
          return next;
        });
      });
    } catch (cause) {
      showToast(cause instanceof ScheduleApiError ? cause.message : "加入每日安排失败，请检查连接后重试。");
    } finally {
      setBusyGapKey(null);
    }
  }

  /* 已加入的短板可以再点一次移出：按真实 id 调删除接口，失败就不改界面。 */
  async function removeGapFromSchedule(gap: DiagnosticGap) {
    if (busyGapKey) return;
    const itemId = addedItemIds[gap.key];
    if (!itemId) { showToast("这条练习已经不在每日安排里，请刷新后重试。"); return; }
    setBusyGapKey(gap.key);
    try {
      const schedule = scheduleRef.current ?? await fetchSchedule();
      const next = await changeScheduleItem(schedule.revision, itemId, "remove");
      scheduleRef.current = next;
      setAddedItemIds((current) => {
        const rest = { ...current };
        delete rest[gap.key];
        return rest;
      });
      setAddedGapKeys((current) => {
        const rest = new Set(current);
        rest.delete(gap.key);
        return rest;
      });
      showToast(`已从每日安排移出「${gap.dimensionLabel}」`);
    } catch (cause) {
      showToast(cause instanceof ScheduleApiError ? cause.message : "移出每日安排失败，请检查连接后重试。");
    } finally {
      setBusyGapKey(null);
    }
  }

  function toggleGapPractice(gap: DiagnosticGap) {
    if (addedGapKeys.has(gap.key)) void removeGapFromSchedule(gap);
    else void addGapToSchedule(gap);
  }

  async function addHighRoiGaps() {
    const pending = highRoiGaps.filter((gap) => !addedGapKeys.has(gap.key));
    if (!pending.length) { showToast("当前暂无高 ROI 待补项"); return; }
    setBusyGapKey("__batch__");
    try {
      const schedule = scheduleRef.current ?? await fetchSchedule();
      scheduleRef.current = schedule;
      let revision = schedule.revision;
      const itemIds: Record<string, string> = {};
      for (const gap of pending) {
        const id = crypto.randomUUID();
        const next = await addScheduleItem(revision, {
          id,
          title: practiceTitle(gap.text),
          estimated_minutes: 30,
          priority: 1,
          scheduled_date: schedule.today,
        });
        revision = next.revision;
        scheduleRef.current = next;
        itemIds[gap.key] = id;
      }
      const keys = pending.map((gap) => gap.key);
      setAddedItemIds((current) => ({ ...current, ...itemIds }));
      setAddedGapKeys((current) => new Set([...current, ...keys]));
      showToast(`已一键加入 ${pending.length} 项高 ROI 短板到每日安排`, () => {
        setAddedItemIds((current) => {
          const rest = { ...current };
          keys.forEach((key) => delete rest[key]);
          return rest;
        });
        setAddedGapKeys((current) => {
          const next = new Set(current);
          keys.forEach((key) => next.delete(key));
          return next;
        });
      });
    } catch (cause) {
      showToast(cause instanceof ScheduleApiError ? cause.message : "加入每日安排失败，请检查连接后重试。");
    } finally {
      setBusyGapKey(null);
    }
  }

  function toggleMatrixRole(roleId: string) {
    setMatrixRoleIds((current) => {
      if (current.includes(roleId)) {
        if (current.length <= 2) { showToast("横向对照至少保留 2 个岗位"); return current; }
        return current.filter((id) => id !== roleId);
      }
      return [...current, roleId];
    });
  }

  const target = intent?.status === "confirmed" ? intent.target ?? "" : "";
  const ready = allRoles.filter((role) => role.comparison === "ready").length;

  return (
    <div className="flex w-full min-w-0 flex-1 flex-col gap-4 pb-16">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="m-0 text-[22px] leading-none font-semibold tracking-tight text-slate-900">岗位匹配</h1>
            {latest ? (
              <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-emerald-600/15 tabular-nums">
                <span aria-hidden="true" className="size-1.5 rounded-full bg-emerald-500" />
                上次诊断 {TIME.format(new Date(latest.at))}
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-500 ring-1 ring-slate-900/[0.06]">
                待生成快照
              </span>
            )}
          </div>
          <p className="m-0 text-[13px] text-slate-500">横向诊断你的背景与全部目标岗位的差距，优先把时间花在「影响岗位最多」的短板上。</p>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <Link href="/profile" className={cn(BTN_GHOST, "h-9 px-3.5 text-[12.5px] font-medium text-slate-800 no-underline")}>
            <UserPen className="size-3.5 text-slate-500" />
            完善我的背景
          </Link>
          <button
            type="button"
            onClick={rerun}
            disabled={rerunning || loadingComparisons || !roles}
            className={cn(BTN_PRIMARY, "h-9 cursor-pointer px-4 text-[12.5px] font-medium")}
          >
            <RefreshCw className={cn("size-3.5", (rerunning || loadingComparisons) && "animate-spin")} />
            {rerunning ? "诊断中…" : "重新运行诊断"}
          </button>
        </div>
      </header>

      {banner ? (
        <div className="flex items-center justify-between gap-3 rounded-xl bg-emerald-50/90 px-4 py-2.5 text-[12.5px] text-emerald-800 ring-1 ring-emerald-600/15" role="status">
          <div className="flex items-center gap-2">
            <span aria-hidden="true" className="size-2 shrink-0 rounded-full bg-emerald-500" />
            <span>{banner}</span>
          </div>
          <button type="button" onClick={() => setBanner(null)} aria-label="收起提示" className="cursor-pointer border-0 bg-transparent p-0.5 text-emerald-700/70 hover:text-emerald-900">
            <X className="size-3.5" />
          </button>
        </div>
      ) : null}

      {rolesError ? (
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 rounded-lg bg-amber-50/75 px-3.5 py-2.5 text-[12.5px] text-amber-800 ring-1 ring-amber-500/20" role="alert">
          <span>{rolesError}</span>
          <button type="button" onClick={() => setReloadToken((value) => value + 1)} className="cursor-pointer border-0 bg-transparent p-0 font-medium text-amber-900 underline-offset-2 hover:underline">
            重新读取
          </button>
        </div>
      ) : null}
      {comparisonError ? (
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 rounded-lg bg-amber-50/75 px-3.5 py-2.5 text-[12.5px] text-amber-800 ring-1 ring-amber-500/20" role="alert">
          <span>{comparisonError}</span>
          <button type="button" onClick={() => setReloadToken((value) => value + 1)} className="cursor-pointer border-0 bg-transparent p-0 font-medium text-amber-900 underline-offset-2 hover:underline">
            重新读取
          </button>
        </div>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl bg-slate-200/60 p-1 text-[12.5px] ring-1 ring-slate-900/[0.05]" role="tablist" aria-label="岗位匹配视图">
          {([
            { key: "overview" as const, label: "诊断总览", icon: LayoutDashboard },
            { key: "matrix" as const, label: "横向对照矩阵", icon: Grid3x3, count: matrixRoleIds.length },
            { key: "history" as const, label: "诊断记录", icon: ClockArrowUp, count: snapshots.length },
          ]).map((item) => {
            const Icon = item.icon;
            const active = tab === item.key;
            return (
              <button
                key={item.key}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setTab(item.key)}
                className={cn(
                  "inline-flex cursor-pointer items-center gap-1.5 rounded-lg border-0 bg-transparent px-3 py-1.5 font-medium transition-all",
                  active ? "bg-white text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-900",
                )}
              >
                <Icon className={cn("size-3.5", active && "text-[#0066ff]")} />
                <span>{item.label}</span>
                {item.count !== undefined ? (
                  <span className="rounded-full bg-slate-900/[0.07] px-1.5 text-[10.5px] text-slate-600 tabular-nums">{item.count}</span>
                ) : null}
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-white px-2.5 text-[12px] text-slate-600 ring-1 ring-slate-900/[0.08]">
            <span className="text-slate-400">求职方向</span>
            <span className="font-medium text-slate-900">{target || "尚未确认"}</span>
          </div>
          <div className="inline-flex rounded-lg bg-white p-0.5 text-[12px] ring-1 ring-slate-900/[0.08]" role="group" aria-label="诊断范围">
            {SCOPES.map((item) => (
              <button
                key={item.key}
                type="button"
                aria-pressed={scope === item.key}
                onClick={() => setScope(item.key)}
                className={cn(
                  "cursor-pointer rounded-[6px] border-0 bg-transparent px-2.5 py-1 font-medium transition-colors",
                  scope === item.key ? "bg-slate-900 text-white" : "text-slate-600 hover:text-slate-900",
                )}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {tab !== "history" ? (
        <section className="grid grid-cols-2 gap-3.5 lg:grid-cols-4">
          {[
            {
              label: "综合匹配度",
              value: kpis.score === null ? "—" : `${kpis.score}%`,
              sub: kpis.score === null ? "还没有可对照的岗位要求" : `覆盖 ${ready} 个有对照结果的岗位`,
              icon: Gauge,
              tone: "bg-blue-50 text-[#0066ff]",
            },
            {
              label: "已纳入诊断岗位",
              value: `${kpis.roleCount} 个`,
              sub: scope === "all" ? "覆盖全部状态" : `范围：${scope}`,
              icon: Briefcase,
              tone: "bg-slate-100 text-slate-600",
            },
            {
              label: "硬性要求覆盖率",
              value: kpis.coverage === null ? "—" : `${kpis.coverage}%`,
              sub: `累计命中 ${kpis.hits} / ${kpis.total} 项`,
              icon: ShieldCheck,
              tone: "bg-emerald-50 text-emerald-600",
            },
            {
              label: "高 ROI 待补短板",
              value: `${highRoiGaps.filter((gap) => !addedGapKeys.has(gap.key)).length} 项`,
              sub: addedGapKeys.size ? `已有 ${addedGapKeys.size} 项加入安排` : "优先攻克影响面最大项",
              /* 没有高 ROI 待补项时不是「绿色的火苗」，而是「已经清空」的对勾。 */
              icon: highRoiGaps.some((gap) => !addedGapKeys.has(gap.key)) ? Flame : CheckCircle2,
              tone: highRoiGaps.some((gap) => !addedGapKeys.has(gap.key)) ? "bg-amber-50 text-amber-600" : "bg-emerald-50 text-emerald-600",
            },
          ].map((card) => {
            const Icon = card.icon;
            return (
              <div key={card.label} className={cn(SURFACE_CARD, "flex items-start justify-between gap-3 p-4")}>
                <div className="min-w-0 space-y-1">
                  <div className="text-[12px] font-medium text-slate-500">{card.label}</div>
                  <div className="text-[22px] leading-tight font-semibold tracking-tight text-slate-900 tabular-nums">{card.value}</div>
                  <div className="text-[11.5px] text-slate-400 tabular-nums">{card.sub}</div>
                </div>
                <div className={cn("grid size-8 shrink-0 place-items-center rounded-lg", card.tone)} aria-hidden="true">
                  <Icon className="size-4" />
                </div>
              </div>
            );
          })}
        </section>
      ) : null}

      {loadingComparisons && !allRoles.length ? (
        <div className={cn(SURFACE_CARD, "p-10 text-center text-[13px] text-slate-500")} role="status">
          正在逐个读取岗位的对照结果…
        </div>
      ) : !roles?.length ? (
        <div className={cn(SURFACE_CARD, "p-10 text-center")}>
          <p className="m-0 text-[13px] font-medium text-slate-700">还没有可诊断的目标岗位</p>
          <p className="m-0 mt-1 text-[12px] text-slate-500">先在目标岗位里把感兴趣的岗位加入看板，再回来做横向诊断。</p>
          <Link href="/roles" className={cn(BTN_PRIMARY, "mt-4 h-8 px-3.5 text-[12.5px] font-medium no-underline")}>前往目标岗位</Link>
        </div>
      ) : tab === "overview" ? (
        <section className="space-y-4">
          <div className="grid grid-cols-1 items-stretch gap-4 lg:grid-cols-12">
            <div className={cn(SURFACE_CARD, "flex flex-col p-5 lg:col-span-7")}>
              <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h2 className="m-0 text-[14.5px] font-semibold text-slate-900">核心能力维度覆盖度</h2>
                  <p className="m-0 mt-0.5 text-[12px] text-slate-500">对比你的当前背景与所选目标岗位的平均硬性要求（%）</p>
                </div>
                <div className="flex items-center gap-3 text-[11.5px] text-slate-500">
                  <span className="inline-flex items-center gap-1.5"><span aria-hidden="true" className="size-2.5 rounded-sm bg-[#0066ff]" />我的背景</span>
                  <span className="inline-flex items-center gap-1.5"><span aria-hidden="true" className="size-2.5 rounded-sm bg-slate-300" />岗位要求占比</span>
                </div>
              </div>
              <DimensionChart summaries={summaries} scheduledByDimension={scheduledByDimension} />
            </div>

            <div className={cn(SURFACE_CARD, "flex flex-col p-5 lg:col-span-5")}>
              <div className="mb-3.5 flex items-start justify-between gap-3">
                <div>
                  <h2 className="m-0 text-[14.5px] font-semibold text-slate-900">最值得先冲的岗位</h2>
                  <p className="m-0 mt-0.5 text-[12px] text-slate-500">按综合匹配度与命中项数加权排序</p>
                </div>
                <button type="button" onClick={() => setTab("matrix")} className="shrink-0 cursor-pointer border-0 bg-transparent p-0 text-[12px] font-medium text-[#0066ff] hover:underline">
                  查看矩阵 →
                </button>
              </div>
              <div className="flex-1 space-y-2.5">
                {topRoles.length ? topRoles.map((role) => {
                  const firstGap = Object.values(role.cells).find((cell) => cell.level === "gap") ?? Object.values(role.cells).find((cell) => cell.level === "partial");
                  return (
                    <button
                      key={role.roleId}
                      type="button"
                      onClick={() => setSelection({ roleId: role.roleId, dimension: firstGap?.dimension ?? "backend" })}
                      className="group flex w-full cursor-pointer items-center gap-3 rounded-xl bg-slate-50/70 p-3 text-left ring-1 ring-slate-900/[0.05] transition-all outline-none hover:bg-white hover:ring-slate-900/[0.12] focus-visible:ring-2 focus-visible:ring-[#0066ff]"
                    >
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex items-center justify-between gap-2">
                          <div className="truncate text-[13px] font-semibold text-slate-900">{role.title}</div>
                          <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 tabular-nums", scorePillClass(role.score ?? 0))}>
                            {role.score}%
                          </span>
                        </div>
                        <div className="flex items-center justify-between gap-2 text-[11.5px] text-slate-500">
                          <span className="truncate">{role.company || "公司未填写"} · {role.location || "城市未注明"}</span>
                          <span className="shrink-0 tabular-nums">
                            <span className="font-medium text-emerald-700">{role.hits} 命中</span> · <span className="font-medium text-amber-700">{role.gaps} 待补</span>
                          </span>
                        </div>
                      </div>
                    </button>
                  );
                }) : (
                  <p className="m-0 py-10 text-center text-[12.5px] text-slate-400">当前范围内暂无目标岗位</p>
                )}
              </div>
            </div>
          </div>

          <div className={cn(SURFACE_CARD, "overflow-hidden")}>
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-900/[0.06] px-5 py-4">
              <div className="space-y-0.5">
                <div className="flex items-center gap-2">
                  <h2 className="m-0 text-[14.5px] font-semibold text-slate-900">跨岗位短板优先级排行</h2>
                  <span className={cn(
                    "rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 tabular-nums",
                    remainingGaps ? "bg-amber-50 text-amber-700 ring-amber-600/15" : "bg-emerald-50 text-emerald-700 ring-emerald-600/15",
                  )}>
                    {remainingGaps ? `${remainingGaps} 项待补` : "已全部加入安排"}
                  </span>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <div className="inline-flex rounded-lg bg-slate-100 p-0.5 text-[11.5px] ring-1 ring-slate-900/[0.05]" role="group" aria-label="筛选待补项">
                  {([
                    { key: "all" as const, label: "全部" },
                    { key: "high" as const, label: "高 ROI" },
                    { key: "todo" as const, label: "未加入" },
                    { key: "added" as const, label: "已加入" },
                  ]).map((item) => (
                    <button
                      key={item.key}
                      type="button"
                      aria-pressed={gapFilter === item.key}
                      onClick={() => setGapFilter(item.key)}
                      className={cn(
                        "cursor-pointer rounded-[5px] border-0 bg-transparent px-2.5 py-1 font-medium",
                        gapFilter === item.key ? "bg-white text-slate-900 shadow-sm" : "text-slate-500",
                      )}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  disabled={busyGapKey === "__batch__" || !highRoiGaps.some((gap) => !addedGapKeys.has(gap.key))}
                  onClick={() => void addHighRoiGaps()}
                  title={highRoiGaps.some((gap) => !addedGapKeys.has(gap.key)) ? undefined : "当前暂无高 ROI 待补项"}
                  className={cn(BTN_GHOST, "h-7 px-2.5 text-[11.5px] font-medium text-[#0066ff]")}
                >
                  <ListPlus className="size-3.5" />
                  {busyGapKey === "__batch__"
                    ? "正在加入…"
                    : highRoiGaps.some((gap) => !addedGapKeys.has(gap.key)) ? "一键加入高 ROI 项" : "当前暂无高 ROI 待补项"}
                </button>
              </div>
            </div>

            <div className="divide-y divide-slate-900/[0.06]">
              {shownGaps.length ? shownGaps.map((gap) => {
                const added = addedGapKeys.has(gap.key);
                return (
                  <div key={gap.key} className="flex flex-col justify-between gap-4 px-5 py-4 transition-colors hover:bg-slate-50/60 sm:flex-row sm:items-start">
                    <div className="min-w-0 flex-1 space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        {gap.priority === "high" ? (
                          <span className="rounded bg-rose-50 px-1.5 py-0.5 text-[10.5px] font-semibold text-rose-700 ring-1 ring-rose-600/15">高 ROI</span>
                        ) : (
                          <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[10.5px] font-semibold text-amber-700 ring-1 ring-amber-600/15">建议补</span>
                        )}
                        <span className={cn("text-[13.5px] font-semibold", added ? "text-slate-600" : "text-slate-900")}>{gap.text}</span>
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-500">{gap.dimensionLabel}</span>
                      </div>
                      <p className="m-0 text-[12.5px] leading-relaxed text-slate-600">{gapActionAdvice(gap.dimension)}</p>
                      <div className="flex flex-wrap items-center gap-2 pt-0.5 text-[11.5px] text-slate-500">
                        <span className="tabular-nums">影响 <strong className="text-slate-800">{gap.roleIds.length}/{scopedRoles.length}</strong> 个岗位：</span>
                        {gap.roleIds.map((roleId) => {
                          const role = allRoles.find((item) => item.roleId === roleId);
                          if (!role) return null;
                          return (
                            <button
                              key={roleId}
                              type="button"
                              onClick={() => setSelection({ roleId, dimension: gap.dimension })}
                              className="cursor-pointer rounded-md bg-white px-2 py-0.5 text-slate-700 ring-1 ring-slate-900/[0.08] transition-colors hover:text-[#0066ff] hover:ring-[#0066ff]/40"
                            >
                              {role.company || role.title}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      <button
                        type="button"
                        disabled={busyGapKey === gap.key}
                        onClick={() => toggleGapPractice(gap)}
                        aria-pressed={added}
                        className={cn(
                          added ? cn(BTN_GHOST, "text-emerald-700 ring-emerald-600/20") : BTN_PRIMARY,
                          "h-8 cursor-pointer px-3 text-[12px] font-medium",
                        )}
                      >
                        {added ? <Check className="size-3.5" /> : <Plus className="size-3.5" />}
                        {busyGapKey === gap.key ? "处理中…" : added ? "已加入安排" : "加入每日安排"}
                      </button>
                    </div>
                  </div>
                );
              }) : (
                <p className="m-0 py-10 text-center text-[13px] text-slate-400">当前筛选下没有匹配的待补项</p>
              )}
            </div>
          </div>
        </section>
      ) : tab === "matrix" ? (
        <section className="space-y-4">
          <div className={cn(SURFACE_CARD, "flex flex-wrap items-center justify-between gap-3 p-4")}>
            <div className="flex flex-wrap items-center gap-2">
              <span className="mr-1 text-[12px] font-medium text-slate-500">勾选对比岗位：</span>
              {scopedRoles.filter((role) => role.comparison === "ready").map((role) => {
                const active = matrixRoleIds.includes(role.roleId);
                return (
                  <button
                    key={role.roleId}
                    type="button"
                    aria-pressed={active}
                    onClick={() => toggleMatrixRole(role.roleId)}
                    className={cn(
                      "inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-2.5 py-1 text-[12px] font-medium transition-all",
                      active ? "bg-blue-50 text-[#0066ff] ring-1 ring-blue-600/25" : "bg-white text-slate-500 ring-1 ring-slate-900/[0.08] hover:text-slate-800",
                    )}
                  >
                    <span aria-hidden="true" className={cn("size-1.5 rounded-full", active ? "bg-[#0066ff]" : "bg-slate-300")} />
                    {roleLabels.get(role.roleId) ?? role.company ?? role.title}
                  </button>
                );
              })}
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-3 text-[11.5px] text-slate-500">
              {(["strong", "partial", "gap", "na"] as const).map((level) => (
                <span key={level} className="inline-flex items-center gap-1">
                  <span aria-hidden="true" className={cn("size-2.5 rounded-full", CELL_META[level].dot)} />
                  {CELL_META[level].label}
                </span>
              ))}
            </div>
          </div>

          <div className={cn(SURFACE_CARD, "overflow-hidden")}>
            {matrixRoles.length ? (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[760px] border-collapse text-left">
                  <thead>
                    <tr className="border-b border-slate-900/[0.07] bg-slate-50/80">
                      <th className="sticky left-0 z-10 w-[190px] bg-slate-50/95 px-5 py-3.5 text-[12px] font-semibold text-slate-500">能力维度 / 我的覆盖</th>
                      {matrixRoles.map((role) => (
                        <th key={role.roleId} className="min-w-[140px] px-3.5 py-3 text-left">
                          <div className="text-[12.5px] font-semibold text-slate-900" title={role.title}>{roleLabels.get(role.roleId) ?? role.company ?? role.title}</div>
                          <div className="flex items-center gap-1.5 text-[11px] tabular-nums">
                            <span className={cn("font-semibold", (role.score ?? 0) >= 88 ? "text-emerald-700" : "text-[#0066ff]")}>{role.score}%</span>
                            <span className="text-slate-400">{role.status}</span>
                          </div>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-900/[0.06]">
                    {summaries.map((summary) => (
                      <tr key={summary.dimension} className="hover:bg-slate-50/40">
                        <td className="sticky left-0 z-10 border-r border-slate-900/[0.05] bg-white px-5 py-3.5">
                          <div className="text-[13px] font-semibold text-slate-900">{summary.label}</div>
                          <div className="mt-1.5 flex items-center gap-2">
                            <div className="h-1.5 w-20 overflow-hidden rounded-full bg-slate-100">
                              <div
                                className={cn("h-full rounded-full", (summary.coverage ?? 0) >= (summary.demand ?? 0) ? "bg-emerald-500" : "bg-[#0066ff]")}
                                style={{ width: `${summary.coverage ?? 0}%` }}
                              />
                            </div>
                            <span className="text-[11px] text-slate-500 tabular-nums">{summary.coverage}%</span>
                          </div>
                        </td>
                        {matrixRoles.map((role) => {
                          const cell = role.cells[summary.dimension];
                          const meta = CELL_META[cell.level];
                          return (
                            <td key={role.roleId} className="px-3.5 py-3">
                              <button
                                type="button"
                                onClick={() => setSelection({ roleId: role.roleId, dimension: summary.dimension })}
                                className={cn(
                                  "flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-lg px-2.5 py-2 text-[12px] font-medium ring-1 transition-opacity outline-none hover:opacity-85 focus-visible:ring-2 focus-visible:ring-[#0066ff]",
                                  meta.className,
                                )}
                              >
                                <span aria-hidden="true" className={cn("size-1.5 rounded-full", meta.dot)} />
                                <span>{meta.label}</span>
                              </button>
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="m-0 px-5 py-10 text-center text-[13px] text-slate-400">当前范围内没有可对照的岗位</p>
            )}
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-900/[0.06] bg-slate-50/70 px-5 py-3 text-[11.5px] text-slate-500">
              <span>点击任意单元格，可查看该维度下的具体 JD 要求、你的对应证据片段，并一键加入每日安排。</span>
              <span className="tabular-nums">共 {summaries.length} 个可对照维度</span>
            </div>
          </div>
        </section>
      ) : (
        <section className="space-y-4">
          <div className="grid grid-cols-1 items-stretch gap-4 lg:grid-cols-12">
            <div className={cn(SURFACE_CARD, "flex flex-col p-5 lg:col-span-8")}>
              <div className="mb-4 flex items-start justify-between gap-3">
                <div>
                  <h2 className="m-0 text-[14.5px] font-semibold text-slate-900">综合匹配度变化趋势</h2>
                  <p className="m-0 mt-0.5 text-[12px] text-slate-500">每次重新运行诊断后写入一条本机快照，追踪准备度变化</p>
                </div>
                {snapshots.length > 1 && latest?.score !== null && snapshots[snapshots.length - 1]?.score !== null ? (
                  <span className="shrink-0 rounded-full bg-emerald-50 px-2 py-0.5 text-[11.5px] font-semibold text-emerald-700 ring-1 ring-emerald-600/15 tabular-nums">
                    较首次 {((latest?.score ?? 0) - (snapshots[snapshots.length - 1]?.score ?? 0)) >= 0 ? "+" : ""}
                    {(latest?.score ?? 0) - (snapshots[snapshots.length - 1]?.score ?? 0)}%
                  </span>
                ) : null}
              </div>
              <TrendChart snapshots={snapshots} />
            </div>

            <div className={cn(SURFACE_CARD, "flex flex-col justify-between gap-4 p-5 lg:col-span-4")}>
              <div className="space-y-3.5">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="m-0 text-[14.5px] font-semibold text-slate-900">最近一次变化</h2>
                  {latest ? <span className="text-[11px] text-slate-400 tabular-nums">{TIME.format(new Date(latest.at))}</span> : null}
                </div>
                {latest ? (
                  <>
                    <div className="flex items-baseline gap-2.5">
                      <span className="text-[28px] leading-none font-semibold tracking-tight text-slate-900 tabular-nums">
                        {latest.score === null ? "—" : `${latest.score}%`}
                      </span>
                      {delta && delta.score !== null && delta.score > 0 ? (
                        <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11.5px] font-semibold text-emerald-700 ring-1 ring-emerald-600/15 tabular-nums">
                          较上次 +{delta.score}%
                        </span>
                      ) : (
                        <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11.5px] font-semibold text-slate-600">
                          {previous ? "与上次持平" : "首条快照"}
                        </span>
                      )}
                    </div>
                    <div className="divide-y divide-slate-900/[0.05] rounded-xl bg-slate-50/90 text-[12px] ring-1 ring-slate-900/[0.05]">
                      <div className="flex items-center justify-between px-3.5 py-2.5">
                        <span className="text-slate-500">已命中要求</span>
                        <span className="font-medium text-slate-900 tabular-nums">
                          {previous ? `${previous.hits} → ${latest.hits} 项` : `${latest.hits} 项`}
                          {delta && delta.hits > 0 ? <span className="ml-1 text-emerald-600">+{delta.hits}</span> : null}
                        </span>
                      </div>
                      <div className="flex items-center justify-between px-3.5 py-2.5">
                        <span className="text-slate-500">待补充短板</span>
                        <span className="font-medium text-slate-900 tabular-nums">
                          {previous ? `${previous.gaps} → ${latest.gaps} 项` : `${latest.gaps} 项`}
                          {delta && delta.gaps < 0 ? <span className="ml-1 text-emerald-600">{delta.gaps}</span> : null}
                        </span>
                      </div>
                      <div className="flex items-center justify-between px-3.5 py-2.5">
                        <span className="text-slate-500">诊断范围</span>
                        <span className="font-medium text-slate-900 tabular-nums">
                          {previous ? `${previous.roles} → ${latest.roles} 个目标岗位` : `${latest.roles} 个目标岗位`}
                        </span>
                      </div>
                    </div>
                    <div className="text-[12px] leading-relaxed text-slate-600">
                      <span className="font-semibold text-slate-800">下一步建议：</span>{nextStepAdvice(topPendingGap)}
                    </div>
                  </>
                ) : (
                  <p className="m-0 text-[12.5px] leading-relaxed text-slate-500">
                    还没有诊断快照。点「立即重新诊断」写入第一条记录，之后每次重跑都能看到变化。
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={rerun}
                disabled={rerunning || loadingComparisons || !roles}
                className={cn(BTN_PRIMARY, "h-9 w-full cursor-pointer text-[12.5px] font-medium")}
              >
                <Sparkles className="size-3.5" />
                {rerunning ? "诊断中…" : "立即重新诊断"}
              </button>
            </div>
          </div>

          <div className={cn(SURFACE_CARD, "overflow-hidden")}>
            <div className="flex items-center justify-between border-b border-slate-900/[0.06] px-5 py-3.5">
              <h2 className="m-0 text-[14px] font-semibold text-slate-900">历史诊断快照</h2>
              <span className="text-[11.5px] text-slate-400">按时间倒序 · 仅保存在此浏览器</span>
            </div>
            <div className="divide-y divide-slate-900/[0.06]">
              {snapshots.length ? snapshots.map((snapshot, index) => (
                <div key={snapshot.id} className="flex flex-wrap items-center justify-between gap-4 px-5 py-3.5 transition-colors hover:bg-slate-50/60">
                  <div className="flex min-w-0 items-center gap-3.5">
                    <div className={cn("grid size-8 shrink-0 place-items-center rounded-lg", index === 0 ? "bg-blue-50 text-[#0066ff]" : "bg-slate-100 text-slate-500")} aria-hidden="true">
                      {index === 0 ? <Sparkles className="size-4" /> : <ClockArrowUp className="size-4" />}
                    </div>
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="truncate text-[13px] font-semibold text-slate-900">{snapshot.scope} · 诊断快照</span>
                        {index === 0 ? <span className="rounded bg-blue-50 px-1.5 text-[10.5px] font-medium text-[#0066ff]">最新</span> : null}
                      </div>
                      <div className="mt-0.5 text-[11.5px] text-slate-400 tabular-nums">
                        {DATE.format(new Date(snapshot.at))} · 分析 {snapshot.roles} 个岗位 · {snapshot.hits} 命中 · {snapshot.gaps} 待补
                      </div>
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-3 tabular-nums">
                    <span className="text-[16px] w-11 text-right font-semibold text-slate-900">{snapshot.score === null ? "—" : `${snapshot.score}%`}</span>
                  </div>
                </div>
              )) : (
                <p className="m-0 px-5 py-10 text-center text-[13px] text-slate-400">还没有诊断快照</p>
              )}
            </div>
          </div>

          {/* 旧版的单岗位分析记录收成一行折叠条：入口不能消失，但不该抢诊断记录页的主视觉。 */}
          <div className="flex flex-wrap items-center justify-between gap-3 px-1 py-1 text-[12.5px] text-slate-500">
            <button
              type="button"
              aria-expanded={sessionsOpen}
              onClick={() => setSessionsOpen((open) => !open)}
              className="inline-flex cursor-pointer items-center gap-1.5 border-0 bg-transparent p-0 text-slate-500 transition-colors hover:text-slate-800"
            >
              <ChevronRight className={cn("size-3.5 transition-transform", sessionsOpen && "rotate-90")} aria-hidden="true" />
              单岗位分析记录{sessions ? `（${sessions.length}）` : ""}
            </button>
            <Link href="/diagnostics/new" className="shrink-0 text-[12px] font-medium text-[#0066ff] no-underline hover:underline">分析新岗位 →</Link>
          </div>
          {sessionsOpen ? (
            <div className={cn(SURFACE_CARD, "overflow-hidden")}>
              {sessionsError ? (
                <p className="m-0 px-5 py-6 text-center text-[12.5px] text-amber-700" role="alert">{sessionsError}</p>
              ) : sessions === null ? (
                <p className="m-0 px-5 py-6 text-center text-[12.5px] text-slate-400" role="status">正在读取单岗位分析记录…</p>
              ) : sessions.length ? (
              <div className="divide-y divide-slate-900/[0.06]">
                {sessions.map((session) => {
                  const state = SESSION_STATE_LABEL[session.state];
                  return (
                    <Link
                      key={session.session_id}
                      href={"/diagnostics/" + encodeURIComponent(session.session_id)}
                      className="flex flex-wrap items-center justify-between gap-4 px-5 py-3.5 no-underline transition-colors outline-none hover:bg-slate-50/60 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#0066ff]"
                    >
                      <div className="min-w-0">
                        <div className="truncate text-[13px] font-semibold text-slate-900">{session.title}</div>
                        <div className="mt-0.5 text-[11.5px] text-slate-400 tabular-nums">
                          {[session.company, session.location].filter(Boolean).join(" · ") || "公司未填写"} · {TIME.format(new Date(session.updated_at))}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-3">
                        <span className={cn("rounded-full px-2 py-0.5 text-[11px] font-medium ring-1", state.className)}>{state.label}</span>
                        <span className="text-[12px] font-medium text-[#0066ff]">{sessionActionLabel(session.state)} →</span>
                      </div>
                    </Link>
                  );
                })}
              </div>
              ) : (
                <p className="m-0 px-5 py-6 text-center text-[12.5px] text-slate-400">还没有单岗位分析记录</p>
              )}
            </div>
          ) : null}
        </section>
      )}

      <DiagnosticEvidenceDrawer
        selection={selection}
        roles={allRoles}
        gaps={gaps}
        addedGapKeys={addedGapKeys}
        busyGapKey={busyGapKey}
        onAddGap={(gap) => void addGapToSchedule(gap)}
        onClose={() => setSelection(null)}
      />

      <DiagnosticToast toast={toast} onDismiss={() => setToast(null)} />
    </div>
  );
}
