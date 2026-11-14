import type { ReactNode } from "react";

export default function PageHeader({ eyebrow, title, subtitle, actions }: {
  eyebrow?: ReactNode;
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="page-head">
      <div>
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
    <div className="section-head">
      <div>
        <h2 className="section-title">{title}</h2>
        {note ? <p className="section-note">{note}</p> : null}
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
    <section className={`panel${surface ? " panel-surface" : ""}`}>
      {title || headAction ? (
        <div className="panel-head">
          <div>
            {title ? <h2 className="panel-title">{title}</h2> : null}
            {caption ? <p className="panel-caption">{caption}</p> : null}
          </div>
          {headAction}
        </div>
      ) : null}
      <div className={bodyFull || !title ? "panel-body-full" : "panel-body"}>{children}</div>
    </section>
  );
}
