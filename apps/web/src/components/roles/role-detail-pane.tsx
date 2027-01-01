"use client";

import type { GapSelection } from "../../lib/preparation-schedule-api";

import Link from "next/link";
import { ArrowRight, Bookmark, BookmarkCheck, FileText } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_GHOST, BTN_PRIMARY, SURFACE_CARD } from "../ui/saas-surface";
import { formatCity, formatSalary, monogramOf, type RoleDetailView } from "../../lib/role-view";
import RoleDetailSections, { SourceLink, type MatchFilter, type PracticeState } from "./role-detail-sections";

export type DetailAnchor = "jd" | "match";

/* 右栏吸顶详情台：紧凑进度条取代大圆环，下面是「岗位描述 | 背景对照」锚点条，
   内容顺序固定为 JD 在前、对照在后。 */
export default function RoleDetailPane({
  role,
  anchor,
  onAnchor,
  filter,
  onFilter,
  practices,
  onAddPractice,
  inBoard,
  reportHref,
  saving,
  onSaveToBoard,
  emptyHint,
}: {
  role: RoleDetailView | null;
  anchor: DetailAnchor;
  onAnchor: (anchor: DetailAnchor) => void;
  filter: MatchFilter;
  onFilter: (filter: MatchFilter) => void;
  practices: Record<string, PracticeState>;
  onAddPractice: (rowKey: string, selection?: GapSelection) => void;
  /** 已保存岗位固定在看板里；发现岗位保存后才进入看板。 */
  inBoard: boolean;
  reportHref: string | undefined;
  saving: boolean;
  onSaveToBoard: (() => void) | null;
  emptyHint: string;
}) {
  if (!role) {
    return (
      <div className={cn(SURFACE_CARD, "p-16 text-center")}>
        <p className="m-0 text-[13.5px] font-medium text-slate-700">{emptyHint}</p>
      </div>
    );
  }
  const monogram = monogramOf(role.company, role.title);
  const total = role.matches.length;
  const percent = total ? Math.round((role.hits / total) * 100) : 0;
  const jump = (target: DetailAnchor) => {
    onAnchor(target);
    const element = document.getElementById(`dp-sec-${target}`);
    element?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  return (
    <div className={cn(SURFACE_CARD, "overflow-hidden")}>
      <div className="space-y-3.5 border-b border-slate-900/[0.06] bg-white px-6 pt-5">
        <div className="flex items-start gap-3.5">
          <div className={cn("grid size-11 shrink-0 place-items-center rounded-xl text-[13px] font-bold shadow-sm", monogram.tone)} aria-hidden="true">
            {monogram.text}
          </div>
          <div className="min-w-0">
            <h2 className="m-0 text-[18px] leading-snug font-semibold tracking-tight text-slate-900 [overflow-wrap:anywhere]">{role.title}</h2>
            <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12.5px] text-slate-500 tabular-nums">
              <span className="font-medium text-slate-800">{role.company || "公司未填写"}</span>
              <span className="text-slate-300">·</span>
              <span>{formatCity(role.city)}</span>
              {role.experience ? (
                <>
                  <span className="text-slate-300">·</span>
                  <span>{role.experience}</span>
                </>
              ) : null}
              {role.education ? (
                <>
                  <span className="text-slate-300">·</span>
                  <span>{role.education}</span>
                </>
              ) : null}
              <span className="text-slate-300">·</span>
              <span className="font-semibold text-slate-900">{formatSalary(role.salary)}</span>
            </div>
            {/* 第三行：行业 · 规模 · 更新时间 + 来源外链。来源没给的字段不占位。 */}
            <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11.5px] text-slate-400 tabular-nums">
              {role.industry ? <span>{role.industry}</span> : null}
              {role.scale ? <span>{role.scale}</span> : null}
              {role.updatedLabel ? <span>{role.updatedLabel} 更新</span> : null}
              {role.meta.map((item) => (
                <span key={item.label}>{item.label} {item.value}</span>
              ))}
              <SourceLink href={role.sourceUrl} label={role.sourceName} />
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            {inBoard && role.roleId ? (
              <Link href={`/research/new?roleId=${encodeURIComponent(role.roleId)}`} className={`${BTN_PRIMARY} h-[34px] px-4 text-[12.5px] font-medium no-underline`}>
                开始准备此岗位
                <ArrowRight className="size-3.5" />
              </Link>
            ) : null}
            {inBoard && role.roleId ? (
              <span className="inline-flex h-[34px] items-center gap-1.5 px-3 text-[12.5px] font-medium text-[#0066ff]">
                <BookmarkCheck className="size-3.5" />
                已在看板
              </span>
            ) : onSaveToBoard ? (
              <button
                type="button"
                disabled={saving}
                onClick={onSaveToBoard}
                className={cn(BTN_PRIMARY, "h-[34px] cursor-pointer px-4 text-[12.5px] font-medium")}
              >
                <Bookmark className="size-3.5" />
                {saving ? "正在保存…" : "加入并开始准备"}
              </button>
            ) : null}
            {reportHref ? (
              <Link href={reportHref} className={`${BTN_GHOST} h-[34px] px-3 text-[12.5px] font-medium text-emerald-700 no-underline`}>
                <FileText className="size-3.5" />
                查看准备报告
              </Link>
            ) : null}
          </div>
          {role.comparison === "ready" && total ? (
            <div className="flex items-center gap-2 text-[11.5px] tabular-nums">
              <div className="h-1.5 w-16 overflow-hidden rounded-full bg-slate-100">
                <div className={cn("h-full rounded-full", role.gaps === 0 ? "bg-emerald-500" : "bg-[#0066ff]")} style={{ width: `${percent}%` }} />
              </div>
              <span className="font-medium text-slate-600">{role.hits} 命中</span>
              {role.gaps > 0 ? <span className="font-medium text-amber-700">· {role.gaps} 待补</span> : null}
            </div>
          ) : null}
        </div>

        <div className="flex items-center gap-5 pt-1">
          {(["jd", "match"] as const).map((key) => (
            <button
              key={key}
              type="button"
              onClick={() => jump(key)}
              className={cn(
                "cursor-pointer border-0 border-b-2 bg-transparent pb-2.5 text-[12.5px]",
                anchor === key
                  ? "border-[#0066ff] font-semibold text-[#0066ff]"
                  : "border-transparent font-medium text-slate-500 hover:text-slate-800",
              )}
            >
              {key === "jd" ? "岗位描述" : (
                <>
                  背景对照
                  {role.comparison === "ready" ? <span className="ml-0.5 text-[11px] text-slate-400 tabular-nums">{role.hits}/{total}</span> : null}
                </>
              )}
            </button>
          ))}
        </div>
      </div>

      <div className="space-y-5 px-6 py-5">
        <RoleDetailSections
          role={role}
          idPrefix="dp"
          filter={filter}
          onFilter={onFilter}
          practices={practices}
          onAddPractice={onAddPractice}
        />
      </div>
    </div>
  );
}
