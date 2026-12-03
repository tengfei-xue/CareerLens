import type { ReactNode } from "react";
import { cn } from "./lib/utils";

export default function PageHeader({ eyebrow, title, subtitle, actions, className }: {
  eyebrow?: ReactNode;
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <header className={cn("mb-6 flex min-w-0 flex-wrap items-end justify-between gap-x-8 gap-y-3 border-b border-line pb-5 max-md:mb-4 max-md:items-start max-md:pb-4", className)}>
      <div className="min-w-0">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1">
          <h1 className="m-0 text-32 leading-[1.15] font-(--weight-title) tracking-[-0.02em] [overflow-wrap:anywhere]">{title}</h1>
          {eyebrow ? <span className="text-12 text-ink-muted">{eyebrow}</span> : null}
        </div>
        {subtitle ? <p className="mt-2 mb-0 max-w-[74ch] text-14 leading-[1.6] text-ink-secondary">{subtitle}</p> : null}
      </div>
      {actions ? <div className="flex shrink-0 items-center gap-2 max-md:w-full">{actions}</div> : null}
    </header>
  );
}

export function SectionHead({ title, note, action }: { title: ReactNode; note?: ReactNode; action?: ReactNode }) {
  return (
    <div className="mt-7 mb-3 grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-6 gap-y-1.5 first:mt-0 max-md:mt-6">
      <div className="min-w-0">
        <h2 className="flex items-center gap-2 text-13 font-(--weight-section) text-ink">{title}</h2>
        {note ? <p className="mt-1 mb-0 max-w-[76ch] text-12 leading-[1.55] text-ink-muted">{note}</p> : null}
      </div>
      {action ? <div className="flex-none max-md:col-start-1 max-md:row-start-2">{action}</div> : null}
    </div>
  );
}

/* Content surface: the single white plane that page sections sit on. */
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
      className={cn("min-w-0 overflow-hidden rounded-card border border-line bg-paper shadow-(--shadow-card)", className)}
    >
      {children}
    </Tag>
  );
}

export function SurfaceHead({ title, note, action, id }: { title: ReactNode; note?: ReactNode; action?: ReactNode; id?: string }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2 border-b border-line-quiet px-5 py-3.5 max-md:px-4">
      <div className="min-w-0">
        <h2 className="m-0 text-14 font-(--weight-section) leading-[1.4] text-ink" id={id}>{title}</h2>
        {note ? <p className="mt-0.5 mb-0 text-12 leading-[1.5] text-ink-muted">{note}</p> : null}
      </div>
      {action ? <div className="flex flex-none flex-wrap items-center gap-2">{action}</div> : null}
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
