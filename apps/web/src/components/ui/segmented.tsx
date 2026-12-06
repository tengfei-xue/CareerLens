import type { ReactNode } from "react";
import { cn } from "./lib/utils";

/* One tab control for the whole product: scopes, filters, view switches.
   It is a real control with a track, so a row of switchable views reads as
   something you can operate instead of a line of stray text. The active view
   is a raised paper chip; the page's primary action stays the only solid
   button on the screen. */
export const segmentedGroupClass =
  "inline-flex min-w-0 max-w-full flex-wrap items-center gap-0.5 rounded-[8px] border border-line bg-surface-muted p-0.5";

export function segmentedItemClass(active: boolean, className?: string) {
  return cn(
    "inline-flex min-h-8 shrink-0 items-center justify-center gap-1.5 rounded-[6px] px-3 text-13 whitespace-nowrap no-underline transition-colors",
    "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-action",
    active
      ? "bg-paper font-(--weight-section) text-ink shadow-[0_1px_2px_rgb(16_24_20_/_10%)]"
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

/* A tab strip for switching the content of one region. It sits on the section
   rule instead of inside its own box, so the page keeps a single frame. */
export const tabBarGroupClass =
  "flex min-w-0 flex-wrap items-stretch gap-x-6 border-b border-line";

export function tabBarItemClass(active: boolean, className?: string) {
  return cn(
    "-mb-px inline-flex shrink-0 items-center gap-1.5 border-b-2 px-0 pb-2.5 pt-1 text-14 whitespace-nowrap no-underline transition-colors",
    "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-action",
    active
      ? "border-action font-(--weight-section) text-ink"
      : "border-transparent text-ink-secondary hover:border-line-strong hover:text-ink",
    className,
  );
}
