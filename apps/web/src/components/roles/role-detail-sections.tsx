"use client";

import type { GapSelection } from "../../lib/preparation-schedule-api";

import { useState } from "react";
import Link from "next/link";
import { AlertCircle, ArrowUpRight, Check, Plus } from "lucide-react";
import { cn } from "../ui/lib/utils";
import type { RoleDetailView } from "../../lib/role-view";

export type MatchFilter = "all" | "hit" | "gap";
export type PracticeState = { status: "idle" | "adding" | "added" | "failed"; message: string | null };

/* ① 公司与岗位描述 → ② 与「我的背景」对照。两段都只渲染真实数据：
   来源没有分出职责与要求时，整段原文按自然段展示，不硬拆成两栏。 */
export default function RoleDetailSections({
  role,
  idPrefix,
  filter,
  onFilter,
  practices,
  onAddPractice,
}: {
  role: RoleDetailView;
  idPrefix: string;
  filter: MatchFilter;
  onFilter: (filter: MatchFilter) => void;
  practices: Record<string, PracticeState>;
  onAddPractice: (rowKey: string, selection?: GapSelection) => void;
}) {
  /* 已命中统一排在前面、待补充统一排在后面，组内保留原顺序；
     避免琥珀色的「待补充」夹在绿勾中间让人误读。 */
  const ordered = [...role.matches].sort((a, b) => Number(b.hit) - Number(a.hit));
  const shown = filter === "all" ? ordered : ordered.filter((row) => (filter === "hit" ? row.hit : !row.hit));
  return (
    <>
      <div id={`${idPrefix}-sec-jd`} className="scroll-mt-4 space-y-4">
        <div className="space-y-2">
          <h3 className="m-0 text-[13.5px] font-semibold text-slate-900">公司与岗位描述</h3>
          {role.intro ? <p className="m-0 line-clamp-2 text-[13px] leading-relaxed text-slate-600" title={role.intro}>{role.intro}</p> : null}
          {role.tags.length ? (
            <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
              {role.tags.map((tag) => (
                <span key={tag} className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600 ring-1 ring-slate-900/[0.04]">
                  {tag}
                </span>
              ))}
            </div>
          ) : null}
        </div>

        {role.hasSplit ? (
          <div className="grid grid-cols-1 gap-5 text-[12.5px] leading-relaxed text-slate-600 md:grid-cols-2">
            <div className="space-y-1.5">
              <div className="font-semibold text-slate-900">核心职责</div>
              <ul className="m-0 list-disc space-y-1.5 pl-4 marker:text-slate-300">
                {role.duties.map((line, index) => <li key={index} className="[overflow-wrap:anywhere]">{line}</li>)}
              </ul>
            </div>
            <div className="space-y-1.5">
              <div className="font-semibold text-slate-900">任职要求</div>
              <ul className="m-0 list-disc space-y-1.5 pl-4 marker:text-slate-300">
                {role.requirements.map((line, index) => <li key={index} className="[overflow-wrap:anywhere]">{line}</li>)}
              </ul>
            </div>
          </div>
        ) : (
          <div className="space-y-2 text-[12.5px] leading-relaxed text-slate-600">
            <p className="m-0 text-[11.5px] text-slate-400">来源未区分职责与要求，以下为岗位原文。</p>
            {role.paragraphs.map((line, index) => <p key={index} className="m-0 [overflow-wrap:anywhere]">{line}</p>)}
          </div>
        )}
      </div>

      <div id={`${idPrefix}-sec-match`} className="scroll-mt-4 space-y-3 border-t border-slate-900/[0.07] pt-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <h3 className="m-0 text-[13.5px] font-semibold text-slate-900">与「我的背景」对照</h3>
            {role.comparison === "ready" ? (
              <span className="text-[11.5px] text-slate-400 tabular-nums">{role.hits} 命中 · {role.gaps} 待补</span>
            ) : null}
          </div>
          {role.comparison === "ready" && role.matches.length ? (
            <div className="inline-flex rounded-lg bg-slate-100 p-0.5 text-[11.5px] ring-1 ring-slate-900/[0.05]" role="group" aria-label="筛选对照结果">
              {(["all", "hit", "gap"] as const).map((value) => (
                <button
                  key={value}
                  type="button"
                  aria-pressed={filter === value}
                  onClick={() => onFilter(value)}
                  className={cn(
                    "cursor-pointer rounded-[5px] border-0 bg-transparent px-2 py-0.5 font-medium",
                    filter === value
                      ? value === "hit" ? "bg-white text-emerald-700 shadow-sm" : value === "gap" ? "bg-white text-amber-700 shadow-sm" : "bg-white text-slate-900 shadow-sm"
                      : "text-slate-500",
                  )}
                >
                  {value === "all" ? "全部" : value === "hit" ? "已命中" : "待补充"}
                </button>
              ))}
            </div>
          ) : null}
        </div>

        {role.comparison === "loading" ? (
          <p className="m-0 py-3 text-[12.5px] text-slate-500" role="status">正在对照你的个人背景…</p>
        ) : null}
        {role.comparison === "failed" ? (
          <p className="m-0 rounded-xl bg-amber-50/70 px-3.5 py-3 text-[12.5px] leading-relaxed text-amber-800 ring-1 ring-amber-500/15" role="alert">
            {role.comparisonError ?? "暂时无法读取这个岗位的对照结果。"}
          </p>
        ) : null}
        {role.comparison === "unavailable" ? (
          <p className="m-0 rounded-xl bg-[#f8fafc] px-3.5 py-3 text-[12.5px] leading-relaxed text-slate-500 ring-1 ring-slate-900/[0.06]">
            先保存这个岗位并完善个人背景，系统才能逐条对照岗位要求。
            <Link className="ml-1 font-medium text-[#0066ff] no-underline hover:underline" href="/profile">前往个人背景</Link>
          </p>
        ) : null}
        {role.comparison === "ready" && !role.matches.length ? (
          <p className="m-0 rounded-xl bg-[#f8fafc] px-3.5 py-3 text-[12.5px] leading-relaxed text-slate-500 ring-1 ring-slate-900/[0.06]">
            岗位原文里没有可对照的要求。编辑岗位补充清晰的职责与要求后即可重新对照。
          </p>
        ) : null}
        {role.comparison === "ready" && role.matches.length && !shown.length ? (
          <p className="m-0 py-3 text-[12.5px] text-slate-500" role="status">
            {filter === "hit" ? "这个岗位没有已命中的要求。" : "这个岗位没有待补充的要求。"}
          </p>
        ) : null}

        {shown.length ? (
          <div className="divide-y divide-slate-900/[0.06] overflow-hidden rounded-xl ring-1 ring-slate-900/[0.07]">
            {shown.map((row) => {
              const practice = practices[row.key] ?? { status: "idle", message: null };
              const [firstSource, secondSource, ...restSources] = row.sources;
              return (
                <div className="flex items-start gap-3 bg-white px-3.5 py-3" key={row.key}>
                  <span
                    aria-hidden="true"
                    className={cn(
                      "mt-0.5 grid size-5 shrink-0 place-items-center rounded-full",
                      row.hit ? "bg-emerald-50 text-emerald-600" : "bg-amber-50 text-amber-600",
                    )}
                  >
                    {row.hit ? <Check className="size-3.5" /> : <AlertCircle className="size-3.5" />}
                  </span>
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex items-start justify-between gap-2">
                      <div className="text-[12.5px] font-medium text-slate-900 [overflow-wrap:anywhere]">{row.text}</div>
                      {/* 待补充项右侧只放动作：没有「依据来源：待补充」这种占位。 */}
                      {!row.hit && role.roleId ? (
                        practice.status === "added" ? (
                          <span className="inline-flex shrink-0 items-center gap-1 rounded-md bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
                            <Check className="size-3" />
                            已加入练习
                          </span>
                        ) : (
                          <button
                            type="button"
                            disabled={practice.status === "adding"}
                            onClick={() => onAddPractice(row.key, row.selection)}
                            className="inline-flex shrink-0 cursor-pointer items-center gap-0.5 rounded-md bg-blue-50 px-2 py-0.5 text-[11px] font-medium text-[#0066ff] transition-colors hover:bg-blue-100 disabled:cursor-not-allowed"
                          >
                            <Plus className="size-3" />
                            {practice.status === "adding" ? "正在加入…" : "加入练习"}
                          </button>
                        )
                      ) : null}
                    </div>
                    {/* 第二行只在后端给了背景原文片段时出现；没有就不渲染，不拿判断句充数。 */}
                    {row.evidence ? (
                      <div className="text-[12px] leading-relaxed text-slate-600 [overflow-wrap:anywhere]">{row.evidence}</div>
                    ) : null}
                    {/* 依据来源压成紧凑胶囊：最多两个，其余折叠成 +N。 */}
                    {firstSource ? (
                      <div className="flex flex-wrap items-center gap-1">
                        {[firstSource, secondSource].filter((value): value is string => Boolean(value)).map((source) => (
                          <span
                            key={source}
                            title={source}
                            className="max-w-[160px] truncate rounded bg-emerald-50/80 px-1.5 py-0.5 text-[11px] font-medium text-emerald-700"
                          >
                            {source}
                          </span>
                        ))}
                        {restSources.length ? (
                          <span
                            title={restSources.join("、")}
                            className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-medium text-slate-500 tabular-nums"
                          >
                            +{restSources.length}
                          </span>
                        ) : null}
                      </div>
                    ) : null}
                    {practice.status === "failed" && practice.message ? (
                      <p className="m-0 text-[11px] text-red-600" role="alert">{practice.message}</p>
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
        ) : null}
      </div>
    </>
  );
}

export function SourceLink({ href, label }: { href: string | null; label: string }) {
  if (!href) return null;
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex items-center gap-0.5 text-[#0066ff] no-underline hover:underline"
    >
      {label}
      <ArrowUpRight className="size-3" />
    </a>
  );
}
