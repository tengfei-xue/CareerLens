import type { ReactNode } from "react";
import { cn } from "./lib/utils";

/* Page head: one statement, one supporting line, one primary action.
   The head owns the top of the page and is the only place a full-width rule
   appears; every section below is separated by space, not by another line. */
export default function PageHeader({ eyebrow, title, subtitle, actions, className }: {
  eyebrow?: ReactNode;
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <header className={cn("flex min-w-0 flex-wrap items-end justify-between gap-x-12 gap-y-5 border-b border-line pb-6", className)}>
      <div className="min-w-0 flex-1">
        {eyebrow ? <div className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-12 tabular-nums text-ink-muted">{eyebrow}</div> : null}
        <h1 className="m-0 text-34 leading-[1.1] font-(--weight-title) tracking-[-0.03em] text-ink [overflow-wrap:anywhere]">{title}</h1>
        {subtitle ? <div className="mt-2.5 mb-0 max-w-[72ch] text-14 leading-[1.65] text-ink-secondary">{subtitle}</div> : null}
      </div>
      {actions ? <div className="flex shrink-0 items-center gap-2 pb-1 max-md:w-full max-md:pb-0">{actions}</div> : null}
    </header>
  );
}

export function SectionHead({ title, note, action }: { title: ReactNode; note?: ReactNode; action?: ReactNode }) {
  return (
    <div className="mt-10 mb-4 grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-6 gap-y-2 first:mt-0 max-md:mt-8">
      <div className="min-w-0">
        <h2 className="flex items-baseline gap-2.5 text-18 leading-[1.3] font-(--weight-section) tracking-[-0.015em] text-ink">{title}</h2>
        {note ? <p className="mt-1.5 mb-0 max-w-[78ch] text-13 leading-[1.6] text-ink-muted">{note}</p> : null}
      </div>
      {action ? <div className="flex-none max-md:col-start-1 max-md:row-start-2">{action}</div> : null}
    </div>
  );
}

/* A page is one sheet. A section never draws a box of its own; the page head
   owns the only rule. Sections separate by vertical rhythm so the eye reads a
   sequence of ideas instead of a stack of frames. */
export function Surface({ children, className, labelledBy, id, as: Tag = "section" }: {
  children: ReactNode;
  className?: string;
  labelledBy?: string;
  id?: string;
  as?: "section" | "div";
}) {
  return (
    <Tag
      id={id}
      aria-labelledby={labelledBy}
      className={cn("min-w-0 [&>*]:min-w-0", className)}
    >
      {children}
    </Tag>
  );
}

export function SurfaceHead({ title, note, action, id }: { title: ReactNode; note?: ReactNode; action?: ReactNode; id?: string }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-3 pb-4">
      <div className="min-w-0">
        <h2 className="m-0 text-20 font-(--weight-section) leading-[1.25] tracking-[-0.02em] text-ink" id={id}>{title}</h2>
        {note ? <p className="mt-1.5 mb-0 max-w-[78ch] text-13 leading-[1.6] text-ink-muted">{note}</p> : null}
      </div>
      {action ? <div className="flex flex-none flex-wrap items-center gap-2 pt-0.5">{action}</div> : null}
    </div>
  );
}

export function Panel({ title, caption, headAction, children, surface = false, bodyFull = false, className }: {
  title?: ReactNode;
  caption?: ReactNode;
  headAction?: ReactNode;
  children: ReactNode;
  surface?: boolean;
  bodyFull?: boolean;
  className?: string;
}) {
  return (
    <section className={cn("min-w-0", surface ? "rounded-card border border-line bg-paper px-4 py-3.5" : "border-t border-line pt-4 first:border-t-0 first:pt-0", className)}>
      {title || headAction ? (
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1.5 border-b border-line-quiet pb-2.5 max-md:flex-col max-md:items-start">
          <div className="min-w-0 max-md:w-full">
            {title ? <h2 className="m-0 text-15 font-(--weight-section)">{title}</h2> : null}
            {caption ? <p className="mt-0.5 mb-0 text-12 leading-[1.5] text-ink-muted">{caption}</p> : null}
          </div>
          {headAction}
        </div>
      ) : null}
      <div className={cn("min-w-0", surface && "px-0")}>{children}</div>
    </section>
  );
}
