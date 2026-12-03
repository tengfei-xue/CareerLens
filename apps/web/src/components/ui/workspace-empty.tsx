import type { ReactNode } from "react";

/**
 * Page-level empty state. Answers "what is this page and what do I do now",
 * then states what will appear here once there is data — as one block, not as
 * two islands separated by a divider.
 */
export default function WorkspaceEmpty({
  title,
  description,
  action,
  secondary,
  preview,
  className,
}: {
  title: ReactNode;
  description: ReactNode;
  action?: ReactNode;
  secondary?: ReactNode;
  preview?: { title: string; detail: string }[];
  className?: string;
}) {
  return (
    <div className={`min-w-0 border-t border-line pt-8 ${className ?? ""}`}>
      <div className="min-w-0 max-w-[62ch]">
        <h2 className="m-0 text-20 leading-[1.35] font-(--weight-title) text-ink [overflow-wrap:anywhere]">{title}</h2>
        <p className="m-0 mt-2.5 text-13 leading-[1.7] text-ink-secondary">{description}</p>
        {action || secondary ? (
          <div className="mt-6 flex flex-wrap items-center gap-x-5 gap-y-2">
            {action}
            {secondary}
          </div>
        ) : null}
      </div>
      {preview?.length ? (
        <dl className="m-0 mt-7 grid max-w-[70ch] list-none gap-y-2.5 p-0">
          {preview.map((item) => (
            <div className="grid grid-cols-[104px_minmax(0,1fr)] items-baseline gap-x-4" key={item.title}>
              <dt className="text-12 font-(--weight-control) text-ink">{item.title}</dt>
              <dd className="m-0 text-12 leading-[1.65] text-ink-secondary">{item.detail}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </div>
  );
}
