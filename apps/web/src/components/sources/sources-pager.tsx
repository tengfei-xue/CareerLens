"use client";

import { cn } from "../ui/lib/utils";
import type { LearningPagination } from "../../lib/learning-resources-api";
import { FOCUS_RING } from "./sources-surface";

const PAGE_BTN = cn(
  "inline-flex h-[30px] min-w-[30px] cursor-pointer items-center justify-center rounded-[7px] border border-slate-900/[0.14] bg-white px-2 text-[12.5px] font-medium text-[#475569] transition-colors hover:bg-[#f8fafc] hover:text-[#0f172a] disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-45",
  FOCUS_RING,
);

/* 页码条完全由后端返回的分页字段驱动：没有 total / total_pages 就不渲染，
   前端绝不在本地切分页。 */
export default function SourcesPager({ pagination, busy = false, onPage }: {
  pagination: LearningPagination | null | undefined;
  busy?: boolean;
  onPage: (page: number) => void;
}) {
  if (!pagination || pagination.total_pages < 1) return null;
  const { page, total, total_pages: totalPages } = pagination;
  return (
    <nav className="flex flex-wrap items-center justify-between gap-2.5 pt-4 pb-1 text-[12.5px] text-[#64748b]" aria-label="分页">
      <span className="tabular-nums">共 {total} 条 · 第 {page} / {totalPages} 页</span>
      <div className="flex items-center gap-1">
        <button type="button" className={PAGE_BTN} disabled={busy || page <= 1} onClick={() => onPage(page - 1)}>上一页</button>
        {Array.from({ length: totalPages }, (_, index) => index + 1).map((value) => (
          <button
            key={value}
            type="button"
            aria-current={value === page ? "page" : undefined}
            disabled={busy}
            onClick={() => onPage(value)}
            className={cn(PAGE_BTN, value === page && "border-[#0066ff] bg-[#0066ff] font-semibold text-white hover:bg-[#0066ff] hover:text-white")}
          >
            {value}
          </button>
        ))}
        <button type="button" className={PAGE_BTN} disabled={busy || page >= totalPages} onClick={() => onPage(page + 1)}>下一页</button>
      </div>
    </nav>
  );
}
