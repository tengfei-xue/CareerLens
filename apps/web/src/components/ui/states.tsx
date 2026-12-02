import type { ReactNode } from "react";
import Icon from "./icon";
import { cn } from "./lib/utils";

export function EmptyState({ title, children, actions }: { title: ReactNode; children?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="py-10 px-5 rounded-control border border-dashed border-line bg-transparent text-center">
      <h3 className="m-0 mb-2 text-16">{title}</h3>
      {children ? <p className="max-w-[52ch] mx-auto m-0 text-ink-secondary text-13 leading-normal">{children}</p> : null}
      {actions ? <div className="flex flex-wrap items-center gap-3 justify-center mt-4 max-md:flex-col max-md:items-stretch max-md:gap-2 max-md:mt-3">{actions}</div> : null}
    </div>
  );
}

export function ErrorNotice({ title, children, actions }: { title?: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return (
    <div className="block my-4 py-3 px-4 rounded-control border-l-3 border-l-danger bg-danger-tint text-(--color-notice-danger-ink) text-13 leading-normal" role="alert">
      {title ? <p><strong className="block mb-1 font-semibold">{title}</strong></p> : null}
      <p className={title ? "mt-2" : undefined}>{children}</p>
      {actions ? <div className="flex flex-wrap items-center gap-3 max-md:flex-col max-md:items-stretch max-md:gap-2 max-md:mt-3" style={{ marginTop: 10 }}>{actions}</div> : null}
    </div>
  );
}

export function LoadingRegion({ label, detail }: { label: string; detail?: ReactNode }) {
  return (
    <div className="flex items-start gap-3 py-5 text-ink-muted text-13 before:content-[''] before:w-3 before:h-3 before:flex-none before:mt-1 before:rounded-full before:border-2 before:border-current before:border-r-transparent before:animate-spin" role="status" aria-live="polite">
      <p className="m-0">{label}</p>
      {detail ? <p className="mt-1 text-12 leading-[1.55] text-ink-muted">{detail}</p> : null}
    </div>
  );
}

export function PartialNotice({ children }: { children: ReactNode }) {
  return (
    <div className="block my-4 py-3 px-4 rounded-control border-l-3 border-l-warning bg-warning-tint text-(--color-notice-warning-ink) text-13 leading-normal">
      <strong className="block mb-1 font-semibold">部分结果</strong>
      <p>{children}</p>
    </div>
  );
}

export function Callout({ tone = "info", title, children }: { tone?: "info" | "warning"; title?: ReactNode; children: ReactNode }) {
  return (
    <div className={cn("block my-4 py-3 px-4 rounded-control border-l-3 border-l-cobalt bg-cobalt-tint text-(--color-notice-cobalt-ink) text-13 leading-normal", tone === "warning" && "border-l-warning bg-warning-tint text-(--color-notice-warning-ink)")}>
      {title ? <strong className="block mb-1 font-semibold">{title}</strong> : null}
      <p>{children}</p>
    </div>
  );
}

export function InfoLine({ children }: { children: ReactNode }) {
  return (
    <p className="m-0 flex items-center gap-1 text-12 leading-[1.55] text-ink-muted">
      <Icon name="info" size={13} /> {children}
    </p>
  );
}
