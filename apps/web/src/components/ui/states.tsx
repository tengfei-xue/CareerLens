import type { ReactNode } from "react";
import Icon from "./icon";
import { cn } from "./lib/utils";

export function EmptyState({ title, children, actions }: { title: ReactNode; children?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="empty-state">
      <h3>{title}</h3>
      {children ? <p>{children}</p> : null}
      {actions ? <div className="row">{actions}</div> : null}
    </div>
  );
}

export function ErrorNotice({ title, children, actions }: { title?: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return (
    <div className="notice" role="alert">
      {title ? <p><strong>{title}</strong></p> : null}
      <p>{children}</p>
      {actions ? <div className="row" style={{ marginTop: 10 }}>{actions}</div> : null}
    </div>
  );
}

export function LoadingRegion({ label, detail }: { label: string; detail?: ReactNode }) {
  return (
    <div className="loading-region" role="status" aria-live="polite">
      <p>{label}</p>
      {detail ? <p className="mt-1 text-12 leading-[1.55] text-ink-muted">{detail}</p> : null}
    </div>
  );
}

export function PartialNotice({ children }: { children: ReactNode }) {
  return (
    <div className="callout callout-warning">
      <strong>部分结果</strong>
      <p>{children}</p>
    </div>
  );
}

export function Callout({ tone = "info", title, children }: { tone?: "info" | "warning"; title?: ReactNode; children: ReactNode }) {
  return (
    <div className={cn("callout", tone === "warning" && "callout-warning")}>
      {title ? <strong>{title}</strong> : null}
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
