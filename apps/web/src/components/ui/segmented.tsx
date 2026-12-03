import type { ReactNode } from "react";
import { cn } from "./lib/utils";

/* One segmented control for the whole product: scopes, filters, view switches.
   Container is a recessed track; the selected item is a raised paper chip so the
   current scope is readable at a glance without an underline or a coloured bar. */
export const segmentedGroupClass =
  "inline-flex items-center gap-[2px] rounded-[8px] bg-surface-muted p-[3px]";

export function segmentedItemClass(active: boolean, className?: string) {
  return cn(
    "inline-flex h-[26px] items-center justify-center gap-1.5 rounded-[6px] px-3 text-13 whitespace-nowrap no-underline transition-colors",
    "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-action",
    active
      ? "bg-paper font-(--weight-section) text-ink shadow-[0_1px_2px_rgba(24,28,26,0.10),0_0_0_1px_rgba(24,28,26,0.04)]"
      : "text-ink-muted hover:text-ink",
    className,
  );
}

export function SegmentedGroup({
  children,
  className,
  label,
}: {
  children: ReactNode;
  className?: string;
  label?: string;
}) {
  return (
    <div className={cn(segmentedGroupClass, className)} role="group" aria-label={label}>
      {children}
    </div>
  );
}
