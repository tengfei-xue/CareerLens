import type { ReactNode } from "react";

/**
 * Page-level empty state: a narrow block with one heading, one sentence and one
 * primary action. It is deliberately not stretched to full width — an empty
 * page should read as "nothing here yet", not as a dashboard with holes in it.
 */
export default function WorkspaceEmpty({
  title,
  description,
  action,
  secondary,
  className,
}: {
  title: ReactNode;
  description: ReactNode;
  action?: ReactNode;
  secondary?: ReactNode;
  className?: string;
}) {
  return (
    <div className={`min-w-0 max-w-[520px] py-10 ${className ?? ""}`}>
      <h2 className="m-0 text-20 leading-[1.3] font-(--weight-title) tracking-[-0.012em] text-ink [overflow-wrap:anywhere]">{title}</h2>
      <p className="m-0 mt-2.5 text-13 leading-[1.7] text-ink-secondary">{description}</p>
      {action || secondary ? (
        <div className="mt-6 flex flex-wrap items-center gap-x-5 gap-y-2">
          {action}
          {secondary}
        </div>
      ) : null}
    </div>
  );
}
