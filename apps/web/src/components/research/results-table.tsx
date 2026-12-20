"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Plus, Search } from "lucide-react";
import { fetchResultCatalog, type CatalogItem } from "../../lib/task-catalog";
import { catalogLoadFailure } from "../../lib/catalog-load-error";
import { goalSubject } from "../../lib/goal-label";
import { fetchPreferences, type DisplayTimezone } from "../../lib/preferences-api";
import { cn } from "../ui/lib/utils";
import { BTN_PRIMARY } from "../ui/saas-surface";
import { ErrorNotice, LoadingRegion } from "../ui/states";

/* 我的报告：按目标岗位归档的四列表格。数据来自 /v1/research-results，
   只保留当前可读的报告；同一岗位的历次报告按时间倒序排成版本，最新一版在主行。
   列表接口只给 items + next_cursor，没有 page / page_size / total / total_pages，
   所以这里把游标读完再分组，底栏只报实际分组数，不渲染翻页按钮。 */

const FOCUS_RING =
  "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";

type Version = { taskId: string; href: string; revision: number | null; time: string };
type Group = { key: string; title: string; company: string | null; versions: Version[] };
type Sort = "latest" | "versions";

/* 版本号只用报告自己的修订号 report_revision；任务乐观锁版本与运行 generation
   都不是报告版本，不能拿来当 vN。 */
function versionLabel(revision: number | null): string {
  return revision === null ? "—" : `v${revision}`;
}

/* 全列统一 YYYY-MM-DD HH:mm，与准备记录保持同一种写法。 */
function formatTime(value: string, timezone: string): string {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "—";
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: timezone, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(date);
  const part = (type: string) => parts.find((item) => item.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")} ${part("hour")}:${part("minute")}`;
}

/* 报告页按完成时间排序，这里沿用同一个口径：没有完成时间时退回任务更新时间。 */
function versionTime(item: CatalogItem): string {
  return item.completed_at ?? item.updated_at;
}

function groupKey(item: CatalogItem): string {
  if (item.role_id) return `role:${item.role_id}`;
  return `goal:${item.role_title ?? ""}\u0000${item.role_company ?? ""}\u0000${item.goal.trim()}`;
}

export default function ResultsTable() {
  const router = useRouter();
  const [timezone, setTimezone] = useState<DisplayTimezone>("Asia/Shanghai");
  const [items, setItems] = useState<CatalogItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [sort, setSort] = useState<Sort>("latest");
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => new Set());

  useEffect(() => {
    let active = true;
    void fetchPreferences().then((value) => { if (active) setTimezone(value.timezone); }).catch(() => {});
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    void (async () => {
      const collected: CatalogItem[] = [];
      let cursor: string | undefined;
      try {
        do {
          const page = await fetchResultCatalog({ cursor, signal: controller.signal });
          collected.push(...page.items);
          cursor = page.next_cursor ?? undefined;
        } while (cursor && !controller.signal.aborted);
        if (!active) return;
        setItems([...new Map(collected.map((item) => [item.task_id, item])).values()]);
      } catch {
        if (!active || controller.signal.aborted) return;
        setError(catalogLoadFailure(true).detail);
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => { active = false; controller.abort(); };
  }, [reload]);

  const groups = useMemo(() => {
    const buckets = new Map<string, Group>();
    for (const item of items) {
      if (!item.report_available) continue;
      const key = groupKey(item);
      const version: Version = {
        taskId: item.task_id,
        href: `/research/${item.task_id}/report`,
        revision: item.report_revision,
        time: versionTime(item),
      };
      const bucket = buckets.get(key);
      if (bucket) bucket.versions.push(version);
      else {
        buckets.set(key, {
          key,
          title: item.role_title?.trim() || goalSubject(item.goal),
          company: item.role_company?.trim() || null,
          versions: [version],
        });
      }
    }
    const keyword = query.trim().toLowerCase();
    return [...buckets.values()]
      .map((group) => ({
        ...group,
        versions: [...group.versions].sort((a, b) => Date.parse(b.time) - Date.parse(a.time)),
      }))
      .filter((group) => !keyword || `${group.title} ${group.company ?? ""}`.toLowerCase().includes(keyword))
      .sort((a, b) => {
        const byTime = Date.parse(b.versions[0]!.time) - Date.parse(a.versions[0]!.time);
        if (sort === "versions") return b.versions.length - a.versions.length || byTime;
        return byTime;
      });
  }, [items, query, sort]);

  function toggle(key: string) {
    setExpanded((previous) => {
      const next = new Set(previous);
      if (next.has(key)) next.delete(key); else next.add(key);
      return next;
    });
  }

  const failure = catalogLoadFailure(true);

  return (
    <div className="flex min-w-0 flex-col">
      <header className="mb-5 flex flex-wrap items-start justify-between gap-5">
        <div className="min-w-0">
          <h1 className="m-0 text-[22px] leading-[1.3] font-semibold tracking-[-0.02em] text-[#0f172a]">我的报告</h1>
          <p className="m-0 mt-1 text-[13.5px] leading-[1.55] text-[#64748b]">
            已生成的准备报告按目标岗位归档，可打开最新版本或展开历史版本。
          </p>
        </div>
        <Link
          className={cn(BTN_PRIMARY, "h-[34px] shrink-0 px-3.5 text-[13px] font-medium no-underline", FOCUS_RING)}
          href="/research/new"
        >
          <Plus className="size-3.5" aria-hidden="true" />
          开始准备
        </Link>
      </header>

      <div className="mb-3.5 flex flex-wrap items-center justify-between gap-4">
        <select
          className={cn(
            "h-[34px] min-w-[144px] cursor-pointer appearance-none rounded-lg border border-slate-900/[0.14] bg-white bg-[length:14px] bg-[right_10px_center] bg-no-repeat px-2.5 pr-7 text-[13px] text-[#0f172a] transition-[border-color,box-shadow] hover:border-slate-900/[0.24]",
            FOCUS_RING,
          )}
          style={{ backgroundImage: "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%2364748b' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E\")" }}
          value={sort}
          aria-label="排序方式"
          onChange={(event) => setSort(event.target.value as Sort)}
        >
          <option value="latest">按最近更新</option>
          <option value="versions">按版本数量</option>
        </select>
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-[#64748b]" aria-hidden="true" />
          <input
            type="search"
            className={cn(
              "h-8 w-[224px] rounded-lg border border-slate-900/[0.14] bg-white pr-2.5 pl-8 text-[13px] text-[#0f172a] transition-[border-color,box-shadow] placeholder:text-[#94a3b8] hover:border-slate-900/[0.24]",
              FOCUS_RING,
            )}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索岗位或公司"
            aria-label="搜索岗位或公司"
          />
        </div>
      </div>

      {error ? (
        <ErrorNotice title={failure.title} actions={
          <>
            <button type="button" className={cn(BTN_PRIMARY, "h-[34px] px-3.5 text-[13px] font-medium", FOCUS_RING)} onClick={() => setReload((value) => value + 1)}>重试读取</button>
            <Link className={cn("inline-flex h-[34px] items-center rounded-lg px-2 text-[13px] font-medium text-[#0066ff] no-underline hover:underline", FOCUS_RING)} href="/research/history">查看准备记录</Link>
          </>
        }>{error}</ErrorNotice>
      ) : null}

      <div className="overflow-hidden rounded-[14px] bg-white shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.06)]">
        <table className="w-full border-collapse table-fixed">
          <colgroup>
            <col />
            <col className="w-[150px]" />
            <col className="w-[172px]" />
            <col className="w-[192px]" />
          </colgroup>
          <thead>
            <tr className="border-b border-slate-900/[0.08] bg-[#fafbfc]">
              <th className="px-5 py-[11px] text-left text-[12px] font-semibold text-[#64748b]" scope="col">岗位</th>
              <th className="px-5 py-[11px] text-left text-[12px] font-semibold text-[#64748b]" scope="col">版本</th>
              <th className="px-5 py-[11px] text-left text-[12px] font-semibold text-[#64748b]" scope="col">最近更新</th>
              <th className="py-[11px] pr-5 pl-5 text-right text-[12px] font-semibold text-[#64748b]" scope="col">操作</th>
            </tr>
          </thead>
          <tbody>
            {groups.map((group) => {
              const latest = group.versions[0]!;
              const hasHistory = group.versions.length > 1;
              const open = expanded.has(group.key);
              return (
                <RoleRows
                  key={group.key}
                  group={group}
                  latest={latest}
                  hasHistory={hasHistory}
                  open={open}
                  timezone={timezone}
                  onOpen={(href) => router.push(href)}
                  onToggle={() => toggle(group.key)}
                />
              );
            })}
          </tbody>
        </table>
        {loading ? <LoadingRegion label="正在读取报告…" /> : null}
        {!loading && !error && !groups.length ? (
          <p className="m-0 px-5 py-[52px] text-center text-[13.5px] text-[#64748b]">
            {query.trim() ? "暂无匹配的准备报告" : "还没有准备报告"}
          </p>
        ) : null}
        {!loading && !error && groups.length ? (
          <div className="flex items-center justify-between border-t border-slate-900/[0.08] bg-[#fafbfc] px-5 py-3 text-[12.5px] text-[#64748b]">
            <span className="tabular-nums">共 {groups.length} 个岗位</span>
            {/* 接口只返回游标，没有 page / page_size / total / total_pages，所以这里不渲染翻页按钮。 */}
          </div>
        ) : null}
      </div>
    </div>
  );
}

/* 一个岗位占一条主行加若干条历史版本子行；拆出来是为了让主行的点击与
   子行的展开各管各的，不必在渲染里层层嵌套。 */
function RoleRows({
  group, latest, hasHistory, open, timezone, onOpen, onToggle,
}: {
  group: Group;
  latest: Version;
  hasHistory: boolean;
  open: boolean;
  timezone: string;
  onOpen: (href: string) => void;
  onToggle: () => void;
}) {
  return (
    <>
      <tr
        className="cursor-pointer border-b border-slate-900/[0.08] transition-colors hover:bg-[#f8fafc]"
        onClick={() => onOpen(latest.href)}
      >
        <td className="px-5 py-3.5 align-middle">
          <div className="truncate text-[14px] font-semibold text-[#0f172a]" title={group.title}>{group.title}</div>
          {group.company ? <div className="mt-0.5 truncate text-[12.5px] text-[#64748b]">{group.company}</div> : null}
        </td>
        <td className="px-5 py-3.5 align-middle">
          <span className="inline-flex items-center gap-1 text-[13px] font-medium whitespace-nowrap text-[#475569]">
            {versionLabel(latest.revision)}
            {hasHistory ? <span className="text-[12px] font-normal text-[#64748b]">（共 {group.versions.length} 版）</span> : null}
          </span>
        </td>
        <td className="px-5 py-3.5 align-middle text-[13px] tabular-nums whitespace-nowrap text-[#64748b]">
          {formatTime(latest.time, timezone)}
        </td>
        <td className="px-5 py-3.5 align-middle" onClick={(event) => event.stopPropagation()}>
          <div className="flex items-center justify-end gap-2 whitespace-nowrap">
            {hasHistory ? (
              <button
                type="button"
                className={cn("cursor-pointer rounded-[6px] border-0 bg-transparent px-2 py-1 text-[13px] font-medium whitespace-nowrap text-[#64748b] transition-colors hover:bg-[#f1f5f9] hover:text-[#0f172a]", FOCUS_RING)}
                aria-expanded={open}
                onClick={onToggle}
              >
                {open ? "收起" : "历史版本"}
              </button>
            ) : null}
            <Link
              className={cn("rounded-[6px] px-2 py-1 text-[13px] font-medium whitespace-nowrap text-[#0066ff] no-underline transition-colors hover:bg-[#eff6ff]", FOCUS_RING)}
              href={latest.href}
            >
              打开报告
            </Link>
          </div>
        </td>
      </tr>
      {hasHistory && open ? group.versions.map((version) => (
        <tr key={version.taskId} className="border-b border-slate-900/[0.08] bg-[#fafbfc] last:border-b-0">
          <td className="px-5 py-2.5 align-middle">
            <div className="flex items-center gap-2 pl-4 text-[13px] text-[#475569]">
              <span>准备报告 {versionLabel(version.revision)}</span>
              {version.taskId === latest.taskId ? (
                <span className="rounded-[4px] bg-[#eff6ff] px-1.5 py-px text-[11px] font-medium text-[#0066ff]">最新</span>
              ) : null}
            </div>
          </td>
          <td className="px-5 py-2.5 align-middle" />
          <td className="px-5 py-2.5 align-middle text-[13px] tabular-nums whitespace-nowrap text-[#64748b]">
            {formatTime(version.time, timezone)}
          </td>
          <td className="px-5 py-2.5 align-middle">
            <div className="flex items-center justify-end whitespace-nowrap">
              <Link
                className={cn("rounded-[6px] px-2 py-1 text-[13px] font-medium whitespace-nowrap text-[#0066ff] no-underline transition-colors hover:bg-[#eff6ff]", FOCUS_RING)}
                href={version.href}
              >
                打开报告
              </Link>
            </div>
          </td>
        </tr>
      )) : null}
    </>
  );
}
