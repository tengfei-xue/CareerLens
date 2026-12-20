"use client";

import { useEffect } from "react";
import Link from "next/link";
import { AlertCircle, Check, CheckCircle2, CircleDot, Link2, MinusCircle, Plus, X } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_GHOST, BTN_PRIMARY } from "../ui/saas-surface";
import {
  dimensionLabel,
  type CellLevel,
  type DiagnosticGap,
  type RoleDiagnostic,
} from "../../lib/diagnostics-aggregate";

const LEVEL_META: Record<CellLevel, { label: string; className: string; icon: typeof CheckCircle2 }> = {
  strong: { label: "强命中", className: "bg-emerald-50 text-emerald-700 ring-emerald-600/20", icon: CheckCircle2 },
  partial: { label: "基本匹配", className: "bg-blue-50 text-[#0066ff] ring-blue-600/15", icon: CircleDot },
  gap: { label: "待补充", className: "bg-amber-50 text-amber-700 ring-amber-600/20", icon: AlertCircle },
  na: { label: "未要求", className: "bg-slate-100 text-slate-500 ring-slate-900/[0.06]", icon: MinusCircle },
};

export type CellSelection = { roleId: string; dimension: RoleDiagnostic["cells"][keyof RoleDiagnostic["cells"]]["dimension"] };

/* 右侧滑出证据抽屉：flex-col h-full，Header / Body / Footer 三段互不挤压，
   中间内容自己滚动，标题与切换条永远不被内容顶走。 */
/* 依据来源的跳转目标：优先跳到那一条经历；系统生成的「职业概况」没有对应条目，跳到基本信息卡。 */
function sourceHref(id: string | undefined): string {
  if (!id || id === "basics.summary") return "/profile#profile-basics-heading";
  return `/profile#profile-entry-${encodeURIComponent(id)}`;
}

export default function DiagnosticEvidenceDrawer({
  selection,
  roles,
  gaps,
  addedGapKeys,
  busyGapKey,
  onAddGap,
  onClose,
}: {
  selection: CellSelection | null;
  roles: readonly RoleDiagnostic[];
  gaps: readonly DiagnosticGap[];
  addedGapKeys: ReadonlySet<string>;
  busyGapKey: string | null;
  onAddGap: (gap: DiagnosticGap) => void;
  onClose: () => void;
}) {
  useEffect(() => {
    if (!selection) return;
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [selection, onClose]);

  if (!selection) return null;
  const role = roles.find((item) => item.roleId === selection.roleId);
  if (!role) return null;
  const cell = role.cells[selection.dimension];
  const meta = LEVEL_META[cell.level];
  const Icon = meta.icon;
  /* 这个维度下还没对上的要求，映射到跨岗位短板榜里唯一的一条。 */
  const cellGaps = cell.rows.filter((row) => !row.hit);
  const linkedGaps = cellGaps
    .map((row) => gaps.find((gap) => gap.rowKeys.includes(row.key)) ?? null)
    .filter((gap): gap is DiagnosticGap => gap !== null);
  const uniqueGaps = [...new Map(linkedGaps.map((gap) => [gap.key, gap])).values()];
  const pendingGap = uniqueGaps.find((gap) => !addedGapKeys.has(gap.key)) ?? null;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-900/25 backdrop-blur-[1px]"
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={`${role.title} · ${dimensionLabel(cell.dimension)} 证据详情`}
        className="flex h-full w-full max-w-[460px] flex-col overflow-hidden border-l border-slate-900/[0.08] bg-white shadow-[-12px_0_40px_rgba(15,23,42,0.12)]"
      >
        <div className="flex shrink-0 items-start justify-between gap-3 border-b border-slate-900/[0.07] px-5 py-4">
          <div className="min-w-0">
            <div className="text-[11px] font-medium tracking-wide text-[#0066ff]">{role.company || "公司未填写"} · {role.title}</div>
            <h3 className="m-0 mt-0.5 truncate text-[16px] leading-snug font-semibold text-slate-900">{dimensionLabel(cell.dimension)}</h3>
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

        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-5">
          <div className="flex items-center justify-between gap-2 border-b border-slate-900/[0.06] pb-3">
            <span className={cn("inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[12px] font-semibold ring-1", meta.className)}>
              <Icon className="size-3.5" />
              {meta.label}
            </span>
            <span className="text-[12px] text-slate-500 tabular-nums">
              岗位匹配度 <strong className="text-slate-900">{role.score === null ? "—" : `${role.score}%`}</strong>
            </span>
          </div>

          {cell.level === "na" ? (
            <p className="m-0 flex items-center gap-2 rounded-lg bg-slate-50/80 px-3 py-2 text-[12.5px] leading-snug text-slate-500 ring-1 ring-slate-900/[0.05]">
              <MinusCircle className="size-3.5 shrink-0 text-slate-400" aria-hidden="true" />
              这个岗位的原文里没有提到这一维度的要求。
            </p>
          ) : (
            <div className="space-y-3">
              {cell.rows.map((row) => (
                <div key={row.key} className="space-y-1.5">
                  <div className="flex items-start gap-2">
                    <span
                      aria-hidden="true"
                      className={cn(
                        "mt-0.5 grid size-5 shrink-0 place-items-center rounded-full",
                        row.hit ? "bg-emerald-50 text-emerald-600" : "bg-amber-50 text-amber-600",
                      )}
                    >
                      {row.hit ? <Check className="size-3.5" /> : <AlertCircle className="size-3.5" />}
                    </span>
                    <div className="min-w-0 flex-1 text-[13px] leading-relaxed font-medium text-slate-900 [overflow-wrap:anywhere]">
                      {row.text}
                    </div>
                  </div>
                  {/* 有原文片段才给「背景对应证据」标题；后端没给片段时只留一行来源链接，
                      不留一个空标题。 */}
                  {row.evidence || row.sources.length ? (
                    <div className="pl-7">
                      {row.evidence ? (
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[11.5px] font-semibold tracking-wide text-slate-400">
                            {row.hit ? "背景对应证据" : "当前差距"}
                          </span>
                          {row.sources[0] ? (
                            <Link
                              href={sourceHref(row.sourceIds[0])}
                              title={`来源：${row.sources.join("、")}`}
                              className="inline-flex max-w-[230px] items-center gap-1 text-[11.5px] font-medium text-[#0066ff] no-underline hover:underline"
                            >
                              <Link2 className="size-3 shrink-0" />
                              <span className="truncate">{row.sources[0]}</span>
                            </Link>
                          ) : null}
                        </div>
                      ) : row.sources[0] ? (
                        <Link
                          href={sourceHref(row.sourceIds[0])}
                          title={`来源：${row.sources.join("、")}`}
                          className="inline-flex max-w-[260px] items-center gap-1 text-[11.5px] font-medium text-[#0066ff] no-underline hover:underline"
                        >
                          <Link2 className="size-3 shrink-0" />
                          <span className="truncate">来源：{row.sources[0]}</span>
                        </Link>
                      ) : null}
                      {row.evidence ? (
                        <div className="mt-1.5 rounded-xl bg-white p-3.5 text-[13px] leading-relaxed text-slate-700 ring-1 ring-slate-900/[0.07] [overflow-wrap:anywhere]">
                          {row.evidence}
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              ))}
            </div>
          )}

          {uniqueGaps.length ? (
            <div className="space-y-1.5">
              <div className="text-[11.5px] font-semibold tracking-wide text-slate-400">
                待补要求（影响 {Math.max(...uniqueGaps.map((gap) => gap.roleIds.length))} 个岗位）
              </div>
              <div className="space-y-2 rounded-xl bg-blue-50/50 p-3.5 ring-1 ring-blue-600/15">
                {uniqueGaps.map((gap) => (
                  <div key={gap.key} className="text-[12.5px] leading-relaxed text-slate-700 [overflow-wrap:anywhere]">
                    {gap.text}
                    <span className="ml-1.5 text-[11.5px] text-slate-500 tabular-nums">· {gap.roleIds.length} 个岗位</span>
                  </div>
                ))}
              </div>
            </div>
          ) : null}
        </div>

        <div className="flex shrink-0 items-center justify-between gap-3 border-t border-slate-900/[0.07] bg-slate-50/70 px-5 py-3.5">
          <Link href={`/roles?view=saved`} className={cn(BTN_GHOST, "h-9 px-3.5 text-[12.5px] font-medium text-slate-700 no-underline")}>
            查看岗位原文
          </Link>
          {pendingGap ? (
            <button
              type="button"
              disabled={busyGapKey === pendingGap.key}
              onClick={() => onAddGap(pendingGap)}
              className={cn(BTN_PRIMARY, "h-9 cursor-pointer px-4 text-[12.5px] font-medium")}
            >
              <Plus className="size-3.5" />
              {busyGapKey === pendingGap.key ? "正在加入…" : "加入每日安排"}
            </button>
          ) : uniqueGaps.length ? (
            <span className="inline-flex h-9 items-center gap-1.5 px-4 text-[12.5px] font-medium text-emerald-700">
              <Check className="size-3.5" />
              已加入每日安排
            </span>
          ) : (
            <button type="button" onClick={onClose} className={cn(BTN_PRIMARY, "h-9 cursor-pointer px-4 text-[12.5px] font-medium")}>
              知道了
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
