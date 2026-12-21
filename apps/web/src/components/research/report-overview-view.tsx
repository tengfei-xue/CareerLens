"use client";

import { useState } from "react";
import { ArrowRight, Check, ChevronDown } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_PRIMARY, SURFACE_CARD } from "../ui/saas-surface";
import { ACTION_KIND_LABELS, actionRows, focusItems, reportSummary } from "../../lib/report-focus";
import type { PreparationOutputKind } from "../../lib/preparation-report";
import type { ResearchReport } from "../../lib/research-api";

const FOCUS_RING =
  "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";

export default function ReportOverviewView({
  report,
  imported,
  adding,
  pendingAction,
  onAdd,
  actionError,
  onOpenFocus,
}: {
  report: ResearchReport;
  imported: ReadonlySet<string> | null;
  adding: boolean;
  pendingAction: string | null;
  onAdd: (kind: PreparationOutputKind, line: number) => void;
  actionError: string;
  onOpenFocus: () => void;
}) {
  const preparation = report.body_json.preparation;
  const [expandedActions, setExpandedActions] = useState(false);
  const [filter, setFilter] = useState<"all" | PreparationOutputKind>("all");
  if (!preparation) return null;
  const summary = report.overview;
  const rows = actionRows(preparation);
  const items = focusItems(preparation);
  const orderedRows = [...rows].sort((left, right) => {
    const priority = (kind: PreparationOutputKind) => kind === "gap_report" ? 0 : kind === "skill_recommendations" ? 1 : 2;
    return priority(left.kind) - priority(right.kind) || left.line - right.line;
  });
  const filteredRows = filter === "all" ? orderedRows : orderedRows.filter((row) => row.kind === filter);
  const visibleActions = expandedActions ? filteredRows : filteredRows.slice(0, 6);
  const importedCount = imported === null ? null : rows.filter((row) => imported.has(row.key)).length;
  const kinds = [...new Set(rows.map((row) => row.kind))];

  return (
    <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-12">
      <section className={cn(SURFACE_CARD, "min-w-0 space-y-6 self-start p-6 lg:sticky lg:top-6 lg:col-span-7")} aria-labelledby="overview-verdict-label">
        <div className="space-y-2">
          <div id="overview-verdict-label" className="text-[12px] font-medium text-[#94a3b8]">整体判断</div>
          <h2 className="m-0 text-[18px] leading-[1.4] font-semibold tracking-[-0.015em] text-[#0f172a]">
            {summary?.verdict ?? `${focusItems(preparation).length} 项岗位要求`}
          </h2>
          <p className="m-0 text-[14px] leading-[1.7] text-[#475569]">
            {reportSummary(summary?.summary)}
          </p>
        </div>

        <div className="space-y-5 border-t border-slate-900/[0.06] pt-5">
          <RequirementColumn title="需要多准备" tone="gap" items={summary?.risks ?? []} empty="每条要求都能在背景里找到对应经历。" />
          <RequirementColumn title="你的优势" tone="ready" items={summary?.strengths ?? []} empty="暂无相关经历。" defaultVisible={3} />
        </div>

        <div className="border-t border-slate-900/[0.06] pt-4">
          <button
            type="button"
            className={cn(BTN_PRIMARY, "h-[34px] cursor-pointer px-4 text-[13px] font-medium", FOCUS_RING)}
            onClick={onOpenFocus}
          >
            进入面试重点（{items.length} 项）
            <ArrowRight className="size-3.5" aria-hidden="true" />
          </button>
        </div>
      </section>

      <section className={cn(SURFACE_CARD, "flex min-w-0 flex-col p-6 lg:col-span-5")} aria-labelledby="overview-actions-title">
        <div className="flex items-center justify-between gap-2 border-b border-slate-900/[0.06] pb-4">
          <h2 id="overview-actions-title" className="m-0 text-[14px] font-semibold text-[#0f172a]">建议行动</h2>
          <span className="text-[12px] tabular-nums text-[#94a3b8]">{importedCount === null ? `${rows.length} 项` : `已加入 ${importedCount} / ${rows.length} 项`}</span>
        </div>
        {importedCount === rows.length && rows.length ? <p className="m-0 pt-2.5 text-[12px] text-slate-500">全部建议均已加入每日安排。</p> : null}
        {kinds.length > 1 ? <div className="flex flex-wrap gap-1.5 pt-3" aria-label="建议类型筛选">{(["all", ...kinds] as const).map((kind) => <button key={kind} type="button" aria-pressed={filter === kind} onClick={() => { setFilter(kind); setExpandedActions(false); }} className={cn("cursor-pointer rounded-full border px-2.5 py-1 text-[12px] font-medium", filter === kind ? "border-blue-100 bg-blue-50 text-[#0066ff]" : "border-slate-200 bg-white text-slate-500 hover:text-slate-800", FOCUS_RING)}>{kind === "all" ? "全部" : ACTION_KIND_LABELS[kind]}</button>)}</div> : null}
        {actionError ? <p role="alert" className="m-0 pt-3 text-[12px] leading-relaxed text-red-600">{actionError}</p> : null}
        {rows.length ? (
          <div className="min-w-0 flex-1 divide-y divide-slate-900/[0.05]">
            {visibleActions.map((row) => {
              const added = imported?.has(row.key) ?? false;
              const pending = pendingAction === row.key;
              return (
                <div key={row.key} className="flex min-w-0 items-center justify-between gap-3 py-3">
                  <div className="min-w-0">
                    <p className="m-0 line-clamp-1 text-[13.5px] leading-snug font-medium text-[#0f172a]" title={row.title}>{row.title}</p>
                    <p className="m-0 mt-0.5 text-[12px] text-[#94a3b8]">{ACTION_KIND_LABELS[row.kind]} · 30 分钟 · {row.actionCount} 条要点</p>
                  </div>
                  {added ? (
                    <span className="inline-flex shrink-0 items-center gap-1 text-[12px] font-medium whitespace-nowrap text-slate-400">
                      <Check className="size-3.5" aria-hidden="true" />
                      已加入
                    </span>
                  ) : (
                    <button type="button" disabled={adding || imported === null} title={imported === null ? "正在核对每日安排" : undefined} onClick={() => onAdd(row.kind, row.line)} className={cn("shrink-0 cursor-pointer border-0 bg-transparent px-1 py-0.5 text-[12px] font-medium whitespace-nowrap text-[#0066ff] hover:underline disabled:cursor-not-allowed disabled:text-[#94a3b8]", FOCUS_RING)}>{pending ? "加入中…" : "加入"}</button>
                  )}
                </div>
              );
            })}
          </div>
        ) : (
          <p className="m-0 flex-1 py-6 text-[13px] text-[#64748b]">这份报告没有可加入每日安排的建议。</p>
        )}
        {filteredRows.length > 6 ? <ExpandButton expanded={expandedActions} onClick={() => setExpandedActions((value) => !value)} label={`展开其余 ${filteredRows.length - 6} 项`} /> : null}
      </section>
    </div>
  );
}

/* 优势与待准备两栏都列岗位要求原文：这是接口真正给出的内容，
   用户能直接对着它判断自己缺哪一块，比一句笼统评价有用。 */
function RequirementColumn({
  title, tone, items, empty, defaultVisible = items.length,
}: {
  title: string;
  tone: "ready" | "gap";
  items: string[];
  empty: string;
  defaultVisible?: number;
}) {
  const [expanded, setExpanded] = useState(false);
  const visible = expanded ? items : items.slice(0, defaultVisible);
  return (
    <div className="min-w-0 space-y-2">
      <h3 className="m-0 flex items-center gap-2 text-[12px] font-semibold text-[#0f172a]">
        <span className={cn("size-1.5 rounded-full", tone === "ready" ? "bg-emerald-500" : "bg-amber-500")} aria-hidden="true" />
        {title}
        <span className="font-normal tabular-nums text-[#94a3b8]">{items.length}</span>
      </h3>
      {items.length ? (
        <ul className="m-0 flex list-none flex-col gap-2.5 p-0">
          {visible.map((item, index) => (
            <li key={`${index}-${item}`} className="flex gap-2.5 text-[13.5px] leading-[1.65] text-[#475569]">
              <span className="mt-[9px] size-1 shrink-0 rounded-full bg-slate-300" aria-hidden="true" />
              <span className="min-w-0 [overflow-wrap:anywhere]">{item}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="m-0 text-[13.5px] leading-[1.6] text-[#94a3b8]">{empty}</p>
      )}
      {items.length > defaultVisible ? <ExpandButton expanded={expanded} onClick={() => setExpanded((value) => !value)} label={`展开其余 ${items.length - defaultVisible} 项`} /> : null}
    </div>
  );
}

function ExpandButton({ expanded, onClick, label }: { expanded: boolean; onClick: () => void; label: string }) {
  return <button type="button" aria-expanded={expanded} onClick={onClick} className={cn("mt-3 flex cursor-pointer items-center gap-1 border-0 bg-transparent p-0 text-[12.5px] font-medium text-[#64748b] hover:text-[#0066ff]", FOCUS_RING)}>{expanded ? "收起" : label}<ChevronDown className={cn("size-3.5 transition-transform", expanded && "rotate-180")} aria-hidden="true" /></button>;
}
