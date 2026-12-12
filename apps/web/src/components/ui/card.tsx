import type { ReactNode } from "react";
import { cn } from "./lib/utils";

/* One containment level for grouped content. A card marks "these rows belong
   together"; it is never nested inside another card. White on the grey canvas
   is the boundary — no border, no resting shadow. */
export function Card({ children, className }: { children: ReactNode; className?: string }) {
  return <section className={cn("min-w-0 overflow-hidden rounded-card bg-paper", className)}>{children}</section>;
}

export function CardHeader({ title, meta, action }: { title: ReactNode; meta?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-line-quiet px-5 py-3.5">
      <div className="flex min-w-0 items-baseline gap-2">
        <h2 className="m-0 text-ink text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em]">{title}</h2>
        {meta ? <span className="text-12 tabular-nums text-ink-muted">{meta}</span> : null}
      </div>
      {action ? <div className="flex flex-none items-center gap-2">{action}</div> : null}
    </div>
  );
}

export function CardFooter({ children }: { children: ReactNode }) {
  return <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-1 border-t border-line-quiet px-5 py-3">{children}</div>;
}

export function CardRow({ children, className }: { children: ReactNode; className?: string }) {
  return <li className={cn("flex min-w-0 items-center gap-4 px-5 py-3.5 [&+&]:border-t [&+&]:border-line-quiet", className)}>{children}</li>;
}

/* Status chip: the same shape everywhere a state is shown in a list row. */
export function StatusChip({ tone = "neutral", children }: { tone?: "neutral" | "success" | "warning" | "danger"; children: ReactNode }) {
  const palette = tone === "success"
    ? "bg-success-tint text-success"
    : tone === "warning"
      ? "bg-warning-tint text-warning"
      : tone === "danger"
        ? "bg-danger-tint text-danger"
        : "bg-surface-muted text-neutral";
  return (
    <span className={cn("inline-flex max-w-full items-center gap-1.5 rounded-[6px] px-2 py-0.5 text-12 leading-[1.5] font-(--weight-control)", palette)}>
      <span className="size-1.5 flex-none rounded-full bg-current" aria-hidden="true" />
      <span className="min-w-0">{children}</span>
    </span>
  );
}
