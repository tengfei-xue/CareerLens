import type { ReactNode } from "react";
import Icon from "./icon";
import styles from "./states.module.css";

export function EmptyState({ title, children, actions }: { title: ReactNode; children?: ReactNode; actions?: ReactNode }) {
  return (
    <div className={styles.emptyState}>
      <h3>{title}</h3>
      {children ? <p>{children}</p> : null}
      {actions ? <div className="row">{actions}</div> : null}
    </div>
  );
}

export function ErrorNotice({ title, children, actions }: { title?: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return (
    <div className={styles.notice} role="alert">
      {title ? <p><strong>{title}</strong></p> : null}
      <p>{children}</p>
      {actions ? <div className="row" style={{ marginTop: 10 }}>{actions}</div> : null}
    </div>
  );
}

export function LoadingRegion({ label, detail }: { label: string; detail?: ReactNode }) {
  return (
    <div className={styles.loadingRegion} role="status" aria-live="polite">
      <p>{label}</p>
      {detail ? <p className={styles.loadingDetail}>{detail}</p> : null}
    </div>
  );
}

export function PartialNotice({ children }: { children: ReactNode }) {
  return (
    <div className={`${styles.callout} ${styles.calloutWarning}`}>
      <strong>部分结果</strong>
      <p>{children}</p>
    </div>
  );
}

export function Callout({ tone = "info", title, children }: { tone?: "info" | "warning"; title?: ReactNode; children: ReactNode }) {
  return (
    <div className={`${styles.callout}${tone === "warning" ? ` ${styles.calloutWarning}` : ""}`}>
      {title ? <strong>{title}</strong> : null}
      <p>{children}</p>
    </div>
  );
}

export function InfoLine({ children }: { children: ReactNode }) {
  return (
    <p className={styles.infoLine}>
      <Icon name="info" size={13} /> {children}
    </p>
  );
}
