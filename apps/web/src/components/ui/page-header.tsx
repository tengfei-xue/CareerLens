import type { ReactNode } from "react";
import { cn } from "./lib/utils";

export type PageStat = { label: string; value: ReactNode; hint?: ReactNode };

/* Page head: title, status, one primary action. The title is the page's only
   large type; everything below it steps down so the page reads as one
   hierarchy instead of several competing headings. */
export default function PageHeader({ eyebrow, title, note, actions, stats, className }: {
  eyebrow?: ReactNode;
  title: ReactNode;
  note?: ReactNode;
  actions?: ReactNode;
  stats?: PageStat[];
  className?: string;
}) {
  return (
    <header className={cn("min-w-0", className)}>
      <div className="flex min-w-0 flex-wrap items-end justify-between gap-x-10 gap-y-4 pb-6">
        <div className="min-w-0 flex-1 basis-[min(100%,18rem)]">
          {eyebrow ? <div className="mb-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-13 text-ink-muted">{eyebrow}</div> : null}
          <h1 className="m-0 text-ink [overflow-wrap:anywhere] text-28 font-(--weight-title) leading-[1.15] tracking-[-0.025em]">{title}</h1>
          {note ? <p className="m-0 mt-2.5 max-w-[68ch] text-15 leading-[1.6] text-ink-secondary">{note}</p> : null}
        </div>
        {actions ? <div className="flex shrink-0 items-center gap-2 max-md:w-full max-md:pt-0">{actions}</div> : null}
      </div>
      {stats?.length ? (
        <dl className="m-0 -mt-1 flex min-w-0 flex-wrap items-baseline gap-x-8 gap-y-1 pb-6">
          {stats.map((stat) => (
            <div className="flex min-w-0 items-baseline gap-2" key={stat.label}>
              <dt className="text-13 leading-[1.5] text-ink-muted">{stat.label}</dt>
              <dd className="m-0 flex items-baseline gap-1 text-15 leading-[1.5] font-(--weight-control) tabular-nums text-ink">
                {stat.value}
                {stat.hint ? <span className="text-13 font-normal text-ink-muted">{stat.hint}</span> : null}
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
    </header>
  );
}

export function SectionHead({ title, note, action, className }: { title: ReactNode; note?: ReactNode; action?: ReactNode; className?: string }) {
  return (
      <div className={cn("mt-10 mb-3 grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-6 gap-y-2", className)}>
      <div className="min-w-0">
        <h2 className="flex items-baseline gap-2.5 text-ink text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em]">{title}</h2>
        {note ? <p className="mt-1.5 mb-0 max-w-[72ch] text-15 leading-[1.6] text-ink-secondary">{note}</p> : null}
      </div>
      {action ? <div className="flex-none">{action}</div> : null}
    </div>
  );
}

/* A surface is an independent grouped region: white on the grey canvas, no
   border and no resting shadow — the tone step is the boundary. Interactive
   controls inside keep their own edges. */
export function Surface({ children, className, labelledBy, id, as: Tag = "section", flush = false }: {
  children: ReactNode;
  className?: string;
  labelledBy?: string;
  id?: string;
  as?: "section" | "div";
  flush?: boolean;
}) {
  return (
    <Tag
      id={id}
      aria-labelledby={labelledBy}
      className={cn(
        "min-w-0 rounded-card bg-paper p-6 max-md:p-5 [&>*]:min-w-0",
        flush ? "px-0 py-0" : "",
        className,
      )}
    >
      {children}
    </Tag>
  );
}

export function SurfaceHead({ title, note, action, id }: { title?: ReactNode; note?: ReactNode; action?: ReactNode; id?: string }) {
  return (
    <div id={title ? undefined : id} className="flex flex-wrap items-start justify-between gap-x-8 gap-y-2 pb-4">
      {title || note ? (
        <div className="min-w-0">
          {title ? <h2 className="m-0 flex items-baseline gap-2 text-ink text-17 font-(--weight-section) leading-[1.35] tracking-[-0.01em]" id={id}>{title}</h2> : null}
          {note ? <p className="mt-1.5 mb-0 max-w-[72ch] text-13 leading-[1.6] text-ink-muted">{note}</p> : null}
        </div>
      ) : null}
      {action ? <div className="flex flex-none flex-wrap items-center gap-2">{action}</div> : null}
    </div>
  );
}

export function Panel({ title, caption, headAction, children, surface = false, bodyFull = false, bodyClassName, className }: {
  title?: ReactNode;
  caption?: ReactNode;
  headAction?: ReactNode;
  children: ReactNode;
  surface?: boolean;
  bodyFull?: boolean;
  bodyClassName?: string;
  className?: string;
}) {
  return (
    <section className={cn("min-w-0 rounded-card bg-paper p-6 max-md:p-5", className)}>
      {title || headAction ? (
        <div className="mb-4 flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
          <div className="min-w-0 max-md:w-full">
            {title ? <h2 className="m-0 text-17 font-(--weight-section) leading-[1.35] tracking-[-0.01em] text-ink">{title}</h2> : null}
            {caption ? <p className="mt-1 mb-0 text-13 leading-[1.55] text-ink-muted">{caption}</p> : null}
          </div>
          {headAction}
        </div>
      ) : null}
      <div className={cn("min-w-0", surface && "px-0", bodyClassName)}>{children}</div>
    </section>
  );
}
