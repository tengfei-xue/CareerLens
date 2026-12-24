"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  AlertCircle,
  Columns2,
  Kanban,
  Link2,
  RefreshCw,
  Search,
} from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_GHOST, BTN_PRIMARY, SAAS_INPUT, SURFACE_CARD } from "../ui/saas-surface";
import { useConfirm } from "../ui/use-confirm";
import {
  fetchJobIntent,
  fetchRoles,
  parseRoleUrl,
  RoleApiError,
  saveNowcoderRole,
  saveRole,
  setJobDismissal,
  type JobIntentSuggestion,
  type RoleRecord,
} from "../../lib/roles-api";
import { fetchTaskCatalog } from "../../lib/task-catalog";
import { fetchSchedule, importRequirementItem, ScheduleApiError, type Schedule } from "../../lib/preparation-schedule-api";
import { retryAfterSessionRace } from "../../lib/session-retry";
import { EMPTY_PROFILE, fetchProfile, ProfileApiError, saveProfile, type PersonalProfile } from "../../lib/profile-api";
import { rememberListQuery } from "../../lib/list-return";
import { compareSelectionSearch, MIN_COMPARE_ROLES } from "../../lib/compare-selection";
import { DEFAULT_FILTERS, FACET_ORDER, facetTriggerLabel, type RoleFilters } from "../../lib/role-filter-data";
import { facetCoverage, matchesFilters, searchMatches, type FilterableRole } from "../../lib/role-match";
import { boardColumnOf, readBoard, writeBoard, type BoardColumn } from "../../lib/role-board-store";
import {
  asSavedRole,
  discoveryRoleView,
  isSoftSkillRequirement,
  savedRoleView,
  type RoleDetailView,
} from "../../lib/role-view";
import RoleFilterBar from "./role-filter-bar";
import RoleListRow from "./role-list-row";
import RoleDetailPane, { type DetailAnchor } from "./role-detail-pane";
import RoleBoard, { type BoardCard } from "./role-board";
import RoleBoardDrawer from "./role-board-drawer";
import PasteRoleDrawer, { type PasteRoleInput } from "./paste-role-drawer";
import RoleEditDrawer from "./role-edit-drawer";
import RoleToast, { type RoleToastState } from "./role-toast";
import RoleIntentPanel from "./role-intent-panel";
import type { MatchFilter, PracticeState } from "./role-detail-sections";
import { useJobDiscovery } from "./use-job-discovery";
import { useRoleComparisons } from "./use-role-comparisons";

type View = "split" | "pipeline";

const VIEW_TABS: Array<{ key: View; label: string; icon: typeof Columns2 }> = [
  { key: "split", label: "发现与对照", icon: Columns2 },
  { key: "pipeline", label: "我的岗位看板", icon: Kanban },
];

function boardKeyOf(role: RoleDetailView): string {
  return role.roleId ?? role.key;
}

/* 「发现与对照」列表里的稳定标识：来源链接。同一岗位加入看板后记录 id 会变
   （推荐 id → 已保存岗位 id），用它做选中项与列表 key 就不会因为失配跳到别的岗位。 */
function splitKeyOf(role: RoleDetailView): string {
  return role.sourceUrl ?? role.key;
}

/* 列表筛选与维度覆盖判断共用同一份可筛选视图，避免两处口径不一致。 */
function filterableOf(view: RoleDetailView): FilterableRole {
  return {
    city: view.city,
    salary: view.salary,
    text: `${view.title} ${view.duties.join(" ")} ${view.requirements.join(" ")} ${view.paragraphs.join(" ")}`,
    facets: {
      salary: view.salaryBucket ?? undefined,
      exp: view.experience ?? undefined,
      edu: view.education ?? undefined,
      industry: view.industry ?? undefined,
      scale: view.scale ?? undefined,
    },
  };
}

/* 保存成功的推荐岗位立刻进前端状态：接口返回的已保存记录先挂在这里，
   不等岗位列表重新拉取，右栏按钮、左栏徽标与看板计数马上同步。 */
type SavedOverride = { record: RoleRecord; discoveryKey: string };

export default function RolesWorkspace() {
  const searchParams = useSearchParams();
  const viewParam = searchParams.get("view");
  const [view, setView] = useState<View>(viewParam === "saved" || viewParam === "pipeline" ? "pipeline" : "split");
  const [query, setQuery] = useState("");
  const [filters, setFilters] = useState<RoleFilters>(DEFAULT_FILTERS);

  const [roles, setRoles] = useState<RoleRecord[] | null>(null);
  const [rolesError, setRolesError] = useState<string | null>(null);
  const [rolesRefresh, setRolesRefresh] = useState(0);
  const [archivedRoles, setArchivedRoles] = useState<RoleRecord[] | null>(null);
  const [archivedOpen, setArchivedOpen] = useState(false);
  const [restoringId, setRestoringId] = useState<string | null>(null);
  const [profile, setProfile] = useState<PersonalProfile | null>(null);
  const [intent, setIntent] = useState<JobIntentSuggestion | null>(null);
  const [intentReady, setIntentReady] = useState(false);
  const [intentRefresh, setIntentRefresh] = useState(0);
  const [reportRoleIds, setReportRoleIds] = useState<Set<string>>(new Set());

  const [board, setBoard] = useState<Record<string, BoardColumn>>({});
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [anchor, setAnchor] = useState<DetailAnchor>("jd");
  const [matchFilter, setMatchFilter] = useState<MatchFilter>("all");
  const [drawerKey, setDrawerKey] = useState<string | null>(null);
  const [skipped, setSkipped] = useState<Record<string, boolean>>({});
  const [practices, setPractices] = useState<Record<string, PracticeState>>({});
  const [toast, setToast] = useState<RoleToastState | null>(null);
  const [pasteOpen, setPasteOpen] = useState(false);
  const [pasteBusy, setPasteBusy] = useState<string | null>(null);
  const [pasteError, setPasteError] = useState<string | null>(null);
  const [editing, setEditing] = useState<RoleRecord | null>(null);
  const [savingDiscovery, setSavingDiscovery] = useState<string | null>(null);
  const [savedOverrides, setSavedOverrides] = useState<Record<string, SavedOverride>>({});
  /* 用户点过「刷新推荐」之后，已经进看板的岗位不再出现在推荐列表里，避免重复出现。
     没点过之前保持原样：保存成功的那一刻岗位仍留在列表里，选中项不会跳走。 */
  const [excludeSaved, setExcludeSaved] = useState(false);
  /* 「查找已完成」提示条是否已经自动收起。 */
  const [noticeDismissed, setNoticeDismissed] = useState(false);
  const dismissToast = useCallback(() => setToast(null), []);
  const scheduleRef = useRef<Schedule | null>(null);
  const saveIdentities = useRef(new Map<string, string>());
  const { confirm, dialog: confirmDialog } = useConfirm();

  const confirmedTarget = intent?.status === "confirmed" ? intent.target ?? "" : "";
  const discoveryTarget = confirmedTarget
    && filters.exp === "在校生"
    && !/实习|在校/.test(confirmedTarget)
    ? `${confirmedTarget} 实习生`
    : confirmedTarget
      && filters.exp === "应届生"
      && !/校招|校园招聘|应届/.test(confirmedTarget)
      ? `${confirmedTarget} 校招`
      : confirmedTarget;
  const jobCity = profile?.basics.job_city?.trim() ?? "";
  const discovery = useJobDiscovery({
    enabled: intentReady && Boolean(discoveryTarget),
    target: discoveryTarget,
    city: filters.city !== "全国" ? filters.city : jobCity,
  });
  const comparisons = useRoleComparisons();

  const showToast = useCallback((message: string, undo: (() => void) | null = null) => {
    setToast({ key: Date.now(), message, undo });
  }, []);

  /* 确认求职方向：写回个人背景的 target 字段，与旧页同一套冲突处理。 */
  async function confirmTarget(direction: string): Promise<{ ok: true } | { ok: false; message: string }> {
    const target = direction.trim();
    if (!target) return { ok: false, message: "请选择或填写一个求职方向。" };
    try {
      const latest = await fetchProfile();
      const current = latest.content ?? EMPTY_PROFILE;
      if (current.basics.target.trim() !== target) {
        const snapshot = await saveProfile(latest.revision, { ...current, basics: { ...current.basics, target } }, crypto.randomUUID());
        if (!snapshot.content) throw new Error("保存结果缺少个人背景");
        setProfile(snapshot.content);
      } else {
        setProfile(current);
      }
      setIntent({ schema_version: "job-intent-suggestion-v1", profile_revision: latest.revision, status: "confirmed", target, candidates: [] });
      setIntentRefresh((value) => value + 1);
      return { ok: true };
    } catch (cause) {
      if (cause instanceof ProfileApiError && cause.status === 409) {
        return { ok: false, message: "个人背景已在其他位置更新。本次方向尚未覆盖任何字段，请稍后重试。" };
      }
      return { ok: false, message: "求职方向暂未保存。请检查服务连接后重试。" };
    }
  }

  /* 岗位列表：只读当前工作区的岗位；失败时保留上次结果并说明。 */
  useEffect(() => {
    let active = true;
    setRolesError(null);
    void retryAfterSessionRace(() => fetchRoles(false)).then((list) => {
      if (active) setRoles(list);
    }).catch(() => {
      if (active) setRolesError("暂时无法读取岗位。已显示的内容保留上次读取结果，请重试。");
    });
    return () => { active = false; };
  }, [rolesRefresh]);

  useEffect(() => { setBoard(readBoard()); }, []);

  /* 已归档岗位在看板视图下读取一次：折叠条上要显示条数，展开后直接列出。 */
  useEffect(() => {
    if (view !== "pipeline") return;
    let active = true;
    void retryAfterSessionRace(() => fetchRoles(true)).then((list) => {
      if (active) setArchivedRoles(list);
    }).catch(() => {
      if (active) setArchivedRoles(null);
    });
    return () => { active = false; };
  }, [view, rolesRefresh]);

  /* 求职方向与意向城市来自个人背景；读不到时岗位发现整体不发起，并如实说明。 */
  useEffect(() => {
    let active = true;
    setIntentReady(false);
    void (async () => {
      const [profileResult, intentResult] = await Promise.allSettled([
        retryAfterSessionRace(fetchProfile),
        retryAfterSessionRace(fetchJobIntent),
      ]);
      if (!active) return;
      setProfile(profileResult.status === "fulfilled" ? profileResult.value.content ?? EMPTY_PROFILE : null);
      setIntent(intentResult.status === "fulfilled" ? intentResult.value : null);
      setIntentReady(true);
    })();
    return () => { active = false; };
  }, [intentRefresh]);

  /* 哪些岗位已有可读报告：来自任务目录，按 role_id 归集。读不到时一律按「没有报告」处理，不编造。 */
  useEffect(() => {
    let active = true;
    void fetchTaskCatalog({ resultsOnly: true, limit: 100 })
      .then((page) => {
        if (!active) return;
        setReportRoleIds(new Set(page.items.map((item) => item.role_id).filter((id): id is string => Boolean(id))));
      })
      .catch(() => { if (active) setReportRoleIds(new Set()); });
    return () => { active = false; };
  }, [rolesRefresh]);

  const comparisonInput = useCallback((key: string) => {
    const entry = comparisons.entryOf(key);
    if (!entry) return { state: "loading" as const, error: null, requirements: [] };
    return { state: entry.state, error: entry.error, requirements: entry.requirements };
  }, [comparisons]);

  const savedViews = useMemo(() => {
    const list = roles ?? [];
    const known = new Set(list.map((role) => role.id));
    const extras = Object.values(savedOverrides)
      .filter((item) => !known.has(item.record.id))
      .map((item) => item.record);
    return [...list, ...extras].map((role) => {
      const entry = comparisons.entryOf(`saved:${role.id}`);
      /* 已保存岗位自己的对照结果优先；还没读回来时沿用同一份推荐记录的对照，
         避免保存成功后命中数闪一下归零。 */
      const override = savedOverrides[role.source_url ?? ""];
      const fallback = override ? comparisons.entryOf(override.discoveryKey) : null;
      const source = entry && entry.state !== "loading" ? entry : fallback ?? entry;
      return savedRoleView(role, source
        ? { state: source.state, error: source.error, requirements: source.requirements }
        : { state: "loading", error: null, requirements: [] });
    });
  }, [roles, savedOverrides, comparisons]);

  const savedBySource = useMemo(() => {
    const map = new Map<string, RoleRecord>();
    for (const role of roles ?? []) if (role.source_url) map.set(role.source_url, role);
    for (const item of Object.values(savedOverrides)) if (item.record.source_url) map.set(item.record.source_url, item.record);
    return map;
  }, [roles, savedOverrides]);

  /* 已进看板的岗位是否从推荐列表里排除，取决于用户是否刷新过推荐。 */
  const hiddenSources = useMemo(() => {
    if (!excludeSaved) return new Set<string>();
    const hidden = new Set<string>();
    for (const source of savedBySource.keys()) hidden.add(source);
    return hidden;
  }, [savedBySource, excludeSaved]);

  const discoveryViews = useMemo(() => {
    if (!discovery.comparisonAvailable) {
      return discovery.records.map((item) => discoveryRoleView(item, { state: "unavailable", error: null, requirements: [] }));
    }
    return discovery.records.map((item) => discoveryRoleView(item, comparisonInput(`nowcoder:${item.platform_job_id}`)));
  }, [discovery.records, discovery.comparisonAvailable, comparisonInput]);

  /* 发现列表里的岗位一旦保存进看板，就以已保存记录为准：对照结果与内容都来自工作区。 */
  const splitList = useMemo(() => {
    const seen = new Set<string>();
    const merged: RoleDetailView[] = [];
    for (const view of discoveryViews) {
      if (view.sourceUrl && hiddenSources.has(view.sourceUrl)) continue;
      const saved = view.sourceUrl ? savedBySource.get(view.sourceUrl) : undefined;
      /* 已在看板里的推荐岗位：保留来源记录的展示内容，只把身份换成已保存岗位，
         这样薪资、匹配度不会因为保存而凭空消失，选中项也不会跳走。 */
      const savedComparison = saved ? comparisons.entryOf(`saved:${saved.id}`) : null;
      const base = saved && view.kind === "discovery"
        ? asSavedRole(view, saved.id, savedComparison && savedComparison.state !== "loading"
          ? { state: savedComparison.state, error: savedComparison.error, requirements: savedComparison.requirements }
          : { state: "loading", error: null, requirements: [] })
        : view;
      if (seen.has(base.key)) continue;
      seen.add(base.key);
      merged.push(base);
    }
    return merged;
  }, [discoveryViews, hiddenSources, savedBySource, comparisons]);

  /* 看板只放已保存的岗位：加入看板就是一次真实的保存，不在浏览器里伪造一份。 */
  const boardViews = useMemo(() => {
    const byKey = new Map<string, RoleDetailView>();
    for (const view of savedViews) byKey.set(view.key, view);
    return [...byKey.values()];
  }, [savedViews]);

  /* 触发对照读取：进入视图的岗位都要有对照结果。 */
  useEffect(() => {
    for (const view of splitList.slice(0, 12)) {
      if (view.kind === "saved" && view.roleId) comparisons.ensureSaved(view.roleId);
      else if (view.kind === "discovery" && discovery.comparisonAvailable) {
        const item = discovery.records.find((record) => `nowcoder:${record.platform_job_id}` === view.key);
        if (item) comparisons.ensureDiscovery(item);
      }
    }
  }, [splitList, discovery.records, discovery.comparisonAvailable, comparisons]);

  useEffect(() => {
    if (view !== "pipeline") return;
    for (const view of boardViews.slice(0, 12)) {
      if (view.kind === "saved" && view.roleId) comparisons.ensureSaved(view.roleId);
      else if (view.kind === "discovery" && discovery.comparisonAvailable) {
        const item = discovery.records.find((record) => `nowcoder:${record.platform_job_id}` === view.key);
        if (item) comparisons.ensureDiscovery(item);
      }
    }
  }, [view, boardViews, discovery.records, discovery.comparisonAvailable, comparisons]);

  /* 排序按平滑后的命中比例（命中数 + 1）/（要求数 + 2）：1/1 = 100% 这种小样本
     不会压过真正对得上多条要求的岗位。没有对照结果的岗位排在最后。 */
  const filteredSplit = useMemo(() => {
    return splitList
      .filter((view) => !skipped[splitKeyOf(view)])
      .filter((view) => matchesFilters(filterableOf(view), filters))
      .filter((view) => searchMatches({ title: view.title, company: view.company, text: `${view.duties.join(" ")} ${view.requirements.join(" ")}` }, query))
      .sort((a, b) => (b.rank ?? -1) - (a.rank ?? -1));
  }, [splitList, skipped, filters, query]);

  /* 当前这轮岗位里没有数据依据的筛选维度：禁用而不是让用户选完后得到空列表。 */
  const unavailableFacets = useMemo(() => {
    const coverage = facetCoverage(splitList.map(filterableOf));
    return FACET_ORDER.filter((facet) => !coverage[facet]);
  }, [splitList]);

  /* 空结果时把现有岗位的城市分布说清楚，避免「筛了几个条件岗位就没了」的困惑。 */
  const citySummary = useMemo(() => {
    const counts = new Map<string, number>();
    for (const view of splitList) {
      for (const city of new Set((view.city ?? "").split(/[/、,，·\s]+/).map((part) => part.trim()).filter(Boolean))) {
        counts.set(city, (counts.get(city) ?? 0) + 1);
      }
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 6).map(([city, count]) => `${city} ${count}`).join(" · ");
  }, [splitList]);

  const activeFilterText = useMemo(() => [
    filters.city !== "全国" ? filters.city : null,
    ...FACET_ORDER.map((facet) => filters[facet] !== "不限" ? facetTriggerLabel(facet, filters[facet]) : null),
  ].filter(Boolean).join(" · "), [filters]);

  /* 查找完成后提示条 4 秒自动收起；进行中或失败时一直保留。 */
  useEffect(() => {
    if (discovery.phase !== "done" || noticeDismissed) return;
    const timer = window.setTimeout(() => setNoticeDismissed(true), 4000);
    return () => window.clearTimeout(timer);
  }, [discovery.phase, noticeDismissed]);
  useEffect(() => {
    if (discovery.phase !== "done") setNoticeDismissed(false);
  }, [discovery.phase]);

  useEffect(() => {
    if (!filteredSplit.length) return;
    if (selectedKey && filteredSplit.some((view) => splitKeyOf(view) === selectedKey)) return;
    if (selectedKey !== splitKeyOf(filteredSplit[0]!)) {
      setSelectedKey(splitKeyOf(filteredSplit[0]!));
      setMatchFilter("all");
      setAnchor("jd");
    }
  }, [filteredSplit, selectedKey]);

  const selectedRole = useMemo(() => {
    if (!selectedKey) return null;
    return filteredSplit.find((view) => splitKeyOf(view) === selectedKey) ?? null;
  }, [filteredSplit, selectedKey]);

  const boardCards = useMemo<BoardCard[]>(() => {
    return boardViews
      .map((view) => ({
        role: view,
        column: boardColumnOf(board, boardKeyOf(view)),
        hasReport: Boolean(view.roleId && reportRoleIds.has(view.roleId)),
      }))
      .filter((card) => searchMatches({ title: card.role.title, company: card.role.company, text: `${card.role.duties.join(" ")} ${card.role.requirements.join(" ")}` }, query));
  }, [boardViews, board, reportRoleIds, query]);

  const boardGaps = useMemo(() => {
    const gaps: Array<{ key: string; text: string; roleTitle: string; company: string | null; evidence: string }> = [];
    const seen = new Set<string>();
    for (const card of boardCards) {
      for (const row of card.role.matches) {
        if (row.hit) continue;
        /* 纯软素质套话不进「跨岗位待补重点」：补不补都练不出可验证的技能。
           同一句要求在多个岗位重复出现时只留一条，按文本去重统计。 */
        if (isSoftSkillRequirement(row.text)) continue;
        const identity = row.text.replace(/\s+/g, "").toLocaleLowerCase();
        if (seen.has(identity)) continue;
        seen.add(identity);
        gaps.push({ key: row.key, text: row.text, roleTitle: card.role.title, company: card.role.company, evidence: row.evidence ?? "" });
      }
    }
    return gaps;
  }, [boardCards]);

  const drawerRole = useMemo(
    () => (drawerKey ? boardViews.find((view) => view.key === drawerKey) ?? null : null),
    [boardViews, drawerKey],
  );

  const savedCount = boardCards.length;
  const compareHref = useMemo(() => {
    const ids = boardCards.map((card) => card.role.roleId).filter((id): id is string => Boolean(id)).slice(0, 3);
    if (ids.length < MIN_COMPARE_ROLES) return null;
    return "/roles/compare" + compareSelectionSearch(ids);
  }, [boardCards]);

  function changeView(next: View) {
    setView(next);
    const params = new URLSearchParams(window.location.search);
    params.set("view", next === "pipeline" ? "saved" : "split");
    const search = params.toString();
    window.history.replaceState(null, "", search ? `/roles?${search}` : "/roles");
    rememberListQuery(search ? `/roles?${search}` : "/roles");
  }

  function updateBoard(key: string, column: BoardColumn) {
    setBoard((current) => {
      const next = { ...current, [key]: column };
      writeBoard(next);
      return next;
    });
  }

  async function skipRole(view: RoleDetailView) {
    const key = splitKeyOf(view);
    const item = discovery.records.find((record) => record.source_url === view.sourceUrl);
    if (!item) { showToast("暂时无法跳过这个岗位，请稍后重试。"); return; }
    try {
      await setJobDismissal(item.platform_job_id, true);
    } catch {
      showToast("跳过没有保存，请检查连接后重试。");
      return;
    }
    setSkipped((current) => ({ ...current, [key]: true }));
    showToast(`已跳过「${view.title}」`, () => {
      void setJobDismissal(item.platform_job_id, false).then(() => {
        setSkipped((current) => {
          const next = { ...current };
          delete next[key];
          return next;
        });
        setSelectedKey(key);
        setToast({ key: Date.now(), message: "已恢复该岗位", undo: null });
      }).catch(() => showToast("恢复没有保存，请刷新后重试。"));
    });
  }

  async function addPractice(rowKey: string, text: string) {
    if (practices[rowKey]?.status === "adding" || practices[rowKey]?.status === "added") return;
    const [roleId, lineText] = rowKey.split(":");
    const requirementLine = Number(lineText);
    if (!roleId || !Number.isInteger(requirementLine) || requirementLine < 1) {
      setPractices((current) => ({ ...current, [rowKey]: { status: "failed", message: "这条要求尚未关联已保存岗位，请先加入看板。" } }));
      return;
    }
    setPractices((current) => ({ ...current, [rowKey]: { status: "adding", message: null } }));
    try {
      const schedule = scheduleRef.current ?? await fetchSchedule();
      scheduleRef.current = schedule;
      const next = await importRequirementItem(schedule.revision, roleId, requirementLine);
      scheduleRef.current = next;
      setPractices((current) => ({ ...current, [rowKey]: { status: "added", message: null } }));
      showToast("已将这条要求加入每日安排");
    } catch (cause) {
      const message = cause instanceof ScheduleApiError ? cause.message : "加入练习失败，请检查连接后重试。";
      setPractices((current) => ({ ...current, [rowKey]: { status: "failed", message } }));
    }
  }

  async function saveDiscovery(view: RoleDetailView) {
    const item = discovery.records.find((record) => `nowcoder:${record.platform_job_id}` === view.key);
    if (!item || savingDiscovery) return;
    setSavingDiscovery(view.key);
    const identityKey = item.source_url;
    const requestId = saveIdentities.current.get(identityKey) ?? crypto.randomUUID();
    saveIdentities.current.set(identityKey, requestId);
    try {
      const record = await saveNowcoderRole(item, requestId);
      saveIdentities.current.delete(identityKey);
      /* 后端对已存在的岗位直接返回原记录：这个岗位如果之前被移出看板，
         返回的仍是归档状态，并没有真的回到看板。不能把它当成保存成功。 */
      if (record.archived) {
        showToast("这个岗位之前已移出看板，请到下方「已移出看板」里恢复。");
        return;
      }
      /* 保存成功后立刻在前端状态里把这份推荐标记为已保存：选中项的 key 是来源链接，
         不随记录 id 变化，所以右栏原地切成「开始准备此岗位 / 已在看板」，
         左栏出现「关注中」徽标，看板计数同步 +1，不会跳到别的岗位。 */
      setSavedOverrides((current) => ({
        ...current,
        [identityKey]: { record, discoveryKey: `nowcoder:${item.platform_job_id}` },
      }));
      setSelectedKey(identityKey);
      comparisons.ensureSaved(record.id);
      setRolesRefresh((value) => value + 1);
      showToast("已加入「我的岗位看板」");
    } catch (cause) {
      const message = cause instanceof RoleApiError && ["JOB_POSTING_NOT_FOUND", "JOB_POSTING_VERSION_CONFLICT"].includes(cause.code ?? "")
        ? "这份牛客岗位已过期或内容已更新，请刷新推荐后再试。"
        : "保存结果尚未确认，请重试。重复保存不会覆盖已有岗位。";
      showToast(message);
    } finally {
      setSavingDiscovery(null);
    }
  }

  async function submitPaste(input: PasteRoleInput) {
    setPasteBusy(input.mode === "url" ? "正在解析招聘页面…" : "正在保存岗位…");
    setPasteError(null);
    try {
      let title = input.title;
      let company = input.company;
      let location = "";
      let text = input.text;
      if (input.mode === "url") {
        const parsed = await parseRoleUrl(input.url);
        title = parsed.title;
        company = parsed.company ?? "";
        location = parsed.location ?? "";
        text = parsed.description;
      }
      await saveRole({
        id: crypto.randomUUID(),
        expected_revision: 0,
        request_id: crypto.randomUUID(),
        title,
        company: company || null,
        location: location || null,
        source_kind: input.mode === "url" ? "user_url" : "manual",
        source_url: input.mode === "url" ? input.url : null,
        description: text,
      });
      setPasteOpen(false);
      setRolesRefresh((value) => value + 1);
      setView("pipeline");
      showToast("岗位已加入「我的岗位看板」");
    } catch (cause) {
      if (input.mode === "url" && cause instanceof RoleApiError && cause.code) {
        const reasons: Record<string, string> = {
          UNSUPPORTED_URL: "暂只支持牛客的 HTTPS 公开岗位链接。",
          ROBOTS_DISALLOWED: "招聘平台不允许自动读取此页面，请切换为「粘贴 JD 文本」。",
          ROBOTS_UNAVAILABLE: "暂时无法核实招聘平台的页面访问规则，请切换为「粘贴 JD 文本」。",
          REDIRECT_DENIED: "页面发生跳转，请打开招聘页面后复制最终链接。",
          JOB_UNAVAILABLE: "岗位已下架或链接已失效。",
          SOURCE_TIMEOUT: "招聘页面读取超时。",
          JOB_DETAILS_NOT_FOUND: "未找到完整职位信息，页面可能需要登录或无法公开读取。",
          MULTIPLE_JOBS_FOUND: "此页面包含多个岗位，请复制单个职位的详情链接。",
          JOB_DETAILS_TOO_LONG: "职位内容超出导入上限，请手动整理岗位要求。",
          ROLE_PARSE_RATE_LIMITED: "读取岗位链接过于频繁，请稍后再试。",
          ROLE_PARSE_RATE_LIMIT_UNAVAILABLE: "岗位链接读取服务暂时不可用。",
        };
        setPasteError(reasons[cause.code] ?? "暂时无法读取该招聘页面。");
        return;
      }
      setPasteError(cause instanceof RoleApiError && cause.status === 409
        ? "这个岗位已在其他位置更新，请刷新列表后再试。"
        : "保存失败，岗位内容尚未同步。请检查服务连接后重试。");
    } finally {
      setPasteBusy(null);
    }
  }

  async function restoreRole(role: RoleRecord) {
    if (restoringId) return;
    setRestoringId(role.id);
    try {
      await saveRole({
        id: role.id,
        expected_revision: role.revision,
        request_id: crypto.randomUUID(),
        title: role.title,
        company: role.company,
        location: role.location,
        source_kind: role.source_kind,
        source_url: role.source_url,
        description: role.description,
        archived: false,
      });
      setRolesRefresh((value) => value + 1);
      showToast(`已恢复「${role.title}」`);
    } catch {
      showToast("恢复没有成功，请检查连接后重试。");
    } finally {
      setRestoringId(null);
    }
  }

  const boardEmpty = roles !== null && !boardCards.length;
  const filtersActive = filters.city !== "全国" || Object.entries(filters).some(([key, value]) => key !== "city" && value !== "不限");

  return (
    <div className="flex w-full min-w-0 flex-1 flex-col gap-4 pb-16">
      <header className="flex flex-col justify-between gap-3 sm:flex-row sm:items-end">
        <div className="min-w-0">
          <h1 className="m-0 text-[22px] leading-tight font-semibold tracking-[-0.025em] text-slate-900 sm:text-[24px]">目标岗位</h1>
          <p className="m-0 mt-1 text-[13px] text-slate-500">先看 JD 判断岗位是否值得投递，再对照你的背景把短板直接加入练习。</p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <button type="button" onClick={() => { setPasteError(null); setPasteOpen(true); }} className={cn(BTN_GHOST, "h-8 cursor-pointer px-3 text-[12.5px] font-medium text-slate-800")}>
            <Link2 className="size-3.5 text-slate-500" />
            粘贴招聘链接
          </button>
            <button
              type="button"
              onClick={() => {
                /* 刷新推荐 = 换一批记录：本次会话保存的岗位不再需要留在列表里占位，
                   已经进看板的岗位一律从推荐列表中排除。 */
                setExcludeSaved(true);
                discovery.refresh();
              }}
            disabled={!intentReady || !discoveryTarget || discovery.phase === "loading" || discovery.phase === "running"}
            className={cn(BTN_PRIMARY, "h-8 cursor-pointer px-3.5 text-[12.5px] font-medium")}
          >
            <RefreshCw className={cn("size-3.5", discovery.phase === "running" && "animate-spin")} />
            刷新推荐
          </button>
        </div>
      </header>

      {discovery.phase !== "idle" && (discovery.message || discovery.error) && !noticeDismissed ? (
        <div
          className={cn(
            "flex items-center justify-between gap-3 rounded-lg px-3.5 py-2 text-[12px] ring-1",
            discovery.error
              ? "bg-amber-50/75 text-amber-800 ring-amber-500/20"
              : "bg-blue-50/75 text-[#0052cc] ring-blue-500/15",
          )}
          role={discovery.error ? "alert" : "status"}
        >
          <div className="flex min-w-0 items-center gap-2 font-medium">
            {discovery.error ? (
              <AlertCircle className="size-3.5 shrink-0 text-amber-600" />
            ) : (
              <span aria-hidden="true" className={cn("size-2 shrink-0 rounded-full", discovery.phase === "running" || discovery.phase === "loading" ? "animate-pulse bg-[#0066ff]" : "bg-emerald-500")} />
            )}
            <span className="min-w-0">{discovery.error ?? discovery.message}</span>
          </div>
          {discovery.checkedAt ? (
            <span className="shrink-0 text-[11.5px] font-normal text-slate-500 tabular-nums">
              {discovery.phase === "done" ? "刚刚" : discovery.checkedAt.toLocaleTimeString("zh-CN", { hour12: false })}
            </span>
          ) : null}
        </div>
      ) : null}

      {intentReady && intent?.status === "suggested" ? (
        <RoleIntentPanel key={intent.profile_revision} intent={intent} onConfirm={confirmTarget} />
      ) : null}

      {!intentReady ? (
        <p className="m-0 text-[12.5px] text-slate-500" role="status">正在读取求职方向与意向城市…</p>
      ) : !discoveryTarget ? (
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 rounded-lg bg-[#f8fafc] px-3.5 py-2.5 text-[12.5px] text-slate-600 ring-1 ring-slate-900/[0.06]">
          <span>
            {intent?.status === "suggested"
              ? "求职方向还没有确认，岗位推荐不会自动发起。"
              : intent?.status === "insufficient"
                ? "个人背景依据不足，系统不会猜测求职方向。"
                : "还没有求职方向，岗位推荐不会自动发起。"}
          </span>
          <Link className="font-medium text-[#0066ff] no-underline hover:underline" href="/profile">前往个人背景</Link>
        </div>
      ) : null}

      {rolesError ? (
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 rounded-lg bg-amber-50/75 px-3.5 py-2.5 text-[12.5px] text-amber-800 ring-1 ring-amber-500/20" role="alert">
          <span>{rolesError}</span>
          <button type="button" onClick={() => setRolesRefresh((value) => value + 1)} className="cursor-pointer border-0 bg-transparent p-0 font-medium text-amber-900 underline-offset-2 hover:underline">
            重新读取
          </button>
        </div>
      ) : null}

      <section className="flex flex-col justify-between gap-2.5 sm:flex-row sm:items-center">
        <div className="inline-flex w-fit rounded-lg bg-slate-200/65 p-0.5 ring-1 ring-slate-900/[0.05]" role="tablist" aria-label="岗位视图">
          {VIEW_TABS.map((tab) => {
            const Icon = tab.icon;
            const active = view === tab.key;
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => changeView(tab.key)}
                className={cn(
                  "inline-flex cursor-pointer items-center gap-1.5 rounded-[6px] border-0 bg-transparent px-3 py-1 text-[12.5px] font-medium transition-all",
                  active ? "bg-white text-slate-900 shadow-sm" : "text-slate-500 hover:text-slate-800",
                )}
              >
                <Icon className={cn("size-3.5", active && "text-[#0066ff]")} />
                <span>{tab.label}</span>
                {tab.key === "pipeline" ? (
                  <span className="rounded bg-slate-200/80 px-1.5 text-[11px] text-slate-600 tabular-nums">{savedCount}</span>
                ) : null}
              </button>
            );
          })}
        </div>

        <div className="relative w-full sm:w-[280px]">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-3.5 -translate-y-1/2 text-slate-400" />
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            className={cn(SAAS_INPUT, "h-8 py-1.5 pr-3 pl-8 text-[12.5px]")}
            placeholder={view === "pipeline" ? "在我的岗位中搜索…" : "搜索岗位名称、公司或技术关键词…"}
            aria-label={view === "pipeline" ? "在我的岗位中搜索" : "搜索岗位名称、公司或技术关键词"}
          />
        </div>
      </section>

      {/* BOSS 7 维筛选只在「发现与对照」展示，切到看板必须隐藏。 */}
      {view === "split" ? (
        <RoleFilterBar
          filters={filters}
          unavailableFacets={unavailableFacets}
          onChange={setFilters}
          onReset={() => { setFilters(DEFAULT_FILTERS); setQuery(""); }}
        />
      ) : null}

      {view === "split" ? (
        <section className="grid grid-cols-1 items-start gap-4 lg:grid-cols-12">
          <div className={cn(SURFACE_CARD, "flex flex-col overflow-hidden lg:col-span-5")}>
            <div className="flex items-center justify-between border-b border-slate-900/[0.06] bg-[#fafbfc] px-4 py-2.5 text-[11.5px] text-slate-500">
              <span>
                共 <span className="font-semibold text-slate-700 tabular-nums">{filteredSplit.length}</span> 个岗位 · 按匹配度排序
              </span>
            </div>
            <div className="max-h-[720px] divide-y divide-slate-900/[0.06] overflow-y-auto">
              {filteredSplit.length ? filteredSplit.map((view) => (
                <RoleListRow
                  key={splitKeyOf(view)}
                  role={view}
                  selected={splitKeyOf(view) === selectedKey}
                  boardLabel={view.roleId ? boardColumnOf(board, view.roleId) : null}
                  onSelect={() => { setSelectedKey(splitKeyOf(view)); setMatchFilter("all"); setAnchor("jd"); }}
                  onSkip={() => skipRole(view)}
                />
              )) : (
                <div className="space-y-2 p-10 text-center">
                  <p className="m-0 text-[13px] font-medium text-slate-700">
                    {discovery.phase === "loading" || discovery.phase === "running"
                      ? "正在查找岗位…"
                      : filtersActive ? "没有同时满足所选条件的岗位" : "当前方向还没有匹配岗位"}
                  </p>
                  {filtersActive ? (
                    <>
                      <p className="m-0 text-[12px] text-slate-500">当前条件：{activeFilterText}</p>
                      {citySummary ? (
                        <p className="m-0 text-[12px] leading-relaxed text-slate-400">
                          现有 {splitList.length} 个推荐岗位分布：{citySummary}。可以清空筛选，或点右上角「刷新推荐」按你的求职方向重新查找。
                        </p>
                      ) : null}
                      <button type="button" onClick={() => { setFilters(DEFAULT_FILTERS); setQuery(""); }} className="cursor-pointer border-0 bg-transparent p-0 text-[12px] font-medium text-[#0066ff] hover:underline">
                        清空筛选条件
                      </button>
                    </>
                  ) : (
                    <button type="button" onClick={() => { setPasteError(null); setPasteOpen(true); }} className="cursor-pointer border-0 bg-transparent p-0 text-[12px] font-medium text-[#0066ff] hover:underline">
                      粘贴招聘链接添加岗位
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>

          <div className="min-w-0 lg:sticky lg:top-5 lg:col-span-7">
            <RoleDetailPane
              role={selectedRole}
              anchor={anchor}
              onAnchor={setAnchor}
              filter={matchFilter}
              onFilter={setMatchFilter}
              practices={practices}
              onAddPractice={(rowKey, text) => void addPractice(rowKey, text)}
              inBoard={selectedRole?.kind === "saved"}
              hasReport={Boolean(selectedRole?.roleId && reportRoleIds.has(selectedRole.roleId))}
              saving={savingDiscovery === selectedRole?.key}
              onSaveToBoard={selectedRole?.kind === "discovery" ? () => void saveDiscovery(selectedRole) : null}
              emptyHint={filteredSplit.length ? "请选择一个岗位查看详情" : "请放宽筛选条件或手动粘贴链接"}
            />
          </div>
        </section>
      ) : (
        <section className="space-y-4">
          {boardEmpty ? (
            <div className={cn(SURFACE_CARD, "p-10 text-center")}>
              <p className="m-0 text-[13px] font-medium text-slate-700">看板里还没有岗位</p>
              <p className="m-0 mt-1 text-[12px] text-slate-500">粘贴招聘链接添加第一个目标岗位，或在「发现与对照」里把感兴趣的岗位加入看板。</p>
              <button type="button" onClick={() => { setPasteError(null); setPasteOpen(true); }} className={cn(BTN_PRIMARY, "mt-4 h-8 cursor-pointer px-3.5 text-[12.5px] font-medium")}>
                添加岗位
              </button>
            </div>
          ) : (
            <RoleBoard
              cards={boardCards}
              onOpen={(key) => { setDrawerKey(key); setMatchFilter("all"); }}
              onColumn={(key, column: BoardColumn) => {
                updateBoard(key, column);
                showToast(`已移动至「${column}」`);
              }}
              onAdd={() => { setPasteError(null); setPasteOpen(true); }}
              gaps={boardGaps}
              practices={practices}
              onAddPractice={(rowKey, text) => void addPractice(rowKey, text)}
              compareHref={compareHref}
            />
          )}

          {/* 移出看板的岗位归档保留原文，随时可以在这里恢复：默认只是一行折叠条。 */}
          <div className="rounded-lg bg-white ring-1 ring-slate-900/[0.06]">
            <button
              type="button"
              aria-expanded={archivedOpen}
              onClick={() => setArchivedOpen((open) => !open)}
              className="flex h-10 w-full cursor-pointer items-center justify-between gap-3 rounded-lg border-0 bg-transparent px-4 text-left text-[12.5px] font-medium text-slate-600 transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:ring-2 focus-visible:ring-[#0066ff] focus-visible:outline-none"
            >
              <span>
                已移出看板
                {archivedRoles?.length ? <span className="ml-1 text-slate-400 tabular-nums">({archivedRoles.length})</span> : null}
              </span>
              <span className="text-[12px] text-slate-400">{archivedOpen ? "收起" : "展开"}</span>
            </button>
            {archivedOpen ? (
              archivedRoles === null ? (
                <p className="m-0 border-t border-slate-900/[0.05] px-4 py-2.5 text-[12px] text-slate-500" role="status">正在读取已移出看板的岗位…</p>
              ) : !archivedRoles.length ? (
                <p className="m-0 border-t border-slate-900/[0.05] px-4 py-2.5 text-[12px] text-slate-500">没有已移出看板的岗位。</p>
              ) : (
                <ul className="m-0 list-none divide-y divide-slate-900/[0.05] border-t border-slate-900/[0.05] p-0">
                  {archivedRoles.map((role) => (
                    <li key={role.id} className="flex min-w-0 items-center justify-between gap-3 px-4 py-2">
                      <span className="min-w-0 truncate text-[12.5px] text-slate-700">
                        {role.title}
                        <span className="ml-1.5 text-[11.5px] text-slate-400">{role.company || "公司未填写"}</span>
                      </span>
                      <button
                        type="button"
                        disabled={restoringId === role.id}
                        onClick={() => void restoreRole(role)}
                        className="shrink-0 cursor-pointer border-0 bg-transparent p-0 text-[12px] font-medium text-[#0066ff] hover:underline disabled:cursor-not-allowed"
                      >
                        {restoringId === role.id ? "正在恢复…" : "恢复到看板"}
                      </button>
                    </li>
                  ))}
                </ul>
              )
            ) : null}
          </div>
        </section>
      )}

      <RoleBoardDrawer
        role={drawerRole}
        column={drawerRole ? boardColumnOf(board, boardKeyOf(drawerRole)) : "关注中"}
        hasReport={Boolean(drawerRole?.roleId && reportRoleIds.has(drawerRole.roleId))}
        filter={matchFilter}
        onFilter={setMatchFilter}
        practices={practices}
        onAddPractice={(rowKey, text) => void addPractice(rowKey, text)}
        onColumn={(column) => {
          if (!drawerRole) return;
          updateBoard(boardKeyOf(drawerRole), column);
          showToast(`已移动至「${column}」`);
        }}
        onEdit={drawerRole?.roleId ? () => {
          const record = roles?.find((role) => role.id === drawerRole.roleId) ?? null;
          if (record) { setDrawerKey(null); setEditing(record); }
        } : undefined}
        onRemove={() => {
          if (!drawerRole) return;
          void (async () => {
            const record = drawerRole.roleId ? roles?.find((role) => role.id === drawerRole.roleId) : undefined;
            if (!record) {
              showToast("这个岗位已不在工作区列表中，刷新后再试。");
              setDrawerKey(null);
              return;
            }
            const confirmed = await confirm({
              title: `把「${drawerRole.title}」移出看板？`,
              description: "移出看板后这个岗位会被归档，岗位原文与已有任务记录保留，可随时恢复。",
              confirmLabel: "移出看板",
              danger: true,
            });
            if (!confirmed) return;
            try {
              await saveRole({
                id: record.id,
                expected_revision: record.revision,
                request_id: crypto.randomUUID(),
                title: record.title,
                company: record.company,
                location: record.location,
                source_kind: record.source_kind,
                source_url: record.source_url,
                description: record.description,
                archived: true,
              });
              setRolesRefresh((value) => value + 1);
            } catch {
              showToast("移出看板没有成功，请检查连接后重试。");
              return;
            }
            setDrawerKey(null);
            showToast("已移出看板");
          })();
        }}
        onClose={() => setDrawerKey(null)}
      />

      <PasteRoleDrawer
        open={pasteOpen}
        busy={pasteBusy !== null}
        busyLabel={pasteBusy ?? ""}
        error={pasteError}
        onClose={() => setPasteOpen(false)}
        onSubmit={(input) => void submitPaste(input)}
      />

      <RoleEditDrawer
        role={editing}
        onClose={() => setEditing(null)}
        onSaved={() => { setEditing(null); setRolesRefresh((value) => value + 1); showToast("岗位已保存"); }}
      />

      <RoleToast toast={toast} onDismiss={dismissToast} />
      {confirmDialog}
    </div>
  );
}
