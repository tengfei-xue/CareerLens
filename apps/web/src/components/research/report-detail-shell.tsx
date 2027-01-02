"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, Check, Info } from "lucide-react";
import Link from "../../components/research/task-history-link";
import { cn } from "../ui/lib/utils";
import { changeScheduleItem, fetchSchedule, importReportItem, importReportSchedule, removeScheduleItems } from "../../lib/preparation-schedule-api";
import { evidenceForClaim } from "../../lib/report-view";
import { actionRows, formatReportTime, focusItems, importedActionIds, removableReportPractice } from "../../lib/report-focus";
import { fetchPreferences, type DisplayTimezone } from "../../lib/preferences-api";
import type { ResearchReport } from "../../lib/research-api";
import ReportOverviewView from "./report-overview-view";
import ReportFocusView from "./report-focus-view";
import ReportSourcesView from "./report-sources-view";
import ReportVersionSelect from "./report-version-select";
import type { PreparationOutputKind } from "../../lib/preparation-report";
import { readableError } from "../../lib/readable-error";

/* 报告详情页的三 Tab 外壳：页头 + 部分完成横幅 + 概览／面试重点／相关资料。
   Tab 栏用 flex-wrap，不给横向滚动：overflow-x-auto 会让容器变成滚动容器，
   纵向多出几像素就冒出一条竖滚动条。 */

const FOCUS_RING =
  "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";

type Tab = "overview" | "focus" | "sources";

export type ReportDetailShellProps = {
  report: ResearchReport;
  taskId: string;
  title: string;
  company: string | null;
  updatedAt: string | null;
  partial: boolean;
  recoveryHref: string | null;
  /** 页头操作区。计数与操作来自同一份每日安排状态，三个 Tab 共用。 */
  actions: (state: {
    joinedCount: number | null;
    totalCount: number;
    busy: boolean;
    onImportRemaining: () => Promise<boolean>;
    onRemoveAll: () => Promise<boolean>;
  }) => React.ReactNode;
};

export default function ReportDetailShell({
  report, taskId, title, company, updatedAt, partial, recoveryHref, actions,
}: ReportDetailShellProps) {
  const [tab, setTab] = useState<Tab>("overview");
  const [timezone, setTimezone] = useState<DisplayTimezone>("Asia/Shanghai");
  const [importedIds, setImportedIds] = useState<ReadonlyMap<string, string> | null>(null);
  const [adding, setAdding] = useState(false);
  const [pendingAction, setPendingAction] = useState<string | null>(null);
  const [actionError, setActionError] = useState("");
  const [toast, setToast] = useState("");
  const [toastTone, setToastTone] = useState<"success" | "warning" | "info">("success");
  /* 后端没能把这条建议加回来的键：按钮置灰并说明原因，不留一个点了没反应的蓝按钮。 */
  const [blockedKeys, setBlockedKeys] = useState<ReadonlySet<string>>(() => new Set());
  const toastTimer = useRef<number | null>(null);

  const showToast = useCallback((message: string, tone: "success" | "warning" | "info" = "success") => {
    setToast(message);
    setToastTone(tone);
    if (toastTimer.current !== null) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => { setToast(""); toastTimer.current = null; }, 3000);
  }, []);

  useEffect(() => () => { if (toastTimer.current !== null) window.clearTimeout(toastTimer.current); }, []);

  const rows = useMemo(() => report.body_json.preparation ? actionRows(report.body_json.preparation) : [], [report]);

  useEffect(() => {
    let active = true;
    void fetchPreferences().then((value) => { if (active) setTimezone(value.timezone); }).catch(() => {});
    return () => { active = false; };
  }, []);

  /* 页头计数和概览每条建议的状态共用这一份 importedIds，不另存计数副本，
     避免切换 Tab 或重新拉取时按钮状态与列表不一致。 */
  const reloadImported = useCallback(() => {
    let active = true;
    void fetchSchedule()
      .then(async (schedule) => {
        if (!active) return;
        const ids = await importedActionIds(schedule.items, rows, report.role_id, taskId);
        if (active) setImportedIds(ids);
      })
      .catch(() => { if (active) setImportedIds(null); });
    return () => { active = false; };
  }, [report.role_id, rows, taskId]);

  useEffect(() => reloadImported(), [reloadImported]);

  useEffect(() => {
    const value = window.location.hash.slice(1) as Tab;
    if (["overview", "focus", "sources"].includes(value)) setTab(value);
  }, []);

  const joinedCount = useMemo(
    () => importedIds === null ? null : rows.filter((row) => importedIds.has(row.key)).length,
    [importedIds, rows],
  );

  const addOne = useCallback(async (kind: PreparationOutputKind, line: number) => {
    const key = `${kind}:${line}`;
    if (adding || importedIds === null) return;
    setAdding(true);
    setPendingAction(key);
    setActionError("");
    try {
      const current = await fetchSchedule();
      const saved = await importReportItem(current.revision, taskId, kind, line);
      const ids = await importedActionIds(saved.items, rows, report.role_id, taskId);
      setImportedIds(ids);
      /* 后端会把这条报告自己移出的条目复活；只有没能复活才算「没加入成功」，
         这时不能报成功，也不能留一个点了没反应的蓝色按钮。 */
      if (ids.has(key)) {
        showToast(saved.restored_count ? "已重新加入每日安排。" : "已加入每日安排。");
      } else if (saved.imported_count === 0) {
        showToast("这条建议此前已加入。", "info");
      } else {
        showToast("这条建议没能重新加入每日安排，可在每日安排里手动添加。", "warning");
        setBlockedKeys((current) => new Set(current).add(key));
      }
    } catch (error) {
      setActionError(readableError(error, "暂时无法加入这条建议，请重试。"));
    } finally {
      setAdding(false);
      setPendingAction(null);
    }
  }, [adding, importedIds, report.role_id, rows, showToast, taskId]);

  /* 报告侧只拿到每日安排条目 id，撤回走既有的按 id 移除接口；
     后端没有按报告键回退的专用接口。 */
  const removeOne = useCallback(async (scheduleItemId: string) => {
    if (adding) return;
    setAdding(true);
    setPendingAction(scheduleItemId);
    setActionError("");
    try {
      const current = await fetchSchedule();
      const practice = current.items.find((item) => item.id === scheduleItemId);
      if (!practice || !removableReportPractice(practice, taskId)) {
        showToast("这条练习已有进度或来自其他来源，请到每日安排中管理。", "info");
        return;
      }
      const saved = await changeScheduleItem(current.revision, scheduleItemId, "remove");
      const ids = await importedActionIds(saved.items, rows, report.role_id, taskId);
      setImportedIds(ids);
      setBlockedKeys((current) => {
        if (!current.size) return current;
        const next = new Set(current);
        for (const row of rows) if (ids.has(row.key)) next.delete(row.key);
        return next;
      });
      showToast("已移出每日安排。");
    } catch (error) {
      setActionError(readableError(error, "暂时无法移出这条建议，请重试。"));
    } finally {
      setAdding(false);
      setPendingAction(null);
    }
  }, [adding, report.role_id, rows, showToast, taskId]);

  /* 页头「加入剩余 N 项」：复用整份导入接口，后端按报告建议去重合并，只补未在
     每日安排里的条目。只有全部补齐才按成功提示，否则如实报告剩余数量。 */
  const importRemaining = useCallback(async (): Promise<boolean> => {
    if (adding) return false;
    setAdding(true);
    setPendingAction("all");
    setActionError("");
    try {
      const current = await fetchSchedule();
      const saved = await importReportSchedule(current.revision, taskId);
      const ids = await importedActionIds(saved.items, rows, report.role_id, taskId);
      setImportedIds(ids);
      setBlockedKeys((current) => {
        if (!current.size) return current;
        const next = new Set([...current].filter((key) => !ids.has(key)));
        return next.size === current.size ? current : next;
      });
      const remaining = rows.filter((row) => !ids.has(row.key)).length;
      if (remaining === 0) {
        showToast("已加入每日安排。");
        return true;
      }
      const message = `还有 ${remaining} 项未能加入每日安排，请稍后重试或在每日安排里手动添加。`;
      setActionError(message);
      showToast(message, "warning");
      return false;
    } catch (error) {
      const message = readableError(error, "暂时无法加入每日安排，请重试。");
      setActionError(message);
      showToast(message, "warning");
      return false;
    } finally {
      setAdding(false);
      setPendingAction(null);
    }
  }, [adding, report.role_id, rows, showToast, taskId]);

  const removeAll = useCallback(async (): Promise<boolean> => {
    if (adding) return false;
    setAdding(true);
    setPendingAction("all");
    setActionError("");
    try {
      let saved = await fetchSchedule();
      const imported = await importedActionIds(saved.items, rows, report.role_id, taskId);
      const matched = new Set(imported.values());
      const scheduleIds = saved.items.filter((item) => matched.has(item.id) && removableReportPractice(item, taskId))
        .map((item) => item.id);
      if (scheduleIds.length) saved = await removeScheduleItems(saved.revision, scheduleIds);
      setImportedIds(await importedActionIds(saved.items, rows, report.role_id, taskId));
      setBlockedKeys(new Set());
      if (!scheduleIds.length) {
        showToast("当前没有可移出的未处理建议。", "info");
        return true;
      }
      showToast(`已从每日安排移出 ${scheduleIds.length} 项。`);
      return true;
    } catch (error) {
      const message = readableError(error, "暂时无法移出全部练习，请重试。");
      setActionError(message);
      showToast(message, "warning");
      return false;
    } finally {
      setAdding(false);
      setPendingAction(null);
    }
  }, [adding, report.role_id, rows, showToast, taskId]);

  const focusCount = useMemo(
    () => (report.body_json.preparation ? focusItems(report.body_json.preparation).length : 0),
    [report],
  );
  const sourceCount = useMemo(
    () => report.body_json.claims.reduce((sum, claim) => sum + evidenceForClaim(report, claim.id).length, 0),
    [report],
  );

  const tabs: { id: Tab; label: string; count: number | null }[] = [
    { id: "overview", label: "概览", count: null },
    { id: "focus", label: "面试重点", count: focusCount },
    { id: "sources", label: "相关资料引用", count: sourceCount },
  ];
  const selectTab = useCallback((next: Tab) => {
    setTab(next);
    window.history.replaceState(null, "", window.location.pathname + window.location.search + "#" + next);
  }, []);
  const moveTab = useCallback((event: React.KeyboardEvent<HTMLButtonElement>, current: Tab) => {
    const index = tabs.findIndex((item) => item.id === current);
    const nextIndex = event.key === "ArrowRight" ? (index + 1) % tabs.length
      : event.key === "ArrowLeft" ? (index - 1 + tabs.length) % tabs.length
        : event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : -1;
    if (nextIndex < 0) return;
    event.preventDefault();
    const next = tabs[nextIndex].id;
    selectTab(next);
    requestAnimationFrame(() => document.getElementById("report-tab-" + next)?.focus());
  }, [selectTab, tabs]);
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <header className="flex min-w-0 flex-col gap-4">
        <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
          <div className="min-w-0 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="m-0 text-[22px] leading-tight font-semibold tracking-[-0.02em] text-[#0f172a] [overflow-wrap:anywhere]">
                {title}
              </h1>
              <StatusBadge partial={partial} />
            </div>
            <div className="flex flex-wrap items-center gap-2 text-[13px] text-[#64748b]">
              {company ? <span className="font-medium text-[#475569]">{company}</span> : null}
              {company ? <span aria-hidden="true" className="text-[#cbd5e1]">·</span> : null}
              <ReportVersionSelect
                timezone={timezone}
                taskId={taskId}
                roleId={report.role_id ?? null}
                title={title}
                company={company}
                fallbackRevision={report.revisions?.at(-1)?.revision ?? null}
              />
              <span aria-hidden="true" className="text-[#cbd5e1]">·</span>
              <span className="tabular-nums">{formatReportTime(updatedAt, timezone)}</span>
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap items-start gap-2 print:hidden">
            {actions({ joinedCount, totalCount: rows.length, busy: adding, onImportRemaining: importRemaining, onRemoveAll: removeAll })}
          </div>
        </div>

        {partial ? (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200/80 bg-amber-50/80 px-4 py-2.5 text-[12.5px] text-amber-900">
            <span>末尾章节因任务中断尚未生成，已完成部分可正常查看。</span>
            {recoveryHref ? (
              <Link className="font-semibold whitespace-nowrap text-amber-900 underline underline-offset-4" href={recoveryHref}>继续生成</Link>
            ) : null}
          </div>
        ) : null}

        <div className="flex flex-wrap items-center gap-7 border-b border-slate-900/[0.08] print:hidden" role="tablist" aria-label="报告内容">
          {tabs.map((item) => {
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                role="tab"
                id={`report-tab-${item.id}`}
                aria-selected={active}
                tabIndex={active ? 0 : -1}
                aria-controls={`report-panel-${item.id}`}
                className={cn(
                  "relative cursor-pointer border-0 bg-transparent py-2.5 px-0.5 text-[13.5px] whitespace-nowrap transition-colors",
                  active
                    ? "font-semibold text-[#0f172a] after:absolute after:inset-x-0 after:-bottom-px after:h-[2px] after:rounded-full after:bg-[#0066ff] after:content-['']"
                    : "font-medium text-[#64748b] hover:text-[#0f172a]",
                  FOCUS_RING,
                )}
                onClick={() => selectTab(item.id)}
                onKeyDown={(event) => moveTab(event, item.id)}
              >
                {item.label}
                {item.count === null ? null : (
                  <span className="ml-1 font-normal tabular-nums text-[#94a3b8]">{item.count}</span>
                )}
              </button>
            );
          })}
        </div>
      </header>

      <div
        id={`report-panel-${tab}`}
        role="tabpanel"
        aria-labelledby={`report-tab-${tab}`}
        className="min-w-0"
      >
        {tab === "overview" ? (
          <ReportOverviewView
            report={report}
            importedIds={importedIds}
            blockedKeys={blockedKeys}
            adding={adding}
            pendingAction={pendingAction}
            onAdd={(kind, line) => void addOne(kind, line)}
            onRemove={(scheduleItemId) => void removeOne(scheduleItemId)}
            actionError={actionError}
            onOpenFocus={() => selectTab("focus")}
          />
        ) : null}
        {tab === "focus" ? (
          <ReportFocusView report={report} onOpenSources={() => selectTab("sources")} />
        ) : null}
        {tab === "sources" ? <ReportSourcesView report={report} /> : null}
      </div>
      {toast ? (
        <div role="status" aria-live="polite" className="fixed bottom-6 left-1/2 z-[90] flex -translate-x-1/2 items-center gap-2 rounded-lg bg-slate-900 px-4 py-2.5 text-[13px] font-medium text-white shadow-xl">
          {/* 没办成的事不能配绿勾：那会让用户以为操作成功了。 */}
          {toastTone === "warning"
            ? <AlertTriangle className="size-4 shrink-0 text-amber-400" aria-hidden="true" />
            : toastTone === "info"
              ? <Info className="size-4 shrink-0 text-slate-300" aria-hidden="true" />
              : <Check className="size-4 shrink-0 text-emerald-400" aria-hidden="true" />}
          <span>{toast}</span>
        </div>
      ) : null}
    </div>
  );
}

function StatusBadge({ partial }: { partial: boolean }) {
  return (
    <span className={cn(
      "inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[11px] font-medium whitespace-nowrap",
      partial ? "bg-amber-50 text-amber-700" : "bg-slate-100 text-slate-600",
    )}>
      <span className={cn("size-1.5 rounded-full", partial ? "bg-amber-500" : "bg-emerald-500")} aria-hidden="true" />
      {partial ? "部分完成" : "已完成"}
    </span>
  );
}
