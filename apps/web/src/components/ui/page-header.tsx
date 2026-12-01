import type { ReactNode } from "react";
import { Card } from "./shadcn";
import { cn } from "./lib/utils";

export default function PageHeader({ eyebrow, title, subtitle, actions, className }: {
  eyebrow?: ReactNode;
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <header className={cn("page-head", className)}>
      <div className="min-w-0">
        {eyebrow ? <span className="page-eyebrow">{eyebrow}</span> : null}
        <h1 className="page-title">{title}</h1>
        {subtitle ? <p className="page-subtitle">{subtitle}</p> : null}
      </div>
      {actions ? <div className="page-actions">{actions}</div> : null}
    </header>
  );
}

export function SectionHead({ title, note, action }: { title: ReactNode; note?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-4 mt-6 mb-3 first:mt-0 max-md:flex-col max-md:items-start max-md:gap-2 max-md:mt-5">
      <div className="min-w-0 max-md:w-full">
        <h2 className="flex items-center gap-2 text-16 font-semibold">{title}</h2>
        {note ? <p className="mt-1 mb-0 text-12 leading-[1.55] text-ink-muted">{note}</p> : null}
      </div>
      {action}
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
    <Card className={cn(surface && "border-transparent bg-surface-muted", className)}>
      {title || headAction ? (
        <div className="flex flex-wrap items-start justify-between gap-4 px-5 pt-5 pb-3 max-md:flex-col max-md:gap-2 max-md:p-4">
          <div className="min-w-0 max-md:w-full">
            {title ? <h2 className="text-15 font-semibold">{title}</h2> : null}
            {caption ? <p className="mt-1 mb-0 text-12 leading-[1.55] text-ink-muted">{caption}</p> : null}
          </div>
          {headAction}
        </div>
      ) : null}
      <div className={cn(bodyFull || !title ? "p-5 max-md:px-4" : "px-5 pb-5 max-md:px-4")}>{children}</div>
    </Card>
  );
}
