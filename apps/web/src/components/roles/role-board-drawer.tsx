"use client";

import { useEffect } from "react";
import { X } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_GHOST, BTN_PRIMARY } from "../ui/saas-surface";
import { BOARD_COLUMNS, type BoardColumn } from "../../lib/role-board-store";
import { formatCity, formatSalary, monogramOf, type RoleDetailView } from "../../lib/role-view";
import RoleDetailSections, { type MatchFilter, type PracticeState } from "./role-detail-sections";

/* 看板详情抽屉：留在当前页滑出，JD 在前、对照在后，不会跳回「发现与对照」。 */
export default function RoleBoardDrawer({
  role,
  column,
  hasReport,
  filter,
  onFilter,
  practices,
  onAddPractice,
  onColumn,
  onEdit,
  onRemove,
  onClose,
}: {
  role: RoleDetailView | null;
  column: BoardColumn;
  hasReport: boolean;
  filter: MatchFilter;
  onFilter: (filter: MatchFilter) => void;
  practices: Record<string, PracticeState>;
  onAddPractice: (rowKey: string, text: string) => void;
  onColumn: (next: BoardColumn) => void;
  onEdit?: () => void;
  onRemove: () => void;
  onClose: () => void;
}) {
  useEffect(() => {
    if (!role) return;
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [role, onClose]);

  if (!role) return null;
  const monogram = monogramOf(role.company, role.title);
  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-900/28 backdrop-blur-[2px]"
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={`${role.title} 岗位详情与对照`}
        className="flex h-full w-[min(560px,100vw)] flex-col overflow-hidden bg-white shadow-[-12px_0_40px_rgba(15,23,42,0.12)]"
      >
        <div className="flex shrink-0 items-start justify-between gap-4 border-b border-slate-900/[0.07] px-6 py-4">
          <div className="min-w-0">
            <div className="text-[11px] font-medium tracking-wide text-[#0066ff]">岗位详情与对照</div>
            <h2 className="m-0 mt-0.5 truncate text-[17px] font-semibold text-slate-900">{role.title}</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className="grid size-8 shrink-0 cursor-pointer place-items-center rounded-lg border-0 bg-transparent text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="size-4" />
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-5">
          <div className="flex items-start gap-3">
            <div className={cn("grid size-10 shrink-0 place-items-center rounded-xl text-[12px] font-bold", monogram.tone)} aria-hidden="true">
              {monogram.text}
            </div>
            <div className="min-w-0">
              <div className="text-[13px] font-semibold text-slate-900">{role.company || "公司未填写"}</div>
              <div className="mt-0.5 text-[12px] text-slate-500 tabular-nums">
                {formatCity(role.city)}
                {role.experience ? ` · ${role.experience}` : ""}
                {role.education ? ` · ${role.education}` : ""}
                {` · ${formatSalary(role.salary)}`}
              </div>
              <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[11.5px] text-slate-400">
                {role.industry ? <span>{role.industry}</span> : null}
                {role.scale ? <span>{role.scale}</span> : null}
                {role.updatedLabel ? <span className="tabular-nums">{role.updatedLabel} 更新</span> : null}
                <span>{role.sourceName}</span>
              </div>
            </div>
          </div>

          <div className="flex items-center justify-between gap-2 rounded-xl bg-[#f8fafc] p-3 ring-1 ring-slate-900/[0.06]">
            <span className="text-[12px] font-medium text-slate-600">当前看板状态</span>
            <label className="sr-only" htmlFor="board-drawer-status">看板状态</label>
            <select
              id="board-drawer-status"
              value={column}
              onChange={(event) => onColumn(event.target.value as BoardColumn)}
              className="h-8 min-w-[110px] cursor-pointer rounded-lg border border-slate-900/[0.14] bg-white px-2.5 text-[12px] font-medium text-slate-900 outline-none focus:border-[#0066ff] focus:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]"
            >
              {BOARD_COLUMNS.map((value) => <option key={value} value={value}>{value}</option>)}
            </select>
          </div>

          <RoleDetailSections
            role={role}
            idPrefix="kd"
            filter={filter}
            onFilter={onFilter}
            practices={practices}
            onAddPractice={onAddPractice}
          />
        </div>

        <div className="flex shrink-0 items-center justify-between gap-3 border-t border-slate-900/[0.07] bg-[#fbfcfd] px-6 py-3.5">
          <button
            type="button"
            onClick={onRemove}
            className={cn(BTN_GHOST, "h-[34px] cursor-pointer px-3 text-[12px] font-medium text-red-600 hover:bg-red-50")}
          >
            移出看板
          </button>
          <div className="flex items-center gap-2">
            {onEdit ? (
              <button
                type="button"
                onClick={onEdit}
                className={cn(BTN_GHOST, "h-[34px] cursor-pointer px-3 text-[12px] font-medium text-slate-700")}
              >
                编辑岗位
              </button>
            ) : null}
            {hasReport ? (
              <a href="/results" className={cn(BTN_GHOST, "h-[34px] px-3 text-[12px] font-medium text-emerald-700 no-underline")}>
                查看准备报告
              </a>
            ) : null}
            {role.roleId ? (
              <a href={`/research/new?roleId=${encodeURIComponent(role.roleId)}`} className={cn(BTN_PRIMARY, "h-[34px] px-4 text-[12.5px] font-medium no-underline")}>
                开始准备
              </a>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}
