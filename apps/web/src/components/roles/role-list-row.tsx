"use client";

import { X } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { scorePillClass } from "../../lib/role-match";
import { formatCity, formatSalary, monogramOf, type RoleDetailView } from "../../lib/role-view";

/* 列表行：按匹配度排序，悬停时右侧出现「× 跳过」。 */
export default function RoleListRow({
  role,
  selected,
  boardLabel,
  onSelect,
  onSkip,
}: {
  role: RoleDetailView;
  selected: boolean;
  boardLabel: string | null;
  onSelect: () => void;
  onSkip: () => void;
}) {
  const monogram = monogramOf(role.company, role.title);
  return (
    <div
      role="button"
      tabIndex={0}
      aria-current={selected ? "true" : undefined}
      onClick={onSelect}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onSelect();
        }
      }}
      className={cn(
        "group relative cursor-pointer px-4 py-3.5 transition-colors duration-[140ms] outline-none focus-visible:ring-2 focus-visible:ring-[#0066ff] focus-visible:ring-inset",
        selected ? "bg-[#f0f6ff]" : "hover:bg-[#f8fafc]",
      )}
    >
      {selected ? <span aria-hidden="true" className="absolute top-2.5 bottom-2.5 left-0 w-[3px] rounded-r-[4px] bg-[#0066ff]" /> : null}
      <div className="flex items-start gap-3">
        <div className={cn("mt-0.5 grid size-9 shrink-0 place-items-center rounded-[10px] text-[11px] font-bold shadow-sm", monogram.tone)} aria-hidden="true">
          {monogram.text}
        </div>
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex items-start justify-between gap-2">
            <div className="truncate text-[13.5px] leading-snug font-semibold text-slate-900">{role.title}</div>
            <div className="flex shrink-0 items-center gap-1">
              {role.score !== null ? (
                <span className={cn("rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 tabular-nums", scorePillClass(role.score))}>
                  {role.score}%
                </span>
              ) : null}
              {role.thinSample ? (
                <span className="rounded-full px-1.5 py-0.5 text-[10px] font-medium text-slate-400 ring-1 ring-slate-900/[0.08]">
                  样本少
                </span>
              ) : null}
              <button
                type="button"
                title="不感兴趣 / 跳过"
                aria-label={`跳过 ${role.title}`}
                onClick={(event) => { event.stopPropagation(); onSkip(); }}
                className="grid size-5 cursor-pointer place-items-center rounded border-0 bg-transparent text-slate-400 opacity-0 transition-opacity duration-[140ms] group-hover:opacity-100 hover:bg-slate-200/80 hover:text-slate-700 focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-[#0066ff]"
              >
                <X className="size-3" />
              </button>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-x-1.5 text-[12px] text-slate-500 tabular-nums">
            <span className="font-medium text-slate-700">{role.company || "公司未填写"}</span>
            <span className="text-slate-300">·</span>
            <span>{formatCity(role.city)}</span>
            <span className="text-slate-300">·</span>
            <span className="font-medium text-slate-800">{formatSalary(role.salary)}</span>
          </div>
          <div className="flex items-center justify-between gap-2 pt-0.5 text-[11px] text-slate-400">
            {/* 第三行左侧只放从 JD 提取的事实（经验 · 学历 · 技术标签），命中数已经在右栏进度条里。 */}
            <span className="min-w-0 truncate">
              {role.summary ?? (role.comparison === "loading" ? "正在对照背景…" : "原文未提取到经验与学历")}
            </span>
            {/* 右侧：已进看板显示状态徽标，否则显示发布 / 更新时间，行行左右对齐不留空洞。 */}
            {boardLabel ? (
              <span className="shrink-0 rounded bg-slate-100 px-1.5 font-medium text-slate-600">{boardLabel}</span>
            ) : role.updatedLabel ? (
              <span className="shrink-0 tabular-nums">{role.updatedLabel}</span>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}
