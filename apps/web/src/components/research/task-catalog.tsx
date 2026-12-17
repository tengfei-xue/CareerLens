"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Fragment, useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { fetchResultCatalog, fetchTaskCatalog, type CatalogItem } from "../../lib/task-catalog";
import { catalogLoadFailure } from "../../lib/catalog-load-error";
import { remainingGoal } from "../../lib/goal-label";
import { fetchPreferences, formatPreferenceTime, type DisplayTimezone } from "../../lib/preferences-api";
import { fetchPreparationDrafts, fetchRoles, latestDraftsByRole, RoleApiError, type PreparationDeliverable,
  type PreparationDraftGroup, type RoleRecord } from "../../lib/roles-api";
import {
  parseTaskCatalogFilters, taskCatalogHref, taskHrefWithCatalog, type TaskCatalogFilters,
} from "../../lib/task-history";
import { rememberListQuery } from "../../lib/list-return";
import PageHeader, { Surface, SurfaceHead } from "../ui/page-header";
import { EmptyState, ErrorNotice, LoadingRegion } from "../ui/states";
import WorkspaceEmpty from "../ui/workspace-empty";
import StatusLabel from "../ui/status";
import { Button } from "../ui/shadcn";
import { FilterSelect, SearchInput, Toolbar, ToolbarSpacer } from "../ui/toolbar";

const filters = [
  { value: "", label: "全部状态" },
  { value: "queued", label: "排队中", group: "进行中" }, { value: "running", label: "执行中", group: "进行中" },
  { value: "waiting_user", label: "等待你确认", group: "进行中" },
  { value: "paused", label: "已暂停", group: "需要处理" }, { value: "retry_wait", label: "等待恢复", group: "需要处理" },
  { value: "reconciling", label: "结果未返回", group: "需要处理" },
  { value: "succeeded", label: "已完成", group: "已结束" }, { value: "partial", label: "部分完成", group: "已结束" },
  { value: "failed", label: "失败", group: "已结束" }, { value: "cancelled", label: "已取消", group: "已结束" },
];

function GoalLine({ goal, title }: { goal: string; title: string }) {
  const text = remainingGoal(goal, title);
  if (!text) return null;
  return <p className="mt-1 mb-0 text-12 leading-[1.6] text-ink-muted [overflow-wrap:anywhere]">{text}</p>;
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

  if (!loading && !error && !drafts.length) return null;
  return <Surface labelledBy="drafts-heading" className="min-w-0">
    <SurfaceHead id="drafts-heading" title="还没开始的准备" />
    {loading ? <LoadingRegion label="正在读取已保存的草案…" /> : null}
    {!loading && error ? <ErrorNotice actions={
      <Button variant="secondary" size="sm" type="button"
        onClick={() => setAttempt((value) => value + 1)}>重试读取草案</Button>
    }>{error}</ErrorNotice> : null}
    {!loading && !error && drafts.length ? <ul className="m-0 list-none p-0">
      {drafts.map((draft) => <li key={draft.id} className="group flex items-center gap-4 border-b border-line-quiet py-2.5 last:border-b-0">
        <div className="flex min-w-0 flex-1 items-baseline gap-2.5">
          <Link className="min-w-0 truncate text-13 font-(--weight-control) text-ink no-underline group-hover:text-action-hover" href={`/research/new?draftId=${encodeURIComponent(draft.id)}`}>{draft.role_title}</Link>
          {draft.count > 1 ? <span className="flex-none text-12 tabular-nums text-ink-muted">{draft.count} 份草稿</span> : null}
        </div>
        <time className="flex-none text-12 tabular-nums text-ink-muted">{formatPreferenceTime(draft.created_at, timezone)}</time>
        <Link className="flex-none text-12 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline" href={`/research/new?draftId=${encodeURIComponent(draft.id)}`}>继续准备</Link>
      </li>)}
    </ul> : null}
  </Surface>;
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
  const generation = useRef(0);
  const controller = useRef<AbortController | null>(null);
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
    controller.current?.abort();
    const abort = new AbortController();
    controller.current = abort;
    const current = ++generation.current;
    setLoading(true); setError(null);
    if (!next) { setRows([]); setCursor(null); }
    try {
      if (resultsOnly) {
        // 报告按岗位合并；一次取前 100 条，剩余记录自动续载直到取完。
        const page = await fetchResultCatalog({
          query: appliedQuery, status, roleId,
          taskKind: taskKind as CatalogItem["task_kind"] | "",
          deliverable: deliverable as PreparationDeliverable | "",
          dateFrom, dateTo, timezone, cursor: next, signal: abort.signal,
        });
        if (current !== generation.current) return;
        setRows((previous) => {
          const items = next ? [...previous, ...page.items] : page.items;
          return [...new Map(items.map((item) => [item.task_id, item])).values()];
        });
        setCursor(page.next_cursor && page.next_cursor !== next ? page.next_cursor : null);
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
        setCursor(page.next_cursor && page.next_cursor !== next ? page.next_cursor : null);
      }
    } catch {
      if (current === generation.current && !abort.signal.aborted) setError(catalogLoadFailure(resultsOnly).detail);
    } finally {
      if (current === generation.current) setLoading(false);
    }
  }, [resultsOnly, appliedQuery, status, roleId, taskKind, deliverable, dateFrom, dateTo, timezone]);
  useEffect(() => { void load(); return () => { ++generation.current; controller.current?.abort(); }; }, [load]);

  useEffect(() => {
    if (!cursor || loading || error) return;
    void load(cursor);
  }, [cursor, loading, error, load]);
  function updateFilters(changes: Partial<TaskCatalogFilters>) {
    const current = parseTaskCatalogFilters(new URLSearchParams(window.location.search), resultsOnly);
    const href = taskCatalogHref(resultsOnly, { ...current, ...changes });
    window.history.replaceState(null, "", href);
    /* 改地址栏不会触发外壳重新读取，而外壳要把这份查询串记给返回入口用，
       所以由本页自己同步一次；清空筛选时必须清掉，否则之后从详情点侧栏
       回来，筛选会自己复活。 */
    rememberListQuery(href);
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
    const href = taskCatalogHref(resultsOnly, {
      query: "", status: "", roleId: "", taskKind: "", deliverable: "", dateFrom: "", dateTo: "",
    });
    window.history.replaceState(null, "", href);
    rememberListQuery(href);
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
  const resultGroups = allResultGroups;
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
  const pendingRolesAll = roles.filter((role) => !role.archived && !roleSummary.some((entry) => entry.roleId === role.id));
  const pendingRoles = pendingRolesAll.slice(0, 4);
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-5 *:min-w-0">
      <PageHeader title={resultsOnly ? "我的报告" : "准备记录"}
        note={resultsOnly
          ? "每完成一项准备，报告、岗位匹配和引用资料都会归档在这里，可以随时回看。"
          : "每一次准备的状态都在这里：等待确认、执行中、已完成或中断，可以随时回来继续。"}
        /* 有记录时页面本身也要有明确的下一步：新建一项准备是这个页面的创建动作。
           列表行里的按钮都是查看类次级操作，不与它竞争。 */
        actions={!resultsOnly && rows.length ? <Button asChild><Link href="/research/new">开始准备</Link></Button> : undefined} />
      {rows.length || hasFilters || loading || error ? <div className="flex min-w-0 flex-1 flex-col gap-5">
      <form className="min-w-0" onSubmit={search}>
        <Toolbar className="mb-0 flex-wrap items-center gap-2 max-md:items-stretch">
          <SearchInput value={query} onChange={setQuery} label={resultsOnly ? "搜索报告" : "搜索面试准备"} placeholder="搜索岗位名称" fluid />
          <FilterSelect label="按状态筛选" value={status} onChange={(value) => updateFilters({ status: value })}
            options={resultsOnly ? filters.filter((item) => ["", "succeeded", "partial"].includes(item.value)) : filters} />
          {/* 触发器和旁边的下拉、搜索框并排，必须读起来是同一种控件：同样的高度、同样的边框。
              只有一层灰底时它在灰画布上几乎没有轮廓，看上去像一段说明文字。 */}
          <details className="relative [&>summary]:flex [&>summary]:h-(--control-h) [&>summary]:list-none [&>summary]:cursor-pointer [&>summary]:items-center [&>summary]:rounded-control [&>summary]:border [&>summary]:border-line-strong [&>summary]:bg-paper [&>summary]:px-3 [&>summary]:text-12 [&>summary]:text-ink [&>summary]:marker:content-none [&>summary::-webkit-details-marker]:hidden hover:[&>summary]:border-action open:[&>summary]:border-action">
            <summary>更多筛选{hasAdvancedFilters ? " · 已启用" : ""}</summary>
            {/* 悬浮时阴影已足够与下方内容分界，不再叠边框；移动端转为流内布局后阴影被去掉，才需要边框。 */}
            <div className="absolute right-0 top-full z-20 mt-1 grid w-[360px] gap-4 rounded-card bg-paper p-4 shadow-(--shadow-float) max-md:static max-md:w-full max-md:border max-md:border-line max-md:shadow-none">
              <label className="grid gap-1 text-12 text-ink-muted">岗位
                <select className="h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-12 text-ink" value={roleId} onChange={(event) => updateFilters({ roleId: event.target.value })}>
                  <option value="">全部岗位</option>
                  {roles.map((role) => <option key={role.id} value={role.id}>{`${role.title}${role.company ? ` · ${role.company}` : ""}${role.archived ? "（已归档）" : ""}`}</option>)}
                </select>
              </label>
              {!resultsOnly ? <label className="grid gap-1 text-12 text-ink-muted">任务类型
                <select className="h-(--control-h) rounded-control border border-line-strong bg-paper px-2 text-12 text-ink" value={taskKind} onChange={(event) => updateFilters({ taskKind: event.target.value })}>
                  <option value="">全部类型</option><option value="interview_preparation">面试准备</option>
                  <option value="profile_report">简历分析报告</option><option value="source_research">资料整理</option>
                </select>
              </label> : null}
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
              {timezoneFallback ? <p className="m-0 text-12 leading-[1.6] text-ink-muted">偏好时区暂不可读取，暂用中国标准时间显示与筛选。</p> : null}
            </div>
          </details>
          {hasFilters ? <Button variant="ghost" size="sm" type="button" onClick={clearFilters}>清除筛选</Button> : null}
          <ToolbarSpacer />
          <Button variant="ghost" size="sm" type="button" disabled={loading} onClick={() => void load()}>刷新</Button>
        </Toolbar>
      </form>
      {error ? <ErrorNotice title={catalogLoadFailure(resultsOnly).title} actions={<>
        <Button variant="secondary" type="button" onClick={() => void load(cursor && rows.length ? cursor : undefined)}>重试读取</Button>
        {/* 读取失败不该堵死这条路：新建准备不依赖这份列表。 */}
        <Button variant="link" asChild><Link href={resultsOnly ? "/research/history" : "/research/new"}>{resultsOnly ? "查看准备记录" : "开始准备"}</Link></Button>
      </>}>{error}</ErrorNotice> : null}
      {rows.length || hasFilters || loading ? <>
      <div className="min-w-0">
      <Surface labelledBy="catalog-list-heading" className="flex flex-col">
        <h2 id="catalog-list-heading" className="sr-only">{resultsOnly ? "报告列表" : "准备记录"}</h2>
        {loading && !rows.length ? <LoadingRegion label={resultsOnly ? "正在读取报告…" : "正在读取面试准备…"} /> : null}
        {!loading && !error && !rows.length ? <EmptyState title={hasFilters ? "没有符合条件的记录" : resultsOnly ? "还没有报告" : "开始第一项准备"}
          actions={<Button variant="secondary" asChild><Link href={resultsOnly ? "/research/history" : "/research/new"}>{resultsOnly ? "查看准备工作" : "开始准备"}</Link></Button>}>
          {hasFilters ? "试试其他筛选条件，或清除筛选。" : resultsOnly ? "完成一次准备后，报告会归档在这里；部分报告会标注覆盖范围。" : "根据个人背景和目标岗位，为面试安排一项具体工作。"}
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
                <div className="flex min-w-0 flex-col gap-y-2 md:flex-row md:content-start md:items-start md:justify-between md:gap-x-6">
                  {/* 窄屏时信息与操作上下排：并排会把岗位名挤成一字一行。 */}
                  <div className="min-w-0 md:flex-1">
                    <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-1">
                      <span className="min-w-0 text-15 font-(--weight-control) text-ink" title={`${title}｜${latest.goal}`}>{title}</span>
                      {latest.task_kind !== "interview_preparation" && title !== kindLabel ? <span className="flex-none text-11 text-ink-muted">{kindLabel}</span> : null}
                      <StatusLabel value={latest.status} />
                    </div>
                    <GoalLine goal={latest.goal} title={title} />
                  </div>
                  <div className="flex flex-none flex-wrap items-center gap-x-4 gap-y-1.5">
                    <time className="text-12 tabular-nums text-ink-muted">{formatPreferenceTime(latest.completed_at, timezone)}</time>
                      {/* 只有「继续确认」是用户现在要去做的事，其余都是回看；
                          同一样式会让两者看起来一样重要。 */}
                      <Button variant={latest.status === "waiting_user" ? "default" : "secondary"} size="sm" asChild>
                        <Link href={href}>{latest.report_available ? "查看报告" : latest.status === "waiting_user" ? "继续确认" : latest.status === "queued" || latest.status === "running" ? "查看进度" : "查看详情"}</Link>
                      </Button>
                  </div>
                </div>
              </div>
              {group.length > 1 ? (() => {
                const groupKey = group.map((row) => row.task_id).join("|");
                // 同一岗位的历次报告直接列出，不再用"查看更早的 N 份"折叠。
                const older = group.slice(1);
                return older.length ? <div className="ml-5 border-l border-line-quiet pl-4 pr-5 pb-4">
                <p className="m-0 mb-1 text-11 font-(--weight-control) tracking-[0.04em] text-ink-muted">历史版本</p>
                <ul className="m-0 list-none p-0">
                  {older.map((row) => {
                    const rowHref = row.report_available
                      ? taskLink(`/research/${row.task_id}/report`)
                      : taskLink(`/research/${row.task_id}`);
                    return <li key={row.task_id} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-1.5">
                      <time className="w-36 flex-none text-12 tabular-nums text-ink-muted max-md:w-auto">{formatPreferenceTime(row.completed_at, timezone)}</time>
                      {/* 历史版本是次要入口，弱在字号上，但仍是链接：颜色必须带强调色，
                          否则和左侧的时间戳看不出区别。 */}
                      <Link className="inline-flex min-h-7 flex-none items-center text-12 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline" href={rowHref}>{row.report_available ? "查看报告" : "查看详情"}</Link>
                    </li>;
                  })}
                </ul>
                </div> : null;
              })() : null}
            </li>;
          })}
        </ul> : null}
        {rows.length && !resultsOnly ? <ul className="m-0 flex list-none flex-col p-0">{resultGroups.map((group) => {
          const latest = group[0];
          const kindLabel = latest.task_kind === "interview_preparation" ? "面试准备" : latest.task_kind === "profile_report" ? "简历分析报告" : "资料整理";
          const title = latest.role_title ? `${latest.role_title}${latest.role_company ? ` · ${latest.role_company}` : ""}` : kindLabel;
          /* 等待确认的任务直接进方案页：先进任务页再点「去确认方案」是多出来的一跳。 */
          const actionHref = latest.report_available
            ? taskLink(`/research/${latest.task_id}/report`)
            : latest.status === "failed"
              ? taskLink(`/research/${latest.task_id}/recovery`)
              : latest.status === "waiting_user"
                ? taskLink(`/research/${latest.task_id}/plan`)
                : taskLink(`/research/${latest.task_id}`);
          const actionLabel = latest.report_available
            ? "查看报告"
            : latest.status === "waiting_user" ? "继续确认"
            : latest.status === "queued" || latest.status === "running" ? "查看进度"
            : latest.status === "failed" ? "查看中断原因" : "查看详情";
          return <li key={group.map((row) => row.task_id).join("|")} className="group flex flex-col border-b border-line-quiet last:border-b-0 hover:bg-surface-row">
          <div className="grid min-w-0 content-start gap-3 px-5 py-4">
            <div className="flex min-w-0 flex-col gap-y-2 md:flex-row md:content-start md:items-start md:justify-between md:gap-x-6">
              <div className="min-w-0 md:flex-1">
                <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-1">
                  <Link className="min-w-0 text-15 font-(--weight-control) text-ink no-underline group-hover:text-action-hover" href={taskLink(`/research/${latest.task_id}`)} title={`${title}｜${latest.goal}`}>{title}</Link>
                  {latest.task_kind !== "interview_preparation" && title !== kindLabel ? <span className="flex-none text-11 text-ink-muted">{kindLabel}</span> : null}
                  <StatusLabel value={latest.status} />
                </div>
                <GoalLine goal={latest.goal} title={title} />
              </div>
              <div className="flex flex-none flex-wrap items-center gap-x-4 gap-y-1.5">
                <time className="text-12 tabular-nums text-ink-muted">{formatPreferenceTime(latest.created_at, timezone)}</time>
                {/* 页头已有「开始准备」这个实心主操作；行内按钮一律次级，
                    同一屏出现多个实心蓝按钮时用户分不清哪件事最重要。 */}
                <Button variant="secondary" size="sm" asChild><Link href={actionHref}>{actionLabel}</Link></Button>
              </div>
            </div>
          </div>
          {group.length > 1 ? (() => {
            // 同一岗位的历次准备直接列出，不再用"查看更早的 N 次"折叠。
            // 没有生成报告的中断记录不属于“旧版”，混排会让人误以为同一份报告换过状态。
            const older = group.slice(1);
            const versions = older.filter((row) => row.report_available);
            const interrupted = older.filter((row) => !row.report_available);
            // 「等待你确认」是这一组里唯一还需要用户决定的事：它排在旧版之后、
            // 操作只是一行灰字，用户会直接漏掉。把它提到组内最前并给出按钮。
            const needsDecision = interrupted.filter((row) => row.status === "waiting_user");
            const ended = interrupted.filter((row) => row.status !== "waiting_user");
            const actionFor = (row: CatalogItem) => {
              const href = row.status === "failed"
                ? taskLink(`/research/${row.task_id}/recovery`)
                : row.status === "waiting_user"
                  ? taskLink(`/research/${row.task_id}/plan`)
                  : taskLink(`/research/${row.task_id}`);
              const label = row.status === "failed"
                ? "查看中断原因"
                : row.status === "waiting_user"
                  ? "继续确认"
                  : "查看详情";
              const note = row.status === "waiting_user" ? "等你确认后才会继续"
                : row.status === "cancelled" ? "已取消，没有生成报告"
                : "中断，没有生成报告";
              return { href, label, note };
            };
            /* 同组的子行原先只靠 20px 缩进与组标题区分，中间没有任何连接，
               读者看不出这四行属于上面那条岗位。加一条左侧细线把整组串起来，
               层级仍由线条和缩进表达，不另外套卡片。 */
            return <ul className="m-0 ml-5 list-none border-l border-line-quiet pl-4 pr-5 pb-3">
              {needsDecision.map((row) => {
                const action = actionFor(row);
                return <li key={row.task_id} className="grid grid-cols-[9rem_auto_minmax(0,1fr)_6.5rem] items-center gap-x-4 gap-y-2 py-2 max-md:flex max-md:flex-wrap">
                  <time className="w-36 flex-none text-12 tabular-nums text-ink-muted max-md:w-auto">{formatPreferenceTime(row.created_at, timezone)}</time>
                  <StatusLabel value={row.status} />
                  <span className="min-w-0 flex-1 text-12 text-ink-secondary max-md:hidden">{action.note}</span>
                  {/* 与父行同为次级按钮：这里区分「要去做」和「回看」靠左侧的
                      「等你确认后才会继续」说明，而不是再抢一个实心主操作。 */}
                  <Button variant="secondary" size="sm" className="flex-none justify-self-end" asChild><Link href={action.href}>{action.label}</Link></Button>
                </li>;
              })}
              {versions.map((row) => {
                const rowHref = row.report_available
                  ? taskLink(`/research/${row.task_id}/report`)
                  : row.status === "failed" ? taskLink(`/research/${row.task_id}/recovery`) : taskLink(`/research/${row.task_id}`);
                // 旧版只靠时间和按钮区分，读者看不出这是同一岗位的早期版本。
                /* 「旧版」「首版」说的是版本号，不是用户能据此做决定的信息；
                   这一列在历史行里改为说明这份报告在时间上的位置。 */
                const versionLabel = row.report_available ? (row === group[group.length - 1] ? "最早的一份报告" : "更早的一份报告") : null;
                return <li key={row.task_id} className="grid grid-cols-[9rem_auto_minmax(0,1fr)_6.5rem] items-center gap-x-4 gap-y-1 py-1.5 max-md:flex max-md:flex-wrap">
                  <time className="w-36 flex-none text-12 tabular-nums text-ink-muted max-md:w-auto">{formatPreferenceTime(row.created_at, timezone)}</time>
                  <StatusLabel value={row.status} />
                  <span className="min-w-0 flex-1 text-12 text-ink-muted max-md:hidden">{versionLabel}</span>
                  <Link className="inline-flex min-h-7 flex-none items-center justify-self-end text-12 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline" href={rowHref}>{row.report_available ? "查看报告" : "查看详情"}</Link>
                </li>;
              })}
              {ended.map((row) => {
                const action = actionFor(row);
                return <li key={row.task_id} className="grid grid-cols-[9rem_auto_minmax(0,1fr)_6.5rem] items-center gap-x-4 gap-y-1 py-1.5 max-md:flex max-md:flex-wrap">
                  <time className="w-36 flex-none text-12 tabular-nums text-ink-muted max-md:w-auto">{formatPreferenceTime(row.created_at, timezone)}</time>
                  <StatusLabel value={row.status} />
                  <span className="min-w-0 flex-1 text-12 text-ink-muted max-md:hidden">{action.note}</span>
                  <Link className="inline-flex min-h-7 flex-none items-center justify-self-end text-12 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline" href={action.href}>{action.label}</Link>
                </li>;
              })}
            </ul>;
          })() : null}
          </li>;
        })}</ul> : null}
        {cursor && loading && rows.length ? <p className="m-0 px-5 py-2 text-12 text-ink-muted" role="status">正在加载更早的记录…</p> : null}
      </Surface>
      {resultsOnly && pendingRoles.length ? (
          /* 页头已有「新建面试准备」这个主入口，这里只说明缺口，
             不再重复挂一个同目标的跳转，避免同一目的出现两个入口。 */
          <p className="m-0 mt-4 max-w-[78ch] text-12 leading-[1.6] text-ink-muted">
            还有 {pendingRolesAll.length} 个目标岗位还没有报告{pendingRolesAll.length > pendingRoles.length ? "，例如 " : "："}
            {pendingRoles.map((role, index) => (
              <Fragment key={role.id}>
                {index ? "、" : null}
                <Link className="inline-flex min-h-7 items-center font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline" href={"/research/new?roleId=" + encodeURIComponent(role.id)}>{role.title}</Link>
              </Fragment>
            ))}
            {pendingRolesAll.length > pendingRoles.length ? " 等" : ""}。
          </p>
      ) : null}
      </div>
      </> : null}
      </div> : null}
      {!loading && !error && !rows.length && !hasFilters ? <WorkspaceEmpty
        title={resultsOnly ? "还没有报告" : "开始第一项准备"}
        description={resultsOnly
          ? "每完成一项准备，报告、岗位匹配和引用资料都会归档到这里，可随时回看。"
          : "选定目标岗位后，系统按岗位要求整理岗位匹配、资料库与面试练习，确认方案后才开始执行。"}
        action={<Button asChild><Link href="/research/new">开始准备</Link></Button>}
      /> : null}
    </div>
  );
}
