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
import PageHeader, { Panel } from "../ui/page-header";
import { EmptyState, ErrorNotice, LoadingRegion } from "../ui/states";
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

  return <Panel title="已保存的草案" bodyFull>
    {loading ? <LoadingRegion label="正在读取已保存的草案…" /> : null}
    {!loading && error ? <ErrorNotice actions={
      <Button variant="secondary" size="sm" type="button"
        onClick={() => setAttempt((value) => value + 1)}>重试读取草案</Button>
    }>{error}</ErrorNotice> : null}
    {!loading && !error && !drafts.length
      ? <p className="py-2 m-0 text-12 leading-[1.6] text-ink-muted">暂无已保存的草案。</p>
      : null}
    {!loading && !error && drafts.length ? <div className="overflow-auto max-md:-mx-4"><table className="w-full border-collapse text-left text-12">
      <thead><tr><th scope="col" className="h-[38px] px-3 border-b border-line bg-surface-row text-ink-muted font-semibold whitespace-nowrap">目标岗位</th><th scope="col" className="h-[38px] px-3 border-b border-line bg-surface-row text-ink-muted font-semibold whitespace-nowrap">保存时间</th><th scope="col" className="h-[38px] px-3 border-b border-line bg-surface-row text-ink-muted font-semibold whitespace-nowrap">操作</th></tr></thead>
      <tbody>{drafts.map((draft) => <tr key={draft.id} className="border-b border-line-quiet last:border-b-0 hover:bg-surface-row">
        <td className="min-h-(--touch-min) py-2 px-3 border-b border-line-quiet text-ink-secondary align-middle">{draft.role_title}</td>
        <td className="min-h-(--touch-min) py-2 px-3 border-b border-line-quiet text-ink-secondary align-middle text-12 text-ink-muted">{formatPreferenceTime(draft.created_at, timezone)}</td>
        <td className="min-h-(--touch-min) py-2 px-3 border-b border-line-quiet text-ink-secondary align-middle text-right whitespace-nowrap">
          <Link href={`/research/new?draftId=${encodeURIComponent(draft.id)}`}>继续准备</Link>
        </td>
      </tr>)}</tbody>
    </table></div> : null}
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
  function clearFilters() {
    setQuery("");
    window.history.replaceState(null, "", taskCatalogHref(resultsOnly, {
      query: "", status: "", roleId: "", taskKind: "", deliverable: "", dateFrom: "", dateTo: "",
    }));
  }
  function taskLink(path: string) {
    return taskHrefWithCatalog(path, catalogFilters, resultsOnly);
  }
  const shownRows = expanded ? rows : rows.slice(0, PREVIEW_COUNT);
  const hiddenCount = rows.length - shownRows.length;
  return (
    <>
      <PageHeader title={resultsOnly ? "我的成果" : "准备任务"}
        subtitle={resultsOnly ? "集中阅读 Agent 为你整理的面试准备成果。" : "查看每项准备的进展，继续未完成的工作。"}
        actions={<Button asChild><Link href="/research/new">新建准备</Link></Button>} />
      <form className="grid gap-5 items-start min-w-0 max-lg:grid-cols-1" onSubmit={search}>
        <Toolbar className="items-end max-md:items-stretch">
          <SearchInput value={query} onChange={setQuery} label={resultsOnly ? "搜索成果" : "搜索准备任务"} placeholder="搜索准备目标或任务 ID" />
          <Button variant="secondary" size="sm" type="submit">搜索</Button>
          <FilterSelect label="按状态筛选" value={status} onChange={(value) => updateFilters({ status: value })}
            options={resultsOnly ? filters.filter((item) => ["", "succeeded", "partial"].includes(item.value)) : filters} />
          <FilterSelect label="按岗位筛选" value={roleId} onChange={(value) => updateFilters({ roleId: value })}
            options={[{ value: "", label: "全部岗位" }, ...roles.map((role) => ({
              value: role.id,
              label: `${role.title}${role.company ? ` · ${role.company}` : ""}${role.archived ? "（已归档）" : ""}`,
            }))]} />
          <FilterSelect label="按任务类型筛选" value={taskKind} onChange={(value) => updateFilters({ taskKind: value })} options={[
            { value: "", label: "全部任务类型" }, { value: "interview_preparation", label: "面试准备" },
            { value: "profile_report", label: "个人背景报告" }, { value: "source_research", label: "资料整理" },
          ]} />
          {resultsOnly ? <FilterSelect label="按成果类型筛选" value={deliverable} onChange={(value) => updateFilters({ deliverable: value })} options={[
            { value: "", label: "全部成果类型" }, { value: "gap_report", label: "能力差距分析" },
            { value: "skill_recommendations", label: "技能提升建议" }, { value: "interview_checklist", label: "面试检查清单" },
          ]} /> : null}
          <div className="flex flex-none items-center gap-2 max-md:flex-1 max-md:basis-full" role="group" aria-label="日期范围">
            <label className="visually-hidden" htmlFor="catalog-date-from">开始日期</label>
            <input id="catalog-date-from" className="h-(--control-h) min-h-(--control-h) w-auto rounded-control border border-line-strong bg-paper px-2 text-12 text-ink max-md:text-16" type="date" aria-label="开始日期" value={dateFrom} max={dateTo || undefined} onChange={(event) => updateFilters({ dateFrom: event.target.value })} />
            <label className="visually-hidden" htmlFor="catalog-date-to">结束日期</label>
            <input id="catalog-date-to" className="h-(--control-h) min-h-(--control-h) w-auto rounded-control border border-line-strong bg-paper px-2 text-12 text-ink max-md:text-16" type="date" aria-label="结束日期" value={dateTo} min={dateFrom || undefined} onChange={(event) => updateFilters({ dateTo: event.target.value })} />
          </div>
          {hasFilters ? <Button variant="ghost" size="sm" type="button" onClick={clearFilters}>清除筛选</Button> : null}
          <ToolbarSpacer />
          <Button variant="secondary" size="sm" type="button" disabled={loading} onClick={() => void load()}>刷新</Button>
        </Toolbar>
      </form>
      <p className="text-12 text-ink-muted">显示时区：{timezone}{timezoneFallback ? "（偏好暂不可读取，使用中国标准时间）" : ""}</p>
      {error ? <ErrorNotice actions={<Button variant="secondary" type="button" onClick={() => void load(cursor && rows.length ? cursor : undefined)}>重试读取</Button>}>{error}</ErrorNotice> : null}
      <Panel>
        {loading && !rows.length ? <LoadingRegion label={resultsOnly ? "正在读取成果…" : "正在读取准备任务…"} /> : null}
        {!loading && !error && !rows.length ? <EmptyState title={hasFilters ? "没有符合条件的记录" : resultsOnly ? "还没有准备成果" : "开始你的第一项面试准备"}
          actions={<Button variant="secondary" asChild><Link href={resultsOnly ? "/research/history" : "/research/new"}>{resultsOnly ? "查看准备任务" : "新建准备"}</Link></Button>}>
          {hasFilters ? "试试其他筛选条件，或清除筛选。" : resultsOnly ? "任务生成的内容会出现在这里；部分成果会保留其覆盖范围说明。" : "根据个人背景和目标岗位，为面试安排一项具体工作。"}
        </EmptyState> : null}
        {rows.length ? <div className="overflow-auto max-md:-mx-4"><table className="w-full border-collapse text-left text-12">
          <thead><tr><th scope="col" className="h-[38px] px-3 border-b border-line bg-surface-row text-ink-muted font-semibold whitespace-nowrap">{resultsOnly ? "准备成果" : "准备目标"}</th><th scope="col" className="h-[38px] px-3 border-b border-line bg-surface-row text-ink-muted font-semibold whitespace-nowrap">状态</th><th scope="col" className="h-[38px] px-3 border-b border-line bg-surface-row text-ink-muted font-semibold whitespace-nowrap">{resultsOnly ? "生成时间" : "创建时间"}</th><th scope="col" className="h-[38px] px-3 border-b border-line bg-surface-row text-ink-muted font-semibold whitespace-nowrap">操作</th></tr></thead>
          <tbody>{shownRows.map((row) => <tr key={row.task_id} className="border-b border-line-quiet last:border-b-0 hover:bg-surface-row">
            <td className="min-h-(--touch-min) py-2 px-3 border-b border-line-quiet text-ink-secondary align-middle"><Link className="block text-13 font-semibold [overflow-wrap:anywhere] text-ink hover:underline" href={taskLink(`/research/${row.task_id}${resultsOnly && row.report_available ? "/report" : ""}`)}>{row.goal}</Link>
              <span className="mt-1 block text-12 text-ink-muted [overflow-wrap:anywhere]">{row.role_title ? `${row.role_title}${row.role_company ? ` · ${row.role_company}` : ""}` : row.task_kind === "interview_preparation" ? "面试准备" : row.task_kind === "profile_report" ? "个人背景报告" : "资料整理"}</span>
              <span className="mt-1 block font-mono text-12 text-ink-muted [overflow-wrap:anywhere]">{row.task_id}</span></td>
            <td><StatusLabel value={row.status} />{resultsOnly && row.report_available && row.report_revision !== null
              ? <span className={`inline-flex items-center gap-1 rounded-tag px-2 py-1 text-12 font-semibold leading-snug whitespace-nowrap before:h-1.5 before:w-1.5 before:rounded-full before:bg-current before:content-[''] ${row.status === "partial" ? "bg-warning-tint text-warning" : "bg-success-tint text-success"}`}>v{row.report_revision} {row.status === "partial" ? "部分成果" : "已生成"}</span>
              : resultsOnly && !row.report_available ? <span className="mt-1 block text-12 text-ink-muted [overflow-wrap:anywhere]">成果暂不可读取</span> : null}</td>
            <td className="min-h-(--touch-min) py-2 px-3 border-b border-line-quiet align-middle text-12 text-ink-muted">{formatPreferenceTime(resultsOnly ? row.completed_at : row.created_at, timezone)}</td>
            <td className="min-h-(--touch-min) py-2 px-3 border-b border-line-quiet text-ink-secondary align-middle text-right whitespace-nowrap">
              {row.report_available ? <Link href={taskLink(`/research/${row.task_id}/report`)}>阅读成果</Link> : null}
              {!resultsOnly && row.status === "failed"
                ? <Link href={taskLink(`/research/${row.task_id}/recovery`)}>查看中断与恢复</Link>
                : <Link href={taskLink(`/research/${row.task_id}`)}>查看任务</Link>}
            </td>
          </tr>)}</tbody>
        </table></div> : null}
        {hiddenCount > 0 ? <Button variant="ghost" size="sm" type="button" aria-expanded={expanded}
          onClick={() => setExpanded(true)}>查看全部记录（还有 {hiddenCount} 项）</Button> : null}
      </Panel>
      {cursor ? <div className="flex flex-wrap items-center gap-3"><span className="text-12 text-ink-muted">已显示 {rows.length} 项</span><Button variant="secondary" type="button" disabled={loading} onClick={() => void load(cursor)}>{loading ? "正在加载…" : "加载更多"}</Button></div> : null}
    </>
  );
}
