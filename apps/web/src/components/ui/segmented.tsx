import type { ReactNode } from "react";
import { cn } from "./lib/utils";

/* One tab control for the whole product: scopes, filters, view switches.
   iOS-style segmented track: grey fill, no border; the active view is a
   raised white chip. */
export const segmentedGroupClass =
  "inline-flex min-w-0 max-w-full flex-wrap items-center gap-0.5 rounded-[9px] bg-surface-muted p-0.5";

export function segmentedItemClass(active: boolean, className?: string) {
  return cn(
    "inline-flex min-h-8 shrink-0 items-center justify-center gap-1.5 rounded-[7px] px-3 text-13 whitespace-nowrap no-underline transition-colors",
    "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-action",
    active
      ? "bg-paper font-(--weight-section) text-ink shadow-[0_1px_2px_rgb(16_24_20_/_10%)]"
      /* 未选中项和禁用项必须看得出区别：#66666b 的灰字落在 #ececf0 的轨道上，
         读起来像被禁用的标签，用户不会去点。用正文次级色，它仍是"可以切换过去"的。 */
      : "text-ink-secondary hover:text-ink",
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

/* A tab strip for switching the content of one region. The active tab carries
   the only mark; no full-width rule under the strip. */
export const tabBarGroupClass =
  "flex min-w-0 flex-wrap items-stretch gap-x-6";

export function tabBarItemClass(active: boolean, className?: string) {
  return cn(
    "inline-flex shrink-0 items-center gap-1.5 border-b-2 px-0 pb-2 pt-1 text-14 whitespace-nowrap no-underline transition-colors",
    "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-action",
    active
      ? "border-action font-(--weight-section) text-ink"
      : "border-transparent text-ink-secondary hover:text-ink",
    className,
  );
}
