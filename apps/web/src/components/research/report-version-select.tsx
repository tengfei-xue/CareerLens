"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Check, ChevronDown } from "lucide-react";
import { fetchResultCatalog, type CatalogItem } from "../../lib/task-catalog";
import { formatReportTime } from "../../lib/report-focus";
import { goalSubject } from "../../lib/goal-label";
import { cn } from "../ui/lib/utils";

/* 页头版本下拉：同一目标岗位的历史报告版本都在这里切换。
   版本号只用报告自己的修订号 report_revision；任务乐观锁版本不是报告版本。 */

const FOCUS_RING =
  "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";

type Version = { taskId: string; revision: number | null; time: string };

function versionLabel(revision: number | null): string {
  return revision === null ? "—" : `v${revision}`;
}

export default function ReportVersionSelect({
  taskId, roleId, title, company, fallbackRevision, timezone,
}: {
  taskId: string;
  timezone: string;
  roleId: string | null;
  title: string;
  company: string | null;
  fallbackRevision: number | null;
}) {
  const router = useRouter();
  const [items, setItems] = useState<CatalogItem[] | null>(null);
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);

  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const request = useRef<AbortController | null>(null);

  useEffect(() => () => request.current?.abort(), []);

  async function loadVersions() {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setFailed(false);
    try {
      const page = await fetchResultCatalog({ roleId: roleId ?? undefined, cursor: cursor ?? undefined, signal: controller.signal });
      if (controller.signal.aborted) return;
      setItems((previous) => [...(previous ?? []), ...page.items]);
      setCursor(page.next_cursor);
    } catch {
      if (!controller.signal.aborted) setFailed(true);
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setLoading(false);
    }
  }

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: MouseEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const versions = useMemo<Version[]>(() => {
    if (!items) return [];
    const sameRole = items.filter((item) => item.report_available && (roleId
      ? item.role_id === roleId
      : (item.role_title?.trim() || goalSubject(item.goal)) === title
        && (item.role_company?.trim() || null) === company));
    return sameRole
      .map((item) => ({ taskId: item.task_id, revision: item.report_revision, time: item.completed_at ?? item.updated_at }))
      .sort((a, b) => Date.parse(b.time) - Date.parse(a.time));
  }, [company, items, roleId, title]);

  const current = versions.find((version) => version.taskId === taskId);
  const currentRevision = current?.revision ?? fallbackRevision;
  const currentLabel = currentRevision === null ? "历史版本" : versionLabel(currentRevision);
  const latestTaskId = versions[0]?.taskId ?? taskId;

  return (
    <div ref={root} className="relative">
      <button
        type="button"
        aria-label={"报告版本 " + currentLabel}
        aria-haspopup="menu"
        aria-expanded={open}
        className={cn("inline-flex cursor-pointer items-center gap-1 rounded-md border-0 bg-transparent px-1 py-0.5 font-medium text-[#475569] transition-colors hover:bg-slate-900/[0.04] hover:text-[#0f172a]", FOCUS_RING)}
        onClick={() => {
          if (!open && !items) void loadVersions();
          setOpen(!open);
        }}
      >
        {currentLabel}{versions.length && latestTaskId === taskId ? "（最新）" : ""}
        <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} aria-hidden="true" />
      </button>
      {open ? (
        <div role="menu" className="absolute left-0 z-40 mt-1.5 max-h-[320px] w-[270px] overflow-y-auto rounded-xl bg-white p-1.5 shadow-[0_8px_24px_rgba(15,23,42,0.12),0_0_0_1px_rgba(15,23,42,0.08)]">
          {versions.map((version) => {
            const active = version.taskId === taskId;
            return (
              <button
                key={version.taskId}
                type="button"
                role="menuitem"
                className={cn("flex w-full cursor-pointer items-center justify-between gap-2 rounded-lg border-0 bg-transparent px-2.5 py-2 text-left text-[13px] text-[#0f172a] hover:bg-[#f8fafc]", FOCUS_RING)}
                onClick={() => { setOpen(false); if (!active) router.push(`/research/${version.taskId}/report`); }}
              >
                <span className="font-medium">
                  {versionLabel(version.revision)}
                  <span className="ml-2 text-xs tabular-nums text-slate-500">{formatReportTime(version.time, timezone)}</span>
                  {version.taskId === latestTaskId ? <span className="ml-1.5 text-[11.5px] font-normal text-[#0066ff]">最新</span> : null}
                </span>
                {active ? <Check className="size-3.5 text-[#0066ff]" aria-hidden="true" /> : null}
              </button>
            );
          })}
          {loading ? <p role="status" className="p-2 text-xs text-slate-500">正在读取版本…</p> : null}
          {!loading && (failed || cursor) ? (
            <button type="button" role="menuitem" onClick={() => void loadVersions()} className="w-full p-2 text-left text-xs text-blue-700">
              {failed ? "读取失败，重试" : "加载更早的报告"}
            </button>
          ) : null}
          {!loading && !failed && !cursor && !versions.length ? <p className="p-2 text-xs text-slate-500">暂无版本记录</p> : null}
        </div>
      ) : null}
    </div>
  );
}
