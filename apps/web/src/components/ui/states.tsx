import type { ReactNode } from "react";
import Icon from "./icon";
import { cn } from "./lib/utils";

export function EmptyState({ title, children, actions, level = 3 }: { title: ReactNode; children?: ReactNode; actions?: ReactNode; level?: 2 | 3 }) {
  return (
    <div className="flex min-w-0 items-start gap-6 py-6 max-md:flex-col max-md:gap-4">
      <div className="grid min-w-0 flex-1 gap-1">
        {level === 2
          ? <h2 className="m-0 text-ink text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em]">{title}</h2>
          : <h3 className="m-0 text-ink text-17 font-(--weight-section) leading-[1.35] tracking-[-0.01em]">{title}</h3>}
        {children ? <p className="m-0 max-w-[62ch] text-15 leading-[1.6] text-ink-secondary">{children}</p> : null}
      </div>
      {actions ? <div className="flex flex-none flex-wrap items-center gap-2 max-md:w-full max-md:items-stretch">{actions}</div> : null}
    </div>
  );
}

export function ErrorNotice({ title, children, actions }: { title?: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return (
    <div className="block my-4 py-3.5 px-4 rounded-control bg-danger-tint text-(--color-notice-danger-ink) text-14 leading-normal" role="alert">
      {title ? <p><strong className="block mb-1 font-semibold">{title}</strong></p> : null}
      <p className={title ? "mt-2" : undefined}>{children}</p>
      {actions ? <div className="flex flex-wrap items-center gap-3 max-md:flex-col max-md:items-stretch max-md:gap-2 max-md:mt-3" style={{ marginTop: 10 }}>{actions}</div> : null}
    </div>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("animate-pulse rounded-[3px] bg-surface-muted", className)} />;
}

export function LoadingRegion({ label, detail, rows = 3 }: { label: string; detail?: ReactNode; rows?: number }) {
  return (
    <div className="min-w-0 py-1" role="status" aria-live="polite" aria-label={label}>
      <p className="m-0 flex items-center gap-2 pb-2 text-12 text-ink-muted">
        <span className="size-1.5 animate-pulse rounded-full bg-action" aria-hidden="true" />
        {label}
      </p>
      <div className="grid gap-0">
        {Array.from({ length: rows }, (_, index) => (
          <div className="flex items-center gap-4 border-b border-line-quiet py-3.5 last:border-b-0" key={index}>
            <div className="grid min-w-0 flex-1 gap-2">
              <Skeleton className={index === 0 ? "h-3.5 w-[46%]" : index === 1 ? "h-3.5 w-[62%]" : "h-3.5 w-[38%]"} />
              <Skeleton className="h-2.5 w-[26%]" />
            </div>
            <Skeleton className="h-5 w-16 flex-none" />
          </div>
        ))}
      </div>
      {detail ? <p className="mt-2 mb-0 text-12 leading-[1.55] text-ink-muted">{detail}</p> : null}
    </div>
  );
}

export function PartialNotice({ children }: { children: ReactNode }) {
  return (
    <div className="block my-4 py-3.5 px-4 rounded-control bg-warning-tint text-(--color-notice-warning-ink) text-14 leading-normal">
      <strong className="block mb-1 font-semibold">部分结果</strong>
      <p>{children}</p>
    </div>
  );
}

export function Callout({ tone = "info", title, children }: { tone?: "info" | "warning"; title?: ReactNode; children: ReactNode }) {
  return (
    <div className={cn("block my-4 py-3.5 px-4 rounded-control bg-cobalt-tint text-(--color-notice-cobalt-ink) text-14 leading-normal", tone === "warning" && "bg-warning-tint text-(--color-notice-warning-ink)")}>
      {title ? <strong className="block mb-1 font-semibold">{title}</strong> : null}
      <p>{children}</p>
    </div>
  );
}

export function InfoLine({ children }: { children: ReactNode }) {
  return (
    <p className="m-0 flex items-center gap-1.5 text-13 leading-[1.55] text-ink-muted">
      <Icon name="info" size={13} /> {children}
    </p>
  );
}
