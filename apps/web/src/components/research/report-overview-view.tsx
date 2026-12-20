"use client";

import { ArrowRight, Check } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_PRIMARY, SURFACE_CARD } from "../ui/saas-surface";
import { actionRows, focusItems, overviewSummary } from "../../lib/report-focus";
import type { ResearchReport } from "../../lib/research-api";

/* 概览按原型布局：左 7 栏「整体判断 → 你的优势／需要多准备 → 进入面试重点」，
   右 5 栏「建议行动」。
   后端没有 verdict / summary / strengths / risks 这些结论字段，所以左栏的判断句和
   两栏清单都换成接口数得出来的事实：要求条数、背景是否对得上。结构与间距照原型，
   文案只用真实数据，不替后端写评价。 */

const FOCUS_RING =
  "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";

export default function ReportOverviewView({
  report,
  imported,
  adding,
  onAddAll,
  onOpenFocus,
}: {
  report: ResearchReport;
  imported: ReadonlySet<string>;
  adding: boolean;
  onAddAll: () => void;
  onOpenFocus: () => void;
}) {
  const preparation = report.body_json.preparation;
  if (!preparation) return null;
  const summary = overviewSummary(preparation);
  const rows = actionRows(preparation);
  const items = focusItems(preparation);
  const pendingCount = rows.filter((row) => !imported.has(row.title)).length;

  return (
    <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-12">
      <section className={cn(SURFACE_CARD, "min-w-0 space-y-6 p-6 lg:col-span-7")} aria-labelledby="overview-verdict-label">
        <div className="space-y-2">
          <div id="overview-verdict-label" className="text-[12px] font-medium text-[#94a3b8]">整体判断</div>
          <h2 className="m-0 text-[18px] leading-[1.4] font-semibold tracking-[-0.015em] text-[#0f172a]">
            {summary.requirementCount} 项岗位要求里，{summary.coveredCount} 项在你的背景中有对应经历
          </h2>
          <p className="m-0 text-[14px] leading-[1.7] text-[#475569]">
            报告围绕每条要求整理了 {summary.actionCount} 条练习要点，其中 {summary.followupCount} 条是可能被追问的问题。待补充的 {summary.gapCount} 项不代表你不会，只说明个人背景里还没有能对上的经历。
          </p>
        </div>

        <div className="grid grid-cols-1 gap-5 border-t border-slate-900/[0.06] pt-5 sm:grid-cols-2">
          <RequirementColumn title="你的优势" tone="ready" items={summary.covered} empty="这份报告没有能对上背景的要求。" />
          <RequirementColumn title="需要多准备" tone="gap" items={summary.gaps} empty="每条要求都能在背景里找到对应经历。" />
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
          {/* 后端只有整份导入一个接口，没有逐条加入；这个按钮走的就是页头那条真实接口，
              所以不画每条自己的「加入」按钮，免得点了没反应。 */}
          <button
            type="button"
            disabled={adding || pendingCount === 0}
            className={cn("cursor-pointer rounded-[6px] border-0 bg-transparent px-1 py-0.5 text-[12px] font-medium whitespace-nowrap text-[#0066ff] transition-colors hover:underline disabled:cursor-not-allowed disabled:text-[#94a3b8] disabled:hover:no-underline", FOCUS_RING)}
            onClick={onAddAll}
          >
            {adding ? "正在加入…" : pendingCount === 0 ? "全部已加入" : "全部加入"}
          </button>
        </div>
        {rows.length ? (
          <div className="min-w-0 flex-1 divide-y divide-slate-900/[0.05]">
            {rows.map((row) => {
              const added = imported.has(row.title);
              return (
                <div key={row.key} className="flex min-w-0 items-center justify-between gap-3 py-3">
                  <div className="min-w-0">
                    <p className="m-0 line-clamp-1 text-[13.5px] leading-snug font-medium text-[#0f172a]" title={row.title}>{row.title}</p>
                    <p className="m-0 mt-0.5 text-[12px] text-[#94a3b8]">30 分钟 · {row.actionCount} 条练习要点</p>
                  </div>
                  {added ? (
                    <span className="inline-flex shrink-0 items-center gap-1 text-[12px] font-medium whitespace-nowrap text-emerald-700">
                      <Check className="size-3.5" aria-hidden="true" />
                      已加入
                    </span>
                  ) : (
                    <span className="shrink-0 text-[12px] whitespace-nowrap text-[#94a3b8]">待加入</span>
                  )}
                </div>
              );
            })}
          </div>
        ) : (
          <p className="m-0 flex-1 py-6 text-[13px] text-[#64748b]">这份报告没有可加入每日安排的建议。</p>
        )}
      </section>
    </div>
  );
}

/* 优势与待准备两栏都列岗位要求原文：这是接口真正给出的内容，
   用户能直接对着它判断自己缺哪一块，比一句笼统评价有用。 */
function RequirementColumn({
  title, tone, items, empty,
}: {
  title: string;
  tone: "ready" | "gap";
  items: { line: number; requirement: string }[];
  empty: string;
}) {
  return (
    <div className="min-w-0 space-y-2">
      <h3 className="m-0 flex items-center gap-2 text-[12px] font-semibold text-[#0f172a]">
        <span className={cn("size-1.5 rounded-full", tone === "ready" ? "bg-emerald-500" : "bg-amber-500")} aria-hidden="true" />
        {title}
        <span className="font-normal tabular-nums text-[#94a3b8]">{items.length}</span>
      </h3>
      {items.length ? (
        <ul className="m-0 flex list-none flex-col gap-1 p-0">
          {items.map((item) => (
            <li key={item.line} className="flex gap-2 text-[13.5px] leading-[1.55] text-[#475569]">
              <span className="shrink-0 tabular-nums text-[#94a3b8]">{String(item.line).padStart(2, "0")}</span>
              <span className="min-w-0 [overflow-wrap:anywhere]">{item.requirement}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="m-0 text-[13.5px] leading-[1.6] text-[#94a3b8]">{empty}</p>
      )}
    </div>
  );
}
