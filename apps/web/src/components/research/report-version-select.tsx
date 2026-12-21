"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Check, ChevronDown } from "lucide-react";
import { fetchResultCatalog, type CatalogItem } from "../../lib/task-catalog";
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
  taskId, roleId, title, company, fallbackRevision,
}: {
  taskId: string;
  roleId: string | null;
  title: string;
  company: string | null;
  fallbackRevision: number | null;
}) {
  const router = useRouter();
  const [items, setItems] = useState<CatalogItem[] | null>(null);
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    void (async () => {
      const collected: CatalogItem[] = [];
      let cursor: string | undefined;
      try {
        do {
          const page = await fetchResultCatalog({ cursor, signal: controller.signal });
          collected.push(...page.items);
          cursor = page.next_cursor ?? undefined;
        } while (cursor && !controller.signal.aborted);
        if (active) setItems(collected);
      } catch {
        if (active && !controller.signal.aborted) setItems([]);
      }
    })();
    return () => { active = false; controller.abort(); };
  }, []);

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
  const currentLabel = versionLabel(currentRevision);
  const latestTaskId = versions[0]?.taskId ?? taskId;

  if (items === null) {
    return <span className="font-medium text-[#475569]">{currentLabel}</span>;
  }

  return (
    <div ref={root} className="relative">
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        className={cn("inline-flex cursor-pointer items-center gap-1 rounded-md border-0 bg-transparent px-1 py-0.5 font-medium text-[#475569] transition-colors hover:bg-slate-900/[0.04] hover:text-[#0f172a]", FOCUS_RING)}
        onClick={() => setOpen((value) => !value)}
      >
        {currentLabel}{versions.length && latestTaskId === taskId ? "（最新）" : ""}
        <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} aria-hidden="true" />
      </button>
      {open ? (
        <div role="menu" className="absolute left-0 z-40 mt-1.5 w-[232px] rounded-xl bg-white p-1.5 shadow-[0_8px_24px_rgba(15,23,42,0.12),0_0_0_1px_rgba(15,23,42,0.08)]">
          {versions.length > 1 ? versions.map((version) => {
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
                  {version.taskId === latestTaskId ? <span className="ml-1.5 text-[11.5px] font-normal text-[#0066ff]">最新</span> : null}
                </span>
                {active ? <Check className="size-3.5 text-[#0066ff]" aria-hidden="true" /> : null}
              </button>
            );
          }) : (
            <p className="m-0 px-2.5 py-2 text-[12.5px] text-[#64748b]">当前仅 1 个版本</p>
          )}
        </div>
      ) : null}
    </div>
  );
}
