"use client";

import { useMemo, useState } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_PRIMARY } from "../ui/saas-surface";
import { focusItems, focusShortTitle, splitAdvice, type FocusItem } from "../../lib/report-focus";
import type { ResearchReport } from "../../lib/research-api";

/* 面试重点 Tab：左列考点、右列详情。考点详情只讲「怎么答」，
   原文摘录一律放到「相关资料」Tab，这里最多留一个安静的来源链接。 */

const FOCUS_RING =
  "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";

/* 常见追问默认收起成一行问题，点开看怎么接才算答到位。
   「回答思路」是后端按这条要求整体给的，优先用它；没有才退回检验标准。 */
function FollowupList({ item }: { item: FocusItem }) {
  const [open, setOpen] = useState<string | null>(null);
  if (!item.followups.length) return null;
  const hasOutline = item.followups.some((followup) => followup.outline.length > 0);
  return (
    <div className="space-y-2">
      <div className="flex items-baseline gap-2">
        <h3 className="m-0 text-[12px] font-semibold text-[#475569]">常见追问</h3>
        <span className="text-[12px] text-[#94a3b8]">
          {item.followups.length} 条 · {hasOutline ? "点开看回答思路" : "点开看得分点"}
        </span>
      </div>
      <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
        {item.followups.map((followup) => {
          const expanded = open === followup.id;
          return (
            <li key={followup.id} className="relative isolate rounded-lg bg-white ring-1 ring-slate-900/[0.07]">
              <button
                type="button"
                aria-expanded={expanded}
                className={cn(
                  "relative z-10 flex w-full cursor-pointer items-start gap-2 rounded-lg border-0 bg-white px-3 py-2 text-left hover:bg-[#f8fafc]",
                  FOCUS_RING,
                )}
                onClick={() => setOpen(expanded ? null : followup.id)}
              >
                <ChevronDown
                  className={cn("mt-0.5 size-3.5 shrink-0 text-[#64748b] transition-transform duration-150", expanded && "rotate-180")}
                  aria-hidden="true"
                />
                  <span className="min-w-0 flex-1 text-[13.5px] leading-[1.6] text-[#1e293b] [overflow-wrap:anywhere]">{followup.question}</span>
              </button>
              {expanded ? (
                <div className="px-3 pb-3 pl-8">
                  {followup.outline.length ? (
                    <div className="space-y-1.5">
                      <p className="m-0 text-[12px] font-medium text-[#64748b]">回答思路</p>
                      <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
                        {followup.outline.map((point, index) => (
                          <li key={index} className="flex gap-2 text-[13px] leading-[1.65] text-[#475569] [overflow-wrap:anywhere]">
                            <span className="mt-px shrink-0 text-[11px] leading-[1.9] tabular-nums text-[#94a3b8]" aria-hidden="true">{index + 1}.</span>
                            <span className="min-w-0">{point}</span>
                          </li>
                        ))}
                      </ul>
                      {followup.criteria ? (
                        <p className="m-0 pt-1 text-[13px] leading-[1.65] text-[#475569]">
                          <span className="font-medium text-[#0f172a]">得分点：</span>
                          {followup.criteria}
                        </p>
                      ) : null}
                    </div>
                  ) : followup.criteria ? (
                    <p className="m-0 text-[13px] leading-[1.65] text-[#475569]">
                      <span className="font-medium text-[#0f172a]">得分点：</span>
                      {followup.criteria}
                    </p>
                  ) : null}
                </div>
              ) : null}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function FocusDetail({
  item, total, onOpenSources, onPrev, onNext,
}: {
  item: FocusItem;
  total: number;
  onOpenSources: () => void;
  onPrev?: () => void;
  onNext?: () => void;
}) {
  return (
    <div className="flex min-h-[380px] flex-col justify-between rounded-[14px] bg-white p-6 shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.06)] sm:p-7">
      <div className="space-y-5">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2 text-[12px] text-[#64748b]">
            <span className="tabular-nums">第 {String(item.line).padStart(2, "0")} 项</span>
            {item.category ? <><span aria-hidden="true">·</span><span className="font-medium">{item.category}</span></> : null}
          </div>
          <h2 className="m-0 text-[18px] leading-[1.45] font-semibold tracking-[-0.015em] text-[#0f172a]">
            {focusShortTitle(item)}
          </h2>
          {item.shortTitle ? (
            <p className="m-0 text-[12.5px] leading-[1.65] whitespace-pre-line text-[#64748b]">
              对应岗位要求：{item.requirement}
            </p>
          ) : null}
        </div>

        {item.advice.map((group) => (
          <div key={group.kind} className="space-y-2">
            <h3 className="m-0 text-[12px] font-semibold text-[#475569]">
              {group.kind === "gap_report" ? "差距自查要点" : group.kind === "interview_checklist" ? "面试练习要点" : group.kind === "focus" ? "练习要点" : "练习要点"}
            </h3>
            <ul className="m-0 flex list-none flex-col gap-2.5 p-0">
              {group.actions.map((action, index) => {
                const { head, rest } = splitAdvice(action);
                return (
                  <li key={index} className="rounded-xl border border-slate-900/[0.05] bg-[#fafbfc] px-4 py-3">
                    <p className="m-0 flex gap-2.5 text-[14px] leading-[1.75] text-[#334155]">
                      <span className="mt-px shrink-0 text-[12px] leading-[1.95] tabular-nums text-[#94a3b8]" aria-hidden="true">
                        {index + 1}.
                      </span>
                      <span className="min-w-0 [overflow-wrap:anywhere]">
                        <span className={cn(rest && "font-semibold text-[#0f172a]")}>{head}</span>
                        {rest ? <span className="mt-1 block text-[13px] leading-[1.7] text-[#64748b]">{rest}</span> : null}
                      </span>
                    </p>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}

        <FollowupList key={item.line} item={item} />
      </div>

      <div className="mt-6 border-t border-slate-900/[0.06] pt-6">
        <div className="flex items-center justify-between gap-3">
          <button
            type="button"
            disabled={!onPrev}
            className={cn("h-[32px] cursor-pointer rounded-lg bg-white px-3 text-[12.5px] font-medium text-[#0f172a] shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.11)] transition-colors hover:bg-[#f8fafc] disabled:pointer-events-none disabled:opacity-40", FOCUS_RING)}
            onClick={() => onPrev?.()}
          >
            上一项
          </button>
          <span className="text-[12px] tabular-nums text-[#94a3b8]">{item.line} / {total}</span>
          <button
            type="button"
            disabled={!onNext}
            className={cn(BTN_PRIMARY, "h-[32px] cursor-pointer px-3.5 text-[12.5px] font-medium disabled:pointer-events-none disabled:opacity-40", FOCUS_RING)}
            onClick={() => onNext?.()}
          >
            下一项
          </button>
        </div>
        {item.citationIds.length ? (
          <button
            type="button"
            className={cn("mt-4 cursor-pointer rounded-[6px] border-0 bg-transparent px-1.5 py-1 text-[12px] text-[#64748b] transition-colors hover:bg-[#f8fafc] hover:text-[#0066ff]", FOCUS_RING)}
            onClick={onOpenSources}
          >
            来源：查看 {item.citationIds.length} 条参考资料
          </button>
        ) : null}
      </div>
    </div>
  );
}

export default function ReportFocusView({ report, onOpenSources }: { report: ResearchReport; onOpenSources: () => void }) {
  const items = useMemo(() => (report.body_json.preparation ? focusItems(report.body_json.preparation) : []), [report]);
  const [selected, setSelected] = useState(0);
  if (!items.length) {
    return (
      <p className="m-0 rounded-[14px] bg-white px-5 py-[52px] text-center text-[13.5px] text-[#64748b] shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.06)]">
        这份报告没有可练的考点。
      </p>
    );
  }
  const index = Math.min(selected, items.length - 1);
  const current = items[index]!;
  return (
    <div className="grid grid-cols-1 items-start gap-4 md:grid-cols-12">
      <nav className="rounded-[14px] bg-white p-2.5 shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.06)] md:col-span-4" aria-label="考点列表">
        <ul className="m-0 flex list-none flex-col gap-1 p-0">
          {items.map((item, position) => {
            const active = position === index;
            return (
              <li key={item.line}>
                <button
                  type="button"
                  aria-current={active ? "true" : undefined}
                  className={cn(
                    "w-full cursor-pointer rounded-[10px] border px-3 py-2.5 text-left transition-colors",
                    active
                      ? "border-[#0066ff]/15 bg-[#f1f6ff]"
                      : "border-transparent bg-transparent hover:bg-[#f8fafc]",
                    FOCUS_RING,
                  )}
                  onClick={() => setSelected(position)}
                >
                  <span className="mb-1 flex items-center gap-2 text-[11px] tabular-nums text-[#94a3b8]">
                    {String(item.line).padStart(2, "0")}
                    {item.category ? <span className="truncate">{item.category}</span> : null}
                  </span>
                  <span className="line-clamp-1 text-[13.5px] leading-snug font-medium text-[#0f172a]" title={item.requirement}>{focusShortTitle(item)}</span>
                </button>
              </li>
            );
          })}
        </ul>
      </nav>
      <div className="self-start md:col-span-8 lg:sticky lg:top-6">
        <FocusDetail
          item={current}
          total={items.length}
          onOpenSources={onOpenSources}
          onPrev={index > 0 ? () => setSelected(index - 1) : undefined}
          onNext={index < items.length - 1 ? () => setSelected(index + 1) : undefined}
        />
      </div>
    </div>
  );
}
