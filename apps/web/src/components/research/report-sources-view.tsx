"use client";

import { useMemo, useState } from "react";
import { cn } from "../ui/lib/utils";
import { evidenceForClaim, locatorEntries, readableQuote } from "../../lib/report-view";
import type { ResearchReport } from "../../lib/research-api";

/* 相关资料 Tab：摘录与出处只在这里列一次。考点页只留来源入口，不重复贴正文。 */

const FOCUS_RING =
  "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";
const SURFACE =
  "rounded-[14px] bg-white shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.06)]";

type Entry = {
  key: string;
  file: string;
  line: string | null;
  link: { value: string; href: string } | null;
  quote: string;
};

function entriesOf(report: ResearchReport): Entry[] {
  const entries: Entry[] = [];
  for (const claim of report.body_json.claims) {
    for (const { citation, locator, sameAsClaim } of evidenceForClaim(report, claim.id)) {
      const file = locator.find((item) => item.label === "文件")?.value ?? citation.source_id;
      const line = locator.find((item) => item.label === "行")?.value ?? null;
      const link = locator.find((item) => item.label === "源码链接");
      entries.push({
        key: `${citation.chunk_id}-${citation.ordinal}`,
        file,
        line,
        link: link?.href ? { value: link.value, href: link.href } : null,
        quote: readableQuote(sameAsClaim ? claim.text : citation.quote),
      });
    }
  }
  return entries;
}

export default function ReportSourcesView({ report }: { report: ResearchReport }) {
  const entries = useMemo(() => entriesOf(report), [report]);
  const files = useMemo(() => [...new Set(entries.map((entry) => entry.file))], [entries]);
  const [file, setFile] = useState<string>("all");
  const visible = file === "all" ? entries : entries.filter((entry) => entry.file === file);

  if (!entries.length) {
    return (
      <div className={cn(SURFACE, "px-5 py-[52px] text-center")}>
        <p className="m-0 text-[13.5px] text-[#64748b]">这份报告没有绑定可核对的参考资料。</p>
        <p className="m-0 mt-1 text-[12.5px] text-[#94a3b8]">没有引用不代表你不会，只是这次没有资料覆盖岗位要求。</p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1.5">
          {["all", ...files].map((option) => (
            <button
              key={option}
              type="button"
              aria-pressed={file === option}
              className={cn(
                "cursor-pointer rounded-md border-0 px-2.5 py-1 text-[12.5px] whitespace-nowrap transition-colors",
                file === option ? "bg-[#0f172a] font-medium text-white" : "bg-transparent text-[#64748b] hover:bg-white hover:text-[#0f172a]",
                FOCUS_RING,
              )}
              onClick={() => setFile(option)}
            >
              {option === "all" ? "全部" : option}
            </button>
          ))}
        </div>
        <span className="text-[12px] tabular-nums text-[#94a3b8]">{files.length} 个来源 · {entries.length} 处引用</span>
      </div>

      <ul className="m-0 grid list-none grid-cols-1 gap-4 p-0 md:grid-cols-2">
        {visible.map((entry) => (
          <li key={entry.key} className={cn(SURFACE, "min-w-0 p-5")}>
            <div className="flex flex-wrap items-baseline justify-between gap-3">
              <span className="min-w-0 truncate text-[14px] font-semibold text-[#0f172a]" title={entry.file}>{entry.file}</span>
              {entry.line ? <span className="shrink-0 text-[11.5px] tabular-nums text-[#94a3b8]">{entry.line}</span> : null}
            </div>
            <p className="m-0 mt-2.5 border-l-2 border-slate-200 pl-3 text-[13px] leading-[1.65] text-[#475569] [overflow-wrap:anywhere]">
              {entry.quote}
            </p>
            {entry.link ? (
              <a
                className={cn("mt-2.5 inline-flex rounded-[6px] px-1 py-1 text-[12px] font-medium text-[#0066ff] no-underline transition-colors hover:bg-[#eff6ff] hover:underline", FOCUS_RING)}
                href={entry.link.href}
                target="_blank"
                rel="noopener noreferrer"
              >
                {entry.link.value} ↗
              </a>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
