"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { Plus, Search } from "lucide-react";
import { ApiError, fetchResearchStatus, removeFailedTask } from "../../lib/research-api";
import { forgetTask } from "../../lib/task-ledger";
import { fetchPreparationDrafts, type PreparationDraftSummary } from "../../lib/roles-api";
import { fetchTaskCatalog, type CatalogItem } from "../../lib/task-catalog";
import { fetchPreferences, type DisplayTimezone } from "../../lib/preferences-api";
import { cn } from "../ui/lib/utils";
import { BTN_PRIMARY } from "../ui/saas-surface";
import { ConfirmDialog } from "../ui/overlays";
import { ErrorNotice, LoadingRegion } from "../ui/states";

/* 准备记录：一张四列对齐的表。任务来自 /v1/research-tasks，未开始的草案来自
   /v1/interview-preparation-plans，两者都是真实记录，按时间倒序合并成一张表。
   列表接口只给 items + next_cursor，没有 total / total_pages / page，所以这里
   把所有页读完后按当前筛选显示条数，不渲染翻页按钮。 */

const FOCUS_RING =
  "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";
const PAGE_SIZE = 100;

type Group = "active" | "completed" | "draft" | "failed" | "other";
type Row = {
  key: string;
  taskId: string | null;
  draftId: string | null;
  title: string;
  company: string | null;
  status: string;
  group: Group;
  time: string;
  href: string;
  removable: boolean;
  removeHint: string;
};

/* 状态只用一个圆点加一行短文字。五个主状态按原型来；后端还有几个既不属于
   「准备中」也不属于「失败」的状态，如实标出，不硬塞进这五个里。 */
const STATUS: Record<string, { label: string; dot: string; group: Group }> = {
  draft: { label: "草案", dot: "#94a3b8", group: "draft" },
  waiting_user: { label: "待补充", dot: "#d97706", group: "active" },
  queued: { label: "准备中", dot: "#0066ff", group: "active" },
  running: { label: "准备中", dot: "#0066ff", group: "active" },
  paused: { label: "已暂停", dot: "#94a3b8", group: "active" },
  retry_wait: { label: "等待恢复", dot: "#d97706", group: "active" },
  reconciling: { label: "结果未返回", dot: "#d97706", group: "active" },
  succeeded: { label: "已完成", dot: "#16a34a", group: "completed" },
  partial: { label: "部分完成", dot: "#16a34a", group: "completed" },
  failed: { label: "失败", dot: "#dc2626", group: "failed" },
  cancelled: { label: "已取消", dot: "#94a3b8", group: "other" },
};

const FILTERS: Array<{ value: "all" | Group; label: string }> = [
  { value: "all", label: "全部状态" },
  { value: "active", label: "进行中" },
  { value: "completed", label: "已生成/已完成" },
  { value: "draft", label: "草案" },
  { value: "failed", label: "失败" },
];

function statusOf(value: string) {
  return STATUS[value] ?? { label: "状态未知", dot: "#94a3b8", group: "other" as Group };
}

/* 全列统一 YYYY-MM-DD HH:mm，不混用「今天 14:20」和「12月18日」。 */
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

/* 打开的目标按真实状态走：草案回设置页，待补充与准备中进任务页，
   已完成进报告页，失败进恢复页。 */
function taskRow(item: CatalogItem): Row {
  const status = statusOf(item.status);
  const path = item.status === "failed"
    ? `/research/${item.task_id}/recovery`
    : (item.status === "succeeded" || item.status === "partial") && item.report_available
      ? `/research/${item.task_id}/report`
      : `/research/${item.task_id}`;
  const removable = item.status === "failed" || item.status === "cancelled";
  return {
    key: `task:${item.task_id}`,
    taskId: item.task_id,
    draftId: null,
    title: item.role_title?.trim() || item.goal,
    company: item.role_company?.trim() || null,
    status: item.status,
    group: status.group,
    time: item.updated_at,
    href: path,
    removable,
    removeHint: removable ? "" : "只有失败或已取消的记录可以删除。",
  };
}

function draftRow(draft: PreparationDraftSummary): Row {
  return {
    key: `draft:${draft.id}`,
    taskId: null,
    draftId: draft.id,
    title: draft.role_title,
    company: null,
    status: "draft",
    group: "draft",
    time: draft.created_at,
    href: `/research/new?draftId=${encodeURIComponent(draft.id)}`,
    removable: false,
    removeHint: "草案不能删除，可以打开后重新设置。",
  };
}

export default function HistoryTable() {
  const router = useRouter();
  const [timezone, setTimezone] = useState<DisplayTimezone>("Asia/Shanghai");
  const [tasks, setTasks] = useState<CatalogItem[]>([]);
  const [drafts, setDrafts] = useState<PreparationDraftSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [draftError, setDraftError] = useState(false);
  const [reload, setReload] = useState(0);
  const [group, setGroup] = useState<"all" | Group>("all");
  const [query, setQuery] = useState("");
  const [pending, setPending] = useState<Row | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const busy = useRef(false);
  const toastTimer = useRef<number | null>(null);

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
    setDraftError(false);
    void (async () => {
      const collected: CatalogItem[] = [];
      let cursor: string | undefined;
      try {
        do {
          const page = await fetchTaskCatalog({ limit: PAGE_SIZE, cursor, signal: controller.signal });
          collected.push(...page.items);
          cursor = page.next_cursor ?? undefined;
        } while (cursor && !controller.signal.aborted);
        if (!active) return;
        setTasks([...new Map(collected.map((item) => [item.task_id, item])).values()]);
      } catch {
        if (!active || controller.signal.aborted) return;
        setError("暂时无法读取准备记录，请重试。");
        setLoading(false);
        return;
      }
      try {
        const items = await fetchPreparationDrafts();
        if (active) setDrafts(items);
      } catch {
        /* 草案读不到不该拖垮整张表：任务照常显示，草案一栏给出重试。 */
        if (active) setDraftError(true);
      }
      if (active) setLoading(false);
    })();
    return () => { active = false; controller.abort(); };
  }, [reload]);

  useEffect(() => () => { if (toastTimer.current) window.clearTimeout(toastTimer.current); }, []);

  function showToast(message: string) {
    setToast(message);
    if (toastTimer.current) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 2400);
  }

  const rows = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    return [...tasks.map(taskRow), ...drafts.map(draftRow)]
      .filter((row) => (group === "all" || row.group === group)
        && (!keyword || `${row.title} ${row.company ?? ""}`.toLowerCase().includes(keyword)))
      .sort((a, b) => Date.parse(b.time) - Date.parse(a.time));
  }, [tasks, drafts, group, query]);

  async function confirmDelete() {
    if (!pending?.taskId || busy.current) return;
    busy.current = true;
    setDeleting(true);
    setDeleteError(null);
    try {
      /* 列表不返回任务版本号，删除前读一次最新状态，用它带版本号提交。 */
      const status = await fetchResearchStatus(pending.taskId);
      if (status.status !== "failed" && status.status !== "cancelled") {
        setDeleteError("这条记录的状态已经变化，现在不能删除。");
        return;
      }
      await removeFailedTask(pending.taskId, status.version);
      forgetTask(pending.taskId);
      setPending(null);
      setReload((value) => value + 1);
      showToast("已删除");
    } catch (cause) {
      setDeleteError(cause instanceof ApiError && cause.status === 409
        ? "这条记录的状态已经变化，请刷新后重试。"
        : "删除没有完成，记录未被改动。请稍后重试。");
    } finally {
      busy.current = false;
      setDeleting(false);
    }
  }

  return (
    <div className="flex min-w-0 flex-col">
      <header className="mb-5 flex flex-wrap items-start justify-between gap-5">
        <div className="min-w-0">
          <h1 className="m-0 text-[22px] leading-[1.3] font-semibold tracking-[-0.02em] text-[#0f172a]">准备记录</h1>
          <p className="m-0 mt-1 text-[13.5px] leading-[1.55] text-[#64748b]">
            查看所有准备任务与未开始的草案，点击任意一行进入对应阶段。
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
            "h-[34px] min-w-[136px] cursor-pointer appearance-none rounded-lg border border-slate-900/[0.14] bg-white bg-[length:14px] bg-[right_10px_center] bg-no-repeat px-2.5 pr-7 text-[13px] text-[#0f172a] transition-[border-color,box-shadow] hover:border-slate-900/[0.24]",
            FOCUS_RING,
          )}
          style={{ backgroundImage: "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%2364748b' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E\")" }}
          value={group}
          aria-label="状态筛选"
          onChange={(event) => setGroup(event.target.value as "all" | Group)}
        >
          {FILTERS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
        </select>
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-[#64748b]" aria-hidden="true" />
          <input
            type="search"
            className={cn(
              "h-8 w-[220px] rounded-lg border border-slate-900/[0.14] bg-white pr-2.5 pl-8 text-[13px] text-[#0f172a] transition-[border-color,box-shadow] placeholder:text-[#94a3b8] hover:border-slate-900/[0.24]",
              FOCUS_RING,
            )}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索岗位或公司"
            aria-label="搜索岗位或公司"
          />
        </div>
      </div>

      {draftError ? (
        <p className="m-0 mb-3 text-[12.5px] text-[#64748b]" role="status">
          暂时无法读取未开始的草案。
          <button type="button" className={cn("ml-1 cursor-pointer rounded-[6px] border-0 bg-transparent px-1 py-0.5 text-[12.5px] text-[#0066ff] hover:underline", FOCUS_RING)} onClick={() => setReload((value) => value + 1)}>重新读取</button>
        </p>
      ) : null}

      {error ? (
        <ErrorNotice actions={
          <button type="button" className={cn(BTN_PRIMARY, "h-[34px] px-3.5 text-[13px] font-medium", FOCUS_RING)} onClick={() => setReload((value) => value + 1)}>重试读取</button>
        }>{error}</ErrorNotice>
      ) : null}

      <div className="overflow-hidden rounded-[14px] bg-white shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.06)]">
        <table className="w-full border-collapse table-fixed">
          <colgroup>
            <col />
            <col className="w-[140px]" />
            <col className="w-[168px]" />
            <col className="w-[156px]" />
          </colgroup>
          <thead>
            <tr className="border-b border-slate-900/[0.08] bg-[#fafbfc]">
              <th className="px-5 py-[11px] text-left text-[12px] font-semibold text-[#64748b]" scope="col">岗位</th>
              <th className="px-5 py-[11px] text-left text-[12px] font-semibold text-[#64748b]" scope="col">状态</th>
              <th className="px-5 py-[11px] text-left text-[12px] font-semibold text-[#64748b]" scope="col">更新时间</th>
              <th className="py-[11px] pr-[26px] pl-5 text-right text-[12px] font-semibold text-[#64748b]" scope="col">操作</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const status = statusOf(row.status);
              return (
                <tr
                  key={row.key}
                  className="cursor-pointer border-b border-slate-900/[0.08] transition-colors last:border-b-0 hover:bg-[#f8fafc]"
                  onClick={() => router.push(row.href)}
                >
                  <td className="px-5 py-3.5 align-middle">
                    <div className="truncate text-[14px] font-semibold text-[#0f172a]" title={row.title}>{row.title}</div>
                    {row.company ? <div className="mt-0.5 truncate text-[12.5px] text-[#64748b]">{row.company}</div> : null}
                  </td>
                  <td className="px-5 py-3.5 align-middle">
                    <span className="inline-flex items-center gap-[7px] text-[13px] font-medium whitespace-nowrap text-[#475569]">
                      <span className="size-[7px] shrink-0 rounded-full" style={{ backgroundColor: status.dot }} aria-hidden="true" />
                      {status.label}
                    </span>
                  </td>
                  <td className="px-5 py-3.5 align-middle text-[13px] tabular-nums whitespace-nowrap text-[#64748b]">
                    {formatTime(row.time, timezone)}
                  </td>
                  <td className="py-3.5 pr-[26px] pl-5 align-middle" onClick={(event) => event.stopPropagation()}>
                    <div className="flex items-center justify-end gap-2 whitespace-nowrap">
                      <Link
                        className={cn("rounded-[6px] px-2 py-1 text-[13px] font-medium whitespace-nowrap text-[#0066ff] no-underline transition-colors hover:bg-[#eff6ff]", FOCUS_RING)}
                        href={row.href}
                      >
                        打开
                      </Link>
                      <button
                        type="button"
                        className={cn("cursor-pointer rounded-[6px] border-0 bg-transparent px-2 py-1 text-[13px] font-medium whitespace-nowrap text-[#64748b] transition-colors hover:bg-[#fef2f2] hover:text-[#dc2626] disabled:cursor-not-allowed disabled:opacity-45 disabled:hover:bg-transparent disabled:hover:text-[#64748b]", FOCUS_RING)}
                        disabled={!row.removable}
                        title={row.removable ? undefined : row.removeHint}
                        onClick={() => { setDeleteError(null); setPending(row); }}
                      >
                        删除
                      </button>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {loading ? <LoadingRegion label="正在读取准备记录…" /> : null}
        {!loading && !error && !rows.length ? (
          <p className="m-0 px-5 py-[52px] text-center text-[13.5px] text-[#64748b]">没有匹配的准备记录</p>
        ) : null}
        {!loading && !error && rows.length ? (
          <div className="flex items-center justify-between border-t border-slate-900/[0.08] bg-[#fafbfc] px-5 py-3 text-[12.5px] text-[#64748b]">
            <span className="tabular-nums">共 {rows.length} 条记录</span>
            {/* 接口只返回游标，没有 total / total_pages / page，所以这里不渲染翻页按钮。 */}
          </div>
        ) : null}
      </div>

      <ConfirmDialog
        open={pending !== null}
        title="删除这条记录？"
        confirmLabel="删除"
        danger
        busy={deleting}
        onConfirm={() => void confirmDelete()}
        onClose={() => { if (!deleting) setPending(null); }}
      >
        <p>
          确定删除「{pending?.title}{pending?.company ? `（${pending.company}）` : ""}」吗？你的背景和目标岗位不受影响。
        </p>
        <p className="mt-2">删除后它不再出现在准备记录里；执行记录与费用台账仍保留在服务端。</p>
        {deleteError ? <p className="mt-2 text-[#dc2626]" role="alert">{deleteError}</p> : null}
      </ConfirmDialog>

      {toast ? (
        <div role="status" aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-6 z-[120] flex justify-center px-4">
          <div className="rounded-[9px] bg-[#0f172a] px-[15px] py-[9px] text-[13px] font-medium text-white shadow-[0_8px_24px_rgba(15,23,42,0.2)]">{toast}</div>
        </div>
      ) : null}
    </div>
  );
}
