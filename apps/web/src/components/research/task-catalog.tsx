"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { fetchTaskCatalog, type CatalogItem } from "../../lib/task-catalog";
import { fetchPreferences, formatPreferenceTime, type DisplayTimezone } from "../../lib/preferences-api";
import { fetchPreparationDrafts, fetchRoles, RoleApiError, type PreparationDeliverable,
  type PreparationDraftSummary, type RoleRecord } from "../../lib/roles-api";
import {
  parseTaskCatalogFilters, taskCatalogHref, taskHrefWithCatalog, type TaskCatalogFilters,
} from "../../lib/task-history";
import PageHeader, { Panel, Surface, SurfaceHead } from "../ui/page-header";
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

export function SavedDrafts({ timezone }: { timezone: DisplayTimezone }) {
  const [drafts, setDrafts] = useState<PreparationDraftSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    void fetchPreparationDrafts()
      .then((items) => { if (active) setDrafts(items); })
      .catch((cause) => {
        if (!active) return;
        setError(cause instanceof RoleApiError && cause.status === 401
          ? "登录后可找回此账号保存的草案。"
          : "暂时无法读取已保存的草案。");
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [attempt]);

  return <Panel bodyFull>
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
        </div>
        <time className="flex-none text-12 tabular-nums text-ink-muted">{formatPreferenceTime(draft.created_at, timezone)}</time>
        <Link className="flex-none text-12 font-(--weight-control) text-ink-secondary no-underline hover:text-action" href={`/research/new?draftId=${encodeURIComponent(draft.id)}`}>继续准备</Link>
      </li>)}
    </ul> : null}
  </Panel>;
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
    gap_report: "岗位能力差距报告",
    skill_recommendations: "技能提升建议",
    interview_checklist: "面试准备清单",
  };
  const statusCounts = (() => {
    const map = new Map<string, number>();
    for (const row of rows) map.set(row.status, (map.get(row.status) ?? 0) + 1);
    return [...map.entries()].sort((a, b) => b[1] - a[1]).slice(0, 5);
  })();
  const deliverableCounts = (() => {
    const map = new Map<PreparationDeliverable, number>();
    for (const row of rows) for (const item of row.deliverables) map.set(item, (map.get(item) ?? 0) + 1);
    return [...map.entries()].sort((a, b) => b[1] - a[1]);
  })();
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
      <PageHeader title={resultsOnly ? "我的成果" : "准备任务"}
        subtitle={resultsOnly ? "每一项准备完成后的报告、能力差距和引用都归档在这里。" : "查看每项准备的进展，继续未完成的工作。"}
        stats={rows.length ? [
          { label: resultsOnly ? "准备目标" : "准备目标", value: resultsOnly ? allResultGroups.length : new Set(rows.map((row) => `${row.role_title ?? ""}\u0000${row.goal.trim()}`)).size, hint: "个" },
          { label: resultsOnly ? "成果版本" : "任务记录", value: rows.length, hint: resultsOnly ? "版" : "项" },
          { label: "最近更新", value: rows[0] ? formatPreferenceTime(rows[0].completed_at ?? rows[0].created_at, timezone).slice(5, 10) : "—", hint: "日期" },
        ] : undefined}
        actions={rows.length || hasFilters || loading ? <Button asChild><Link href="/research/new">新建准备</Link></Button> : undefined} />
      {rows.length || hasFilters || loading ? <div className="flex min-w-0 flex-1 flex-col gap-4">
      <form className="min-w-0" onSubmit={search}>
        <Toolbar className="mb-0 flex-wrap items-center gap-2 border-y border-line py-3 max-md:items-stretch">
          <SearchInput value={query} onChange={setQuery} label={resultsOnly ? "搜索成果" : "搜索准备任务"} placeholder="搜索准备目标或任务 ID，回车确认" fluid />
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
                  <option value="">全部任务类型</option><option value="interview_preparation">面试准备</option>
                  <option value="profile_report">个人背景报告</option><option value="source_research">资料整理</option>
                </select>
              </label>
              {resultsOnly ? <label className="grid gap-1 text-12 text-ink-muted">成果类型
                <select className="h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-12 text-ink" value={deliverable} onChange={(event) => updateFilters({ deliverable: event.target.value })}>
                  <option value="">全部成果类型</option><option value="gap_report">能力差距分析</option>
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
        {statusCounts.length || deliverableCounts.length ? <div className="flex min-w-0 flex-wrap items-baseline gap-x-6 gap-y-1.5 border-b border-line-quiet py-2">
          <span className="text-12 text-ink-muted">当前范围</span>
          {statusCounts.map(([value, count]) => (
            <span key={value} className="inline-flex items-baseline gap-1.5 text-12 text-ink-secondary">
              <StatusLabel value={value} />
              <span className="tabular-nums text-ink">{count}</span>
            </span>
          ))}
          {resultsOnly && deliverableCounts.length ? <span className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1 text-12 text-ink-secondary">
            {deliverableCounts.map(([value, count]) => (
              <span key={value}>
                {deliverableLabels[value]}
                <span className="ml-1 tabular-nums text-ink">{count}</span>
              </span>
            ))}
          </span> : null}
          {!resultsOnly ? <span className="ml-auto flex items-baseline gap-x-5">
            <Link className="text-12 text-ink-secondary no-underline hover:text-action" href="/preparation">安排练习时间</Link>
            <Link className="text-12 text-ink-secondary no-underline hover:text-action" href="/roles">选择目标岗位</Link>
          </span> : null}
        </div> : null}
      </form>
      {error ? <ErrorNotice actions={<Button variant="secondary" type="button" onClick={() => void load(cursor && rows.length ? cursor : undefined)}>重试读取</Button>}>{error}</ErrorNotice> : null}
      {!loading && !error && !rows.length && !hasFilters ? <WorkspaceEmpty
        title={resultsOnly ? "还没有准备成果" : "开始你的第一项面试准备"}
        description={resultsOnly
          ? "每完成一项准备，报告、能力差距和引用资料都会归档到这里，可随时回看。"
          : "选定目标岗位后，系统按岗位要求整理能力差距、学习资料与面试练习，确认方案后才开始执行。"}
        action={<Button asChild><Link href="/research/new">新建准备</Link></Button>}
        secondary={<Button variant="link" asChild><Link href="/roles">先选目标岗位</Link></Button>}
        preview={resultsOnly ? [
          { title: "能力差距报告", detail: "按岗位要求逐条对照你的经历，标出已有依据与仍需补齐的部分。" },
          { title: "面试检查清单", detail: "把差距转成可以逐项练习的条目，完成后回到准备计划记录进展。" },
          { title: "引用资料", detail: "每条结论对应的公开资料与版本，可点开原文核对。" },
        ] : [
          { title: "准备方案", detail: "确认产出、时间上限与资料范围后才开始执行。" },
          { title: "能力差距与练习", detail: "按岗位要求拆成可逐条练习的行动。" },
          { title: "成果归档", detail: "报告与引用进入我的成果，可随时回看。" },
        ]}
      /> : null}
      {rows.length || hasFilters || loading ? <>
      <div className="grid min-w-0 gap-x-10 gap-y-6 xl:grid-cols-[minmax(0,1fr)_248px] xl:items-start">
      <Surface labelledBy="catalog-list-heading" className="flex flex-col">
        <SurfaceHead id="catalog-list-heading" title={resultsOnly ? "全部成果" : "全部准备任务"}
          note={rows.length && cursor ? (resultsOnly ? "可继续加载更早的版本" : "可继续加载更早的任务") : undefined} />
        {loading && !rows.length ? <LoadingRegion label={resultsOnly ? "正在读取成果…" : "正在读取准备任务…"} /> : null}
        {!loading && !error && !rows.length ? <EmptyState title={hasFilters ? "没有符合条件的记录" : resultsOnly ? "还没有准备成果" : "开始你的第一项面试准备"}
          actions={<Button variant="secondary" asChild><Link href={resultsOnly ? "/research/history" : "/research/new"}>{resultsOnly ? "查看准备任务" : "新建准备"}</Link></Button>}>
          {hasFilters ? "试试其他筛选条件，或清除筛选。" : resultsOnly ? "任务生成的内容会出现在这里；部分成果会保留其覆盖范围说明。" : "根据个人背景和目标岗位，为面试安排一项具体工作。"}
        </EmptyState> : null}
        {rows.length && resultsOnly ? <ul className="m-0 flex list-none flex-col p-0">
          {resultGroups.map((group) => {
            const latest = group[0];
            const kindLabel = latest.task_kind === "interview_preparation" ? "面试准备" : latest.task_kind === "profile_report" ? "个人背景报告" : "资料整理";
            const title = latest.role_title ? `${latest.role_title}${latest.role_company ? ` · ${latest.role_company}` : ""}` : kindLabel;
            const href = latest.report_available
              ? taskLink(`/research/${latest.task_id}/report`)
              : taskLink(`/research/${latest.task_id}`);
            return <li key={group.map((row) => row.task_id).join("|")} className="group flex flex-col border-b border-line-quiet last:border-b-0 hover:bg-surface-row">
              <div className="grid min-w-0 content-start gap-3 py-4">
                <div className="flex min-w-0 flex-wrap content-start items-start justify-between gap-x-6 gap-y-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-1">
                      <Link className="min-w-0 text-15 font-(--weight-control) text-ink no-underline group-hover:text-action" href={href} title={`${title}｜${latest.goal}`}>{title}</Link>
                      <span className="flex-none text-11 text-ink-muted">{kindLabel}</span>
                      <StatusLabel value={latest.status} />
                      {latest.report_available && latest.report_revision !== null
                        ? <span className="text-11 tabular-nums text-ink-muted">v{latest.report_revision}</span> : null}
                    </div>
                    <p className="mt-1 mb-0 text-12 leading-[1.6] text-ink-muted [overflow-wrap:anywhere]">{latest.goal}</p>
                  </div>
                  <div className="flex flex-none items-center gap-4">
                    <time className="text-12 tabular-nums text-ink-muted">{formatPreferenceTime(latest.completed_at, timezone)}</time>
                    <Button variant="secondary" size="sm" asChild>
                      <Link href={href}>{latest.report_available ? "阅读成果" : "任务详情"}</Link>
                    </Button>
                  </div>
                </div>
                {latest.report_available && latest.deliverables.length ? <p className="m-0 flex flex-wrap content-start items-center gap-x-3 gap-y-1 text-12 text-ink-secondary">
                  <span className="text-ink-muted">包含</span>
                  {latest.deliverables.map((item) => <span key={item} className="before:mr-2 before:text-line-strong before:content-['·'] first:before:hidden">{deliverableLabels[item]}</span>)}
                </p> : null}
              </div>
              {group.length > 1 ? <div className="border-t border-line-quiet pt-1">
                <div className="flex items-baseline justify-between gap-x-4 py-1.5">
                  <span className="text-11 font-(--weight-control) tracking-[0.04em] text-ink-muted">较早版本</span>
                  <span className="text-11 tabular-nums text-ink-muted">共 {group.length} 版</span>
                </div>
                <ul className="m-0 list-none">
                  {group.slice(1, 4).map((row) => {
                    const rowHref = row.report_available
                      ? taskLink(`/research/${row.task_id}/report`)
                      : taskLink(`/research/${row.task_id}`);
                    return <li key={row.task_id} className="flex items-center gap-4 border-t border-line-quiet py-1.5">
                      <time className="w-36 flex-none text-12 tabular-nums text-ink-muted">{formatPreferenceTime(row.completed_at, timezone)}</time>
                      <span className="w-12 flex-none text-12 tabular-nums text-ink-muted">{row.report_available && row.report_revision !== null ? `v${row.report_revision}` : "无成果"}</span>
                      <span className="min-w-0 flex-1 truncate text-12 text-ink-muted">{row.role_company ?? kindLabel}</span>
                      <Link className="flex-none text-12 font-(--weight-control) text-ink-secondary no-underline hover:text-action" href={rowHref}>打开</Link>
                    </li>;
                  })}
                </ul>
                {group.length > 4 ? <details>
                  <summary className="cursor-pointer list-none py-2 text-12 text-ink-muted marker:content-none hover:text-ink [&::-webkit-details-marker]:hidden">
                    查看更早的 {group.length - 4} 个版本
                  </summary>
                  <ul className="m-0 list-none pb-2">
                    {group.slice(4).map((row) => {
                      const rowHref = row.report_available
                        ? taskLink(`/research/${row.task_id}/report`)
                        : taskLink(`/research/${row.task_id}`);
                      return <li key={row.task_id} className="flex items-center gap-4 border-t border-line-quiet py-1.5">
                        <time className="w-36 flex-none text-12 tabular-nums text-ink-muted">{formatPreferenceTime(row.completed_at, timezone)}</time>
                        <span className="w-12 flex-none text-12 tabular-nums text-ink-muted">{row.report_available && row.report_revision !== null ? `v${row.report_revision}` : "无成果"}</span>
                        <span className="min-w-0 flex-1 truncate text-12 text-ink-muted">{row.role_company ?? kindLabel}</span>
                        <Link className="flex-none text-12 font-(--weight-control) text-ink-secondary no-underline hover:text-action" href={rowHref}>打开</Link>
                      </li>;
                    })}
                  </ul>
                </details> : null}
              </div> : null}
            </li>;
          })}
        </ul> : null}
        {rows.length && !resultsOnly ? <ul className="m-0 flex list-none flex-col p-0">{resultGroups.map((group) => {
          const latest = group[0];
          const kindLabel = latest.task_kind === "interview_preparation" ? "面试准备" : latest.task_kind === "profile_report" ? "个人背景报告" : "资料整理";
          const title = latest.role_title ? `${latest.role_title}${latest.role_company ? ` · ${latest.role_company}` : ""}` : kindLabel;
          const actionHref = latest.report_available
            ? taskLink(`/research/${latest.task_id}/report`)
            : latest.status === "failed"
              ? taskLink(`/research/${latest.task_id}/recovery`)
              : taskLink(`/research/${latest.task_id}`);
          const actionLabel = latest.report_available
            ? "查看成果"
            : latest.status === "failed" ? "中断与恢复" : "任务详情";
          return <li key={group.map((row) => row.task_id).join("|")} className="group flex flex-col border-b border-line-quiet last:border-b-0 hover:bg-surface-row">
          <div className="grid min-w-0 content-start gap-3 py-4">
            <div className="flex min-w-0 flex-wrap content-start items-start justify-between gap-x-6 gap-y-2">
              <div className="min-w-0 flex-1">
                <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-1">
                  <Link className="min-w-0 text-15 font-(--weight-control) text-ink no-underline group-hover:text-action" href={taskLink(`/research/${latest.task_id}`)} title={`${title}｜${latest.goal}`}>{title}</Link>
                  <span className="flex-none text-11 text-ink-muted">{kindLabel}</span>
                  <StatusLabel value={latest.status} />
                  {group.length > 1 ? <span className="text-11 tabular-nums text-ink-muted">共 {group.length} 次</span> : null}
                </div>
                <p className="mt-1 mb-0 text-12 leading-[1.6] text-ink-muted [overflow-wrap:anywhere]">{latest.goal}</p>
              </div>
              <div className="flex flex-none items-center gap-4">
                <time className="text-12 tabular-nums text-ink-muted">{formatPreferenceTime(latest.created_at, timezone)}</time>
                <Button variant="secondary" size="sm" asChild><Link href={actionHref}>{actionLabel}</Link></Button>
              </div>
            </div>
          </div>
          {group.length > 1 ? <details className="border-t border-line-quiet">
            <summary className="cursor-pointer list-none py-2 text-12 text-ink-muted marker:content-none hover:text-ink [&::-webkit-details-marker]:hidden">
              展开历史记录
            </summary>
            <ul className="m-0 list-none pb-2">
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
            </ul>
          </details> : null}
          </li>;
        })}</ul> : null}
        {(resultsOnly ? allResultGroups.length - resultGroups.length : hiddenTasks) > 0 || cursor ? <div className="flex flex-wrap items-center gap-4 border-t border-line-quiet py-3">
          <Button variant="secondary" size="sm" type="button" disabled={loading} onClick={() => {
            const more = resultsOnly ? allResultGroups.length > resultGroups.length : hiddenTasks > 0;
            if (more) setExpanded(true);
            else if (cursor) void load(cursor);
          }}>
            {loading ? "正在加载…" : cursor ? (resultsOnly ? "加载更早版本" : "加载更多") : `显示其余 ${resultsOnly ? allResultGroups.length - resultGroups.length : hiddenTasks} 条`}
          </Button>
          <span className="text-12 tabular-nums text-ink-muted">已显示 {resultGroups.length} 组{cursor ? "，还有更多" : ""}</span>
        </div> : null}
      </Surface>
      {resultsOnly ? <aside className="flex min-w-0 flex-col gap-6" aria-label="成果概览">
        <Surface labelledBy="results-by-role-heading">
          <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 border-b border-line-quiet pb-2.5">
            <h2 className="m-0 text-13 font-(--weight-section) text-ink" id="results-by-role-heading">按岗位</h2>
            <Link className="text-12 text-ink-secondary no-underline hover:text-action" href="/roles?view=saved">管理岗位</Link>
          </div>
          <ul className="m-0 list-none p-0">
            {roleSummary.map((entry) => (
              <li className="border-b border-line-quiet last:border-b-0" key={entry.roleId ?? entry.title}>
                <Link className="flex min-w-0 items-baseline justify-between gap-3 py-2.5 no-underline" href={entry.href}>
                  <span className="min-w-0 text-13 leading-[1.45] text-ink hover:text-action [overflow-wrap:anywhere]">{entry.title}</span>
                  <span className="flex-none text-11 tabular-nums text-ink-muted">{entry.count} 版</span>
                </Link>
              </li>
            ))}
          </ul>
        </Surface>
        <Surface labelledBy="results-missing-heading">
          <h2 className="m-0 text-13 font-(--weight-section) text-ink" id="results-missing-heading">{pendingRoles.length ? "还没有成果的岗位" : "岗位覆盖"}</h2>
          <p className="m-0 mt-1.5 text-12 leading-[1.6] text-ink-secondary">{pendingRoles.length ? "这些岗位已保存，但还没有生成过准备成果。" : "保存的岗位都已经有成果，可以从上面按岗位进入最新一版。"}</p>
          {pendingRoles.length ? <ul className="m-0 mt-2 list-none p-0">
            {pendingRoles.map((role) => (
              <li className="border-b border-line-quiet py-2 last:border-b-0" key={role.id}>
                <Link className="flex min-w-0 items-baseline justify-between gap-3 no-underline" href={`/research/new?roleId=${encodeURIComponent(role.id)}`}>
                  <span className="min-w-0 text-13 leading-[1.45] text-ink hover:text-action [overflow-wrap:anywhere]">{role.title}</span>
                  <span className="flex-none text-11 text-action">开始准备</span>
                </Link>
              </li>
            ))}
          </ul> : null}
        </Surface>
      </aside> : null}
      </div>
      </> : null}
      </div> : null}
    </div>
  );
}
