"use client";

import { useState } from "react";
import { ArrowRight, Check } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_PRIMARY, SURFACE_CARD } from "../ui/saas-surface";
import { actionRows, focusItems, overviewSummary } from "../../lib/report-focus";
import type { ResearchReport } from "../../lib/research-api";

/* 概览：左栏交代这份报告覆盖了什么、还差什么，右栏列出导入每日安排会得到的练习。
   后端没有「整体判断」「优势」「风险」这类结论字段，这里只用数得出来的事实：
   要求条数、背景是否对得上、行动与追问数量。写不出结论就不写。 */

const FOCUS_RING =
  "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";

const TONE_TEXT = { ready: "text-emerald-700", gap: "text-amber-700" } as const;

/* 一份报告常有十几项建议，全铺开会把概览拉成一条长卷。
   默认只给 6 条，其余按需展开；每条都是同一份导入接口的产物，展开不改变含义。 */
const COLLAPSED_ROWS = 6;

export default function ReportOverviewView({
  report,
  imported,
  onOpenFocus,
}: {
  report: ResearchReport;
  imported: ReadonlySet<string>;
  onOpenFocus: () => void;
}) {
  const preparation = report.body_json.preparation;
  if (!preparation) return null;
  const summary = overviewSummary(preparation);
  const rows = actionRows(preparation);
  const items = focusItems(preparation);
  const coveredRatio = summary.requirementCount
    ? Math.round((summary.coveredCount / summary.requirementCount) * 100)
    : 0;
  const [expanded, setExpanded] = useState(false);
  const visibleRows = expanded ? rows : rows.slice(0, COLLAPSED_ROWS);
  const hiddenRows = rows.length - visibleRows.length;
  return (
    <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-12">
      <section className={cn(SURFACE_CARD, "min-w-0 space-y-5 p-6 lg:col-span-7")} aria-labelledby="overview-summary-title">
        <div className="space-y-2">
          <h2 id="overview-summary-title" className="m-0 text-[12px] font-medium text-[#94a3b8]">覆盖情况</h2>
          <p className="m-0 text-[18px] leading-[1.45] font-semibold tracking-[-0.015em] text-[#0f172a]">
            {summary.requirementCount} 项岗位要求里，{summary.coveredCount} 项在你的背景中有对应经历
          </p>
          <p className="m-0 text-[13.5px] leading-[1.7] text-[#475569]">
            共 {summary.actionCount} 条练习要点，其中 {summary.followupCount} 条是可能被追问的问题。缺口不代表你不会，只说明个人背景里还没有能对上的经历。
          </p>
        </div>

        <dl className="m-0 grid grid-cols-3 gap-3 border-t border-slate-900/[0.06] pt-5">
          <div className="min-w-0">
            <dt className="text-[12px] text-[#64748b]">有对应经历</dt>
            <dd className="m-0 mt-1 text-[22px] leading-none font-semibold tabular-nums text-[#0f172a]">{summary.coveredCount}</dd>
          </div>
          <div className="min-w-0">
            <dt className="text-[12px] text-[#64748b]">待补充</dt>
            <dd className="m-0 mt-1 text-[22px] leading-none font-semibold tabular-nums text-[#0f172a]">{summary.gapCount}</dd>
          </div>
          <div className="min-w-0">
            <dt className="text-[12px] text-[#64748b]">背景覆盖</dt>
            <dd className="m-0 mt-1 text-[22px] leading-none font-semibold tabular-nums text-[#0f172a]">{coveredRatio}%</dd>
          </div>
        </dl>

        <div className="grid grid-cols-1 gap-5 border-t border-slate-900/[0.06] pt-5 sm:grid-cols-2">
          <RequirementColumn title="有对应经历" tone="ready" items={summary.covered} />
          <RequirementColumn title="待补充" tone="gap" items={summary.gaps} />
        </div>

        <ReportOverviewCta count={items.length} onOpenFocus={onOpenFocus} />
      </section>

      <section className={cn(SURFACE_CARD, "flex min-w-0 flex-col p-6 lg:col-span-5")} aria-labelledby="overview-actions-title">
        <div className="flex items-baseline justify-between gap-3 border-b border-slate-900/[0.06] pb-4">
          <h2 id="overview-actions-title" className="m-0 text-[14px] font-semibold text-[#0f172a]">建议行动</h2>
          <span className="shrink-0 text-[12px] tabular-nums text-[#94a3b8]">{rows.length} 项 · 每项 30 分钟</span>
        </div>
        {rows.length ? (
          <ul className="m-0 flex min-w-0 list-none flex-col divide-y divide-slate-900/[0.05] p-0">
            {visibleRows.map((row) => {
              const added = imported.has(row.title);
              return (
                <li key={row.key} className="flex min-w-0 items-start justify-between gap-3 py-3.5">
                  <div className="min-w-0">
                    <p className="m-0 text-[13.5px] leading-snug font-medium text-[#0f172a] [overflow-wrap:anywhere]">{row.title}</p>
                    <p className="m-0 mt-1 text-[12px] text-[#94a3b8]">{row.actionCount} 条练习要点</p>
                  </div>
                  {added ? (
                    <span className="inline-flex shrink-0 items-center gap-1 text-[12px] font-medium whitespace-nowrap text-emerald-700">
                      <Check className="size-3.5" aria-hidden="true" />
                      已加入
                    </span>
                  ) : (
                    <span className="shrink-0 text-[12px] whitespace-nowrap text-[#94a3b8]">待加入</span>
                  )}
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="m-0 flex-1 py-6 text-[13px] text-[#64748b]">这份报告没有可加入每日安排的建议。</p>
        )}
        {hiddenRows > 0 || expanded ? (
          <button
            type="button"
            className={cn("mt-1 cursor-pointer self-start rounded-[6px] border-0 bg-transparent px-1.5 py-1 text-[12.5px] font-medium text-[#0066ff] transition-colors hover:bg-[#eff6ff]", FOCUS_RING)}
            aria-expanded={expanded}
            onClick={() => setExpanded((value) => !value)}
          >
            {expanded ? "收起" : `展开其余 ${hiddenRows} 项`}
          </button>
        ) : null}
        {/* 后端只有「整份导入」一个接口，没有逐条加入，所以这里不画逐条按钮，
            免得点了没反应。真正加入走页头的「加入每日安排」。 */}
        <p className="m-0 mt-auto border-t border-slate-900/[0.06] pt-3.5 text-[12px] leading-[1.6] text-[#94a3b8]">
          用页头的「加入每日安排」一次导入全部 {rows.length} 项；已加入的不会重复添加。
        </p>
      </section>
    </div>
  );
}

function RequirementColumn({
  title, tone, items,
}: {
  title: string;
  tone: "ready" | "gap";
  items: { line: number; requirement: string }[];
}) {
  return (
    <div className="min-w-0 space-y-2">
      <h3 className="m-0 flex items-center gap-2 text-[12px] font-semibold text-[#0f172a]">
        <span className={cn("size-1.5 rounded-full", tone === "ready" ? "bg-emerald-500" : "bg-amber-500")} aria-hidden="true" />
        {title}
        <span className="font-normal tabular-nums text-[#94a3b8]">{items.length}</span>
      </h3>
      {items.length ? (
        <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
          {items.map((item) => (
            <li key={item.line} className="flex gap-2 text-[13px] leading-[1.6] text-[#475569]">
              <span className={cn("shrink-0 tabular-nums", TONE_TEXT[tone])}>{String(item.line).padStart(2, "0")}</span>
              <span className="min-w-0 [overflow-wrap:anywhere]">{item.requirement}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="m-0 text-[13px] leading-[1.6] text-[#94a3b8]">没有这一类要求。</p>
      )}
    </div>
  );
}

export function ReportOverviewCta({ count, onOpenFocus }: { count: number; onOpenFocus: () => void }) {
  if (!count) return null;
  return (
    <div className="border-t border-slate-900/[0.06] pt-4">
      <button
        type="button"
        className={cn(BTN_PRIMARY, "h-[34px] cursor-pointer px-4 text-[13px] font-medium", FOCUS_RING)}
        onClick={onOpenFocus}
      >
        进入面试重点（{count} 项）
        <ArrowRight className="size-3.5" aria-hidden="true" />
      </button>
    </div>
  );
}
