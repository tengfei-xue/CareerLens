"use client";

import type { GapSelection } from "../../lib/preparation-schedule-api";

import SideDrawer from "../ui/overlays";
import InterviewReviews from "./interview-reviews";
import { cn } from "../ui/lib/utils";
import { BTN_GHOST, BTN_PRIMARY } from "../ui/saas-surface";
import { BOARD_COLUMNS, type BoardColumn } from "../../lib/role-board-store";
import { formatCity, formatSalary, monogramOf, type RoleDetailView } from "../../lib/role-view";
import RoleDetailSections, { type MatchFilter, type PracticeState } from "./role-detail-sections";

/* 看板详情抽屉：留在当前页滑出，JD 在前、对照在后，不会跳回「发现与对照」。 */
export default function RoleBoardDrawer({
  role,
  onReviewChanged,
  column,
  disabled,
  reportHref,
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
  onReviewChanged: () => void;
  column: BoardColumn;
  disabled: boolean;
  reportHref: string | undefined;
  filter: MatchFilter;
  onFilter: (filter: MatchFilter) => void;
  practices: Record<string, PracticeState>;
  onAddPractice: (rowKey: string, selection?: GapSelection) => void;
  onColumn: (next: BoardColumn) => void;
  onEdit?: () => void;
  onRemove: () => void;
  onClose: () => void;
}) {
  if (!role) return null;
  const monogram = monogramOf(role.company, role.title);
  return (
    <SideDrawer
      open
      title={role.title}
      kicker="岗位详情与对照"
      onClose={onClose}
      footer={
        <>
          <button
            type="button"
            onClick={onRemove}
            className={cn(BTN_GHOST, "h-[34px] cursor-pointer px-3 text-[12px] font-medium text-red-600 hover:bg-red-50")}
          >
            移出看板
          </button>
          <div className="flex flex-wrap items-center gap-2">
            {onEdit ? (
              <button
                type="button"
                onClick={onEdit}
                className={cn(BTN_GHOST, "h-[34px] cursor-pointer px-3 text-[12px] font-medium text-slate-700")}
              >
                编辑岗位
              </button>
            ) : null}
            {reportHref ? (
              <a href={reportHref} className={cn(BTN_GHOST, "h-[34px] px-3 text-[12px] font-medium text-emerald-700 no-underline")}>
                查看准备报告
              </a>
            ) : null}
            {role.roleId ? (
              <a href={`/research/new?roleId=${encodeURIComponent(role.roleId)}`} className={cn(BTN_PRIMARY, "h-[34px] px-4 text-[12.5px] font-medium no-underline")}>
                开始准备
              </a>
            ) : null}
          </div>
        </>
      }
    >
      <div className="space-y-5">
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
            disabled={disabled}
            id="board-drawer-status"
            value={column}
            onChange={(event) => onColumn(event.target.value as BoardColumn)}
            className="h-8 min-w-[110px] cursor-pointer rounded-lg border border-slate-900/[0.14] bg-white px-2.5 text-[12px] font-medium text-slate-900 outline-none focus:border-[#0066ff] focus:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]"
          >
            {BOARD_COLUMNS.map((value) => <option key={value} value={value}>{value}</option>)}
          </select>
        </div>

        {role.roleId ? <InterviewReviews onChanged={onReviewChanged} key={role.roleId} roleId={role.roleId} applied={column === "已投递"} /> : null}

        <RoleDetailSections
          role={role}
          idPrefix="kd"
          filter={filter}
          onFilter={onFilter}
          practices={practices}
          onAddPractice={onAddPractice}
        />
      </div>
    </SideDrawer>
  );
}
