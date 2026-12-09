"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { fetchResultCatalog, fetchTaskCatalog, type CatalogItem } from "../../lib/task-catalog";
import { remainingGoal } from "../../lib/goal-label";
import { fetchPreferences, formatPreferenceTime, type DisplayTimezone } from "../../lib/preferences-api";
import { fetchPreparationDrafts, fetchRoles, latestDraftsByRole, RoleApiError, type PreparationDeliverable,
  type PreparationDraftGroup, type RoleRecord } from "../../lib/roles-api";
import {
  parseTaskCatalogFilters, taskCatalogHref, taskHrefWithCatalog, type TaskCatalogFilters,
} from "../../lib/task-history";
import PageHeader, { Surface } from "../ui/page-header";
import { EmptyState, ErrorNotice, LoadingRegion } from "../ui/states";
import WorkspaceEmpty from "../ui/workspace-empty";
import StatusLabel from "../ui/status";
import { Button } from "../ui/shadcn";
import { FilterSelect, SearchInput, Toolbar, ToolbarSpacer } from "../ui/toolbar";

const filters = [
  { value: "", label: "全部状态" }, { value: "queued", label: "排队中" },
  { value: "running", label: "执行中" }, { value: "waiting_user", label: "等待补充或确认" },
  { value: "paused", label: "已暂停" }, { value: "retry_wait", label: "等待恢复" },
  { value: "reconciling", label: "核对中" }, { value: "succeeded", label: "已生成" },
  { value: "partial", label: "部分生成" }, { value: "failed", label: "已中断" },
  { value: "cancelled", label: "已取消" },
];

const PREVIEW_COUNT = 6;

function GoalLine({ goal, title }: { goal: string; title: string }) {
  const text = remainingGoal(goal, title);
  if (!text) return null;
  return <p className="mt-1 mb-0 text-12 leading-[1.6] text-ink-muted [overflow-wrap:anywhere]">{text}</p>;
}

function shortDate(value: string | null | undefined, timezone: DisplayTimezone): string {
  if (!value) return "—";
  const [month, day] = formatPreferenceTime(value, timezone).slice(5, 10).split("/");
  if (!month || !day) return "—";
  return `${Number(month)}月${Number(day)}日`;
}

export function SavedDrafts({ timezone }: { timezone: DisplayTimezone }) {
  const [drafts, setDrafts] = useState<PreparationDraftGroup[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    void fetchPreparationDrafts()
      .then((items) => { if (active) setDrafts(latestDraftsByRole(items)); })
      .catch((cause) => {
        if (!active) return;
        setError(cause instanceof RoleApiError && cause.status === 401
          ? "登录后可找回此账号保存的草案。"
          : "暂时无法读取已保存的草案。");
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [attempt]);

  return <div className="min-w-0">
    {loading ? <LoadingRegion label="正在读取已保存的草案…" /> : null}
    {!loading && error ? <ErrorNotice actions={
      <Button variant="secondary" size="sm" type="button"
        onClick={() => setAttempt((value) => value + 1)}>重试读取草案</Button>
    }>{error}</ErrorNotice> : null}
    {!loading && !error && !drafts.length
      ? <p className="py-2 m-0 text-12 leading-[1.6] text-ink-muted">暂无已保存的草案。</p>
      : null}
    {!loading && !error && drafts.length ? <ul className="m-0 list-none border-t border-line-quiet p-0">
      {drafts.map((draft) => <li key={draft.id} className="group flex items-center gap-4 border-b border-line-quiet py-2.5 last:border-b-0">
        <div className="flex min-w-0 flex-1 items-baseline gap-2.5">
          <Link className="min-w-0 truncate text-13 font-(--weight-control) text-ink no-underline group-hover:text-action" href={`/research/new?draftId=${encodeURIComponent(draft.id)}`}>{draft.role_title}</Link>
          {draft.count > 1 ? <span className="flex-none text-12 tabular-nums text-ink-muted">{draft.count} 份</span> : null}
        </div>
        <time className="flex-none text-12 tabular-nums text-ink-muted">{formatPreferenceTime(draft.created_at, timezone)}</time>
        <Link className="flex-none text-12 font-(--weight-control) text-ink-secondary no-underline hover:text-action" href={`/research/new?draftId=${encodeURIComponent(draft.id)}`}>继续准备</Link>
      </li>)}
    </ul> : null}
  </div>;
}

export default function TaskCatalog({ resultsOnly = false }: { resultsOnly?: boolean }) {
  const params = useSearchParams();
  const catalogFilters = parseTaskCatalogFilters(params, resultsOnly);
  const { query: appliedQuery, status, roleId, taskKind, deliverable, dateFrom, dateTo } = catalogFilters;
  const [timezone, setTimezone] = useState<DisplayTimezone>("Asia/Shanghai");
  const [timezoneFallback, setTimezoneFallback] = useState(false);
  const [rows, setRows] = useState<CatalogItem[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [query, setQuery] = useState(appliedQuery);
  const [roles, setRoles] = useState<RoleRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);
  // 每个岗位组内“更早版本”的展开状态，与显示其余岗位组的 expanded 相互独立。
  const [openGroups, setOpenGroups] = useState<Set<string>>(() => new Set());
  const generation = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const busy = useRef(false);
  useEffect(() => { setQuery(appliedQuery); }, [appliedQuery]);
  useEffect(() => {
    let active = true;
    void fetchPreferences().then((value) => { if (active) setTimezone(value.timezone); })
      .catch(() => { if (active) setTimezoneFallback(true); });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    let active = true;
    void Promise.allSettled([fetchRoles(), fetchRoles(true)]).then(([current, archived]) => {
      if (!active) return;
      const rolesById = new Map<string, RoleRecord>();
      for (const result of [current, archived]) {
        if (result.status !== "fulfilled") continue;
        for (const role of result.value) {
          if (!rolesById.has(role.id)) rolesById.set(role.id, role);
        }
      }
      setRoles([...rolesById.values()]);
    });
    return () => { active = false; };
  }, []);
  const load = useCallback(async (next?: string) => {
    if (next && busy.current) return;
    controller.current?.abort();
    const abort = new AbortController();
    controller.current = abort;
    const current = ++generation.current;
    busy.current = true; setLoading(true); setError(null);
    if (!next) { setRows([]); setCursor(null); }
    try {
      if (resultsOnly) {
        // 报告按岗位合并版本；一次取前 100 条，更多记录由底部显式继续加载，
        // 避免第 101 条以后静默消失，也不与组内“查看 N 个版本”争夺同一件事。
        const page = await fetchResultCatalog({
          pages: 5, query: appliedQuery, status, roleId,
          taskKind: taskKind as CatalogItem["task_kind"] | "",
          deliverable: deliverable as PreparationDeliverable | "",
          dateFrom, dateTo, timezone, cursor: next, signal: abort.signal,
        });
        if (current !== generation.current) return;
        setRows((previous) => {
          const items = next ? [...previous, ...page.items] : page.items;
          return [...new Map(items.map((item) => [item.task_id, item])).values()];
        });
        setCursor(page.next_cursor);
      } else {
        const page = await fetchTaskCatalog({
          resultsOnly, query: appliedQuery, status, roleId,
          taskKind: taskKind as CatalogItem["task_kind"] | "",
          deliverable: deliverable as PreparationDeliverable | "",
          dateFrom, dateTo, timezone, cursor: next, signal: abort.signal,
        });
        if (current !== generation.current) return;
        setRows((previous) => {
          const items = next ? [...previous, ...page.items] : page.items;
          return [...new Map(items.map((item) => [item.task_id, item])).values()];
        });
        setCursor(page.next_cursor);
      }
    } catch {
      if (current === generation.current && !abort.signal.aborted) setError("暂时无法读取记录，请检查连接后重试。");
    } finally {
      if (current === generation.current) { setLoading(false); busy.current = false; }
    }
  }, [resultsOnly, appliedQuery, status, roleId, taskKind, deliverable, dateFrom, dateTo, timezone]);
  useEffect(() => { void load(); return () => { ++generation.current; controller.current?.abort(); }; }, [load]);
  function updateFilters(changes: Partial<TaskCatalogFilters>) {
    const current = parseTaskCatalogFilters(new URLSearchParams(window.location.search), resultsOnly);
    window.history.replaceState(null, "", taskCatalogHref(resultsOnly, { ...current, ...changes }));
  }
  function search(event: FormEvent) {
    event.preventDefault();
    const value = query.trim().slice(0, 200);
    const current = parseTaskCatalogFilters(new URLSearchParams(window.location.search), resultsOnly);
    if (value === current.query) void load();
    else updateFilters({ query: value });
  }
  const hasFilters = Boolean(appliedQuery || status || roleId || taskKind || deliverable || dateFrom || dateTo);
  const hasAdvancedFilters = Boolean(roleId || taskKind || deliverable || dateFrom || dateTo);
  function clearFilters() {
    setQuery("");
    window.history.replaceState(null, "", taskCatalogHref(resultsOnly, {
      query: "", status: "", roleId: "", taskKind: "", deliverable: "", dateFrom: "", dateTo: "",
    }));
  }
  function taskLink(path: string) {
    return taskHrefWithCatalog(path, catalogFilters, resultsOnly);
  }
  const allResultGroups = (() => {
    const groups = new Map<string, CatalogItem[]>();
    for (const row of rows) {
      const key = `${row.role_title ?? ""}\u0000${row.goal.trim()}`;
      const bucket = groups.get(key);
      if (bucket) bucket.push(row); else groups.set(key, [row]);
    }
    return [...groups.values()];
  })();
  const resultGroups = expanded ? allResultGroups : allResultGroups.slice(0, PREVIEW_COUNT);
  const hiddenTasks = allResultGroups.length - resultGroups.length;
  const deliverableLabels: Record<PreparationDeliverable, string> = {
    gap_report: "岗位匹配报告",
    skill_recommendations: "技能提升建议",
    interview_checklist: "练习清单",
  };
  // 成果按岗位聚合成侧栏，回答“每个岗位积累了多少版”，而不是再列一遍任务。
  const roleSummary = (() => {
    const map = new Map<string, { roleId: string | null; title: string; count: number; href: string }>();
    for (const group of allResultGroups) {
      const latest = group[0]!;
      const key = latest.role_id ?? latest.role_title ?? "未关联岗位";
      const title = latest.role_title ?? "未关联岗位";
      const href = latest.report_available ? taskLink(`/research/${latest.task_id}/report`) : taskLink(`/research/${latest.task_id}`);
      const existing = map.get(key);
      if (existing) { existing.count += group.length; continue; }
      map.set(key, { roleId: latest.role_id, title, count: group.length, href });
    }
    return [...map.values()].sort((a, b) => b.count - a.count);
  })();
  const pendingRoles = roles.filter((role) => !role.archived && !roleSummary.some((entry) => entry.roleId === role.id)).slice(0, 4);
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-5 *:min-w-0">
      <PageHeader title={resultsOnly ? "我的报告" : "准备记录"}
        stats={rows.length ? [
          { label: resultsOnly ? "岗位" : "目标", value: resultsOnly ? allResultGroups.length : new Set(rows.map((row) => `${row.role_title ?? ""}\u0000${row.goal.trim()}`)).size, hint: "个" },
          { label: resultsOnly ? "报告" : "记录", value: rows.length, hint: resultsOnly ? "份" : "项" },
          { label: "最近更新", value: shortDate(rows[0]?.completed_at ?? rows[0]?.created_at, timezone) },
        ] : undefined}
        actions={rows.length || hasFilters || loading || error ? <Button asChild><Link href="/research/new">新建面试准备</Link></Button> : undefined} />
      {rows.length || hasFilters || loading || error ? <div className="flex min-w-0 flex-1 flex-col gap-5">
      <form className="min-w-0 border-b border-line pb-3" onSubmit={search}>
        <Toolbar className="mb-0 flex-wrap items-center gap-2 max-md:items-stretch">
          <SearchInput value={query} onChange={setQuery} label={resultsOnly ? "搜索报告" : "搜索准备记录"} placeholder="搜索准备目标或任务 ID，回车确认" fluid />
          <FilterSelect label="按状态筛选" value={status} onChange={(value) => updateFilters({ status: value })}
            options={resultsOnly ? filters.filter((item) => ["", "succeeded", "partial"].includes(item.value)) : filters} />
          <details className="relative [&>summary]:list-none [&>summary]:cursor-pointer [&>summary]:rounded-control [&>summary]:border [&>summary]:border-line-strong [&>summary]:bg-paper [&>summary]:px-3 [&>summary]:py-[7px] [&>summary]:text-12 [&>summary]:text-ink-secondary [&>summary]:marker:content-none [&>summary::-webkit-details-marker]:hidden hover:[&>summary]:bg-surface-row open:[&>summary]:bg-surface-row open:[&>summary]:text-ink">
            <summary>更多筛选{hasAdvancedFilters ? " · 已启用" : ""}</summary>
            <div className="absolute right-0 top-full z-20 mt-1 grid w-[420px] gap-3 rounded-card border border-line bg-paper p-4 shadow-(--shadow-float) max-md:static max-md:w-full max-md:shadow-none">
              <label className="grid gap-1 text-12 text-ink-muted">岗位
                <select className="h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-12 text-ink" value={roleId} onChange={(event) => updateFilters({ roleId: event.target.value })}>
                  <option value="">全部岗位</option>
                  {roles.map((role) => <option key={role.id} value={role.id}>{`${role.title}${role.company ? ` · ${role.company}` : ""}${role.archived ? "（已归档）" : ""}`}</option>)}
                </select>
              </label>
              <label className="grid gap-1 text-12 text-ink-muted">任务类型
                <select className="h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-12 text-ink" value={taskKind} onChange={(event) => updateFilters({ taskKind: event.target.value })}>
                  <option value="">全部类型</option><option value="interview_preparation">面试准备</option>
                  <option value="profile_report">简历分析报告</option><option value="source_research">资料整理</option>
                </select>
              </label>
              {resultsOnly ? <label className="grid gap-1 text-12 text-ink-muted">报告类型
                <select className="h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-12 text-ink" value={deliverable} onChange={(event) => updateFilters({ deliverable: event.target.value })}>
                  <option value="">全部报告类型</option><option value="gap_report">岗位匹配分析</option>
                  <option value="skill_recommendations">技能提升建议</option><option value="interview_checklist">面试检查清单</option>
                </select>
              </label> : null}
              <div className="grid gap-1 text-12 text-ink-muted" role="group" aria-label="日期范围">
                <span>{resultsOnly ? "生成时间" : "创建时间"}（{timezone}）</span>
                <div className="flex items-center gap-2">
                  <label className="sr-only" htmlFor="catalog-date-from">开始日期</label>
                  <input id="catalog-date-from" className="h-(--control-h) min-w-0 flex-1 rounded-control border border-line-strong bg-paper px-2 text-12 text-ink" type="date" aria-label="开始日期" value={dateFrom} max={dateTo || undefined} onChange={(event) => updateFilters({ dateFrom: event.target.value })} />
                  <span aria-hidden="true" className="text-ink-muted">至</span>
                  <label className="sr-only" htmlFor="catalog-date-to">结束日期</label>
                  <input id="catalog-date-to" className="h-(--control-h) min-w-0 flex-1 rounded-control border border-line-strong bg-paper px-2 text-12 text-ink" type="date" aria-label="结束日期" value={dateTo} min={dateFrom || undefined} onChange={(event) => updateFilters({ dateTo: event.target.value })} />
                </div>
              </div>
              <p className="m-0 text-12 leading-[1.6] text-ink-muted">按{timezone}{timezoneFallback ? "（偏好暂不可读取，使用中国标准时间）" : ""}显示与筛选。</p>
            </div>
          </details>
          {hasFilters ? <Button variant="ghost" size="sm" type="button" onClick={clearFilters}>清除筛选</Button> : null}
          <ToolbarSpacer />
          <Button variant="ghost" size="sm" type="button" disabled={loading} onClick={() => void load()}>刷新</Button>
        </Toolbar>
        {!resultsOnly && !hasFilters ? <div className="flex min-w-0 flex-wrap items-baseline justify-end gap-x-5 gap-y-1 py-1">
          <Link className="text-12 text-ink-muted no-underline hover:text-action" href="/preparation">打开每日练习</Link>
          <Link className="text-12 text-ink-muted no-underline hover:text-action" href="/roles">选择目标岗位</Link>
        </div> : null}
      </form>
      {error ? <ErrorNotice actions={<Button variant="secondary" type="button" onClick={() => void load(cursor && rows.length ? cursor : undefined)}>重试读取</Button>}>{error}</ErrorNotice> : null}
      {!loading && !error && !rows.length && !hasFilters ? <WorkspaceEmpty
        title={resultsOnly ? "还没有报告" : "开始第一项准备"}
        description={resultsOnly
          ? "每完成一项准备，报告、岗位匹配和引用资料都会归档到这里，可随时回看。"
          : "选定目标岗位后，系统按岗位要求整理岗位匹配、资料库与面试练习，确认方案后才开始执行。"}
        action={<Button asChild><Link href="/research/new">新建面试准备</Link></Button>}
        secondary={<Button variant="link" asChild><Link href="/roles">先选目标岗位</Link></Button>}
        preview={resultsOnly ? [
          { title: "岗位匹配报告", detail: "按岗位要求逐条对照你的经历，标出已有依据与仍需补齐的部分。" },
          { title: "练习清单", detail: "把差距转成可以逐项练习的条目，完成后回到每日练习记录进展。" },
          { title: "引用资料", detail: "每条结论对应的公开资料与版本，可点开原文核对。" },
        ] : [
          { title: "确认方案", detail: "确认产出、时间上限与资料范围后才开始执行。" },
          { title: "岗位匹配与练习", detail: "按岗位要求拆成可逐条练习的条目。" },
          { title: "报告归档", detail: "报告与引用进入我的报告，可随时回看。" },
        ]}
      /> : null}
      {rows.length || hasFilters || loading ? <>
      <div className="min-w-0">
      {resultsOnly && roleSummary.length ? (
        <div className="mb-5 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-2">
          <span className="mr-1 text-12 text-ink-muted">按岗位</span>
          {roleSummary.map((entry) => (
            <Link
              key={entry.roleId ?? entry.title}
              className="inline-flex min-w-0 max-w-full items-baseline gap-2 rounded-control border border-line-quiet bg-paper px-2.5 py-1.5 text-12 text-ink no-underline transition-colors hover:border-line hover:bg-surface-row"
              href={entry.href}
            >
              <span className="min-w-0 truncate">{entry.title}</span>
              <span className="flex-none tabular-nums text-ink-muted">{entry.count}</span>
            </Link>
          ))}
          <Link className="ml-auto text-12 text-ink-muted no-underline hover:text-action" href="/roles?view=saved">管理岗位</Link>
        </div>
      ) : null}
      <Surface labelledBy="catalog-list-heading" className="flex flex-col">
        <h2 id="catalog-list-heading" className="sr-only">{resultsOnly ? "报告列表" : "准备记录"}</h2>
        {loading && !rows.length ? <LoadingRegion label={resultsOnly ? "正在读取报告…" : "正在读取准备记录…"} /> : null}
        {!loading && !error && !rows.length ? <EmptyState title={hasFilters ? "没有符合条件的记录" : resultsOnly ? "还没有报告" : "开始第一项准备"}
          actions={<Button variant="secondary" asChild><Link href={resultsOnly ? "/research/history" : "/research/new"}>{resultsOnly ? "查看准备记录" : "新建面试准备"}</Link></Button>}>
          {hasFilters ? "试试其他筛选条件，或清除筛选。" : resultsOnly ? "完成一次准备后，报告会归档在这里；部分报告会标注覆盖范围。" : "根据简历与经历和目标岗位，为面试安排一项具体工作。"}
        </EmptyState> : null}
        {rows.length && resultsOnly ? <ul className="m-0 flex list-none flex-col p-0">
          {resultGroups.map((group) => {
            const latest = group[0];
            const kindLabel = latest.task_kind === "interview_preparation" ? "面试准备" : latest.task_kind === "profile_report" ? "简历分析报告" : "资料整理";
            const title = latest.role_title ? `${latest.role_title}${latest.role_company ? ` · ${latest.role_company}` : ""}` : kindLabel;
            const href = latest.report_available
              ? taskLink(`/research/${latest.task_id}/report`)
              : taskLink(`/research/${latest.task_id}`);
            return <li key={group.map((row) => row.task_id).join("|")} className="group flex flex-col border-b border-line-quiet last:border-b-0 hover:bg-surface-row">
              <div className="grid min-w-0 content-start gap-3 px-5 py-4">
                <div className="flex min-w-0 flex-wrap content-start items-start justify-between gap-x-6 gap-y-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-1">
                      <Link className="min-w-0 text-15 font-(--weight-control) text-ink no-underline group-hover:text-action" href={href} title={`${title}｜${latest.goal}`}>{title}</Link>
                      {latest.task_kind !== "interview_preparation" && title !== kindLabel ? <span className="flex-none text-11 text-ink-muted">{kindLabel}</span> : null}
                      <StatusLabel value={latest.status} />
                    </div>
                    <GoalLine goal={latest.goal} title={title} />
                  </div>
                  <div className="flex flex-none items-center gap-4">
                    <time className="text-12 tabular-nums text-ink-muted">{formatPreferenceTime(latest.completed_at, timezone)}</time>
                    <Button variant="secondary" size="sm" asChild>
                      <Link href={href}>{latest.report_available ? "阅读报告" : "任务详情"}</Link>
                    </Button>
                  </div>
                </div>
                {latest.report_available && latest.deliverables.length ? <p className="m-0 flex flex-wrap content-start items-center gap-x-2 gap-y-1 text-12 text-ink-muted">
                  {latest.deliverables.map((item) => <span key={item} className="[&+&]:before:mr-2 [&+&]:before:text-line-strong [&+&]:before:content-['·']">{deliverableLabels[item]}</span>)}
                </p> : null}
              </div>
              {group.length > 1 ? (() => {
                const groupKey = group.map((row) => row.task_id).join("|");
                const open = openGroups.has(groupKey);
                return <div className="border-t border-line-quiet">
                  <button type="button" className="flex w-full cursor-pointer items-center gap-1.5 border-0 bg-transparent px-5 py-2.5 text-12 text-ink-secondary hover:text-action" aria-expanded={open}
                    onClick={() => setOpenGroups((previous) => {
                      const next = new Set(previous);
                      if (open) next.delete(groupKey); else next.add(groupKey);
                      return next;
                    })}>
                    <svg aria-hidden="true" className={`size-3.5 flex-none transition-transform duration-(--motion-fast) ${open ? "rotate-180" : ""}`} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M4 6.5 8 10.5 12 6.5" strokeLinecap="round" strokeLinejoin="round" /></svg>
                    {open ? "收起版本" : `查看 ${group.length} 个版本`}
                  </button>
                  {open ? <ul className="m-0 list-none pb-2">
                    {group.slice(1).map((row) => {
                      const rowHref = row.report_available
                        ? taskLink(`/research/${row.task_id}/report`)
                        : taskLink(`/research/${row.task_id}`);
                      return <li key={row.task_id} className="flex items-center gap-4 border-t border-line-quiet py-1.5">
                        <time className="w-36 flex-none text-12 tabular-nums text-ink-muted">{formatPreferenceTime(row.completed_at, timezone)}</time>
                        <span className="min-w-0 flex-1 truncate text-12 text-ink-muted">{row.role_company ?? kindLabel}</span>
                        <Link className="flex-none text-12 font-(--weight-control) text-ink-secondary no-underline hover:text-action" href={rowHref}>打开</Link>
                      </li>;
                    })}
                  </ul> : null}
                </div>;
              })() : null}
            </li>;
          })}
        </ul> : null}
        {rows.length && !resultsOnly ? <ul className="m-0 flex list-none flex-col p-0">{resultGroups.map((group) => {
          const latest = group[0];
          const kindLabel = latest.task_kind === "interview_preparation" ? "面试准备" : latest.task_kind === "profile_report" ? "简历分析报告" : "资料整理";
          const title = latest.role_title ? `${latest.role_title}${latest.role_company ? ` · ${latest.role_company}` : ""}` : kindLabel;
          const actionHref = latest.report_available
            ? taskLink(`/research/${latest.task_id}/report`)
            : latest.status === "failed"
              ? taskLink(`/research/${latest.task_id}/recovery`)
              : taskLink(`/research/${latest.task_id}`);
          const actionLabel = latest.report_available
            ? "查看报告"
            : latest.status === "failed" ? "中断与恢复" : "任务详情";
          return <li key={group.map((row) => row.task_id).join("|")} className="group flex flex-col border-b border-line-quiet last:border-b-0 hover:bg-surface-row">
          <div className="grid min-w-0 content-start gap-3 px-5 py-4">
            <div className="flex min-w-0 flex-wrap content-start items-start justify-between gap-x-6 gap-y-2">
              <div className="min-w-0 flex-1">
                <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-1">
                  <Link className="min-w-0 text-15 font-(--weight-control) text-ink no-underline group-hover:text-action" href={taskLink(`/research/${latest.task_id}`)} title={`${title}｜${latest.goal}`}>{title}</Link>
                  {title !== kindLabel ? <span className="flex-none text-11 text-ink-muted">{kindLabel}</span> : null}
                  <StatusLabel value={latest.status} />
                  {group.length > 1 ? <span className="text-11 tabular-nums text-ink-muted">共 {group.length} 次</span> : null}
                </div>
                <GoalLine goal={latest.goal} title={title} />
              </div>
              <div className="flex flex-none items-center gap-4">
                <time className="text-12 tabular-nums text-ink-muted">{formatPreferenceTime(latest.created_at, timezone)}</time>
                <Button variant="secondary" size="sm" asChild><Link href={actionHref}>{actionLabel}</Link></Button>
              </div>
            </div>
          </div>
          {group.length > 1 ? (() => {
            const groupKey = group.map((row) => row.task_id).join("|");
            const open = openGroups.has(groupKey);
            return <div className="border-t border-line-quiet">
              <button type="button" className="flex w-full cursor-pointer items-center gap-1.5 border-0 bg-transparent px-5 py-2.5 text-12 text-ink-secondary hover:text-action" aria-expanded={open}
                onClick={() => setOpenGroups((previous) => {
                  const next = new Set(previous);
                  if (open) next.delete(groupKey); else next.add(groupKey);
                  return next;
                })}>
                <svg aria-hidden="true" className={`size-3.5 flex-none transition-transform duration-(--motion-fast) ${open ? "rotate-180" : ""}`} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M4 6.5 8 10.5 12 6.5" strokeLinecap="round" strokeLinejoin="round" /></svg>
                {open ? "收起本次已加载的记录" : `查看本次已加载的 ${group.length} 条记录`}
              </button>
              {open ? <ul className="m-0 list-none pb-2">
                {group.slice(1).map((row) => {
                  const rowHref = row.report_available
                    ? taskLink(`/research/${row.task_id}/report`)
                    : row.status === "failed" ? taskLink(`/research/${row.task_id}/recovery`) : taskLink(`/research/${row.task_id}`);
                  return <li key={row.task_id} className="flex items-center gap-4 border-t border-line-quiet py-1.5">
                    <time className="w-36 flex-none text-12 tabular-nums text-ink-muted">{formatPreferenceTime(row.created_at, timezone)}</time>
                    <StatusLabel value={row.status} />
                    <span className="min-w-0 flex-1 truncate text-12 text-ink-muted">{row.role_company ?? kindLabel}</span>
                    <Link className="flex-none text-12 font-(--weight-control) text-ink-secondary no-underline hover:text-action" href={rowHref}>打开</Link>
                  </li>;
                })}
              </ul> : null}
            </div>;
          })() : null}
          </li>;
        })}</ul> : null}
        {resultsOnly && cursor ? <div className="border-t border-line-quiet px-5 py-2">
          <button type="button" className="w-full cursor-pointer border-0 bg-transparent py-2 text-12 font-(--weight-control) text-action hover:underline disabled:cursor-not-allowed disabled:text-ink-muted" disabled={loading} onClick={() => void load(cursor)}>
            {loading ? "正在加载…" : "加载更早的报告"}
          </button>
        </div> : null}
        {!resultsOnly && (hiddenTasks > 0 || cursor) ? <div className="border-t border-line-quiet px-5 py-2">
          <button type="button" className="w-full cursor-pointer border-0 bg-transparent py-2 text-12 font-(--weight-control) text-action hover:underline disabled:cursor-not-allowed disabled:text-ink-muted" disabled={loading} onClick={() => {
            if (hiddenTasks > 0) setExpanded(true);
            else if (cursor) void load(cursor);
          }}>
            {loading ? "正在加载…"
              : cursor && hiddenTasks > 0
                ? "显示更多目标"
                : cursor
                  ? "加载更早的目标"
                  : `显示其余 ${hiddenTasks} 条`}
          </button>
        </div> : null}
      </Surface>
      {resultsOnly && pendingRoles.length ? (
        <div className="mt-4 grid min-w-0 gap-2">
          <span className="text-12 text-ink-muted">这些岗位还没有报告</span>
          <div className="flex min-w-0 flex-wrap items-center gap-2">
          {pendingRoles.map((role) => (
            <Link
              key={role.id}
              className="inline-flex min-w-0 max-w-full items-center gap-2 rounded-control border border-line-quiet bg-paper px-2.5 py-1.5 text-12 text-ink no-underline transition-colors hover:border-line hover:bg-surface-row"
              href={`/research/new?roleId=${encodeURIComponent(role.id)}`}
            >
              <span className="min-w-0 truncate">{role.title}</span>
              <span className="flex-none text-action">新建</span>
            </Link>
          ))}
          </div>
        </div>
      ) : null}
      </div>
      </> : null}
      </div> : null}
    </div>
  );
}
