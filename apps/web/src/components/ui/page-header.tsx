import type { ReactNode } from "react";
import styles from "./page-header.module.css";

export default function PageHeader({ eyebrow, title, subtitle, actions }: {
  eyebrow?: ReactNode;
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className={styles.pageHead}>
      <div>
        {eyebrow ? <span className={styles.pageEyebrow}>{eyebrow}</span> : null}
        <h1 className={styles.pageTitle}>{title}</h1>
        {subtitle ? <p className={styles.pageSubtitle}>{subtitle}</p> : null}
      </div>
      {actions ? <div className={styles.pageActions}>{actions}</div> : null}
    </header>
  );
}

export function SectionHead({ title, note, action }: { title: ReactNode; note?: ReactNode; action?: ReactNode }) {
  return (
    <div className={styles.sectionHead}>
      <div>
        <h2 className={styles.sectionTitle}>{title}</h2>
        {note ? <p className={styles.sectionNote}>{note}</p> : null}
      </div>
      {action}
    </div>
  );
}

export function Panel({ title, caption, headAction, children, surface = false, bodyFull = false }: {
  title?: ReactNode;
  caption?: ReactNode;
  headAction?: ReactNode;
  children: ReactNode;
  surface?: boolean;
  bodyFull?: boolean;
}) {
  return (
    <section className={`${styles.panel}${surface ? ` ${styles.panelSurface}` : ""}`}>
      {title || headAction ? (
          <div className={styles.panelHead}>
          <div>
            {title ? <h2 className={styles.panelTitle}>{title}</h2> : null}
            {caption ? <p className={styles.panelCaption}>{caption}</p> : null}
          </div>
          {headAction}
        </div>
      ) : null}
      <div className={bodyFull || !title ? styles.panelBodyFull : styles.panelBody}>{children}</div>
    </section>
  );
}
