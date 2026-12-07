import type { ReactNode } from "react";
import { cn } from "./lib/utils";

export type PageStat = { label: string; value: ReactNode; hint?: ReactNode };

/* Page head: title, status, one primary action. Supporting copy belongs inside
   the section that needs it, not as a permanent second heading line. */
export default function PageHeader({ eyebrow, title, actions, stats, className }: {
  eyebrow?: ReactNode;
  title: ReactNode;
  actions?: ReactNode;
  stats?: PageStat[];
  className?: string;
}) {
  return (
    <header className={cn("min-w-0", className)}>
      <div className="flex min-w-0 flex-wrap items-end justify-between gap-x-10 gap-y-4 pb-6">
        <div className="min-w-0 flex-1 basis-[min(100%,18rem)]">
          {eyebrow ? <div className="mb-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-11 tabular-nums tracking-[0.02em] text-ink-muted">{eyebrow}</div> : null}
          <h1 className="m-0 text-30 leading-[1.12] font-(--weight-title) tracking-[-0.03em] text-ink [overflow-wrap:anywhere]">{title}</h1>
        </div>
        {actions ? <div className="flex shrink-0 items-center gap-2 max-md:w-full max-md:pt-0">{actions}</div> : null}
      </div>
      {stats?.length ? (
        <dl className="m-0 -mt-2 flex min-w-0 flex-wrap items-baseline gap-x-7 gap-y-1 pb-5">
          {stats.map((stat) => (
            <div className="flex min-w-0 items-baseline gap-2" key={stat.label}>
              <dt className="text-12 leading-[1.5] text-ink-muted">{stat.label}</dt>
              <dd className="m-0 flex items-baseline gap-1 text-13 leading-[1.5] font-(--weight-control) tabular-nums text-ink">
                {stat.value}
                {stat.hint ? <span className="text-11 font-normal text-ink-muted">{stat.hint}</span> : null}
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
      <div className={cn("mt-9 mb-2 grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-6 gap-y-2 first:mt-0", className)}>
      <div className="min-w-0">
        <h2 className="flex items-baseline gap-2.5 px-1 text-12 leading-[1.4] font-(--weight-section) tracking-[0.02em] text-ink-muted uppercase">{title}</h2>
        {note ? <p className="mt-1 mb-0 max-w-[78ch] px-1 text-12 leading-[1.6] text-ink-muted">{note}</p> : null}
      </div>
      {action ? <div className="flex-none">{action}</div> : null}
    </div>
  );
}

/* A section is a run of the page, not a card on it. Sections are separated by a
   single hairline, so a page reads as one document. Borders and radius are
   reserved for interactive or genuinely grouped content. */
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
        "min-w-0 rounded-card bg-paper p-5 shadow-(--shadow-card) ring-1 ring-black/[0.03] [&>*]:min-w-0",
        flush ? "px-0 py-0" : "",
        className,
      )}
    >
      {children}
    </Tag>
  );
}

export function SurfaceHead({ title, note, action, id }: { title: ReactNode; note?: ReactNode; action?: ReactNode; id?: string }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-8 gap-y-2 pb-4">
      <div className="min-w-0">
        <h2 className="m-0 flex items-baseline gap-2 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em] text-ink" id={id}>{title}</h2>
      </div>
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
    <section className={cn("min-w-0 rounded-card bg-paper p-5 shadow-(--shadow-card) ring-1 ring-black/[0.03]", className)}>
      {title || headAction ? (
        <div className="mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5">
          <div className="min-w-0 max-md:w-full">
            {title ? <h2 className="m-0 text-16 font-(--weight-section)">{title}</h2> : null}
            {caption ? <p className="mt-0.5 mb-0 text-12 leading-[1.5] text-ink-muted">{caption}</p> : null}
          </div>
          {headAction}
        </div>
      ) : null}
      <div className={cn("min-w-0", surface && "px-0", bodyClassName)}>{children}</div>
    </section>
  );
}
