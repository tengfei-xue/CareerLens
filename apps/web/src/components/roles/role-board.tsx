"use client";

import type { GapSelection } from "../../lib/preparation-schedule-api";

import { useState } from "react";
import Link from "next/link";
import { Scale } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_GHOST, SURFACE_CARD } from "../ui/saas-surface";
import { MAX_COMPARE_ROLES } from "../../lib/compare-limits";
import { scorePillClass } from "../../lib/role-match";
import { BOARD_COLUMNS, type BoardColumn } from "../../lib/role-board-store";
import { formatCity, formatSalary, monogramOf, type RoleDetailView } from "../../lib/role-view";
import type { PracticeState } from "./role-detail-sections";

const COLUMNS: Array<{ key: BoardColumn; dot: string; hint: string }> = [
  { key: "关注中", dot: "bg-slate-400", hint: "待评估" },
  { key: "准备中", dot: "bg-[#0066ff]", hint: "正在准备" },
  { key: "已投递", dot: "bg-emerald-500", hint: "跟进面试" },
];

export type BoardCard = {
  role: RoleDetailView;
  column: BoardColumn;
  reportHref: string | undefined;
};

function cardAction(card: BoardCard, column: BoardColumn) {
  if (column === "关注中") {
    return card.role.roleId ? (
      <Link href={`/research/new?roleId=${encodeURIComponent(card.role.roleId)}`} className="text-[11.5px] font-medium text-[#0066ff] no-underline hover:underline">
        开始准备
      </Link>
    ) : null;
  }
  if (column === "准备中") {
    return (
      <Link href={card.role.roleId ? "/preparation?roleId=" + encodeURIComponent(card.role.roleId) : "/preparation"} className="text-[11.5px] font-medium text-[#0066ff] no-underline hover:underline">
        继续准备
      </Link>
    );
  }
  return card.reportHref ? (
    <Link href={card.reportHref} className="text-[11.5px] font-medium text-emerald-700 no-underline hover:underline">
      查看报告
    </Link>
  ) : null;
}

/* 列内统一排序：匹配度降序，同分按命中数降序。分数来自同一套对照结果，不靠接口顺序。 */
function byMatch(a: BoardCard, b: BoardCard): number {
  return (b.role.score ?? -1) - (a.role.score ?? -1) || b.role.hits - a.role.hits;
}

export default function RoleBoard({
  cards,
  disabled,
  onOpen,
  onColumn,
  onAdd,
  gaps,
  practices,
  onAddPractice,
  compareHref,
}: {
  cards: BoardCard[];
  disabled: boolean;
  onOpen: (key: string) => void;
  onColumn: (key: string, column: BoardColumn) => void;
  onAdd: () => void;
  gaps: Array<{ key: string; selection?: GapSelection; text: string; roleTitle: string; company: string | null; evidence: string }>;
  practices: Record<string, PracticeState>;
  onAddPractice: (rowKey: string, selection?: GapSelection) => void;
  compareHref: string | null;
}) {
  /* 待补重点默认只显示 3 条，其余的交给「展开全部」切换。 */
  const [gapsExpanded, setGapsExpanded] = useState(false);
  const visibleGaps = gapsExpanded ? gaps : gaps.slice(0, 3);
  const comparing = cards.some((card) => card.role.comparison === "loading");
  const incomplete = cards.some((card) => card.role.comparison !== "ready");
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 items-stretch gap-4 md:grid-cols-3">
        {COLUMNS.map((column) => {
          const items = cards.filter((card) => card.column === column.key);
          return (
            <div key={column.key} className={cn(SURFACE_CARD, "flex flex-col bg-[#fbfcfd] p-3.5")}>
              <div className="flex items-center justify-between px-1 pb-3">
                <div className="flex items-center gap-2">
                  <span aria-hidden="true" className={cn("size-2 rounded-full", column.dot)} />
                  <span className="text-[13px] font-semibold text-slate-900">{column.key}</span>
                  <span className="rounded bg-slate-200/70 px-1.5 text-[11px] font-medium text-slate-600 tabular-nums">{items.length}</span>
                </div>
                <span className="text-[11px] text-slate-400">{column.hint}</span>
              </div>

              {/* 卡片区固定高度、内部独立滚动：列头与底部「+ 添加岗位」始终三列对齐。 */}
              <div className="h-[520px] space-y-2.5 overflow-y-auto pr-0.5">
                {items.length ? [...items].sort(byMatch).map((card) => {
                  const { role } = card;
                  const monogram = monogramOf(role.company, role.title);
                  return (
                    <div
                      key={role.key}
                      role="button"
                      tabIndex={0}
                      onClick={() => onOpen(role.key)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter" || event.key === " ") {
                          event.preventDefault();
                          onOpen(role.key);
                        }
                      }}
                      className="cursor-pointer space-y-3 rounded-xl bg-white p-4 ring-1 ring-slate-900/[0.07] transition-all outline-none hover:shadow-[0_4px_12px_rgba(15,23,42,0.05)] hover:ring-slate-900/[0.15] focus-visible:ring-2 focus-visible:ring-[#0066ff]"
                    >
                      <div className="flex items-start justify-between gap-2.5">
                        <div className="flex min-w-0 items-start gap-2.5">
                          <div className={cn("mt-0.5 grid size-8 shrink-0 place-items-center rounded-lg text-[10.5px] font-bold", monogram.tone)} aria-hidden="true">
                            {monogram.text}
                          </div>
                          <div className="min-w-0">
                            <div className="truncate text-[13.5px] leading-snug font-semibold text-slate-900">{role.title}</div>
                            <div className="mt-0.5 truncate text-[11.5px] text-slate-500 tabular-nums">
                              {role.company || "公司未填写"} · {formatCity(role.city)} · <span className="font-medium text-slate-700">{formatSalary(role.salary)}</span>
                            </div>
                          </div>
                        </div>
                        {role.score !== null ? (
                          <span className={cn("shrink-0 rounded-full px-1.5 py-0.5 text-[10.5px] font-semibold ring-1 tabular-nums", scorePillClass(role.score))}>
                            {role.score}%
                          </span>
                        ) : null}
                      </div>

                      <div className="flex items-center gap-2 text-[11px] tabular-nums">
                        {role.comparison === "ready" ? (
                          <>
                            <span className="font-medium text-emerald-700">命中 {role.hits}</span>
                            <span className="text-slate-300">·</span>
                            {role.gaps > 0
                              ? <span className="font-medium text-amber-700">待补 {role.gaps} 项</span>
                              : <span className="font-medium text-emerald-700">要求全命中</span>}
                          </>
                        ) : (
                          <span className="text-slate-400">
                            {role.comparison === "loading" ? "正在对照背景…" : "暂无对照结果"}
                          </span>
                        )}
                        {card.reportHref ? <span className="ml-auto rounded bg-emerald-50 px-1.5 py-0.5 font-medium text-emerald-700">已有报告</span> : null}
                      </div>

                      <div
                        className="flex items-center justify-between gap-2 border-t border-slate-900/[0.06] pt-2.5"
                        onClick={(event) => event.stopPropagation()}
                        onKeyDown={(event) => event.stopPropagation()}
                      >
                        <label className="sr-only" htmlFor={`board-status-${role.key}`}>看板状态</label>
                        <select
                          id={`board-status-${role.key}`}
                          disabled={disabled}
                          value={card.column}
                          onChange={(event) => onColumn(role.key, event.target.value as BoardColumn)}
                          className="h-7 cursor-pointer rounded-md bg-slate-50 pr-5 pl-2 text-[11px] font-medium text-slate-700 ring-1 ring-slate-900/[0.08] outline-none focus-visible:ring-2 focus-visible:ring-[#0066ff]"
                        >
                          {BOARD_COLUMNS.map((value) => <option key={value} value={value}>{value}</option>)}
                        </select>
                        <div className="flex items-center gap-2.5">
                          {cardAction(card, column.key)}
                          <button
                            type="button"
                            onClick={() => onOpen(role.key)}
                            className="cursor-pointer border-0 bg-transparent p-0 text-[11.5px] font-medium text-slate-500 hover:text-[#0066ff]"
                          >
                            {card.column === "已投递" ? "面试复盘" : "详情"}
                          </button>
                        </div>
                      </div>
                    </div>
                  );
                }) : (
                  <div className="rounded-xl border border-dashed border-slate-300/80 p-6 text-center text-[12px] text-slate-400">
                    暂无岗位
                  </div>
                )}
              </div>

              <button
                type="button"
                onClick={onAdd}
                className="mt-3 inline-flex h-9 w-full cursor-pointer items-center justify-center gap-1 rounded-lg border border-dashed border-slate-300/90 text-[12px] font-medium text-slate-500 transition-colors hover:border-[#0066ff]/50 hover:bg-blue-50/40 hover:text-[#0066ff]"
              >
                + 添加岗位
              </button>
            </div>
          );
        })}
      </div>

      {cards.length ? (
        <div className={cn(SURFACE_CARD, "space-y-3.5 p-5")}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="space-y-0.5">
              <div className="flex items-center gap-2">
                <h2 className="m-0 text-[14px] font-semibold text-slate-900">跨岗位待补重点</h2>
                <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[11px] font-medium text-amber-700 tabular-nums">{gaps.length} 项</span>
              </div>
              <p className="m-0 text-[12px] text-slate-500">
                按看板 {cards.length} 个岗位未命中的要求去重统计，已剔除纯软素质套话。
              </p>
            </div>
            {compareHref ? (
              <Link href={compareHref} className={`${BTN_GHOST} h-8 px-3 text-[12px] font-medium no-underline`}>
                <Scale className="size-3.5 text-slate-500" />
                横向对比 {Math.min(cards.length, MAX_COMPARE_ROLES)} 个岗位
              </Link>
            ) : null}
          </div>

          {gaps.length ? (
            <>
            <div className="grid grid-cols-1 gap-2.5 md:grid-cols-3">
              {visibleGaps.map((gap) => {
                const practice = practices[gap.key] ?? { status: "idle", message: null };
                const added = practice.status === "added";
                return (
                  <div
                    key={gap.key}
                    className={cn(
                      "flex flex-col gap-2 rounded-xl p-3.5 ring-1 transition-colors",
                      added ? "bg-emerald-50/40 ring-emerald-600/15" : "bg-[#f8fafc] ring-slate-900/[0.06]",
                    )}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span className={cn("line-clamp-1 text-[12.5px] leading-snug font-semibold", added ? "text-slate-500 line-through" : "text-slate-900")} title={gap.text}>{gap.text}</span>
                      {added ? (
                        <span className="shrink-0 rounded bg-emerald-50 px-1.5 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-emerald-600/15">✓ 已加入</span>
                      ) : (
                        <button
                          type="button"
                          disabled={practice.status === "adding"}
                          onClick={() => onAddPractice(gap.key, gap.selection)}
                          className="shrink-0 cursor-pointer rounded bg-blue-50 px-1.5 py-0.5 text-[11px] font-medium text-[#0066ff] transition-colors hover:bg-blue-100 disabled:cursor-not-allowed"
                        >
                          {practice.status === "adding" ? "正在加入…" : "+ 练习"}
                        </button>
                      )}
                    </div>
                    {gap.evidence ? <div className="line-clamp-2 text-[11.5px] leading-relaxed text-slate-500">{gap.evidence}</div> : null}
                    {practice.status === "failed" && practice.message ? (
                      <p className="m-0 text-[11px] text-red-600" role="alert">{practice.message}</p>
                    ) : null}
                    <div className="mt-auto truncate text-[11px] text-slate-400">来自：{gap.company || "公司未填写"} · {gap.roleTitle}</div>
                  </div>
                );
              })}
            </div>
            {gaps.length > 3 ? (
              <button
                type="button"
                aria-expanded={gapsExpanded}
                onClick={() => setGapsExpanded((value) => !value)}
                className="cursor-pointer border-0 bg-transparent p-0 text-[12px] font-medium text-[#0066ff] hover:underline"
              >
                {gapsExpanded ? "收起" : `展开全部 (${gaps.length})`}
              </button>
            ) : null}
            </>
          ) : (
            <p className="m-0 rounded-xl bg-[#f8fafc] px-3.5 py-3 text-[12.5px] text-slate-500 ring-1 ring-slate-900/[0.06]">
              {comparing ? "正在对照岗位要求…" : incomplete ? "部分岗位缺少可用的背景对照。" : "当前岗位没有待补充的可练习要求。"}
            </p>
          )}
        </div>
      ) : null}
    </div>
  );
}
