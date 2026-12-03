import type { ReactNode } from "react";
import { cn } from "./lib/utils";

/* One tab control for the whole product: scopes, filters, view switches.
   Text-only tabs with a neutral underline for the current scope. No track, no
   raised chip: the label carries the state, so the control stays quiet next to
   real content and does not compete with the page's primary action. */
export const segmentedGroupClass = "inline-flex min-w-0 items-center gap-5 overflow-x-auto";

export function segmentedItemClass(active: boolean, className?: string) {
  return cn(
    "inline-flex h-9 shrink-0 items-center justify-center gap-1.5 border-b-2 px-0 text-13 whitespace-nowrap no-underline transition-colors",
    "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-action",
    active ? "border-ink font-(--weight-section) text-ink" : "border-transparent text-ink-muted hover:text-ink",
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
