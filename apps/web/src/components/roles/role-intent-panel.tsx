"use client";

import { useState } from "react";
import Link from "next/link";
import { Check } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_PRIMARY } from "../ui/saas-surface";
import type { JobIntentSuggestion } from "../../lib/roles-api";

const SECTION_LABELS: Record<string, string> = {
  basics: "基本信息",
  work: "工作经历",
  projects: "项目经历",
  learning: "教育经历",
};

/* 求职方向待确认：沿用真实的方向建议接口，确认后才发起岗位查找。 */
export default function RoleIntentPanel({
  intent,
  onConfirm,
}: {
  intent: JobIntentSuggestion;
  onConfirm: (target: string) => Promise<{ ok: true } | { ok: false; message: string }>;
}) {
  const [selected, setSelected] = useState<string[]>(intent.candidates.slice(0, 1).map((candidate) => candidate.target));
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);

  return (
    <section className="rounded-[14px] bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.06)]">
      <h2 className="m-0 text-[14px] font-semibold text-slate-900">确认求职方向</h2>
      <p className="m-0 mt-1 text-[12.5px] leading-relaxed text-slate-500">
        系统会先按最匹配的方向在后台查找；确认或调整方向后会立即更新结果。
      </p>
      <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="选择求职方向">
        {intent.candidates.map((candidate) => {
          const checked = selected.includes(candidate.target);
          return (
            <button
              key={candidate.target}
              type="button"
              aria-pressed={checked}
              disabled={busy}
              onClick={() => {
                setMessage(null);
                setSelected((current) => checked ? current.filter((item) => item !== candidate.target) : [...current, candidate.target]);
              }}
              className={cn(
                "inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12.5px] font-medium transition-colors",
                checked
                  ? "border-[#0066ff]/45 bg-[#f0f6ff] text-[#0052cc]"
                  : "border-slate-900/[0.11] bg-white text-slate-700 hover:bg-[#f8fafc]",
              )}
            >
              {checked ? <Check className="size-3.5" /> : null}
              {candidate.target}
            </button>
          );
        })}
      </div>
      <ul className="m-0 mt-3 list-none space-y-1.5 p-0 text-[12px] leading-relaxed text-slate-500">
        {intent.candidates.flatMap((candidate) => candidate.evidence.map((evidence, index) => (
          <li key={`${candidate.target}-${index}`}>
            <span className="text-slate-400">{SECTION_LABELS[evidence.section] ?? evidence.section} · </span>
            {evidence.title}
            {evidence.matched_terms.length ? <span className="text-slate-400">（{evidence.matched_terms.join("、")}）</span> : null}
          </li>
        )))}
      </ul>
      <div className="mt-3.5 flex flex-wrap items-center gap-3">
        <button
          type="button"
          disabled={busy || !selected.length}
          onClick={() => void (async () => {
            setBusy(true);
            setMessage(null);
            const result = await onConfirm(selected.join("、"));
            setMessage(result.ok
              ? { tone: "ok", text: "求职方向已确认，岗位结果会自动更新。" }
              : { tone: "error", text: result.message });
            setBusy(false);
          })()}
          className={cn(BTN_PRIMARY, "h-8 cursor-pointer px-3.5 text-[12.5px] font-medium")}
        >
          {busy ? "正在确认…" : "确认方向并更新岗位"}
        </button>
        <Link className="text-[12.5px] font-medium text-[#0066ff] no-underline hover:underline" href="/profile">去个人背景调整</Link>
        {message ? (
          <span className={cn("text-[12px]", message.tone === "error" ? "text-red-600" : "text-slate-500")} role={message.tone === "error" ? "alert" : "status"}>
            {message.text}
          </span>
        ) : null}
      </div>
    </section>
  );
}
