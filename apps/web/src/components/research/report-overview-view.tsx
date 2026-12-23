"use client";

import Link from "next/link";
import { useState } from "react";
import { ArrowRight, Check, ChevronDown, ChevronLeft, ChevronRight, Undo2 } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_PRIMARY, SURFACE_CARD } from "../ui/saas-surface";
import { ACTION_KIND_LABELS, actionRows, cleanOverviewItem, cleanOverviewSummary, focusItems } from "../../lib/report-focus";
import type { PreparationOutputKind } from "../../lib/preparation-report";
import type { ResearchReport } from "../../lib/research-api";

const FOCUS_RING =
  "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";
const PAGE_SIZE = 5;

export default function ReportOverviewView({
  report,
  importedIds,
  blockedKeys,
  adding,
  pendingAction,
  onAdd,
  onRemove,
  actionError,
  onOpenFocus,
}: {
  report: ResearchReport;
  importedIds: ReadonlyMap<string, string> | null;
  blockedKeys: ReadonlySet<string>;
  adding: boolean;
  pendingAction: string | null;
  onAdd: (kind: PreparationOutputKind, line: number) => void;
  onRemove: (scheduleItemId: string) => void;
  actionError: string;
  onOpenFocus: () => void;
}) {
  const preparation = report.body_json.preparation;
  const [filter, setFilter] = useState<"all" | PreparationOutputKind>("all");
  const [page, setPage] = useState(0);
  const [openRow, setOpenRow] = useState<string | null>(null);
  if (!preparation) return null;
  const overview = report.overview;
  const regenerateHref = report.role_id
    ? `/research/new?roleId=${encodeURIComponent(report.role_id)}&new=1`
    : "/research/new";
  const rows = actionRows(preparation);
  const items = focusItems(preparation);
  const orderedRows = [...rows].sort((left, right) => {
    const priority = (kind: PreparationOutputKind) => kind === "gap_report" ? 0 : kind === "skill_recommendations" ? 1 : 2;
    return priority(left.kind) - priority(right.kind) || left.line - right.line;
  });
  const filteredRows = filter === "all" ? orderedRows : orderedRows.filter((row) => row.kind === filter);
  const pageCount = Math.max(1, Math.ceil(filteredRows.length / PAGE_SIZE));
  const currentPage = Math.min(page, pageCount - 1);
  const visibleActions = filteredRows.slice(currentPage * PAGE_SIZE, currentPage * PAGE_SIZE + PAGE_SIZE);
  const importedCount = importedIds === null ? null : rows.filter((row) => importedIds.has(row.key)).length;
  const kinds = [...new Set(rows.map((row) => row.kind))];

  return (
    <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-12">
      <section className={cn(SURFACE_CARD, "min-w-0 space-y-6 self-start p-6 lg:col-span-7")} aria-labelledby="overview-verdict-label">
        <div className="space-y-2">
          <div id="overview-verdict-label" className="text-[12px] font-medium text-[#94a3b8]">整体判断</div>
          {overview ? (
            <>
              <h2 className="m-0 text-[18px] leading-[1.4] font-semibold tracking-[-0.015em] text-[#0f172a]">{overview.verdict}</h2>
              <p className="m-0 text-[14px] leading-[1.7] text-[#475569]">{cleanOverviewSummary(overview.summary)}</p>
            </>
          ) : (
            <div className="space-y-2">
              <h2 className="m-0 text-[18px] leading-[1.4] font-semibold tracking-[-0.015em] text-[#0f172a]">这份报告还没有结构化整体判断</h2>
              <p className="m-0 text-[14px] leading-[1.7] text-[#475569]">按当前标准重新生成后，这里会给出面试官视角的一句话判断和两行准备摘要。</p>
              <Link href={regenerateHref} className="inline-flex items-center gap-1 text-[13px] font-medium text-[#0066ff] hover:underline">
                重新生成报告<ArrowRight className="size-3.5" aria-hidden="true" />
              </Link>
            </div>
          )}
        </div>

        {overview && (
          <div className="grid grid-cols-1 gap-5 border-t border-slate-900/[0.06] pt-5 md:grid-cols-2">
            <RequirementColumn
              title="你的优势"
              tone="ready"
              items={(overview?.strengths ?? []).map(cleanOverviewItem)}
              empty={overview ? "本次报告没有列出额外优势。" : "结构化概览生成后显示在这里。"}
              defaultVisible={3}
            />
            <RequirementColumn
              title="需要多准备"
              tone="gap"
              items={(overview?.risks ?? []).map(cleanOverviewItem)}
              empty={overview ? "本次报告没有列出额外短板。" : "结构化概览生成后显示在这里。"}
              defaultVisible={3}
            />
          </div>
        )}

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
        {kinds.length > 1 ? <div className="flex flex-wrap gap-1.5 pt-3" aria-label="建议类型筛选">{(["all", ...kinds] as const).map((kind) => <button key={kind} type="button" aria-pressed={filter === kind} onClick={() => { setFilter(kind); setPage(0); setOpenRow(null); }} className={cn("cursor-pointer rounded-full border px-2.5 py-1 text-[12px] font-medium", filter === kind ? "border-blue-100 bg-blue-50 text-[#0066ff]" : "border-slate-200 bg-white text-slate-500 hover:text-slate-800", FOCUS_RING)}>{kind === "all" ? "全部" : ACTION_KIND_LABELS[kind]}</button>)}</div> : null}
        {actionError ? <p role="alert" className="m-0 pt-3 text-[12px] leading-relaxed text-red-600">{actionError}</p> : null}
        {rows.length ? (
          <div className="min-w-0 flex-1 divide-y divide-slate-900/[0.05]">
            {visibleActions.map((row) => {
              const scheduleItemId = importedIds?.get(row.key) ?? null;
              const added = scheduleItemId !== null;
              const blocked = !added && blockedKeys.has(row.key);
              const pending = pendingAction === row.key;
              const open = openRow === row.key;
              return (
                <div key={row.key} className="min-w-0 py-3">
                  <div className="flex min-w-0 items-start justify-between gap-3">
                    <button
                      type="button"
                      aria-expanded={open}
                      className={cn("group min-w-0 flex-1 cursor-pointer border-0 bg-transparent p-0 text-left", FOCUS_RING)}
                      onClick={() => setOpenRow(open ? null : row.key)}
                    >
                      <span className={cn("block text-[13.5px] leading-snug font-medium text-[#0f172a]", open ? "" : "line-clamp-1")}>{row.title}</span>
                      <span className="mt-0.5 flex items-center gap-1 text-[12px] text-[#94a3b8]">
                        {ACTION_KIND_LABELS[row.kind]} · 30 分钟 · {row.actionCount} 条要点
                        <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} aria-hidden="true" />
                      </span>
                    </button>
                  {added ? (
                    <button
                      type="button"
                      disabled={adding}
                      title="点击移出每日安排"
                      className={cn("group inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-md border border-emerald-600/20 bg-emerald-50/70 px-2 py-1 text-[12px] font-medium whitespace-nowrap text-emerald-700 transition-colors hover:border-red-200 hover:bg-red-50 hover:text-red-600 disabled:cursor-not-allowed disabled:opacity-60", FOCUS_RING)}
                      onClick={() => onRemove(scheduleItemId)}
                    >
                      <Check className="size-3.5 group-hover:hidden" aria-hidden="true" />
                      <Undo2 className="hidden size-3.5 group-hover:block" aria-hidden="true" />
                      <span className="group-hover:hidden">已加入</span>
                      <span className="hidden group-hover:inline">移出</span>
                    </button>
                  ) : (
                    /* 后端没能把这条加回来时不能继续给一个亮蓝色「加入」：
                       用户点了只会再失败一次。改成灰底并写明原因。 */
                    blocked ? (
                      <span className="shrink-0 rounded-md bg-slate-100 px-2 py-1 text-[12px] font-medium whitespace-nowrap text-slate-500" title="这条建议没能重新加入每日安排，可在每日安排里手动添加。">
                        暂不可加入
                      </span>
                    ) : (
                      <button type="button" disabled={adding || importedIds === null} title={importedIds === null ? "正在核对每日安排" : undefined} onClick={() => onAdd(row.kind, row.line)} className={cn("shrink-0 cursor-pointer border-0 bg-transparent px-1 py-0.5 text-[12px] font-medium whitespace-nowrap text-[#0066ff] hover:underline disabled:cursor-not-allowed disabled:text-[#94a3b8]", FOCUS_RING)}>{pending ? "加入中…" : "加入"}</button>
                    )
                  )}
                  </div>
                  {open ? (
                    <div className="mt-2.5 rounded-xl bg-[#fafbfc] px-3.5 py-3 ring-1 ring-slate-900/[0.05]">
                      <ul className="m-0 flex list-none flex-col gap-2 p-0">
                        {row.instructions.split("\n").map((action, index) => (
                          <li key={index} className="flex gap-2 text-[12.5px] leading-[1.65] text-[#475569] [overflow-wrap:anywhere]">
                            <span className="mt-px shrink-0 text-[11px] leading-[1.85] tabular-nums text-[#94a3b8]" aria-hidden="true">{index + 1}.</span>
                            <span className="min-w-0">{action}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        ) : (
          <p className="m-0 flex-1 py-6 text-[13px] text-[#64748b]">这份报告没有可加入每日安排的建议。</p>
        )}
        {pageCount > 1 ? (
          <div className="mt-2 flex items-center justify-between gap-2 border-t border-slate-900/[0.06] pt-3">
            <button
              type="button"
              disabled={currentPage === 0}
              className={cn("inline-flex h-[28px] cursor-pointer items-center gap-1 rounded-md bg-white px-2 text-[12px] font-medium text-[#475569] shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.11)] hover:bg-[#f8fafc] disabled:pointer-events-none disabled:opacity-40", FOCUS_RING)}
              onClick={() => setPage(currentPage - 1)}
            >
              <ChevronLeft className="size-3.5" aria-hidden="true" />上一页
            </button>
            <span className="text-[12px] tabular-nums text-[#94a3b8]">{currentPage + 1} / {pageCount}</span>
            <button
              type="button"
              disabled={currentPage >= pageCount - 1}
              className={cn("inline-flex h-[28px] cursor-pointer items-center gap-1 rounded-md bg-white px-2 text-[12px] font-medium text-[#475569] shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.11)] hover:bg-[#f8fafc] disabled:pointer-events-none disabled:opacity-40", FOCUS_RING)}
              onClick={() => setPage(currentPage + 1)}
            >
              下一页<ChevronRight className="size-3.5" aria-hidden="true" />
            </button>
          </div>
        ) : null}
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
            <li key={`${index}-${item}`} className="flex gap-2.5 text-[13.5px] leading-[1.65] text-[#475569]" title={item}>
              <span className="mt-[9px] size-1 shrink-0 rounded-full bg-slate-300" aria-hidden="true" />
              {/* 整句原样展示：硬截断成「...」又不给展开入口，等于不让用户看全文。 */}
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
