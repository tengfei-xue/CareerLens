"use client";

import Link from "next/link";
import { learningResourcesHref } from "../../lib/learning-resources-path";
import { cn } from "../ui/lib/utils";
import { FOCUS_RING } from "./sources-surface";
import { useSourcesWorkspace } from "./sources-context";

const TAB = cn(
  "relative -mb-px inline-flex shrink-0 items-center gap-1.5 border-b-2 px-0.5 pt-2.5 pb-[11px] text-[13.5px] font-medium whitespace-nowrap no-underline transition-colors",
  FOCUS_RING,
);

export default function SourcesTabs({ active, draftId, discoverCount, savedCount }: {
  active: "discover" | "saved";
  draftId: string;
  discoverCount: number | null;
  savedCount: number | null;
}) {
  const { roleId } = useSourcesWorkspace();
  const discoverHref = learningResourcesHref("/sources", roleId, draftId);
  const savedHref = learningResourcesHref("/sources/saved", roleId, draftId);
  const tab = (key: "discover" | "saved", label: string, href: string, count: number | null) => {
    const current = active === key;
    const content = (
      <>
        <span>{label}</span>
        {count === null ? null : (
          <span className={cn("text-[12px] tabular-nums", current ? "text-[#0066ff]" : "text-[#64748b]")}>{count}</span>
        )}
      </>
    );
    return current
      ? <span className={cn(TAB, "border-[#0066ff] font-semibold text-[#0f172a]")} aria-current="page">{content}</span>
      : <Link className={cn(TAB, "border-transparent text-[#64748b] hover:text-[#0f172a]")} href={href}>{content}</Link>;
  };
  return (
    <nav className="flex items-center gap-[26px] border-b border-slate-900/[0.08]" aria-label="资料">
      {tab("discover", "发现资料", discoverHref, discoverCount)}
      {tab("saved", "我的收藏", savedHref, savedCount)}
    </nav>
  );
}
