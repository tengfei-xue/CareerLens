import type { ReactNode } from "react";
import { cn } from "./lib/utils";

/* One row shape for every list in the product: title and its meta on the left,
   actions on the right, optional supporting line underneath. Pages that need a
   different shape build it from the same parts instead of inventing a new row,
   so a job posting, a task and a saved source all read at the same rhythm. */
export function ListRow({
  title,
  meta,
  detail,
  actions,
  leading,
  className,
  interactive = false,
  metaBelow = false,
}: {
  title: ReactNode;
  meta?: ReactNode;
  detail?: ReactNode;
  actions?: ReactNode;
  leading?: ReactNode;
  className?: string;
  interactive?: boolean;
  /* meta 跟标题同一基线时，标题长度一变它的位置就跟着变：长标题被挤到下一行行首，
     短标题贴在标题右边。同一个列表里出现两种位置，用户读不出哪段文字属于哪一行。
     metaBelow 把它固定在标题下方一行。 */
  metaBelow?: boolean;
}) {
  return (
    <div
      className={cn(
        // 窄屏时操作区整体落到标题下方：否则右侧操作会把标题挤成一字一行。
        "grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-start gap-x-4 gap-y-1.5 border-b border-line-quiet py-3 last:border-b-0",
        interactive && "transition-colors hover:bg-surface-row",
        className,
      )}
    >
      {leading ? <div className="col-span-2 flex flex-wrap items-center gap-1.5">{leading}</div> : null}
      <div className="min-w-0">
        <div className={cn("flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-1", metaBelow && "flex-col items-start gap-y-1")}>
          <span className="min-w-0 text-14 leading-[1.4] font-(--weight-control) text-ink [overflow-wrap:anywhere]">{title}</span>
          {meta ? <span className="flex flex-none flex-wrap items-baseline gap-x-2 gap-y-1 text-12 text-ink-muted">{meta}</span> : null}
        </div>
        {detail ? <div className="mt-0.5 min-w-0 text-12 leading-[1.5] text-ink-secondary">{detail}</div> : null}
      </div>
      {actions ? <div className="flex flex-none flex-wrap items-center justify-end gap-x-3 gap-y-1.5 self-center max-md:col-span-2 max-md:justify-start max-md:pt-1 [&_a]:whitespace-nowrap [&_button]:whitespace-nowrap">{actions}</div> : null}
    </div>
  );
}

/* Row actions stay text-weight until they are the row's single decision.
   Two link-weight actions plus one solid button is the maximum a row may carry. */
export function RowActions({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("flex flex-wrap items-center justify-end gap-x-4 gap-y-2", className)}>{children}</div>;
}
