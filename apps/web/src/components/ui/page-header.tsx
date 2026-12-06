import type { ReactNode } from "react";
import { cn } from "./lib/utils";

export type PageStat = { label: string; value: ReactNode; hint?: ReactNode };

/* Page head: one statement, one supporting line, one primary action.
   The action sits on the title baseline rather than the far page edge, so the
   eye reads title → action as one unit and the space to the right stays quiet. */
export default function PageHeader({ eyebrow, title, subtitle, actions, stats, className }: {
  eyebrow?: ReactNode;
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  stats?: PageStat[];
  className?: string;
}) {
  return (
    <header className={cn("min-w-0", className)}>
      <div className="flex min-w-0 flex-wrap content-start items-start justify-between gap-x-10 gap-y-3 pb-6">
        <div className="min-w-0 flex-1 basis-[min(100%,42rem)]">
          {eyebrow ? <div className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-11 tabular-nums tracking-[0.02em] text-ink-muted">{eyebrow}</div> : null}
          <h1 className="m-0 text-30 leading-[1.1] font-(--weight-title) tracking-[-0.03em] text-ink [overflow-wrap:anywhere]">{title}</h1>
          {subtitle ? <div className="mt-2.5 mb-0 max-w-[58ch] text-14 leading-[1.65] text-ink-secondary">{subtitle}</div> : null}
        </div>
        {actions ? <div className="flex shrink-0 items-center gap-2 pt-0.5 max-md:w-full max-md:pt-0">{actions}</div> : null}
      </div>
      {stats?.length ? (
        <dl className="m-0 flex min-w-0 flex-wrap items-baseline gap-x-8 gap-y-1 border-t border-line py-3">
          {stats.map((stat) => (
            <div className="flex min-w-0 items-baseline gap-2" key={stat.label}>
              <dt className="text-12 leading-[1.5] text-ink-muted">{stat.label}</dt>
              <dd className="m-0 flex items-baseline gap-1 text-13 leading-[1.5] font-(--weight-section) tabular-nums text-ink">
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

export function SectionHead({ title, note, action }: { title: ReactNode; note?: ReactNode; action?: ReactNode }) {
  return (
      <div className="mt-9 mb-3.5 grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-6 gap-y-2 first:mt-0">
      <div className="min-w-0">
        <h2 className="flex items-baseline gap-2.5 text-18 leading-[1.3] font-(--weight-section) tracking-[-0.016em] text-ink">{title}</h2>
        {note ? <p className="mt-1.5 mb-0 max-w-[78ch] text-13 leading-[1.6] text-ink-secondary">{note}</p> : null}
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
        "min-w-0 border-t border-line pt-6 first:border-t-0 first:pt-0 [&>*]:min-w-0",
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
    <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-2 pb-3.5">
      <div className="min-w-0">
        <h2 className="m-0 text-18 font-(--weight-section) leading-[1.3] tracking-[-0.016em] text-ink" id={id}>{title}</h2>
        {note ? <p className="mt-1.5 mb-0 max-w-[78ch] text-13 leading-[1.55] text-ink-secondary">{note}</p> : null}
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
    <section className={cn("min-w-0", surface ? "rounded-card border border-line bg-paper px-4 py-3.5" : "", className)}>
      {title || headAction ? (
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1.5 border-b border-line-quiet pb-2.5">
          <div className="min-w-0 max-md:w-full">
            {title ? <h2 className="m-0 text-15 font-(--weight-section)">{title}</h2> : null}
            {caption ? <p className="mt-0.5 mb-0 text-12 leading-[1.5] text-ink-muted">{caption}</p> : null}
          </div>
          {headAction}
        </div>
      ) : null}
      <div className={cn("min-w-0", surface && "px-0", bodyClassName)}>{children}</div>
    </section>
  );
}
